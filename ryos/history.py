"""Presentation helpers for run-history rows.

Pure and Tk-free, in the same spirit as ``search`` / ``grouping`` /
``screens``: the formatting decisions are the part worth testing, and keeping
them out of the dialog means they can be tested without a display.

A row is the tuple ``ScriptDB.list_runs`` returns:
``(id, script_id, pipeline_id, kind, name, started_at, finished_at, status,
exit_code, step_index, trigger_source)``.
"""
from datetime import datetime

from . import failurepatterns

# Column widths for the monospace list in RunHistoryDialog. The dialog's header
# label is built from the same numbers, so the two can't drift apart.
_W_WHEN = 17
_W_STATUS = 9
_W_TOOK = 8
_W_EXIT = 5
_W_BY = 10

#: The same words the rows use for an outcome ("● OK", "● Failed").
_STATUS_MARK = {
    "ok": "✓ OK",
    "error": "✗ Failed",
    "stopped": "· Stopped",
}


def parse_stamp(value) -> datetime | None:
    """Best-effort datetime from a stored ISO string; None when unusable.

    History rows can outlive the code that wrote them, so an unparseable
    timestamp renders as a blank column rather than raising in a list redraw.
    """
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def format_when(started_at) -> str:
    """'MM-DD HH:MM:SS' — no year, because history is pruned to months."""
    stamp = parse_stamp(started_at)
    return stamp.strftime("%m-%d %H:%M:%S") if stamp else "—"


def format_duration(started_at, finished_at) -> str:
    """Elapsed time between two stamps: '4.2s', '2m 05s', or '—'.

    Switches to minutes at 60s and pads the seconds, so the column stays
    aligned in a monospace list.
    """
    start, end = parse_stamp(started_at), parse_stamp(finished_at)
    if start is None or end is None:
        return "—"
    secs = (end - start).total_seconds()
    if secs < 0:
        return "—"
    if secs < 60:
        return f"{secs:.1f}s"
    return f"{int(secs // 60)}m {int(secs % 60):02d}s"


def format_status(status) -> str:
    """A marked status label; unknown values pass through unchanged."""
    return _STATUS_MARK.get(status, status or "—")


#: Who started a run, from runs.trigger_source: the window (a click), a
#: schedule, a pipeline (its steps), start-up, the command line, an agent.
_SOURCE_WORD = {
    "manual": "You",
    "schedule": "Schedule",
    "pipeline": "Pipeline",
    "startup": "Startup",
    "cli": "CLI",
    "agent": "Agent",
    "trigger": "Trigger",
}


def format_source(source) -> str:
    """Who started it, in a word; an unknown source passes through."""
    return _SOURCE_WORD.get(source, source or "—")


def format_exit_code(exit_code) -> str:
    """Exit code, or '—' when the run never produced one (a launch failure)."""
    return "—" if exit_code is None else str(exit_code)


def describe(row) -> str:
    """The 'what' column: the item's name, with a step number when it has one."""
    name = row[4] or ""
    step_index = row[9]
    if row[3] == "step" and step_index is not None:
        return f"step {step_index}  {name}"
    return name


def format_run_row(row) -> str:
    """One fixed-width line for the history list."""
    return (f"{format_when(row[5]):<{_W_WHEN}}"
            f"{format_status(row[7]):<{_W_STATUS}}"
            f"{format_duration(row[5], row[6]):>{_W_TOOK}}  "
            f"{format_exit_code(row[8]):>{_W_EXIT}}   "
            f"{format_source(row[10] if len(row) > 10 else None):<{_W_BY}}"
            f"{describe(row)}")


def header_row() -> str:
    """Column headings aligned to format_run_row."""
    return (f"{'WHEN':<{_W_WHEN}}{'STATUS':<{_W_STATUS}}{'TOOK':>{_W_TOOK}}  "
            f"{'EXIT':>{_W_EXIT}}   {'BY':<{_W_BY}}WHAT")


def format_failure(reason: dict) -> str:
    """The line under a run failed by a failure pattern: which rule, which line."""
    return "    ↳ " + failurepatterns.describe(reason)


def run_lines(rows, failures: dict) -> list[str]:
    """The header, then each row, each followed by why a pattern failed it."""
    lines = [header_row()]
    for row in rows:
        lines.append(format_run_row(row))
        reason = failures.get(row[0])
        if reason:
            lines.append(format_failure(reason))
    return lines


def clear_prompt(count: int) -> str:
    """The Clear history question: how many runs go, and that it is final."""
    plural = "s" if count != 1 else ""
    return (f"Delete the {count} recorded run{plural} shown here? "
            "This can't be undone.")


def summarize(rows) -> str:
    """'12 runs · 10 passed · 2 failed', or a note when there are none."""
    rows = list(rows)
    if not rows:
        return "No runs recorded yet."
    ok = sum(1 for r in rows if r[7] == "ok")
    stopped = sum(1 for r in rows if r[7] == "stopped")
    plural = "s" if len(rows) != 1 else ""
    text = f"{len(rows)} run{plural} · {ok} passed · {len(rows) - ok - stopped} failed"
    return text + (f" · {stopped} stopped" if stopped else "")


def prune_run_history(db, settings: dict) -> int:
    """Drop run history past the retention window, at start. Best-effort: a
    failure here must never stop the app from opening. Returns rows removed."""
    from .logger import get_logger
    log = get_logger("history")
    try:
        days = int(settings.get("history_retention_days", 90))
    except (TypeError, ValueError):
        days = 90
    try:
        removed = db.prune_runs(days)
    except Exception:
        log.warning("Could not prune run history", exc_info=True)
        removed = 0
    try:
        db.sweep_outputs()
    except Exception:
        log.warning("Could not tidy the saved run output", exc_info=True)
    if removed:
        log.info("Pruned %d run history rows older than %d days", removed, days)
    return removed
