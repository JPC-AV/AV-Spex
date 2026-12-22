"""The GUI must not announce success when files in the batch failed."""

from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6")

from AV_Spex.utils.batch_report import DirectoryOutcome, FAILED


def _handler(outcomes, total, report_path=None):
    from AV_Spex.gui.gui_main_window.gui_main_window_processing import MainWindowProcessing
    from AV_Spex.processing.avspex_processor import AVSpexProcessor

    processor = AVSpexProcessor()
    processor.total_directories = total
    processor.outcomes = outcomes
    processor.batch_report_path = report_path
    main_window = MagicMock()
    main_window.worker.user_cancelled = False
    main_window.worker.dry_run = False
    main_window.worker.processor = processor
    return MainWindowProcessing(main_window), main_window.processing_window


def _statuses(window):
    return [c.args[0] for c in window.update_status.call_args_list]


def test_failed_files_are_reported(qapp, silent_dialogs):
    handler, window = _handler([DirectoryOutcome("/x/JPC_AV_02594", FAILED, "OSError: gone")], 19)
    handler.on_processing_time("01:00:00")
    handler.on_worker_finished()

    assert _statuses(window)[-1] == (
        "Processing finished with errors: 18 of 19 completed, 1 failed"
    )
    (kind, _title, text), = silent_dialogs
    assert kind == "warning"
    assert "18 of 19 completed, 1 failed" in text
    assert "JPC_AV_02594: OSError: gone" in text


def test_long_failure_list_is_capped_in_the_dialog(qapp, silent_dialogs):
    handler, _ = _handler([DirectoryOutcome(f"/x/t{i}", FAILED, "bad") for i in range(12)], 12)
    handler.on_processing_time("01:00:00")
    text = silent_dialogs[0][2]
    assert "t9: bad" in text and "t10: bad" not in text
    assert "and 2 more" in text


def test_clean_batch_still_reports_success(qapp, silent_dialogs):
    handler, window = _handler([DirectoryOutcome("/x/a"), DirectoryOutcome("/x/b")], 2)
    handler.on_processing_time("01:00:00")
    handler.on_worker_finished()

    assert _statuses(window)[-1] == "Processing completed successfully!"
    assert silent_dialogs == [("information", "Complete", "Processing completed in 01:00:00!")]


@pytest.mark.parametrize("button, opened", [("Open", True), ("Ok", False)])
def test_open_button_opens_the_batch_report(qapp, monkeypatch, button, opened):
    from AV_Spex.gui.gui_main_window import gui_main_window_processing as mod
    urls, texts = [], []

    def fake_information(_parent, _title, text, *_a):
        texts.append(text)
        return getattr(mod.QMessageBox.StandardButton, button)

    monkeypatch.setattr(mod.QMessageBox, "information", staticmethod(fake_information))
    monkeypatch.setattr(mod.QDesktopServices, "openUrl", staticmethod(urls.append))
    handler, _ = _handler([DirectoryOutcome("/x/a", errors=["hash mismatch"])], 2, "/logs/r.html")
    handler.on_processing_time("01:00:00")

    assert "1 completed file logged errors" in texts[0]
    assert [u.toLocalFile() for u in urls] == (["/logs/r.html"] if opened else [])
