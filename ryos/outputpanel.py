"""Where a line of output goes, and when the buffer is trimmed.

`ui/app.py` decided both inline while writing into a Tk Text widget. The rules
are the same whichever widget holds the text, so they live here and both
front-ends route through them (docs/archive/qt-migration.md).

Pure: takes keys and counts, returns keys and counts.
"""

from __future__ import annotations

from .failurepatterns import ERROR_LINE
from .runoutput import UNREADABLE

#: The tab that mirrors every job's output.
ALL = "all"


def target_tabs(tab_key: str | None, active_tab_key: str | None,
                open_tabs) -> list[str]:
    """Which tabs a line of output should be written to.

    A line tagged with a ``tab_key`` belongs to a specific job, so it goes to
    that job's tab wherever the user happens to be looking — and to "all",
    which mirrors everything. Untagged text belongs to whatever is in front,
    and is dropped if that tab has gone away.

    Returns keys in write order, never containing duplicates: a job whose tab
    *is* "all" must not have its output written twice.
    """
    open_tabs = set(open_tabs)
    if tab_key is not None:
        keys = [tab_key] if tab_key in open_tabs else []
        if ALL in open_tabs and tab_key != ALL:
            keys.append(ALL)
        return keys
    if not active_tab_key or active_tab_key not in open_tabs:
        return []
    keys = [active_tab_key]
    if active_tab_key != ALL and ALL in open_tabs:
        keys.append(ALL)
    return keys


def overflow_lines(line_count: int, max_lines: int) -> int:
    """How many lines to drop from the top to get back under the cap.

    Zero when the buffer is within the cap, so a caller can skip the delete
    entirely. A non-positive cap means "no limit" rather than "keep nothing",
    which is the reading that does not silently erase a user's output.
    """
    if max_lines <= 0 or line_count <= max_lines:
        return 0
    return line_count - max_lines


def split_lines(text: str) -> list[str]:
    """The lines of one output item, which may hold many (issue #29a).

    Exactly one trailing newline ends the last line; any further one is a
    blank line the script printed.
    """
    if text.endswith("\n"):
        text = text[:-1]
    return text.split("\n")


def section_is_visible(*, query_active: bool, has_cards: bool,
                       any_match: bool) -> bool:
    """Whether a card section's header should show.

    A section with no real cards always shows — it is holding an empty-state
    placeholder, and hiding the header would leave the placeholder floating
    with nothing to explain it. Otherwise a section only hides while a search
    is narrowing the list and nothing in it matched.
    """
    if not has_cards:
        return True
    if not query_active:
        return True
    return any_match


# --- the output header and tabs: wording and small rules, shared -----------------

OUTPUT_TITLE = "Output"
#: Words only: each button draws its icon (qtui/icons.py).
SHOW_OUTPUT = "Show output"
HIDE_OUTPUT = "Hide output"
CLEAR = "Clear"
CLOSE_ALL = "Close all"
FIND = "Find"
ERRORS_ONLY = "Errors only"
TAB_COPY = "Copy"
TAB_SAVE = "Save"
TAB_CLOSE = "Close"
SAVE_TITLE = "Save output"
NOTHING_TO_SAVE = "Nothing to save."
COPIED = "Log copied to clipboard."

#: Line tags that stay visible under "Errors only". Everything else -- plain
#: output, status lines, the green success line -- is hidden, not removed.
ERROR_TAGS = frozenset({"stderr", ERROR_LINE})


NO_OUTPUT_YET = "No output yet."
NO_OUTPUT_SAVED = "This run saved no output."
OUTPUT_UNREADABLE = "RYOS could not read this run's output."
OUTPUT_NOT_SAVED = ("This run's output is not saved. Turn on Keep each run's output "
                    "in Options.")


def live_output_message(state: str, *, ended: bool, path) -> str:
    if state == UNREADABLE:
        return f"{OUTPUT_UNREADABLE}\n{path}"
    return NO_OUTPUT_SAVED if ended else NO_OUTPUT_YET


def newest_lines(text: str, max_lines: int) -> str:
    lines = split_lines(text)
    drop = overflow_lines(len(lines), max_lines)
    return "\n".join(lines[drop:]) + "\n" if drop else text


def saved_status(path: str) -> str:
    return f"Saved to {path}"


def shown_when_filtered(tag: str | None, errors_only: bool) -> bool:
    return not errors_only or (tag or "stdout") in ERROR_TAGS


def match_label(query: str, count: int, current: int | None) -> str:
    """The find box's count: blank, "no matches", or "2/5"."""
    if not query:
        return ""
    if not count:
        return "no matches"
    return f"{(current + 1) if current is not None else 0}/{count}"


def tab_menu(key: str) -> list[str | None]:
    """The output tab's right-click menu; None is a separator. The All tab
    cannot be closed."""
    items: list[str | None] = [TAB_COPY, TAB_SAVE]
    if key != ALL:
        items += [None, TAB_CLOSE]
    return items


def new_tab_index(keys, key: str) -> int:
    """Where a run's tab goes in a bar holding ``keys`` (bar order): right
    after All, so the newest run is first and in view instead of scrolled off
    at the far end (#31). All is first; a tab already open keeps its place."""
    keys = list(keys)
    if key == ALL:
        return 0
    if key in keys:
        return keys.index(key)
    return keys.index(ALL) + 1 if ALL in keys else 0


def closable(keys, running) -> list:
    """The tabs Close All closes: every one but All and those still running."""
    running = set(running)
    return [k for k in keys if k != ALL and k not in running]


def run_counts(keys, running, outcomes) -> tuple[int, int]:
    running = set(running)
    runs = {k for k in keys if k != ALL} | running
    failed = sum(1 for k in runs if outcomes.get(k) == "error")
    return len(runs), failed


def folded_summary(runs: int, failed: int) -> str:
    if runs <= 0:
        return OUTPUT_TITLE
    parts = [OUTPUT_TITLE, f"{runs} run{'' if runs == 1 else 's'}"]
    if failed > 0:
        parts.append(f"{failed} failed")
    return " · ".join(parts)


def kept_on_close_all(sources, running) -> list[bool]:
    running = set(running)
    return [s in running for s in sources]


def cleared_when_run_starts(keys, *, enabled: bool) -> list:
    return [ALL] if enabled and ALL in keys else []


# --- steps running side by side: their chips, prefix and filter ------------------

#: A parallel step's state, as its chip shows it.
STEP_RUNNING = "running"
STEP_RETRYING = "retrying"
STEP_OK = "ok"
STEP_FAILED = "error"
_STEP_MARK = {STEP_RUNNING: "●", STEP_RETRYING: "↻", STEP_OK: "✓", STEP_FAILED: "✗"}
_STEP_WORD = {STEP_RUNNING: "running", STEP_RETRYING: "retrying",
              STEP_OK: "passed", STEP_FAILED: "failed"}
#: The chip that shows every step again.
ALL_STEPS = "All steps"
#: How much of a step's name its output lines carry, so they stay aligned.
PREFIX_WIDTH = 12


def step_prefix(label: str) -> str:
    """What each output line of a parallel step starts with: "[build] "."""
    return f"[{label[:PREFIX_WIDTH]}] "


def step_chip_text(number: int, label: str, state: str) -> str:
    """A step's chip: its number (two steps can run the same script), name
    and state -- "2. build ✓"."""
    return f"{number}. {label} {_STEP_MARK.get(state, '')}".rstrip()


def step_chip_tip(number: int, label: str, state: str) -> str:
    return f"Step {number}: {label} -- {_STEP_WORD.get(state, state)}. " \
           "Click to show only its output."


def shown_for_step(step, step_filter) -> bool:
    """Whether a line belongs on screen under the step filter: every line
    with no filter, only that step's lines with one."""
    return step_filter is None or step == step_filter
