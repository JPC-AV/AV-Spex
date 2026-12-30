"""
Waveform pictures and audio clips of dropped-sample findings, for the report.

A finding is confirmed by looking at the waveform and listening to it. For each
splice or digital-silence gap this writes, to `{video_id}_dropped_samples/` in
the output directory:

* a PNG with half a second of waveform either side, and a close-up, and
* a FLAC clip (lossless: a lossy codec smears exactly the clicks and edges in
  question) with a few seconds either side.

The finding's dict gets their paths, relative to the output directory so the
report still finds them after the package is moved. This is illustration: a
failure here is logged and never changes the verdict.
"""

import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from AV_Spex.utils.log_setup import logger
from AV_Spex.checks import audio_discontinuity

# At most this many findings get media: each clip adds about 1 MB to the report.
MAX_FINDINGS = 10

CLIP_CONTEXT_S = 4.0        # clip length either side of the finding
MAX_CLIP_S = 20.0           # a long gap's clip stops here, inside the gap
OVERVIEW_CONTEXT_S = 0.5    # upper waveform panel, either side
GAP_ZOOM_S = 0.020          # close-up panel, either side of a gap
MAX_GAP_ZOOM_S = 0.200      # longer gaps get a close-up of the start only
SPLICE_ZOOM_S = 0.005       # close-up panel, either side of a splice
SPLICE_SNAP_S = 0.001       # container timestamps are rounded to about this

# Seek this far ahead and let ffmpeg trim to the timestamp. Seeking straight to
# the position starts on a video frame and loses the audio stored before it: up
# to 64 ms on JPC_AV_01979, more than the length of the gap being shown.
SEEK_PREROLL_S = 5.0

FFMPEG_TIMEOUT_S = 120


def add_finding_media(video_path, video_id, output_dir,
                      splice_events: List[Dict[str, Any]], silence_gaps: List[Dict[str, Any]],
                      check_cancelled=None) -> None:
    """Write media for the findings and record it in their dicts, in place.

    A gap hitting several streams at once is one finding: its first entry gets
    the media, the entry the report's row is built from. Gaps come before
    splices, and splices in order of score, when there are more than MAX_FINDINGS.
    """
    check_cancelled = check_cancelled or (lambda: False)
    output_dir = Path(output_dir)
    media_dir = output_dir / f"{video_id}_dropped_samples"
    _remove_previous(media_dir)

    todo, seen = [], set()
    for g in silence_gaps:
        key = (round(g['start_s'], 3), round(g['end_s'], 3))
        if key not in seen:
            seen.add(key)
            todo.append((f"G{len(seen)}", g, g['start_s'], g['end_s'], g.get('start_timecode')))
    splices = [(f"S{n}", e, e['time_s'], e['time_s'], e.get('timecode'))
               for n, e in enumerate(splice_events, 1)]
    todo += sorted(splices, key=lambda s: -s[1].get('score', 0))

    streams = audio_discontinuity._audio_streams(video_path) if todo else []
    for label, finding, start, end, timecode in todo[:MAX_FINDINGS]:
        if check_cancelled():
            return
        try:
            stream = finding['stream']
            sr, ch = int(streams[stream]['sample_rate']), int(streams[stream]['channels'])
            t0 = max(0.0, start - CLIP_CONTEXT_S)
            length = min(end + CLIP_CONTEXT_S - t0, MAX_CLIP_S)
            audio = _decode_excerpt(video_path, stream, ch, t0, length)
            if len(audio) <= (start - t0) * sr:
                raise ValueError("the audio around the finding could not be decoded")
            media_dir.mkdir(parents=True, exist_ok=True)
            png = media_dir / f"{label}_waveform.png"
            _plot_waveform(png, audio, sr, start - t0, end - t0, f"{label}  {timecode or ''}".strip())
            finding['waveform_file'] = str(png.relative_to(output_dir))
            flac = media_dir / f"{label}_clip.flac"
            _write_clip(flac, audio, sr)
            finding['clip_file'] = str(flac.relative_to(output_dir))
            finding['clip_offset_s'] = round(start - t0, 3)
        except Exception as e:
            logger.warning(f"Could not make a waveform and clip for dropped-sample finding {label}: {e}")


def _remove_previous(media_dir: Path) -> None:
    """Drop an earlier run's files, which may be of findings no longer reported."""
    for pattern in ('[GS]*_waveform.png', '[GS]*_clip.flac'):
        for old in media_dir.glob(pattern):
            old.unlink(missing_ok=True)


def _decode_excerpt(video_path, stream: int, channels: int, start: float, length: float) -> np.ndarray:
    """float32 (n, channels) samples of one audio stream from `start` seconds."""
    seek = max(0.0, start - SEEK_PREROLL_S)
    cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-ss', f'{seek:.6f}', '-i', str(video_path),
           '-ss', f'{start - seek:.6f}', '-t', f'{length:.6f}',
           '-map', f'0:a:{stream}', '-f', 'f32le', '-acodec', 'pcm_f32le', '-']
    raw = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         timeout=FFMPEG_TIMEOUT_S).stdout
    usable = len(raw) - len(raw) % (4 * channels)
    return np.frombuffer(raw[:usable], dtype='<f4').reshape(-1, channels)


def _write_clip(path: Path, audio: np.ndarray, sample_rate: int) -> None:
    """16-bit FLAC, folded down to stereo if needed so a browser can play it."""
    ch = audio.shape[1]
    cmd = ['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(sample_rate), '-ac', str(ch),
           '-i', '-', *(['-ac', '2'] if ch > 2 else []), '-c:a', 'flac', '-sample_fmt', 's16', str(path)]
    subprocess.run(cmd, input=audio.tobytes(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=FFMPEG_TIMEOUT_S, check=True)


def _snap_to_step(audio: np.ndarray, sample_rate: int, at: float) -> float:
    """The sharpest corner within SPLICE_SNAP_S of `at`, in seconds."""
    c, r = int(round(at * sample_rate)), max(1, int(SPLICE_SNAP_S * sample_rate))
    lo = max(0, c - r)
    corner = np.abs(np.diff(audio[lo:c + r + 1], n=2, axis=0)).max(axis=1, initial=0)
    return (lo + 1 + int(corner.argmax())) / sample_rate if len(corner) else at


def _zoom_window(start: float, end: float) -> Tuple[float, float, str]:
    """(from, to, title) of the close-up panel, in seconds."""
    if end <= start:
        return start - SPLICE_ZOOM_S, start + SPLICE_ZOOM_S, "Close-up of the splice"
    if end - start > MAX_GAP_ZOOM_S:
        return start - GAP_ZOOM_S, start + GAP_ZOOM_S, "Close-up of the start of the gap"
    return start - GAP_ZOOM_S, end + GAP_ZOOM_S, "Close-up of the gap"


def _plot_waveform(path: Path, audio: np.ndarray, sample_rate: int, start: float, end: float,
                   title: Optional[str] = None) -> None:
    """Overview and close-up of a finding at `start`..`end` seconds into `audio`."""
    # Not pyplot: its global state is not safe from the GUI's worker thread.
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    is_gap = end > start
    if not is_gap:
        start = end = _snap_to_step(audio, sample_rate, start)
    fig = Figure(figsize=(10, 5), dpi=100)
    FigureCanvasAgg(fig)
    panels = [(start - OVERVIEW_CONTEXT_S, end + OVERVIEW_CONTEXT_S, title or ""), _zoom_window(start, end)]
    for ax, (lo, hi, heading) in zip(fig.subplots(2, 1), panels):
        i, j = max(0, int(lo * sample_rate)), min(len(audio), int(hi * sample_rate) + 1)
        ms = (np.arange(i, j) / sample_rate - start) * 1000
        for c in range(audio.shape[1]):
            ax.plot(ms, audio[i:j, c], linewidth=0.8, alpha=0.8, label=f"channel {c + 1}")
        if is_gap:
            ax.axvspan(0, min(end, hi) * 1000 - start * 1000, color='#2e8b57', alpha=0.18, linewidth=0)
        else:
            ax.axvline(0, color='#cc0000', linewidth=1, linestyle='--', alpha=0.7)
        ax.set_xlim((lo - start) * 1000, (hi - start) * 1000)
        ax.set_title(heading, fontsize=10, loc='left')
        ax.set_xlabel(f"ms from the {'start of the gap' if is_gap else 'splice'}", fontsize=9)
        ax.tick_params(labelsize=8)
        ax.grid(alpha=0.3)
        ax.legend(loc='upper right', fontsize=8)
    fig.tight_layout()
    fig.savefig(str(path))
