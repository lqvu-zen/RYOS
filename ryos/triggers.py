"""File triggers, as rules: which files in a folder count as new, when one has
finished arriving, and which one runs.

No disk, clock or thread here: `trigger_runner` lists the folder and passes
what it saw in, with the times it saw it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

SKIP = "skip"
QUEUE_ONE = "queue"
SETTLE_SECONDS = 5.0
FILE_VARIABLE = "RYOS_TRIGGER_FILE"

_TEMPORARY_SUFFIXES = (".tmp", ".part", ".partial", ".crdownload", ".download", ".opdownload")
_TEMPORARY_PREFIXES = ("~$", ".~")
_SYSTEM_NAMES = frozenset({"desktop.ini", "thumbs.db"})


def ignored(name: str) -> bool:
    lowered = name.lower()
    return (lowered in _SYSTEM_NAMES or lowered.endswith(_TEMPORARY_SUFFIXES)
            or lowered.startswith(_TEMPORARY_PREFIXES))


@dataclass(frozen=True)
class Seen:
    """One file as a listing saw it. ``free`` is only known for a file the
    listing was asked to open."""

    size: int
    mtime_ns: int
    free: bool = False

    @property
    def signature(self) -> tuple[int, int]:
        return self.size, self.mtime_ns


@dataclass(frozen=True)
class Listing:
    """A folder's files by name; None for one that is there but unreadable."""

    files: dict[str, Seen | None]
    started: float
    finished: float


@dataclass
class _Pending:
    signature: tuple[int, int]
    since: float
    first_seen: float


class Watch:
    """What one trigger remembers of its folder."""

    def __init__(self) -> None:
        self.known: dict[str, tuple[int, int] | None] | None = None
        self.pending: dict[str, _Pending] = {}
        self.waiting: str | None = None
        self._unreadable: frozenset[str] = frozenset()

    def due(self, now: float) -> frozenset[str]:
        return frozenset(name for name, p in self.pending.items()
                         if now - p.since >= SETTLE_SECONDS)

    def take(self, listing: Listing, *, absorb: bool) -> list[str]:
        """Update what is known from one listing. Returns the files that
        finished arriving, oldest first. The first listing, and one with
        ``absorb``, only makes everything in it known."""
        files = listing.files
        self._unreadable = frozenset(name for name, seen in files.items() if seen is None)
        before = self.known or {}
        if self.known is None or absorb:
            self.known = {name: before.get(name) if seen is None else seen.signature
                          for name, seen in files.items()}
            self.pending.clear()
            return []
        self.known = {name: sig for name, sig in before.items() if name in files}
        self.pending = {name: p for name, p in self.pending.items() if name in files}
        if self.waiting not in files:
            self.waiting = None
        settled: list[tuple[float, str]] = []
        for name, seen in files.items():
            if seen is None:
                continue
            if name in self.known and self.known[name] in (None, seen.signature):
                self.known[name] = seen.signature
                self.pending.pop(name, None)
                continue
            if name == self.waiting:
                self.waiting = None
            p = self.pending.get(name)
            if p is None or p.signature != seen.signature:
                self.pending[name] = _Pending(
                    seen.signature, listing.finished,
                    listing.finished if p is None else p.first_seen)
            elif seen.free and listing.started - p.since >= SETTLE_SECONDS:
                settled.append((p.first_seen, name))
                self.known[name] = seen.signature
                del self.pending[name]
        return [name for _first_seen, name in sorted(settled)]

    def choose(self, settled: list[str], rule: str, can_start: bool) -> str | None:
        """The file to run now, if any. Under ``QUEUE_ONE`` the newest of the
        rest waits; under ``SKIP`` nothing does."""
        if rule != QUEUE_ONE:
            self.waiting = None
            return settled[0] if settled and can_start else None
        line = ([] if self.waiting is None else [self.waiting]) + settled
        chosen = None
        if can_start:
            chosen = next((name for name in line if name not in self._unreadable), None)
            if chosen is not None:
                line.remove(chosen)
        self.waiting = line[-1] if line else None
        return chosen


def without_inherited(environ: Mapping[str, str]) -> dict[str, str] | None:
    """A copy of ``environ`` without the trigger's variable, in any case; None
    when it does not hold it."""
    kept = {name: value for name, value in environ.items()
            if name.upper() != FILE_VARIABLE}
    return kept if len(kept) != len(environ) else None
