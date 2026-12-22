"""Tests for utils.batch_report."""

import os

from AV_Spex.utils import batch_report as br
from AV_Spex.utils.log_setup import logger


def test_collector_is_capped_and_detached():
    outcome = br.DirectoryOutcome("/x/tape")
    with br.collect_errors(outcome):
        logger.error("")
        for i in range(br.MAX_ERRORS_PER_DIRECTORY + 3):
            logger.error(f"bad frame {i}")
    logger.error("after the block")

    assert len(outcome.errors) == br.MAX_ERRORS_PER_DIRECTORY
    assert outcome.errors_dropped == 3
    assert "...and 3 more" in br._render_details(1, outcome)


def test_links_to_the_video_report(tmp_path):
    tape = tmp_path / "JPC AV #1"
    tape.mkdir()
    (tape / "JPC_AV_1_avspex_report.html").write_text("x")
    path = br.write_batch_report([br.DirectoryOutcome(str(tape))], 5)
    page = open(path, encoding="utf-8").read()
    assert "JPC%20AV%20%231/JPC_AV_1_avspex_report.html" in page
    assert "No errors were logged." in page


def test_save_button_suggests_the_reports_own_filename():
    path = br.write_batch_report([br.DirectoryOutcome("/x/tape")], 5)
    page = open(path, encoding="utf-8").read()
    assert f'data-filename="{os.path.basename(path)}"' in page
    assert "getElementById('save-copy')" in page


def test_unwritable_log_directory_returns_none(monkeypatch, tmp_path):
    monkeypatch.setattr(br, "get_log_directory", lambda: str(tmp_path / "missing"))
    assert br.write_batch_report([br.DirectoryOutcome("/x")], 5) is None
