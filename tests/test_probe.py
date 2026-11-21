"""probe_media принимает аудио без видеопотока и по-прежнему требует звук."""
import json
import subprocess
from unittest.mock import Mock

import pytest

from app.stt import STTError, probe_media


def ffprobe_json(streams, duration='12.5'):
    return json.dumps({'streams': streams,
                       'format': {'format_name': 'mov,mp4,m4a,3gp,3g2,mj2', 'duration': duration}})


def patch_run(monkeypatch, payload):
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: Mock(stdout=payload))


def test_audio_only_file_is_accepted(monkeypatch, tmp_path):
    patch_run(monkeypatch, ffprobe_json([{'codec_type': 'audio', 'codec_name': 'aac'}]))
    info = probe_media(tmp_path / 'call.m4a')
    assert info['duration'] == 12.5
    assert info['has_audio'] is True
    assert info['has_video'] is False


def test_video_file_still_reports_video_stream(monkeypatch, tmp_path):
    patch_run(monkeypatch, ffprobe_json([{'codec_type': 'video'}, {'codec_type': 'audio'}]))
    assert probe_media(tmp_path / 'clip.mp4')['has_video'] is True


def test_file_without_audio_stream_is_rejected(monkeypatch, tmp_path):
    patch_run(monkeypatch, ffprobe_json([{'codec_type': 'video'}]))
    with pytest.raises(STTError) as exc:
        probe_media(tmp_path / 'silent.mp4')
    assert exc.value.code == 'no_audio'


def test_broken_file_raises_bad_file(monkeypatch, tmp_path):
    def boom(command, **kwargs):
        raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(subprocess, 'run', boom)
    with pytest.raises(STTError) as exc:
        probe_media(tmp_path / 'broken.m4a')
    assert exc.value.code == 'bad_file'
