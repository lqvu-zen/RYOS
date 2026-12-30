"""Values one pipeline step passes to later ones.

A step prints ``::ryos set NAME=value`` on a line of its own, and the steps
after it get NAME as an environment variable. The same marker found in a
script's file tells which names a step sets, and so which ones later steps use.

Pure apart from ``file_text``, which reads a script for that.
"""

from __future__ import annotations

import codecs
import re
from typing import Callable

from . import pipelineparams
from .db import TRIGGER_WITH
from .failurepatterns import strip_ansi

MARKER = "::ryos set"
MAX_VALUE = 32_000
LOADER_NAMES = frozenset({"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "NODE_OPTIONS",
                          "PSMODULEPATH", "BASH_ENV", "LD_PRELOAD"})
HINT = ("To pass a value on, print a line: ::ryos set NAME=value. "
        "Later steps read NAME as an environment variable.")

_HEAD = 256
_READ_LIMIT = 256 * 1024
_SET_IN_FILE = re.compile(re.escape(MARKER) + r"[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]*=")


def _name_problem(name: str) -> str | None:
    problem = pipelineparams.name_problem(name)
    if problem is None and name.upper() in LOADER_NAMES:
        return f"{name} changes how programs load. Choose another."
    return problem


def parse_line(text: str) -> tuple[str, str, str | None] | None:
    """``(name, value, problem)`` for a marked line, None for any other."""
    head = strip_ansi(text[:_HEAD])
    if not head.startswith(MARKER):
        return None
    after = head[len(MARKER):]
    if after and not after[0].isspace():
        return None
    name, equals, value = strip_ansi(text)[len(MARKER):].partition("=")
    name, value = name.strip(), value.strip()
    if not equals:
        return name, "", f"There is no =. Write {MARKER} NAME=value."
    problem = _name_problem(name)
    if problem is None and "\0" in value:
        problem = "The value holds a character that cannot be passed on."
    if problem is None and len(value) > MAX_VALUE:
        problem = f"The value of {name} is longer than {MAX_VALUE:,} characters."
    return name, "" if problem else value, problem


def with_value(values: dict[str, str], name: str, value: str) -> dict[str, str]:
    """``values`` with ``name`` set, replacing it in whatever case it was written."""
    out = {k: v for k, v in values.items() if k.upper() != name.upper()}
    out[name] = value
    return out


def file_text(path: str) -> str:
    """The start of a script's text, or "" when there is none to read."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(_READ_LIMIT)
    except (OSError, ValueError):
        return ""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    if b"\0" in data:
        return ""
    return data.decode("utf-8-sig", "replace")


def names_set(text: str) -> tuple[str, ...]:
    found: dict[str, str] = {}
    for name in _SET_IN_FILE.findall(text):
        if _name_problem(name) is None:
            found.setdefault(name.upper(), name)
    return tuple(found.values())


def names_used(text: str, names) -> tuple[str, ...]:
    return tuple(
        name for name in names
        if re.search(rf"""(?:[%!${{"']|env:|env\.){re.escape(name)}(?![A-Za-z0-9_])""",
                     text, re.IGNORECASE))


def flow(steps, read: Callable[[str], str] = file_text
         ) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
    """``(sets, uses)`` for each step row. A step uses only what an earlier group
    sets: steps that start together do not see each other's values."""
    out = []
    earlier: dict[str, str] = {}
    group: dict[str, str] = {}
    for index, step in enumerate(steps):
        if index == 0 or step[7] != TRIGGER_WITH:
            for key, name in group.items():
                earlier.setdefault(key, name)
            group = {}
        text = read(step[3])
        sets = names_set(text)
        for name in sets:
            group.setdefault(name.upper(), name)
        out.append((sets, names_used(text, earlier.values())))
    return out
