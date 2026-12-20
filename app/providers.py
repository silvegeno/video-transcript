"""Chat provider selection, cached model discovery and failure cooldowns."""
import logging
import os
import threading
import time

import httpx

PROVIDERS = {
    'openrouter': ('OPENROUTER', 'https://openrouter.ai/api/v1'),
    'polza': ('POLZA', 'https://polza.ai/api/v1'),
    'vsellm': ('VSELLM', 'https://api.vsellm.ru/v1'),
    'normahub': ('NORMAHUB', 'https://api.normahub.cc/v1'),
}
MODEL_IDS = {
    'deepseek-v4.1-flash-1017': 'deepseek/deepseek-v4.1-flash-1017',
    'deepseek-v4.1-flash-1214': 'deepseek/deepseek-v4.1-flash-1214',
    'glm-5.3-flash': 'z-ai/glm-5.3-flash',
    'gpt-6-luna': 'openai/gpt-6-luna',
}
_lock = threading.Lock()
_cache = {}
_cooldown = {}


class ProviderError(RuntimeError):
    pass


def model_id(provider, alias):
    if provider not in PROVIDERS:
        raise ValueError('Unknown provider')
    return alias if provider == 'normahub' and alias in MODEL_IDS else MODEL_IDS[alias]


def resolve_model(value, default):
    if not value:
        return default
    if value in MODEL_IDS:
        return value
    logging.warning('Unknown LLM model; using default %s', default)
    return default


def provider_order():
    order = os.getenv('LLM_PROVIDER_ORDER', ','.join(PROVIDERS)).split(',')
    return list(dict.fromkeys(name for item in order if (name := item.strip().lower()) in PROVIDERS))


def _config(provider):
    prefix, default = PROVIDERS[provider]
    key = os.getenv(prefix + '_API_KEY', '')
    base = os.getenv(prefix + '_BASE_URL', '')
    if provider == 'normahub':
        key = key or os.getenv('POLISH_API_KEY', '')
        base = base or os.getenv('POLISH_BASE_URL', '')
    return key, (base or default).rstrip('/')


def key_present(provider):
    return bool(_config(provider)[0])


def _ttl(success):
    try:
        return max(0, float(os.getenv('LLM_HEALTH_TTL_SEC' if success else 'LLM_HEALTH_FAIL_TTL_SEC', '300' if success else '60')))
    except ValueError:
        return 300 if success else 60


def _discovery(provider, timeout=10, refresh=False, cache_only=False):
    key, base = _config(provider)
    if not key:
        return None, set()
    # Include configuration in the cache identity without retaining the secret.
    import hashlib
    identity = (provider, base, hashlib.sha256(key.encode()).digest())
    with _lock:
        cached = _cache.get(identity)
        if not refresh and cached and cached[0] > time.monotonic():
            return cached[1], cached[2]
        if cache_only:
            return None, set()
        try:
            response = httpx.get(base + '/models', headers={'Authorization': 'Bearer ' + key}, timeout=timeout)
            if response.is_error:
                raise ValueError('HTTP error')
            data = response.json()['data']
            if not isinstance(data, list):
                raise ValueError('Invalid models')
            ids = {item['id'] for item in data if isinstance(item, dict) and isinstance(item.get('id'), str)}
            reachable = True
        except (httpx.RequestError, ValueError, KeyError, TypeError):
            reachable, ids = False, set()
        _cache[identity] = (time.monotonic() + _ttl(reachable), reachable, ids)
        return reachable, ids


def provider_status(provider, model, timeout=10):
    reachable, ids = _discovery(provider, timeout)
    with _lock:
        cooling = _cooldown.get((provider, model), 0) > time.monotonic()
    return bool(reachable and model_id(provider, model) in ids and not cooling)


def health_snapshot(refresh=False):
    result = []
    for provider in PROVIDERS:
        reachable, ids = _discovery(provider, refresh=refresh, cache_only=not refresh)
        result.append({'provider': provider, 'key_present': key_present(provider), 'reachable': reachable,
                       'models': {alias: model_id(provider, alias) in ids for alias in MODEL_IDS}})
    return result


def chat_completion(messages, *, model, temperature=0.2, max_tokens=None, response_format=None,
                    timeout=None, attempts_per_provider=1):
    reasons, attempts = [], 0
    for provider in provider_order():
        key, base = _config(provider)
        if not key:
            reasons.append(f'{provider}: no key')
            continue
        if not provider_status(provider, model):
            reasons.append(f'{provider}: unavailable, model missing or cooldown')
            continue
        payload = {'model': model_id(provider, model), 'messages': messages, 'temperature': temperature}
        if max_tokens is not None:
            payload['max_tokens'] = max_tokens
        if response_format is not None:
            payload['response_format'] = response_format
        reason = 'request failed'
        for _ in range(max(1, attempts_per_provider)):
            attempts += 1
            try:
                response = httpx.post(base + '/chat/completions', headers={'Authorization': 'Bearer ' + key},
                                      json=payload, timeout=timeout)
                if response.is_error:
                    reason = f'HTTP {response.status_code}'
                    continue
                data = response.json()
                content = data['choices'][0]['message']['content']
                if not isinstance(content, str) or not content.strip():
                    raise ValueError('Empty content')
                return {'content': content, 'provider': provider, 'model': model,
                        'usage': data.get('usage') or {}, 'attempts': attempts}
            except httpx.RequestError as exc:
                reason = type(exc).__name__
            except (ValueError, KeyError, IndexError, TypeError):
                reason = 'invalid response'
        with _lock:
            _cooldown[(provider, model)] = time.monotonic() + _ttl(False)
        reasons.append(f'{provider}: {reason}')
    raise ProviderError('; '.join(reasons) or 'No providers configured')
