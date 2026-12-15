# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the App

```bash
uv run ryos
```

`uv` reads `pyproject.toml`, provisions Python ≥3.10 in an isolated environment, installs `PySide6`, and invokes the `ryos` console-script entry (`ryos.__main__:main`), which starts the Qt app (`ryos/qtui/main.py`). No manual `pip install` or virtualenv setup needed.

If `uv` is not installed: `pip install uv` or see https://docs.astral.sh/uv/getting-started/installation/

Apart from PySide6, everything is from the standard library (sqlite3, subprocess, threading).

## Building the Executable

```bash
uv run --python 3.14 --extra mcp --with cx_Freeze python setup_cxfreeze.py build_exe
# or double-click build.bat / build_cxfreeze.bat
```

Output: `dist/cxfreeze/` folder containing `RYOS.exe` (the window), `ryos-cli.exe` (the command line, built with the console base -- `RYOS.exe` has no stdout) and required DLLs (`setup_cxfreeze.py` leaves out the Qt libraries and plugin folders RYOS does not use, Qt's translations, and Tcl/Tk). Distribute the whole folder (or zip it). cx_Freeze is the only supported packager.

`RYOS_VARIANT` picks the download (`ryos/buildinfo.py`): `windows` (the default) has **no MCP server** -- the SDK is excluded even when installed, `ryos-cli mcp` exits 125 saying so, and the "Available to agents" checkbox is hidden (its database column untouched); `windows-ai` builds into `dist/cxfreeze-ai/` with the MCP server inside `ryos-cli.exe` (the SDK adds about 28 MB, most of it `cryptography` and `pydantic_core`, both imported when the server starts; `setup_cxfreeze.py` refuses to build it without the `mcp` extra); `agent` is below. The variant IDs and zip names are fixed: each build's update notice names its own zip.

Every download at once, as a release needs them: `uv run --python 3.14 --extra mcp --with cx_Freeze python build_release.py` builds the three frozen variants, writes `RYOS-windows.zip`, `RYOS-windows-ai.zip`, `RYOS-agent.zip`, `RYOS-portable.zip` and `SHA256SUMS.txt` to `dist/`, and checks what each zip must and must not hold.

RYOS Agent, `ryos-cli.exe` alone without the window or Qt (about 48 MB): `RYOS_VARIANT=agent uv run --python 3.14 --extra mcp --with cx_Freeze python setup_cxfreeze.py build_exe` builds it in `dist/cxfreeze-agent/`, and `uv run python tests/launch_smoke.py --cli-only dist/cxfreeze-agent/ryos-cli.exe` checks it: it says it is RYOS Agent, carries no Qt and no window, and its command line and MCP server work against a throwaway folder.

To check a build starts without touching your own data: `uv run python tests/launch_smoke.py --exe dist/cxfreeze/RYOS.exe` (a throwaway data folder, no registry writes, no toasts, no window; `--visible` shows it on a second screen). It then runs the command line in the same folder -- `ryos-cli.exe` beside a built `RYOS.exe`, which must be there, or `python -m ryos` -- with `--version`, `list` and a real `run`, and, for a build with AI agents, talks MCP to `ryos-cli.exe mcp` (initialize, the tool list, `list_scripts`) as plain JSON-RPC, so the smoke itself needs no SDK -- or, for the build without them, checks `ryos-cli.exe mcp` refuses with 125.

The release gate, after `build_release.py`: `uv run python tests/release_check.py` checks all four zips in `dist/` on throwaway data (launch smokes, the CLI's management commands, MCP list/run/poll/stop, `session_smoke` in both layouts, an upgrade from a fixture database of every past release in `tests/fixtures/db/`, mixed installs in both orders, the newer-database guard, that each exe names HEAD's commit, and self-update: a copy of each frozen build, marked `TEST_UPDATES` with the RFC 8032 test key, updates from a signed release served on 127.0.0.1 and rolls back, refusing an unsigned or wrongly signed release and keeping the old build whole when its helper is killed mid-swap or a file is held open; the source refuses, and the shipped builds ignore the test source) and ends `RELEASE CHECK PASSED` or exits 1. The release skill (`/devflow-release:release`) runs it before a release candidate and again before promotion; `tests/fixtures/db/make_fixtures.py vX.Y.Z` adds a fixture when a release brings a new schema.

To check the Qt app against your own data without changing it: `uv run python tests/real_data_smoke.py` (copies `%APPDATA%\RYOS` to a throwaway folder, opens every dialog and editor on the copy, prints counts only, and checks the real folder is unchanged; `--visible` as above; `--db PATH` opens a copy of another database file instead, e.g. an older backup, to check an upgrade).

To run a whole working session in the Qt app: `uv run python tests/session_smoke.py` (a throwaway folder; makes a group and scripts through their dialogs, runs, fails, retries, stops, builds and runs a pipeline, fires a schedule, uses Quick Run, search, select mode, export/import, options and themes, then restarts and checks what persisted; `--visible` as above).

## Command line

`ryos` alone opens the window. Given a command it runs headless, beside a running window and without touching its lock or run-at-login entry:

```bash
uv run ryos list [--json]
uv run ryos run <script> [--preset LABEL | --params="--flag value"] [--timeout S] [--json]
uv run ryos pipeline <pipeline> [--timeout S] [--json]
uv run ryos add <file> [--name N] [--group G] [--workdir DIR] [--params="..."] [--expose] [--yes]
uv run ryos edit <script> ... | remove <script> | expose <script> on|off [--pipeline]
uv run ryos expose --group <group> on|off [--yes]   # a group's scripts and pipelines, as they are now
uv run ryos list --group <group>                     # what is in it, and what is not available yet
uv run ryos preset add|remove <script> <label> [--params="..."] | history [<script>] [--json]
uv run ryos verify <zip>         # a zip downloaded by hand; SHA256SUMS.txt and its .sig beside it
uv run ryos update [--rollback] [--yes]   # install the newer release (or go back) once it ends; refused from source
uv run --extra mcp ryos mcp      # MCP server over stdio, for AI agents
```

Name an item by its name, `group/name` or `#id` (an ambiguous name is refused with the candidates). Exit codes: the script's own; 1 failed; 124 timed out; 125 refused by RYOS; 130 interrupted. Runs are recorded in History as `cli`. Its tests (`tests/test_cli.py`, `tests/test_headless.py`) run real tiny scripts against throwaway databases.

`ryos mcp` serves only the scripts and pipelines ticked **Available to agents** (off by default; never set by an import), runs them with their own parameters or a preset (no free-text arguments), and pages their output. Its rules live in `ryos/agenttools.py`, tested without the SDK; `tests/test_mcpserver.py` drives the real server with a real client and needs `--with "mcp>=2.3,<3"` (CI has it). Plan and decisions: `docs/archive/agent-support.md`.

## Versions

`__version__` in `ryos/__init__.py` (and `version=` in `setup_cxfreeze.py`) changes **only when the release skill (`/devflow-release:release`) cuts a release candidate or a release**. A feature or fix commit, or a PR, never bumps it: between releases the tree holds the last published version, or `X.Y.Z-rcN` while that release candidate is being tested. `-rcN` appears only on the candidate commit the release skill makes (`setup_cxfreeze.py` then says `X.Y.Z`: the Windows version resource takes numbers only); never `-dev`. (PR #14 bumped it to 2.0.1 on its own; no 2.0.1 was ever released.)

The maintainer chooses the version number. Before a release, ask for it and wait for the answer — even if one was suggested earlier, a bare "release" or "go ahead" doesn't pick it.

**The escape rule.** Every bug found after a release gets one line in `docs/BEHAVIOUR.md` § Escapes: "#NN (vX.Y.Z): should have been caught by <check>; added <test / map entry / release_check case>". The fix's commit adds that line and that check.

## Harness

`.claude/settings.json` turns the process rules into checks for every session. Its `env` block sets `PYTHONIOENCODING=utf-8`, `RYOS_NO_TOASTS=1` and `RYOS_NO_REGISTRY=1`, so commands don't prefix them (`QT_QPA_PLATFORM=offscreen` is still written out where needed). `gh release create/edit/delete/upload` and a forced `git push` ask Vũ; reverting `docs/STATUS.md` or `docs/plans/` (`git checkout`, `git restore`, `git reset --hard`) and reading or writing the signing key (`~/ryos-keys`, `*.pem`, `*.key`, `*.p8`) are denied. devflow's guard hook, configured by `.claude/devflow.json`, refuses a write into the real `%APPDATA%\RYOS` or `%LOCALAPPDATA%\RYOS`, starting RYOS without pointing `APPDATA` and `LOCALAPPDATA` at a throwaway folder in the same command, any command touching the key, and publishing a release without a `release_check` stamp for HEAD and the current `SHA256SUMS.txt`. RYOS's own `.claude/hooks/guard.py` still runs beside it, because it also binds the stamp to `SHA256SUMS.txt.sig` (UP-35); it retires once devflow's guard can bind both. devflow's session-start hook prints the branch, uncommitted files, CI on HEAD and the plan's next open step. CI's `devflow` job (`tools/devflow_checks.py`) fails a commit that changes `__version__` unless it is titled `Release candidate X.Y.Z-rcN` or `Release X.Y.Z`, any new comment line under `ryos/`, an AI-attribution line, a broken anchor in `docs/architecture/`, and a change to a routed path that neither updates its area doc nor says why not. The allow list holds stable patterns only, never scratch paths or one-off edits. A session that breaks a process rule adds the rule or hook case that would have stopped it (`docs/BEHAVIOUR.md` § Harness escapes); changing `ask` or `deny` needs Vũ's approval.

## Architecture

Qt (PySide6) desktop app organized as the `ryos/` package: toolkit-free rules and data in the top-level modules, the interface in `ryos/qtui/`. Entry point is `ryos.__main__:main`, exposed as the `ryos` console-script via `pyproject.toml`.

| Concern                                        | Module                  |
| ---------------------------------------------- | ----------------------- |
| Paths, settings load/save                      | `ryos/settings.py`      |
| Windows "run at login" registry                | `ryos/startup.py`       |
| Toast + GitHub update check                    | `ryos/notifications.py` |
| Find, download and check this download's update | `ryos/updates.py`     |
| Ed25519 signature check (verify only)          | `ryos/ed25519.py`       |
| `SHA256SUMS.txt.sig` format and its check      | `ryos/signature.py`     |
| Apply / roll back an update: swap plan, journal | `ryos/swap.py`         |
| When to update: verdicts, words, start-up settle | `ryos/selfupdate.py`  |
| Which download this is (windows/agent/source)  | `ryos/buildinfo.py`     |
| `ScriptDB` (all SQLite logic)                  | `ryos/db.py`            |
| `detect_interpreter`, `build_command`          | `ryos/interpreter.py`   |
| Subprocess worker + output-queue protocol      | `ryos/runner.py`        |
| `Job` state, `JobRegistry`, capacity split     | `ryos/jobs.py`          |
| Pipeline sequencing, step policies             | `ryos/job_controller.py`|
| Launching runs, shared by window and headless  | `ryos/jobhost.py`       |
| Runs with no window (CLI / MCP engine)         | `ryos/headless.py`      |
| Command line: `ryos list / run / pipeline`     | `ryos/cli.py`           |
| `ryos-cli add/edit/remove/expose/preset` rules | `ryos/manage.py`        |
| What an agent may do (MCP tools, no SDK)       | `ryos/agenttools.py`    |
| `ryos mcp`: the MCP server (stdio)             | `ryos/mcpserver.py`     |
| Recurring schedules (pure, naive local time)   | `ryos/scheduling.py`    |
| Firing due schedules (shared sweep)            | `ryos/schedule_runner.py` |
| Run-history formatting                         | `ryos/history.py`       |
| Time left from history (median of ok runs)     | `ryos/estimate.py`      |
| Failure patterns: rules, matching, wording     | `ryos/failurepatterns.py` |
| Card search / filtering                        | `ryos/search.py`        |
| Group ordering and collapse state              | `ryos/grouping.py`      |
| Card and tab right-click menus (as data)       | `ryos/cardmenu.py`      |
| Select mode: bar text, run-selected plan       | `ryos/selection.py`     |
| Outside-base-folder check and its wording      | `ryos/basefolder.py`    |
| Card sections, favourites, collapse state      | `ryos/sections.py`      |
| Maximised list + detail layout: rules, wording | `ryos/detail.py`        |
| Activity bar: up next, recent, summary       | `ryos/activity.py`      |
| Report a bug: the filled-in GitHub issue link | `ryos/bugreport.py`    |
| Suggest a feature: the filled-in GitHub issue link | `ryos/suggestion.py` |
| Export / import / Delete All wording           | `ryos/configio.py`      |
| Drag-and-drop reordering rules                 | `ryos/dragdrop.py`      |
| Monitor work areas (pure geometry)             | `ryos/screens.py`       |
| Tray contents, close/minimise/quit rules       | `ryos/traypolicy.py`    |
| Single-instance guard / handoff                | `ryos/single_instance.py` |
| Theme gallery + WCAG `contrast_ratio`          | `ryos/themes.py`        |
| Qt window, dialogs, cards, tray, start-up      | `ryos/qtui/*`           |
| `__version__`                                  | `ryos/__init__.py`      |

Fuller detail, including which modules are unit-tested and why each was
extracted, lives in `docs/ARCHITECTURE.md`.

What must keep working, and **every surface** it shows up on (normal and compact rows, favourite chips, the All tab, the detail pane, select mode, scripts and pipelines, window and CLI), with the test guarding each: `docs/BEHAVIOUR.md`. Read an area's rows before changing it; a fix updates its entry and test, a new behaviour adds one.

`docs/STATUS.md` is the project status, kept by `/devflow:manage-project` (with the read-only `devflow:planner` agent for drafting plans); coding sessions read it but record plan progress in each plan's Status table.

Execution runs in a `threading.Thread`; output is fed through a `queue.Queue` and drained every 80 ms by `JobHost.pump()` (`ryos/jobhost.py`) — on the UI thread by a `QTimer` in the window (`qtui/jobs.py`).

## Code Style

**DON'T ADD CODE COMMENTS.** Do not write comments (`#` lines, trailing comments, block comments) in new or changed code. Names, structure and tests carry the intent; why-it-exists notes belong in `docs/` and the commit message. Existing comments are left alone unless the line they sit on is being rewritten.

## Key Design Choices

- **Thread-safe output**: worker thread puts lines into a `Queue`; the main loop polls it — never touch a widget from the worker.
- **Interpreter detection**: extension-to-interpreter map in `detect_interpreter()`; users can override with a custom interpreter field.
- **Parameter parsing**: `shlex.split(params, posix=not sys.platform.startswith("win"))` — platform-aware.
- **Process termination**: a job may have several steps in flight, so handles live in `Job.processes` (`step_token -> Popen`); `Stop` walks `job.active_processes()` and calls `.terminate()` on each. `Job.current_process` still exists for the single-step path — don't reach for it when writing anything pipeline-aware.
- **One-way imports**: `ryos/qtui/*` may import top-level modules; top-level modules must never import it. That is what keeps the core unit-testable without a display or Qt. The one exception is the entry point, `__main__`, which imports it inside `main()`.
- **Real effects are passed in**: the Qt window saves settings, reconfigures the log, shows toasts, checks for updates, writes run-at-login and quits only through arguments that do nothing by default. `ryos/qtui/main.py` is the one place that passes the real ones, so tests can build windows freely.
- **Schema changes**: `_ensure_baseline()` in `db.py` is frozen. New columns and tables go in `_MIGRATIONS`, keyed by the `PRAGMA user_version` they upgrade to, and each one re-checks `PRAGMA table_info` so it is safe to run twice.
- **Widening an accessor row is a breaking change**: `db.get()` and `list_pipeline_steps()` are unpacked by name in the UI, and appending a column has silently broken those call sites three times. Slice to a fixed width (`rec[:7]`, `row[:8]`) at the call site, and `TestRowWidthsArePinned` in `tests/test_ryos.py` pins the widths as a tripwire.

## How work is done here (devflow)

This project uses the devflow plugin. Its profile is `.claude/devflow.md` (architecture rules, verify commands, edit bounds, release); its guard config is `.claude/devflow.json`.

- New capability or improvement: `/devflow:add-feature`. Bug or red CI: `/devflow:fix-bug`. Shipping: `/devflow-release:release` with the `devflow-release` plugin, else by hand as **Release** in the profile says. Status, issues, plans and decisions: `/devflow:manage-project`. Continue the plan: `/devflow:next-step`.
- What must keep working, on every surface, with the test guarding each: `docs/BEHAVIOUR.md`. Read an area's rows before changing it; a fix updates its entry and test, a new behaviour adds one.
- Project status: `docs/STATUS.md`, kept by the project manager. Plans: `docs/plans/`, one fresh coding session per step; claim the step first.
- The version changes only in a `Release candidate X.Y.Z-rcN` or `Release X.Y.Z` commit.
- Where another rule in this file meets one of devflow's, **Architecture rules** in `.claude/devflow.md` says which applies.
- **The escape rule.** Every bug found after a release gets one line in `docs/BEHAVIOUR.md` § Escapes, and its fix adds the check that would have caught it.

### When to read an area's doc first

`docs/architecture/` holds one doc per area; its `README.md` has the writing rules. Read an area's doc before a change to its paths or topics when the change spans layers, adds one more instance of a pattern, or reaches a mechanism one or two greps won't find. Read only the sections you need (Flow, Invariants, Recipe, Gotchas). Skip it for a lookup or a one-file fix. A change to a row's paths updates its doc in the same commit, or the commit message carries `Docs-unaffected: <doc>.md - <why>`.

| Paths | Topics | Doc |
|---|---|---|
| `ryos/jobhost.py`, `ryos/job_controller.py`, `ryos/runner.py`, `ryos/jobs.py`, `ryos/headless.py`, `ryos/qtui/jobs.py` | launching, stopping, pipelines, the output queue, hosts | `docs/architecture/run-engine.md` |
| `ryos/updates.py`, `ryos/selfupdate.py`, `ryos/swap.py`, `ryos/signature.py`, `ryos/ed25519.py`, `ryos/buildinfo.py` | finding, checking, applying and rolling back an update; the release signature | `docs/architecture/self-update.md` |
| `ryos/detail.py`, `ryos/sections.py`, `ryos/activity.py`, `ryos/qtui/detail.py`, `ryos/qtui/rail.py`, `ryos/qtui/activity.py` | the maximised list + detail layout, sections, what moves between layouts | `docs/architecture/window-layout.md` |
