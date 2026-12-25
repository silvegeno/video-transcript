import asyncio
from datetime import datetime, timedelta, timezone
import threading

import httpx
import pytest

from app import estimate, main, storage


def test_stage_estimates_cloud_scales_with_duration():
    stages = estimate.stage_estimates(2326.5, 'openrouter')
    assert stages['transcribing'] == pytest.approx(96.9, abs=0.2)   # 38:46 за ~95 с в замере
    assert stages['analyzing'] == pytest.approx(2326.5 * 0.007, abs=0.1)
    assert stages['sections'] == pytest.approx(2326.5 * 0.008, abs=0.1)
    assert stages['slides'] == 0
    assert stages['polishing'] == pytest.approx(2326.5 * 0.03, abs=0.2)
    assert estimate.total_seconds(stages) == pytest.approx(sum(stages.values()), abs=0.1)


def test_stage_estimates_local_adds_model_load_and_slides():
    stages = estimate.stage_estimates(5400, 'local_large_v3', presentation=True)
    assert stages['transcribing'] == pytest.approx(5400 / 10 + 13, abs=0.2)
    assert stages['slides'] == 55
    no_polish = estimate.stage_estimates(600, 'local', polish=False)
    assert no_polish['polishing'] == 0 and no_polish['sections'] == 0
    assert estimate.stage_estimates(0, 'local')['polishing'] == 4    # пол чистки на короткой записи


def test_remaining_seconds_counts_current_and_later_stages():
    stages = estimate.stage_estimates(600, 'openrouter', presentation=True)
    assert estimate.remaining_seconds('transcribing', stages) == estimate.total_seconds(stages)
    assert estimate.remaining_seconds('sections', stages) == pytest.approx(4.8 + 55, abs=0.1)
    assert estimate.remaining_seconds('slides', stages) == 55
    assert estimate.remaining_seconds('unknown', stages) is None


def test_probe_duration_returns_none_for_non_media(tmp_path):
    broken = tmp_path / 'clip.mp4'
    broken.write_bytes(b'not a video')
    assert estimate.probe_duration(broken) is None


def test_eta_seconds_counts_down_from_calculation_time():
    now = datetime.now(timezone.utc)
    meeting = {'eta_remaining_seconds': 100, 'eta_computed_at': (now - timedelta(seconds=30)).isoformat()}
    assert storage.eta_seconds(meeting) == pytest.approx(70, abs=2)
    expired = {'eta_remaining_seconds': 10, 'eta_computed_at': (now - timedelta(seconds=60)).isoformat()}
    assert storage.eta_seconds(expired) == 0
    assert storage.eta_seconds({}) is None
    assert storage.eta_seconds({'eta_remaining_seconds': 10, 'eta_computed_at': 'не дата'}) == 10


def test_processing_reports_eta_then_stores_stage_times(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setattr(main, '_busy', False)
    monkeypatch.setattr(main.estimate, 'probe_duration', lambda path: 600.0)
    gate = threading.Event()

    def process(path, **kwargs):
        kwargs['on_stage']('transcribing')
        kwargs['on_stage']('analyzing')
        gate.wait(2)
        return {'transcript': {'utterances': [], 'speakers': []},
                'summary': {'summary': 'result', 'decisions': [], 'tasks': [], 'open_questions': []}}

    monkeypatch.setattr(main, 'process_video', process)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            response = await client.post('/upload', files={'file': ('clip.mp4', b'video bytes', 'video/mp4')})
            assert response.status_code == 200
            assert response.json()['eta_seconds'] is None
            for _ in range(100):
                listed = (await client.get('/api/meetings')).json()[0]
                if isinstance(listed.get('eta_seconds'), (int, float)):
                    break
                await asyncio.sleep(.01)
            assert listed['stage'] in ('transcribing', 'analyzing')
            assert listed['eta_seconds'] >= 0
            gate.set()
            for _ in range(100):
                detail = (await client.get(f"/api/meetings/{listed['id']}")).json()
                if detail['status'] != 'processing':
                    break
                await asyncio.sleep(.01)
            assert detail['status'] == 'done'
            assert detail['stage_times'].get('transcribing') is not None
            assert detail['finished_at']
            assert 'eta_remaining_seconds' not in detail
            assert detail['audio_duration'] == 600.0
            assert detail['eta_stages']['transcribing'] == pytest.approx(600 / 24, abs=0.2)

    asyncio.run(scenario())
