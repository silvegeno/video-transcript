import hashlib

import httpx
import pytest

from app import cloud


def test_normalize_only_public_yandex_links():
    assert cloud.normalize_url('https://disk.yandex.ru/i/abc/?utm_source=test') == 'https://disk.yandex.ru/i/abc'
    for value in ('http://disk.yandex.ru/i/a', 'https://disk.yandex.ru.evil.test/i/a',
                  'https://localhost/i/a', 'https://disk.yandex.ru/client/disk'):
        with pytest.raises(cloud.CloudError):
            cloud.normalize_url(value)


def test_metadata_validates_type_and_size(monkeypatch):
    def respond(*args, **kwargs):
        return httpx.Response(200, json={'name': 'video.mp4', 'size': 100, 'type': 'file'},
                              request=httpx.Request('GET', cloud.API))
    monkeypatch.setattr(cloud.httpx, 'get', respond)
    assert cloud.metadata('https://disk.yandex.ru/i/a', 100)['name'] == 'video.mp4'
    with pytest.raises(cloud.CloudError):
        cloud.metadata('https://disk.yandex.ru/i/a', 99)


def test_download_checks_digest_and_limit(monkeypatch, tmp_path):
    data = b'video bytes'
    def handle(request):
        if request.url.host == 'cloud-api.yandex.net':
            return httpx.Response(200, json={'href': 'https://downloader.disk.yandex.ru/video'})
        return httpx.Response(200, content=data)
    original = httpx.Client
    monkeypatch.setattr(cloud.httpx, 'Client', lambda **kw: original(transport=httpx.MockTransport(handle), **kw))
    path = tmp_path / 'video.mp4'
    digest = hashlib.sha256(data).hexdigest()
    assert cloud.download('https://disk.yandex.ru/i/a', path, 100, digest) == (digest, len(data))
    with pytest.raises(cloud.CloudError):
        cloud.download('https://disk.yandex.ru/i/a', path, 2, digest)
    with pytest.raises(cloud.CloudError):
        cloud.download('https://disk.yandex.ru/i/a', path, 100, '0' * 64)
