from __future__ import annotations

import statistics
import unicodedata
from dataclasses import asdict, dataclass

from . import estimate
from .db import RUN_PIPELINE, RUN_SCRIPT, RUN_STEP

LIMIT = 200
TREND_SAMPLE = 20
TREND_ENOUGH = 6
STEADY_SECONDS = 1
STEADY_PERCENT = 10
STEADY = "steady"
SLOWER = "slower"
FASTER = "faster"
_SEP = "  ·  "
_RIGHT_TO_LEFT = ("R", "AL", "AN")
_LEFT_TO_RIGHT_MARK = "\u200e"


@dataclass(frozen=True)
class Trend:
    direction: str
    percent: int | None


@dataclass(frozen=True)
class StepFailures:
    step: int | None
    name: str
    count: int


@dataclass(frozen=True)
class Stats:
    runs: int
    passed: int
    failed: int
    stopped: int
    usual_seconds: float | None
    trend: Trend | None
    fails_most: StepFailures | None


def success_percent(passed: int, failed: int) -> int | None:
    finished = passed + failed
    if not finished:
        return None
    if not passed:
        return 0
    if not failed:
        return 100
    return min(99, max(1, (200 * passed + finished) // (2 * finished)))


def trend(rows) -> Trend | None:
    seconds = estimate.durations(rows, TREND_SAMPLE)
    if len(seconds) < TREND_ENOUGH:
        return None
    half = len(seconds) // 2
    recent = statistics.median(seconds[:half])
    earlier = statistics.median(seconds[half:2 * half])
    change = abs(recent - earlier)
    if change < STEADY_SECONDS or change * 100 < earlier * STEADY_PERCENT:
        return Trend(STEADY, None)
    direction = SLOWER if recent > earlier else FASTER
    if not recent or not earlier:
        return Trend(direction, None)
    return Trend(direction, round(change / earlier * 100))


def fails_most(step_rows) -> StepFailures | None:
    found: dict[tuple, StepFailures] = {}
    for row in step_rows:
        key = (row[9], row[1])
        seen = found.get(key)
        found[key] = (StepFailures(row[9], row[4] or "", 1) if seen is None
                      else StepFailures(seen.step, seen.name, seen.count + 1))
    return max(found.values(), key=lambda s: s.count, default=None)


def compute(runs, failed_steps=()) -> Stats:
    runs = list(runs)
    passed = sum(1 for r in runs if r[7] == "ok")
    failed = sum(1 for r in runs if r[7] == "error")
    stopped = sum(1 for r in runs if r[7] == "stopped")
    if len(runs) >= LIMIT:
        since = runs[-1][5]
        failed_steps = [r for r in failed_steps if r[5] >= since]
    return Stats(runs=len(runs), passed=passed, failed=failed, stopped=stopped,
                 usual_seconds=estimate.usual_seconds(runs), trend=trend(runs),
                 fails_most=fails_most(failed_steps) if passed + failed else None)


def for_item(db, kind: str, item_id: int) -> Stats:
    if kind == RUN_PIPELINE:
        return compute(
            db.list_runs(pipeline_id=item_id, kinds=(RUN_PIPELINE,), limit=LIMIT),
            db.list_runs(pipeline_id=item_id, kinds=(RUN_STEP,),
                         statuses=("error",), limit=LIMIT))
    return compute(db.list_runs(script_id=item_id, kinds=(RUN_SCRIPT,), limit=LIMIT))


def _usual_words(stats: Stats) -> str:
    assert stats.usual_seconds is not None
    words = estimate.span(stats.usual_seconds)
    if stats.trend is None:
        return words
    if stats.trend.direction == STEADY:
        return f"{words}, {STEADY}"
    amount = "" if stats.trend.percent is None else f"{stats.trend.percent}% "
    return f"{words}, lately {amount}{stats.trend.direction}"


def _isolated(name: str) -> str:
    if any(unicodedata.bidirectional(c) in _RIGHT_TO_LEFT for c in name):
        return name + _LEFT_TO_RIGHT_MARK
    return name


def _failure_words(found: StepFailures) -> str:
    name = _isolated(found.name)
    where = name if found.step is None else f"step {found.step} {name}"
    times = "once" if found.count == 1 else f"{found.count} times"
    return f"{where}, {times}"


def facts(stats: Stats) -> list[tuple[str, str]]:
    percent = success_percent(stats.passed, stats.failed)
    if percent is None:
        return []
    finished = stats.passed + stats.failed
    plural = "" if finished == 1 else "s"
    said = [("Success rate",
             f"{percent}%, {stats.passed} of {finished} finished run{plural}")]
    if stats.usual_seconds is not None:
        said.append(("Usual time", _usual_words(stats)))
    if stats.fails_most is not None:
        said.append(("Fails most", _failure_words(stats.fails_most)))
    return said


def summary_line(stats: Stats) -> str:
    return _SEP.join(f"{key} {value}" for key, value in facts(stats))


def as_dict(stats: Stats) -> dict:
    found = asdict(stats)
    found["success_percent"] = success_percent(stats.passed, stats.failed)
    order = ("runs", "passed", "failed", "stopped", "success_percent",
             "usual_seconds", "trend", "fails_most")
    return {key: found[key] for key in order}
