import httpx
import pytest

from app import providers


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    providers._cache.clear()
    providers._cooldown.clear()
    for name in ('OPENROUTER', 'POLZA', 'VSELLM', 'NORMAHUB', 'POLISH'):
        monkeypatch.delenv(name + '_API_KEY', raising=False)
    monkeypatch.setenv('LLM_PROVIDER_ORDER', 'openrouter,polza')


@pytest.mark.parametrize('provider', list(providers.PROVIDERS))
def test_model_mapping(provider):
    for alias, full in providers.MODEL_IDS.items():
        assert providers.model_id(provider, alias) == (alias if provider == 'normahub' else full)


def test_discovery_and_cache(monkeypatch):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'secret')
    calls = []
    def get(*args, **kwargs):
        calls.append(1)
        return httpx.Response(200, json={'data': [{'id': 'z-ai/glm-5.3-flash'}]})
    monkeypatch.setattr(providers.httpx, 'get', get)
    assert providers.provider_status('openrouter', 'glm-5.3-flash')
    assert not providers.provider_status('openrouter', 'gpt-6-luna')
    assert len(calls) == 1
    assert providers.health_snapshot()[0]['reachable'] is True


def test_discovery_network_error(monkeypatch):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'secret')
    def get(*args, **kwargs):
        raise httpx.ReadTimeout('secret')
    monkeypatch.setattr(providers.httpx, 'get', get)
    assert not providers.provider_status('openrouter', 'glm-5.3-flash')
    assert providers.health_snapshot()[0]['reachable'] is False


@pytest.mark.parametrize('failure', ['timeout', 429, 500, 'json'])
def test_fallback(monkeypatch, failure):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'secret')
    monkeypatch.setenv('POLZA_API_KEY', 'second')
    monkeypatch.setattr(providers, 'provider_status', lambda *args: True)
    def post(url, **kwargs):
        if 'openrouter' in url:
            if failure == 'timeout':
                raise httpx.ReadTimeout('secret')
            if failure == 'json':
                return httpx.Response(200, text='bad')
            return httpx.Response(failure)
        return httpx.Response(200, json={'choices': [{'message': {'content': 'ok'}}]})
    monkeypatch.setattr(providers.httpx, 'post', post)
    result = providers.chat_completion([], model='glm-5.3-flash')
    assert result['provider'] == 'polza' and result['attempts'] == 2
    assert ('openrouter', 'glm-5.3-flash') in providers._cooldown


def test_no_keys(monkeypatch):
    monkeypatch.setattr(providers.httpx, 'get', lambda *a, **k: pytest.fail('network'))
    with pytest.raises(providers.ProviderError, match='no key'):
        providers.chat_completion([], model='glm-5.3-flash')


def test_health_without_refresh_uses_cache_only(monkeypatch):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'secret')
    monkeypatch.setattr(providers.httpx, 'get', lambda *a, **k: pytest.fail('network'))
    assert providers.health_snapshot()[0]['reachable'] is None


def test_order(monkeypatch):
    monkeypatch.setenv('LLM_PROVIDER_ORDER', 'polza,unknown,openrouter,polza')
    assert providers.provider_order() == ['polza', 'openrouter']
