"""Runs going on in a command-line process, for the window to show.

``ryos-cli`` keeps one small record file per run (`LiveRecord`), locked for as
long as its process lives; the window reads the folder (`LiveRuns`) and shows
each one as a `LiveRun`. No toolkit, no threads.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO, cast

from . import estimate, history
from .logger import get_logger
from .runoutput import is_key, new_key

FORMAT = 1
WRITE_SECONDS = 1.0
EMPTY_SECONDS = 60.0
QUIET_SECONDS = 60
SHOWN = 5

_SUFFIX = ".json"
_LOCK_AT = 1 << 30
_SEP = "  ·  "

_log = get_logger("liveruns")


if sys.platform == "win32":
    import msvcrt

    def _try_lock(file: BinaryIO) -> bool:
        file.seek(_LOCK_AT)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
else:
    import fcntl

    def _try_lock(file: BinaryIO) -> bool:
        try:
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        _log.debug("Could not delete %s", path, exc_info=True)


class LiveRecord:
    def __init__(self, folder: Path, job) -> None:
        self.path = folder / f"{new_key(datetime.now())}{_SUFFIX}"
        self._file: BinaryIO | None = None
        self._job = job
        self._heard_at: datetime | None = None
        self._pending = False
        self._written_at: datetime | None = None
        with self._guarded():
            folder.mkdir(parents=True, exist_ok=True)
            self._file = cast(BinaryIO, open(self.path, "x+b", buffering=0))
            if not _try_lock(self._file):
                raise OSError("could not lock a new record")
            self._write()

    def update(self, job) -> None:
        self._job = job
        with self._guarded():
            self._write()

    def heard(self, now: datetime) -> None:
        self._heard_at = now
        self._pending = True

    def flush(self, now: datetime) -> None:
        if not self._pending:
            return
        since = (now - self._written_at).total_seconds() if self._written_at else None
        if since is not None and 0 <= since < WRITE_SECONDS:
            return
        with self._guarded():
            self._write()
            self._written_at = now

    def close(self) -> None:
        file, self._file = self._file, None
        if file is None:
            return
        try:
            file.close()
        except OSError:
            _log.debug("Could not close %s", self.path, exc_info=True)
        _unlink(self.path)

    def _write(self) -> None:
        if self._file is None:
            return
        data = json.dumps(self._content()).encode("utf-8")
        self._file.seek(0)
        self._file.write(data)
        self._file.truncate(len(data))
        self._pending = False

    def _content(self) -> dict:
        job = self._job
        steps = []
        for token in sorted(job.group_pending):
            row = job.step_rows.get(token)
            steps.append({"token": token, "script": row[1] if row is not None else None,
                          "retry": job.retrying.get(token)})
        return {
            "format": FORMAT, "kind": job.kind, "script_id": job.script_id,
            "pipeline_id": job.pipeline_id, "name": job.name, "trigger": job.trigger,
            "start": job.start_time.isoformat(), "usual_seconds": job.usual_seconds,
            "output_key": job.output_key,
            "last_output": self._heard_at.isoformat() if self._heard_at else None,
            "steps": steps,
        }

    @contextmanager
    def _guarded(self) -> Iterator[None]:
        try:
            yield
        except Exception:
            _log.warning("Could not keep the live record %s; this run is not shown "
                         "in the window", self.path, exc_info=True)
            self.close()


class LiveRun:
    elsewhere = True

    def __init__(self, job_id: int, key: str, content: dict) -> None:
        self.job_id = job_id
        self.tab_key = f"cli:{key}"
        self.take(content)

    def take(self, content: dict) -> None:
        self.kind: str = content["kind"]
        self.script_id: int | None = content["script_id"]
        self.pipeline_id: int | None = content["pipeline_id"]
        self.name: str = content["name"]
        self.trigger: str = content["trigger"]
        self.start_time: datetime = content["start"]
        self.usual_seconds: float | None = content["usual_seconds"]
        self.output_key: str | None = content["output_key"]
        self.last_output_at: datetime = content["last_output"] or self.start_time
        self.group_pending: set[int] = {s["token"] for s in content["steps"]}
        self.step_rows: dict[int, tuple] = {
            s["token"]: (None, s["script"]) for s in content["steps"]}
        self.retrying: dict[int, str] = {
            s["token"]: s["retry"] for s in content["steps"] if s["retry"]}

    def shown(self) -> tuple:
        return (self.name, self.group_pending, self.step_rows, self.retrying)


class LiveRuns:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._runs: dict[str, LiveRun] = {}
        self._last_id = 0

    def all(self) -> list[LiveRun]:
        return sorted(self._runs.values(), key=lambda run: (run.start_time, -run.job_id))

    def get(self, job_id: int) -> LiveRun | None:
        return next((r for r in self._runs.values() if r.job_id == job_id), None)

    def poll(self) -> bool:
        try:
            paths = sorted(p for p in self.folder.iterdir()
                           if p.suffix == _SUFFIX and is_key(p.stem))
        except FileNotFoundError:
            paths = []
        except OSError:
            _log.debug("Could not list %s", self.folder, exc_info=True)
            return False
        left = dict(self._runs)
        changed = False
        for path in paths:
            alive, content = self._read(path)
            if not alive:
                continue
            run = left.pop(path.stem, None)
            if content is None:
                continue
            if run is None:
                self._last_id -= 1
                self._runs[path.stem] = LiveRun(self._last_id, path.stem, content)
                changed = True
                continue
            before = run.shown()
            run.take(content)
            changed = changed or run.shown() != before
        for key in left:
            del self._runs[key]
            changed = True
        return changed

    def _read(self, path: Path) -> tuple[bool, dict | None]:
        try:
            with cast(BinaryIO, open(path, "r+b", buffering=0)) as file:
                data = file.read()
                if data:
                    dead = _try_lock(file)
                else:
                    dead = time.time() - os.fstat(file.fileno()).st_mtime > EMPTY_SECONDS
        except FileNotFoundError:
            return False, None
        except OSError:
            return True, None
        if dead:
            _unlink(path)
        if dead or not data:
            return False, None
        return True, _parse(data)


def _parse(data: bytes) -> dict | None:
    try:
        raw = json.loads(data.decode("utf-8"))
        if raw["format"] != FORMAT or raw["kind"] not in ("script", "pipeline"):
            return None
        key = raw["output_key"]
        usual = raw["usual_seconds"]
        last = raw["last_output"]
        return {
            "kind": raw["kind"], "name": str(raw["name"]), "trigger": str(raw["trigger"]),
            "script_id": _whole(raw["script_id"]),
            "pipeline_id": _whole(raw["pipeline_id"]),
            "start": _local(raw["start"]),
            "usual_seconds": _finite(usual) if usual is not None else None,
            "output_key": key if key is not None and is_key(key) else None,
            "last_output": _local(last) if last is not None else None,
            "steps": [{"token": int(s["token"]), "script": _whole(s["script"]),
                       "retry": str(s["retry"]) if s["retry"] else None}
                      for s in raw["steps"]],
        }
    except (ValueError, KeyError, TypeError, OverflowError):
        return None


def _whole(value: Any) -> int | None:
    return None if value is None else int(value)


def _finite(value: Any) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"not a duration: {value!r}")
    return number


def _local(text: str) -> datetime:
    when = datetime.fromisoformat(text)
    if when.tzinfo is not None:
        raise ValueError(f"not a local time: {text!r}")
    return when


def note(run, now: datetime) -> str:
    word = history.format_source(run.trigger)
    quiet = (now - run.last_output_at).total_seconds()
    if quiet < QUIET_SECONDS:
        return word
    return f"{word}{_SEP}quiet for {estimate.span(quiet // 60 * 60)}"


def label(run) -> str:
    return f"{history.format_source(run.trigger)}: {run.name}"


def more(count: int) -> str:
    return f"and {count} more from the command line"
