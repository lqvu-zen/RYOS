# RYOS module reference

Reference for the public surface of RYOS's core (UI-independent) modules — the
parts that are imported, reused, and unit-tested. The Qt interface in
`ryos/qtui/` is summarised at the end; for its internals read the source
alongside `docs/ARCHITECTURE.md`.

Names prefixed with `_` are internal helpers, included only where they're part
of understanding a module's behaviour.

---

## `ryos.db` — `ScriptDB`

SQLite wrapper for scripts, groups, pipelines, parameter presets, run history
and schedules. All methods open a short-lived connection that commits on
success and rolls back on error.

```python
ScriptDB(db_path: Path = DB_PATH, runs_dir: Path | None = None)
```

Opens (creating if needed) the database at `db_path` and runs schema setup:
`_ensure_baseline()` creates/upgrades to the v1 schema, then `_MIGRATIONS` apply
any later versions once each, gated by `PRAGMA user_version`. Pass a temp path
in tests.

`_ensure_baseline()` is **frozen** — new schema goes in `_MIGRATIONS`, keyed by
the version it upgrades to, and each migration re-checks `PRAGMA table_info` so
it is safe to run twice. `SCHEMA_VERSION` is derived from the migration keys
(`max(_BASELINE_VERSION, *_MIGRATIONS)`), currently **7**.

> **Rows are sliced, not unpacked.** `get()` and `list_pipeline_steps()` have
> each grown columns several times, and a fixed-arity unpack at a call site
> broke in a shipped build each time. Read them as `rec[:7]` / `row[:8]`.
> `TestRowWidthsArePinned` in `tests/test_ryos.py` pins the widths as a
> tripwire.

Module-level constants:

| Group | Values |
| --- | --- |
| Schema | `SCHEMA_VERSION`, `_BASELINE_VERSION`, `_MIGRATIONS` |
| Step trigger | `TRIGGER_AFTER`, `TRIGGER_WITH` |
| Step failure policy | `FAIL_STOP`, `FAIL_CONTINUE` |
| Step condition | `WHEN_ALWAYS`, `WHEN_ON_SUCCESS`, `WHEN_ON_FAILURE` |
| Run kind | `RUN_SCRIPT`, `RUN_STEP`, `RUN_PIPELINE` |
| Trigger source | `SOURCE_MANUAL`, `SOURCE_PIPELINE`, `SOURCE_SCHEDULE`, `SOURCE_STARTUP` |

### Scripts

| Method | Returns | Notes |
| --- | --- | --- |
| `add(name, path, params, interpreter, group_name="", temp_param=0, detached=0, env_vars=None, work_dir="")` | `int` (new id) | Appends at the end of the order. |
| `update(script_id, name, path, params, interpreter, group_name="", temp_param=None, detached=None, env_vars=None, work_dir=None)` | — | Any `None` leaves that field untouched. |
| `delete(script_id)` | — | Also deletes the script's pipeline steps, presets, schedule and file trigger; its run history stays. |
| `delete_many(ids: list[int])` | — | As `delete`, for each. |
| `delete_all()` | — | Removes every script, as `delete` does; the pipelines stay, with no steps. |
| `pipelines_using(script_ids)` | list of names | Pipelines with a step running any of these scripts — what a delete prompt names. |
| `get(script_id)` | 9-tuple or `None` | `(id, name, path, params, interpreter, group_name, temp_param, env_vars, work_dir)`. Slice it. |
| `list_all()` | list of 12-tuples | `(id, name, path, params, interpreter, created_at, last_run_at, last_run_status, group_name, temp_param, is_favorite, label_color)`, ordered by group then `order_index`. |
| `is_detached(script_id)` | `bool` | True for a launcher script — started and released, not waited on. |
| `mark_run(script_id)` | — | Stamps `last_run_at`, clears status (run started). |
| `mark_run_status(script_id, status)` | — | Records `"ok"` / `"error"` after completion. |
| `set_favorite_script(script_id, fav)` | — | |
| `set_favorite_pipeline(pipeline_id, fav)` | — | |
| `set_script_color(script_id, color)` | — | Card-label highlight key (see `ui.theme.HIGHLIGHT_SEEDS`); `None` clears it. |
| `set_pipeline_color(pipeline_id, color)` | — | As above, for a pipeline card. |

### Ordering and moving

| Method | Returns | Notes |
| --- | --- | --- |
| `swap_order(id_a, id_b)` | — | Swap two scripts' `order_index`. |
| `move_to_top(script_id)` | — | |
| `reorder_script(script_id, group_name, before_id)` | — | Insert before `before_id`; `None` = append. |
| `move_to_group(script_id, new_group)` | — | |

### Groups

| Method | Returns | Notes |
| --- | --- | --- |
| `create_group(name, base_dir="")` | — | |
| `list_groups()` | `list[str]` | Names in sort order. |
| `list_groups_with_meta()` | `list[tuple[str, str]]` | `(name, base_dir)`. |
| `script_work_dirs()` | `dict[int, str]` | script id to working folder, only for scripts that set one. |
| `get_group_base_dir(name)` | `str` | `""` if unset. |
| `set_group_base_dir(name, new_dir)` | `tuple[int, list[str]]` | `(remapped_count, untouched_paths)` — rewrites script paths and working folders that lived under the old base dir; `remapped_count` counts each one, `untouched_paths` lists only script paths. |
| `rename_group(old, new)` | — | |
| `reorder_groups(names)` | — | Persists tab order. |
| `delete_group(name)` | — | |
| `clone_group(source, new_name)` | `tuple[int, int]` | `(scripts_copied, pipelines_copied)`. A clone differs from its source in name, id and group only — `detached`, `label_color`, `is_favorite`, presets, step overrides, pipeline parameters and secret references (the same keys, so the same secrets) all come along. Run history is the deliberate exception: the copy has not run yet. |
| `group_match_counts(query)` | `list[tuple[str, int]]` | `(group_name, matches)` for the search bar; ungrouped bucket last, blank query → `[]`. `%` and `_` are escaped to literals. |
| `groups_with_match(query)` | `list[str]` | The names from `group_match_counts`, same order. |

### Pipelines and steps

| Method | Returns | Notes |
| --- | --- | --- |
| `create_pipeline(name, group_name)` | `int` (new id) | |
| `clone_pipeline(pipeline_id)` | `int` (new id) | Copies the steps and everything that defines them — including each step’s `params_override` and the pipeline's parameters. Names it `"… (copy)"`. Raises `ValueError` if not found. |
| `copy_pipeline_to_group(pipeline_id, group_name, script_map, name)` | `int` (new id) | Copy / Paste into another group: a copy named `name` in `group_name`, each step pointed at `script_map[old script id]` (unmapped scripts kept). Every step field comes along, and the parameters, star and highlight, as in `clone_pipeline`. Raises `ValueError` if not found. |
| `pipeline_identity(pipeline_id)` | `(name, group_name)` or `None` | |
| `rename_pipeline(pipeline_id, name)` | — | |
| `delete_pipeline(pipeline_id)` | — | Also deletes its steps, its parameters, its schedule and its file trigger. |
| `pipeline_params(pipeline_id)` | list of `(name, default)` | The pipeline's parameters, in order. |
| `set_pipeline_params(pipeline_id, params)` | — | Replaces the pipeline's parameters, in one transaction. `params` = `[(name, default), …]`. |
| `list_pipelines(group_name)` | list of `(id, name, is_favorite, label_color)` | |
| `list_pipeline_steps(pipeline_id)` | list of **14-tuples** | `(step_id, script_id, name, path, params, interpreter, params_override, trigger_mode, env_vars, work_dir, on_failure, retries, run_when, detached)`. `env_vars`, `work_dir` and `detached` come from the **script**, not the step. Slice it (`row[:8]`). |
| `add_pipeline_step(pipeline_id, script_id)` | `int` (step id) | |
| `remove_pipeline_step(step_id)` | — | |
| `reorder_pipeline_steps(pipeline_id, ordered_step_ids)` | — | |
| `update_pipeline_step_params(step_id, params_override)` | — | `None` = use the script's own params. |
| `set_step_trigger_mode(step_id, mode)` | — | `TRIGGER_AFTER` (sequential) or `TRIGGER_WITH` (runs alongside the previous step). |
| `set_step_policy(step_id, *, on_failure=None, retries=None, run_when=None)` | — | Sets any subset; `None` leaves a field alone. Values are **clamped** to the known constants rather than trusted — these columns are `NOT NULL` and drive branching in `handle_step_done`. |
| `reorder_pipeline(pipeline_id, group_name, before_id)` | — | |
| `move_pipeline_to_group(pipeline_id, new_group)` | — | |

### Run history

Added in schema v5. Pipelines have no `last_run_status` column of their own —
a pipeline's outcome exists only here.

| Method | Returns | Notes |
| --- | --- | --- |
| `record_run(kind, *, name, started_at, finished_at=None, script_id=None, pipeline_id=None, status=None, exit_code=None, step_index=None, trigger_source=SOURCE_MANUAL, failed_by=None, output_key=None)` | `int` (row id) | `kind` is one of `RUN_SCRIPT` / `RUN_STEP` / `RUN_PIPELINE`. Timestamps accept a `datetime` or an ISO string, and are stored at millisecond resolution so a sub-second run doesn't read as `0.0s`. `failed_by` (a dict: rule, common, line, line_no) is stored as JSON in `runs.failed_by` when a failure pattern failed the run. |
| `run_failures(run_ids)` | `dict[int, dict]` | Why a failure pattern failed each of those runs, for the ones that have a reason; `list_runs` rows stay 11 wide. |
| `run_outputs(run_ids)` | `dict[int, str]` | The key each of those runs' output was saved under, for the ones that have one; `list_runs` rows stay 11 wide. |
| `list_runs(*, script_id=None, pipeline_id=None, kinds=None, limit=50)` | list of 11-tuples | Most recent first: `(id, script_id, pipeline_id, kind, name, started_at, finished_at, status, exit_code, step_index, trigger_source)`. Neither id given → whole history. |
| `last_pipeline_status()` | `dict` | `{pipeline_id: status}` from each pipeline's most recent run — one query per card refresh, not one per card. |
| `prune_runs(days)` | `int` (rows removed) | `days <= 0` **disables** pruning rather than deleting everything. |
| `clear_runs(*, script_id=None, pipeline_id=None)` | `int` (rows removed) | Neither given → clears all history. |
| `sweep_outputs()` | `int` (files removed) | Start-up tidy of `runs_dir`: files no row names after 7 days, then the oldest past 1 GB. 0 without a `runs_dir`. |

### Schedules

Added in schema v6. An item carries at most one schedule. All times are naive
local time; the scheduling maths itself lives in `ryos.scheduling`.

| Method | Returns | Notes |
| --- | --- | --- |
| `add_schedule(kind, *, script_id=None, pipeline_id=None, spec_type, spec, catch_up="once", enabled=False, next_run_at=None)` | `int` (new id) | |
| `update_schedule(schedule_id, *, spec_type, spec, catch_up, enabled, next_run_at=None)` | — | |
| `delete_schedule(schedule_id)` | — | |
| `get_schedule(*, script_id=None, pipeline_id=None)` | tuple or `None` | The one schedule for that item. |
| `list_schedules(*, script_id=None, pipeline_id=None, enabled_only=False)` | list of 11-tuples | `(id, kind, script_id, pipeline_id, spec_type, spec, enabled, catch_up, next_run_at, last_run_at, created_at)`. |
| `due_schedules(now)` | list of 11-tuples | Enabled schedules whose `next_run_at` has passed **or is NULL** — a schedule enabled without one would otherwise sit inert forever. |
| `mark_schedule_fired(schedule_id, next_run_at, last_run_at=None)` | — | |
| `set_schedule_enabled(schedule_id, enabled)` | — | |
| `scheduled_ids()` | `tuple[set, set]` | `(script_ids, pipeline_ids)` carrying an enabled schedule — one query for the whole card list. |

### Triggers

Added in schema v15. An item carries at most one file trigger. The rules are in
`ryos.triggers`; `trigger_runner.TriggerRunner.sweep` lists the folders and
starts the runs.

| Method | Returns | Notes |
| --- | --- | --- |
| `add_trigger(kind, *, script_id=None, pipeline_id=None, folder, rule="skip", enabled=False)` | `int` (new id) | `kind` is `"script"` or `"pipeline"`; `rule` is `"skip"` or `"queue"`, and anything else acts as `"skip"`. |
| `update_trigger(trigger_id, *, folder, rule, enabled)` | — | |
| `delete_trigger(trigger_id)` | — | |
| `get_trigger(*, script_id=None, pipeline_id=None)` | tuple or `None` | The one trigger for that item. |
| `list_triggers(*, script_id=None, pipeline_id=None, enabled_only=False)` | list of 8-tuples | `(id, kind, script_id, pipeline_id, folder, rule, enabled, created_at)`. |
| `set_trigger_enabled(trigger_id, enabled)` | — | |

### Parameter presets

| Method | Returns | Notes |
| --- | --- | --- |
| `list_param_presets(script_id)` | list of `(id, label, params)` | |
| `replace_param_presets(script_id, presets)` | — | `presets = [(label, params), …]`; replaces all. |
| `failure_rules(script_id)` | `(list[str], bool)` | The script's own failure patterns in order, and whether the common set (`error:`, `FAILED`, `Traceback`) is ticked. `([], False)` by default. |
| `set_failure_rules(script_id, patterns, use_common)` | — | Replaces the script's failure patterns and its common-set tick, in one transaction. |
| `script_secrets(script_id)` | `dict[str, str]` | The secrets the script refers to: variable name to an opaque key in the store (`ryos/credentials.py`). Never a value. |
| `set_script_secret(script_id, name, key)` | — | Points `name` at `key`, replacing the name in whatever case it was written. |
| `remove_script_secret(script_id, name)` | — | Forgets one reference, in any case. The stored value stays: `credentials.remove_secret` also deletes it when nothing else uses it. |
| `secret_references()` | `list[tuple[int, str, str, str]]` | Every reference: `(script_id, script_name, secret_name, key)`. Who shares a secret, and what a delete leaves unused, is worked out from it in `ryos/credentials.py`. |

### Export / import

| Method | Returns | Notes |
| --- | --- | --- |
| `export_to_file(path, group_name=None)` | — | JSON of groups/scripts/pipelines/presets; one group or all. Payload version **9**, which added the names of each script's secrets (never a value or a key). |
| `import_from_file(path, replace=False)` | `tuple[int, int]` | `(scripts_imported, pipelines_imported)`. `replace=True` overwrites matching groups; merge skips duplicate paths. A file without pipeline parameters imports with none; unusable ones are dropped. So with secret names: each becomes a reference with no value yet, except that `replace=True` keeps the key of a script with the same group, path and name, when the file has as many such scripts as the database and those all held the same secrets. |

---

## `ryos.interpreter`

Maps file extensions to interpreters and builds subprocess command lists. No UI,
fully tested.

```python
detect_interpreter(path: str) -> str
```
Returns the interpreter command for `path`'s extension (`.py` → a real Python,
`.js` → `node`, `.sh` → `bash`, `.bat`/`.cmd`/`.exe` → `""` run directly, …),
falling back to `"cmd"` for unknown types.

```python
resolve_interpreter(path: str, stored: str) -> str
```
The effective interpreter for a script: uses `stored` when non-empty, else
auto-detects. Also re-detects when `stored` resolves to `RYOS.exe` itself
(a stale entry from a frozen build).

```python
build_command(path: str, params: str, interpreter: str) -> list[str]
```
Assembles the argv list: `shlex`-split interpreter + script path + `shlex`-split
params, using platform-appropriate quoting (`posix=(os.name != "nt")`).

```python
working_dir_for(cmd: list[str]) -> str
```
The directory a command should run in — the parent of the first argument that
names an existing file (i.e. the script), even when interpreter-prefixed.

Internal: `_find_python()` (frozen-build-safe Python lookup),
`_script_tag(path)` (badge label + colour).

---

## `ryos.runner`

Subprocess worker and output-queue protocol. UI-free; the only channel back to
the app is the queue.

```python
run_subprocess(output_queue, job, cmd, name, script_id, log_output=False)
```
Runs on a worker thread. Launches `cmd` (combined stdout/stderr, line-buffered,
no console window on Windows), sets `job.current_process` so the UI can stop it,
streams each line onto `output_queue`, and posts a completion item. Never
raises — launch failures are reported as a `("done", …, "error", …)` queue item.

```python
@dataclass
class OutputAction:
    text: str | None   # text to append (None = nothing)
    tag: str | None    # "info" / "stderr" / "ok" / None (stdout)
    status: str | None # last_run_status to record, or None
    sid: int | None    # script id on completion, else None
    step_done: bool    # whether this item completes a run step

decode_output_item(item: tuple) -> OutputAction
```
Translates one queue item into a flat `OutputAction` so the UI drain loop is a
straight mapping to widget calls. See `docs/ARCHITECTURE.md` for the queue
protocol.

---

## `ryos.jobs`

Job bookkeeping — no toolkit, no threads.

```python
class Job:
    Job(job_id, kind, script_id, pipeline_id, name, tab_key, group,
        pipeline_name="", pipeline_queue=None, pipeline_total=0)
```
A pipeline job also holds what its steps pass on: `step_set` (step token to the
values of the current attempt), `step_values` (committed), `unset_names` (names
set by the files of steps already passed), and `group_values` and `group_blanks`
(what the running group was started with).

State for one running script or pipeline: identity, start time, the live
`current_process`, a `stopped` flag, pipeline progress fields
(`pipeline_queue`, `pipeline_step_idx`, `pipeline_total`). The window keeps
its own widgets for a job (`qtui/running.py`).

```python
class JobRegistry:
    new_id() -> int          # next monotonic id (never reused)
    add(job) / remove(job_id) / get(job_id) -> Job | None
    all() -> list[Job]       # snapshot, safe to iterate while mutating
    in_group(group) -> list[Job]
    # also supports len() and bool()
```

```python
format_elapsed(start_time: datetime, now: datetime) -> str
```
The running-row label, e.g. `"14:03:09  ·  1m 05s"` (`"… · 5s"` under a minute).

---

## `ryos.quickrun`

Pure helpers behind the Quick Run bar. An index entry is the tuple
`(rel_str, name_lower, stem_lower, rel_lower)` produced by `build_entry()`.

| Function | Returns | Purpose |
| --- | --- | --- |
| `build_entry(rel_str, filename)` | `Entry` | One index entry, comparison fields pre-lowercased. |
| `should_index(filename, allowed_exts)` | `bool` | Whether a file belongs in the index; empty `allowed_exts` = index everything. |
| `serialize_index(entries)` | `list[str]` | Reduce to relative paths for on-disk caching. |
| `deserialize_index(rels)` | `list[Entry]` | Rebuild entries from cached paths. |
| `rank_suggestions(index, query, max_n)` | `list[str]` | Up to `max_n` matches, best first (5 ranked tiers from exact-stem to path-contains). |
| `resolve(base_dir, query)` | `tuple[str\|None, list[str], str]` | `(abs_path, [], "")` one match · `(None, [rels], "")` ambiguous · `(None, [], error)` none/traversal. Guards against escaping `base_dir`. |
| `parse_input(raw)` | `tuple[str, str, bool]` | `(query, params, params_were_given)` — splits a Quick Run entry. |
| `display_relpath(abs_path, base_dir)` | `str` | Path relative to `base_dir`, else the bare filename. |

---

## `ryos.quickrun_index`

State around the Quick Run index. `quickrun.py` decides *what* to index and how
to rank; this module owns the caches and the background rebuild. UI-free: the
caller injects `schedule` (a function that runs its argument on the UI thread)
and an optional `on_ready` callback.

| Name | Returns | Purpose |
| --- | --- | --- |
| `index_path(base_dir)` | `Path` | Where that directory's on-disk cache lives. |
| `load_disk_index(base_dir, ttl)` | `tuple[float, list] \| None` | Cached entries, or None if absent, stale, or written by an older `INDEX_VERSION`. |
| `save_disk_index(base_dir, wall_ts, paths)` | — | Atomic write, so a concurrent read never sees a partial file. |
| `scan(base_dir, allowed_exts, max_files)` | `tuple[list, bool]` | `(entries, capped)`. Uses `os.walk` rather than `rglob` so skipped directories are pruned in place. |
| `QuickRunIndex.get(base_dir, *, ttl, allowed_exts, max_files)` | `list \| None` | Entries now, or None while the first build runs. Stale entries are returned immediately and refreshed in the background. |
| `QuickRunIndex.suggestions(base_dir, query, *, max_n, …)` | `list` | Ranked matches, or `[]` while indexing. |
| `QuickRunIndex.build_async(base_dir, …)` | — | Starts a background build, **single-flight** — without it every keystroke during a slow scan would spawn its own full-tree walk. |
| `QuickRunIndex.cached(base_dir)` | `list \| None` | What is in memory, without triggering a build. |
| `QuickRunIndex.is_indexing(base_dir)` / `.clear()` | | |

Constants: `INDEX_VERSION` (bump to invalidate on-disk caches), `SKIP_DIRS`
(shared with `quickrun.resolve()` so the two cannot disagree).

---

## `ryos.settings`

Resolves the per-user data directory and creates it on import.

- **Paths** (module constants): `DATA_DIR`, `DB_PATH`, `LOG_DIR`, `LOG_PATH`,
  `CLI_LOG_PATH`, `QR_INDEX_DIR`. On Windows these live under `%APPDATA%\RYOS`; otherwise
  `~/.local/share/RYOS`.
- `_SETTINGS_DEFAULTS: dict` — every setting and its default (window geometry,
  output limits, Quick Run tuning, logging, theme, `max_parallel_jobs`, …).
- `_load_settings() -> dict` — merges stored `settings.json` over the defaults;
  tolerant of a missing or corrupt file (logs a warning, returns defaults).
- `_save_settings(settings: dict)` — writes pretty-printed JSON; swallows and
  logs write errors.

On import the module also migrates a legacy `scripts.db` / `settings.json`
located next to the executable into the data directory.

---

## `ryos.logger`

| Function | Purpose |
| --- | --- |
| `setup_logging(enabled, level)` | Configure the `ryos` logger; idempotent. Adds a 1 MiB × 3 rotating file handler, or a `NullHandler` when disabled. |
| `get_logger(name)` | Child logger `ryos.<name>`. |
| `log_exception(logger, msg, exc_info=True)` | Error log with traceback. |
| `install_excepthook()` | Route uncaught exceptions through the logger, preserving the prior hook. |

---

## `ryos.notifications`

| Function | Purpose |
| --- | --- |
| `_show_notification(title, body)` | Fire-and-forget Windows 10/11 toast via PowerShell; no-op off Windows. |
| `_parse_version(tag)` | Parse a `vX.Y.Z` tag into a comparable tuple. |

---

## `ryos.startup`

Windows "run at login" registry entry under
`HKCU\…\CurrentVersion\Run` (value name `RYOS`). No-ops off Windows.

| Function | Purpose |
| --- | --- |
| `_startup_command()` | The command Windows should run at login (frozen exe, or `uv run` / `pythonw -m ryos` from source). |
| `_startup_enabled()` | Whether the registry value exists. |
| `_set_startup(enable)` | Add or remove the value. |

---

## `ryos.job_controller`

Owns pipeline sequencing. UI-free — it reaches the window only through the
callbacks injected at construction (`on_output`, `on_status`, `on_finish`, …).
See `docs/adr/0001-decompose-job-lifecycle.md`.

Pure step-policy helpers, safe to call on any step row — including a short
row from an older schema, which is why each one has a default. They return
the plain string values of the `ryos.db` policy constants:

| Function | Returns | Purpose |
| --- | --- | --- |
| `step_on_failure(step)` | `str` | `FAIL_STOP` / `FAIL_CONTINUE`, defaulting safely on a short row. |
| `step_retries(step)` | `int` | Retry count, clamped to `>= 0`. |
| `step_run_when(step)` | `str` | `WHEN_ALWAYS` / `WHEN_ON_SUCCESS` / `WHEN_ON_FAILURE`. |
| `should_run_step(step, *, failed, stopping)` | `bool` | Whether this step runs given the pipeline's state so far. **Called lazily, on the head of the queue** — evaluating the whole queue up front drops an `on_failure` cleanup step before the failure it exists to handle. |

`JobController`:

| Method | Returns | Purpose |
| --- | --- | --- |
| `at_capacity(max_jobs)` | `bool` | Whether `max_parallel_jobs` is already used up. |
| `new_job(...)` | `Job` | Allocate and register a job. |
| `pump()` | — | Drain the output queue and dispatch each decoded item. |
| `run_next_pipeline_step(job)` | — | Launch the head of `job.pipeline_queue`, including a whole concurrent group. Skips unrunnable steps one at a time from the head. |
| `handle_step_done(job, sid, status, token=None)` | — | Settle one step: retries, failure policy, group bookkeeping, then advance or finish. Ignores a completion whose token is in `job.released_steps`. |
| `release_launcher_step(job, token, sid)` | `bool` | Settle a launcher step without waiting for its process. **Order matters**: it settles through the normal completion path *first*, then records the token as released — marking first would make `handle_step_done` ignore the very call releasing it. |

---

## `ryos.scheduling`

Pure scheduling maths over **naive local time**; no storage, no toolkit.
`db.py` holds the rows; `schedule_runner.run_due` fires what is due, and
`qtui/jobs.py` sweeps every 30 s.

Constants: `INTERVAL`, `DAILY`, `WEEKLY`, `SPEC_TYPES`; `CATCH_UP_SKIP`,
`CATCH_UP_ONCE`, `CATCH_UP_ALL`, `CATCH_UP_MODES`; `MAX_CATCH_UP = 20`,
`MIN_INTERVAL_MINUTES = 1`.

| Function | Returns | Purpose |
| --- | --- | --- |
| `parse_time_of_day(value)` | `time \| None` | Tolerant `HH:MM` parse. |
| `normalize_spec(spec_type, spec)` | `dict \| None` | Validate and canonicalise a spec; `None` if unusable. |
| `next_occurrence(spec_type, spec, after)` | `datetime \| None` | The first firing strictly after `after`. |
| `preview(spec_type, spec, after, count=5)` | `list[datetime]` | The next few firings, for the dialog's "runs at" list. |
| `resolve_due(spec_type, spec, next_run_at, now, catch_up)` | `tuple[list, datetime \| None]` | `(firings_to_run_now, new_next_run_at)` — applies the catch-up policy for time the app spent closed, capped at `MAX_CATCH_UP`. |
| `describe_spec(spec_type, spec)` | `str` | Human summary, e.g. `"Every day at 09:00"`. (Named `describe_spec`, not `describe`, so it doesn't collide with `history.describe`.) |

---

## `ryos.history`

Formatting for the run-history view. Rows come from `db.list_runs()`; this
module never touches the database.

| Function | Returns | Purpose |
| --- | --- | --- |
| `parse_stamp(value)` | `datetime \| None` | Tolerant ISO parse. |
| `format_when(started_at)` | `str` | Relative-ish timestamp for the list. |
| `format_duration(started_at, finished_at)` | `str` | e.g. `"1m 05s"`; `—` when still running. |
| `format_status(status)` | `str` | Status with its mark (`✓` / `✕` / `·`). |
| `format_exit_code(exit_code)` | `str` | `—` when `None`. |
| `describe(row)` | `str` | One-line summary of a run. |
| `format_run_row(row)` | `str` | A fixed-width row for the monospaced list. |
| `header_row()` | `str` | The matching column header. |
| `summarize(rows)` | `str` | Totals line (runs, passed, failed, stopped). |

---

## `ryos.stats`

Run statistics from history, shown in the History view, the maximised pane and
`ryos history --stats`. Only an item's own runs count, the newest `LIMIT = 200`.

| Function | Returns | Purpose |
| --- | --- | --- |
| `for_item(db, kind, item_id)` | `Stats` | Reads one script's or pipeline's runs, and a pipeline's failed steps. |
| `compute(runs, failed_steps=())` | `Stats` | The same from `db.list_runs()` rows. |
| `success_percent(passed, failed)` | `int \| None` | Whole percent; 0 and 100 only when exact. `None` with nothing finished. |
| `trend(rows)` | `Trend \| None` | Newer half of the last 20 successful runs against the older; `None` under 6. |
| `fails_most(step_rows)` | `StepFailures \| None` | The step with the most failed rows; a tie goes to the latest failure. |
| `facts(stats)` | `list[tuple[str, str]]` | (label, value) pairs; empty with nothing finished. |
| `summary_line(stats)` | `str` | The facts on one line. |
| `as_dict(stats)` | `dict` | The `--stats --json` figures. |

---

## `ryos.search`

Card search: what matches, and how the match is shown.

| Function | Returns | Purpose |
| --- | --- | --- |
| `normalize_query(raw, is_placeholder)` | `str` | Empty when the box still holds its placeholder text. |
| `matches(name, query)` | `bool` | Case-insensitive substring match. |
| `compute_hint(...)` | `str` | The "3 of 12" style hint under the box. |
| `find_spans(haystack, needle)` | `list[tuple[int, int]]` | Character ranges to highlight. |
| `step_match(count, current, forward=True)` | `int \| None` | Next/previous match index, wrapping. |

---

## `ryos.grouping`

| Function | Returns | Purpose |
| --- | --- | --- |
| `bucket_by_group(records, groups, …)` | `dict` | Split records into their groups, ungrouped bucket last, preserving group order. |

---

## `ryos.dragdrop`

Drag-and-drop reordering as geometry, separate from the toolkit's drag events.

| Function | Returns | Purpose |
| --- | --- | --- |
| `compute_insertion(drop_y, cards)` | `tuple` | Where a card dropped at `drop_y` lands. |
| `first_rect_at(x, y, rects)` | rect or `None` | Hit-test helper. |

---

## `ryos.screens` and `ryos.qtui.placement`

Multi-monitor placement, split so the maths is testable without a display.
`screens.py` is pure geometry; `qtui/placement.py` reads the real work areas from `QScreen`.
Together they are why a dialog opens on the monitor the app is on, fully
on-screen, rather than centred on the primary display.

`ryos.screens`:

| Function | Returns | Purpose |
| --- | --- | --- |
| `clamp_to_work_area(x, y, w, h, work_area)` | `tuple[int, int]` | Pull a window fully inside a work area. |
| `center_on_rect(parent_rect, w, h, work_area)` | `tuple[int, int]` | Centre over a parent, then clamp. |
| `anchored_position(ax, ay, w, h, work_area, …)` | `tuple[int, int]` | Place at an anchor — **flip, then clamp**, so a menu near an edge opens the other way rather than being shoved. |
| `relocate_geometry(geometry, src_work, dst_work)` | `str` | Move a saved geometry string between monitors. |
| `work_area_at_point(x, y)` | rect | Win32 `MonitorFromPoint` / `GetMonitorInfoW`. |
| `cursor_work_area()` | rect | The work area under the cursor. |
| `geometry_origin(geometry)` | `tuple[int, int]` | Parse `+x+y` out of a geometry string. |
| `center_in_work_area(w, h, work_area)` | `str` | A ready geometry string. |

---

## `ryos.themes`

The theme gallery and the colour maths behind it. `qtui/stylesheet.py` turns a
palette into the app's stylesheet; `qtui/appearance.py` and
`qtui/theme_editor.py` choose and edit themes.

Constants: `SEED_KEYS`, `ADVANCED_KEYS`, `CUSTOM_THEMES_PATH`, `PRESETS_DIR`,
`THEME_FILE_VERSION`, `USER_THEMES_DIR_DEFAULT`.

| Function | Returns | Purpose |
| --- | --- | --- |
| `contrast_ratio(c1, c2)` | `float` | WCAG contrast ratio — the check that keeps generated colours legible. |
| `disabled_pair(bg, fg, surface)` | `tuple[str, str]` | The disabled `(slab, label)` for a button of any colour. Derived per button, not taken from one palette value: a single disabled colour turns a dark button near-white on a light theme. |
| `build_palette(seed, overrides=None)` | `dict` | Derive a full palette from a handful of seed colours. |
| `is_hex_color(value)` | `bool` | |
| `validate_seed(seed)` | `list[str]` | Problems with a seed, empty when fine. |
| `contrast_warnings(seed)` | `list[str]` | Pairs that fall below the readable threshold. |
| `load_custom_themes(path=None)` / `save_custom_themes(themes, path=None)` | | User themes in `themes.json`. |
| `export_theme(name, seed, path)` / `import_theme(path)` | | Single-theme files. |
| `resolve_user_themes_dir(setting)` | `Path` | Where user theme files live. |

---

## `ryos.traypolicy`

The tray's contents and the window's life, with no toolkit: the tooltip and
menu for a running-job snapshot, and what close, minimise, start and quit do.
`qtui/tray.py` draws it with `QSystemTrayIcon`.

Constants: `TIP_MAX = 127` (Windows truncates a longer tooltip),
`MENU_LABEL_MAX = 60`.

| Name | Returns | Purpose |
| --- | --- | --- |
| `tray_title(job_names, base)` | `str` | The tooltip text — base name plus running jobs, ellipsized to `TIP_MAX`. |
| `tray_menu(jobs)` | list of entries | One entry per running job, then Show and Exit. |

---

## `ryos.single_instance`

Second-launch guard. A new process hands its arguments to the running window
and exits **0** — which looks identical to a crash to any liveness check, so
the release smoke test sets `RYOS_ALLOW_MULTIPLE=1` to bypass it.

| Function | Returns | Purpose |
| --- | --- | --- |
| `acquire(restore_existing=True, verb="RESTORE")` | `SingleInstance \| None` | `None` when another instance owns the mutex — the caller should exit. |

---

## The Qt interface (`ryos.qtui`) — summary

These modules import PySide6 and are exercised by `tests/qt_smoke.py` and
`tests/session_smoke.py`, not by the unit suite (except `stylesheet.py`, which
imports no Qt).

| Module | Public surface |
| --- | --- |
| `main.py` | `build(settings=…, show=True)` → `(app, window)`: everything start-up does short of the event loop. `run(settings=…)` adds the loop. The one place real effects are passed into the window. |
| `shell.py` | `MainWindow` — tabs, sections, search, select mode, menus, output panel, placement, tray and close rules. Real effects are constructor arguments that do nothing by default; prompts (`ask_yes_no`, `ask_text`, `warn`, `run_dialog`, …) are attributes a test can replace. |
| `jobs.py` | `JobBridge` — runs scripts and pipelines through `JobController`, drains the output queue on a `QTimer`, and runs the schedule and file trigger sweeps. |
| `cards.py` | `ScriptCard`, `PipelineCard`; `set_last_status` / `set_last_run` update a card in place after a run. |
| `scriptdialog.py`, `pipeline.py` | `ScriptDialog`, `PipelineEditorDialog`. |
| `dialogs.py`, `smalldialogs.py` | `OptionsDialog` (generated from `settings_schema`); new group, base folder, parameters, schedule, run history, close-to-tray. |
| `stylesheet.py` | `stylesheet(palette)`, `drawn_colors(palette)` — every text colour the stylesheet draws, made legible on its fill. Pure. |
| `appearance.py`, `theme_editor.py` | `AppearanceDialog`, `ThemeEditorDialog`. |
| `widgets.py` | `ScrollingLabel`, `ElidedLabel`, `HoverPreview`, `literal()` (tab and menu text shown as written), `button_row()`. |

Two conventions hold across this layer: **colours come from the palette** (the
stylesheet, or a card's per-state rule) rather than literals, and **worker
threads never touch a widget** — they post to the output queue instead.
