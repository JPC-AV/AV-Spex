---
name: new-tool-check
description: Scaffold a new metadata tool check in AV Spex. Use when the user wants to add a new external tool (e.g. another CLI metadata extractor) to the per-video check pipeline — wires up the dataclass field, default JSON, parse module, processing registration, GUI checkbox, and CLI toggle support. Trigger phrases include "add a new tool check", "wire up a new metadata tool", "integrate <toolname> into the pipeline".
---

# Add a New Tool Check to AV Spex

This skill wires a new external metadata tool into AV Spex's per-video check pipeline. The result is a tool that:

- Has `run_tool` / `check_tool` flags in `ChecksConfig.tools`
- Runs via `run_tools.run_tool_command()` and produces a sidecar in `{video_id}_qc_metadata/`
- Parses that sidecar and compares against `SpexConfig`, returning a `differences` dict
- Has a GUI checkbox on the Checks tab
- Appears as its own step in the processing window and is checked off when it runs
- Is toggleable from the CLI via `--on <tool>.run_tool` / `--off <tool>.check_tool`

## Before starting — ask the user

Get these answers before touching files:

1. **Tool name** (lowercase, used as the key everywhere — e.g. `mediainfo`, `exiftool`). Must be a single token, no spaces or hyphens. This will become the attribute name on `ToolsConfig` and the dict key in `checks_config.json`.
2. **Output format** — JSON, XML, CSV, or plain text? Affects how `parse_<tool>()` is written.
3. **Shell command** to invoke it (or whether it's already wired into `run_tools.run_tool_command()`).
4. **Which SpexConfig section** holds the expected values to compare against (`mediainfo_values`, `exiftool_values`, `ffmpeg_values`, `mediatrace_values`, or a new section). If new, ask whether to add it to `SpexConfig` now or defer.
5. **Field shape** — does the tool fit `BasicToolConfig` (just `check_tool`/`run_tool`)? Or does it need extra fields (like `qct_parse` does)? If extra fields, capture them.

Don't proceed until these are clear. The dataclass shape and the SpexConfig section are the two decisions that ripple through every later step.

## The edits

Refer to `src/AV_Spex/checks/exiftool_check.py` and the `exiftool` entries elsewhere as the canonical reference — it's the simplest existing example of this pattern. Use `<tool>` as a placeholder for the user's tool name throughout.

### 1. Dataclass field — `src/AV_Spex/utils/config_setup.py`

Add the new field to `ToolsConfig`:

```python
@dataclass
class ToolsConfig:
    exiftool: BasicToolConfig
    ffprobe: BasicToolConfig
    mediaconch: MediaConchConfig
    mediainfo: BasicToolConfig
    mediatrace: BasicToolConfig
    qctools: QCToolsConfig
    qct_parse: QCTParseToolConfig
    mkvalidator: BasicToolConfig
    <tool>: BasicToolConfig          # ← new
    clams_detection: ClamsDetectionConfig = field(...)
```

Keep it positional (no default) and place it before fields that have `default_factory`. If the tool needs more than `check_tool`/`run_tool`, define a new `@dataclass` (model it on `QCTParseToolConfig`) and use that type instead of `BasicToolConfig`.

Also update the default `ToolsConfig(...)` constructor inside `ChecksProfile` so the new field is set when a custom profile is built without one. The predefined profiles (`profile_step1`, `profile_step2`, `profile_allOff`, `profile_vendor` in `utils/config_edit.py`) each list the tools too: add the new one to all four, or applying a profile leaves its last setting in place.

If the tool only works on Matroska, also add it to `MKV_ONLY_TOOLS` in `config_setup.py`.

### 2. Default JSON — `src/AV_Spex/config/checks_config.json`

Add the tool under `"tools"`:

```json
"<tool>": {
  "check_tool": false,
  "run_tool": false
}
```

Match the boolean style (native `true`/`false`, not `"yes"`/`"no"` — see CLAUDE.md "Boolean migration").

### 3. Parse module — `src/AV_Spex/checks/<tool>_check.py`

Create a new file. Function signature must be `parse_<tool>(file_path)` and must return either `None` (everything matches) or a `dict` of `{key: [actual_value, expected_value]}`. Pattern from `exiftool_check.py`:

```python
import json
from AV_Spex.utils.config_manager import ConfigManager
from AV_Spex.utils.config_setup import SpexConfig
from AV_Spex.utils.log_setup import logger

config_mgr = ConfigManager()

def parse_<tool>(file_path):
    config_mgr.refresh_configs()
    spex_config = config_mgr.get_config('spex', SpexConfig)
    expected = spex_config.<section>_values   # e.g. mediainfo_values

    # 1. read & parse file_path according to the tool's format
    # 2. walk expected fields and compare against parsed values
    # 3. collect mismatches into a differences dict
    differences = {}
    # ... compare ...
    return differences if differences else None
```

Watch for format quirks similar to `format_name` normalization in `ffprobe_check.py` (FFprobe returns `"matroska,webm"` but the config stores `"matroska webm"`). If the tool has any analogous output normalization, do it before comparison.

### 4. Register the parse function — `src/AV_Spex/processing/processing_mgmt.py`

Three edits in this file:

a. **Import** near the top:
```python
from AV_Spex.checks.<tool>_check import parse_<tool>
```

b. **Register** in the `parse_functions` dict inside `check_tool_metadata()`:
```python
parse_functions = {
    'exiftool': parse_exiftool,
    'mediainfo': parse_mediainfo,
    'mediatrace': parse_mediatrace,
    'ffprobe': parse_ffprobe,
    'mkvalidator': parse_mkvalidator,
    '<tool>': parse_<tool>,        # ← new
}
```

c. **Add to the metadata tools list** inside `process_video_metadata()`:
```python
tools = ['exiftool', 'mediainfo', 'mediatrace', 'ffprobe', 'mkvalidator', '<tool>']
```

That list is what drives `run_tools.run_tool_command(tool, ...)` followed by `check_tool_metadata(tool, ...)` in the per-video loop.

### 5. `run_tools.run_tool_command()` wiring — `src/AV_Spex/processing/run_tools.py`

Make sure `run_tool_command` knows how to invoke the new tool, write its sidecar to `{destination_directory}/{video_id}_<tool>_output.<ext>`, and return that path. If the user said the tool is already wired in, verify the branch exists; otherwise add one modelled on the existing `exiftool` / `mediainfo` branches. Add its sidecar extension to `_get_file_extension()` (the default is `txt`).

Add the command to `utils/dependency_checker.py` as well: the `DependencyInfo` lists and `required_commands` in `cli_deps_check()`. A command in `required_commands` stops the CLI from running when it is missing.

### 6. GUI checkbox — `src/AV_Spex/gui/gui_checks_tab/gui_checks_window.py`

Add a checkbox pair (`run_tool` + `check_tool`) for the new tool. Match the layout of the existing tool rows — typically two `QCheckBox` widgets that read from / write back to `checks_config.tools.<tool>.run_tool` and `.check_tool` via `ConfigManager().update_config('checks', {...})`. Connect their `stateChanged` signals to handler methods that follow the same pattern as the existing exiftool/mediainfo handlers.

If the Checks tab builds its basic-tool rows from a list (e.g. `basic_tools = ['exiftool', 'ffprobe', 'mediainfo', 'mediatrace', 'mkvalidator']`) and the connect-signals / load-config loops iterate over that, just append `'<tool>'` to the list — the checkbox, signal wiring, and config load are then all handled generically. Override only the per-tool description text if the generic "against expected Spex" wording doesn't fit (e.g. a validator that doesn't compare against `SpexConfig`).

### 7. Processing window step list — `gui/gui_processing_window.py` + `processing/avspex_processor.py`

So the tool appears as its own row in the processing window and is checked off when it runs, make three edits:

a. **Add the step item** in `populate_steps_list()` (`gui_processing_window.py`), alongside the other metadata tools:
```python
<tool>_cfg = getattr(checks_config.tools, '<tool>', None)
if <tool>_cfg and (<tool>_cfg.run_tool or <tool>_cfg.check_tool):
    self._add_step_item("<Step Label>")
```

b. **Emit `step_completed`** in `avspex_processor.py` — add the tool to the `tools_to_signal` list (emitted after the metadata batch runs):
```python
tools_to_signal = [
    ('mediainfo', 'Mediainfo'),
    ('mediatrace', 'Mediatrace'),
    ('exiftool', 'Exiftool'),
    ('ffprobe', 'FFprobe'),
    ('mkvalidator', 'mkvalidator'),
    ('<tool>', '<Step Label>'),    # ← new
]
```

c. **Add to the metadata gate** in `avspex_processor.py` — add the tool to the `tools_to_check` list that decides whether `process_video_metadata()` runs at all:
```python
tools_to_check = ['mediainfo', 'mediatrace', 'exiftool', 'ffprobe', 'mkvalidator', '<tool>']
```
Without this, enabling *only* the new tool (all classic tools off) silently skips the metadata batch and the tool never runs.

This gate change also breaks `tests/test_avspex_processor.py` unless you update its `_make_checks_config()` helper: it builds a `MagicMock` config and sets each metadata tool's `check_tool`/`run_tool` to `False` in a loop (`for tool in ("mediainfo", "mediatrace", "exiftool", "ffprobe", "mkvalidator"): ...`). Add `'<tool>'` to that loop — otherwise its flags are truthy MagicMock auto-attributes and the gate tests (e.g. `test_no_metadata_tools_skips_process_video_metadata`) fail. The parametrized `test_any_metadata_tool_triggers_process_video_metadata` is a good place to add the tool too.

**Two things that bite here:**
- `<Step Label>` must match (case-insensitively) the payload in step b — `mark_step_complete()` matches the list item by its label text. Use the same string in `_add_step_item(...)` and `tools_to_signal`.
- "Complete" is emitted after `process_video_metadata()` returns when the tool is enabled — same as the other metadata tools, **not** gated on the tool's individual success. That's the established pattern; only diverge if the user explicitly wants a verified-success checkmark.

### 8. CLI toggle — `src/AV_Spex/utils/config_edit.py`

**Usually nothing to add.** `update_tool_setting()` has a generic `else` branch that already handles any tool with standard `check_tool` / `run_tool` fields — `av-spex --on <tool>.run_tool` will work as soon as the dataclass field exists.

**Add a new elif branch only if** the tool has non-standard fields (like `qct_parse` does). Model on the existing `elif tool_name == 'qct_parse':` block — validate the field name against an explicit allowlist and reject anything else with a warning.

## After the edits — verify

Run these checks before reporting done:

```bash
# 1. Sanity-check imports and dataclass shape
python -c "from AV_Spex.utils.config_setup import ChecksConfig, ToolsConfig; from AV_Spex.utils.config_manager import ConfigManager; print(ConfigManager().get_config('checks', ChecksConfig).tools.<tool>)"

# 2. Run the test suite
pytest

# 3. CLI smoke test — should not error and should print the new tool's section
av-spex --on <tool>.run_tool --on <tool>.check_tool
av-spex -pp checks,tools
```

For frame-by-frame manual verification, run `av-spex -dr <some_test_dir>` (dry run — config changes only, no processing) and confirm the tool shows up in the printed config without errors.

To verify the processing-window step, run the GUI (relaunch it — an editable install doesn't hot-reload a running process), enable the tool's Run/Check boxes, and confirm a `<Step Label>` row appears in the steps list and flips from `⬜` to `✅` after a run.

## Things to avoid

- Don't write `"yes"`/`"no"` strings for the new booleans. Native `true`/`false` only.
- Don't hardcode paths in the parse module — accept `file_path` as an argument and use `ConfigManager()` for any config access.
- Don't call `ConfigManager()` at module import time *and* rely on its state being fresh — call `config_mgr.refresh_configs()` inside `parse_<tool>()` so it picks up any GUI changes (this is the same pattern AVSpexProcessor follows in its `__init__`).
- Don't add a dedicated CLI flag for the on/off toggle unless the tool needs non-standard field handling — `--on`/`--off` is generic.
- Don't return an empty dict from `parse_<tool>()` to mean "no differences" — return `None`. Empty dicts get treated as truthy elsewhere.
- Don't surface a media time **position** to the user as raw `HH:MM:SS.ssss` wall-clock seconds (rare for a metadata check, but applies if your tool reports event timestamps). NTSC NDF timecode drifts ~3.6 s/hour behind wall time plus any start-TC offset, so raw seconds won't match the user's NLE. Use `qct_parse._tc_format_timecode()` with the ffprobe-derived fps / start-TC / drop-frame inputs (`_get_video_frame_rate`, `_get_video_start_timecode`, `_tc_parse_start_timecode`); `dts2ts()` is the older drifting raw-seconds form. See `developer_docs/processing-internals.md` → qct-parse gotchas.

## Optional follow-ups (only if the user asks)

- Add the tool's output to the HTML report (`src/AV_Spex/utils/generate_report.py`)
- Add a custom expected-values profile system (see CLAUDE.md "Adding a custom profile type" for the FFprobe/MediaInfo/ExifTool template)
- Add a unit test in `tests/test_<tool>_check.py` modelled on `test_exiftool_check.py`
