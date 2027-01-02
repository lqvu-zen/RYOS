# RYOS architecture

A small Qt (PySide6) desktop app for running your own scripts. The codebase is
organised in two layers: the interface in `ryos/qtui/` on top, and a
toolkit-free core underneath. Dependencies point one way — **downward** — so
the core knows nothing about Qt and can be unit-tested without a display.

```mermaid
flowchart TD
    main["__main__ · entry point"] --> qtmain

    subgraph ui["qtui/ · Qt interface"]
        qtmain["main.py · start-up (build / run)"]
        shell["shell.py · MainWindow"]
        cards["cards · sections · dragdrop"]
        dialogs["scriptdialog · pipeline · dialogs · smalldialogs"]
        look["stylesheet · appearance · theme_editor · widgets"]
        bridge["jobs.py · JobBridge · running"]
        tray["tray · placement · quickrun · menus"]
        qtmain --- shell
        shell --- cards
        shell --- dialogs
        shell --- look
        shell --- bridge
        shell --- tray
    end

    subgraph core["core · toolkit-free, unit-tested"]
        db["db"]
        interpreter["interpreter"]
        settings["settings · settings_schema"]
        run["runner · jobs · job_controller · jobhost · headless · cli · manage"]
        sched["scheduling · schedule_runner · triggers · trigger_runner"]
        rules["cardmenu · cardstyle · scriptform · pipelinesteps · sections · selection · outputpanel · configio · traypolicy"]
        quickrun["quickrun · quickrun_index · quickrun_actions"]
        misc["search · grouping · dragdrop · screens · marquee · history · themes · themeform · verdict"]
        infra["notifications · updates · logger · startup · single_instance · buildinfo"]
    end

    ui --> core
```

The core holds the **rules** — what a menu offers, what a card shows, what a
form accepts, how a pipeline proceeds — and the Qt code draws them. Most of
these rules were extracted from the original Tk interface (removed in
September 2026; see `docs/archive/qt-migration.md`) so they could be tested
without a display, and that is still where new logic belongs.

## Modules

### The core

| Module | Responsibility | Unit-tested |
| --- | --- | --- |
| `ryos/__main__.py` | Console entry point (`ryos` script → `main`). Loads settings, configures logging, installs the excepthook, takes the single-instance lock, then runs `qtui.main.run()`. Exits with a message if PySide6 cannot be imported. | — |
| `ryos/db.py` | `ScriptDB` — all SQLite: scripts, groups, pipelines, presets, run history, schedules, file triggers, export/import, `PRAGMA user_version` migrations. | yes |
| `ryos/quickrun.py` | Pure Quick Run helpers: path-containment guard, file-index entry shape, suggestion ranking, name resolution, input parsing. | yes |
| `ryos/quickrun_index.py` | The Quick Run file index: in-memory cache, on-disk cache, single-flight background rebuild. UI-free — the caller injects a `schedule` function for the thread hop. | yes |
| `ryos/quickrun_actions.py` | What submitting the Quick Run bar does: `plan_submit` parses and resolves the typed text (run, choose between several matches, or say why not), and `ensure_script` reuses or registers the script — keeping saved parameters unless new ones were typed, and remembering typed ones as a preset exactly once; `needs_refresh` says whether the window must rebuild its list afterwards. | yes |
| `ryos/jobs.py` | `Job` state container, `JobRegistry` (storage + id allocation), `format_elapsed` time label. | yes |
| `ryos/runner.py` | Subprocess execution worker (`run_subprocess`) and output-queue protocol decoding (`decode_output_item` / `OutputAction`). UI-free; talks to the app only via the queue. | yes |
| `ryos/job_controller.py` | `JobController` — launch planning, pipeline sequencing (`run_next_pipeline_step`) and step completion (`handle_step_done`). UI-free; reaches the window only through injected callbacks. See `docs/adr/0001`. | yes |
| `ryos/jobhost.py` | `JobHost` — the registry, the output queue and the controller, and how a run is launched (worker thread, launcher release, schedule and trigger sweeps). Toolkit-free and shared: the window's `qtui/jobs.py` wraps it with a `QTimer` and signals, and the headless runner drives it on its own thread; what differs comes in as `call_later` and the controller's callbacks. | via the smokes and `tests/test_headless.py` |
| `ryos/headless.py` | `HeadlessRunner` — runs with no window, on a `JobHost`: `resolve` finds a script or pipeline by name, `group/name` or `#id` (refusing an ambiguous name); each `Run` keeps its output in a bounded buffer with paging; `wait` pumps on the caller's thread and stops a run past its timeout. No toasts; history marks the run `cli`. The engine behind the CLI (`docs/archive/agent-support.md`). | yes (`tests/test_headless.py`) |
| `ryos/cli.py` | The command line: `ryos list`, `ryos run`, `ryos pipeline` (and `ryos verify <zip>`, which needs no database or settings), with `--json` and exit codes (the script's own; 124 timed out, 125 refused, 130 interrupted). `ryos-cli secret set` reads the value at a hidden prompt (`_ask_hidden`) and refuses without a terminal; a `secret` line it cannot read is refused without repeating it, as argparse would and it can hold the value; a word that only starts with `-h` is refused before argparse sees it, because argparse would answer it with help; anything still waiting after the prompt is thrown away and the value refused, or the rest of a pasted one would reach the shell as commands. `__main__` hands it any command before the window's start-up, so it takes no instance lock, writes no run-at-login entry, imports no Qt and logs to `ryos-cli.log`. After a run it sends `RELOAD` to a running window, which refreshes its cards in place. | yes (`tests/test_cli.py`; `qt_smoke` for `RELOAD`) |
| `ryos/buildinfo.py` | Which download this RYOS is -- `windows` or `portable` (from source) -- read from `ryos/_build_info.py`, which `setup_cxfreeze.py` writes for the length of a build (`RYOS_VARIANT`) and removes after; each frozen variant's build folder. The IDs `windows-ai` and `agent` were dropped with MCP in 2.4 and are never reused. A build also carries the commit it was made from (`git_commit` at build time, '-dirty' for uncommitted changes) and the publisher shown in the exes' Properties (`COMPANY`, `COPYRIGHT`). Shown in `ryos-cli --version` (with the commit) and the bug report; the update banner and `ryos-cli version --check` name this download's zip. The IDs are fixed from 2.3.0 on. `release_key` is the Ed25519 public key a build trusts for its updates (`RELEASE_KEY`, 64 lowercase hex, in the build file); none from source, and no setting, environment variable or flag can add one. `test_updates` is true only in a test build `tests/release_check.py` makes from a copy of a shipped one (`TEST_UPDATES = True` beside the RFC 8032 test key, never the release key; `setup_cxfreeze.py` never writes it), and only there does `test_releases_api` read `RYOS_TEST_RELEASES_API`, an `http://127.0.0.1:<port>` address `updates.fetch_release` uses in place of GitHub; `build_release.py` refuses a frozen zip carrying the mark or lacking the release key. | yes |
| `ryos/manage.py` | What `ryos-cli add`, `edit`, `remove`, `preset` and `secret` do, toolkit-free: the script dialog's own rules (`scriptform.validate`, `name_from_path`, the interpreter detected at run time), plus a name unique in its group and `validate`'s questions turned into refusals unless confirmed (`--yes`). Raises `ManageError`; the CLI turns it into exit 125, asks at the terminal before removing, and tells a running window to rebuild (`REBUILD`). | yes (`tests/test_cli.py`) |
| `ryos/interpreter.py` | Extension→interpreter detection, command building, working-directory selection, RYOS.exe self-relaunch guard. | yes |
| `ryos/settings.py` | App-data paths, defaults, tolerant load/save; the updates folder (`updates_dir`: `%LOCALAPPDATA%\RYOS\updates\<version>\`, `XDG_CACHE_HOME` or `~/.cache` off Windows), read from the environment on each call so tests redirect `LOCALAPPDATA`. | yes |
| `ryos/settings_schema.py` | Declarative description of the settings the Options dialog shows — kind, label, tab, bounds, per-item tidying — plus `coerce()`, which turns a form's raw text into a usable value and never raises. The Options dialog is generated from it. | yes |
| `ryos/notifications.py` | Windows toast (`RYOS_NO_TOASTS=1` blocks it; the smokes and the driver set it) + GitHub update check (`_parse_version`), and what a check's result means (`update_status`). | partial |
| `ryos/updates.py` | This download's update, toolkit-free with the network passed in (`open_url`): `fetch_release` returns the release with its assets (`/releases/latest`, or every non-draft release on the pre-release channel), `pick_asset` this variant's zip (`buildinfo.DOWNLOADS`; none from source), and `download` fetches `SHA256SUMS.txt` and the zip into the updates folder, resuming a cut-off `.part` with `Range` (or restarting), checking the hash and deleting a mismatch, and refusing with words when the zip, the SUMS or its line is missing. `Release.check` keeps the `(tag, url)` shape `notifications.update_status` unpacks (`check_of` gives it for a release or passes a bare check through); `ryos-cli version --check` and `update` use the same `fetch_release`, asking for pre-releases when `offers_release_candidates(settings)` (the Offer release candidates setting) is true. `wants_download` is the window's rule for a background download (a newer release, a Windows download, the `auto_download_update` setting on), and `downloaded` finds an already-staged zip from the local disk only, re-checking its hash, for `version --check`. The window (`qtui/shell.py`) is given `fetch_release` and `download` by `qtui/main.py` and runs the download on a second daemon thread, handing the outcome back through `MainThreadInvoker`. Since 2.4 step 6 `download` first needs the build's release key (`buildinfo.release_key`; none from source or in a build without one, and it then downloads nothing), fetches `SHA256SUMS.txt` and `SHA256SUMS.txt.sig` into memory and checks them (`signature.check`: the build's key, the version bound to the tag and not older than this RYOS) before writing either or fetching the zip, so nothing unsigned is staged; `downloaded` re-checks the staged signature too; `verify_zip` checks a zip downloaded by hand, with the SUMS and `.sig` beside it, for `ryos-cli verify`. | yes (`tests/test_updates.py`, a local HTTP server on 127.0.0.1) |
| `ryos/swap.py` | Applying an update and rolling it back (2.4 step 9), toolkit-free with every file-system and process effect a field of `Effects` (rename, remove, extract, listing, wait for a pid, spawn detached, sleep, save the journal, hold `swap.lock`). `apply_update` checks the zip's names first (`zip_manifest`: no `..`, absolute or drive paths, links, case duplicates, and this variant's programs present), waits for each RYOS pid, streams the zip into `<install>.incoming.part`, checks the tree against the zip's sizes, swaps with two back-to-back renames (old build to `<install>.previous`, retrying for about a minute), checks the install again, writes `previous.json` and starts `<install>\RYOS.exe`; any failure puts the old build back. `roll_back` swaps `.previous` back through `<install>.outgoing` when it still matches `previous.json`. `swap.json` names each step before it is taken, so `recover` finishes or undoes a crash's swap by step and which folders exist, and `settle_at_start` (for the window, wired in step 10) does so without moving the install. The helper never runs from the swapped folders: `stage_helper` extracts the new build's copy into `updates\<version>\helper\`, `stage_rollback_helper` copies the installed one to `rollback-helper\` in that install's journal folder, and `helper_argv` writes the hidden `ryos-cli apply-update` line `cli.py` reads (with `--from-compatible`, which `previous.json` keeps as `compatible_from`). Since step 10 journal, lock and `previous.json` live per install in `journal_dir_for(install)` (`updates\installs\<hash of the real path>\`); `previous_build` says what `.previous` holds and which database layout it reads, and the start-up settle accepts a new build in place only when its files are the zip's. | yes (`tests/test_swap.py` on real temporary folders, a crash injected at every effect call; `tests/test_cli.py::TestApplyUpdate`) |
| `ryos/selfupdate.py` | When and how the swap runs (2.4 step 10), toolkit-free: `decide` is pure and gives one verdict, in this order -- from source (never), nothing to install or roll back, the folder or its parent not writable (`write_problem` makes and removes a probe folder beside the install and a file in it), another program running from the install (`running_from`, Windows' process list, which finds a `ryos-cli.exe` still running), runs going, a schedule due within five minutes, go -- with the words for the window and for `ryos-cli update`, and a warning when a rollback crosses a raised `compatible_from`. `Updater` holds the real effects (`real()`; inert from source); `prepare` stages the helper and returns its command line; `at_start` (called by `__main__` before Qt) waits for a helper still at work, settles, notes the last result once, and carries out an update asked for "the next time RYOS starts" (`at-start.json`). The window (`qtui/shell.py`) only draws it: the Ready, Staging, Waiting and At-next-start banner states and Help -> Roll back. | yes (`tests/test_selfupdate.py`; `tests/test_cli.py::TestUpdate`; `qt_smoke::check_restart_to_update`) |
| `ryos/ed25519.py` | Ed25519 signature checking (RFC 8032 §5.1.7, cofactorless) in pure Python, verify only: `verify(public_key, message, signature)` returns False, never raises, for wrong lengths, non-canonical or off-curve points and S at or above the group order. Pure Python because Windows CNG has no EdDSA and the build must not carry `cryptography`; one check takes a few milliseconds. There is no signing code in RYOS; tests sign with `tests/ed25519_signer.py` and the RFC 8032 test keys. | yes (`tests/test_updates.py::TestEd25519`, the RFC 8032 vectors) |
| `ryos/signature.py` | `SHA256SUMS.txt.sig`, the release signature: four ASCII lines (`RYOS signature 1`, `version V`, `key <hex>`, `signature <hex>`), over `b"RYOS SHA256SUMS.txt signature 1\n" + b"version V\n" + SUMS` as published. `check` refuses, in order and with words, a missing or malformed file, a different key, a signature that does not verify, another version than the tag, and a version older than this RYOS. The trusted key is passed in; the file's `key` line only names a different key. Signing is `tools/sign_release.py` (`new` makes a passphrase-protected key outside the repository; `sign` writes the `.sig` beside `dist/SHA256SUMS.txt` and checks it with `check`), run with `uv run --with cryptography`, in no download. | yes (`tests/test_updates.py::TestReleaseSignature`, `TestSigningTool`) |
| `ryos/logger.py` | Rotating-file logger setup for the `ryos` namespace, plus a global excepthook. | — |
| `ryos/startup.py` | Windows "run at login" registry entry. `RYOS_NO_REGISTRY=1` blocks writes (the smokes set it). | — |
| `ryos/scheduling.py` | Recurring schedules as pure functions over naive local time: `normalize_spec`, `next_occurrence`, `preview`, `resolve_due`, `describe_spec`. Interval / daily / weekly, with a catch-up policy for time the app spent closed. | yes |
| `ryos/schedule_runner.py` | Firing due schedules: `run_due` disables an unusable spec or a missing target, respects the job cap, never stacks a run on one still going, and always advances `next_run_at`. The caller supplies capacity, running and launch callbacks. | yes |
| `ryos/triggers.py` | File triggers as rules, with no disk, clock or thread: which names are ignored, `Watch` (what one trigger knows of its folder: which files are new, which have settled, which one runs or waits under skip and queue-one), and `without_inherited`, which takes `RYOS_TRIGGER_FILE` out of an environment. | yes |
| `ryos/trigger_runner.py` | Firing file triggers: `TriggerRunner.sweep` takes the listings that came back, starts runs through the caller's callbacks, disables a trigger whose target is missing, and has each folder listed on a thread of its own. `list_folder` is the real lister; the clock, the lister and the thread are arguments. | yes |
| `ryos/runoutput.py` | Each run's output on disk (2.4 step 20): `RunOutput` appends one run's text to `<data>/runs/<key>.txt`, opened on the first text, cut in place past twice `MAX_BYTES` and again on close, so a finished file holds the newest 1 MB under a line saying so; its first failure logs one warning and saves no more. `new_key` / `path_for` name the file; `remove` and `sweep` (files no row names after `ORPHAN_DAYS`, then the oldest past `MAX_TOTAL_BYTES`) serve `ScriptDB`, which holds the key in `runs.output_key` (NULL: nothing was saved, as for every run before 2.4). `JobHost` writes it. `Tail` reads a file another process is still writing: only new whole lines, from the start again after a cut, and it tells a missing file from an unreadable one. | yes (`TestRunOutput`, `TestOutputTail`, `TestRunOutputStorage`; `tests/test_headless.py::TestKeptOutput`) |
| `ryos/liveruns.py` | Command-line runs for the window (2.4 step 22, #32): `LiveRecord` is the headless host's one small file per run in `<data>/live/`, locked for as long as its process lives; `LiveRuns.poll` reads the folder and drops a record whose lock is free; `LiveRun` has the names of a `Job` that readers use, with a negative id. Also the row's note and the tray label. | yes (`TestLiveRuns`; `tests/test_headless.py::TestLiveRecord`) |
| `ryos/history.py` | Formatting for the run-history view, and pruning old runs and their saved output at start-up. No storage; `db.list_runs()` supplies the rows, `db.run_failures()` the reason line under a run a failure pattern failed (`run_lines`). | yes |
| `ryos/stats.py` | Run statistics (2.4 step 19): `for_item` reads an item's newest 200 own runs (and a pipeline's failed steps), `compute` gives success rate, usual time, its `trend` and the step that `fails_most`; `facts`, `summary_line` and `as_dict` word them for the History dialog, the detail pane and `history --stats`. | yes (`TestRunStats`) |
| `ryos/estimate.py` | Time left (2.4 step 18): `durations` turns successful rows into seconds, `usual_seconds` is the median of an item's newest 10 successful runs (none before 3), `for_item` reads them from `db.list_runs(statuses=...)`, `time_left` and `describe` word it ("usually 12 min  ·  about 4 min left", "taking longer than usual"). Failed and stopped runs never count. `JobHost` puts the result on `Job.usual_seconds` as the job starts. | yes (`TestTimeLeft`) |
| `ryos/failurepatterns.py` | Failure patterns (2.4 step 16): rules, matching, wording. `compile_rules` turns a script's own regexes (Python `re`, searched, case-sensitive) plus, when ticked, the common set (`error:`, `FAILED`, `Traceback`) into rules, skipping a blank or broken one; `Watch` is one attempt's matcher, fed each line in the runner's reader thread before it is queued or logged, keeping the first `Hit` (rule, ANSI-stripped line clipped to 300 characters, line number); `to_json` / `from_json` store it in `runs.failed_by`; `describe` / `footer_line` are its words. `JobHost._launch` compiles the rules (none for a launcher) and passes them to `run_subprocess(fail_on=...)`, which writes the hit to `job.rule_hits[token]`; `JobController.handle_step_done` records it on the history row and `job.failed_by`. No queue tuple changes shape. | yes (`TestFailurePatterns`, `TestRunnerFailurePatterns`) |
| `ryos/search.py` | Card search: query parsing and match ranking over scripts, pipelines and groups. | yes |
| `ryos/grouping.py` | Group ordering, the last group remembered, and the group-menu decisions: `rename_target` (a clash is refused, since names are unique in the database), and `base_dir_change` / `apply_base_dir_change`. | yes |
| `ryos/dragdrop.py` | Where a dragged card lands — index maths, the legality of a drop, and the database side (`apply_move`, `apply_reorder`). | yes |
| `ryos/screens.py` | Pure monitor geometry: `clamp_to_work_area`, `center_on_rect`, `anchored_position`, the initial window geometry and snap position. Knows nothing about Qt. | yes |
| `ryos/marquee.py` | Scroll arithmetic for the marquee card name — when to scroll, one step, how long to wait. Pure: no widget, no timer. | yes |
| `ryos/cardmenu.py` | The right-click menus on cards and group tabs, as data (`script_menu`, `pipeline_menu`, `group_menu`, each a list of `MenuItem` with an action key), plus delete prompts and the database side of the actions that need no dialog. The window only maps keys to handlers. | yes |
| `ryos/cardstyle.py` | What a card shows: layout metrics by compact × size, the Run/Retry and status-chip rules, badges, the path relative to the group's folder, the last-run time and a pipeline's step summary. Returns palette **keys**, not colours. | yes |
| `ryos/verdict.py` | One shape for "can this proceed, and if not what do I tell the user" — kind, title, message, severity. | yes |
| `ryos/scriptform.py` | The add/edit-script form: load and save, validation (a path that does not exist yet is a *question*, not a refusal), presets, what the card's parameter drop-down offers, file drops. Pure — `path_exists` is passed in. | yes |
| `ryos/themeform.py` | Theme-editor rules: the colour labels, which colour an advanced row shows when nothing is overridden, and the naming check (case-insensitive, since two themes differing only in case collide on disk on Windows). | yes |
| `ryos/pipelineparams.py` | A pipeline's named parameters: the editor's `NAME=default` box read and written, which names are allowed, `resolve` (defaults with a run's values over them; an unknown name is refused), the CLI's `--param`, what an import keeps, and when the window asks. | yes |
| `ryos/pipelinesteps.py` | How a pipeline step reads in the editor (row label, policy marks) and what reordering does; reads step rows defensively by length. | yes |
| `ryos/credentials.py` | Secrets: `WindowsStore` keeps values in Windows Credential Manager under a name for the data folder (`NoStore`, the default everywhere, has none; `real` is passed only by `qtui/main.py` and the CLI opening the real database), `resolve` reads a script's values as a run starts or says what is wrong, and `Masker` replaces them in a run's output. Changing them: `set_secret`, `remove_secret` and `SecretEdits` (a dialog's changes, held until Save). A value is deleted only by `discard_unused`, called once the references are gone, which reads them again and keeps any key a script still uses; `only_used_by` says what a delete may offer, and `no_longer_used` what a Replace import left: only values the store holds, or all of them when it cannot say, so the failure shows when they are deleted. `apply` does removals before new values, so a secret removed and added again gets a key of its own and no longer changes a clone's. | yes (`TestSecretStore`, `TestMasker`, `TestUnusedSecrets`, `TestSecretEdits`) |
| `ryos/stepvalues.py` | Values one step passes to later ones: the `::ryos set NAME=value` line read and refused, and what a script's file sets and uses, for the editor's marks and for the names that are empty when unset. | yes |
| `ryos/outputpanel.py` | Where a line of output goes (its job's tab, the "all" mirror, or nowhere), when the buffer is trimmed, and the panel's wording. | yes |
| `ryos/configio.py` | What Export, Import and Delete All ask and report, including a Delete All prompt counted from the database and the notice of imported secrets that have no value. | yes |
| `ryos/traypolicy.py` | The tray and the window's life: the tooltip (`tray_title`) and menu (`tray_menu`) for a running-job snapshot, and what closing, minimising, starting minimised, quitting and a second launch each do. | yes |
| `ryos/sections.py` | A group's sections (Favorites, Pipelines, Scripts): which records go where, the header and empty-section texts, the All tab's blocks, and a per-group `CollapseState` for the session. | yes |
| `ryos/selection.py` | Select mode's wording and decisions: the bar text, Select / Deselect All, `plan_run` (resolve the job cap once), and the delete prompt. | yes |
| `ryos/basefolder.py` | Whether a script file or working folder lies outside its group's base folder (strings only, no disk), and the wording of the badge tooltips, the detail row and the one-line note put at the top of runs a person started in the window (`notes_for(trigger)`: schedules, start-up and CLI runs never note). | yes |
| `ryos/detail.py` | The maximised layout: when it applies (`use_workspace`), the rail's places (`RAIL`), the pane's tabs (`TABS`) when a run opens Output (`tab_when_run_starts`), the Overview's step cards (`step_cards`) and last-run box (`last_run_lines`), and what the pane says -- the Run/Retry label, the line under the name, and the facts it lists. | yes |
| `ryos/activity.py` | The maximised window's Activity bar: the next scheduled runs (`up_next`), the last runs with a pipeline standing for its steps (`recent`), the day words, the rail's running count and the status bar's summary line. | yes |
| `ryos/bugreport.py` | Help → Report a bug and the status bar's bug button: the new GitHub issue's link, filled in with the versions, theme and layout, plus the log dialog's wording, Open log folder and `log_lines` (which logs RYOS writes, shared with `ryos-cli version`). Nothing is sent; the log is pointed to, not attached. | yes |
| `ryos/suggestion.py` | Help → Suggest a feature and the status bar's lightbulb: the new GitHub issue's link (title "Suggestion: ", label enhancement) and its three questions, with only the RYOS version and download in the footer. Built on `bugreport.new_issue_url`. Nothing is sent, no dialog. | yes |
| `ryos/scheduleform.py` | The schedule dialog's form rules: which fields make up a spec per mode, how a stored schedule loads back, the catch-up labels, preview formatting, and when to offer starting RYOS at login. | yes |
| `ryos/themes.py` | The theme gallery, palette building, custom themes, highlight colours and WCAG `contrast_ratio()` / `ink_on()`, used to keep every colour legible. | yes |
| `ryos/single_instance.py` | Single-instance guard; a second launch asks the running window to restore and exits. `RYOS_ALLOW_MULTIPLE=1` bypasses it. | yes |

### The Qt interface (`ryos/qtui/`)

Nothing but `__main__` imports this package, and it may import any core
module. Real effects (saving settings, toasts, the update check, run-at-login,
the log, quitting) are passed into the window and do nothing by default, so a
test can build windows freely; `main.py` is the one place that passes the
real ones.

| Module | Responsibility |
| --- | --- |
| `main.py` | Start-up: `build()` does everything short of the event loop (themes, database, window, job bridge, tray, placement, update check) and returns `(app, window)`; `run()` adds the loop. |
| `shell.py` | `MainWindow`: tabs, sections, search, select mode, menus, the output panel, placement, the tray and close rules. |
| `menuactions.py` | `MenuActions`: what the card and group-tab menu entries, copy and paste, import, export, Delete All and Delete selected do. `MainWindow` keeps one-line methods of the same names, because signals and the smokes call them; the `ask_*` prompts and the copied item (`_copied`) stay on the window and are read at call time, so a test can replace them. Copy holds only the id, so Paste copies the item as it is then and says so if it was deleted. A favourite moves among the favourites shown with it, although scripts have one stored order. Run with parameters goes through the row, so its chosen preset is the starting point. Delete selected removes pipelines before scripts, since removing a script also drops its steps from them. A blank clone-group name is a cleared box and warns nothing. Every delete, the script dialog's too, goes through `secrets_to_delete`: `ask_delete` (one box with a ticked check box) when secrets would be left unused, `ask_yes_no` otherwise. The scripts go first and the values after, so a failure leaves an unused value, never a script without its secret. |
| `cards.py`, `sections.py`, `dragdrop.py` | Script and pipeline cards (rows of one panel per section; compact rows are a launcher list), a group's collapsible sections, and drag-and-drop between them and onto tabs. |
| `detail.py`, `rail.py` | The maximised layout: the rail of places down the left edge, and the detail pane -- the chosen item's name and actions over its tabs: Overview (presets as pills that also run, steps as cards, facts, the last run), Output (the output panel, lent while maximised) and History. Its buttons press the chosen row's own, so the two cannot drift. |
| `activity.py` | The Activity bar: the window's running list (lent while maximised, with its Stop buttons), Up next and Recent; each line shows its item in the detail pane. |
| `scriptdialog.py`, `pipeline.py`, `dialogs.py`, `smalldialogs.py` | The script dialog (a secret's value goes from `SecretDialog`'s box straight into `SecretEdits`, never into `ScriptForm`, whose text can be printed; both forget it when they close), the pipeline editor, the Options dialog (generated from `settings_schema`), and the small ones: new group, base folder, parameters, schedule, run history, close-to-tray. |
| `jobs.py`, `running.py` | `JobBridge` runs jobs through `JobController` and drains the output queue on a `QTimer`; `RunningSection` lists what is running, with Stop. |
| `icons.py` | The one icon set: line icons on a 24-unit grid, drawn from SVG and tinted by colour role from the palette; `IconButton` / `IconLabel` re-tint on a theme change. No font glyph or emoji is used as an icon -- `check_one_icon_set` in `tests/qt_smoke.py` enforces it. |
| `stylesheet.py` | Turns a palette into one Qt stylesheet. Pure — no Qt import — so it is unit-tested in the main suite, including that every text colour it draws is legible in every shipped theme. |
| `appearance.py`, `theme_editor.py` | The Appearance dialog and the custom-theme editor. |
| `quickrun.py`, `menus.py`, `tray.py`, `placement.py`, `widgets.py` | The Quick Run bar, menus from `cardmenu` data, the tray icon, monitor work areas from `QScreen`, and small shared widgets (the marquee label, the elided label). |

## Threading and the output queue

Scripts must never block the UI, so execution happens off the main thread:

1. The user clicks **Run**. `JobBridge` asks `JobController` to plan the launch
   (job cap, missing file, interpreter), allocates a `Job` via `JobRegistry`,
   and starts a `threading.Thread` running `runner.run_subprocess(...)`.
2. The worker thread launches the process with `subprocess.Popen`, then reads
   its combined stdout/stderr line by line, pushing each line onto a shared
   `queue.Queue` as a small tuple.
3. A `QTimer` on the UI thread (every 80 ms) calls `JobController.pump()`,
   which drains pending items, turns each into an `OutputAction` via
   `runner.decode_output_item()`, and emits it to the window — **the worker
   never touches a widget**. The window's drain is budgeted (`PUMP_BUDGET`,
   50 ms: it stops between items and leaves the rest for the next tick) and
   coalesced (consecutive whole lines for the same tab, tag and step go over
   as one text), so a step printing faster than a tab can draw no longer
   holds the event loop until it goes quiet (issue #29a). The headless
   runner pumps with no budget and drains everything.

The queue protocol (defined in `runner.py`) is a tuple keyed by its first
element:

| Item | Meaning |
| --- | --- |
| `("stdout", job_id, line)` | A line of normal output. |
| `("error_line", job_id, line)` | A line one of the script's failure patterns matched (highlighted; kept under Errors only). |
| `("warning_line", job_id, line)` | A common-set warning line (`warning:`, `Warning:`, `WARNING`), only with the common set ticked; never fails a run. |
| `("stderr", job_id, line)` | A line shown in red (e.g. launch-failure detail). |
| `("done", job_id, script_id, "error", message)` | Launch failed — no process was created. |
| `("done_tag", job_id, script_id, status, tag, footer)` | Process finished; `status` is `ok`/`error`, footer carries the exit code. |

A job can have several steps running at once, so handles live in
`Job.processes` (`step_token -> Popen`). `Stop` clears the remaining queue and
walks `job.active_processes()`, calling `terminate_tree` on each live handle, so what a step
started ends with it.
`Job.current_process` remains for the single-step path only.

## Export file versions

`ScriptDB.export_to_file` writes a `version` number. Every field added after v1
is defaulted on read, so older files still import.

| Version | Added |
| --- | --- |
| 4 | Per-script flags (`temp_param`, `detached`, `is_favorite`, `label_color`); per-step `params_override` and `trigger_mode`. |
| 5 | `env_vars`, `work_dir`. |
| 6 | Per-step failure policy (`on_failure`, `retries`, `run_when`). |
| 7 | Per-script `failure_patterns` (list, in order) and `fail_on_common` (0/1). |
| 8 | Per-pipeline `params` (list of `name` and `default`, in order). |
| 9 | Per-script `secrets` (list of names; never a value or a key). A Replace gives a script its old keys back by group, path and name; scripts alike in all three get theirs back only when the file has as many of them as the database and they all held the same ones: otherwise each gets fresh keys, so none is handed another's secret. |

## Data flow: running a script

```text
Run click (card) → MainWindow.run_script_card()
   → JobBridge.run_script() → JobController.plan_script()
        interpreter.resolve_interpreter() + build_command()
   → JobRegistry.new_id() / Job(...)
   → Thread(target=runner.run_subprocess, args=(queue, job, spec, …))
        worker: Popen → stream lines → queue.put(...)
   → QTimer → JobController.pump()
        runner.decode_output_item() → output tab / handle_step_done()
   → on completion: db.mark_run_status(), run history, toast,
     the cards' Run buttons and status chips updated in place
```

Pipelines reuse the same machinery, with `JobController` owning the sequencing.
A pipeline `Job` carries a `pipeline_queue` of remaining steps;
`run_next_pipeline_step` launches the head, and `handle_step_done` settles a
step and decides what happens next. Four things make that more than a loop:

- **Concurrent groups.** Steps marked "run with previous" start together and are
  tracked in `job.group_pending` by token; the group settles when the set empties.
- **Failure policy.** Each step carries `on_failure` (stop or continue) and a
  retry count. Two separate flags distinguish *something failed*
  (`pipeline_failed`) from *the run is winding down* (`pipeline_stopping`), so a
  cleanup step can still run after a failure.
- **Conditional steps.** A step's `run_when` (`always` / `on_success` /
  `on_failure`) is evaluated **lazily, at the head of the queue** — not up front.
  Evaluating the whole queue in advance would drop an `on_failure` cleanup step
  before the failure it exists to handle.
- **Launcher steps.** A step whose script is marked `detached` opens something
  and keeps running. `release_launcher_step` settles it through the normal
  completion path and *then* records the token in `job.released_steps`; the
  order matters, and a late real completion for a released token is ignored.

Whatever path is taken, the queue is settled before asking "is there more?" —
skipping every remaining step must still reach a terminal state, or the job
hangs in Running forever.

## Where data lives

`settings.py` resolves a per-user data directory and creates it on import:

- Windows: `%APPDATA%\RYOS`
- Other OSes: `~/.local/share/RYOS`

| File / dir | Contents |
| --- | --- |
| `scripts.db` | SQLite: scripts, groups, pipelines, pipeline steps, pipeline parameters (`pipeline_params`), which secrets a script refers to (`script_secrets`: a name and an opaque key, never a value), param presets, run history (`runs`), schedules, file triggers (`triggers`). |
| `settings.json` | All app settings (tolerant load — corrupt/missing falls back to defaults). |
| `logs/ryos.log` | Rotating log (1 MiB × 3 backups). |
| `logs/ryos-cli.log` | The same, written by the command line. |
| `runs/` | Each run's output, one text file per run (newest 1 MB each, 1 GB in all), removed with its history rows. |
| `qr_index/` | Cached Quick Run file indexes per base directory. |
| `themes/` | Custom themes, one JSON file each. |

On first run after an upgrade, `settings.py` migrates a legacy `scripts.db` /
`settings.json` sitting next to the exe into this directory.

## Key design choices

The core modules import no UI toolkit. That is what makes the unit suite
possible without a display: `tests/test_ryos.py` exercises the core directly,
without Qt installed.

- **Interpreter detection** is a single extension→command map in
  `detect_interpreter()`; users override it with a custom-interpreter field,
  resolved by `resolve_interpreter()`. A `.ps1` runs with
  `-ExecutionPolicy Bypass` for that one process, since Windows' default policy
  refuses every script.
- **Parameter parsing** uses `shlex.split(params, posix=(os.name != "nt"))` so
  Windows backslash paths survive.
- **Frozen-build guard**: when packaged, `sys.executable` is `RYOS.exe`; running
  a `.py` would relaunch the app, so `_find_python()` / `resolve_interpreter()`
  fall back to a real Python on `PATH`.
- **Schema migrations**: `_ensure_baseline()` brings any old database up to the
  v1 schema and is **frozen** — it is not where new schema goes. Numbered
  entries in `_MIGRATIONS` run once each, gated by SQLite's `PRAGMA
  user_version`, and each re-checks `PRAGMA table_info` so it is safe to run
  twice. The schema is at v15; `SCHEMA_VERSION` is derived from the migration
  keys rather than written down separately.
- **Widening an accessor row is a breaking change**: `db.get()` and
  `list_pipeline_steps()` are unpacked positionally in the UI, and appending a
  column has broken those call sites three separate times — twice in shipped
  builds. Call sites slice to a fixed width (`rec[:7]`, `row[:8]`), and
  `TestRowWidthsArePinned` pins the widths so the next widening fails a test
  rather than a user's window.

## Running and testing

```bash
uv run ryos                                              # launch the app
uv run --no-project --with pytest pytest -q              # the unit suite (no display, no Qt)
uv run --no-project --with PySide6 python tests/qt_smoke.py   # real Qt widgets, feature by feature
uv run python tests/session_smoke.py                     # a whole working session
uvx ruff check .                                         # lint
uvx --with "PySide6>=6.7,<7" mypy --platform linux      # types (scope in pyproject)
```

`tests/qt_smoke.py` builds real widgets and checks each feature, including what
is painted (pixel checks for ticks, gaps and contrast). `tests/session_smoke.py`
drives one realistic session through the real start-up. `tests/launch_smoke.py`
starts the real entry point, from source or the exe, and
`tests/real_data_smoke.py` opens a copy of the user's own data. All of them run
on a throwaway data folder and, with `--visible`, keep their windows on a
second screen. `tests/release_check.py`, the release gate, runs the built
downloads in `dist/` through them and through the CLI and the fixture-database
upgrades (`tests/fixtures/db/`). `CLAUDE.md` lists them with
their options.

One CI trap worth knowing: `--no-project` still resolves against a local
`.venv`, so a dependency present locally can be absent on CI and the documented
command will not reproduce the failure.

CI (`.github/workflows/ci.yml`) runs ruff and the unit suite on Ubuntu and
Windows with Python 3.14, mypy, the Qt, launch and session smokes
offscreen on Ubuntu, and the Qt smoke offscreen on Windows. `ruff` and `mypy`
are pinned to a version there; raise the pin by hand. Dependabot
(`.github/dependabot.yml`) proposes action updates. The Frozen builds workflow (`.github/workflows/frozen.yml`,
nightly and on demand) builds the two zips on `windows-latest` and runs
`release_check.py --ci`, which skips only the release-key half of `signature`
and never writes the pass stamp, so it is never the release gate.
See `docs/CONTRIBUTING.md` for the development workflow.
