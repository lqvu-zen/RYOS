"""A pipeline's named parameters: declaring them, and fixing a run's values.

A parameter is a ``(name, default)`` pair. A run resolves its values once, as
it starts, and every step gets them as environment variables of those names.

Pure: text, lists and dicts in and out, so the editor, the start dialog, the
command line and the import share one set of rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_NAME = 64
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
RESERVED = frozenset({"PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "WINDIR"})

FIELD = "Parameters"
HINT = "One NAME=default per line. Steps read them as environment variables."
PROBLEM_TITLE = "Check the Parameters"
RUN_HINT = "Used for this run only."
UNKNOWN_TITLE = "Unknown Parameter"


def run_title(pipeline_name: str) -> str:
    return f"Run {pipeline_name}"


@dataclass(frozen=True)
class LineProblem:
    """A line of the editor's box that cannot be saved; ``line`` counts from 1."""

    line: int
    message: str


def name_problem(name: str) -> str | None:
    """Why ``name`` cannot name a parameter, or None."""
    if not name:
        return "The name is missing. Write NAME=default."
    if len(name) > MAX_NAME:
        return f"The name is too long. Use at most {MAX_NAME} characters."
    if not _NAME.fullmatch(name):
        return (f"{name!r} cannot be a name. Use letters, digits and _, "
                "and do not start with a digit.")
    if name.upper() in RESERVED:
        return f"{name} is a name Windows needs. Choose another."
    return None


def _value_problem(value: str) -> str | None:
    if "\0" in value:
        return "The value holds a character that cannot be passed on. Retype it."
    return None


def parse_text(text: str) -> tuple[list[tuple[str, str]], LineProblem | None]:
    """The parameters in the editor's box, or the first line that is wrong."""
    params: list[tuple[str, str]] = []
    seen: set[str] = set()
    for number, line in enumerate((text or "").split("\n"), 1):
        if not line.strip():
            continue
        name, equals, default = (part.strip() for part in line.partition("="))
        if not equals:
            problem: str | None = "There is no =. Write NAME=default."
        else:
            problem = name_problem(name) or _value_problem(default)
            if problem is None and name.upper() in seen:
                problem = f"{name} is there twice. Keep one of them."
        if problem is not None:
            return [], LineProblem(number, f"Line {number}: {problem}")
        seen.add(name.upper())
        params.append((name, default))
    return params, None


def format_text(params) -> str:
    return "\n".join(f"{name}={default}" for name, default in params)


def clean(raw) -> list[tuple[str, str]]:
    """The usable parameters of an imported pipeline. Anything the editor
    would refuse or could not show on one line is left out."""
    params: list[tuple[str, str]] = []
    seen: set[str] = set()
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        name, default = entry.get("name"), entry.get("default", "")
        if not isinstance(name, str) or not isinstance(default, str):
            continue
        if (name_problem(name) or _value_problem(default)
                or "\n" in default or "\r" in default or name.upper() in seen):
            continue
        seen.add(name.upper())
        params.append((name, default.strip()))
    return params


def resolve(params, given=None) -> tuple[dict[str, str], str | None]:
    """A run's values: the defaults, with ``given`` over them by name in any
    case. A name the pipeline does not have is a problem, never ignored."""
    values = dict(params)
    declared = {name.upper(): name for name in values}
    for name, value in (given or {}).items():
        own = declared.get(name.upper())
        if own is None:
            have = ", ".join(values) or "none"
            return {}, f"There is no parameter {name!r}. This pipeline has: {have}."
        values[own] = value
    return values, None


def parse_assignments(items) -> tuple[dict[str, str], str | None]:
    """``NAME=VALUE`` arguments as a dict; the last of a repeated name wins."""
    given: dict[str, str] = {}
    for item in items:
        name, equals, value = item.partition("=")
        name = name.strip()
        if not equals or not name:
            return {}, f"{item!r} is not a parameter. Write --param NAME=VALUE."
        given = {k: v for k, v in given.items() if k.upper() != name.upper()}
        given[name] = value
    return given, None


def should_ask(params, steps) -> bool:
    return bool(params) and bool(steps)
