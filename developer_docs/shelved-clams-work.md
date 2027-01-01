# Shelved work: speech segmentation and scene detection

Two features were started in May 2026, straight after the CLAMS bars and tone detectors were merged (PR #251), and then put down. Neither was merged. This page records what was built, what stopped it, and what to know before trying again, so that the branches can be deleted.

| | Speech segmentation | Scene detection |
|---|---|---|
| Branch | `feature/clams_inaspeech` | `feature/scene_detect` |
| Last commit | `c3d3086`, 2026-05-09 (2 commits) | `8bb2117`, 2026-05-05 (1 commit) |
| Branched from | `178ba67` | `f154546` |
| Library | [inaSpeechSegmenter](https://github.com/ina-foss/inaSpeechSegmenter) (TensorFlow) | [PySceneDetect](https://www.scenedetect.com/) (OpenCV) |
| CLAMS app it follows | [app-inaspeechsegmenter-wrapper](https://github.com/clamsproject/app-inaspeechsegmenter-wrapper) | [app-pyscenedetect-wrapper](https://github.com/clamsproject/app-pyscenedetect-wrapper) |
| State | Ran end to end on sample tapes; labels events but changes no verdict | Stage 1 of 2: writes a CSV that nothing reads |
| Stopped by | Dependency conflict | Run time against no benefit yet; no hard blocker found |

**Sources.** The branch code, the application logs for 2026-05-05 and 2026-05-09, and working notes from that week. No commit or note states why work stopped. The "stopped by" row is inferred from that evidence. Upstream facts were checked on 2026-12-31.

The CLAMS bars and tone detectors did ship. They are documented in `processing-internals.md` and are not affected by any of this.

---

## Speech segmentation (`feature/clams_inaspeech`)

### Goal

Label the whole audio track as speech, music, noise or silence, then use the labels to judge audio findings. A dropout in the middle of speech matters more than one at the edge of a silence.

### What was built

- `checks/speech_segmenter_clams.py`: runs the segmenter and writes `ina_speech_segments.csv`. `SpeechContextLookup` answers "what label is at this timestamp?". The library is imported only when the check runs, because importing it starts TensorFlow.
- `checks/speech_context_annotation.py`: rewrites the qct-parse audio CSVs in place. Dropout and clipping get a "Speech context" column and a summary; channel imbalance gets a breakdown by duration. Running it twice does not add the column twice.
- A context label for each dropped-sample spike, shown in the report.
- Config (`tools.ina_segmenter`, off by default), `--enable-ina-segmenter`, a Complex tab checkbox, a dry-run entry, a progress signal and a report table.
- 48 tests, which still pass on the branch code. They cover the lookup and the CSV handling only. None of them runs the segmenter.

### Results on the sample tapes (2026-05-09)

| Tape | Audio analyzed | Segmenter time | Segments |
|---|---|---|---|
| JPC_AV_00011 | 28:45 | 45 s | 676 |
| JPC_AV_01581 | 31:00 | 8 s | 3 (no speech or music) |
| JPC_AV_01663 | 31:31 | 63 s | 633 |
| JPC_AV_01710 | 51:08 | 77 s | 1,204 |
| JPC_AV_01772 | not logged | 51 s | 518 |

Speed was not the problem: about 3% of the tape's running time. (The working notes suggest 1.5× running time, which the logs contradict.)

### The blocker: dependencies

AV Spex needs `numpy>=2`. The segmenter only ran with `numpy<2` and `tensorflow<2.16`. The logs show the failures in order:

1. `module 'numpy.lib' has no attribute 'pad'`: the installed segmenter used a function removed in NumPy 2.
2. `arrays to stack must be passed as a "sequence" type`: `pyannote.algorithms` passed a generator to `np.vstack`.
3. `Invalid input shape ... Expected shape (None, None, 68, 21)`: the bundled Keras 2 models did not load correctly under Keras 3, which arrives with TensorFlow 2.16.

The branch got past these by pinning `numpy>=1.23,<2` and `tensorflow<2.16`, and by replacing six NumPy stacking functions while the segmenter runs. That could not be merged:

- `opencv-python-headless` requires `numpy>=2`, and the Homebrew formula pins NumPy 2.2.6.
- TensorFlow 2.15 has no build for Python 3.13, which the Homebrew formula uses.
- The NumPy replacement affects the whole process, so in the GUI other threads would see it too.
- TensorFlow's macOS wheels alone are over 200 MB, against an app of about 285 MB.

### Has upstream fixed it? Partly (as of 2026-12-31)

inaSpeechSegmenter 0.8.0 (2025-09-19) supports Python 3.13. It carries its own copy of the pyannote code with the `vstack` problem fixed, and no longer uses `numpy.lib.pad`. What remains:

- **It does not install normally on a Mac.** The PyPI package requires `onnxruntime-gpu`, which has no macOS build ([issue #110](https://github.com/ina-foss/inaSpeechSegmenter/issues/110), open). Building from source on Apple Silicon asks for `onnxruntime-silicon` instead, which stops at Python 3.11.
- **Intel Macs are left out.** Of the TensorFlow releases checked, 2.16 is the last with an Intel macOS build. AV Spex ships an Intel app.
- **Whether 0.8.0 loads the models under Keras 3 on a Mac is untested here.**

The change to watch is [#109](https://github.com/ina-foss/inaSpeechSegmenter/issues/109) (open), which replaces TensorFlow with PyTorch. It would remove the Keras problem, but PyTorch is also large and its Intel Mac support would need checking.

### Bug to fix first: the silence threshold is 100 times too high

The branch sets `segmenter.energy_ratio = 3`. The library expects a fraction, and its default is `0.03`. The library treats audio as silent when its log energy is below `mean + log(ratio)`, so 3 puts the threshold *above* average level instead of well below it, and quiet speech is labelled silence.

The mistake comes from the CLAMS wrapper, which describes `silenceRatio` as a percentage (default 3) but passes it on without dividing by 100. The wrapper still did this on 2026-12-31.

**So do not rely on the silence figures from May.** That includes "7 of 10 dropouts fall in silence" and "JPC_AV_00011 is 49.7% silence". The bug was found by reading the code; the tapes have not been re-run with 0.03.

### Other open items

- The labels never affect a score or a verdict, which was the point of the feature.
- Reference tone at the head is labelled music (JPC_AV_00011, 1.5–15.5 s). Skip the confirmed bars and tone spans.
- A failed or missing segmenter writes the same "produced no segments" CSV as a silent tape. This breaks the rule that a detector that could not run must not look clean.
- Annotation happens after qct-parse, by rewriting its CSVs. To affect verdicts, the segmenter has to run before the audio analysis.
- Times are elapsed seconds, not file timecode.
- `min_segment_duration_ms` is 0, so the report table can run to over 1,000 rows.
- The module header calls the CLAMS wrapper MIT. Its repository's `LICENSE` file is Apache 2.0, although its app metadata says MIT. inaSpeechSegmenter itself is MIT. Settle this before shipping adapted code.

---

## Scene detection (`feature/scene_detect`)

### Goal

Find the cuts in a program, then use them to discard false findings that land on a cut. **Stage 1** writes the list of cuts. **Stage 2** would pass it to BRNG, signalstats, duplicate-frame and audio analysis. Stage 2 was never started: `frame_padding` and `audio_padding_seconds` are in the config, but nothing reads them.

### What was built

- `checks/scene_detect.py`: runs PySceneDetect and writes `{video_id}_scene_boundaries.csv`.
- Config (`tools.scene_detection`), a Complex tab checkbox, a progress signal, and `--enable-scene-detection`, `--scene-detector {content,adaptive}` and `--scene-threshold`.
- No tests, report section or dry-run entry. It was off by default but **on in the `step2` profile**.

### Results

| Tape | Length | Branch: time | Branch: cuts | CLAMS app: time | CLAMS app: shots |
|---|---|---|---|---|---|
| JPC_AV_00011 | 28:45 | 2:54 | 80 | 4:04 | 241 |
| JPC_AV_01710 | 51:07 | 10:10 | 245 | 7:23 | 743 |

The CLAMS app was run separately in containers on 2026-05-08.

### Why it stopped

Nothing prevented it from working. The evidence points to cost against benefit:

- **It is slow.** It decodes the whole video again. In May, a full run on JPC_AV_01710 took 9:53 without it; working notes put the total with it at 16:42.
- **The counts are not trustworthy.** Both runs used the content detector at threshold 27, yet the CLAMS app found about three times as many shots. The cause was not found. In the CLAMS output for JPC_AV_01710 the median shot is 15 frames, which is PySceneDetect's default minimum length, so the detector was probably firing repeatedly on noise or damage rather than on cuts. Nobody checked either list against the picture.
- **The need was never measured.** No count was made of how many false findings land on cuts.

### If this is picked up again

- Measure the need first: take findings already judged false and count how many fall on a cut. The labelled corpus described in `dev_tools/README.md` did not exist in May.
- Look for a cheaper source. The QCTools report already holds per-frame difference values (`YDIF`), so cuts might be found without decoding the video again. This is untested.
- `adaptive` mode is effectively broken. It receives the same default threshold, 27, but that detector's own default is 3.0, so it would find almost nothing.
- PySceneDetect 0.7 and later requires `opencv-python`, which conflicts with our `opencv-python-headless` because both install `cv2`. Versions 0.6.x leave the choice open; the branch's `>=0.6.4` would now install 0.7.
- A failed run writes an empty CSV, which looks the same as "no cuts found".

---

## Reusing the code

Treat both branches as reference, not as something to merge. They are about 500 commits behind `develop`, and a trial merge on 2026-12-31 gave conflicts in 9 files (speech) and 7 files (scene). Since May:

- Dropped-sample detection was rewritten and moved to its own module, so the speech branch's change to `frame_analysis.py` no longer has a place to go.
- Report sections, the Complex tab and `update_tool_setting()` were restructured.

The parts worth copying are the standalone modules and their tests: `speech_segmenter_clams.py`, `speech_context_annotation.py` and `scene_detect.py`. Follow the `new-tool-check` and `new-report-section` skills for the rest.
