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


@pytest.fixture
def dialogs(monkeypatch):
    """Record completion dialogs as (icon, title, text, report_path)."""
    from AV_Spex.gui.gui_main_window.gui_main_window_processing import MainWindowProcessing
    seen = []
    monkeypatch.setattr(
        MainWindowProcessing, "_show_completion_dialog",
        lambda self, icon, title, text, report_path=None:
            seen.append((icon.name, title, text, report_path)),
    )
    return seen


def _statuses(window):
    return [c.args[0] for c in window.update_status.call_args_list]


def test_failed_files_are_reported(qapp, dialogs):
    handler, window = _handler([DirectoryOutcome("/x/JPC_AV_02594", FAILED, "OSError: gone")], 19)
    handler.on_processing_time("01:00:00")
    handler.on_worker_finished()

    assert _statuses(window)[-1] == (
        "Processing finished with errors: 18 of 19 completed, 1 failed"
    )
    (icon, _title, text, _path), = dialogs
    assert icon == "Warning"
    assert "18 of 19 completed, 1 failed" in text
    assert "JPC_AV_02594: OSError: gone" in text


def test_long_failure_list_is_capped_in_the_dialog(qapp, dialogs):
    handler, _ = _handler([DirectoryOutcome(f"/x/t{i}", FAILED, "bad") for i in range(12)], 12)
    handler.on_processing_time("01:00:00")
    text = dialogs[0][2]
    assert "t9: bad" in text and "t10: bad" not in text
    assert "and 2 more" in text


def test_clean_batch_still_reports_success(qapp, dialogs):
    handler, window = _handler([DirectoryOutcome("/x/a"), DirectoryOutcome("/x/b")], 2)
    handler.on_processing_time("01:00:00")
    handler.on_worker_finished()

    assert _statuses(window)[-1] == "Processing completed successfully!"
    assert dialogs == [
        ("Information", "Complete", "Processing completed in 01:00:00!", None)
    ]


def test_errors_in_completed_files_are_mentioned(qapp, dialogs):
    handler, _ = _handler([DirectoryOutcome("/x/a", errors=["hash mismatch"])], 2, "/logs/r.html")
    handler.on_processing_time("01:00:00")
    assert "1 completed file logged errors" in dialogs[0][2]
    assert dialogs[0][3] == "/logs/r.html"


def _run_real_dialog(monkeypatch, report_path, clicks):
    """Drive the actual QMessageBox, clicking each named button in turn.
    Returns the button labels it offered and any URLs it opened."""
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QMessageBox, QWidget
    from AV_Spex.gui.gui_main_window import gui_main_window_processing as mod

    window = QWidget()
    urls, labels, clicks = [], [], list(clicks)
    monkeypatch.setattr(mod.QDesktopServices, "openUrl", staticmethod(urls.append))
    real_exec = QMessageBox.exec

    def exec_and_click(box):
        by_label = {b.text().replace("&", ""): b for b in box.buttons()}
        labels[:] = sorted(by_label)
        QTimer.singleShot(0, by_label[clicks.pop(0)].click)
        return real_exec(box)

    monkeypatch.setattr(QMessageBox, "exec", exec_and_click)
    mod.MainWindowProcessing(window)._show_completion_dialog(
        QMessageBox.Icon.Information, "Complete", "done", report_path
    )
    assert clicks == []
    return labels, [u.toLocalFile() for u in urls]


def test_dialog_without_a_report_only_offers_ok(qapp, monkeypatch):
    assert _run_real_dialog(monkeypatch, None, ["OK"]) == (["OK"], [])


def test_dialog_can_open_and_then_save_the_report(qapp, monkeypatch, tmp_path):
    from PyQt6.QtWidgets import QFileDialog
    report = tmp_path / "batch.html"
    report.write_text("the report")
    target = tmp_path / "copy.html"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a: (str(target), "")))

    labels, opened = _run_real_dialog(
        monkeypatch, str(report), ["Open Report", "Save Report As...", "OK"]
    )
    assert labels == ["OK", "Open Report", "Save Report As..."]
    assert opened == [str(report)]
    assert target.read_text() == "the report"
    assert report.exists()


@pytest.mark.parametrize("target, warned", [
    ("", False),                       # cancelled
    ("batch.html", False),             # the original itself
    ("missing_folder/copy.html", True),
])
def test_save_as_edge_cases(qapp, monkeypatch, silent_dialogs, tmp_path, target, warned):
    from PyQt6.QtWidgets import QFileDialog
    from AV_Spex.gui.gui_main_window.gui_main_window_processing import MainWindowProcessing
    report = tmp_path / "batch.html"
    report.write_text("the report")
    path = str(tmp_path / target) if target else ""
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a: (path, "")))

    MainWindowProcessing(MagicMock())._save_batch_report_as(str(report))

    assert report.read_text() == "the report"
    assert [d[0] for d in silent_dialogs] == (["warning"] if warned else [])
