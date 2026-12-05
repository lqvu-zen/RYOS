"""Failure patterns: a script's rules for failing a run by what it prints.

A run whose output has a line matching one of its script's patterns is
failed, even when its exit code is 0. The rules are the script's own regular
expressions (Python ``re``, searched anywhere in a line, case-sensitive) and,
when ticked, the common set. Matching happens in the run's reader thread, so
this module stays free of any toolkit and of the queue.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .logger import get_logger

_log = get_logger("failurepatterns")

COMMON_PATTERNS = ("error:", "FAILED", "Traceback")
COMMON_WARNINGS = ("warning:", "Warning:", "WARNING")
ERROR_LINE = "error_line"
WARNING_LINE = "warning_line"
MAX_MATCH_CHARS = 1000
MAX_SHOWN_CHARS = 300

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


@dataclass(frozen=True)
class Rule:
    pattern: str
    common: bool
    regex: re.Pattern


def compile_rules(patterns, use_common: bool) -> tuple[Rule, ...]:
    """The script's own patterns in order, then the common set when ticked.
    A blank or broken pattern is skipped with a warning, never raised."""
    rules: list[Rule] = []
    for pattern in patterns or ():
        if not pattern or not pattern.strip():
            continue
        try:
            rules.append(Rule(pattern, False, re.compile(pattern)))
        except re.error as e:
            _log.warning("Skipping failure pattern %r: %s", pattern, e)
    if use_common:
        rules.extend(Rule(p, True, re.compile(re.escape(p))) for p in COMMON_PATTERNS)
    return tuple(rules)


_WARNING_RULES = tuple(Rule(p, True, re.compile(re.escape(p))) for p in COMMON_WARNINGS)


def bad_pattern(pattern: str) -> str | None:
    """Why a pattern cannot be a failure rule, in words; None when it can."""
    try:
        regex = re.compile(pattern)
    except re.error as e:
        return (f'"{pattern}" is not a valid pattern ({e.msg}'
                + (f" at position {e.pos}" if e.pos is not None else "")
                + "). Write it as a Python regular expression, or put a backslash "
                "before ( ) [ ] * + ? to match it literally.")
    if regex.search(""):
        return (f'"{pattern}" matches an empty line, so every run would fail. '
                "Make it match some text, e.g. error: rather than .*")
    return None


def patterns_from_text(text: str) -> list[str]:
    patterns = []
    for line in (text or "").split("\n"):
        line = line[:-1] if line.endswith("\r") else line
        if line.strip():
            patterns.append(line)
    return patterns


def text_from_patterns(patterns) -> str:
    return "\n".join(patterns)


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text) if "\x1b" in text else text


@dataclass(frozen=True)
class Hit:
    rule: str
    common: bool
    line: str
    line_no: int

    def as_dict(self) -> dict:
        return {"rule": self.rule, "common": self.common, "line": self.line,
                "line_no": self.line_no}


def _shown(line: str) -> str:
    line = strip_ansi(line).rstrip()
    return line if len(line) <= MAX_SHOWN_CHARS else line[:MAX_SHOWN_CHARS] + "…"


class Watch:
    """One attempt's matcher: fed every line, keeps the first hit and says
    whether each line is an error line, a warning line or neither."""

    def __init__(self, rules) -> None:
        self.rules = tuple(rules)
        self.warnings = _WARNING_RULES if any(r.common for r in self.rules) else ()
        self.lines = 0
        self.hit: Hit | None = None

    def feed(self, line: str) -> str | None:
        self.lines += 1
        text = strip_ansi(line[:MAX_MATCH_CHARS])
        for rule in self.rules:
            if rule.regex.search(text):
                if self.hit is None:
                    self.hit = Hit(rule.pattern, rule.common, _shown(line), self.lines)
                return ERROR_LINE
        for rule in self.warnings:
            if rule.regex.search(text):
                return WARNING_LINE
        return None


def to_json(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False)


def from_json(text) -> dict | None:
    """The stored reason, or None when there is none or it is unreadable."""
    if not text:
        return None
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("rule"), str):
        return None
    return d


def describe(d: dict) -> str:
    """'matched "error:" (common pattern) on line 12: gcc: error: x'"""
    kind = " (common pattern)" if d.get("common") else ""
    return (f'matched "{d.get("rule", "")}"{kind} on line '
            f'{d.get("line_no", "?")}: {d.get("line", "")}')


def footer_line(d: dict) -> str:
    return "  ✗ " + describe(d) + "\n"
