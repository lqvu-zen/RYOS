"""The command line: list, run and wait for scripts and pipelines without
the window.

    ryos list [--json]
    ryos run <script> [--preset LABEL | --params="..."] [--timeout S] [--json]
    ryos pipeline <pipeline> [--param NAME=VALUE]... [--timeout S] [--json]
    ryos add <file> [--name N] [--group G] [--workdir DIR] [--params="..."] [--yes]
    ryos edit <script> [--name N] [--group G] [--workdir DIR] [--params="..."] [--yes]
              [--fail-on REGEX]... [--no-fail-on REGEX]... [--fail-on-common on|off]
    ryos remove <script> [--yes]
    ryos list --group G                       (only that group)
    ryos preset add <script> <label> --params="..."   |   ryos preset remove <script> <label>
    ryos secret set <script> <NAME>           (asks for the value; never write it here)
    ryos secret remove <script> <NAME> [--yes]   |   ryos secret list <script> [--json]
    ryos history [<script>] [--pipeline] [--limit N] [--stats] [--json]
    ryos version [--check]
    ryos verify <zip>                         (a zip downloaded by hand, with SHA256SUMS.txt and its .sig beside it)
    ryos update [--rollback] [--yes]          (download, check and install the newer release, or roll back)

Adding, editing and removing follow the script dialog's own rules
(``ryos/manage.py``). Removing asks at the terminal; without one -- a
scheduled task, say -- it refuses unless given ``--yes``
(docs/archive/release-2.3.0.md, A2). A running window rebuilds its rows after
any change.

A script or pipeline is named by its name, ``group/name`` or ``#id``
(``headless.resolve``). Runs go through the headless runner, so they are the
window's own runs -- same refusals, policies, history (marked ``cli``) -- with
no window, no toasts, no single-instance lock and no run-at-login write. A
running window is told to bring its cards up to date afterwards.

Output streams to stdout as it comes; with ``--json`` nothing streams, and
one JSON object is printed at the end. RYOS's own complaints go to stderr.

Exit codes: a script's own exit code (0 when it passed); 1 for a failed run
with no code of its own (a failed pipeline, a launch error); 2 for a command
line argparse could not read; and three that a script would rarely use, for
what RYOS itself did -- 124 timed out (as GNU ``timeout``), 125 refused (not
found, ambiguous, no such preset, missing file...), 130 interrupted. With
``--json`` the ``status`` field says which for certain.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import io
import json
import os
import sys
import time
import warnings
from pathlib import Path
from typing import Any, Callable, TextIO

from . import __version__, buildinfo, cardmenu, credentials, manage, pipelineparams, stats
from . import history as runhistory
from . import runoutput
from .db import SOURCE_CLI, NewerDatabaseError, ScriptDB
from .headless import (PIPELINE, SCRIPT, TIMEOUT, HeadlessError, HeadlessRunner,
                       Run, Target, resolve)
from .jobs import STOPPED

COMMANDS = ("list", "run", "pipeline",
            "add", "edit", "remove", "preset", "secret", "history", "version",
            "verify", "update")
HIDDEN_COMMANDS = ("apply-update",)
REMOVED_COMMANDS = {
    "mcp": "MCP was removed in RYOS 2.4, so AI agents can no longer connect to it. "
           "Remove RYOS from the agent's MCP settings. `ryos-cli run` still runs "
           "your scripts.",
    "expose": "`expose` was removed in RYOS 2.4 together with MCP.",
}

SECRET_USAGE = (
    "ryos: that is not a secret command. Use one of:\n"
    "  ryos-cli secret set <script> <NAME>\n"
    "  ryos-cli secret remove <script> <NAME> [--yes]\n"
    "  ryos-cli secret list <script> [--json]\n"
    "RYOS asks for the value; never write it on the command line.")
VALUE_ON_THE_LINE = ("Give only the secret's name: RYOS asks for the value, so it never "
                     "stays in the terminal's history.")
SECRET_NEEDS_TERMINAL = ("Setting a secret needs you at a terminal that can hide what you "
                         "type: run it in one, or set it in the window.")
MORE_THAN_ONE_LINE = ("The value has more than one line, which cannot be typed here. "
                      "Set it in the window: the script's dialog, under Advanced.")

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
#: The run went past ``--timeout`` and was stopped (as GNU ``timeout``).
EXIT_TIMEOUT = 124
#: RYOS refused: not found, ambiguous, no such preset, missing file, empty
#: pipeline, already running.
EXIT_REFUSED = 125
#: Interrupted with Ctrl+C; the run was stopped.
EXIT_INTERRUPTED = 130

#: Lines of output ``--json`` includes by default.
DEFAULT_TAIL = 50


def is_cli(argv: list[str]) -> bool:
    """Whether a command line is for the CLI rather than the window. Plain
    ``ryos`` (and ``ryos --startup``) still opens the window."""
    return bool(argv) and (argv[0] in (*COMMANDS, *HIDDEN_COMMANDS, *REMOVED_COMMANDS)
                           or argv[0] in ("-h", "--help", "--version"))


def _version_line() -> str:
    """One line: the version, which download, and a build's commit."""
    return f"RYOS {__version__} ({buildinfo.describe_build()})"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ryos",
        description="Run your scripts and pipelines without the window. "
                    "Plain `ryos` (or RYOS.exe) opens the window.",
        epilog="Name a script or pipeline by its name, group/name or #id. "
               f"Exit codes: the script's own; {EXIT_FAILED} failed; "
               f"{EXIT_TIMEOUT} timed out; {EXIT_REFUSED} refused by RYOS; "
               f"{EXIT_INTERRUPTED} interrupted.")
    p.add_argument("--version", action="version",
                   version=_version_line())
    sub = p.add_subparsers(dest="command", required=True)

    ls = sub.add_parser("list", help="List scripts and pipelines.")
    ls.add_argument("--json", action="store_true", help="Print JSON.")
    ls.add_argument("--group", metavar="GROUP",
                    help="Only this group's scripts and pipelines.")

    def common(sp):
        sp.add_argument("--timeout", type=float, metavar="SECONDS",
                        help="Stop the run after this long.")
        sp.add_argument("--json", action="store_true",
                        help="Print one JSON result at the end instead of streaming.")
        sp.add_argument("--tail", type=int, default=DEFAULT_TAIL, metavar="N",
                        help=f"Lines of output in the JSON result (default {DEFAULT_TAIL}).")

    run = sub.add_parser("run", help="Run a script and wait for it.")
    run.add_argument("ref", metavar="SCRIPT")
    how = run.add_mutually_exclusive_group()
    how.add_argument("--preset", metavar="LABEL", help="Use a saved preset's parameters.")
    how.add_argument("--params", metavar="TEXT",
                     help="Use these parameters instead of the script's own. "
                          "Write --params=\"--flag value\" when they start with a dash.")
    common(run)

    pipe = sub.add_parser("pipeline", help="Run a pipeline and wait for it.")
    pipe.add_argument("ref", metavar="PIPELINE")
    pipe.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                      help="Give one of the pipeline's parameters a value for this run "
                           "(repeatable). The others keep their defaults.")
    common(pipe)

    params_help = "Write --params=\"--flag value\" when they start with a dash."
    yes_help = "Don't ask; do it (also when RYOS would ask about the path)."

    add = sub.add_parser("add", help="Add a script.")
    add.add_argument("file", metavar="FILE")
    add.add_argument("--name", help="The name to use (default: the file name).")
    add.add_argument("--group", default="", help="Its group (made if new).")
    add.add_argument("--workdir", metavar="DIR", help="The folder it runs in.")
    add.add_argument("--params", default="", metavar="TEXT",
                     help="The parameters it runs with. " + params_help)
    add.add_argument("--yes", action="store_true", help=yes_help)

    ed = sub.add_parser("edit", help="Change a script's name, group, folder, parameters "
                                    "or failure patterns.")
    ed.add_argument("ref", metavar="SCRIPT")
    ed.add_argument("--name")
    ed.add_argument("--group")
    ed.add_argument("--workdir", metavar="DIR")
    ed.add_argument("--params", metavar="TEXT", help=params_help)
    ed.add_argument("--fail-on", action="append", metavar="REGEX",
                    help="Fail a run that prints a line matching this (repeatable). "
                         "Write --fail-on=\"-x\" when it starts with a dash.")
    ed.add_argument("--no-fail-on", action="append", metavar="REGEX",
                    help="Remove a failure pattern (repeatable).")
    ed.add_argument("--fail-on-common", choices=("on", "off"),
                    help="Also use the common patterns, or stop.")
    ed.add_argument("--yes", action="store_true", help=yes_help)

    rm = sub.add_parser("remove", help="Remove a script (asks first).")
    rm.add_argument("ref", metavar="SCRIPT")
    rm.add_argument("--yes", action="store_true", help="Don't ask.")

    pre = sub.add_parser("preset", help="Add or remove a script's saved preset.")
    pre_sub = pre.add_subparsers(dest="preset_action", required=True)
    pa = pre_sub.add_parser("add", help="Save a preset.")
    pa.add_argument("ref", metavar="SCRIPT")
    pa.add_argument("label")
    pa.add_argument("--params", required=True, metavar="TEXT", help=params_help)
    pr = pre_sub.add_parser("remove", help="Remove a preset.")
    pr.add_argument("ref", metavar="SCRIPT")
    pr.add_argument("label")

    sec = sub.add_parser("secret", help="Set, remove or list a script's secrets, kept in "
                                        "Windows Credential Manager.")
    sec_sub = sec.add_subparsers(dest="secret_action", required=True)
    ss = sec_sub.add_parser("set", help="Set or replace a secret. RYOS asks for its value.")
    ss.add_argument("ref", metavar="SCRIPT")
    ss.add_argument("name", metavar="NAME")
    sr = sec_sub.add_parser("remove", help="Remove a secret (asks first).")
    sr.add_argument("ref", metavar="SCRIPT")
    sr.add_argument("name", metavar="NAME")
    sr.add_argument("--yes", action="store_true", help="Don't ask.")
    sl = sec_sub.add_parser("list", help="List a script's secrets by name, never their "
                                         "values.")
    sl.add_argument("ref", metavar="SCRIPT")
    sl.add_argument("--json", action="store_true", help="Print JSON.")

    ve = sub.add_parser("version", help="This RYOS's version and where its logs are; "
                                         "--check asks GitHub whether a newer one is out.")
    ve.add_argument("--check", action="store_true",
                    help="Check for a newer release, and name the file to download.")

    vz = sub.add_parser("verify", help="Check a RYOS zip downloaded by hand: its "
                                        "SHA256SUMS.txt and SHA256SUMS.txt.sig, from "
                                        "the same release, go beside it.")
    vz.add_argument("zip", metavar="ZIP")

    up = sub.add_parser("update", help="Download, check and install the newer release of "
                                        "this RYOS once this command ends; --rollback "
                                        "goes back to the build it replaced.")
    up.add_argument("--rollback", action="store_true",
                    help="Go back to the build the last update replaced.")
    up.add_argument("--yes", action="store_true",
                    help="Don't ask (a warning about your data is still printed).")

    hi = sub.add_parser("history", help="What has run, newest first.")
    hi.add_argument("ref", nargs="?", metavar="SCRIPT")
    hi.add_argument("--pipeline", action="store_true", help="REF names a pipeline.")
    hi.add_argument("--limit", type=int, default=20, metavar="N")
    hi.add_argument("--json", action="store_true", help="Print JSON.")
    hi.add_argument("--stats", action="store_true",
                    help="Print the item's success rate, usual time and the step that "
                         "fails most, instead of its runs (over its newest 200; "
                         "--limit doesn't apply).")
    return p


def _secret_args(argv: list[str], err: TextIO) -> argparse.Namespace:
    if not any(word.startswith("-h") and word != "-h" for word in argv):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                return _parser().parse_args(argv)
        except SystemExit as e:
            if not e.code:
                raise
    print(SECRET_USAGE, file=err)
    raise SystemExit(EXIT_REFUSED)


# -- list ----------------------------------------------------------------------

def _listing(db: ScriptDB, group: str | None = None) -> dict:
    """What ``list`` shows. Never a script's environment: it can hold secrets."""
    scripts = [{"id": row[0], "name": row[1], "group": row[8] or "",
                "ref": Target(SCRIPT, row[0], row[1], row[8] or "").ref,
                "presets": [label for _pid, label, _p in db.list_param_presets(row[0])]}
               for row in db.list_all()
               if group is None or (row[8] or "") == group]
    pipelines = []
    for group_name in [*db.list_groups(), ""]:
        if group is not None and group_name != group:
            continue
        pipelines.extend(_pipeline_rows(db, group_name))
    return {"scripts": scripts, "pipelines": pipelines}


def _pipeline_rows(db: ScriptDB, group: str) -> list[dict]:
    return [{"id": pid, "name": name, "group": group,
             "ref": Target(PIPELINE, pid, name, group).ref,
             "steps": len(db.list_pipeline_steps(pid))}
            for pid, name, *_ in db.list_pipelines(group)]


def _print_listing(listing: dict, out: TextIO) -> None:
    rows = [(f"#{s['id']}", "script", s["ref"],
             f"presets: {', '.join(s['presets'])}" if s["presets"] else "")
            for s in listing["scripts"]]
    rows += [(f"#{p['id']}", "pipeline", p["ref"],
              f"{p['steps']} step{'s' if p['steps'] != 1 else ''}")
             for p in listing["pipelines"]]
    if not rows:
        print("No scripts or pipelines yet.", file=out)
        return
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip()
              + ("  " + r[3] if r[3] else ""), file=out)


# -- run -----------------------------------------------------------------------

def _exit_code(run: Run) -> int:
    if run.status == "ok":
        return EXIT_OK
    if run.status == TIMEOUT:
        return EXIT_TIMEOUT
    if run.status == STOPPED:
        return EXIT_INTERRUPTED
    return run.exit_code if run.exit_code else EXIT_FAILED


def _result(run: Run, tail: int) -> dict:
    finished = run.finished_at
    return {
        "kind": run.target.kind, "id": run.target.item_id, "ref": run.target.ref,
        "status": run.status, "exit_code": run.exit_code,
        "started_at": run.started_at.isoformat(timespec="seconds"),
        "finished_at": finished.isoformat(timespec="seconds") if finished else None,
        "duration_seconds": (round((finished - run.started_at).total_seconds(), 3)
                             if finished else None),
        "output": run.tail(tail),
        "output_lines": run.total,
        "failed_by": run.failed_by,
    }


def _refuse(message: str, as_json: bool, out: TextIO, err: TextIO) -> int:
    if as_json:
        print(json.dumps({"status": "refused", "error": message}), file=out)
    else:
        print(f"ryos: {message}", file=err)
    return EXIT_REFUSED


def _run(args, db: ScriptDB, settings: dict, out: TextIO, err: TextIO,
         notify_window: Callable[[], object], live_dir: Path | None = None,
         secrets: credentials.Store = credentials.NoStore()) -> int:
    kind = SCRIPT if args.command == "run" else PIPELINE
    def stream(_run: Run, text: str, _tag: str | None) -> None:
        out.write(text)
        out.flush()

    runner = HeadlessRunner(db, settings, trigger=SOURCE_CLI,
                            on_output=None if args.json else stream,
                            live_dir=live_dir, secrets=secrets)
    try:
        target = resolve(db, kind, args.ref)
        if kind == SCRIPT:
            run = runner.start_script(target, params=args.params, preset=args.preset)
        else:
            given, problem = pipelineparams.parse_assignments(args.param)
            if problem is not None:
                raise HeadlessError(problem)
            run = runner.start_pipeline(target, params=given)
    except HeadlessError as e:
        return _refuse(str(e), args.json, out, err)
    try:
        try:
            runner.wait(run, args.timeout)
        except KeyboardInterrupt:
            print("\nryos: stopping…", file=err)
            runner.stop(run)
            runner.wait(run)
    finally:
        runner.stop_all()       # a second Ctrl+C must not leave it running
        notify_window()
    if args.json:
        print(json.dumps(_result(run, args.tail)), file=out)
    elif run.status == TIMEOUT:
        print(f"ryos: {run.target.ref} timed out after {args.timeout:g}s and was stopped.",
              file=err)
    return _exit_code(run)


# -- managing scripts -------------------------------------------------------

def _ask_at_terminal(question: str) -> bool | None:
    """Ask a yes/no question at the terminal; None when there is no terminal
    to ask at (an agent calling ryos-cli, a scheduled task)."""
    if not (sys.stdin and sys.stdin.isatty()):
        return None
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return None


def _more_was_typed() -> bool:
    if sys.platform != "win32":
        return False
    import msvcrt
    more = False
    while True:
        if not msvcrt.kbhit():
            time.sleep(0.05)
            if not msvcrt.kbhit():
                return more
        msvcrt.getwch()
        more = True


def _ask_hidden(question: str) -> str | None:
    if not (sys.stdin and sys.stdin.isatty()):
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass(question)
    except (EOFError, getpass.GetPassWarning):
        return None
    finally:
        more = _more_was_typed()
    if more:
        raise manage.ManageError(MORE_THAN_ONE_LINE)
    return value


def _agreed(question: str, yes: bool, ask, what: str) -> None:
    """Go on when --yes, or a person said yes; refuse otherwise."""
    if yes:
        return
    answer = ask(question)
    if answer is None:
        raise manage.ManageError(f"{what} needs you at a terminal to say yes: "
                                 "run it in one, or add --yes.")
    if not answer:
        raise manage.ManageError("Left as it was.")


def _find(db: ScriptDB, kind: str, ref: str):
    try:
        return resolve(db, kind, ref)
    except HeadlessError as e:
        raise manage.ManageError(str(e)) from None


def _output_files(db: ScriptDB, rows: list) -> dict[int, str]:
    if db.runs_dir is None:
        return {}
    files = {run_id: runoutput.path_for(db.runs_dir, key)
             for run_id, key in db.run_outputs([r[0] for r in rows]).items()}
    return {run_id: str(path) for run_id, path in files.items() if path.is_file()}


def _history_rows(rows: list, failures: dict, outputs: dict) -> list[dict]:
    return [{"id": r[0], "kind": r[3], "name": r[4], "started_at": r[5],
             "finished_at": r[6], "status": r[7], "exit_code": r[8],
             "step": r[9], "by": r[10], "failed_by": failures.get(r[0]),
             "output_file": outputs.get(r[0])} for r in rows]


def _print_stats(db: ScriptDB, target: Target, as_json: bool, out: TextIO) -> None:
    found = stats.for_item(db, target.kind, target.item_id)
    if as_json:
        print(json.dumps({"id": target.item_id, "kind": target.kind,
                          "name": target.name, **stats.as_dict(found)}), file=out)
        return
    said = stats.facts(found)
    if not said:
        print("No finished runs yet.", file=out)
    for key, value in said:
        print(f"{key}: {value}", file=out)


def _set_secret(args, db: ScriptDB, store: credentials.Store, out: TextIO,
                ask_secret) -> str:
    if "=" in args.name:
        raise manage.ManageError(VALUE_ON_THE_LINE)
    problem = credentials.name_problem(args.name)
    if problem is not None:
        raise manage.ManageError(problem.replace(repr(args.name), "That"))
    target = _find(db, SCRIPT, args.ref)
    note = credentials.shared_note(
        credentials.also_used_by(db, target.item_id, args.name))
    if note is not None:
        print(note, file=out)
    value = ask_secret(f"Value for {args.name}: ")
    if value is None:
        raise manage.ManageError(SECRET_NEEDS_TERMINAL)
    manage.set_secret(db, store, target, args.name, value)
    return f"Saved the secret {args.name} for {target.ref}."


def _kept_or_deleted(others: list[str]) -> str:
    if not others:
        return "Its value is deleted."
    verb = "uses" if len(others) == 1 else "use"
    return f"Its value stays, because {credentials.quoted_names(others)} {verb} it."


def _secret(args, db: ScriptDB, store: credentials.Store, out: TextIO, err: TextIO,
            ask, ask_secret, rebuild_window) -> int:
    problem = None
    if args.secret_action == "list":
        target = _find(db, SCRIPT, args.ref)
        rows = manage.secret_rows(db, store, target)
        if args.json:
            print(json.dumps([{"name": name, "state": state} for name, state in rows]),
                  file=out)
        elif not rows:
            print(f"{target.ref} has no secrets.", file=out)
        else:
            width = max(len(name) for name, _state in rows)
            for name, state in rows:
                print(f"{name.ljust(width)}  {credentials.STATE_WORDS[state]}", file=out)
        return EXIT_OK
    if args.secret_action == "set":
        said = _set_secret(args, db, store, out, ask_secret)
    else:
        target = _find(db, SCRIPT, args.ref)
        name = manage.require_secret(db, target, args.name)
        what = _kept_or_deleted(credentials.also_used_by(db, target.item_id, name))
        _agreed(f"Remove the secret {name} from {target.ref}? {what}", args.yes, ask,
                "Removing a secret")
        others, problem = manage.remove_secret(db, store, target, name)
        said = f"Removed the secret {name} from {target.ref}."
        if problem is None:
            said += f" {_kept_or_deleted(others)}"
    print(said, file=out)
    rebuild_window()
    return _reported(problem, err)


def _reported(problem: str | None, err: TextIO) -> int:
    if problem is None:
        return EXIT_OK
    print(f"ryos: {problem}", file=err)
    return EXIT_FAILED


def _left_as_it_was(err: TextIO) -> int:
    print("\nryos: Left as it was.", file=err)
    return EXIT_INTERRUPTED


def _remove(args, db: ScriptDB, store: credentials.Store, out: TextIO, err: TextIO,
            ask, rebuild_window) -> int:
    target = _find(db, SCRIPT, args.ref)
    steps = manage.pipelines_using(db, target)
    also = (f" It is a step of {', '.join(repr(n) for n in steps)}, which lose it."
            if steps else "")
    try:
        _agreed(f"Remove {target.ref}?{also}", args.yes, ask, "Removing a script")
        unused = credentials.only_used_by(db, store, [target.item_id])
        if unused and not args.yes and not ask(
                cardmenu.secrets_offer(unused.values(), len(unused)) + "?"):
            unused = {}
    except KeyboardInterrupt:
        return _left_as_it_was(err)
    deleted, problem = manage.remove_script(db, target, store, unused)
    said = f"Removed {target.ref}."
    if deleted:
        noun = "secret" if len(deleted) == 1 else "secrets"
        said += f" Deleted its {noun} {', '.join(sorted(deleted))}."
    print(said, file=out)
    rebuild_window()
    return _reported(problem, err)


def _manage(args, db: ScriptDB, store: credentials.Store, out: TextIO, err: TextIO,
            ask, rebuild_window) -> int:
    """add / edit / remove / preset / history. Raises ManageError."""
    command = args.command
    if command == "remove":
        return _remove(args, db, store, out, err, ask, rebuild_window)
    if command == "history":
        kind = PIPELINE if args.pipeline else SCRIPT
        target = _find(db, kind, args.ref) if args.ref else None
        if args.stats:
            if target is None:
                raise manage.ManageError(
                    "--stats needs a script, or a pipeline with --pipeline.")
            _print_stats(db, target, args.json, out)
            return EXIT_OK
        rows = manage.history(db, target, max(1, args.limit))
        failures = db.run_failures([r[0] for r in rows])
        if args.json:
            print(json.dumps(_history_rows(rows, failures, _output_files(db, rows))), file=out)
        elif not rows:
            print("Nothing has run yet.", file=out)
        else:
            for line in runhistory.run_lines(rows, failures):
                print(line, file=out)
        return EXIT_OK
    if command == "add":
        target = manage.add_script(db, args.file, name=args.name, group=args.group,
                                   work_dir=args.workdir, params=args.params,
                                   confirmed=args.yes)
        said = f"Added {target.ref} (#{target.item_id})."
    elif command == "edit":
        found = _find(db, SCRIPT, args.ref)
        before = db.failure_rules(found.item_id)
        common_flag = None if args.fail_on_common is None else args.fail_on_common == "on"
        target = manage.edit_script(db, found, name=args.name, group=args.group,
                                    work_dir=args.workdir, params=args.params,
                                    confirmed=args.yes, fail_on=args.fail_on,
                                    no_fail_on=args.no_fail_on,
                                    fail_on_common=common_flag)
        said = f"Changed {target.ref}."
        after = db.failure_rules(target.item_id)
        if after != before:
            said += "\n" + manage.rules_summary(*after)
    else:                                   # preset add / remove
        target = _find(db, SCRIPT, args.ref)
        if args.preset_action == "add":
            manage.add_preset(db, target, args.label, args.params)
            said = f"Saved preset {args.label!r} for {target.ref}."
        else:
            manage.remove_preset(db, target, args.label)
            said = f"Removed preset {args.label!r} from {target.ref}."
    print(said, file=out)
    rebuild_window()
    return EXIT_OK


# -- entry ---------------------------------------------------------------------

def _readable(stream: TextIO) -> None:
    """A Windows console's code page cannot print every character a script
    (or a pipeline's banner) writes; replace those rather than crash."""
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(errors="replace")
        except (OSError, ValueError):
            pass


def _verify(path: str, out: TextIO, err: TextIO) -> int:
    from . import updates
    for stream in (out, err):
        _readable(stream)
    outcome = updates.verify_zip(path)
    if not outcome.ok:
        print(f"ryos: {outcome.message}", file=err)
        return EXIT_REFUSED
    print(outcome.message, file=out)
    return EXIT_OK


def _apply_update_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ryos apply-update",
        description="Swap a downloaded, checked update into place, roll back, or "
                    "finish a swap a crash left behind. Run by RYOS itself.")
    p.add_argument("--install", required=True, metavar="DIR")
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--version", dest="tag", metavar="TAG")
    how.add_argument("--rollback", action="store_true")
    how.add_argument("--recover", action="store_true")
    p.add_argument("--from-version", metavar="V")
    p.add_argument("--from-compatible", type=int, metavar="N")
    p.add_argument("--wait-pid", type=int, action="append", default=[], metavar="PID")
    p.add_argument("--restart", action="store_true")
    return p


def _helper_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _inside(path: Path, folder: Path) -> bool:
    a = os.path.normcase(os.path.realpath(path))
    b = os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:
        return False


def _apply_update(argv: list[str], out: TextIO, err: TextIO, effects) -> int:
    try:
        args = _apply_update_parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else EXIT_OK
    if buildinfo.variant() == buildinfo.PORTABLE:
        print("ryos: RYOS from source does not update itself.", file=err)
        return EXIT_REFUSED
    from . import swap
    from .logger import get_logger
    log = get_logger("cli")
    effects = effects or swap.Effects()
    try:
        folders = swap.folders_for(args.install)
    except ValueError as e:
        print(f"ryos: {e}", file=err)
        return EXIT_REFUSED

    def start_ryos_again() -> None:
        if not args.restart:
            return
        if not all(effects.wait_for_exit(pid, swap.WAIT_SECONDS) for pid in args.wait_pid):
            return
        exe = folders.install / swap.WINDOW_EXE
        if exe.is_file():
            try:
                effects.spawn([str(exe)], folders.install)
            except OSError as e:
                log.warning("Could not start %s again: %s", exe, e)

    def refuse(message: str) -> int:
        print(f"ryos: {message}", file=err)
        log.info("apply-update refused: %s", message)
        start_ryos_again()
        return EXIT_REFUSED
    helper = _helper_dir()
    for folder in (folders.install, folders.previous, folders.incoming,
                   folders.incoming_part, folders.outgoing):
        if _inside(helper, folder):
            return refuse(f"This ryos-cli runs from {helper}, inside {folder}, which "
                          "the swap moves; run the copy in the updates folder.")
    os.chdir(helper)
    from .logger import setup_logging
    from .settings import CLI_LOG_PATH, _load_settings
    settings = _load_settings()
    setup_logging(settings.get("logging_enabled", True),
                  settings.get("log_level", "INFO"), CLI_LOG_PATH)
    if args.recover:
        result = swap.recover(swap.journal_dir_for(folders.install), effects=effects)
        if result is None:
            print("There is no unfinished update to finish.", file=out)
            return EXIT_OK
    elif args.rollback:
        result = swap.roll_back(folders.install, wait_pids=args.wait_pid,
                                restart=args.restart, from_version=args.from_version,
                                effects=effects, from_compatible=args.from_compatible)
    else:
        from . import updates
        from .selfupdate import is_newer
        if args.from_version and not is_newer(args.tag, args.from_version):
            return refuse(f"RYOS {args.from_version} is already installed in "
                          f"{folders.install}; {args.tag} is not newer.")
        zip_path = updates.downloaded(args.tag)
        if zip_path is None:
            return refuse(f"RYOS {args.tag} is not downloaded and checked, so it "
                          "cannot be applied.")
        result = swap.apply_update(folders.install, zip_path, version=args.tag,
                                   from_version=args.from_version,
                                   wait_pids=args.wait_pid, restart=args.restart,
                                   effects=effects, from_compatible=args.from_compatible)
    log.info("apply-update %s: %s", result.code, result.message)
    if result.code == swap.DONE:
        print(result.message, file=out)
        return EXIT_OK
    print(f"ryos: {result.message}", file=err)
    if result.code == swap.REFUSED:
        if result.message != swap.IN_PROGRESS and result.state != swap.NOT_EXITED:
            start_ryos_again()
        return EXIT_REFUSED
    return EXIT_FAILED


def _release_fetch(settings: dict | None) -> Callable[[], Any]:
    def fetch():
        from . import updates
        known = settings
        if known is None:
            from .settings import _load_settings
            known = _load_settings()
        return updates.fetch_release(updates.offers_release_candidates(known))
    return fetch


def _update(args, out: TextIO, err: TextIO, ask, fetch_update, download_update,
            updater, settings: dict | None = None) -> int:
    """``ryos update [--rollback] [--yes]``: no lock, no Qt, no database
    opened; the swap itself runs in a helper once this command ends."""
    from . import selfupdate, swap, updates
    from .db import COMPATIBLE_FROM, read_compatible_from
    from .logger import get_logger
    from .notifications import NEWER, UNREACHABLE_NOTICE, update_status
    from .settings import CLI_LOG_PATH, DB_PATH
    for stream in (out, err):
        _readable(stream)
    if updater is None:
        from .logger import setup_logging
        from .settings import _load_settings
        settings = _load_settings() if settings is None else settings
        setup_logging(settings.get("logging_enabled", True),
                      settings.get("log_level", "INFO"), CLI_LOG_PATH)
        updater = selfupdate.real()
    log = get_logger("cli")
    kind = selfupdate.ROLLBACK if args.rollback else selfupdate.UPDATE

    def refuse(message: str) -> int:
        print(f"ryos: {message}", file=err)
        log.info("update refused: %s", message)
        return EXIT_REFUSED
    install = updater.install
    if install is None or updater.which == buildinfo.PORTABLE:
        return refuse(updates.FROM_SOURCE)
    if _inside(Path(os.getcwd()), install):
        return refuse(f"This terminal is in {install}, which the update moves: "
                      "cd out of it, then run `ryos-cli update` again.")
    previous = None
    if kind == selfupdate.ROLLBACK:
        previous = swap.previous_build(install, check_files=True)
        if previous is None:
            return refuse("There is no earlier build of RYOS to roll back to beside "
                          f"{install}.")
    blockers = updater.blockers()
    problem = updater.problem()
    stop = selfupdate.obstacle(kind, where=selfupdate.CLI, install=install,
                               blockers=blockers, write_problem=problem)
    if stop is not None:
        return refuse(stop.text)
    if kind == selfupdate.UPDATE:
        release = (fetch_update or _release_fetch(settings))()
        status, tag, _url = update_status(updates.check_of(release), __version__)
        if release is None:
            print(f"ryos: {UNREACHABLE_NOTICE[1]}", file=err)
            return EXIT_FAILED
        if status != NEWER:
            print(f"Up to date: RYOS {__version__} is the latest.", file=out)
            return EXIT_OK
        outcome = (download_update or updates.download)(release)
        if not outcome.ok:
            if outcome.message == updates.NO_KEY:
                return refuse(outcome.message)
            print(f"ryos: {outcome.message}", file=err)
            return EXIT_FAILED
        target: str | None = tag
        db_needs: int | None = 1
        previous_accepts = 1
    else:
        assert previous is not None
        target = previous.version
        db_needs = read_compatible_from(DB_PATH)
        previous_accepts = previous.compatible_from
    decision = selfupdate.decide(
        kind, where=selfupdate.CLI, which=updater.which, install=install,
        current=__version__, target=target, blockers=blockers,
        write_problem=problem, active_runs=0, due=0,
        db_needs=db_needs, previous_accepts=previous_accepts)
    if decision.verdict != selfupdate.GO:
        return refuse(decision.text)
    question = decision.text
    if decision.warning:
        if args.yes:
            print(f"ryos: warning: {decision.warning}", file=err)
        question = f"{decision.warning} {question}"
    try:
        _agreed(question, args.yes, ask, "Updating RYOS")
    except manage.ManageError as e:
        return refuse(str(e))
    try:
        argv, cwd = selfupdate.prepare(updater, kind, tag=target, current=__version__,
                                       compatible_from=COMPATIBLE_FROM, restart=False)
        updater.spawn(argv, cwd)
    except (swap.SwapError, OSError) as e:
        print(f"ryos: {e}", file=err)
        log.warning("update could not start: %s", e)
        return EXIT_FAILED
    log.info("update started: %s", argv)
    becomes = "goes back to" if kind == selfupdate.ROLLBACK else "becomes"
    print(f"RYOS in {install} {becomes} {str(target).lstrip('v')} once this command "
          f"ends; what happened goes to {CLI_LOG_PATH}.", file=out)
    return EXIT_OK


def _notify_running_window() -> None:
    from .single_instance import RELOAD, signal_running
    signal_running(RELOAD)


def _rebuild_running_window() -> None:
    from .single_instance import REBUILD, signal_running
    signal_running(REBUILD)


def main(argv: list[str], *, db: ScriptDB | None = None, settings: dict | None = None,
         out: TextIO | None = None, err: TextIO | None = None,
         notify_window: Callable[[], object] | None = None,
         rebuild_window: Callable[[], object] | None = None,
         ask: Callable[[str], bool | None] | None = None,
         fetch_release: Callable[[], object] | None = None,
         swap_effects=None, updater=None,
         fetch_update: Callable[[], object] | None = None,
         download_update: Callable[[object], object] | None = None,
         live_dir: Path | None = None,
         secrets: credentials.Store | None = None,
         ask_secret: Callable[[str], str | None] | None = None) -> int:
    """Run one command. Everything with an effect outside this process is an
    argument, so tests pass throwaway ones; the defaults are the real ones."""
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    if argv and argv[0] == "apply-update":
        return _apply_update(argv[1:], out, err, swap_effects)
    if argv and argv[0] in REMOVED_COMMANDS:
        print(f"ryos: {REMOVED_COMMANDS[argv[0]]}", file=err)
        return EXIT_REFUSED
    try:
        args = (_secret_args(argv, err) if argv[:1] == ["secret"]
                else _parser().parse_args(argv))
    except SystemExit as e:             # --help, --version, or a bad line
        return e.code if isinstance(e.code, int) else EXIT_OK
    if args.command == "version":
        print(_version_line(), file=out)
        # Lazily, and before any settings, database or log set-up: this
        # command must work when those are what is broken.
        from . import bugreport
        from .settings import LOG_DIR
        for line in bugreport.log_lines(
                str(LOG_DIR), window=True, cli=True):
            print(line, file=out)
        if not args.check:
            return EXIT_OK
        from . import notifications, updates
        fetch = fetch_release or _release_fetch(settings)
        status, tag, url = notifications.update_status(
            updates.check_of(fetch()), __version__)
        staged = None
        updates_itself = False
        if status == notifications.NEWER:
            staged = updates.downloaded(tag)
            updates_itself = updates.asset_name() is not None
        print(notifications.version_check_text(
            status, tag, url, __version__, buildinfo.download_name(),
            downloaded=staged, updates_itself=updates_itself), file=out)
        return EXIT_FAILED if status == notifications.UNREACHABLE else EXIT_OK
    if args.command == "verify":
        return _verify(args.zip, out, err)
    if args.command == "update":
        return _update(args, out, err, ask or _ask_at_terminal, fetch_update,
                       download_update, updater, settings)
    if settings is None or db is None:
        from .logger import setup_logging
        from .settings import CLI_LOG_PATH, DATA_DIR, LIVE_DIR, RUNS_DIR, _load_settings
        settings = _load_settings() if settings is None else settings
        setup_logging(settings.get("logging_enabled", True),
                      settings.get("log_level", "INFO"), CLI_LOG_PATH)
        try:
            if db is None:
                db = ScriptDB()
                db.runs_dir = RUNS_DIR
                live_dir = LIVE_DIR if live_dir is None else live_dir
                secrets = credentials.real(DATA_DIR) if secrets is None else secrets
        except NewerDatabaseError as e:
            print(f"ryos: {e}", file=err)
            return EXIT_REFUSED
    # Every command can print a mark the console's code page lacks: history's
    # "✓ OK", a name, a script's own output.
    for stream in (out, err):
        _readable(stream)
    store = credentials.NoStore() if secrets is None else secrets
    if args.command == "secret":
        try:
            return _secret(args, db, store, out, err, ask or _ask_at_terminal,
                           ask_secret or _ask_hidden,
                           rebuild_window or _rebuild_running_window)
        except manage.ManageError as e:
            print(f"ryos: {e}", file=err)
            return EXIT_REFUSED
        except KeyboardInterrupt:
            return _left_as_it_was(err)
    if args.command in ("add", "edit", "remove", "preset", "history"):
        try:
            return _manage(args, db, store, out, err, ask or _ask_at_terminal,
                           rebuild_window or _rebuild_running_window)
        except manage.ManageError as e:
            print(f"ryos: {e}", file=err)
            return EXIT_REFUSED
    if args.command == "list":
        group = args.group
        if group is not None:
            try:
                manage.require_group(db, group)
            except manage.ManageError as e:
                return _refuse(str(e), args.json, out, err)
        listing = _listing(db, group)
        if args.json:
            print(json.dumps(listing), file=out)
        elif group is not None and not (listing["scripts"] or listing["pipelines"]):
            print(manage.empty_group(group), file=out)
        else:
            _print_listing(listing, out)
        return EXIT_OK
    return _run(args, db, settings, out, err,
                notify_window if notify_window is not None else _notify_running_window,
                live_dir, store)
