"""The GUI must not announce success when files in the batch failed."""

from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6")

from AV_Spex.processing.avspex_processor import FailedDirectory


def _handler(failures, total):
    from AV_Spex.gui.gui_main_window.gui_main_window_processing import MainWindowProcessing
    from AV_Spex.processing.avspex_processor import AVSpexProcessor

    processor = AVSpexProcessor()
    processor.total_directories = total
    processor.failed_directories = failures
    main_window = MagicMock()
    main_window.worker.user_cancelled = False
    main_window.worker.dry_run = False
    main_window.worker.processor = processor
    return MainWindowProcessing(main_window), main_window.processing_window


def _statuses(window):
    return [c.args[0] for c in window.update_status.call_args_list]


def test_failed_files_are_reported(qapp, silent_dialogs):
    handler, window = _handler([FailedDirectory("/x/JPC_AV_02594", "OSError: gone")], 19)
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
    handler, _ = _handler([FailedDirectory(f"/x/t{i}", "bad") for i in range(12)], 12)
    handler.on_processing_time("01:00:00")
    text = silent_dialogs[0][2]
    assert "t9: bad" in text and "t10: bad" not in text
    assert "and 2 more" in text


def test_clean_batch_still_reports_success(qapp, silent_dialogs):
    handler, window = _handler([], 2)
    handler.on_processing_time("01:00:00")
    handler.on_worker_finished()

    assert _statuses(window)[-1] == "Processing completed successfully!"
    assert [d[0] for d in silent_dialogs] == ["information"]
