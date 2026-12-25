"""How long a run usually takes, from its history: pure, no Qt.

Rows are the tuples ``ScriptDB.list_runs`` returns, newest first. Only
successful runs count: a failure or a stop ends early and says nothing about
how long the work takes.
"""
from __future__ import annotations

import math
import statistics

from . import history
from .db import RUN_PIPELINE, RUN_SCRIPT

SAMPLE = 10
ENOUGH = 3
_SEP = "  ·  "


def durations(rows, limit: int) -> list[float]:
    found: list[float] = []
    for row in rows:
        if row[7] != "ok":
            continue
        start, end = history.parse_stamp(row[5]), history.parse_stamp(row[6])
        if start is None or end is None:
            continue
        try:
            secs = (end - start).total_seconds()
        except TypeError:
            continue
        if secs < 0:
            continue
        found.append(secs)
        if len(found) == limit:
            break
    return found


def usual_seconds(rows) -> float | None:
    """Median duration of the newest SAMPLE successful rows, or None when
    fewer than ENOUGH usable ones exist."""
    newest = durations(rows, SAMPLE)
    if len(newest) < ENOUGH:
        return None
    return statistics.median(newest)


def for_item(db, kind: str, item_id: int) -> float | None:
    """The usual duration of one script or pipeline, read from history."""
    if kind == "pipeline":
        rows = db.list_runs(pipeline_id=item_id, kinds=(RUN_PIPELINE,),
                            statuses=("ok",), limit=SAMPLE)
    else:
        rows = db.list_runs(script_id=item_id, kinds=(RUN_SCRIPT,),
                            statuses=("ok",), limit=SAMPLE)
    return usual_seconds(rows)


def _hours_minutes(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d} min"


def span(seconds: float) -> str:
    """'45s', '12 min' or '1 h 05 min'."""
    if seconds < 60:
        return f"{max(1, round(seconds))}s"
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min"
    return _hours_minutes(round(seconds / 60))


def time_left(usual: float | None, elapsed: float) -> str:
    """'about 4 min left', 'taking longer than usual', or '' with no estimate."""
    if usual is None:
        return ""
    remaining = usual - elapsed
    if remaining <= 0:
        return "taking longer than usual"
    if remaining < 60:
        return f"about {math.ceil(remaining)}s left"
    minutes = math.ceil(remaining / 60)
    if minutes < 60:
        return f"about {minutes} min left"
    return f"about {_hours_minutes(minutes)} left"


def describe(usual: float | None, elapsed: float) -> str:
    """'usually 12 min  ·  about 4 min left', or '' with no estimate."""
    if usual is None:
        return ""
    return f"usually {span(usual)}{_SEP}{time_left(usual, elapsed)}"
