# Contributing to RYOS

Thanks for hacking on RYOS. This guide gets you from a fresh clone to a green
test run, then explains the conventions the codebase expects.

## Prerequisites

- **[uv](https://docs.astral.sh/uv/getting-started/installation/)** — the only
  thing you need to install. It provisions Python ≥3.10, creates the
  environment, and installs dependencies on demand. On Windows you can run
  `install_uv.bat`.

No manual `pip install` or virtualenv setup is required.

## Get it running

```bash
git clone https://github.com/lqvu-zen/RYOS.git
cd RYOS
uv run ryos            # launches the app; double-clicking run.bat does the same
```

`uv` reads `pyproject.toml`, builds an isolated environment, installs the lone
runtime dependency (`PySide6`), and invokes the `ryos` console-script
(`ryos.__main__:main`), which starts the Qt app.

## Run the tests and linter

```bash
uv run --no-project --with pytest pytest -q   # ~1,000 tests, runs headless
uvx ruff check .                              # lint
```

The unit tests need no display — the same way CI runs them. `--no-project`
skips the project sync because the tests manage `sys.path` themselves. Only
`tests/test_ryos.py` is collected; the other files in `tests/` are the GUI
smokes (`qt_smoke.py`, `session_smoke.py`, …, see `CLAUDE.md`) and a few tiny
fixtures the unit tests run as subprocesses (`echo_args.bat`, `uv_hello.py`,
`uv_runner.bat`) — see the `[tool.pytest.ini_options]` block in
`pyproject.toml`.

To try the app by hand with sample scripts, generate an import file and load
it with Options → Import config (it adds a "Samples" group; your data is
otherwise untouched):

```bash
uv run python samples/make_import.py
```

`samples/README.txt` says what each script is for.

## Project layout

```
ryos/
  __main__.py        entry point (ryos console-script)
  db.py              ScriptDB — all SQLite
  interpreter.py     extension→interpreter, command building
  settings.py        paths, defaults, load/save
  quickrun.py        pure Quick Run helpers
  jobs.py            Job, JobRegistry, format_elapsed
  runner.py          subprocess worker + output-queue decoding
  notifications.py   toast + GitHub update check
  logger.py          rotating-file logging
  startup.py         Windows run-at-login registry
  qtui/              the Qt interface (window, cards, dialogs, tray, start-up)
tests/               test_ryos.py and the smokes (qt_smoke, session_smoke, ...)
samples/             sample scripts to try the app with
docs/                this guide, ARCHITECTURE.md, API_REFERENCE.md
```

Read `docs/ARCHITECTURE.md` first — it explains the two-layer design and the
threading/queue model that most changes have to respect.

## Conventions

**Keep the core UI-free.** The top-level modules (everything outside
`ryos/qtui/`) must not import PySide6 or `ryos.qtui`. That separation is what
lets the unit suite run without a display or Qt.

**Never touch a widget from a worker thread.** Subprocess output flows back
through the `queue.Queue` and is drained on the UI thread by a `QTimer`
(`qtui/jobs.py`). New background work should follow the same pattern.

**Put new business logic in a testable place.** Rules live in top-level
modules (`quickrun`, `jobs`, `runner`, `cardstyle`, `scriptform`, ...) so they
can be unit-tested; the Qt code draws them. Prefer adding a pure function you
can test directly over growing a window class.

**Schema changes go through migrations.** Don't edit `_ensure_baseline()` (it's
frozen at the v1 schema). Add an entry to `_MIGRATIONS` in `db.py` keyed by the
new `user_version`; it runs exactly once per database.

**Settings are additive.** Add a key with a sensible default to
`_SETTINGS_DEFAULTS` in `settings.py`. `_load_settings()` merges stored values
over the defaults, so old `settings.json` files keep working.

**Lint rules.** Ruff is configured to a focused set (`E4`, `E7`, `E9`, `F`) in
`pyproject.toml` — line-length (`E501`) and ambiguous-name (`E741`) are
deliberately off. Match the existing style rather than reformatting wholesale.

## Adding a new script type

To support a new file extension, add it in two places in `interpreter.py`:
`detect_interpreter()` (the extension→command map) and `_script_tag()` (the
badge label and colour). If it's a runnable type users might Quick-Run, also add
the extension to `quick_run_index_extensions` in `settings.py`. Add a case to
`TestDetectInterpreter` in `tests/test_ryos.py`.

## Submitting changes

1. Branch from `main`.
2. Make the change; add or update tests in `tests/test_ryos.py`.
3. Run `uvx ruff check .` and the test command above — both must pass.
4. Open a PR. CI runs ruff + pytest on Ubuntu and Windows with Python
   3.14, plus the Qt smokes, type and repo-rule checks; all must be green. The Frozen builds workflow
   (`.github/workflows/frozen.yml`) builds the downloads nightly and runs
   `tests/release_check.py --ci` on them; start it by hand with
   `gh workflow run frozen.yml` when a change touches packaging.

## Building a release executable

The primary packager is cx_Freeze (produces a folder you zip and distribute):

```bash
uv run --python 3.14 --with cx_Freeze python setup_cxfreeze.py build_exe
# or double-click build.bat / build_cxfreeze.bat
```

Output lands in `dist/cxfreeze/` (`RYOS.exe` plus DLLs). Don't bump
`__version__` in a change; only the release commit changes it, and the
maintainer chooses the number. `pyproject.toml` reads it from
`ryos/__init__.py`.

### The release key

Every build trusts one Ed25519 public key (`buildinfo.RELEASE_PUBLIC_KEY`, written into the build by
`setup_cxfreeze.py`). The maintainer signs each release's `SHA256SUMS.txt` with the private key
(`tools/sign_release.py sign`) after `build_release.py` and before `release_check.py`; the key file
lives outside the repository, protected by a passphrase, and `.gitignore` refuses key files.

**If the key file or its passphrase is lost,** nothing already installed can be updated to a build
signed with a new key: make a new pair (`tools/sign_release.py new`), put its public key in
`buildinfo.RELEASE_PUBLIC_KEY`, and tell users to update by hand once to a build carrying it. If the
key may have leaked, do the same and say so in the release notes.

