import subprocess
from unittest.mock import Mock
from app.stt import merge_chunk_words, split_audio, plan_chunks, cluster_speakers, _voice_features
import numpy as np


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


def test_plan_chunks_size_driven():
    assert plan_chunks(10_700_000, 3890, limit_bytes=18_000_000, chunk_seconds=1200) == [(0.0, 3890.0)]
    parts = plan_chunks(30_000_000, 3600, limit_bytes=18_000_000, chunk_seconds=1200)
    assert len(parts) >= 2
    assert all(seconds <= 3600 * 18_000_000 / 30_000_000 + 1e-6 for _, seconds in parts)


def test_voice_clustering_matches_pitch_and_keeps_same_chunk_speakers_distinct():
    sr = 16000
    def fingerprint(freq):
        t = np.arange(sr * 2) / sr
        return _voice_features(.2 * np.sin(2*np.pi*freq*t), sr)
    fp = {(0, 0): fingerprint(120), (0, 1): fingerprint(220),
          (1, 7): fingerprint(120), (1, 8): fingerprint(220)}
    chunks = [([w(0, 1, 0), w(1, 2, 1)], 0), ([w(0, 1, 7), w(1, 2, 8)], 10)]
    words, maps = cluster_speakers(chunks, fp, .5)
    assert len(set(x['speaker'] for x in words)) == 2
    assert maps[0][0] == maps[1][7]
    assert maps[0][1] == maps[1][8]
    assert maps[0][0] != maps[0][1]


def test_voice_clustering_without_fingerprints_is_boundary_equivalent():
    chunks = [([w(1198, 1199.2, 0)], 0), ([w(0, .3, 7), w(.4, .6, 8)], 1200)]
    assert cluster_speakers(chunks, {}) == merge_chunk_words(chunks)
