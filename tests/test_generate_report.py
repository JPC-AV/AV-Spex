"""Tests for utils.generate_report.

Module is large (4993 LOC) and most of it is HTML/CSV scaffolding for the
final report. This file covers the pure-logic helpers and small subprocess
wrappers; the big section-renderers (make_*_html, generate_*_html) are not
directly tested because they're long string-builders that depend on heavy
fixture inputs and are exercised end-to-end in real runs.

Coverage:
* csv_to_html_table — header + body, mismatch styling, fail/pass styling, error fallback
* read_text_file — UTF-8 + latin-1 fallback + missing-file
* prepare_file_section — empty-path branch + delegation
* image_to_data_uri — base64 encoding + missing-file empty fallback
* parse_timestamp — valid + malformed → placeholder tuple
* parse_profile — prefix mapping + default
* find_qct_thumbs — filename parsing into sorted dict
* find_report_csvs — directory scanning into the ReportArtifacts dataclass
* read_xml_file — UTF-8 + latin-1 fallback + missing-file
* _get_video_duration / _get_audio_channel_count — ffprobe wrappers
* _build_waveform_filter — mono / stereo / multi-channel filter graph
* _imbalance_status_colors — characterization → (text, bg, border)
* _parse_bars_durations_csv — qct-parse + CLAMS row schemas
* _parse_tone_detection_csv — present + empty + malformed
* _seconds_to_display — sub-hour + multi-hour
* _extract_frame_at — ffmpeg seek-then-decode command construction
"""

import csv
import dataclasses
import re
import textwrap
import os
import subprocess
from base64 import b64decode
from unittest.mock import MagicMock, patch

import pytest

from AV_Spex.utils import generate_report as gr
from AV_Spex.utils import ffprobe_probe


# ===========================================================================
# Section 1 — csv_to_html_table
# ===========================================================================

def _write_csv(path, rows):
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerows(rows)


def test_csv_to_html_table_renders_header_and_body(tmp_path):
    csv_path = tmp_path / "data.csv"
    _write_csv(csv_path, [
        ["A", "B"],
        ["1", "2"],
        ["3", "4"],
    ])
    html = gr.csv_to_html_table(str(csv_path))
    assert "<table>" in html and "</table>" in html
    assert "<th>A</th>" in html and "<th>B</th>" in html
    assert "<td>1</td>" in html and "<td>2</td>" in html


def test_csv_to_html_table_check_fail_styles_pass_and_fail(tmp_path):
    csv_path = tmp_path / "data.csv"
    _write_csv(csv_path, [
        ["Field", "Result"],
        ["x", "pass"],
        ["y", "fail"],
    ])
    html = gr.csv_to_html_table(str(csv_path), check_fail=True)
    assert 'class="cell-match">pass' in html
    assert 'class="cell-mismatch">fail' in html


def test_csv_to_html_table_style_mismatched_marks_diff_columns(tmp_path):
    """When cols 1 and 2 differ, col 2 gets cell-match and col 3 gets cell-mismatch."""
    csv_path = tmp_path / "data.csv"
    _write_csv(csv_path, [
        ["Field", "Expected", "Actual", "Note"],
        ["fps",   "29.97",   "29.97",  "ok"],   # match → no styling on cols 2/3
        ["fmt",   "FFV1",    "H264",   "diff"], # mismatch → col 2 is match-color, col 3 is mismatch-color
    ])
    html = gr.csv_to_html_table(str(csv_path), style_mismatched=True)
    # The "ok" row should have plain cells
    assert "<td>29.97</td>" in html
    # The mismatched row uses the match/mismatch CSS classes
    assert 'class="cell-match">H264' in html
    assert 'class="cell-mismatch">diff' in html


def test_csv_to_html_table_empty_value_in_actual_skips_mismatch_styling(tmp_path):
    """If row[2] is empty, the row is treated as 'no actual value' and skips the diff styling."""
    csv_path = tmp_path / "data.csv"
    _write_csv(csv_path, [
        ["Field", "Expected", "Actual", "Note"],
        ["fmt",   "FFV1",    "",       "missing"],
    ])
    html = gr.csv_to_html_table(str(csv_path), style_mismatched=True)
    # Plain <td> for the missing-actual row
    assert 'class="cell-mismatch"' not in html
    assert 'class="cell-match"' not in html


def test_csv_to_html_table_falls_back_to_latin1_on_decode_error(tmp_path):
    """latin-1 fallback should be used when UTF-8 fails."""
    csv_path = tmp_path / "data.csv"
    csv_path.write_bytes(b"Header\n\xe9\n")  # \xe9 is invalid UTF-8 start byte for a single byte
    html = gr.csv_to_html_table(str(csv_path))
    # Header rendered; é-character (latin-1 0xe9) shows up in the body
    assert "<th>Header</th>" in html


def test_csv_to_html_table_missing_file_returns_error_paragraph():
    html = gr.csv_to_html_table("/no/such/file.csv")
    assert "<p>Error processing CSV file:" in html


# ===========================================================================
# Section 1b — make_mkvalidator_html / _read_mkvalidator_summary
# ===========================================================================

def _write_mkvalidator_summary(path, verdict, error_count=0, wrn0c2=0):
    path.write_text(
        f"{verdict}\n\n"
        f"Errors (ERR): {error_count}\n"
        f"WRN0C2 non-incrementing cluster timecode warnings: {wrn0c2}\n"
        f"Other warnings: 0\n"
    )


def test_read_mkvalidator_summary_valid(tmp_path):
    p = tmp_path / "s.txt"
    _write_mkvalidator_summary(p, "mkvalidator 0.6.0: the file appears to be valid")
    verdict, is_valid, errors = gr._read_mkvalidator_summary(str(p))
    assert is_valid is True and errors == 0
    assert "appears to be valid" in verdict


def test_read_mkvalidator_summary_invalid_by_verdict(tmp_path):
    p = tmp_path / "s.txt"
    _write_mkvalidator_summary(p, "mkvalidator 0.6.0: the file is not valid")
    _, is_valid, _ = gr._read_mkvalidator_summary(str(p))
    assert is_valid is False


def test_read_mkvalidator_summary_invalid_by_error_count(tmp_path):
    p = tmp_path / "s.txt"
    # Verdict reads valid but ERR errors were reported -> not valid.
    _write_mkvalidator_summary(p, "mkvalidator 0.6.0: the file appears to be valid", error_count=2)
    _, is_valid, errors = gr._read_mkvalidator_summary(str(p))
    assert is_valid is False and errors == 2


def test_make_mkvalidator_html_valid_with_warnings(tmp_path):
    summary = tmp_path / "JPC_AV_TEST_mkvalidator_summary.txt"
    _write_mkvalidator_summary(summary, "mkvalidator 0.6.0: the file appears to be valid", wrn0c2=2)
    csv_path = tmp_path / "JPC_AV_TEST_mkvalidator_clusters.csv"
    _write_csv(csv_path, [
        ["cluster_index", "byte_offset"],
        ["1", "710818"],
        ["2", "74886584"],
    ])
    html = gr.make_mkvalidator_html(str(summary), str(csv_path))
    assert html is not None
    # Verdict is the focus: a green "Valid" status.
    assert "Valid" in html and "#1f7a4d" in html
    # WRN0C2 warnings table follows, with the byte offsets and a narrow wrapper.
    assert "<strong>2</strong>" in html and "WRN0C2" in html
    assert "710818" in html and "74886584" in html
    assert "max-width: 320px" in html


def test_make_mkvalidator_html_adds_approx_timecode_column(tmp_path, monkeypatch):
    summary = tmp_path / "JPC_AV_TEST_mkvalidator_summary.txt"
    _write_mkvalidator_summary(summary, "mkvalidator 0.6.0: the file appears to be valid", wrn0c2=2)
    csv_path = tmp_path / "JPC_AV_TEST_mkvalidator_clusters.csv"
    _write_csv(csv_path, [
        ["cluster_index", "byte_offset"],
        ["1", "500"],
        ["2", "1000"],
    ])
    video = tmp_path / "v.mkv"
    video.write_bytes(b"x")  # must exist for the mapper's isfile check

    # file_size=1000, duration=100s -> offset 500 = 50.0s, offset 1000 = 100.0s.
    monkeypatch.setattr(gr.os.path, "getsize", lambda p: 1000)
    monkeypatch.setattr(gr, "_get_video_duration", lambda p: 100.0)
    from AV_Spex.checks import qct_parse as qp
    monkeypatch.setattr(qp, "_get_video_frame_rate", lambda p: 30.0)
    monkeypatch.setattr(qp, "_get_video_start_timecode", lambda p: None)

    html = gr.make_mkvalidator_html(str(summary), str(csv_path), str(video))
    assert "Approx. timecode" in html
    # 50.0s @ 30fps NDF, no start offset -> 00:00:50:00 ; 100.0s -> 00:01:40:00
    assert "00:00:50:00" in html
    assert "00:01:40:00" in html
    # Wider table to fit the third column.
    assert "max-width: 460px" in html


def test_make_mkvalidator_html_no_video_path_omits_timecode_column(tmp_path):
    summary = tmp_path / "JPC_AV_TEST_mkvalidator_summary.txt"
    _write_mkvalidator_summary(summary, "mkvalidator 0.6.0: the file appears to be valid", wrn0c2=1)
    csv_path = tmp_path / "JPC_AV_TEST_mkvalidator_clusters.csv"
    _write_csv(csv_path, [["cluster_index", "byte_offset"], ["1", "500"]])

    # No video_path -> no timecode column header (the methodology blurb still
    # mentions the column by name, so check for the <th> specifically), narrow table.
    html = gr.make_mkvalidator_html(str(summary), str(csv_path), None)
    assert ">Approx. timecode</th>" not in html
    assert "max-width: 320px" in html


def test_make_mkvalidator_html_valid_no_warnings(tmp_path):
    summary = tmp_path / "JPC_AV_TEST_mkvalidator_summary.txt"
    _write_mkvalidator_summary(summary, "mkvalidator 0.6.0: the file appears to be valid")
    # No clusters CSV -> section still renders, focused on the verdict.
    html = gr.make_mkvalidator_html(str(summary), None)
    assert html is not None
    assert "Valid" in html
    assert "No timecode warnings." in html


def test_make_mkvalidator_html_invalid(tmp_path):
    summary = tmp_path / "JPC_AV_TEST_mkvalidator_summary.txt"
    _write_mkvalidator_summary(summary, "mkvalidator 0.6.0: the file is not valid", error_count=1)
    html = gr.make_mkvalidator_html(str(summary), None)
    assert html is not None
    assert "Invalid" in html and "#b3261e" in html


def test_make_mkvalidator_html_includes_methodology_explainer(tmp_path):
    summary = tmp_path / "JPC_AV_TEST_mkvalidator_summary.txt"
    _write_mkvalidator_summary(summary, "mkvalidator 0.6.0: the file appears to be valid")
    html = gr.make_mkvalidator_html(str(summary), None)
    # Collapsible explainer present and wired to the shared toggleContent() helper.
    assert "What is mkvalidator?" in html
    assert "toggleContent('mkvalidator_methodology'" in html
    assert 'id="mkvalidator_methodology"' in html
    # Touches the three topics it should explain.
    assert "WRN0C2" in html
    assert "Byte offset" in html and "timecode" in html


def test_make_mkvalidator_html_missing_summary_returns_none():
    assert gr.make_mkvalidator_html("/no/such/summary.txt", None) is None
    assert gr.make_mkvalidator_html(None, None) is None


# ===========================================================================
# Section 2 — read_text_file / prepare_file_section / image_to_data_uri
# ===========================================================================

def test_read_text_file_utf8(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("hello world")
    assert gr.read_text_file(str(p)) == "hello world"


def test_read_text_file_falls_back_to_latin1(tmp_path):
    """Non-UTF-8 byte should be decoded with latin-1 fallback."""
    p = tmp_path / "x.txt"
    p.write_bytes(b"\xe9 caf\xe9")  # latin-1 for "é café"
    text = gr.read_text_file(str(p))
    assert "é" in text


def test_read_text_file_missing_file_raises(tmp_path):
    """Function only catches UnicodeDecodeError; FileNotFoundError bubbles up."""
    with pytest.raises(FileNotFoundError):
        gr.read_text_file(str(tmp_path / "no_such.txt"))


def test_prepare_file_section_with_path(tmp_path):
    p = tmp_path / "doc.txt"
    p.write_text("body")
    content, name = gr.prepare_file_section(str(p))
    assert content == "body"
    assert name == "doc.txt"


def test_prepare_file_section_no_path_returns_empty_pair():
    assert gr.prepare_file_section(None) == ("", "")
    assert gr.prepare_file_section("") == ("", "")


def test_prepare_file_section_with_custom_processor(tmp_path):
    """The processor takes precedence over read_text_file."""
    p = tmp_path / "doc.xml"
    p.write_text("<root/>")
    content, name = gr.prepare_file_section(str(p), process_function=lambda _: "processed")
    assert content == "processed"
    assert name == "doc.xml"


def test_find_qc_metadata_picks_up_fixity_summary_json(tmp_path):
    dest = tmp_path / "JPC_AV_00001_qc_metadata"
    dest.mkdir()
    summary = dest / "JPC_AV_00001_fixity_summary.json"
    summary.write_text("{}")

    out = gr.find_qc_metadata(str(dest))
    assert len(out) == 8
    (exiftool_path, ffprobe_path, mediainfo_path, mediaconch_csv,
     fixity_sidecar, fixity_summary_json, policy_content, policy_name) = out
    assert fixity_summary_json == str(summary)
    assert fixity_sidecar is None
    assert mediaconch_csv is None


def test_find_qc_metadata_empty_dir_returns_all_none(tmp_path):
    dest = tmp_path / "JPC_AV_00001_qc_metadata"
    dest.mkdir()
    out = gr.find_qc_metadata(str(dest))
    assert len(out) == 8
    assert all(v is None for v in out)


def _write_fixity_summary(tmp_path, summary_dict):
    import json
    path = tmp_path / "JPC_AV_00001_fixity_summary.json"
    path.write_text(json.dumps(summary_dict))
    return str(path)


def test_make_fixity_section_html_whole_file_passed(tmp_path):
    computed = "a" * 32
    path = _write_fixity_summary(tmp_path, {
        "video_id": "JPC_AV_00001",
        "whole_file": {
            "result": "passed",
            "algorithm": "md5",
            "computed_checksum": computed,
            "validated_at": "2026-07-16 10:00:00",
            "validated_against": [
                {"file": "JPC_AV_00001_2026_04_19_fixity.md5",
                 "date": "2026-04-19", "checksum": computed},
            ],
        },
    })
    html = gr.make_fixity_section_html(path, "")
    assert "Whole-file checksum" in html
    assert "Passed" in html
    assert computed in html
    assert "JPC_AV_00001_2026_04_19_fixity.md5" in html
    assert "2026-04-19" in html
    assert "2026-07-16 10:00:00" in html
    assert 'class="cell-match"' in html
    assert 'class="cell-mismatch"' not in html


def test_make_fixity_section_html_whole_file_failed_marks_mismatch(tmp_path):
    path = _write_fixity_summary(tmp_path, {
        "whole_file": {
            "result": "failed",
            "algorithm": "md5",
            "computed_checksum": "a" * 32,
            "validated_at": "2026-07-16 10:00:00",
            "validated_against": [
                {"file": "old_fixity.md5", "date": "2025-01-01", "checksum": "b" * 32},
            ],
        },
    })
    html = gr.make_fixity_section_html(path, "")
    assert "Failed" in html
    assert 'class="cell-mismatch"' in html


def test_make_fixity_section_html_stream_fixity(tmp_path):
    path = _write_fixity_summary(tmp_path, {
        "stream_fixity": {
            "result": "passed",
            "algorithm": "md5",
            "validated_at": "2026-07-16 10:00:00",
            "video": {"embedded_hash": "v" * 32, "computed_hash": "v" * 32, "match": True},
            "audio": {"embedded_hash": "a" * 32, "computed_hash": "a" * 32, "match": True},
        },
    })
    html = gr.make_fixity_section_html(path, "")
    assert "Embedded stream fixity" in html
    assert "v" * 32 in html
    assert "a" * 32 in html
    assert html.count('class="cell-match"') == 2


def test_make_fixity_section_html_checksum_output_only(tmp_path):
    path = _write_fixity_summary(tmp_path, {
        "checksum_output": {
            "algorithm": "md5",
            "checksum": "c" * 32,
            "created_at": "2026-07-16 09:00:00",
            "checksum_file": "JPC_AV_00001_2026_07_16_09_00_fixity.md5",
        },
    })
    html = gr.make_fixity_section_html(path, "")
    assert "c" * 32 in html
    assert "2026-07-16 09:00:00" in html
    assert "<tr><th>Checksum file</th><th>Created</th><th>Checksum</th></tr>" in html
    assert "JPC_AV_00001_2026_07_16_09_00_fixity.md5" in html
    assert "No validation against a previously stored checksum" in html


def test_make_fixity_section_html_falls_back_to_sidecar_content():
    html = gr.make_fixity_section_html(None, "abc123  JPC_AV_00001.mkv")
    assert html == "<pre>abc123  JPC_AV_00001.mkv</pre>"


def test_make_fixity_section_html_nothing_to_show_returns_none():
    assert gr.make_fixity_section_html(None, "") is None


def test_image_to_data_uri_encodes_bytes(tmp_path):
    img = tmp_path / "img.png"
    img.write_bytes(b"PNGDATA")
    uri = gr.image_to_data_uri(str(img))
    assert uri.startswith("data:image/png;base64,")
    decoded = b64decode(uri.split(",", 1)[1])
    assert decoded == b"PNGDATA"


def test_image_to_data_uri_custom_mime_type(tmp_path):
    img = tmp_path / "img.jpg"
    img.write_bytes(b"JPEG")
    uri = gr.image_to_data_uri(str(img), mime_type="image/jpeg")
    assert uri.startswith("data:image/jpeg;base64,")


def test_image_to_data_uri_missing_file_returns_empty():
    assert gr.image_to_data_uri("/no/such/file.png") == ""


# ===========================================================================
# Section 3 — parse_timestamp / parse_profile
# ===========================================================================

def test_parse_timestamp_valid_format():
    assert gr.parse_timestamp("01:02:03.4500") == (1, 2, 3, 4500)


def test_parse_timestamp_no_milliseconds_defaults_to_zero():
    assert gr.parse_timestamp("00:00:05") == (0, 0, 5, 0)


def test_parse_timestamp_pads_short_milliseconds_to_four_digits():
    """'.5' → 5000 (left-justified to 4 digits) for sortability."""
    assert gr.parse_timestamp("00:00:05.5") == (0, 0, 5, 5000)


def test_parse_timestamp_truncates_long_milliseconds():
    assert gr.parse_timestamp("00:00:05.12345") == (0, 0, 5, 1234)


@pytest.mark.parametrize("bad", ["", None, "5", "1:2", "abc", "00:00:00:abc"])
def test_parse_timestamp_invalid_returns_placeholder_tuple(bad):
    assert gr.parse_timestamp(bad) == (9999, 99, 99, 99, 9999)


@pytest.mark.parametrize("name,expected", [
    ("color_bars_detection.YMAX.940", 0),
    ("color_bars_evaluation.YMIN.28", 1),
    ("threshold_profile.BRNG.0.5", 2),
    ("tag_check.YMAX.940", 3),
    ("anything_else", 99),
    ("", 99),
])
def test_parse_profile_prefix_mapping(name, expected):
    assert gr.parse_profile(name) == expected


# ===========================================================================
# Section 4 — find_qct_thumbs
# ===========================================================================

def test_find_qct_thumbs_returns_empty_dict_when_no_thumbexports(tmp_path):
    assert gr.find_qct_thumbs(str(tmp_path)) == {}


def test_find_qct_thumbs_parses_color_bars_detection_filename(tmp_path):
    thumbs = tmp_path / "ThumbExports"
    thumbs.mkdir()
    (thumbs / "JPC_AV_05000.color_bars_detection.bars_found.first.0.00.00.03.1030.png").write_text("x")
    out = gr.find_qct_thumbs(str(tmp_path))
    assert len(out) == 1
    key = next(iter(out))
    # First-frame-of-color-bars uses the special label
    assert key.startswith("First frame of color bars")
    path, tag, ts = out[key]
    assert path.endswith(".png")
    assert tag == "bars_found"


def test_find_qct_thumbs_parses_failure_filename(tmp_path):
    thumbs = tmp_path / "ThumbExports"
    thumbs.mkdir()
    (thumbs / "JPC_AV_05000.color_bars_evaluation.YMAX.940.0.00.00.53.7870.jpg").write_text("x")
    out = gr.find_qct_thumbs(str(tmp_path))
    assert len(out) == 1
    key = next(iter(out))
    assert "Failed frame" in key
    assert "YMAX" in key
    _, tag, _ = out[key]
    assert tag == "YMAX"


def test_find_qct_thumbs_skips_dotfiles(tmp_path):
    thumbs = tmp_path / "ThumbExports"
    thumbs.mkdir()
    (thumbs / ".DS_Store").write_text("x")
    assert gr.find_qct_thumbs(str(tmp_path)) == {}


def test_find_qct_thumbs_sorts_by_timestamp_when_tag_names_unknown(tmp_path):
    """Sort key is (parse_profile(tag_name), parse_timestamp(timestamp)). Since
    tag_name is YMAX/bars (not a profile name), parse_profile returns 99 for
    each and the secondary timestamp sort takes over."""
    thumbs = tmp_path / "ThumbExports"
    thumbs.mkdir()
    (thumbs / "v.color_bars_evaluation.YMAX.940.0.00.00.50.0000.png").write_text("x")
    (thumbs / "v.color_bars_detection.bars.first.0.00.00.10.0000.png").write_text("x")

    out = gr.find_qct_thumbs(str(tmp_path))
    keys = list(out.keys())
    # Earlier timestamp (00:00:10) sorts first
    assert "00:00:10" in keys[0]
    assert "00:00:50" in keys[1]


# ===========================================================================
# Section 5 — find_report_csvs
# ===========================================================================

def test_find_report_csvs_empty_directory_returns_defaults(tmp_path):
    """Every field defaults to None, except the two list-valued ones."""
    art = gr.find_report_csvs(str(tmp_path))
    assert isinstance(art, gr.ReportArtifacts)
    values = [getattr(art, f.name) for f in dataclasses.fields(art)]
    assert sum(1 for v in values if v is None) == len(values) - 2
    assert art.windowed_colorbars_values == []
    assert art.qctools_content_check_outputs == []


def test_find_report_csvs_picks_up_known_filenames(tmp_path):
    """Each well-named CSV lands on the right field."""
    expected = {
        "qct-parse_colorbars_durations.csv":     "qctools_colorbars_duration_output",
        "qct-parse_colorbars_eval_summary.csv":  "qctools_bars_eval_check_output",
        "qct-parse_colorbars_eval_failures.csv": "colorbars_eval_fails_csv",
        "qct-parse_colorbars_eval_smpte_summary.csv":  "colorbars_eval_smpte_summary",
        "qct-parse_colorbars_eval_smpte_failures.csv": "colorbars_eval_smpte_fails_csv",
        "qct-parse_colorbars_eval_thresholds.csv":       "colorbars_eval_thresholds_csv",
        "qct-parse_colorbars_eval_smpte_thresholds.csv": "colorbars_eval_smpte_thresholds_csv",
        "qct-parse_colorbars_values.csv":        "colorbars_values_output",
        "qct-parse_profile_summary.csv":         "qctools_profile_check_output",
        "qct-parse_profile_failures.csv":        "profile_fails_csv",
        "qct-parse_tags_summary.csv":            "tags_check_output",
        "qct-parse_tags_failures.csv":           "tag_fails_csv",
        "qct-parse_audio_clipping.csv":          "audio_clipping_csv",
        "qct-parse_channel_imbalance.csv":       "channel_imbalance_csv",
        "qct-parse_identical_channels.csv":      "identical_channels_csv",
        "qct-parse_audible_timecode.csv":        "audible_timecode_csv",
        "qct-parse_audio_dropout.csv":           "audio_dropout_csv",
        "qct-parse_clamped_levels.csv":          "clamped_levels_csv",
        "qct-parse_clamped_traces.csv":          "clamped_traces_csv",
        "qct-parse_chroma_phase_summary.csv":    "chroma_phase_summary_csv",
        "qct-parse_chroma_phase_events.csv":     "chroma_phase_events_csv",
        "qct-parse_tone_leak_summary.csv":       "tone_leak_summary_csv",
        "qct-parse_tone_leak_events.csv":        "tone_leak_events_csv",
        "clams_bars_colorbars_durations.csv":    "clams_bars_durations_csv",
        "clams_tone_detection_durations.csv":    "clams_tone_durations_csv",
        "JPC_AV_metadata_difference.csv":        "difference_csv",
    }
    for name in expected:
        (tmp_path / name).write_text("")

    art = gr.find_report_csvs(str(tmp_path))
    for filename, attr in expected.items():
        assert getattr(art, attr) is not None, f"{attr} not populated by {filename}"
        assert os.path.basename(getattr(art, attr)) == filename, f"{attr} got the wrong file"


def test_find_report_csvs_distinguishes_shared_stem_pairs(tmp_path):
    """clamped_levels/clamped_traces and the eval summary/failures pair are
    distinct fields whose filenames share a stem — a substring match in the
    wrong order would collapse them."""
    (tmp_path / "qct-parse_clamped_levels.csv").write_text("")
    (tmp_path / "qct-parse_clamped_traces.csv").write_text("")
    (tmp_path / "qct-parse_colorbars_eval_summary.csv").write_text("")
    (tmp_path / "qct-parse_colorbars_eval_failures.csv").write_text("")

    art = gr.find_report_csvs(str(tmp_path))
    assert art.clamped_levels_csv.endswith("qct-parse_clamped_levels.csv")
    assert art.clamped_traces_csv.endswith("qct-parse_clamped_traces.csv")
    assert art.qctools_bars_eval_check_output.endswith("qct-parse_colorbars_eval_summary.csv")
    assert art.colorbars_eval_fails_csv.endswith("qct-parse_colorbars_eval_failures.csv")


def test_find_report_csvs_separates_windowed_colorbars_values(tmp_path):
    """The bare colorbars_values file is the head region; suffixed ones are
    additional bars regions and accumulate into a list."""
    (tmp_path / "qct-parse_colorbars_values.csv").write_text("")
    (tmp_path / "qct-parse_colorbars_values_additional-1.csv").write_text("")
    (tmp_path / "qct-parse_colorbars_values_additional-2.csv").write_text("")

    art = gr.find_report_csvs(str(tmp_path))
    assert art.colorbars_values_output.endswith("qct-parse_colorbars_values.csv")
    assert len(art.windowed_colorbars_values) == 2


def test_find_report_csvs_collects_content_filter_csvs_into_list(tmp_path):
    """contentFilter CSVs accumulate into a list (multiple per video)."""
    (tmp_path / "qct-parse_contentFilter_a.csv").write_text("")
    (tmp_path / "qct-parse_contentFilter_b.csv").write_text("")

    art = gr.find_report_csvs(str(tmp_path))
    names = sorted(os.path.basename(p) for p in art.qctools_content_check_outputs)
    assert names == ["qct-parse_contentFilter_a.csv", "qct-parse_contentFilter_b.csv"]


def test_find_report_csvs_finds_mkvalidator_in_destination_dir(tmp_path):
    """mkvalidator sidecars live in _qc_metadata, not the report dir."""
    report_dir = tmp_path / "rpt"; report_dir.mkdir()
    dest_dir = tmp_path / "meta"; dest_dir.mkdir()
    (dest_dir / "JPC_AV_00001_mkvalidator_summary.txt").write_text("")
    (dest_dir / "JPC_AV_00001_mkvalidator_clusters.csv").write_text("")

    art = gr.find_report_csvs(str(report_dir), str(dest_dir), "JPC_AV_00001")
    assert art.mkvalidator_summary_path.endswith("JPC_AV_00001_mkvalidator_summary.txt")
    assert art.mkvalidator_clusters_csv.endswith("JPC_AV_00001_mkvalidator_clusters.csv")


def test_find_report_csvs_mkvalidator_absent_without_destination_dir(tmp_path):
    """Omitting the destination dir simply leaves the mkvalidator fields unset."""
    art = gr.find_report_csvs(str(tmp_path))
    assert art.mkvalidator_summary_path is None
    assert art.mkvalidator_clusters_csv is None


def test_find_report_csvs_mkvalidator_clusters_optional(tmp_path):
    """The clusters CSV is only written when a WRN0C2 was found."""
    report_dir = tmp_path / "rpt"; report_dir.mkdir()
    dest_dir = tmp_path / "meta"; dest_dir.mkdir()
    (dest_dir / "V1_mkvalidator_summary.txt").write_text("")

    art = gr.find_report_csvs(str(report_dir), str(dest_dir), "V1")
    assert art.mkvalidator_summary_path is not None
    assert art.mkvalidator_clusters_csv is None


def test_find_report_csvs_ignores_unknown_files(tmp_path):
    (tmp_path / ".DS_Store").write_text("")
    (tmp_path / "random_artifact.csv").write_text("")
    art = gr.find_report_csvs(str(tmp_path))
    values = [getattr(art, f.name) for f in dataclasses.fields(art)]
    assert all(v is None or v == [] for v in values)


def test_find_report_csvs_missing_directory_returns_defaults(tmp_path):
    art = gr.find_report_csvs(str(tmp_path / "does_not_exist"))
    assert art.colorbars_values_output is None
    assert art.windowed_colorbars_values == []


# ===========================================================================
# Section 5b — report section assembly (ReportSection / TOC derivation)
# ===========================================================================

def test_report_section_defaults_to_no_toc_entries():
    assert gr.ReportSection(html="<p>x</p>").toc == ()


def test_toc_is_derived_in_section_order():
    """The nav order is read off the section list, not restated separately."""
    sections = [
        gr.ReportSection('<h3 id="a">A</h3>', (('a', 'Alpha'),)),
        gr.ReportSection('<h3 id="b">B</h3>', (('b', 'Beta'),)),
        gr.ReportSection('<h3 id="c">C</h3>', (('c', 'Gamma'),)),
    ]
    entries = [e for s in sections for e in s.toc]
    assert [a for a, _ in entries] == ['a', 'b', 'c']

    html = gr._build_toc_html(entries)
    # Links appear in the same order as the sections that produced them.
    assert html.index('#a') < html.index('#b') < html.index('#c')


def test_one_section_can_contribute_several_toc_entries():
    """Frame analysis lists its rendered subsections rather than itself."""
    section = gr.ReportSection(
        "<div id='section-border-detection'></div><div id='section-brng-analysis'></div>",
        (('section-border-detection', 'Border Detection'),
         ('section-brng-analysis', 'BRNG Violation Analysis')),
    )
    assert len(section.toc) == 2
    assert gr._dangling_toc_anchors([section]) == []


def test_section_may_contribute_no_toc_entry():
    """Dividers render markup but are not navigation targets."""
    divider = gr.ReportSection('<img class="color-strip-divider">')
    assert [e for s in [divider] for e in s.toc] == []
    assert gr._dangling_toc_anchors([divider]) == []


def test_build_toc_html_empty_when_no_entries():
    assert gr._build_toc_html([]) == ''


def test_dangling_toc_anchor_detected_when_id_missing():
    """An anchor whose id was never written is a link that scrolls nowhere."""
    sections = [gr.ReportSection('<h3 id="section-real">R</h3>',
                                 (('section-typo', 'Typo'),))]
    assert gr._dangling_toc_anchors(sections) == ['section-typo']


def test_dangling_toc_anchors_accepts_single_quoted_ids():
    """Frame analysis writes id='x'; the rest of the report writes id="x"."""
    sections = [gr.ReportSection("<div id='section-x'>X</div>",
                                 (('section-x', 'X'),))]
    assert gr._dangling_toc_anchors(sections) == []


def test_dangling_toc_anchor_resolves_against_any_section(tmp_path):
    """An anchor may point into a sibling section's markup."""
    sections = [
        gr.ReportSection('<h3 id="section-a">A</h3>', (('section-b', 'B'),)),
        gr.ReportSection('<h3 id="section-b">B</h3>'),
    ]
    assert gr._dangling_toc_anchors(sections) == []


# ===========================================================================
# Section 5c — report palette tokens
# ===========================================================================

def test_head_defines_the_palette_in_one_place():
    head = gr._report_head_html("V1", "", "", "", "")
    root = re.search(r':root \{(.*?)\}', head, re.S)
    assert root, "no :root palette block in the report head"
    tokens = dict(re.findall(r'--(report-[\w-]+):\s*(#[0-9a-fA-F]{6});', root.group(1)))
    assert len(tokens) >= 10, f"expected the full palette, got {sorted(tokens)}"
    # The colours that carried the report's identity before tokenisation.
    assert tokens['report-ink'] == '#4d2b12'
    assert tokens['report-paper'] == '#f5e9e3'
    assert tokens['report-accent'] == '#378d6a'


def test_head_markup_uses_the_tokens():
    head = gr._report_head_html("V1", "", "", "", "")
    assert 'var(--report-' in head


def test_every_palette_token_used_anywhere_is_defined():
    """An undefined CSS variable is dropped silently, so a typo would only
    show up as a colour quietly going missing.

    Scans the whole module rather than one rendered fragment: most var()
    references live in individual section renderers, not the head.
    """
    import inspect
    source = inspect.getsource(gr)
    head = gr._report_head_html("V1", "", "", "", "")
    root = re.search(r':root \{(.*?)\}', head, re.S).group(1)
    defined = set(re.findall(r'--(report-[\w-]+)\s*:', root))
    used = set(re.findall(r'var\(--(report-[\w-]+)\)', source))
    assert used, "expected the module to reference palette tokens"
    assert used <= defined, f"undefined palette tokens: {sorted(used - defined)}"


def test_undefined_token_is_detected():
    html = """<style>:root { --report-ink: #4d2b12; }</style>
              <div style="color: var(--report-inkk)">x</div>"""
    assert gr._undefined_style_tokens(html) == ['report-inkk']


def test_defined_token_is_not_flagged():
    html = """<style>:root { --report-ink: #4d2b12; }</style>
              <div style="color: var(--report-ink)">x</div>"""
    assert gr._undefined_style_tokens(html) == []


def test_changing_one_token_changes_every_site():
    """The point of the palette: a colour is edited in one place."""
    head = gr._report_head_html("V1", "", "", "", "")
    ink_refs = head.count('var(--report-ink)')
    assert ink_refs > 1, "expected the ink token to be reused"
    recoloured = head.replace('--report-ink: #4d2b12;', '--report-ink: #000000;')
    assert '--report-ink: #000000;' in recoloured
    # every reference still resolves to the single definition
    assert recoloured.count('var(--report-ink)') == ink_refs


# ===========================================================================
# Section 5d — the three report phases
#
# write_html_report is now gather -> build -> assemble/emit. The two extracted
# phases each return None when cancelled, and the caller must stop rather than
# writing a partial report.
# ===========================================================================

def test_report_inputs_fields_match_what_gather_returns(tmp_path):
    """Every declared field should be populated by the gather phase, not left
    silently at its default."""
    inputs = gr._gather_report_inputs(
        None, str(tmp_path), str(tmp_path), "V1",
        str(tmp_path / "out.html"), lambda: False, None)
    assert isinstance(inputs, gr.ReportInputs)
    assert inputs.artifacts is not None, "artifacts is always discovered"


def test_gather_returns_none_when_cancelled(tmp_path):
    assert gr._gather_report_inputs(
        None, str(tmp_path), str(tmp_path), "V1",
        str(tmp_path / "out.html"), lambda: True, None) is None


def test_build_returns_none_when_cancelled(tmp_path):
    inputs = gr._gather_report_inputs(
        None, str(tmp_path), str(tmp_path), "V1",
        str(tmp_path / "out.html"), lambda: False, None)
    assert gr._build_section_html(
        inputs, "V1", None, str(tmp_path), str(tmp_path), lambda: True, None) is None


def test_build_produces_every_declared_piece(tmp_path):
    """A bare directory still yields a complete ReportPieces — the section list
    reads all of these, so a missing attribute would be an AttributeError."""
    inputs = gr._gather_report_inputs(
        None, str(tmp_path), str(tmp_path), "V1",
        str(tmp_path / "out.html"), lambda: False, None)
    pieces = gr._build_section_html(
        inputs, "V1", None, str(tmp_path), str(tmp_path), lambda: False, None)
    assert isinstance(pieces, gr.ReportPieces)
    for field in gr.ReportPieces.__dataclass_fields__:
        assert hasattr(pieces, field)


def test_cancelling_writes_no_report(tmp_path):
    """The whole point of the None contract: no partial file on disk."""
    out = tmp_path / "report.html"
    gr.write_html_report("V1", str(tmp_path), str(tmp_path), str(out),
                         video_path=None, check_cancelled=lambda: True, signals=None)
    assert not out.exists()


def test_empty_directories_still_produce_a_report(tmp_path):
    out = tmp_path / "report.html"
    gr.write_html_report("V1", str(tmp_path), str(tmp_path), str(out),
                         video_path=None, check_cancelled=lambda: False, signals=None)
    assert out.exists()
    html = out.read_text()
    assert "AV Spex Report" in html
    assert "V1" in html


def test_section_list_only_reads_declared_piece_fields():
    """A typo like pieces.fixity_htm would raise at render time; catch it
    statically instead."""
    import ast, inspect
    tree = ast.parse(textwrap.dedent(inspect.getsource(gr.write_html_report)))
    used = {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == 'pieces'}
    declared = set(gr.ReportPieces.__dataclass_fields__)
    assert used, "expected the section list to read from pieces"
    assert used <= declared, f"undeclared piece fields: {sorted(used - declared)}"


def test_section_list_only_reads_declared_input_fields():
    import ast, inspect
    tree = ast.parse(textwrap.dedent(inspect.getsource(gr.write_html_report)))
    used = {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == 'inputs'}
    declared = set(gr.ReportInputs.__dataclass_fields__)
    assert used <= declared, f"undeclared input fields: {sorted(used - declared)}"


def test_build_phase_only_reads_declared_input_fields():
    import ast, inspect
    tree = ast.parse(textwrap.dedent(inspect.getsource(gr._build_section_html)))
    used = {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == 'inputs'}
    declared = set(gr.ReportInputs.__dataclass_fields__)
    assert used, "expected the build phase to read from inputs"
    assert used <= declared, f"undeclared input fields: {sorted(used - declared)}"


# ===========================================================================
# Section 6 — read_xml_file
# ===========================================================================

def test_read_xml_file_utf8(tmp_path):
    p = tmp_path / "x.xml"
    p.write_text("<root/>")
    assert gr.read_xml_file(str(p)) == "<root/>"


def test_read_xml_file_falls_back_to_latin1(tmp_path):
    p = tmp_path / "x.xml"
    p.write_bytes(b"<root>\xe9</root>")
    out = gr.read_xml_file(str(p))
    assert "é" in out


def test_read_xml_file_missing_raises():
    """Function only catches UnicodeDecodeError; FileNotFoundError bubbles up."""
    with pytest.raises(FileNotFoundError):
        gr.read_xml_file("/no/such/file.xml")


# ===========================================================================
# Section 7 — ffprobe wrappers
# ===========================================================================

def test_get_video_duration_returns_float(monkeypatch):
    fake = MagicMock(returncode=0, stdout='{"format": {"duration": "3661.500000"}}', stderr="")
    monkeypatch.setattr(gr.subprocess, "run", lambda *a, **kw: fake)
    assert gr._get_video_duration("/v.mkv") == 3661.5


def test_get_video_duration_subprocess_error_returns_none(monkeypatch):
    monkeypatch.setattr(gr.subprocess, "run", MagicMock(side_effect=subprocess.CalledProcessError(1, "ffprobe")))
    assert gr._get_video_duration("/v.mkv") is None


def _audio_json(*channel_counts):
    import json
    return json.dumps({"streams": [{"index": i + 1, "channels": c}
                                   for i, c in enumerate(channel_counts)]})


def _fake_audio_probe(monkeypatch, *channel_counts):
    """Probing moved to utils.ffprobe_probe, so that is what these patch."""
    fake = MagicMock(returncode=0, stdout=_audio_json(*channel_counts), stderr="")
    monkeypatch.setattr(ffprobe_probe.subprocess, "run", lambda *a, **kw: fake)


def test_get_audio_channel_count_returns_int(monkeypatch):
    _fake_audio_probe(monkeypatch, 2)
    assert gr._get_audio_channel_count("/v.mkv") == 2


def test_get_audio_channel_count_failure_returns_none(monkeypatch):
    monkeypatch.setattr(ffprobe_probe.subprocess, "run",
                        MagicMock(side_effect=OSError("no ffprobe")))
    assert gr._get_audio_channel_count("/v.mkv") is None


def test_get_audio_stream_channels_single_stereo(monkeypatch):
    _fake_audio_probe(monkeypatch, 2)
    assert gr._get_audio_stream_channels("/v.mkv") == [2]


def test_get_audio_stream_channels_two_mono_streams(monkeypatch):
    _fake_audio_probe(monkeypatch, 1, 1)
    assert gr._get_audio_stream_channels("/v.mxf") == [1, 1]


def test_get_audio_stream_channels_failure_returns_none(monkeypatch):
    monkeypatch.setattr(ffprobe_probe.subprocess, "run",
                        MagicMock(side_effect=OSError("no ffprobe")))
    assert gr._get_audio_stream_channels("/v.mkv") is None


# ===========================================================================
# Section 8 — _build_waveform_filter
# ===========================================================================

def test_build_waveform_filter_mono_no_channelsplit():
    f = gr._build_waveform_filter([1], width=1200, height=80)
    assert "channelsplit" not in f
    assert "showwavespic" in f
    assert "1200x80" in f


def test_build_waveform_filter_stereo_uses_layout_stereo():
    f = gr._build_waveform_filter([2], width=1200, height=80)
    assert "channelsplit=channel_layout=stereo" in f
    # vstack inputs = 2 waveforms + 1 separator = 3
    assert "vstack=inputs=3" in f


def test_build_waveform_filter_quad_uses_layout_quad():
    f = gr._build_waveform_filter([4], width=800, height=60)
    assert "channelsplit=channel_layout=quad" in f
    # 4 channels: 4 waveforms + 3 separators = vstack=inputs=7
    assert "vstack=inputs=7" in f


def test_build_waveform_filter_unknown_count_uses_generic_layout():
    """Channel count not in the standard layout map → 'Nc' generic layout."""
    f = gr._build_waveform_filter([5], width=800, height=60)
    assert "channelsplit=channel_layout=5c" in f


def test_build_waveform_filter_two_mono_streams_no_channelsplit():
    """Two separate mono streams (MXF) draw both channels without channelsplit."""
    f = gr._build_waveform_filter([1, 1], width=1200, height=80)
    assert "channelsplit" not in f
    # Each mono stream is referenced directly.
    assert "[0:a:0]" in f
    assert "[0:a:1]" in f
    # 2 channels: 2 waveforms + 1 separator = vstack=inputs=3
    assert "vstack=inputs=3" in f


def test_build_waveform_filter_mono_and_stereo_streams_mixed():
    """A mono stream plus a stereo stream → 3 channels total."""
    f = gr._build_waveform_filter([1, 2], width=800, height=60)
    assert "[0:a:0]" in f  # mono stream used directly
    assert "[0:a:1]channelsplit=channel_layout=stereo" in f  # stereo stream split
    # 3 channels: 3 waveforms + 2 separators = vstack=inputs=5
    assert "vstack=inputs=5" in f


# ===========================================================================
# Section 9 — _imbalance_status_colors
# ===========================================================================

@pytest.mark.parametrize("characterization", ["Balanced", "Mono (single channel)"])
def test_imbalance_status_colors_balanced_green(characterization):
    text, bg, border = gr._imbalance_status_colors(characterization)
    # Green-family palette
    assert text == "#155724"
    assert bg == "#d4edda"
    assert border == "#c3e6cb"


@pytest.mark.parametrize("characterization", ["Slight imbalance", "Moderate imbalance"])
def test_imbalance_status_colors_warning_yellow(characterization):
    text, bg, border = gr._imbalance_status_colors(characterization)
    assert text == "#856404"
    assert bg == "#fff3cd"


def test_imbalance_status_colors_default_red_for_unknown():
    """Significant imbalance + anything unknown falls into red palette."""
    for c in ("Significant imbalance", "Unknown", "", "garbage"):
        text, bg, border = gr._imbalance_status_colors(c)
        assert text == "#721c24"
        assert bg == "#f8d7da"


# ===========================================================================
# Section 9b — identical channels section
# ===========================================================================

def _identical_csv_rows(verdict, characterization, pair_row, regions=()):
    rows = [
        ["Identical Channel Detection Results"],
        ["Total Audio Frames", "5394"],
        ["Number of Channels", "2"],
        ["Overall Verdict", verdict],
        ["Overall Characterization", characterization],
        [],
        ["Channel Pair Comparisons"],
        ["Channel A", "Channel B", "Active Frames", "Matching Frames", "Matching (%)",
         "Mean Phase Correlation", "Difference Peak (dBFS)", "Sum Peak (dBFS)",
         "Program Peak (dBFS)", "Compared Region", "Characterization"],
        pair_row,
    ]
    if regions:
        rows += [[], ["Matching Regions"],
                 ["Channel A", "Channel B", "Start", "End", "Duration (s)"]]
        rows += list(regions)
    return rows


def test_identical_status_colors_by_verdict():
    assert gr._identical_status_colors("Distinct channels")[1] == "#d4edda"          # green
    assert gr._identical_status_colors("Identical channels (dual mono)")[1] == "#fff3cd"  # yellow
    assert gr._identical_status_colors("Partially identical channels")[1] == "#fff3cd"
    assert gr._identical_status_colors("Polarity-inverted duplicate channels")[1] == "#f8d7da"  # red
    assert gr._identical_status_colors("Insufficient audio to compare")[1] == "#e2e3e5"


def test_make_identical_channels_html_renders_pair_and_regions(tmp_path):
    csv_path = tmp_path / "qct-parse_identical_channels.csv"
    _write_csv(csv_path, _identical_csv_rows(
        "Identical channels (dual mono)", "Bit-identical",
        ["Channel 1", "Channel 2", "5390", "5390", "100.00", "1.000",
         "-inf", "-12.0", "-18.1", "Whole file", "Bit-identical"],
        regions=[["Channel 1", "Channel 2", "00:00:00:00", "00:29:58:11", "1798.4"]],
    ))
    html = gr.make_identical_channels_html(str(csv_path))
    assert "Identical channels (dual mono) — Bit-identical" in html
    assert "Channel 1 / Channel 2" in html
    assert "5390 of 5390 (100.00%)" in html
    assert "Matching Regions" in html
    assert "00:29:58:11" in html


def test_make_identical_channels_html_shows_sum_residual_when_inverted(tmp_path):
    """An inverted duplicate cancels on the sum, so that's the residual shown."""
    csv_path = tmp_path / "qct-parse_identical_channels.csv"
    _write_csv(csv_path, _identical_csv_rows(
        "Polarity-inverted duplicate channels", "Polarity-inverted duplicate (bit-identical)",
        ["Channel 1", "Channel 2", "5390", "5390", "100.00", "-1.000",
         "-12.0", "-inf", "-18.1", "Whole file", "Polarity-inverted duplicate (bit-identical)"],
    ))
    html = gr.make_identical_channels_html(str(csv_path))
    # the -inf sum residual is displayed, not the program-level difference peak
    difference_cells = [line for line in html.splitlines() if "-inf" in line]
    assert difference_cells
    assert "Matching Regions" not in html


def test_make_identical_channels_html_missing_file_returns_none(tmp_path):
    assert gr.make_identical_channels_html(str(tmp_path / "nope.csv")) is None
    assert gr.make_identical_channels_html(None) is None


# ===========================================================================
# Section 10 — _parse_bars_durations_csv
# ===========================================================================

def test_parse_bars_durations_qct_parse_two_column_format(tmp_path):
    """Legacy qct-parse single-row format reports pass_label='primary'."""
    csv_path = tmp_path / "bars.csv"
    _write_csv(csv_path, [
        ["qct-parse color bars found:"],
        ["00:00:00.000", "00:00:05.500"],
    ])
    runs = gr._parse_bars_durations_csv(str(csv_path))
    assert runs == [("primary", 0.0, 5.5)]


def test_parse_bars_durations_clams_three_column_format(tmp_path):
    csv_path = tmp_path / "bars.csv"
    _write_csv(csv_path, [
        ["clams bars detection color bars found:"],
        ["primary",    "00:00:00.000", "00:00:04.000"],
        ["second_pass", "00:01:00.000", "00:01:30.000"],
    ])
    runs = gr._parse_bars_durations_csv(str(csv_path))
    assert runs == [
        ("primary", 0.0, 4.0),
        ("second_pass", 60.0, 90.0),
    ]


def test_parse_bars_durations_no_bars_returns_empty(tmp_path):
    csv_path = tmp_path / "bars.csv"
    _write_csv(csv_path, [["clams bars detection found no color bars"]])
    assert gr._parse_bars_durations_csv(str(csv_path)) == []


def test_parse_bars_durations_missing_file_returns_empty():
    assert gr._parse_bars_durations_csv("/no/such/file.csv") == []
    assert gr._parse_bars_durations_csv(None) == []


def test_parse_bars_durations_skips_malformed_rows(tmp_path):
    csv_path = tmp_path / "bars.csv"
    _write_csv(csv_path, [
        ["color bars found"],
        ["malformed-timestamp"],   # 1 col — skipped (need ≥2)
        ["00:00:00.000", "BAD"],   # invalid end time → skipped
        ["primary", "00:00:00.000", "00:00:01.000"],   # valid
    ])
    runs = gr._parse_bars_durations_csv(str(csv_path))
    assert runs == [("primary", 0.0, 1.0)]


def test_parse_bars_durations_qct_parse_three_column_labeled(tmp_path):
    """New qct-parse 3-column format with head + CLAMS-guided regions."""
    csv_path = tmp_path / "bars.csv"
    _write_csv(csv_path, [
        ["qct-parse color bars found:"],
        ["head", "00:00:00.000", "00:01:30.000"],
        ["clams-guided-tone", "00:15:00.000", "00:15:45.000"],
    ])
    runs = gr._parse_bars_durations_csv(str(csv_path))
    assert runs == [
        ("head", 0.0, 90.0),
        ("clams-guided-tone", 900.0, 945.0),
    ]


# ===========================================================================
# Section 11 — _parse_tone_detection_csv
# ===========================================================================

def test_parse_tone_detection_with_three_column_rows(tmp_path):
    csv_path = tmp_path / "tones.csv"
    _write_csv(csv_path, [
        ["clams tone detection tones found:"],
        ["primary",    "00:00:00.000", "00:00:02.000"],
        ["second_pass", "00:00:10.500", "00:00:15.500"],
    ])
    out = gr._parse_tone_detection_csv(str(csv_path))
    assert out == [
        ("primary", 0.0, 2.0),
        ("second_pass", 10.5, 15.5),
    ]


def test_parse_tone_detection_legacy_two_column_rows(tmp_path):
    csv_path = tmp_path / "tones.csv"
    _write_csv(csv_path, [
        ["tones found:"],
        ["00:00:00.000", "00:00:02.000"],
    ])
    out = gr._parse_tone_detection_csv(str(csv_path))
    assert out == [("primary", 0.0, 2.0)]


def test_parse_tone_detection_no_tones_returns_empty(tmp_path):
    csv_path = tmp_path / "tones.csv"
    _write_csv(csv_path, [["clams tone detection found no tones"]])
    assert gr._parse_tone_detection_csv(str(csv_path)) == []


def test_parse_tone_detection_missing_file_returns_empty():
    assert gr._parse_tone_detection_csv(None) == []
    assert gr._parse_tone_detection_csv("/no/such.csv") == []


# ===========================================================================
# Section 12 — _seconds_to_display
# ===========================================================================

@pytest.mark.parametrize("seconds,expected", [
    (None, "N/A"),
    (0.0, "0:00.0"),
    (5.5, "0:05.5"),
    (65.0, "1:05.0"),
    (3725.5, "1:02:05.5"),  # over 1 hour switches format
])
def test_seconds_to_display(seconds, expected):
    assert gr._seconds_to_display(seconds) == expected


# ===========================================================================
# Section 13 — _extract_frame_at
# ===========================================================================

def test_extract_frame_at_seeks_before_input_for_keyframe_seek(monkeypatch):
    """-ss MUST appear before -i to trigger fast keyframe seek."""
    run_mock = MagicMock(returncode=0)
    monkeypatch.setattr(gr.subprocess, "run", run_mock)

    gr._extract_frame_at("/v.mkv", timestamp=12.5, output_path="/out/frame.jpg", height=80)

    cmd = run_mock.call_args[0][0]
    ss_idx = cmd.index("-ss")
    i_idx = cmd.index("-i")
    assert ss_idx < i_idx, "-ss must appear before -i for fast keyframe seek"

    # Single frame, scaled to height
    assert "-frames:v" in cmd and cmd[cmd.index("-frames:v") + 1] == "1"
    vf_idx = cmd.index("-vf")
    assert cmd[vf_idx + 1] == "scale=-1:80"
    # Timestamp
    assert cmd[ss_idx + 1] == "12.5"


def test_extract_frame_at_propagates_subprocess_error(monkeypatch):
    """check=True means CalledProcessError bubbles up."""
    monkeypatch.setattr(
        gr.subprocess, "run",
        MagicMock(side_effect=subprocess.CalledProcessError(1, "ffmpeg")),
    )
    with pytest.raises(subprocess.CalledProcessError):
        gr._extract_frame_at("/v.mkv", 0.0, "/out.jpg", 80)


# ---------------------------------------------------------------------------
# Audible timecode report: consensus regions shown, per-method details hidden
# ---------------------------------------------------------------------------

def _write_audible_tc_csv(path):
    """Write a consensus-format audible-timecode CSV like qct_parse now emits:
    a consensus regions table (last column 'Detection Methods') followed by a
    'Per-Method Detections' forensic section."""
    rows = [
        ["Audible Timecode Detection Results"],
        ["Metric Type", "both"],
        ["Total Audio Frames", "35593"],
        ["Duration", "59:19.2"],
        ["Audible Timecode Detected", "Yes"],
        ["Regions Detected", "2"],
        [],
        ["Start Time", "End Time", "Duration", "Channel", "Confidence", "Detection Methods"],
        ["00:00:26:15", "00:47:03:21", "46:37.2", "Channel 1", "high", "R128 + astats (ch1)"],
        ["00:49:55:12", "00:59:08:15", "9:13.1", "Channel 1", "high", "R128 + astats (ch1)"],
        [],
        ["Per-Method Detections", "5"],
        [],
        ["Start Time", "End Time", "Criterion", "Channel", "Confidence", "Details"],
        ["00:00:26:15", "00:47:03:21", "R128-A (stable mix at TC level)", "n/a (mix-based)", "high", "secret-detail-A"],
        ["00:49:55:12", "00:51:20:11", "astats (ch1)", "ch1", "high", "secret-detail-B"],
    ]
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows(rows)


def test_make_audible_timecode_html_shows_consensus_regions(tmp_path):
    csv_path = tmp_path / "qct-parse_audible_timecode.csv"
    _write_audible_tc_csv(str(csv_path))
    html = gr.make_audible_timecode_html(str(csv_path))
    assert html is not None
    # Consensus regions are rendered with their span, channel, and methods.
    assert "Audible timecode detected in 2 region(s)" in html
    assert "R128 + astats (ch1)" in html
    assert "Channel 1" in html
    assert "Detection Methods" in html
    # Positions are shown as the NDF timecodes from the CSV, span first→last.
    assert "00:00:26:15" in html and "00:59:08:15" in html


def test_make_audible_timecode_html_hides_per_method_details(tmp_path):
    csv_path = tmp_path / "qct-parse_audible_timecode.csv"
    _write_audible_tc_csv(str(csv_path))
    html = gr.make_audible_timecode_html(str(csv_path))
    # The per-method forensic rows (criteria + details) must not leak into the
    # report — only the consensus table is shown.
    assert "secret-detail-A" not in html
    assert "secret-detail-B" not in html
    assert "stable mix at TC level" not in html


# ===========================================================================
# make_tone_leak_html
# ===========================================================================

def _write_tone_leak_csvs(dirpath, flagged):
    """Write a summary (+ events, when flagged) CSV pair like tone_leak_check does."""
    summary = os.path.join(dirpath, "qct-parse_tone_leak_summary.csv")
    header = ["Stream", "Channel", "Total Windows", "Active Windows",
              "Flagged Windows", "Flagged %", "Median Comb (dB)",
              "Median Flagged Comb (dB)", "Median 1kHz Level (dBFS)",
              "Tone Leak Detected"]
    rows = [
        ["Tone Leak Detection Results"],
        ["Harmonics Scored (Hz)", "1000 2000 3000 4000 6000"],
        ["Window Size (seconds)", "8"],
        ["Comb Score Threshold (dB)", "12.0"],
        ["Min Flagged Fraction", "0.05"],
        ["Min Flagged Windows", "4"],
        ["Silence Floor (dBFS)", "-85.0"],
        [],
        header,
        ["0", "0", "375", "370", "365" if flagged else "0",
         "98.6" if flagged else "0.0", "22.3" if flagged else "4.6",
         "22.4" if flagged else "n/a", "-91.3" if flagged else "n/a",
         "Yes" if flagged else "No"],
        ["0", "1", "375", "370", "0", "0.0", "3.8", "n/a", "n/a", "No"],
    ]
    with open(summary, "w", newline="") as f:
        csv.writer(f).writerows(rows)

    events = os.path.join(dirpath, "qct-parse_tone_leak_events.csv")
    ev_rows = [["Timestamp Start", "Timestamp End", "Stream", "Channel",
                "Duration (s)", "Mean Comb (dB)", "Peak Comb (dB)",
                "Median 1kHz Level (dBFS)"]]
    if flagged:
        ev_rows.append(["00:00:00:00", "00:48:40:12", "0", "0", "2920", "22.3", "28.2", "-91.3"])
    with open(events, "w", newline="") as f:
        csv.writer(f).writerows(ev_rows)
    return summary, events


def test_make_tone_leak_html_flags_detected_channel(tmp_path):
    summary, events = _write_tone_leak_csvs(str(tmp_path), flagged=True)
    html = gr.make_tone_leak_html(summary, events)
    assert html is not None
    assert "Reference-Tone Leak Detected: stream 0 channel 0" in html
    # Per-channel table renders both channels with their verdicts.
    assert "98.6" in html and "22.3" in html
    # Events table renders the flagged region with file timecode.
    assert "00:48:40:12" in html
    assert "Show tone leak regions (1)" in html


def test_make_tone_leak_html_clean_shows_green_status(tmp_path):
    summary, events = _write_tone_leak_csvs(str(tmp_path), flagged=False)
    html = gr.make_tone_leak_html(summary, events)
    assert html is not None
    assert "No Reference-Tone Leak Detected" in html
    # No events -> no collapsible regions table.
    assert "Show tone leak regions" not in html


def test_make_tone_leak_html_missing_summary_returns_none(tmp_path):
    assert gr.make_tone_leak_html(str(tmp_path / "nope.csv"), None) is None


# ===========================================================================
# BRNG low-confidence caveat banner
# ===========================================================================

_FRAME_OUTPUTS_BASE = {
    'border_visualization': None, 'border_data': None, 'brng_analysis': None,
    'brng_thumbnails': [], 'signalstats_analysis': None,
    'enhanced_frame_analysis': None, 'dropped_sample_spectrogram': None,
    'dropped_sample_detection': None, 'duplicate_frame_detection': None,
    'initial_brng_analysis': None,
}


def _brng_payload(**extra):
    payload = {
        "actionable_report": {"overall_assessment": "No BRNG violations detected",
                              "summary_statistics": {}},
        "aggregate_patterns": {}, "violations": [],
        "period_summaries": [{"period_num": 1, "start_time": 1765.0,
                              "end_time": 1825.0, "violations_found": 0,
                              "frames_checked": 10}],
        "analysis_periods": [[1765.0, 60]],
    }
    payload.update(extra)
    return payload


def _signalstats_payload(**extra):
    payload = {
        'violation_percentage': 2.5, 'max_brng': 0.4, 'avg_brng': 0.1,
        'diagnosis': 'Broadcast-compliant', 'severity': 'ok',
        'analyzed_region': 'active_area', 'used_qctools': True,
        'analysis_periods': [[100.0, 60], [300.0, 60], [900.0, 60]],
        'periods_attempted': 3, 'periods_measured': 3,
    }
    payload.update(extra)
    return payload


def test_signalstats_partial_coverage_renders_a_caveat():
    """Stats from 1 of 3 periods must not read like stats from all 3."""
    outputs = {**_FRAME_OUTPUTS_BASE, 'signalstats_analysis': _signalstats_payload(
        periods_measured=1,
        coverage_note='Only 1 of 3 analysis period(s) returned data.',
    )}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")

    assert "Partial coverage" in html
    assert "Only 1 of 3 analysis period(s) returned data." in html
    assert "not the full intended sample" in html


def test_signalstats_full_coverage_renders_no_caveat():
    outputs = {**_FRAME_OUTPUTS_BASE, 'signalstats_analysis': _signalstats_payload()}
    assert "Partial coverage" not in gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")


def test_signalstats_legacy_results_render_no_caveat():
    """Results predating the counts must not be guessed at as partial."""
    payload = _signalstats_payload()
    del payload['periods_attempted']
    del payload['periods_measured']
    outputs = {**_FRAME_OUTPUTS_BASE, 'signalstats_analysis': payload}

    assert "Partial coverage" not in gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")


def test_brng_unavailable_renders_an_amber_could_not_run_section():
    """An absent section reads as 'switched off', not 'ran and measured nothing'."""
    outputs = {**_FRAME_OUTPUTS_BASE,
               'brng_unavailable_reason': 'video duration unknown'}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_03569")

    assert "BRNG Violation Analysis" in html
    assert "Could not run" in html
    assert "video duration unknown" in html
    assert "not</strong> a clean result" in html
    assert "#fff3cd" in html, "the could-not-run banner must be amber, not green"


def test_brng_unavailable_keeps_the_toc_anchor():
    """Same anchor as the measured case, so the TOC entry is picked up."""
    outputs = {**_FRAME_OUTPUTS_BASE,
               'brng_unavailable_reason': 'video duration unknown'}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_03569")

    assert "id='section-brng-analysis'" in html


def test_brng_unavailable_alone_still_renders_the_frame_analysis_wrapper():
    """It is the only finding here; has_content must not drop it."""
    outputs = {**_FRAME_OUTPUTS_BASE,
               'brng_unavailable_reason': 'video duration unknown'}
    assert gr.generate_frame_analysis_html(outputs, "JPC_AV_03569") != ""


def test_brng_results_win_over_a_stale_unavailable_reason():
    """Real results must never be replaced by the could-not-run banner."""
    outputs = {**_FRAME_OUTPUTS_BASE,
               'brng_analysis': _brng_payload(),
               'brng_unavailable_reason': 'video duration unknown'}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_03569")

    assert "Could not run" not in html
    assert "No BRNG violations detected" in html


def test_brng_last_resort_periods_render_a_low_confidence_caveat():
    """A mostly-black sample must not read like a normal clean result."""
    outputs = {**_FRAME_OUTPUTS_BASE, 'brng_analysis': _brng_payload(
        period_confidence="last_resort",
        period_confidence_note="No period free of black content could be found.",
    )}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")

    assert "Low confidence:" in html
    assert "No period free of black content could be found." in html


def test_brng_normal_confidence_renders_no_caveat():
    outputs = {**_FRAME_OUTPUTS_BASE,
               'brng_analysis': _brng_payload(period_confidence="normal")}
    assert "Low confidence:" not in gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")


def test_brng_caveat_absent_for_results_predating_the_field():
    """Older sidecars have no period_confidence key at all."""
    outputs = {**_FRAME_OUTPUTS_BASE, 'brng_analysis': _brng_payload()}
    assert "Low confidence:" not in gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")


def test_brng_caveat_falls_back_to_generic_text_without_a_note():
    outputs = {**_FRAME_OUTPUTS_BASE,
               'brng_analysis': _brng_payload(period_confidence="last_resort")}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")

    assert "Low confidence:" in html
    assert "could not be placed on picture content" in html


def test_brng_partial_coverage_renders_its_own_caveat():
    """Incomplete is a different claim from wrong — the wording must differ."""
    outputs = {**_FRAME_OUTPUTS_BASE, 'brng_analysis': _brng_payload(
        period_confidence="partial_coverage",
        period_confidence_note="Only 2 of 3 analysis periods could be examined.",
    )}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")

    assert "Partial coverage:" in html
    assert "Only 2 of 3 analysis periods could be examined." in html
    # Must not claim the sample is unrepresentative — the analyzed periods are valid
    assert "Low confidence:" not in html
    assert "indicative only" not in html


def test_brng_partial_coverage_falls_back_to_generic_text():
    outputs = {**_FRAME_OUTPUTS_BASE,
               'brng_analysis': _brng_payload(period_confidence="partial_coverage")}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")

    assert "Partial coverage:" in html
    assert "Some analysis periods could not be examined." in html


def test_brng_unknown_confidence_value_still_warns():
    """A level added later must not render as if nothing were wrong."""
    outputs = {**_FRAME_OUTPUTS_BASE,
               'brng_analysis': _brng_payload(period_confidence="something_new")}
    html = gr.generate_frame_analysis_html(outputs, "JPC_AV_02222")

    assert "Reduced confidence:" in html


# ===========================================================================
# Analysis Period Selection block
# ===========================================================================

def _period_outputs(**overrides):
    """A frame_outputs dict shaped like the collector builds it.

    The sibling renderers index some keys directly rather than using .get(),
    which is fine by contract — they are only ever handed the full dict.
    """
    outputs = {
        'border_visualization': None, 'border_data': None,
        'brng_analysis': None, 'brng_unavailable_reason': None,
        'brng_thumbnails': [], 'signalstats_analysis': None,
        'enhanced_frame_analysis': None, 'dropped_sample_spectrogram': None,
        'dropped_sample_detection': None, 'duplicate_frame_detection': None,
        'bin_scoring': None, 'period_evidence': None, 'unanalyzable_regions': None,
    }
    outputs.update(overrides)
    return outputs


def test_period_selection_absent_without_inputs():
    """A report from before this was recorded renders exactly as it did."""
    assert gr._render_frame_periods_html(_period_outputs()) == ""


def test_period_selection_lists_what_earned_each_period():
    html = gr._render_frame_periods_html(_period_outputs(period_evidence=[
        {'start': 985.0, 'duration': 60,
         'evidence': [{'start': 1010.0, 'score': 0.99, 'dominant_family': 'impulsive'}]},
    ]))
    assert "id='section-period-selection'" in html
    assert "Period 1" in html
    assert "dropouts / concealment" in html


def test_period_selection_says_when_nothing_stood_out():
    """An empty evidence list is a finding, not a gap in the data."""
    html = gr._render_frame_periods_html(_period_outputs(period_evidence=[
        {'start': 27.0, 'duration': 60, 'evidence': []},
    ]))
    assert "stood out" in html


def test_period_selection_lists_unanalyzable_regions_with_reasons():
    html = gr._render_frame_periods_html(_period_outputs(unanalyzable_regions=[
        {'start': 2080.0, 'end': 2100.0, 'duration': 20.0,
         'reasons': ['average luma below broadcast black (54)']},
    ]))
    assert "Regions excluded as unanalyzable" in html
    assert "below broadcast black" in html


def test_period_selection_names_the_tags_behind_each_exclusion():
    """Black and bars dominate the list, so the copy has to say what the
    other reasons were measured from — otherwise every row reads the same."""
    html = gr._render_frame_periods_html(_period_outputs(unanalyzable_regions=[
        {'start': 0.0, 'end': 10.0, 'duration': 10.0,
         'reasons': ['no picture frames (all black or excluded)']},
    ]))
    assert "black leader or tail" in html
    for tag in ("YMAX", "YAVG", "ssim.All", "YDIF",
                "idet.repeated.current_frame", "VREP",
                "entropy.normalized_entropy.normal.Y"):
        assert tag in html, tag


def test_period_selection_names_the_available_measures():
    """A family never measured cannot have steered anything."""
    html = gr._render_frame_periods_html(_period_outputs(
        bin_scoring={'metrics': ['psnr', 'signalstats']}))
    assert "signalstats" in html
    assert "Measures available" in html


def test_period_selection_lists_every_region():
    """Nothing is truncated: a static report has no way to expand a summary."""
    regions = [{'start': float(i * 100), 'end': float(i * 100 + 10),
                'duration': 10.0, 'reasons': ['no picture frames']}
               for i in range(20)]
    html = gr._render_frame_periods_html(_period_outputs(unanalyzable_regions=regions))
    assert "more" not in html.split("Regions excluded")[1]
    assert html.count("no picture frames") == 20


def test_period_selection_lists_every_scoring_moment():
    """A 60s period holds six bins; truncating at four hid rows behind a
    "+2 more" that nothing could expand."""
    evidence = [{'start': float(1000 + i * 10), 'score': 0.9 - i * 0.05,
                 'dominant_family': 'impulsive'} for i in range(6)]
    html = gr._render_frame_periods_html(_period_outputs(period_evidence=[
        {'start': 1000.0, 'duration': 60, 'evidence': evidence}]))
    assert html.count("dropouts / concealment") == 6
    assert "more</div>" not in html


def test_period_selection_renders_inside_the_frame_analysis_section():
    html = gr.generate_frame_analysis_html(_period_outputs(period_evidence=[
        {'start': 985.0, 'duration': 60, 'evidence': []}]), "JPC_AV_TEST")
    assert "id='section-period-selection'" in html
    assert 'id="section-frame-analysis"' in html


def _scoring_bin(start, score, **overrides):
    """One row of the per-bin series, carrying every metric by default."""
    row = {
        'start': start, 'score': score,
        'dominant_family': ('impulsive' if isinstance(score, (int, float)) and score > 0.5
                            else 'legality'),
        'brng_mean': 0.08, 'brng_mean_rank': 0.3,
        'satmax_max': 340.0, 'satmax_max_rank': 0.1,
        'tout_mean': 0.021, 'tout_mean_rank': 0.9,
        'vrep_mean': 0.004, 'vrep_mean_rank': 0.6,
        'deflicker_absmax': 2.4, 'deflicker_absmax_rank': 0.4,
    }
    row.update(overrides)
    return row


def _scoring(bins=None, **overrides):
    """A bin_scoring dict shaped like frame_analysis writes it."""
    out = {'metrics': ['signalstats'], 'bit_depth_10': True,
           'bins': bins if bins is not None else [
               _scoring_bin(0.0, 0.1), _scoring_bin(10.0, 0.9)]}
    out.update(overrides)
    return out


def test_period_chart_plots_the_composite_and_all_five_metrics():
    """Every metric that steers selection, not just the impulsive pair.

    The complaint this pins: a chart showing only TOUT and VREP cannot explain
    a period won on legality, which is 40% of the score's weight.
    """
    html = gr._make_period_score_chart_html(_scoring(), [], [], 'JPC_AV_TEST')
    assert 'Composite score' in html
    for label in ('Out-of-range pixels (BRNG)', 'Illegal chroma (SATMAX)',
                  'Dropouts (TOUT)', 'Concealment (VREP)',
                  'Brightness instability (deflicker)'):
        assert label in html


def test_period_chart_plots_ranks_not_raw_readings():
    """The five have no common physical scale, so the axis has to be rank.

    BRNG at 40% of pixels against TOUT at 2% on one axis of physical units
    would draw the impulsive evidence as a line along zero.
    """
    html = gr._make_period_score_chart_html(_scoring(bins=[
        _scoring_bin(0.0, 0.1, brng_mean=0.40, brng_mean_rank=0.2,
                     tout_mean=0.02, tout_mean_rank=0.95),
        _scoring_bin(10.0, 0.9),
    ]), [], [])
    assert 'Rank within this file' in html
    # The raw readings ride along in the hover instead.
    assert '40.00% of pixels' in html
    assert '2.00% of pixels' in html


def test_period_chart_absent_for_a_report_without_the_series():
    """Reports written before the series was recorded render as they did."""
    assert gr._make_period_score_chart_html(None, [], []) == ""
    assert gr._make_period_score_chart_html({'metrics': ['signalstats']}, [], []) == ""


def test_period_chart_omits_a_metric_the_report_never_carried():
    """Unmeasured must not be drawn flat along zero — that reads as clean."""
    unmeasured = {'vrep_mean': None, 'vrep_mean_rank': None,
                  'deflicker_absmax': None, 'deflicker_absmax_rank': None}
    html = gr._make_period_score_chart_html(_scoring(bins=[
        _scoring_bin(0.0, 0.1, **unmeasured),
        _scoring_bin(10.0, 0.9, **unmeasured),
    ]), [], [])
    assert 'Out-of-range pixels (BRNG)' in html
    assert 'Concealment (VREP)' not in html
    assert 'Brightness instability (deflicker)' not in html


def test_period_chart_quotes_the_satmax_limit_in_the_reports_scale():
    assert '355' in gr._make_period_score_chart_html(_scoring(), [], [])
    assert '89' in gr._make_period_score_chart_html(
        _scoring(bit_depth_10=False), [], [])


def test_period_chart_marks_the_bins_that_earned_a_period():
    html = gr._make_period_score_chart_html(
        _scoring(),
        [{'start': 10.0, 'duration': 60,
          'evidence': [{'start': 10.0, 'score': 0.9, 'dominant_family': 'impulsive'}]}],
        [])
    assert 'Earned a period' in html


def test_period_chart_survives_malformed_rows():
    """JSON off disk: a bad row costs its own point, not the section."""
    html = gr._make_period_score_chart_html(_scoring(bins=[
        {'start': 'not a number', 'score': 0.4},
        _scoring_bin(10.0, 'nope'),
        _scoring_bin(20.0, 0.9),
    ]), [], [{'start': None, 'end': None}])
    assert 'Composite score' in html


def test_period_chart_renders_inside_the_period_selection_section():
    html = gr._render_frame_periods_html(
        _period_outputs(bin_scoring=_scoring(), period_evidence=[
            {'start': 10.0, 'duration': 60, 'evidence': []}]),
        'JPC_AV_TEST')
    assert "id='section-period-selection'" in html
    assert 'Composite score' in html


def test_period_selection_anchor_is_a_known_toc_entry():
    """The TOC reads anchors back out of the markup; the pair must agree."""
    import inspect
    source = inspect.getsource(gr.write_html_report)
    assert "('section-period-selection', 'Analysis Period Selection')" in source


# ---------------------------------------------------------------------------
# Dropped-sample spectrogram markers
# ---------------------------------------------------------------------------

# showspectrumpic's image size for a 1280x480 plot with its legend margins.
_SPECTRO_W, _SPECTRO_H = 1564, 608


def _blank_spectrogram():
    """Black image the size showspectrumpic gives a 1280x480 plot with legend."""
    import numpy as np
    return np.zeros((_SPECTRO_H, _SPECTRO_W, 3), dtype=np.uint8)


def _px(pct):
    return pct / 100.0 * _SPECTRO_W


def test_spectrogram_markers_land_at_the_finding_times():
    marks = gr._spectrogram_markers(_SPECTRO_W, _SPECTRO_H, 40.0,
                                    [("S1", 20.0, "tip")], [("G1", 10.0, 14.0, "tip")])
    assert [m['label'] for m in marks] == ['G1', 'S1']  # time order
    gap, splice = marks
    x0 = (_SPECTRO_W - 1280) // 2  # legend margin
    assert abs(_px(splice['left'] + splice['width'] / 2) - (x0 + 0.5 * 1279)) < 1
    assert abs(_px(splice['width']) - gr._MIN_MARK_PX) < 0.01  # widened from a hairline
    assert abs(_px(gap['left']) - (x0 + 0.25 * 1279)) < 1
    assert abs(_px(gap['left'] + gap['width']) - (x0 + 0.35 * 1279)) < 1
    # Vertically the marks run from the image top (where the label stem
    # meets them) to just past the plot's bottom edge, so the end tick never
    # covers the lowest frequency rows.
    y0 = (_SPECTRO_H - 480) // 2
    over = gr._MARK_OVERHANG_PX
    mark_h = y0 + 480 + over
    assert gap['top'] == 0
    assert abs(gap['height'] / 100 * _SPECTRO_H - mark_h) < 0.01
    assert abs(gap['over'] / 100 * mark_h - over) < 0.01


def test_spectrogram_marker_labels_stagger_when_crowded():
    marks = gr._spectrogram_markers(_SPECTRO_W, _SPECTRO_H, 3600.0,
                                    [("S1", 100.0, ""), ("S2", 101.0, ""), ("S3", 2000.0, "")], [])
    assert [m['row'] for m in marks] == [0, 1, 0]


def test_spectrogram_with_unexpected_geometry_is_left_unmarked():
    assert gr._spectrogram_markers(600, 300, 40.0, [("S1", 20.0, "")], []) == []
    assert gr._spectrogram_markers(_SPECTRO_W, _SPECTRO_H, 0.0, [("S1", 20.0, "")], []) == []


def test_dropped_sample_report_labels_findings_and_notes_other_streams(tmp_path):
    import cv2
    png = tmp_path / "v_spectrogram.png"
    cv2.imwrite(str(png), _blank_spectrogram())
    data = {
        'status': 'critical', 'message': 'x', 'spike_count': 2, 'audio_duration': 40.0,
        'splice_events': [{'time_s': 4.0, 'stream': 0, 'timecode': '00:00:04:00', 'score': 90, 'step_dbfs': -20},
                          {'time_s': 9.0, 'stream': 1, 'timecode': '00:00:09:00', 'score': 90, 'step_dbfs': -20}],
        'silence_gaps': [{'start_s': 13.0, 'end_s': 14.0, 'stream': 0, 'duration_ms': 1000.0},
                         {'start_s': 13.0, 'end_s': 14.0, 'stream': 1, 'duration_ms': 1000.0}],
    }
    html = gr.generate_dropped_sample_html(
        {'dropped_sample_detection': data, 'dropped_sample_spectrogram': str(png)})
    for label in ('>S1<', '>S2<', '>G1<'):
        assert label in html
    # Stream-1 findings are marked over the picture and link to their rows.
    assert 'href="#dropped-sample-S1"' in html and 'id="dropped-sample-S1"' in html
    assert 'href="#dropped-sample-G1"' in html and 'id="dropped-sample-G1"' in html
    assert 'href="#dropped-sample-S2"' not in html  # stream 2: table only
    assert 'title="S1 · splice at 00:00:04:00' in html
    # Pills live in a strip above the image, not on the plot.
    # Each pill sits on a stem of its stripe, which meets the mark below.
    labels = html.index('class="spectro-labels"')
    assert labels < html.index('class="spectro-band spectro-stem') < html.index('class="spectro-figure"')
    assert html.index('class="spectro-figure"') < html.index('class="spectro-band spectro-mark')
    assert 'Highlighted:' in html
    assert '1 finding(s) on other audio streams' in html  # S2 is on stream 2


def _finding_media_data():
    return {
        'status': 'critical', 'message': 'x', 'spike_count': 1,
        'silence_gaps': [{'start_s': 13.0, 'end_s': 13.05, 'stream': 0, 'duration_ms': 50.0,
                          'start_timecode': '00:00:13:00', 'waveform_file': 'V_dropped_samples/G1_waveform.png',
                          'clip_file': 'V_dropped_samples/G1_clip.flac', 'clip_offset_s': 4.0}],
        'splice_events': [{'time_s': 4.0, 'stream': 0, 'timecode': '00:00:04:00', 'score': 90, 'step_dbfs': -20}],
    }


def test_dropped_sample_report_embeds_waveforms_and_clips(tmp_path):
    (tmp_path / 'V_dropped_samples').mkdir()
    (tmp_path / 'V_dropped_samples' / 'G1_waveform.png').write_bytes(b'png')
    (tmp_path / 'V_dropped_samples' / 'G1_clip.flac').write_bytes(b'flac')
    html = gr.generate_dropped_sample_html(
        {'dropped_sample_detection': _finding_media_data(), 'dropped_sample_media_dir': str(tmp_path)})
    assert 'src="data:image/png;base64,cG5n"' in html
    assert 'src="data:audio/flac;base64,ZmxhYw=="' in html
    assert 'Finding is 4.0 s into the clip' in html
    assert '1 more finding(s)' in html  # the splice has no media


def test_dropped_sample_report_without_media_is_unchanged(tmp_path):
    """Older sidecars name no media, and the files may have been removed."""
    data = _finding_media_data()
    for outputs in ({'dropped_sample_media_dir': str(tmp_path)}, {}):
        html = gr.generate_dropped_sample_html({'dropped_sample_detection': data, **outputs})
        assert '<audio' not in html and 'Waveforms and audio clips:' not in html
        assert '>G1<' in html


def test_spectrogram_marker_classes_are_styled():
    import inspect
    head = inspect.getsource(gr._report_head_html)
    for cls in ('.spectro-wrap', '.spectro-labels', '.spectro-figure', '.spectro-band', '.spectro-stem', '.spectro-mark',
                '.spectro-splice', '.spectro-gap', '.spectro-pill', '.spectro-key', 'tr.spectro-row:target'):
        assert cls in head
