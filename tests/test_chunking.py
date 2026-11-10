import subprocess
from unittest.mock import Mock
from app.stt import merge_chunk_words, split_audio


def w(start, end, speaker):
    return {'word': 'слово', 'start': start, 'end': end, 'speaker': speaker}


def test_split_real_audio(tmp_path, monkeypatch):
    source = tmp_path / 'audio.ogg'
    commands = []
    def run(command, **kwargs):
        commands.append(command)
        return Mock(stdout='2327.0')
    monkeypatch.setattr(subprocess, 'run', run)
    parts = split_audio(source, 1200, tmp_path)
    assert [offset for _, offset in parts] == [0, 1200]
    durations = [float(cmd[cmd.index('-t') + 1]) for cmd in commands[1:]]
    assert durations == [1200, 1127]


def test_join_and_distinct_ids():
    words, maps = merge_chunk_words([([w(1198, 1199.2, 0)], 0), ([w(0, .3, 7), w(.4, .6, 8)], 1200)])
    assert [x['speaker'] for x in words] == [0, 0, 1]
    assert maps == [{0: 0}, {7: 0, 8: 1}]


def test_long_pause_does_not_join():
    words, _ = merge_chunk_words([([w(1196, 1197, 0)], 0), ([w(0, .5, 0)], 1200)])
    assert [x['speaker'] for x in words] == [0, 1]
