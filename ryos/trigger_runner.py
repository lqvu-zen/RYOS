"""Firing file triggers: the sweep the window runs on a timer.

`triggers.py` decides what a listing means; this module lists the folders and
starts the runs. A folder on a dead share can take a minute to answer, so each
listing has a thread of its own, which only puts its result on a queue. All
the rest runs on the thread that calls `TriggerRunner.sweep`.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterator

from .logger import get_logger
from .triggers import SKIP, Listing, Seen, Watch, ignored

_log = get_logger("trigger_runner")

TICK_MS = 2_000
FIRST_TICK_MS = 500


def _can_open(path: str) -> bool:
    try:
        with open(path, "rb"):
            return True
    except OSError:
        return False


def _seen(entry: os.DirEntry, probe: bool) -> Seen | None:
    stat = os.stat(entry.path)
    return Seen(stat.st_size, stat.st_mtime_ns, probe and _can_open(entry.path))


def list_folder(folder: str, probe: frozenset[str]) -> dict[str, Seen | None]:
    """The files directly in ``folder`` that a trigger may run on. Those named
    in ``probe`` are also opened, which a program still writing one prevents."""
    found: dict[str, Seen | None] = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            if ignored(entry.name):
                continue
            try:
                if entry.is_file():
                    found[entry.name] = _seen(entry, entry.name in probe)
            except FileNotFoundError:
                continue
            except OSError:
                found[entry.name] = None
    return found


def _in_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="ryos-trigger-listing", daemon=True).start()


def _passed_over(trigger_id: int, names: list[str]) -> None:
    if names:
        _log.info("Trigger %s passed over %d file(s): %s", trigger_id, len(names),
                  ", ".join(names[:5]))


@dataclass
class _State:
    folder: str
    watch: Watch = field(default_factory=Watch)
    ticket: int | None = None
    absorb: bool = False
    ran: bool = False
    unreachable: bool = False


class TriggerRunner:
    def __init__(self, db, *, clock: Callable[[], float] = time.monotonic,
                 lister: Callable[[str, frozenset[str]], dict[str, Seen | None]] = list_folder,
                 start: Callable[[Callable[[], None]], None] = _in_thread) -> None:
        self._db = db
        self._clock = clock
        self._lister = lister
        self._start = start
        self._states: dict[int, _State] = {}
        self._results: "queue.Queue[tuple[int, Listing | Exception]]" = queue.Queue()
        self._last_ticket = 0

    def sweep(self, *, at_capacity: Callable[[], bool],
              running: Callable[[object], bool],
              launch: Callable[[object, str], bool]) -> int:
        """Act on the listings that came back, then ask for new ones. Returns
        how many runs started.

        ``launch(row, file)`` returns False only when the target is missing; a
        refusal is the launcher's to report, and uses the file up.
        """
        rows = {row[0]: row for row in self._db.list_triggers(enabled_only=True)}
        self._match_states(rows)
        fired = 0
        for trigger_id, listing in self._finished():
            file = self._file_to_run(rows[trigger_id], listing, at_capacity, running)
            if file is None:
                continue
            if launch(rows[trigger_id], file):
                self._states[trigger_id].ran = True
                fired += 1
            else:
                _log.warning("Trigger %s targets a missing item; disabling", trigger_id)
                self._db.set_trigger_enabled(trigger_id, False)
                del rows[trigger_id], self._states[trigger_id]
        for trigger_id, row in rows.items():
            self._ask(self._states[trigger_id], row, running(row))
        return fired

    def _match_states(self, rows: dict) -> None:
        self._states = {trigger_id: state for trigger_id, state in self._states.items()
                        if trigger_id in rows and rows[trigger_id][4] == state.folder}
        for trigger_id, row in rows.items():
            self._states.setdefault(trigger_id, _State(row[4]))

    def _finished(self) -> Iterator[tuple[int, Listing | Exception]]:
        by_ticket = {state.ticket: trigger_id for trigger_id, state in self._states.items()
                     if state.ticket is not None}
        while True:
            try:
                ticket, listing = self._results.get_nowait()
            except queue.Empty:
                return
            if ticket in by_ticket:
                self._states[by_ticket[ticket]].ticket = None
                yield by_ticket[ticket], listing

    def _file_to_run(self, row, listing: Listing | Exception,
                     at_capacity: Callable[[], bool],
                     running: Callable[[object], bool]) -> str | None:
        trigger_id, rule = row[0], row[5]
        state = self._states[trigger_id]
        if isinstance(listing, Exception):
            state.ran = state.ran or state.absorb
            if not state.unreachable:
                _log.warning("Trigger %s cannot list its folder %s, trying again: %s",
                             trigger_id, state.folder, listing)
            state.unreachable = True
            return None
        state.unreachable = False
        if state.absorb and state.watch.known is not None:
            known = state.watch.known
            _passed_over(trigger_id, [
                name for name, seen in listing.files.items()
                if seen is not None and known.get(name) != seen.signature])
        settled = state.watch.take(listing, absorb=state.absorb)
        name = state.watch.choose(settled, rule, not at_capacity() and not running(row))
        _passed_over(trigger_id, [other for other in settled
                                  if other not in (name, state.watch.waiting)])
        return None if name is None else os.path.join(state.folder, name)

    def _ask(self, state: _State, row, running: bool) -> None:
        """List the folder again, unless it is still being listed. Under
        ``SKIP`` what a run leaves behind must not start the next one, so the
        listings until one begun after it ended only learn what is there."""
        if state.ticket is not None:
            state.ran = state.ran or running
            return
        self._last_ticket += 1
        ticket, folder = self._last_ticket, state.folder
        probe = state.watch.due(self._clock())

        def work() -> None:
            try:
                started = self._clock()
                files = self._lister(folder, probe)
                listing: Listing | Exception = Listing(files, started, self._clock())
            except Exception as error:
                listing = error
            self._results.put((ticket, listing))

        self._start(work)
        state.ticket = ticket
        state.absorb = row[5] == SKIP and (running or state.ran)
        state.ran = running
