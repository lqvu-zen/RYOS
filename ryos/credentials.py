"""Secrets: kept in Windows Credential Manager, given to a script as
environment variables, and masked in everything it prints.

A script refers to a secret by variable name. The database holds only an
opaque key (``script_secrets``); the value lives in Credential Manager under
``RYOS/<hash of the data folder>/<key>``, so a copied or throwaway data folder
has its own. No message or exception made here ever holds a value.

Toolkit-free. The store is passed in and defaults to ``NoStore``, so only the
real entry points ever reach Credential Manager.
"""

from __future__ import annotations

import hashlib
import locale
import os
import re
import sys
import threading
import uuid
from typing import TYPE_CHECKING, Iterable, Protocol

from . import pipelineparams
from .failurepatterns import _ANSI, strip_ansi

if TYPE_CHECKING:
    from .db import ScriptDB

MASK = "***"
MAX_BYTES = 2560
MIN_CHARS = 4
NOT_FOUND = 1168
REFUSED_TITLE = "Secret Missing"

_NEWLINE = re.compile(r"\r\n|\r|\n")
_OTHER_ENCODINGS = ("utf-8", "oem", "utf-16-le")


class CredentialError(Exception):
    """Why the store failed, in words."""


class ChangedOutside(CredentialError):
    """The stored bytes are not something RYOS wrote."""


class ApiError(Exception):
    """A Credential Manager call that failed, with Windows' code and words."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class Store(Protocol):
    def read(self, key: str) -> str | None: ...

    def write(self, key: str, value: str, label: str) -> None: ...

    def delete(self, key: str) -> bool: ...

    def keys(self) -> list[str]: ...


class Api(Protocol):
    def read(self, target: str) -> bytes: ...

    def write(self, target: str, blob: bytes, user: str) -> None: ...

    def delete(self, target: str) -> None: ...

    def enumerate(self, pattern: str) -> list[str]: ...


class NoStore:
    """No secrets at all: what every host has unless it is given a store."""

    def read(self, key: str) -> str | None:
        return None

    def write(self, key: str, value: str, label: str) -> None:
        raise CredentialError("Secrets need Windows Credential Manager.")

    def delete(self, key: str) -> bool:
        raise CredentialError("Secrets need Windows Credential Manager.")

    def keys(self) -> list[str]:
        return []


def namespace(folder) -> str:
    """The part of a target name that stands for one data folder."""
    real_path = os.path.normcase(os.path.realpath(folder))
    return hashlib.sha256(real_path.encode("utf-8")).hexdigest()[:16]


class WindowsStore:
    """The secrets of one data folder, in Credential Manager."""

    def __init__(self, folder, api: Api) -> None:
        self._prefix = f"RYOS/{namespace(folder)}/"
        self._api = api

    def read(self, key: str) -> str | None:
        try:
            blob = self._api.read(self._prefix + key)
        except ApiError as e:
            if e.code == NOT_FOUND:
                return None
            raise CredentialError(str(e)) from None
        value = _decoded(blob)
        if value is None:
            raise ChangedOutside("The stored value is not one RYOS wrote.")
        return value

    def write(self, key: str, value: str, label: str) -> None:
        try:
            self._api.write(self._prefix + key, value.encode("utf-8"), label)
        except ApiError as e:
            raise CredentialError(str(e)) from None

    def delete(self, key: str) -> bool:
        try:
            self._api.delete(self._prefix + key)
        except ApiError as e:
            if e.code == NOT_FOUND:
                return False
            raise CredentialError(str(e)) from None
        return True

    def keys(self) -> list[str]:
        try:
            targets = self._api.enumerate(self._prefix + "*")
        except ApiError as e:
            if e.code == NOT_FOUND:
                return []
            raise CredentialError(str(e)) from None
        return [t[len(self._prefix):] for t in targets if t.startswith(self._prefix)]


def _decoded(blob: bytes) -> str | None:
    """The stored value, or None for bytes RYOS would never have written: not
    UTF-8, or a value it refuses to save (`value_problem`)."""
    try:
        value = blob.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return value if value_problem(value) is None else None


def _windows_api() -> Api:
    if sys.platform != "win32":
        raise CredentialError("Secrets need Windows Credential Manager.")
    import ctypes
    from ctypes import wintypes

    class Credential(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.c_void_p), ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    generic, local_machine = 1, 2
    one = ctypes.POINTER(Credential)
    many = ctypes.POINTER(one)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.POINTER(one))
    advapi32.CredReadW.restype = wintypes.BOOL
    advapi32.CredWriteW.argtypes = (one, wintypes.DWORD)
    advapi32.CredWriteW.restype = wintypes.BOOL
    advapi32.CredDeleteW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    advapi32.CredDeleteW.restype = wintypes.BOOL
    advapi32.CredEnumerateW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD,
                                        ctypes.POINTER(wintypes.DWORD),
                                        ctypes.POINTER(many))
    advapi32.CredEnumerateW.restype = wintypes.BOOL
    advapi32.CredFree.argtypes = (ctypes.c_void_p,)
    advapi32.CredFree.restype = None

    def check(succeeded) -> None:
        if not succeeded:
            code = ctypes.get_last_error()
            raise ApiError(code, ctypes.FormatError(code).strip())

    class WindowsApi:
        def read(self, target: str) -> bytes:
            found = one()
            check(advapi32.CredReadW(target, generic, 0, ctypes.byref(found)))
            try:
                cred = found.contents
                return ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
            finally:
                advapi32.CredFree(found)

        def write(self, target: str, blob: bytes, user: str) -> None:
            held = ctypes.create_string_buffer(blob, len(blob))
            cred = Credential(
                Type=generic, TargetName=target, CredentialBlobSize=len(blob),
                CredentialBlob=ctypes.cast(held, ctypes.c_void_p),
                Persist=local_machine, UserName=user)
            check(advapi32.CredWriteW(ctypes.byref(cred), 0))

        def delete(self, target: str) -> None:
            check(advapi32.CredDeleteW(target, generic, 0))

        def enumerate(self, pattern: str) -> list[str]:
            count, found = wintypes.DWORD(), many()
            check(advapi32.CredEnumerateW(pattern, 0, ctypes.byref(count),
                                          ctypes.byref(found)))
            try:
                return [found[i].contents.TargetName for i in range(count.value)]
            finally:
                advapi32.CredFree(found)

    return WindowsApi()


def real(folder) -> Store:
    """The store the window and the command line use for ``folder``."""
    if sys.platform != "win32":
        return NoStore()
    return WindowsStore(folder, _windows_api())


def _lines(value: str) -> list[str]:
    return [line for line in (part.strip() for part in _NEWLINE.split(value)) if line]


def _visible_lines(value: str) -> list[str]:
    return _lines(strip_ansi(value))


def value_problem(value: str) -> str | None:
    """Why ``value`` cannot be a secret, or None."""
    if not value:
        return "The value is missing."
    if "\0" in value:
        return "The value holds a character that cannot be passed on. Retype it."
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        return "The value holds a character that cannot be passed on. Retype it."
    if size > MAX_BYTES:
        return f"The value is too long. Use at most {MAX_BYTES:,} bytes."
    if not any(len(line) >= MIN_CHARS for line in _visible_lines(value)):
        return (f"The value is too short to hide in a script's output. "
                f"Use at least {MIN_CHARS} characters.")
    return None


def set_secret(db: ScriptDB, store: Store, script_id: int, name: str, value: str) -> None:
    """Store ``value`` as the script's secret ``name``. ValueError when either
    cannot be used, CredentialError when the store fails. The store is written
    first, so the database never refers to a value that was not saved."""
    problem = pipelineparams.name_problem(name) or value_problem(value)
    if problem is not None:
        raise ValueError(problem)
    known = {own.upper(): key for own, key in db.script_secrets(script_id).items()}
    key = known.get(name.upper()) or uuid.uuid4().hex
    store.write(key, value, name)
    db.set_script_secret(script_id, name, key)


def resolve(db: ScriptDB, store: Store, script_id: int) -> tuple[dict[str, str], str | None]:
    """The script's secrets by variable name, or the problem to show."""
    values: dict[str, str] = {}
    for name, key in db.script_secrets(script_id).items():
        try:
            value = store.read(key)
        except ChangedOutside:
            return {}, f"The secret {name} was changed outside RYOS. Set it again."
        except CredentialError as e:
            return {}, (f"The secret {name} could not be read from Windows "
                        f"Credential Manager: {e}")
        if value is None:
            return {}, (f"The secret {name} is not in Windows Credential Manager. "
                        "Set it again.")
        values[name] = value
    return values, None


def _as_read(needle: str, written: str, read: str) -> str:
    """What a reader decoding ``read`` sees of ``needle`` written in ``written``;
    "" for an encoding this system does not have."""
    try:
        return needle.encode(written, "replace").decode(read, "replace")
    except LookupError:
        return ""


def _needles(value: str, encoding: str) -> set[str]:
    lines = _visible_lines(value)
    own = {line for line in lines if len(lines) == 1 or len(line) >= MIN_CHARS}
    found = set(own)
    for needle in own:
        for written in _OTHER_ENCODINGS:
            for seen in _lines(_as_read(needle, written, encoding)):
                if len(seen.replace("?", "").replace("\ufffd", "")) >= MIN_CHARS:
                    found.add(seen)
    return found


class Masker:
    """Replaces a run's secrets in its output, one whole line at a time.

    One per job. ``add`` only ever adds, before the process that holds the
    values starts; a reader thread works from the tuple it finds. A line is
    searched as it is and without its colour codes: codes can split a value,
    and an unfinished code right before one takes its first letter.
    """

    def __init__(self, encoding: str | None = None) -> None:
        self._encoding = encoding or locale.getpreferredencoding(False)
        self._lock = threading.Lock()
        self._needles: tuple[str, ...] = ()

    @property
    def active(self) -> bool:
        return bool(self._needles)

    def add(self, values: Iterable[str]) -> None:
        with self._lock:
            known = set(self._needles)
            for value in values:
                known |= _needles(value, self._encoding)
            self._needles = tuple(known)

    def mask(self, line: str) -> str:
        needles = self._needles
        if not needles:
            return line
        spans = _found(line, needles)
        text = strip_ansi(line)
        if text != line:
            places = _kept_places(line)
            spans += [(places[start], places[end - 1] + 1)
                      for start, end in _found(text, needles)]
            spans = _merged(sorted(spans))
        out, done = [], 0
        for start, end in spans:
            out += [line[done:start], MASK]
            done = end
        return "".join(out) + line[done:] if out else line


def _found(text: str, needles: Iterable[str]) -> list[tuple[int, int]]:
    return _merged(sorted((start, start + len(needle))
                          for needle in needles for start in _starts(text, needle)))


def _starts(text: str, needle: str) -> Iterable[int]:
    at = text.find(needle)
    while at >= 0:
        yield at
        at = text.find(needle, at + 1)


def _merged(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Sorted spans with those that overlap or touch joined."""
    out: list[tuple[int, int]] = []
    for start, end in spans:
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def _kept_places(line: str) -> list[int]:
    """Where each character of ``strip_ansi(line)`` is in ``line``."""
    places: list[int] = []
    done = 0
    for code in _ANSI.finditer(line):
        places.extend(range(done, code.start()))
        done = code.end()
    places.extend(range(done, len(line)))
    return places
