"""Tests for AV_Spex.checks.dropped_sample_media: waveforms and clips of findings."""

import shutil
import subprocess
import wave

import numpy as np
import pytest

from AV_Spex.checks import dropped_sample_media as media

SR = 48000
needs_ffmpeg = pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')),
                                  reason="ffmpeg not installed")


def _gap(start, end, stream=0):
    return {'start_s': start, 'end_s': end, 'stream': stream, 'start_timecode': '00:00:10:00'}


def _splice(t, score=50.0, stream=0):
    return {'time_s': t, 'stream': stream, 'score': score, 'timecode': '00:00:05:00'}


@pytest.fixture
def tone_with_gap(tmp_path):
    """20 s stereo tone, silent from 10.000 to 10.053 s."""
    t = np.arange(20 * SR) / SR
    x = (0.3 * np.sin(2 * np.pi * 440 * t) * 32767).astype('<i2')
    x[10 * SR:10 * SR + int(0.053 * SR)] = 0
    path = tmp_path / 'v.wav'
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes(np.column_stack([x, x]).tobytes())
    return path


def _decode(path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 's16le', '-'],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, '<i2').reshape(-1, 2)


@needs_ffmpeg
def test_gap_gets_a_waveform_and_a_clip_with_the_gap_in_place(tone_with_gap, tmp_path):
    gap = _gap(10.0, 10.053)
    media.add_finding_media(tone_with_gap, 'V1', tmp_path, [], [gap])
    assert gap['waveform_file'] == 'V1_dropped_samples/G1_waveform.png'
    assert (tmp_path / gap['waveform_file']).stat().st_size > 1000
    clip = _decode(tmp_path / gap['clip_file'])
    at = int(gap['clip_offset_s'] * SR)
    assert at == 4 * SR
    assert abs(len(clip) - int(8.053 * SR)) <= 1
    silent = int(0.053 * SR)
    assert not clip[at:at + silent].any()
    assert clip[at - 50:at].any() and clip[at + silent:at + silent + 50].any()


@needs_ffmpeg
def test_finding_near_the_start_has_a_shorter_lead_in(tone_with_gap, tmp_path):
    splice = _splice(1.5)
    media.add_finding_media(tone_with_gap, 'V1', tmp_path, [splice], [])
    assert splice['clip_offset_s'] == 1.5
    assert (tmp_path / splice['clip_file']).exists()


@pytest.fixture
def stub_ffmpeg(monkeypatch):
    """No decoding or encoding; records the excerpt asked for."""
    calls = []

    def decode(path, stream, channels, start, length):
        calls.append((stream, start, length))
        return np.zeros((int(length * SR), channels), dtype='<f4')

    monkeypatch.setattr(media.audio_discontinuity, '_audio_streams',
                        lambda p: [{'channels': 2, 'sample_rate': '48000'}] * 2)
    monkeypatch.setattr(media, '_decode_excerpt', decode)
    monkeypatch.setattr(media, '_plot_waveform', lambda path, *a: path.write_bytes(b'p'))
    monkeypatch.setattr(media, '_write_clip', lambda path, *a: path.write_bytes(b'c'))
    return calls


def test_same_gap_on_two_streams_is_one_finding(stub_ffmpeg, tmp_path):
    gaps = [_gap(10.0, 11.0, 0), _gap(10.0, 11.0, 1), _gap(30.0, 31.0, 0)]
    media.add_finding_media('v.mkv', 'V1', tmp_path, [], gaps)
    assert len(stub_ffmpeg) == 2
    assert 'clip_file' in gaps[0] and 'clip_file' not in gaps[1]
    assert 'G2_' in gaps[2]['clip_file']


def test_long_gap_clip_is_capped(stub_ffmpeg, tmp_path):
    media.add_finding_media('v.mkv', 'V1', tmp_path, [], [_gap(100.0, 400.0)])
    assert stub_ffmpeg == [(0, 96.0, media.MAX_CLIP_S)]


def test_number_of_findings_is_capped_keeping_gaps_and_strongest_splices(stub_ffmpeg, tmp_path):
    splices = [_splice(10.0 + n, score=n) for n in range(30)]
    gap = _gap(500.0, 501.0)
    media.add_finding_media('v.mkv', 'V1', tmp_path, splices, [gap])
    assert 'clip_file' in gap
    kept = [n for n, s in enumerate(splices) if 'clip_file' in s]
    assert kept == list(range(30 - (media.MAX_FINDINGS - 1), 30))
    assert 'S30_' in splices[-1]['clip_file']  # numbered as in the report table


def test_failure_is_contained_to_its_finding(stub_ffmpeg, tmp_path, monkeypatch):
    def plot(path, *a):
        if path.name.startswith('G1'):
            raise RuntimeError("no")
        path.write_bytes(b'p')
    monkeypatch.setattr(media, '_plot_waveform', plot)
    gaps = [_gap(10.0, 11.0), _gap(30.0, 31.0)]
    media.add_finding_media('v.mkv', 'V1', tmp_path, [], gaps)
    assert 'waveform_file' not in gaps[0] and 'waveform_file' in gaps[1]


def test_rerun_removes_files_of_findings_no_longer_reported(stub_ffmpeg, tmp_path):
    media.add_finding_media('v.mkv', 'V1', tmp_path, [], [_gap(10.0, 11.0), _gap(30.0, 31.0)])
    keep = tmp_path / 'V1_dropped_samples' / 'operator_notes.txt'
    keep.write_text('mine')
    media.add_finding_media('v.mkv', 'V1', tmp_path, [], [_gap(10.0, 11.0)])
    assert sorted(p.name for p in keep.parent.iterdir()) == [
        'G1_clip.flac', 'G1_waveform.png', 'operator_notes.txt']


def test_no_findings_creates_nothing(tmp_path):
    media.add_finding_media('v.mkv', 'V1', tmp_path, [], [])
    assert list(tmp_path.iterdir()) == []
