from __future__ import annotations

import os
import re
import uuid
from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO, cast

from .logger import get_logger

MAX_BYTES = 1_048_576
MAX_TOTAL_BYTES = 1_073_741_824
ORPHAN_DAYS = 7

MARKER = "[Earlier output was dropped: RYOS keeps the newest 1 MB of a run.]\n"

READ = "read"
MISSING = "missing"
UNREADABLE = "unreadable"

_SUFFIX = ".txt"
_HEAD_BYTES = 256
_KEY = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}")

_log = get_logger("runoutput")


def new_key(now: datetime) -> str:
    return f"{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"


def is_key(text: object) -> bool:
    return isinstance(text, str) and _KEY.fullmatch(text) is not None


def path_for(folder: Path, key: str) -> Path:
    return folder / f"{key}{_SUFFIX}"


class RunOutput:
    def __init__(self, path: Path, limit: int = MAX_BYTES) -> None:
        self.path = path
        self._limit = limit
        self._file: BinaryIO | None = None
        self._size = 0
        self._failed = False

    def write(self, text: str) -> None:
        if not text or self._failed:
            return
        with self._guarded():
            data = text.encode("utf-8", "replace")
            file = self._open()
            if self._size + len(data) > 2 * self._limit:
                self._cut(file, data)
            else:
                file.write(data)
                self._size += len(data)

    def flush(self) -> None:
        if self._file is not None:
            with self._guarded():
                self._file.flush()

    def close(self) -> None:
        if self._file is not None:
            with self._guarded():
                if self._size > self._limit:
                    self._cut(self._file, b"")
                self._file.close()
                self._file = None

    def _open(self) -> BinaryIO:
        if self._file is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = cast(BinaryIO, open(self.path, "a+b"))
            self._size = self._file.seek(0, os.SEEK_END)
        return self._file

    def _cut(self, file: BinaryIO, data: bytes) -> None:
        marker = MARKER.encode("utf-8")
        room = self._limit - len(marker)
        file.seek(self._size - min(self._size, max(0, room - len(data))))
        kept = marker + _from_a_clean_start((file.read() + data)[-room:])
        file.seek(0)
        file.truncate()
        file.write(kept)
        self._size = len(kept)

    @contextmanager
    def _guarded(self) -> Iterator[None]:
        try:
            yield
        except Exception:
            self._failed = True
            _log.warning("Could not save the output of a run to %s; "
                         "the rest of it is not saved", self.path, exc_info=True)
            file, self._file = self._file, None
            if file is not None:
                try:
                    file.close()
                except Exception:
                    _log.debug("Could not close %s", self.path, exc_info=True)


class Tail:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.state = MISSING
        self._at = 0
        self._end = 0
        self._head = b""

    def read(self, final: bool = False) -> tuple[bool, str]:
        try:
            with open(self.path, "rb") as file:
                head = file.read(_HEAD_BYTES)
                size = os.fstat(file.fileno()).st_size
                restarted = size < self._end or not head.startswith(self._head)
                start = 0 if restarted else self._at
                file.seek(start)
                data = file.read()
        except FileNotFoundError:
            self.state = MISSING
            return False, ""
        except OSError:
            self.state = UNREADABLE
            return False, ""
        used = len(data) if final else data.rfind(b"\n") + 1
        self.state = READ
        self._head = head
        self._at = start + used
        self._end = start + len(data)
        return restarted, data[:used].decode("utf-8", "replace")


def _from_a_clean_start(tail: bytes) -> bytes:
    newline = tail.find(b"\n", 0, len(tail) // 2)
    if newline >= 0:
        return tail[newline + 1:]
    start = 0
    while start < len(tail) and tail[start] & 0xC0 == 0x80:
        start += 1
    return tail[start:]


def remove(folder: Path, keys: Iterable[str]) -> None:
    for key in keys:
        if _KEY.fullmatch(key):
            _unlink(path_for(folder, key))


def sweep(folder: Path, keep: Collection[str], now: datetime,
          max_total: int = MAX_TOTAL_BYTES) -> int:
    try:
        paths = [p for p in folder.iterdir()
                 if p.suffix == _SUFFIX and _KEY.fullmatch(p.stem)]
    except OSError:
        return 0
    orphaned_before = (now - timedelta(days=ORPHAN_DAYS)).timestamp()
    removed = 0
    left = []
    for path in paths:
        try:
            info = path.stat()
        except OSError:
            continue
        if path.stem not in keep and info.st_mtime < orphaned_before and _unlink(path):
            removed += 1
        else:
            left.append((info.st_mtime, info.st_size, path))
    total = sum(size for _mtime, size, _path in left)
    for _mtime, size, path in sorted(left):
        if total <= max_total:
            break
        if _unlink(path):
            removed += 1
            total -= size
    return removed


def _unlink(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return False
    return True
