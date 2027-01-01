# AV Spex — Claude Code Reference

## Project Overview

**AV Spex** is a macOS application (Python/PyQt6) that helps process digital audio and video media created from analog sources. It confirms that digitized files conform to predetermined specifications and performs automated preservation actions: fixity checks, access file creation, metadata sidecars, and HTML reports.

- **Version**: controlled by `pyproject.toml` (single source of truth)
- **Repo**: https://github.com/JPC-AV/JPC_AV_videoQC
- **License**: GPL v3 · **Python**: 3.10+ · **Platform**: macOS 13 (Ventura)+
- **Entry points**: `av-spex` (CLI), `av-spex-gui` (GUI)

### Deeper reference (don't duplicate these in CLAUDE.md — point to them)

| Topic | Where |
|-------|-------|
| Full CLI flag reference | `developer_docs/cli-documentation.md` |
| Why things are built the way they are: rejected approaches, calibration evidence, gotchas in full | `developer_docs/architecture-notes.md` |
| Config system internals | `developer_docs/config-manager-documentation.md` |
| GUI internals | `developer_docs/gui-documentation.md` |
| Analysis subsystem internals (frame analysis, qct-parse, CLAMS) | `developer_docs/processing-internals.md` |
| How frame analysis picks the time ranges it samples | `developer_docs/analysis-period-selection.md` |
| Step-by-step period selection / border detection / signalstats / BRNG, every threshold in order | `docs/frame_analysis_process.md` |
| Shelved work (speech segmentation, scene detection): what was built, what blocked it, what to fix first | `developer_docs/shelved-clams-work.md` |
| Full source tree | `developer_docs/project_tree.txt` |
| Developer batch runs, results corpus, review sheets, offline replays (not shipped; one entry point, `dev_tools/avspex-dev`; paths and reviewer name in `dev_tools/settings.py`, never hardcoded) | `dev_tools/README.md` |

### Skills (use these for scaffolding work)

- **`new-tool-check`** — add a new external metadata tool to the per-video check pipeline.
- **`new-report-section`** — add a new section to the HTML report.
- **`make-timecode-file-aware`** — convert a detection's reported time positions from raw wall-clock seconds to the file's own NDF/DF timecode.

When the user asks to "add a tool check," "add a report section," or "make a detection's timecode file-aware," invoke the matching skill rather than re-deriving the steps.

---

## Repository Layout

```
JPC_AV_videoQC/
├── pyproject.toml              # Build config, dependencies, entry points
├── av_spex_launcher.py         # App launcher for DMG/frozen builds
├── avspex.spec                 # PyInstaller spec for DMG builds
├── .claude/skills/             # Claude Code skills for scaffolding work
├── developer_docs/             # Internal developer documentation
├── dev_tools/                  # Developer batch/calibration tools (not shipped)
├── docs/                       # Frame analysis process, step by step
├── tests/                      # pytest test suite
└── src/AV_Spex/                # Main package
    ├── av_spex_the_file.py     # CLI/GUI entry point, argument parsing
    ├── checks/                 # Per-tool check & analysis modules
    ├── config/                 # Bundled default JSON configs (+ mediaconch_policies/)
    ├── gui/                    # PyQt6 GUI modules
    ├── processing/             # Processing orchestration
    └── utils/                  # Shared utilities (config, logging, reports, imports)
```

See `developer_docs/project_tree.txt` for the full file-level tree. Key files are referenced inline in the sections below.

---

## External CLI Tool Dependencies

Installed separately (via Homebrew). Checked at startup in `utils/dependency_checker.py`; the CLI will not run if any is missing.

| Tool | Command | Purpose |
|------|---------|---------|
| FFmpeg | `ffmpeg` / `ffprobe` | Stream analysis, access file creation, stream hashing |
| MediaInfo | `mediainfo` | Container/stream metadata extraction |
| ExifTool | `exiftool` | Embedded metadata extraction |
| MediaConch | `mediaconch` | Policy-based conformance validation |
| QCTools | `qcli` | Per-frame video quality analysis |
| MKVToolNix | `mkvmerge` / `mkvextract` / `mkvpropedit` | Embedded stream fixity (MKV tags) |
| mkvalidator | `mkvalidator` | Matroska structure validation |

## Python Dependencies

Defined in `pyproject.toml` (the source of truth — read it rather than trusting a copy here). Notable: `PyQt6`, `numpy>=2`, `opencv-python-headless`, `scipy`, `matplotlib`, `plotly`, `lxml`.

---

## Configuration System

**Singleton `ConfigManager`** with JSON-backed, dataclass-typed configs. Full detail in `developer_docs/config-manager-documentation.md`.

### The configs

| Config key | Dataclass | JSON file | Purpose |
|------------|-----------|-----------|---------|
| `checks` | `ChecksConfig` | `checks_config.json` | Which tools run, fixity options, output options |
| `spex` | `SpexConfig` | `spex_config.json` | Expected metadata values for validation |
| `filename` | `FilenameConfig` | `filename_config.json` | Filename profile patterns |
| `signalflow` | `SignalflowConfig` | `signalflow_config.json` | Equipment signal chain profiles |
| `ffprobe` / `mediainfo` / `exiftool` | `*Config` | `*_config.json` | Custom expected-value profiles |

### Key methods

```python
config_mgr = ConfigManager()                          # Gets or creates the singleton
config_mgr.get_config('checks', ChecksConfig)         # Load, cache, return dataclass
config_mgr.update_config('checks', {...})             # Deep-merge dict update, auto-saves
config_mgr.replace_config_section('spex', 'filename_values.fn_sections', new_val)
config_mgr.save_config('checks', is_last_used=True)
config_mgr.refresh_configs()                          # Clear cache, force reload from disk
config_mgr.reset_config('checks', ChecksConfig)       # Delete last_used, reload defaults
```

### Critical patterns

- **File priority** (high→low): `last_used_<name>_config.json` in user config dir (`appdirs.user_config_dir("AVSpex", "NMAAHC")`) → bundled default in `src/AV_Spex/config/`. MediaConch policies: user policies dir → bundled `config/mediaconch_policies/`.
- **Always refresh before processing**: processing classes call `refresh_configs()` at init to pick up GUI changes. GUI may load config at module level; processing always refreshes.
  ```python
  class AVSpexProcessor:
      def __init__(self, signals=None):
          self.config_mgr = ConfigManager()
          self.config_mgr.refresh_configs()   # Essential — picks up latest GUI state
          self.checks_config = self.config_mgr.get_config('checks', ChecksConfig)
  ```
- **Boolean migration**: config values were historically `"yes"/"no"` strings; they are now native `bool`. `ConfigManager._migrate_yes_no_to_bool()` handles old JSON. **New code must use `True`/`False`.**
- **Default-value migration**: `duplicate_min_run_length` went from 2 to 1 in November 2026. `ConfigManager._migrate_duplicate_min_run_length()` rewrites a saved 2 to 1 on every load of the checks config and of custom checks profiles (imports included, since they are reloaded), because no GUI or CLI control ever set the value and every saved config carried the old default. Consequence: exactly 2 cannot be kept on purpose; 3 and up are left alone.
- **Update vs. replace**: use `update_config()` for partial/nested (deep-merge) updates; use `replace_config_section()` for wholesale replacement — required for filename and signalflow profiles, where a simpler replacement profile must not inherit leftover fields.

### Dataclasses (`utils/config_setup.py`)

All config dataclasses live here. Notable shapes:

- **`ChecksConfig`**: `outputs: OutputsConfig`, `fixity: FixityConfig`, `tools: ToolsConfig`, `validate_filename: bool`, `video_file_extension: str` (default `mkv`; for other containers the `MKV_ONLY_*` settings — stream fixity, mediatrace, mkvalidator — are forced off)
- **`OutputsConfig`**: `access_file`, `report`, `qctools_ext: str`, `frame_analysis: FrameAnalysisConfig`
- **`ToolsConfig`**: `exiftool/ffprobe/mediainfo/mediatrace/mkvalidator: BasicToolConfig`, `qctools`, `mediaconch`, `qct_parse: QCTParseToolConfig`, `clams_detection: ClamsDetectionConfig`
- **`BasicToolConfig`**: `check_tool: bool`, `run_tool: bool`
- **`QCTParseToolConfig`**: `run_tool`, `barsDetection`, `evaluateBars`, `thumbExport`, `audio_analysis`, `detect_clamped_levels`, `detect_chroma_phase_errors`, `detect_tone_leak`
- **`ClamsDetectionConfig`**: `run_tool: bool`, `bars: ClamsBarsParams`, `tone: ClamsToneParams`. Numeric tuning is JSON-only — the CLI only toggles `run_tool`.
- **`SpexConfig`**: `filename_values`, `mediainfo_values`, `exiftool_values`, `ffmpeg_values`, `mediatrace_values`, `qct_parse_values`, `active_profiles` (profile name last applied per domain, keyed `filename`/`mediainfo`/`exiftool`/`ffprobe`/`signalflow`; defaulted for old configs)

---

## Processing Pipeline

### Entry points

- **CLI**: `av_spex_the_file.main_cli()` → `run_cli_mode(args)` → `run_avspex(source_directories)`
- **GUI**: `av_spex_the_file.main_gui()` → `MainWindow` → `ProcessingWorker` (QThread) → `AVSpexProcessor`

### Flow (per directory) — `AVSpexProcessor.process_directories()`

1. **`dir_setup.initialize_directory()`** — find video file, create `{video_id}_qc_metadata/` dest dir
2. **`start_file_log()`** — begin per-file log in qc_metadata dir
3. **Fixity** (`process_fixity`): embed stream hash → validate stream hash → output checksum file → check fixity
4. **MediaConch** (`validate_video_with_mediaconch`): policy XML conformance check
5. **Metadata tools** (`process_video_metadata`): run exiftool, mediainfo, mediatrace, ffprobe, mkvalidator; compare against `SpexConfig` (mkvalidator reports its own verdict instead); return `metadata_differences` dict
6. **Output processing** (`process_video_outputs`): QCTools, qct-parse (with color bars detection), frame analysis, access file creation, HTML report
7. **`stop_file_log()`** — always runs via `try/finally`, even on cancel/error

### Analysis subsystems (summary — full detail in `developer_docs/processing-internals.md` and `developer_docs/architecture-notes.md`)

- **`analyze()` honours the `FrameAnalysisConfig` it is passed**; it falls back to the live config only when the argument is `None`.
- **A detector that could not run must not report `clean`**: "measured nothing" and "could not measure" are separate states (`status='unknown'`, `verification_available=False`), shown as amber warnings in the report. **Apply this to any new detector** — the broad `except` blocks here log and continue.
- **Dropped-sample detection scans the decoded audio** (`checks/audio_discontinuity.py`) for splices and digital-silence gaps. The spectrogram PNG and the A/V duration difference are for the report only and never drive the verdict.
- **Frame analysis is split across modules**: `frame_analysis.py` keeps the orchestrator (`EnhancedFrameAnalysis`) and the coupled border/signalstats/BRNG loop; detectors, bin profiling/gating/scoring, reporting and geometry helpers are separate modules in `checks/`.
- **Independent steps are `AnalysisStep` records** (bitplane, dropped-sample, duplicate-frame, video dropout) run by `_run_analysis_steps()`. Steps 3–6 stay hand-written because their order encodes calibration work.
- **Video dropout detection** (`checks/video_dropout_detection.py`): a tape-level flag for streak dropout, measured inside the analysis periods. Off by default and has no report section yet; background in `dev_tools/docs/video_dropout_study.md`.
- **Frame analysis** (`checks/frame_analysis.py`): three togglable sub-steps — border detection (`simple` fixed crop, `simple_border_pixels` default 25px / `sophisticated` brightness scan of well-exposed frames, tuned by the `sophisticated_*` fields and range-checked in the detector), BRNG out-of-range detection, and signalstats. The consensus head-bars end time and bars spans are passed in; `brng_skip_color_bars` gates their exclusion from the BRNG side only. Image/JSON outputs land in `{video_id}_qc_metadata/`, **not** `report_csvs/`. Signalstats and BRNG only sample a few fixed-length **analysis periods** (`analysis_period_count`/`analysis_period_duration`, default 6 × 30s), placed on the highest-scoring 10s bins (a composite of legality / impulsive / instability evidence, not BRNG density) and away from bars, black segments and stretches gated as holding no analyzable picture — see `developer_docs/analysis-period-selection.md`, and `docs/frame_analysis_process.md` for every threshold in order.
- **qct-parse** (`checks/qct_parse.py`, ~5000 lines): its own subsystem — walks the QCTools sidecar once and runs optional analyses, all flagged on `QCTParseToolConfig`. Entry: `run_qctparse(...)`. Sub-features: color bars detection (`detectBars`) + evaluation (`evalBars`), threshold tag checks (`analyzeIt`), thumbnail export (`printThumb`), audio analysis (clipping / channel imbalance / identical channels / audible-timecode LTC / dropout), clamped-levels detection, and chroma-phase-error detection. Derived from the open-source [qct-parse](https://github.com/FutureDays/qct-parse) project.
- **CLAMS detection** (`checks/bars_detection_clams.py`, `checks/tone_detection_clams.py`): independent of qct-parse (`clams_detection` config; `--enable-clams-detection`). SSIM-based bars detection + cross-correlation tone detection. Head-bars results from qct-parse and CLAMS are merged by an SSIM-arbitrated consensus in `process_qctools_output()` (constants at top of `processing_mgmt.py`; full logic in `developer_docs/processing-internals.md`). **SSIM uses a local scipy-based `structural_similarity()` — a verified bit-identical reimplementation of skimage's default 2D path; do not re-add `scikit-image`.**
- **QCTools report discovery**: `find_qctools_report()` (in `processing_mgmt.py`) searches `_qc_metadata/` and `_vrecord_metadata/` before generating a new report; an existing report skips the run-tool step.

---

## GUI Architecture

Full detail in `developer_docs/gui-documentation.md`. Never call GUI methods directly from a worker thread — all communication is via PyQt signals.

### Signal flow

```
MainWindow
  └─ creates ProcessingWindow
  └─ creates ProcessingWorker (QThread)
       └─ runs AVSpexProcessor
            └─ AVSpexProcessor emits ProcessingSignals
                 └─ MainWindowSignals handlers update ProcessingWindow UI
```

### Key classes

| Class | File | Role |
|-------|------|------|
| `MainWindow` | `gui/gui_main.py` | Top-level window; owns signals, tabs, worker |
| `MainWindowUI / Signals / Processing / Theme` | `gui/gui_main_window/` | Layout, signal handlers, worker lifecycle, theming |
| `ChecksTab` / `ChecksWindow` | `gui/gui_checks_tab/` | Checks config (`ProfileHandlers` nested class) |
| `SpexTab` / `SpexWindow` | `gui/gui_spex_tab.py` (shim), `gui/gui_spex_window.py` | Spex profile cards (`ProfileCard`/`DomainSpec` in `gui_spex_cards.py`, View dialog in `gui_spex_view_dialog.py`) |
| `ImportTab` / `ComplexTab` | `gui/` | Import/export, advanced checks |
| `ProcessingWindow` / `ConsoleTextEdit` | `gui/` | Status display; color-coded log output |
| `ProcessingWorker` | `processing/worker_thread.py` | QThread running `AVSpexProcessor` |
| `ProcessingSignals` | `gui/gui_signals.py` | All `pyqtSignal` definitions |
| `ThemeManager` / `ThemeableMixin` | `gui/gui_theme_manager.py` | Singleton light/dark detection; `style_*` methods |

### Notes

- **Signals** (`gui_signals.py`): `tool_started/completed`, `step_completed/failed`, `*_progress(...)`, `file_started`, `status_update`, `cancelled`, `error`, `completed`.
- **Theme**: `ThemeManager` singleton detects light/dark (PyQt6 palette / NSUserDefaults / `AVSPEX_THEME` env var). Components implement `ThemeableMixin`, call `setup_theme_handling()`, override `on_theme_changed(palette)`.
- **Disabled-state styling**: every widget with an explicit stylesheet color needs its own `:disabled` rule. Take the colors from `ThemeManager.disabled_colors()`, not the palette, and check under the real cocoa platform (offscreen hides the bug).
- **Custom-profile dialogs share `SectionedProfileDialog`** (`gui/gui_custom_profile_common.py`). ExifTool's `STYLED_FIELDS = False` and its own row layout are deliberate.
- **Default profile protection**: `PROTECTED_PROFILES` in `utils/config_setup.py`, enforced in `config_edit.save_*/delete_*_profile`; built-ins are re-seeded from the bundled JSON on every load.
- **Spex tab active profiles**: the applied profile name per domain is stored in `SpexConfig.active_profiles` (written via `config_edit.set_active_profile`, threaded through `apply_*_profile(..., profile_name=...)`); the cards show drift honestly via `config_edit.get_active_profile_state()` — there is no reverse-matching of values to profiles. `SpexTab.refresh()` is the single re-sync entry point (used by the Import tab); `SpexTab.set_signalflow_enabled()` is the MKV-gating hook (used by the Checks tab).
- After programmatic GUI updates, wrap dropdown changes in `widget.blockSignals(True/False)` to prevent recursive config updates.

---

## Checks Modules

Each module in `checks/` follows: receive sidecar path → parse (XML/JSON/CSV/text) → compare against the matching `SpexConfig` section → return a `differences` dict (or `None`), collected into `metadata_differences`.

| Tool | Runs via | Check/parse module |
|------|----------|--------------------|
| ExifTool | `run_tools.run_tool_command()` | `checks/exiftool_check.py` → `parse_exiftool()` |
| FFprobe | `run_tools.run_tool_command()` | `checks/ffprobe_check.py` → `parse_ffprobe()` |
| MediaInfo | `run_tools.run_tool_command()` | `checks/mediainfo_check.py` → `parse_mediainfo()` |
| MediaTrace | `run_tools.run_tool_command()` | `checks/mediatrace_check.py` → `parse_mediatrace()` |
| mkvalidator | `run_tools.run_tool_command()` | `checks/mkvalidator_check.py` → `parse_mkvalidator()` (no `SpexConfig` comparison) |
| MediaConch | `processing_mgmt.validate_video_with_mediaconch()` | `checks/mediaconch_check.py` |
| QCTools | `processing_mgmt.run_qctools_command()` | N/A (raw `.qctools.xml.gz`) |
| qct-parse | `checks/qct_parse.py` → `run_qctparse()` | parsed internally |
| Fixity | `checks/fixity_check.py`, `checks/embed_fixity.py` | internal |

**`ffprobe_check.py` format_name normalization**: FFprobe returns `"matroska,webm"` (comma) but the config stores `"matroska webm"` (space). A normalization step converts commas to spaces before comparison — be aware when editing ffprobe config/check code.

---

## CLI Reference

`av-spex --help` shows all flags by category; `developer_docs/cli-documentation.md` is the full reference. Most-used patterns:

```bash
av-spex [path/to/directory]
av-spex --gui                               # force GUI mode
av-spex -dr                                 # dry run (config changes only)

# Profiles
av-spex --profile {step1,step2,off,vendor}
av-spex -sn "JPC_AV_SVHS Signal Flow"       # signal flow profile (-pp signalflow to list)
av-spex -fn "JPC Filename Profile"          # filename profile (-pp to list)
av-spex -pp [all|spex|checks|...|signalflow] # print current config

# Named / imported expected-value profiles
av-spex --{exiftool,mediainfo,ffprobe}-profile "My Profile"
av-spex --{exiftool,mediainfo,ffprobe}-from-file path/to/output.json   # import + apply

# Config import/export
av-spex --export-config {all,spex,checks} --export-file output.json
av-spex --import-config config.json
av-spex --use-default-config
av-spex --export-mediaconch-policy [DEST]    # export current MC policy (bare→cwd, dir, or filename)

# Tool toggles
av-spex --on mediainfo.run_tool --off exiftool.run_tool
av-spex --mediaconch-policy /path/to/policy.xml

# qct-parse / CLAMS feature toggles (first four auto-enable qct_parse.run_tool)
av-spex --enable-audio-analysis {on,off}
av-spex --enable-clamped-levels {on,off}
av-spex --enable-chroma-phase-detection {on,off}
av-spex --enable-tone-leak-detection {on,off}
av-spex --enable-clams-detection {on,off}
av-spex --evaluate-bars-reference {detected,smpte,both}

# Frame analysis
av-spex --enable-{bitplane-check,border-detection,brng-analysis,signalstats,dropped-sample-detection,duplicate-frame-detection,video-dropout-detection} {on,off}
av-spex --frame-borders {simple,sophisticated}
av-spex --frame-border-pixels 25
av-spex --frame-no-colorbar-skip

# Output settings
av-spex --access-trim-color-bars {on,off}
av-spex --access-crop-borders {on,off}      # requires --access-crop-to-480 on
av-spex --access-crop-to-480 {on,off}       # NTSC 720x480 vs native 720x486
av-spex --access-exclude-flagged-audio {on,off}  # default off; drop silent/LTC channel, dual-mono from good channel; needs --enable-audio-analysis
av-spex --qctools-ext {qctools.xml.gz,qctools.mkv}

# Fixity hash algorithms
av-spex --checksum-algorithm {md5,sha256}       # whole-file fixity
av-spex --stream-hash-algorithm {md5,sha256}    # embedded stream fixity
```

Tuning params not settable from the CLI (sophisticated border params, analysis-period duration/count, duplicate `min_run_length` — default 1, a single repeated frame, since Nov 2026; the QCTools report's first frame is never a candidate — CLAMS numerics) live only in the JSON configs — edit the saved config or use the GUI.

**CLI guardrails**: `--access-crop-borders on` requires `--access-crop-to-480 on` (else `crop_borders` is forced off with a warning). `--enable-audio-analysis`, `--enable-clamped-levels`, `--enable-chroma-phase-detection`, and `--enable-tone-leak-detection` all auto-enable `qct_parse.run_tool` (with a warning), since those only run inside `run_qctparse()`. `--access-exclude-flagged-audio on` without `qct_parse.audio_analysis` only warns (no forcing) — the option silently includes all audio when analysis findings are missing.

**Predefined profiles** (`utils/config_edit.py`): `step1` (run+check exiftool/ffprobe/mediainfo/mediatrace/mkvalidator, plus mediaconch; embed+output fixity), `step2` (qctools + qct-parse bar detection/evaluate/thumb export, audio analysis, clamped levels, chroma phase; mediaconch; check-only on the step1 metadata sidecars; CLAMS bars/tone detection; frame analysis with bit-plane check + border/BRNG/signalstats; validate fixity; generate report), `vendor` (run without checking exiftool/ffprobe/mediainfo/mediatrace; mediaconch; embed stream fixity; report + console PDF), `off` (all tools off).

---

## Outputs

For each processed input directory `{video_id}/`:

- **`{video_id}_qc_metadata/`** — per-tool sidecars (`*_exiftool_output.json`, `*_mediainfo_output.json`, `*_ffprobe_output.txt`, `*_mediatrace_output.xml`, `*_mkvalidator_output.txt`, `*_mediaconch_output.csv`), the QCTools report (`.qctools.xml.gz` / `.qctools.mkv`), the per-stream audio stats sidecar (`.audio_stats.xml.gz` — only for multi-stream inputs with audio analysis on; reused on re-runs only if it carries the current `SIDECAR_VERSION` marker, otherwise regenerated), the fixity file, the fixity summary (`{video_id}_fixity_summary.json` — structured results of the whole-file and stream fixity steps, consumed by the report's Fixity section), the per-file log, the console PDF (`{video_id}_avspex_console.pdf` — GUI only, when `outputs.save_console_pdf` is on; overwritten each run, unlike the appending `.log`), **and frame-analysis outputs** (`_enhanced_frame_analysis.json`, `_border_detection.jpg`, `brng_thumbnails/`, and `{video_id}_dropped_samples/` with `G1_waveform.png` / `G1_clip.flac` for gaps and `S1_…` for splices, only when dropped samples are found).
- **`{video_id}_report_csvs/`** — only created when `outputs.report` is True. Holds most qct-parse and CLAMS sidecars:
  - Color bars: `qct-parse_colorbars_durations.csv` (consumed by frame analysis & access file), `qct-parse_colorbars_values.csv`, `qct-parse_colorbars_eval_{summary,failures}.csv`, plus `qct-parse_colorbars_eval_smpte_{summary,failures}.csv` when `evaluateBarsReference` is `both` (their presence switches the report to a detected/SMPTE toggle)
  - Threshold tags & thumbnails: `ThumbExports/`
  - Audio (if enabled): `qct-parse_audio_clipping.csv`, `qct-parse_channel_imbalance.csv`, `qct-parse_identical_channels.csv`, `qct-parse_audible_timecode.csv`, `qct-parse_audio_dropout.csv`
  - Clamped levels (if enabled): `qct-parse_clamped_levels.csv`, `qct-parse_clamped_traces.csv`
  - Chroma phase (if enabled): `qct-parse_chroma_phase_{summary,events}.csv`, `ChromaPhaseThumbs/` (kept separate from `ThumbExports/`)
  - Tone leak (if enabled): `qct-parse_tone_leak_{summary,events}.csv` — detects 1 kHz reference-tone crosstalk; reads decoded PCM (ffmpeg pipe) per stream/channel, not the QCTools XML
  - CLAMS (if enabled): `clams_bars_colorbars_durations.csv`, `{video_id}_clams_bars_ssim_scores.csv`, `clams_tone_detection_durations.csv`
- **`{video_id}_avspex_report.html`** — the HTML report.
- **`{video_id}_vrecord_metadata/`** — if vrecord metadata present, moved here.

Application-level logs (`get_log_directory()` in `utils/log_setup.py`) go in a date-stamped subdirectory, and the root depends on `sys.frozen`: from source it's `logs/YYYY-MM-DD/YYYY-MM-DD_HH-MM-SS_AVSpex.log` at the project root; in the frozen app it's `~/Library/Logs/AVSpex/YYYY-MM-DD/`.

---

## Testing

```bash
pytest
pytest tests/test_specific_file.py
```

`tests/` holds one suite per module (~1,970 tests, about 15 seconds to run). `conftest.py` carries the shared fixtures.

**GUI tests**: `test_gui_custom_dialogs.py` covers the three custom-profile dialogs. There is no `pytest-qt` dependency — `conftest.py` provides a session-scoped `qapp` fixture (offscreen platform) and a `silent_dialogs` fixture that stubs `QMessageBox` so a validation failure cannot block the run. The `qapp` fixture sets `QT_PLUGIN_PATH` from the installed PyQt6 itself; without it Qt cannot load even the offscreen platform and **aborts the interpreter** rather than raising. Do not assert on palette or styling under offscreen — macOS reports a different palette there than under cocoa.

---

## Branch & Release Workflow

- Feature branches `feature/[something]` → merge to `develop`; test on `develop`; when stable, merge to `main`.
- After merging to `main`, create a version tag — triggers GitHub Actions to build and publish a release.

## Code Style

No linting/formatting tools are configured. Follow the style of the surrounding code.

## Development & Build

```bash
pip install .        # standard install
pip install -e .     # editable/dev install
```

- **Build DMG**: PyInstaller via `developer_docs/build_avspex_dmg.sh` and `avspex.spec`. GitHub Actions in `.github/` build Intel + Apple Silicon and notarize. The **Build macOS App** workflow (`macos-app-build.yml`) builds just the unsigned app via `workflow_dispatch` (produces `.tar.gz` artifacts; respects the selected branch).
- **Homebrew**: `brew tap JPC-AV/AV-Spex && brew install av-spex`.
- **Bundle size** (details in `developer_docs/architecture-notes.md`): `avspex.spec` prunes unreachable binaries. Module `excludes` are risky (a lazily imported one passes CI and fails at runtime); verify any framework removal with `otool -L` against a real build.

---

## Common Patterns & Conventions

- **Adding a tool check** → use the **`new-tool-check`** skill.
- **Adding a report section** → use the **`new-report-section`** skill. (`find_report_csvs()` returns a `ReportArtifacts` dataclass, so a new sidecar is a field plus a lookup-table row; the skill walks the rest.)
- **Adding a custom profile type**: follow the FFprobe/MediaInfo/ExifTool pattern — profile dataclass in `config_setup.py`, JSON config in `config/`, a `ProfileDomain` entry in `config_edit.PROFILE_DOMAIN_REGISTRY`, an `ImportSpec` in `utils/{tool}_import.py`, and a `SectionedProfileDialog` subclass in `gui/gui_custom_{tool}.py`, wired into `gui/gui_import_tab.py`.
- **Logging**: log levels (`debug`/`info`/`warning`) primarily control output **color** in the terminal/GUI console, not traditional severity filtering. Noisy lines are commented out rather than filtered.
- **Frozen app paths**: when frozen (DMG/PyInstaller), `sys.frozen is True` and `sys._MEIPASS` holds the bundle dir. `ConfigManager.__new__` handles this — never hardcode paths.
- **Per-file logging**: `start_file_log()` / `stop_file_log()` in `utils/log_setup.py` add/remove a `FileHandler`. Always wrapped in `try/finally` in `AVSpexProcessor.process_single_directory()` to guarantee cleanup on cancel/error.

---

## Known Architecture Notes (non-obvious gotchas)

These are the rules. The reasons and evidence are in `developer_docs/architecture-notes.md`; read the matching entry before changing that code.

- **Singleton shared state**: `ConfigManager._configs` is a class-level dict shared by every `ConfigManager()` caller. Processing classes must `refresh_configs()` at init to avoid stale GUI state.
- **Head-bars consensus is a pure function**: `processing_mgmt.merge_head_bars_consensus()`. `None` from its `region_is_bars` arbiter means "not enough evidence" and **must not be read as rejection**.
- **Period ranking is a composite score, not BRNG density** (`bin_scoring.score_bins()`). It says where the worst of *this* tape is; **never show it to a user as severity**. YDIF and cropdetect are deliberately unscored.
- **Period placement covers the evidence and respects the content start**: every period is clamped to `effective_start`; an empty `results['period_evidence']` entry means it was placed where nothing scored.
- **Avoid segments must go through `merge_avoid_segments()`**: the period validators sum per-segment overlap, so duplicated spans double-count. Unanalyzable spans come from `bin_suitability.assess_bins()`, whose thresholds are pinned in `tests/test_bin_suitability.py`.
- **Use the bars consensus, not qct-parse's raw "head" label**: BRNG, signalstats, duplicate-frame, chroma phase and the bars evaluation all skip the confirmed spans; access-file trimming uses only the head end time; audio-dropout suppression uses the *union* of raw and consensus regions. A demoted head claim means no trim and no skip.
- **Frame-analysis report renderers own their anchors**: `generate_frame_analysis_html()` calls one renderer per section; the TOC reads the `section-*` anchors back from the markup, so a renderer must not emit another's.
- **`write_html_report()` runs three phases**: `_gather_report_inputs()` → `_build_section_html()` → assembly. The first two return `None` when cancelled and the caller must stop. A new section needs a `ReportPieces` field and an `add_section(...)` call.
- **Report body and TOC come from one list** of `ReportSection`s; there is no separate TOC to update.
- **Report sidecar discovery is one function**, `find_report_csvs()`. In `_QCT_PARSE_SIDECARS` the **first matching fragment wins**, so order the more specific one first.
- **qct-parse / CLAMS internals** (`detectBars` thresholds & `relaxed` flag, `evalBars` median-of-detected-bars evaluation thresholds, `make_color_bars_graphs` three-input contract, `print_color_bar_values` column naming, combined bars/tone pipeline ordering): see `developer_docs/processing-internals.md`.
- **All ffprobe property probing goes through `utils/ffprobe_probe.py`** (returns `None` on failure). **Use JSON output, never `-of csv`** — side data adds a trailing separator that breaks parsing.
- **Time *positions* shown to the user = file timecode, not wall-clock seconds**: QCTools `pkt_*` values are real seconds; an NLE shows the file's NDF/DF timecode (NDF drifts ~3.6s/hour behind wall time, plus a start-TC offset), so raw seconds look "ahead of the NLE, growing with runtime" — not a bug. Use `qct_parse._tc_format_timecode()` (+ `_get_video_frame_rate` / `_get_video_start_timecode` / `_tc_parse_start_timecode`), as the audible-timecode path does. `dts2ts()` still emits the drifting raw-seconds form. Durations can stay elapsed seconds. To convert an existing detection, use the **`make-timecode-file-aware`** skill. See `developer_docs/processing-internals.md` → qct-parse gotchas.
- **Multi-stream audio analysis reads a generated sidecar** (`checks/audio_stream_stats.py`), not the QCTools report, which only carries a downmix. If generation fails, audio analysis is skipped.
- **Console PDF export has a hard length ceiling** in Qt, which truncates silently. Keep `CONSOLE_PDF_RESOLUTION` and the `.txt` sibling; if the ceiling is hit again, print in chunks rather than lowering the resolution.
- **4-channel MXF audio handling is only partially verified**: exclusion needs every extra channel positively flagged silent, otherwise all audio is kept. Untested on real broadcast-deck MXFs.
