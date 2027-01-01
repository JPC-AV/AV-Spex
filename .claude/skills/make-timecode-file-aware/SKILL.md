---
name: make-timecode-file-aware
description: Convert an existing AV Spex detection so the time positions it reports to the user are the file's own timecode (NDF/DF) instead of raw wall-clock seconds. Use when a detection's CSV/report timestamps drift vs. the user's NLE, or when asked to "make X file-aware of timecode", "fix the drifting timestamps in X", "convert X to file timecode". Threads the ffprobe-derived fps/start-TC/drop-frame inputs into the detection's writer and swaps dts2ts → _tc_format_timecode for positions only.
---

# Make a Detection's Timecode File-Aware

This skill converts one detection in `src/AV_Spex/checks/qct_parse.py` so the time
**positions** it surfaces to the user are the file's own timecode (NDF `HH:MM:SS:FF`
/ DF `HH:MM:SS;FF`) rather than raw wall-clock seconds via `dts2ts()`.

**Why this matters (do not re-explain it in code comments — link the doc):** QCTools
`pkt_*` timestamps are real elapsed seconds; an NLE shows the file's embedded NDF/DF
timecode, which for NTSC NDF runs ~0.1% (~3.6 s/hour) behind wall time plus a
start-TC offset. Raw seconds therefore look "ahead of the NLE, growing with runtime"
— a format mismatch, not a bug. Full rationale: `developer_docs/processing-internals.md`
→ qct-parse gotchas (the "Reporting a media time *position*" bullet). The
audible-timecode path is the reference implementation.

## The one rule that drives every decision

**Convert positions, leave durations alone.** A *position* is a point on the
timeline (event Start, event End, a frame's timestamp) — it must match the NLE. A
*duration/interval* (length of an event, a gap) can stay elapsed `M:SS.s` /
`HH:MM:SS.ssss`: the drift over a short span is negligible and a duration isn't a
timecode position. If you're unsure whether a column is a position or a duration,
ask the user before converting it.

## Before starting — identify three things

1. **The writer function** for this detection — the function that builds the CSV
   rows (e.g. `_detect_and_write_dropout_results`, `_detect_and_write_timecode_results`).
2. **Which fields are positions vs durations.** Grep the writer for `dts2ts(`. Each
   call is a candidate. Classify each as position (convert) or duration (leave).
3. **The call chain from `run_qctparse` to the writer.** The three inputs are
   already computed once in `run_qctparse` (see below) and already threaded to
   `analyzeAudio`. For an **audio** detection the params are usually in scope at the
   call site already; for a **non-audio** detection (color bars, chroma phase) you
   may need to thread them through an extra hop.

## The inputs (already computed — do not recompute)

`run_qctparse()` computes these once per file:

```python
video_fps = _get_video_frame_rate(video_path)                 # float, e.g. 29.97
# (these qct_parse helpers now delegate to utils/ffprobe_probe.py;
#  call them by name as shown — the wrappers keep their contracts)
_tc_nominal = max(1, int(round(video_fps))) if video_fps else 30
tc_start_frames, tc_drop_frame = _tc_parse_start_timecode(    # offset + DF flag
    _get_video_start_timecode(video_path), _tc_nominal
)
```

Reuse these — never add a second ffprobe call.

## The recipe (3 edits, mirrors the dropout conversion)

### 1. Add the three params to the writer's signature

```python
def _detect_and_write_<x>_results(..., fps=None, tc_start_frames=0, tc_drop_frame=False):
    """...

    <Position columns> are written as the file's own timecode (NDF HH:MM:SS:FF or
    DF HH:MM:SS;FF) at `fps`, offset by the stream start timecode, so they line up
    with an NLE.
    """
```

Keep the defaults (`None`/`0`/`False`) so the function degrades gracefully to NTSC
30 NDF if a caller omits them.

### 2. Swap `dts2ts` → `_tc_format_timecode` for positions only

```python
# before
dts2ts(str(ev.start_time)),
dts2ts(str(ev.end_time)),
# after
_tc_format_timecode(ev.start_time, fps, tc_start_frames, tc_drop_frame),
_tc_format_timecode(ev.end_time, fps, tc_start_frames, tc_drop_frame),
```

Note `_tc_format_timecode` takes a **float seconds** (not a string) — drop the
`str(...)` wrapper that `dts2ts` needed. Leave any duration `dts2ts`/elapsed
formatting untouched.

### 3. Forward the params at the call site

Find where the writer is called (inside `analyzeAudio` for audio detections, or in
`run_qctparse` for others) and pass them through:

```python
_detect_and_write_<x>_results(
    ..., fps=fps, tc_start_frames=tc_start_frames, tc_drop_frame=tc_drop_frame
)
```

- **Audio detections:** `analyzeAudio` already has `fps`, `tc_start_frames`,
  `tc_drop_frame` in its signature and `run_qctparse`
  already passes them in — so the params are in scope at the call site; you only
  add them to this one call.
- **Non-audio detections:** confirm the chain. If an intermediate function sits
  between `run_qctparse` and the writer, add the three params to it too (same
  pattern as `analyzeAudio`).

## Check downstream consumers before changing the format

The CSV format changes from `HH:MM:SS.ssss` to `HH:MM:SS:FF`/`;FF`. Verify nothing
re-parses the old format:

- **Report rendering** (`utils/generate_report.py`): grep the section's
  `make_*_html` for the CSV. If it renders the timestamp columns as opaque strings
  (e.g. `event[0]`, `event[1]` straight into a `<td>`), you're safe. If it parses
  them back into seconds, that parser must be updated too.
- **Tests:** grep `tests/` for the detection. Tests usually cover the merge/detect
  logic (which operates on float times), not the writer's string format — but if a
  test asserts a `HH:MM:SS.ssss` timestamp, update its expectation.

## Verify

```bash
python -c "import ast; ast.parse(open('src/AV_Spex/checks/qct_parse.py').read()); print('syntax OK')"
python -m pytest tests/test_qct_parse.py -q
```

If a real sample is available (ask the user for a path if you don't have one), run the
detection end-to-end and confirm the CSV positions match the NLE; durations should
be unchanged.

## Gotchas

- **Don't touch `dts2ts()` itself.** It's still correct for durations and is shared
  by many detections; only swap it out at the position call sites you're converting.
- **`_tc_format_timecode` wants seconds as a number**, `dts2ts` wanted a string —
  remove the `str()`.
- **DF vs NDF is automatic.** `tc_drop_frame` comes from the stream's TIMECODE tag
  (`;` before frames ⇒ DF); `_tc_format_timecode` only emits DF when the rate is
  actually fractional NTSC-family. Don't hardcode either.
- **One detection at a time.** Each has its own writer, its own position/duration
  columns, and possibly its own call-chain depth — don't batch-replace `dts2ts`
  repo-wide.
