import json
import pytest
from app import storage


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_DIR', str(tmp_path))


def test_save_recover_and_rename():
    pending = storage.create_meeting('pending.mp4')
    done = storage.create_meeting('done.mp4')
    done['status'] = 'done'
    storage.save(done)
    assert storage.load(done['id']) == done
    storage.rename_speakers(done['id'], {'0': 'Анна'})
    done = storage.load(done['id'])
    assert storage.recover_interrupted() == 1
    assert storage.load(pending['id'])['error']['code'] == 'interrupted'
    assert storage.load(done['id']) == done


def test_corrupt_and_serialization_failure():
    meeting = storage.create_meeting('ok.mp4')
    (storage.directory() / 'broken.json').write_text('{', encoding='utf-8')
    assert len(storage.list_meetings()) == 1
    meeting['bad'] = object()
    with pytest.raises(TypeError):
        storage.save(meeting)
    assert storage.load(meeting['id'])['file_name'] == 'ok.mp4'
    assert not list(storage.directory().glob('*.tmp'))
