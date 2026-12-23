"""Import publicly shared Yandex Disk files without account credentials."""
import hashlib
from pathlib import Path
from urllib.parse import urlsplit

import httpx

API = 'https://cloud-api.yandex.net/v1/disk/public/resources'
MESSAGE = 'Не удалось получить видео с Яндекс Диска. Проверьте публичный доступ и возможность скачивания или скачайте файл и загрузите его вручную.'


class CloudError(Exception):
    pass


def normalize_url(value):
    url = urlsplit(value.strip())
    if (url.scheme != 'https' or url.hostname not in ('disk.yandex.ru', 'yadi.sk')
            or url.username or url.password or url.port not in (None, 443)
            or not url.path.startswith(('/i/', '/d/')) or not url.path.rstrip('/').split('/')[-1]):
        raise CloudError(MESSAGE)
    return 'https://' + url.hostname + url.path.rstrip('/')


def metadata(url, limit):
    try:
        response = httpx.get(API, params={'public_key': url, 'fields': 'name,size,type,sha256'}, timeout=30)
        response.raise_for_status()
        info = response.json()
        name = str(info.get('name', '')).replace('\\', '/').split('/')[-1]
        if info.get('type') != 'file' or Path(name).suffix.lower() not in ('.mp4', '.webm'):
            raise CloudError('Нужна публичная ссылка на видеофайл MP4 или WebM.')
        if limit and info.get('size', 0) > limit:
            raise CloudError('Файл больше установленного лимита. Загрузите файл меньшего размера.')
        return {'name': name, 'size': info.get('size'), 'sha256': info.get('sha256')}
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise CloudError(MESSAGE) from exc


def download(url, target, limit, expected_sha256=None):
    try:
        with httpx.Client(timeout=httpx.Timeout(60, connect=30), follow_redirects=False) as client:
            response = client.get(API + '/download', params={'public_key': url})
            response.raise_for_status()
            href = response.json()['href']
            digest = hashlib.sha256()
            size = 0
            # Only Yandex download hosts; never follow unvalidated redirects.
            for _ in range(4):
                parsed = urlsplit(href)
                host = (parsed.hostname or '').lower()
                if (parsed.scheme != 'https' or parsed.username or parsed.password or
                        parsed.port not in (None, 443) or not any(host.endswith('.' + domain) for domain in ('yandex.ru', 'yandex.net', 'yandex.com'))):
                    raise CloudError(MESSAGE)
                with client.stream('GET', href) as stream:
                    if stream.is_redirect:
                        href = str(stream.url.join(stream.headers['location']))
                        continue
                    stream.raise_for_status()
                    with Path(target).open('wb') as out:
                        for chunk in stream.iter_bytes(1024 * 1024):
                            size += len(chunk)
                            if limit and size > limit:
                                raise CloudError('Файл больше установленного лимита. Загрузите файл меньшего размера.')
                            digest.update(chunk)
                            out.write(chunk)
                    break
            else:
                raise CloudError(MESSAGE)
        actual = digest.hexdigest()
        if expected_sha256 and actual.lower() != expected_sha256.lower():
            raise CloudError('Файл на Диске изменился во время скачивания. Попробуйте ещё раз.')
        return actual, size
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise CloudError(MESSAGE) from exc
