import asyncio
import hashlib
from pathlib import Path
import threading

import httpx
import pytest
from app import main, storage


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setenv('MAX_UPLOAD_MB', '1')
    monkeypatch.setattr(main, '_busy', False)
    storage.recover_interrupted()
    return tmp_path


async def make_client():
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url='http://test')


def test_upload_returns_processing_then_done_and_list_is_compact(app_env, monkeypatch):
    async def scenario():
        gate = threading.Event()
        def fake_process(path, **kwargs):
            # process_video runs in a worker thread; the event only gates completion briefly.
            gate.wait(2)
            return {'transcript': {'text': 'hello', 'utterances': [{'speaker': 0, 'text': 'hello'}],
                                   'speakers': [0], 'usage': {'cost': .012}},
                    'summary': {'summary': 'hello', 'decisions': [], 'tasks': [],
                                'open_questions': [], 'usage': {'cost': .003}}}
        monkeypatch.setattr(main, 'process_video', fake_process)
        async with await make_client() as client:
            response = await client.post('/upload', files={'file': ('clip.mp4', b'video bytes', 'video/mp4')})
            assert response.status_code == 200
            record = response.json()
            assert record['status'] == 'processing'
            busy = await client.post('/upload', files={'file': ('other.mp4', b'other', 'video/mp4')})
            assert busy.status_code == 409
            gate.set()
            for _ in range(100):
                detail = await client.get(f"/api/meetings/{record['id']}")
                if detail.json()['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            done = detail.json()
            assert done['status'] == 'done'
            assert done['file_sha256'] == hashlib.sha256(b'video bytes').hexdigest()
            listing = (await client.get('/api/meetings')).json()
            assert 'transcript' not in listing[0]
            assert listing[0]['cost_usd'] == pytest.approx(.015)
            assert (await client.get(f"/api/meetings/{record['id']}")).json()['transcript']['text'] == 'hello'
    asyncio.run(scenario())


def test_duplicate_upload_rejected_without_second_meeting(app_env, monkeypatch):
    async def scenario():
        monkeypatch.setattr(main, 'process_video', lambda path, **kwargs: {
            'transcript': {'utterances': [], 'speakers': [], 'usage': {'cost': .01}},
            'summary': {'summary': '', 'decisions': [], 'tasks': [], 'open_questions': [], 'usage': {'cost': .001}},
        })
        async with await make_client() as client:
            first = await client.post('/upload', files={'file': ('clip.mp4', b'same bytes', 'video/mp4')})
            assert first.status_code == 200
            for _ in range(100):
                detail = await client.get(f"/api/meetings/{first.json()['id']}")
                if detail.json()['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            second = await client.post('/upload', files={'file': ('renamed.mp4', b'same bytes', 'video/mp4')})
            assert second.status_code == 409
            assert second.json()['detail']['code'] == 'duplicate'
            assert len((await client.get('/api/meetings')).json()) == 1
    asyncio.run(scenario())


def test_upload_limit_rejects_before_creating_meeting(app_env):
    async def scenario():
        async with await make_client() as client:
            response = await client.post('/upload', files={'file': ('large.mp4', b'x' * (1024 * 1024 + 1), 'video/mp4')})
            assert response.status_code == 413
            assert response.json()['detail']['code'] == 'too_large'
            assert (await client.get('/api/meetings')).json() == []
    asyncio.run(scenario())


def test_speaker_rename_merge_invalid_id_and_health(app_env):
    meeting = storage.create_meeting('speakers.mp4')
    meeting.update(status='done', transcript={'speakers': [0, 1], 'utterances': [
        {'speaker': 0, 'text': 'a'}, {'speaker': 1, 'text': 'b'}]}, speaker_labels={})
    storage.save(meeting)
    async def scenario():
        async with await make_client() as client:
            path = f"/api/meetings/{meeting['id']}/speakers"
            response = await client.patch(path, json={'labels': {'0': 'Анна'}, 'merge': [[1, 0]]})
            assert response.status_code == 200
            saved = (await client.get(f"/api/meetings/{meeting['id']}")).json()
            assert saved['transcript']['speakers'] == [0]
            assert [u['speaker'] for u in saved['transcript']['utterances']] == [0, 0]
            assert saved['speaker_labels'] == {'0': 'Анна'}
            assert (await client.patch(path, json={'labels': {'9': 'X'}})).status_code == 400
            assert (await client.get('/health')).status_code == 200
            assert (await client.get('/api/meetings/not-a-valid-id')).status_code == 404
    asyncio.run(scenario())


def test_list_size_for_one_hundred_cards(app_env):
    for i in range(100):
        meeting = storage.create_meeting(f"meeting-{i}.mp4")
        meeting.update(status='done', transcript={'speakers': [], 'utterances': []},
                       summary={'summary': 'Короткое резюме', 'decisions': [], 'tasks': [], 'open_questions': []})
        storage.save(meeting)
    async def scenario():
        async with await make_client() as client:
            response = await client.get('/api/meetings')
            assert response.status_code == 200
            assert len(response.content) < 200 * 1024
            assert all('transcript' not in item for item in response.json())
    asyncio.run(scenario())


def test_no_size_limit_without_max_upload_mb(app_env, monkeypatch):
    monkeypatch.delenv('MAX_UPLOAD_MB', raising=False)
    monkeypatch.setattr(main, 'process_video', lambda path, **kwargs: {
        'transcript': {'utterances': [], 'speakers': [], 'usage': {'cost': 0}},
        'summary': {'summary': '', 'decisions': [], 'tasks': [], 'open_questions': [], 'usage': {'cost': 0}},
    })

    async def scenario():
        async with await make_client() as client:
            assert (await client.get('/api/config')).json()['max_upload_mb'] == 0
            response = await client.post(
                '/upload', files={'file': ('big.mp4', b'x' * (2 * 1024 * 1024), 'video/mp4')})
            assert response.status_code == 200
            assert response.json()['status'] == 'processing'

    asyncio.run(scenario())


def test_detail_views_available_for_meetings_without_stage5_metadata(app_env):
    """Тайм-коды и чистка нужны и старым встречам: хватает utterances со start/end."""
    meeting = storage.create_meeting('old.mp4')
    meeting.update(status='done', speaker_labels={},
                   transcript={'speakers': [0], 'utterances': [
                       {'speaker': 0, 'start': 0.0, 'end': 3.0, 'text': 'Первое, э-э, слово'},
                       {'speaker': 0, 'start': 125.0, 'end': 128.0, 'text': 'Второе слово'}]})
    storage.save(meeting)

    async def scenario():
        async with await make_client() as client:
            transcript = (await client.get(f"/api/meetings/{meeting['id']}")).json()['transcript']
            assert transcript['lines'] == ['Спикер 1: Первое, э-э, слово', '[00:02:00]',
                                           'Спикер 1: Второе слово']
            assert transcript['lines_clean'] == ['Спикер 1: Первое слово', '[00:02:00]',
                                                 'Спикер 1: Второе слово']
            assert transcript['fillers_removed'] == 1
            assert storage.load(meeting['id'])['transcript']['utterances'][0]['text'] == 'Первое, э-э, слово'

    asyncio.run(scenario())


def test_audio_upload_accepted_and_unknown_extension_rejected(app_env, monkeypatch):
    monkeypatch.setattr(main, 'process_video', lambda path, **kwargs: {
        'transcript': {'utterances': [], 'speakers': [], 'usage': {'cost': 0}},
        'summary': {'summary': '', 'decisions': [], 'tasks': [], 'open_questions': [], 'usage': {'cost': 0}},
    })

    async def scenario():
        async with await make_client() as client:
            rejected = await client.post('/upload', files={'file': ('notes.txt', b'text', 'text/plain')})
            assert rejected.status_code == 400
            assert rejected.json()['detail']['code'] == 'bad_file'
            accepted = await client.post('/upload', files={'file': ('call.m4a', b'audio bytes', 'audio/mp4')})
            assert accepted.status_code == 200
            record = accepted.json()
            assert record['file_name'] == 'call.m4a'
            assert record['status'] == 'processing'
            for _ in range(100):
                detail = await client.get(f"/api/meetings/{record['id']}")
                if detail.json()['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            assert detail.json()['status'] == 'done'
            mp3 = await client.post('/upload', files={'file': ('call.mp3', b'mp3 audio bytes', 'audio/mpeg')})
            assert mp3.status_code == 200

    asyncio.run(scenario())


def test_delete_meeting_removes_record_and_transcript(app_env):
    meeting = storage.create_meeting('gone.mp4')
    meeting.update(status='done', transcript={'speakers': [], 'utterances': [{'speaker': 0, 'text': 'x'}]})
    storage.save(meeting)

    async def scenario():
        async with await make_client() as client:
            assert (await client.delete(f"/api/meetings/{meeting['id']}")).status_code == 200
            assert (await client.get(f"/api/meetings/{meeting['id']}")).status_code == 404
            assert (await client.delete(f"/api/meetings/{meeting['id']}")).status_code == 404
            assert (await client.get('/api/meetings')).json() == []
    asyncio.run(scenario())
    assert not (app_env / 'meetings' / f"{meeting['id']}.json").exists()


def test_upload_rejects_unknown_recording_type_and_engine(app_env):
    async def scenario():
        async with await make_client() as client:
            bad_type = await client.post('/upload', data={'recording_type': 'podcast'},
                                         files={'file': ('clip.mp4', b'bytes', 'video/mp4')})
            assert bad_type.status_code == 400
            bad_engine = await client.post('/upload', data={'engine': 'whisper-cloud'},
                                           files={'file': ('clip.mp4', b'bytes', 'video/mp4')})
            assert bad_engine.status_code == 400
            assert (await client.get('/api/meetings')).json() == []
    asyncio.run(scenario())


def test_lecture_upload_has_no_speaker_prefix(app_env, monkeypatch):
    seen = {}

    def fake_process(path, **kwargs):
        seen.update(kwargs)
        return {'transcript': {'utterances': [{'speaker': None, 'start': 0.0, 'end': 2.0, 'text': 'Слово лекции'}],
                               'speakers': [], 'usage': {'cost': 0}},
                'summary': {'summary': '', 'decisions': [], 'tasks': [], 'open_questions': [], 'usage': {'cost': 0}}}

    monkeypatch.setattr(main, 'process_video', fake_process)

    async def scenario():
        async with await make_client() as client:
            response = await client.post('/upload', data={'recording_type': 'lecture', 'engine': 'openrouter'},
                                         files={'file': ('lecture.mp4', b'lecture bytes', 'video/mp4')})
            assert response.status_code == 200
            record = response.json()
            assert record['recording_type'] == 'lecture'
            for _ in range(100):
                detail = (await client.get(f"/api/meetings/{record['id']}")).json()
                if detail['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            assert detail['status'] == 'done'
            assert detail['transcript']['lines'] == ['Слово лекции']
    asyncio.run(scenario())
    assert {k: v for k, v in seen.items() if k != 'on_stage'} == {'engine': 'openrouter', 'recording_type': 'lecture', 'topic': 'auto'}
    assert callable(seen['on_stage'])


def test_topic_flows_to_processing_and_reaches_card(app_env, monkeypatch):
    seen = {}

    def fake_process(path, **kwargs):
        seen.update(kwargs)
        return {'transcript': {'utterances': [{'speaker': None, 'start': 0.0, 'end': 1.0, 'text': 'ФСТЭК'}],
                               'speakers': [], 'usage': {'cost': 0},
                               'terms_topic': 'infosec', 'terms_prompt_chars': 640},
                'summary': {'summary': '', 'decisions': [], 'tasks': [], 'open_questions': [], 'usage': {'cost': 0}}}

    monkeypatch.setattr(main, 'process_video', fake_process)

    async def scenario():
        async with await make_client() as client:
            config = (await client.get('/api/config')).json()
            assert 'infosec' in config['topics'] and config['default_topic'] == 'auto'

            response = await client.post('/upload',
                                         data={'recording_type': 'lecture', 'engine': 'openrouter', 'topic': 'infosec'},
                                         files={'file': ('lecture_mp4.mp4', b'lecture bytes', 'video/mp4')})
            assert response.status_code == 200
            record = response.json()
            assert record['topic'] == 'infosec'
            for _ in range(100):
                detail = (await client.get(f"/api/meetings/{record['id']}")).json()
                if detail['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            assert detail['status'] == 'done'
            assert detail['transcript']['terms_topic'] == 'infosec'
            card = (await client.get('/api/meetings')).json()[0]
            assert card['topic'] == 'infosec' and card['terms_topic'] == 'infosec'
    asyncio.run(scenario())
    assert seen['topic'] == 'infosec'


def test_upload_with_presentation_stores_slides_and_exports_docx(app_env, monkeypatch):
    monkeypatch.setattr(main, 'process_video', lambda path, **kwargs: {
        'transcript': {'utterances': [{'speaker': None, 'start': 0.0, 'end': 2.0, 'text': 'Слово лекции'}],
                       'speakers': [], 'usage': {'cost': 0}, 'text': 'Слово лекции'},
        'summary': {'summary': 'Кратко', 'decisions': [], 'tasks': [], 'open_questions': [], 'usage': {'cost': 0}},
        'polish': {'blocks': [{'speaker': None, 'text': 'Слово лекции'}],
                   'paragraphs': [{'speaker': None, 'text': 'Слово лекции'}]},
    })

    def fake_slides(video, meeting, *, pdf_path=None, out_dir=None):
        assert pdf_path and Path(pdf_path).is_file()
        image_dir = Path(out_dir) / 'slides'
        image_dir.mkdir(parents=True, exist_ok=True)
        import struct, zlib
        def chunk(kind, data):
            return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
        png = (b'\x89PNG\r\n\x1a\n' +
               chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0)) +
               chunk(b'IDAT', zlib.compress(b'\x00\xff\xff\xff')) + chunk(b'IEND', b''))
        (image_dir / 'slide-01.png').write_bytes(png)
        return {'crop': [0, 0, 10, 10], 'fps': 1, 'warnings': [],
                'segments': [{'index': 1, 'start_sec': 0.0, 'end_sec': 10.0, 'kind': 'slide',
                              'source': 'pdf', 'pdf_page': 1, 'image': 'slides/slide-01.png',
                              'paragraph_index': 0, 'timecode': '00:00:00', 'anchored': True}]}

    monkeypatch.setattr(main.slides_module, 'extract_slides', fake_slides)

    async def scenario():
        async with await make_client() as client:
            bad = await client.post('/upload', data={'recording_type': 'lecture', 'engine': 'openrouter'},
                                    files={'file': ('lecture.mp4', b'lecture bytes', 'video/mp4'),
                                           'presentation': ('slides.txt', b'not a pdf', 'text/plain')})
            assert bad.status_code == 400
            response = await client.post(
                '/upload', data={'recording_type': 'lecture', 'engine': 'openrouter'},
                files={'file': ('lecture.mp4', b'lecture bytes', 'video/mp4'),
                       'presentation': ('slides.pdf', b'%PDF-1.4 fake', 'application/pdf')})
            assert response.status_code == 200
            record = response.json()
            for _ in range(100):
                detail = (await client.get(f"/api/meetings/{record['id']}")).json()
                if detail['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            assert detail['status'] == 'done'
            assert detail['slides']['segments'][0]['image_url'].endswith('/slides/slide-01.png')
            assert (await client.get(f"/api/meetings/{record['id']}/slides/slide-01.png")).status_code == 200
            assert (await client.get(f"/api/meetings/{record['id']}/slides/../bad")).status_code == 404
            card = (await client.get('/api/meetings')).json()[0]
            assert card['slides_count'] == 1
            exported = await client.get(f"/api/meetings/{record['id']}/export.docx")
            assert exported.status_code == 200
            assert exported.content[:2] == b'PK'
            assert (await client.delete(f"/api/meetings/{record['id']}")).status_code == 200
            assert not (app_env / 'meetings' / record['id']).exists()
    asyncio.run(scenario())


def test_unknown_topic_is_rejected(app_env):
    async def scenario():
        async with await make_client() as client:
            response = await client.post('/upload', data={'topic': 'astrology'},
                                         files={'file': ('clip.mp4', b'bytes', 'video/mp4')})
            assert response.status_code == 400
            assert (await client.get('/api/meetings')).json() == []
    asyncio.run(scenario())


def test_cloud_import_keeps_presentation_and_attaches_slides_without_video(app_env, monkeypatch):
    data = b'cloud video'
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(main.cloud, 'metadata', lambda url, limit: {'name': 'clip.mp4', 'size': len(data), 'sha256': digest})

    def download(url, path, limit, expected):
        path.write_bytes(data)
        return digest, len(data)

    monkeypatch.setattr(main.cloud, 'download', download)
    monkeypatch.setattr(main, 'process_video', lambda path, **kwargs: {
        'transcript': {'utterances': [{'speaker': None, 'text': 'Слово лекции'}],
                       'speakers': [], 'usage': {'cost': 0}, 'text': 'Слово лекции'},
        'summary': {'summary': 'Кратко', 'decisions': [], 'tasks': [], 'open_questions': [], 'usage': {'cost': 0}},
        'polish': {'blocks': [{'speaker': None, 'text': 'Слово лекции'}],
                   'paragraphs': [{'speaker': None, 'text': 'Слово лекции'}]},
    })
    seen = {}

    def fake_slides(video, meeting, *, pdf_path=None, out_dir=None):
        assert pdf_path is not None and out_dir is not None
        seen['pdf'] = Path(pdf_path).read_bytes()
        seen['video'] = Path(out_dir).name
        return {'crop': [0, 0, 10, 10], 'fps': 1, 'warnings': [],
                'segments': [{'index': 1, 'start_sec': 0.0, 'end_sec': 10.0, 'kind': 'slide',
                              'source': 'pdf', 'pdf_page': 1, 'image': 'slides/slide-01.png',
                              'paragraph_index': 0, 'timecode': '00:00:00', 'anchored': True}]}

    monkeypatch.setattr(main.slides_module, 'extract_slides', fake_slides)

    async def scenario():
        async with await make_client() as client:
            bad = await client.post('/api/meetings/cloud', data={'url': 'https://disk.yandex.ru/i/abc'},
                                    files={'presentation': ('slides.txt', b'not a pdf', 'text/plain')})
            assert bad.status_code == 400
            response = await client.post('/api/meetings/cloud', data={'url': 'https://disk.yandex.ru/i/abc'},
                                         files={'presentation': ('slides.pdf', b'%PDF-1.4 fake', 'application/pdf')})
            assert response.status_code == 200
            record = response.json()
            for _ in range(100):
                detail = (await client.get('/api/meetings/' + record['id'])).json()
                if detail['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            assert detail['status'] == 'done'
            assert detail['slides']['segments'][0]['image_url'].endswith('/slides/slide-01.png')
            assert detail['presentation_name'] == 'slides.pdf'
            assert seen['pdf'] == b'%PDF-1.4 fake'
            # Повторная привязка слайдов по одному PDF: видео скачивается по source_url.
            again = await client.post(f"/api/meetings/{record['id']}/slides",
                                      files={'presentation': ('slides2.pdf', b'%PDF-1.7 new', 'application/pdf')})
            assert again.status_code == 200
            assert seen['pdf'] == b'%PDF-1.7 new'
    asyncio.run(scenario())


def test_cloud_import_reuses_pipeline_and_rejects_duplicate(app_env, monkeypatch):
    data = b'cloud video'
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(main.cloud, 'metadata', lambda url, limit: {'name': 'clip.mp4', 'size': len(data), 'sha256': digest})
    def download(url, path, limit, expected):
        path.write_bytes(data)
        return digest, len(data)
    monkeypatch.setattr(main.cloud, 'download', download)
    def process(path, **kwargs):
        assert path.read_bytes() == data
        kwargs['on_stage']('transcribing')
        kwargs['on_stage']('analyzing')
        return {'transcript': {'utterances': [], 'speakers': []},
                'summary': {'summary': 'result', 'decisions': [], 'tasks': [], 'open_questions': []}}
    monkeypatch.setattr(main, 'process_video', process)
    async def scenario():
        async with await make_client() as client:
            form = {'url': 'https://disk.yandex.ru/i/abc'}
            response = await client.post('/api/meetings/cloud', data=form)
            assert response.status_code == 200
            assert response.json()['stage'] == 'downloading'
            assert response.json()['source'] == 'cloud'
            for _ in range(100):
                detail = (await client.get('/api/meetings/' + response.json()['id'])).json()
                if detail['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            assert detail['status'] == 'done'
            assert detail['summary']['summary'] == 'result'
            again = await client.post('/api/meetings/cloud', data=form)
            assert again.status_code == 409
            assert again.json()['detail']['meeting']['id'] == response.json()['id']
            assert len((await client.get('/api/meetings')).json()) == 1
    asyncio.run(scenario())
