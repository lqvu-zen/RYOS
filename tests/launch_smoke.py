#!/usr/bin/env python3
"""Launch RYOS for real -- from source, or a built RYOS.exe -- and check it
starts, without touching the user's own RYOS.

    uv run python tests/launch_smoke.py                 # from source
    uv run python tests/launch_smoke.py --exe dist/cxfreeze/RYOS.exe
    ... --visible                                       # show the window

Everything that is not inside the process is kept away from the real thing:

* APPDATA points at a throwaway folder, so the database, settings, logs,
  themes and instance lock are all new and all thrown away;
* RYOS_NO_REGISTRY=1, so the run-at-login entry is never rewritten -- a build
  launched from dist/ would otherwise point it at itself;
* RYOS_NO_TOASTS=1, so nothing pops up on the screen in use;
* RYOS_ALLOW_MULTIPLE=1, so a running RYOS is neither signalled nor blocked;
* the Qt "offscreen" platform, so no window appears on any screen, unless
  --visible, which puts it on a second screen when there is one.

It waits for the app's "Window shown" log line, closes it, and fails if any
file in the user's real %APPDATA%/RYOS changed, or if the app does not log the
version in ryos/__init__.py -- a stale RYOS.exe left in dist/ would otherwise
pass.

Then the command line, in the same throwaway folder: `--version`, `list
--json` and a real `run --json` of a one-line script -- through ryos-cli.exe
beside a built RYOS.exe (a build without one fails), or `python -m ryos`.
Last, `mcp`, which 2.4 removed: exit 125, the reason on stderr and nothing on
stdout, so an agent still set up to start it fails with words.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WAIT_S = 90


def _source_version() -> str:
    text = (ROOT / "ryos" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


def _snapshot(folder: Path) -> dict:
    if not folder.is_dir():
        return {}
    return {str(p): (p.stat().st_mtime_ns, p.stat().st_size)
            for p in folder.rglob("*") if p.is_file()}


def _second_screen_geometry():
    sys.path.insert(0, str(ROOT / "tests"))
    from smoke_screen import smoke_screen    # the same screen choice as the smokes
    area = smoke_screen()
    return f"540x640+{area[0] + 40}+{area[1] + 40}" if area else None


def _check_cli(cli: list, env: dict, data: Path, problems: list) -> str:
    """The command line against the throwaway folder; a line for the report."""
    def ryos(*args):
        return run_bounded([*cli, *args], cwd=str(ROOT), env=env,
                           stdin=subprocess.DEVNULL, timeout=600)

    version = _source_version()
    got = ryos("--version")
    if f"RYOS {version}" not in got.stdout:
        problems.append(f"the CLI's --version said {got.stdout.strip()!r} "
                        f"(exit {got.returncode}), not RYOS {version}")
        return ""
    sys.path.insert(0, str(ROOT))
    from ryos.db import ScriptDB
    hello = data / "hello.py"
    hello.write_text("print('hello from the CLI')\n", encoding="utf-8")
    db = ScriptDB(data / "scripts.db")
    db.create_group("Smoke")
    db.add("hello", str(hello), "", sys.executable, "Smoke")
    listed = ryos("list", "--json")
    try:
        refs = [s["ref"] for s in json.loads(listed.stdout)["scripts"]]
    except (ValueError, KeyError):
        refs = None
    if refs != ["Smoke/hello"]:
        problems.append(f"the CLI's list said {listed.stdout[:200]!r} {listed.stderr[-300:]!r}")
    ran = ryos("run", "Smoke/hello", "--json", "--timeout", "60")
    try:
        result = json.loads(ran.stdout)
    except ValueError:
        result = {}
    if (ran.returncode != 0 or result.get("status") != "ok"
            or "hello from the CLI" not in result.get("output", [])):
        problems.append(f"the CLI's run gave exit {ran.returncode}: "
                        f"{ran.stdout[:300]!r} {ran.stderr[-300:]!r}")
    shown = Path(cli[0]).name if len(cli) == 1 else "python -m ryos"
    return (f"  [ok] the command line ({shown}): --version ({got.stdout.strip()}), "
            "list, run")


def _check_mcp_removed(cli: list, env: dict, problems: list) -> str:
    got = run_bounded([*cli, "mcp"], cwd=str(ROOT), env=env,
                      stdin=subprocess.DEVNULL, timeout=60)
    if got.returncode != 125 or "MCP was removed" not in got.stderr or got.stdout:
        problems.append(f"the CLI's mcp gave exit {got.returncode}, not 125 with its reason: "
                        f"{got.stdout[-300:]!r} {got.stderr[-300:]!r}")
    return "  [ok] mcp: removed, exit 125, nothing on stdout"


def kill_tree(proc) -> None:
    """End a process and everything it started (run.bat starts uv, which
    starts Python)."""
    if proc.poll() is None:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True)
        else:
            proc.terminate()
        proc.wait(timeout=15)


def run_bounded(cmd: list, *, timeout: float, **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run with its output in files: on Windows, run(timeout=)
    can hang in communicate() when a grandchild (python under uv) still
    holds the pipes. On timeout the whole tree is killed and it raises."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=out, stderr=err, **kwargs)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            raise
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(
            cmd, proc.returncode, out.read().decode("utf-8", errors="replace"),
            err.read().decode("utf-8", errors="replace"))


def launch_window(cmd: list, data: Path, env: dict, wait_s: float = WAIT_S,
                  version: str | None = None) -> tuple[list, str, str]:
    """Start the window with ``cmd`` on the data folder ``data`` (``env``'s
    APPDATA/RYOS), wait for "Window shown", check the log, and kill it.
    Returns (problems, the log's text, the process's own output)."""
    problems: list = []
    # Its output to a file: run.bat's uv can write more than a pipe holds.
    sink = tempfile.TemporaryFile()
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=sink, stderr=subprocess.STDOUT)
    try:
        log_text = ""
        deadline = time.time() + wait_s
        while time.time() < deadline:
            logs = sorted(data.rglob("*.log"))
            log_text = "".join(p.read_text(encoding="utf-8", errors="replace")
                               for p in logs)
            if "Window shown" in log_text or proc.poll() is not None:
                break
            time.sleep(0.5)
        version = version or _source_version()
        if f"RYOS {version} starting" not in log_text:
            problems.append(f"the log does not say RYOS {version} started "
                            "(a stale build?)")
        if "ui=qt" not in log_text:
            problems.append("the log does not say the Qt interface started")
        if "Window shown" not in log_text:
            problems.append(f"no 'Window shown' within {wait_s}s "
                            f"(exit code {proc.poll()})")
        for bad in ("Traceback", "Fatal error", "ERROR", "no SVG"):
            if bad in log_text:
                problems.append(f"the log contains {bad!r}")
        if not (data / "scripts.db").exists():
            problems.append("no database was created in the throwaway folder")
        time.sleep(1.0)                          # let it settle into the loop
        if proc.poll() is not None:
            problems.append(f"the app exited on its own (code {proc.returncode})")
    finally:
        kill_tree(proc)
        sink.seek(0)
        output = sink.read().decode("utf-8", errors="replace")
        sink.close()
    return problems, log_text, output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exe", help="a built RYOS.exe to launch instead of source")
    parser.add_argument("--visible", action="store_true",
                        help="show the window (on a second screen when there is one)")
    args = parser.parse_args()

    real = Path(os.environ.get("APPDATA") or Path.home() / ".local" / "share") / "RYOS"
    before = _snapshot(real)

    tmp = Path(tempfile.mkdtemp(prefix="ryos-launch-"))
    data = tmp / "RYOS"
    data.mkdir()
    settings = {"auto_check_update": False, "open_on_cursor_monitor": False,
                "remember_window_geometry": True, "start_minimized": False,
                "snap_corner": "none"}
    if args.visible:
        geometry = _second_screen_geometry()
        if geometry:
            settings["window_geometry"] = geometry
    (data / "settings.json").write_text(json.dumps(settings), encoding="utf-8")

    env = dict(os.environ, APPDATA=str(tmp), LOCALAPPDATA=str(tmp / "local"),
               RYOS_NO_REGISTRY="1", RYOS_NO_TOASTS="1", RYOS_ALLOW_MULTIPLE="1")
    if not args.visible:
        env["QT_QPA_PLATFORM"] = "offscreen"
    cmd = [str(Path(args.exe).resolve())] if args.exe else [sys.executable, "-m", "ryos"]
    print(f"RYOS launch smoke: {' '.join(cmd)}")
    print(f"  (data in {data}; registry writes off; "
          f"{'window visible' if args.visible else 'no window'})")

    problems, _log_text, output = launch_window(cmd, data, env)

    cli_report = ""
    cli = [sys.executable, "-m", "ryos"]
    if args.exe:
        cli_exe = Path(args.exe).resolve().parent / "ryos-cli.exe"
        cli = [str(cli_exe)] if cli_exe.exists() else []
        if not cli:
            problems.append(f"the build has no {cli_exe.name} beside RYOS.exe")
    if cli:
        cli_report = _check_cli(cli, env, data, problems)
        cli_report += "\n" + _check_mcp_removed(cli, env, problems)

    after = _snapshot(real)
    if after != before:
        changed = sorted(set(after.items()) ^ set(before.items()))
        problems.append(f"the real RYOS folder changed: {changed[:5]}")

    if problems:
        print("\n".join(f"  PROBLEM: {p}" for p in problems))
        if output.strip():
            print("  --- app output ---\n" + output[-2000:])
        print("\nRYOS launch smoke FAILED")
        return 1
    print(f"  [ok] RYOS {_source_version()} started on Qt, showed its window, "
          "stayed up; the real RYOS folder is unchanged")
    if cli_report:
        print(cli_report)
    print("\nRYOS launch smoke PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
