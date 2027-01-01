#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Batch report: one HTML page saying what went wrong across a whole run.

The per-file HTML report describes one video. This one is for coming back to a
long batch: which directories completed, which failed and why, and every error
logged along the way, including those from files that did complete (a fixity
mismatch or a MediaConch failure does not stop a file).

It is written to the AV Spex log directory rather than beside the videos: a batch
can span several folders, and a dropped network share is one of the failures it
has to be able to report.
"""

import html
import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from AV_Spex.utils.log_setup import logger, get_log_directory, format_elapsed

COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"
NOT_STARTED = "not started"

# "Save a copy" button. Chrome's save dialog lets the user pick a folder; other
# browsers have no such API, so there it is an ordinary download. The page saves
# its own markup because a file:// page cannot offer its own file as a download.
_SAVE_SCRIPT = """
document.getElementById('save-copy').addEventListener('click', async function () {
    const name = this.dataset.filename;
    const page = '<!DOCTYPE html>\\n' + document.documentElement.outerHTML;
    const blob = new Blob([page], {type: 'text/html'});
    if (window.showSaveFilePicker) {
        try {
            const file = await window.showSaveFilePicker({suggestedName: name});
            const out = await file.createWritable();
            await out.write(blob);
            await out.close();
            return;
        } catch (err) {
            if (err.name === 'AbortError') return;  // user pressed Cancel
        }
    }
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
});
"""

# A broken file can log the same kind of error thousands of times
MAX_ERRORS_PER_DIRECTORY = 200


@dataclass
class DirectoryOutcome:
    """How one source directory in the batch turned out."""
    source_directory: str
    status: str = COMPLETED
    reason: str = ""                            # why it failed; empty otherwise
    errors: list = field(default_factory=list)  # messages logged at ERROR or above
    errors_dropped: int = 0                     # how many went over the cap
    elapsed_seconds: float = 0.0

    @property
    def name(self):
        return os.path.basename(os.path.normpath(self.source_directory))


class _ErrorCollector(logging.Handler):
    """Copies ERROR and CRITICAL messages onto a DirectoryOutcome."""

    def __init__(self, outcome):
        super().__init__(logging.ERROR)
        self.setFormatter(logging.Formatter('%(message)s'))
        self.outcome = outcome

    def emit(self, record):
        try:
            message = self.format(record).strip()
        except Exception:
            self.handleError(record)
            return
        if not message:
            return
        if len(self.outcome.errors) >= MAX_ERRORS_PER_DIRECTORY:
            self.outcome.errors_dropped += 1
        else:
            self.outcome.errors.append(message)


@contextmanager
def collect_errors(outcome):
    """Record everything logged at ERROR or above inside the block onto outcome."""
    collector = _ErrorCollector(outcome)
    logger.addHandler(collector)
    try:
        yield outcome
    finally:
        logger.removeHandler(collector)
        collector.close()


def _file_link(path, text):
    return f'<a href="{html.escape(Path(path).absolute().as_uri())}">{html.escape(text)}</a>'


def _video_report_link(source_directory):
    """Link to the directory's own HTML report, or '' if there isn't one."""
    try:
        reports = sorted(
            p for p in Path(source_directory).glob("*_avspex_report.html")
            if not p.name.startswith(".")
        )
    except OSError:
        return ""
    return _file_link(reports[0], "Video report") if reports else ""


def _status_label(outcome):
    if outcome.status == COMPLETED and outcome.errors:
        return "completed, errors logged", "warn"
    css = {COMPLETED: "ok", FAILED: "bad"}.get(outcome.status, "idle")
    return outcome.status, css


def _error_count(outcome):
    return len(outcome.errors) + outcome.errors_dropped


def _render_row(index, outcome):
    label, css = _status_label(outcome)
    count = _error_count(outcome)
    has_details = outcome.reason or count
    name = html.escape(outcome.name)
    if has_details:
        name = f'<a href="#dir-{index}">{name}</a>'
    elapsed = "" if outcome.status == NOT_STARTED else format_elapsed(outcome.elapsed_seconds)
    return (
        f'<tr><td>{index}</td><td>{name}</td><td class="{css}">{label}</td>'
        f'<td>{count or ""}</td><td>{elapsed}</td>'
        f'<td>{_video_report_link(outcome.source_directory)}</td></tr>'
    )


def _render_details(index, outcome):
    if not (outcome.reason or outcome.errors):
        return ""
    label, css = _status_label(outcome)
    parts = [
        f'<section id="dir-{index}"><h3>{html.escape(outcome.name)} '
        f'<span class="{css}">{label}</span></h3>'
        f'<p class="path">{html.escape(outcome.source_directory)}</p>'
    ]
    if outcome.reason:
        parts.append(f'<p><strong>Reason:</strong> {html.escape(outcome.reason)}</p>')
    if outcome.errors:
        parts.append('<p>Errors logged, in order:</p>')
        parts.extend(f'<pre>{html.escape(message)}</pre>' for message in outcome.errors)
    if outcome.errors_dropped:
        parts.append(
            f'<p>...and {outcome.errors_dropped} more. '
            f'The AV Spex log has all of them.</p>'
        )
    parts.append('</section>')
    return "".join(parts)


def render_batch_report(outcomes, total_seconds, finished_at, filename):
    """Return the report as a self-contained HTML document."""
    counts = {
        status: sum(o.status == status for o in outcomes)
        for status in (COMPLETED, FAILED, CANCELLED, NOT_STARTED)
    }
    summary = ", ".join(f"{n} {status}" for status, n in counts.items() if n)
    with_errors = sum(o.status == COMPLETED and bool(o.errors) for o in outcomes)
    if with_errors:
        summary += f" ({with_errors} of the completed logged errors)"

    rows = "\n".join(_render_row(i, o) for i, o in enumerate(outcomes, 1))
    details = "\n".join(filter(None, (_render_details(i, o) for i, o in enumerate(outcomes, 1))))
    if not details:
        details = "<p>No errors were logged.</p>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>AV Spex Batch Report</title>
<style>
body {{ font-family: Arial, sans-serif; background: #fcfdff; color: #4d2b12; margin: 30px; }}
h1 {{ font-size: 24px; color: #378d6a; }}
h2 {{ font-size: 20px; color: #0a5f1c; margin-top: 30px; }}
table {{ border-collapse: collapse; }}
th, td {{ border: 1px solid #d0c0b0; padding: 6px 12px; text-align: left; }}
th {{ background: #f5e9e3; }}
section {{ border-top: 1px solid #d0c0b0; margin-top: 20px; }}
pre {{ background: #f8f6f3; border-left: 3px solid #d0c0b0; padding: 8px; margin: 6px 0;
      white-space: pre-wrap; overflow-wrap: anywhere; }}
.path {{ color: #6b5344; overflow-wrap: anywhere; }}
.ok {{ color: #0a5f1c; }}
.bad {{ color: #b02a37; font-weight: bold; }}
.warn {{ color: #856404; font-weight: bold; }}
.idle {{ color: #6b5344; }}
#save-copy {{ font-size: 14px; padding: 6px 14px; color: #4d2b12; background: #f5e9e3;
             border: 1px solid #d0c0b0; border-radius: 4px; cursor: pointer; }}
@media print {{ #save-copy {{ display: none; }} }}
</style>
</head>
<body>
<h1>AV Spex Batch Report</h1>
<p><strong>{len(outcomes)} in batch: {html.escape(summary)}</strong></p>
<p>Finished {finished_at.strftime('%Y-%m-%d %H:%M:%S')}, total time {format_elapsed(total_seconds)}</p>
<p><button id="save-copy" type="button" data-filename="{html.escape(filename)}">Save a copy...</button></p>
<table>
<tr><th>#</th><th>Directory</th><th>Status</th><th>Errors</th><th>Time</th><th>Report</th></tr>
{rows}
</table>
<h2>Details</h2>
{details}
<script>{_SAVE_SCRIPT}</script>
</body>
</html>
"""


def write_batch_report(outcomes, total_seconds):
    """Write the report to the log directory.

    Returns:
        str: Path to the report, or None if it could not be written. Never
            raises: the batch it describes is already over.
    """
    finished_at = datetime.now()
    try:
        filename = f"{finished_at.strftime('%Y-%m-%d_%H-%M-%S')}_AVSpex_batch_report.html"
        path = os.path.join(get_log_directory(), filename)
        document = render_batch_report(outcomes, total_seconds, finished_at, filename)
        # surrogateescape'd filenames must not stop the report being written
        with open(path, 'w', encoding='utf-8', errors='replace') as f:
            f.write(document)
    except Exception as e:
        logger.warning(f"Could not write the batch report: {e}\n")
        return None
    logger.info(f"Batch report: {path}\n")
    return path
