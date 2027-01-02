"""SQLite wrapper - manages saved scripts, groups, pipelines, and param presets."""
import json
import os
import sqlite3
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from . import failurepatterns, pipelineparams, runoutput
from .logger import get_logger
from .settings import DB_PATH

_log = get_logger("db")


def _iso(value):
    """Millisecond-resolution ISO string from a datetime, or pass through/None.

    Milliseconds rather than the seconds used elsewhere in this schema: most
    scripts finish in well under a second, and at seconds resolution every one
    of them would record a duration of 0.0s. The format stays fixed-width, so
    the text comparisons that order and prune history still hold.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(timespec="milliseconds")
    return str(value)

# Per-step pipeline trigger mode: 'after' (default; sequential, unchanged
# behavior) or 'with' (starts concurrently alongside the previous step).
TRIGGER_AFTER = "after"
TRIGGER_WITH = "with"

# pipeline_steps.on_failure — what a step's failure does to the run.
FAIL_STOP = "stop"          # halt the pipeline (the original behaviour)
FAIL_CONTINUE = "continue"  # keep going, and don't count it against the run

# pipeline_steps.run_when — whether a step runs at all, given what came before.
WHEN_ALWAYS = "always"
WHEN_ON_SUCCESS = "on_success"
WHEN_ON_FAILURE = "on_failure"   # cleanup / notify steps

# runs.kind — what a history row describes.
RUN_SCRIPT = "script"       # an ad-hoc script run
RUN_STEP = "step"           # one step of a pipeline
RUN_PIPELINE = "pipeline"   # a pipeline run as a whole

# runs.trigger_source — what started it.
SOURCE_MANUAL = "manual"
SOURCE_PIPELINE = "pipeline"
SOURCE_SCHEDULE = "schedule"
SOURCE_STARTUP = "startup"
SOURCE_CLI = "cli"
SOURCE_AGENT = "agent"
SOURCE_TRIGGER = "trigger"


# --- Schema versioning -------------------------------------------------------
# _ensure_baseline() brings any database up to the v1 schema; numbered
# migrations beyond that run once each, gated by SQLite's PRAGMA user_version.
_BASELINE_VERSION = 1


def _migrate_step_trigger_mode(conn):
    """Per-step start rule; 'after' preserves the original sequential model.

    Guarded like _ensure_baseline's column checks (not just the user_version
    gate) so replaying this migration on a db that already has the column —
    e.g. a version-0 reset over an otherwise-current schema — is a no-op
    rather than a duplicate-column error.
    """
    cols = [r[1] for r in conn.execute("PRAGMA table_info(pipeline_steps)")]
    if "trigger_mode" not in cols:
        conn.execute(
            "ALTER TABLE pipeline_steps ADD COLUMN trigger_mode TEXT NOT NULL DEFAULT 'after'"
        )


def _migrate_label_color(conn):
    """Optional per-item highlight colour for script and pipeline card labels.

    NULL means "no highlight" and is the default, so every existing row keeps
    rendering with the theme's normal label colour. Stored as a palette *key*
    ("red", "teal", ...) rather than a hex value so the tint re-resolves for
    whatever theme is active instead of being frozen at the moment it was set.
    """
    for table in ("scripts", "pipelines"):
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        if "label_color" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN label_color TEXT DEFAULT NULL")


def _migrate_script_env(conn):
    """Per-script environment overrides and an explicit working directory.

    env_vars holds a JSON object rather than living in its own table: it is
    always read and written whole and never queried by key, so a table would
    buy nothing and cost a join on every card render. NULL and '' mean "no
    override", which is what every existing row gets.
    """
    cols = [r[1] for r in conn.execute("PRAGMA table_info(scripts)")]
    if "env_vars" not in cols:
        conn.execute("ALTER TABLE scripts ADD COLUMN env_vars TEXT DEFAULT NULL")
    if "work_dir" not in cols:
        conn.execute("ALTER TABLE scripts ADD COLUMN work_dir TEXT DEFAULT ''")


def _migrate_run_history(conn):
    """Durable per-run history, alongside the single last_run_* fields.

    scripts.last_run_at / last_run_status stay exactly as they are: they are
    denormalised, the cards already read them on every render, and moving card
    rendering onto a join here would buy nothing.

    Rows are written once, at completion, so a run in flight is absent from
    history -- the Running section is what shows those. Three kinds:
    'script' (an ad-hoc run), 'step' (one pipeline step), and 'pipeline'
    (the run as a whole).

    trigger_source records what started the run. It has no second value yet;
    it exists now because backfilling "was this manual or scheduled?" after
    the fact is impossible, and it is the first question anyone asks of a run
    that happened while they were away. Named trigger_source rather than
    trigger to stay clear of SQL's own meaning for that word.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runs (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            script_id      INTEGER,
            pipeline_id    INTEGER,
            kind           TEXT NOT NULL,
            name           TEXT NOT NULL DEFAULT '',
            started_at     TEXT NOT NULL,
            finished_at    TEXT,
            status         TEXT,
            exit_code      INTEGER,
            step_index     INTEGER,
            trigger_source TEXT NOT NULL DEFAULT 'manual'
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_script "
                 "ON runs(script_id, started_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_pipeline "
                 "ON runs(pipeline_id, started_at DESC)")


def _migrate_schedules(conn):
    """Recurring runs for a script or a pipeline.

    next_run_at is stored rather than derived, so the timer tick is a cheap
    indexed lookup instead of re-deriving every schedule every few seconds. It
    is always recomputed from the current time after a fire -- never by adding
    a delta to the previous value, which would drift across a DST boundary.

    enabled defaults to 0: a schedule that started running the moment it was
    created, before its owner had looked at the preview, would be a nasty
    surprise.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schedules (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            kind        TEXT NOT NULL,
            script_id   INTEGER,
            pipeline_id INTEGER,
            spec_type   TEXT NOT NULL,
            spec        TEXT NOT NULL,
            enabled     INTEGER NOT NULL DEFAULT 0,
            catch_up    TEXT NOT NULL DEFAULT 'once',
            next_run_at TEXT,
            last_run_at TEXT,
            created_at  TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_schedules_due "
                 "ON schedules(enabled, next_run_at)")


def _migrate_step_failure_policy(conn):
    """Per-step failure handling: stop or continue, retries, and a run condition.

    Every default reproduces the original behaviour exactly -- a step stops the
    pipeline, is never retried, and always runs -- so an existing pipeline
    behaves identically until someone changes something.

    run_when='on_failure' is the one that unlocks cleanup and notify steps:
    a step that runs precisely because something earlier went wrong.
    """
    cols = [r[1] for r in conn.execute("PRAGMA table_info(pipeline_steps)")]
    if "on_failure" not in cols:
        conn.execute("ALTER TABLE pipeline_steps ADD COLUMN "
                     "on_failure TEXT NOT NULL DEFAULT 'stop'")
    if "retries" not in cols:
        conn.execute("ALTER TABLE pipeline_steps ADD COLUMN "
                     "retries INTEGER NOT NULL DEFAULT 0")
    if "run_when" not in cols:
        conn.execute("ALTER TABLE pipeline_steps ADD COLUMN "
                     "run_when TEXT NOT NULL DEFAULT 'always'")


def _forget_scripts(conn, where: str, args=()) -> None:
    """Remove what hangs off the scripts ``where`` selects, before they go.

    Nothing in the schema cascades, so deleting a script used to leave its
    pipeline steps, presets and schedule behind: pipelines kept steps that
    no query could show, and ran as empty. Run history stays -- it is a
    record of what ran, not part of the script.
    """
    ids = f"SELECT id FROM scripts WHERE {where}"
    conn.execute(f"DELETE FROM pipeline_steps WHERE script_id IN ({ids})", args)
    conn.execute(f"DELETE FROM script_param_presets WHERE script_id IN ({ids})", args)
    conn.execute(f"DELETE FROM schedules WHERE kind='script' AND script_id IN ({ids})",
                 args)
    conn.execute(f"DELETE FROM triggers WHERE kind='script' AND script_id IN ({ids})",
                 args)
    conn.execute(f"DELETE FROM failure_rules WHERE script_id IN ({ids})", args)
    conn.execute(f"DELETE FROM script_secrets WHERE script_id IN ({ids})", args)


def _migrate_drop_orphans(conn):
    """Clear the leftovers of scripts and pipelines deleted before deletes
    cascaded (see `_forget_scripts`).

    Only rows pointing at something that no longer exists: a pipeline left
    with no steps stays, for its owner to fill or delete.
    """
    conn.execute("DELETE FROM pipeline_steps WHERE script_id NOT IN (SELECT id FROM scripts)")
    conn.execute("DELETE FROM pipeline_steps WHERE pipeline_id NOT IN "
                 "(SELECT id FROM pipelines)")
    conn.execute("DELETE FROM script_param_presets WHERE script_id NOT IN "
                 "(SELECT id FROM scripts)")
    conn.execute("DELETE FROM schedules WHERE kind='script' AND script_id NOT IN "
                 "(SELECT id FROM scripts)")
    conn.execute("DELETE FROM schedules WHERE kind='pipeline' AND pipeline_id NOT IN "
                 "(SELECT id FROM pipelines)")


def _migrate_agent_exposed(conn):
    """Whether an agent may run a script or pipeline (over MCP). Off for every
    existing row: running code on this machine is something its owner grants
    item by item, never something an upgrade turns on. Nothing reads or writes
    the column since 2.4 removed MCP; it stays, with its ticks, because
    migrations only add."""
    for table in ("scripts", "pipelines"):
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        if "agent_exposed" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN "
                         "agent_exposed INTEGER NOT NULL DEFAULT 0")


def _migrate_meta(conn):
    """A small key/value table for facts about the database itself; first,
    ``compatible_from`` (see COMPATIBLE_FROM)."""
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('compatible_from', ?)",
                 (str(COMPATIBLE_FROM),))


def _migrate_failure_patterns(conn):
    """A script's failure patterns, whether it also uses the common set, and
    why a run failed by one. Every existing script gets none and the common
    set off, so it is judged by its exit code exactly as before."""
    conn.execute("CREATE TABLE IF NOT EXISTS failure_rules ("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, script_id INTEGER NOT NULL, "
                 "pattern TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_failure_rules_script "
                 "ON failure_rules(script_id, sort_order)")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(scripts)")]
    if "fail_on_common" not in cols:
        conn.execute("ALTER TABLE scripts ADD COLUMN "
                     "fail_on_common INTEGER NOT NULL DEFAULT 0")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(runs)")]
    if "failed_by" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN failed_by TEXT DEFAULT NULL")


def _migrate_run_output(conn):
    cols = [r[1] for r in conn.execute("PRAGMA table_info(runs)")]
    if "output_key" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN output_key TEXT DEFAULT NULL")


def _migrate_pipeline_params(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS pipeline_params ("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, pipeline_id INTEGER NOT NULL, "
                 "name TEXT NOT NULL, default_value TEXT NOT NULL DEFAULT '', "
                 "sort_order INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pipeline_params_pipeline "
                 "ON pipeline_params(pipeline_id, sort_order)")


def _insert_pipeline_params(conn, pipeline_id: int, params) -> None:
    for i, (name, default) in enumerate(params):
        conn.execute("INSERT INTO pipeline_params (pipeline_id, name, default_value, "
                     "sort_order) VALUES (?, ?, ?, ?)", (pipeline_id, name, default, i))


def _copy_pipeline_params(conn, src: int, dst: int) -> None:
    conn.execute("INSERT INTO pipeline_params (pipeline_id, name, default_value, sort_order) "
                 "SELECT ?, name, default_value, sort_order FROM pipeline_params "
                 "WHERE pipeline_id=? ORDER BY sort_order ASC, id ASC", (dst, src))


def _usable_secret_names(raw) -> list[str]:
    names: dict[str, str] = {}
    for name in raw if isinstance(raw, list) else []:
        if isinstance(name, str) and pipelineparams.name_problem(name) is None:
            names.setdefault(name.upper(), name)
    return list(names.values())


def _secret_keys_by_identity(conn) -> dict[tuple[str, str, str], list[dict[str, str]]]:
    found: dict[tuple[str, str, str], list[dict[str, str]]] = {}
    for sid, group, path, name in conn.execute(
            "SELECT id, COALESCE(group_name,''), path, name FROM scripts").fetchall():
        keys = {secret.upper(): key for secret, key in conn.execute(
            "SELECT name, secret_key FROM script_secrets WHERE script_id=?", (sid,))}
        found.setdefault((group, path, name), []).append(keys)
    return found


def _identity(script: dict) -> tuple[str, str, str]:
    return script.get("group_name") or "", script["path"], script["name"]


def _kept_secret_keys(conn, scripts: list[dict]) -> dict[tuple[str, str, str], dict[str, str]]:
    coming = Counter(_identity(s) for s in scripts)
    return {identity: twins[0] for identity, twins in _secret_keys_by_identity(conn).items()
            if len(twins) == coming[identity] and all(keys == twins[0] for keys in twins)}


def _migrate_script_secrets(conn):
    """Which secrets a script refers to, by variable name. ``secret_key`` is an
    opaque key; the value is never in the database (see `credentials`)."""
    conn.execute("CREATE TABLE IF NOT EXISTS script_secrets ("
                 "script_id INTEGER NOT NULL, name TEXT NOT NULL COLLATE NOCASE, "
                 "secret_key TEXT NOT NULL, PRIMARY KEY (script_id, name))")


def _migrate_triggers(conn):
    """Runs started by a new file in a folder. Off by default, as a schedule is."""
    conn.execute("CREATE TABLE IF NOT EXISTS triggers ("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, "
                 "script_id INTEGER, pipeline_id INTEGER, folder TEXT NOT NULL, "
                 "rule TEXT NOT NULL DEFAULT 'skip', enabled INTEGER NOT NULL DEFAULT 0, "
                 "created_at TEXT NOT NULL)")


_MIGRATIONS: dict = {2: _migrate_step_trigger_mode, 3: _migrate_label_color,
                     4: _migrate_script_env, 5: _migrate_run_history,
                     6: _migrate_schedules, 7: _migrate_step_failure_policy,
                     8: _migrate_drop_orphans, 9: _migrate_agent_exposed,
                     10: _migrate_meta, 11: _migrate_failure_patterns,
                     12: _migrate_run_output, 13: _migrate_pipeline_params,
                     14: _migrate_script_secrets, 15: _migrate_triggers}

SCHEMA_VERSION = max((_BASELINE_VERSION, *_MIGRATIONS))


#: The oldest database layout this build can safely read and write -- not
#: the schema version. Migrations only add, so an older RYOS works on a newer
#: database (2.1.2 on v9) and nothing raises this. A migration that older
#: builds could not live with -- a column repurposed, a table reshaped -- sets
#: ``meta.compatible_from`` to a new number here and in the migration; a build
#: whose number is lower then refuses the file instead of damaging it.
#: (2.2.0 and earlier know nothing of it: the guard starts with 2.3.0.)
COMPATIBLE_FROM = 1


class NewerDatabaseError(Exception):
    """The database was changed by a newer RYOS in a way this one cannot
    safely read or write. Nothing was changed."""

    def __init__(self, path, needs: int):
        self.path, self.needs = path, needs
        super().__init__(
            f"Your RYOS data ({path}) was updated by a newer RYOS, and this one "
            "cannot use it safely. Nothing was changed. Please update RYOS: "
            "https://github.com/lqvu-zen/RYOS/releases/latest")


def _compatible_from(conn) -> int:
    """The database's ``meta.compatible_from``, or 1 before it existed."""
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
    if not has_meta:
        return 1
    row = conn.execute("SELECT value FROM meta WHERE key='compatible_from'").fetchone()
    try:
        return int(row[0]) if row else 1
    except (TypeError, ValueError):
        return 1


def read_compatible_from(path) -> int | None:
    """The ``meta.compatible_from`` of the database at ``path``, read only:
    1 for a missing file (never created) or a database from before it
    existed; None when the file is there but cannot be read."""
    path = Path(path)
    if not path.exists():
        return 1
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except (OSError, sqlite3.Error) as e:
        _log.warning("Could not read %s to check its layout: %s", path, e)
        return None
    try:
        return _compatible_from(conn)
    except (OSError, sqlite3.Error) as e:
        _log.warning("Could not read %s to check its layout: %s", path, e)
        return None
    finally:
        conn.close()


def _run_migrations(conn, migrations: dict, target_version: int) -> int:
    """Apply pending migrations in ascending order, advancing user_version.

    Each migrations[v] is a callable(conn) that upgrades the schema to version
    v. Only versions greater than the database's current user_version (up to
    target_version) run, each stamped on success. Returns the new version.
    """
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    for v in range(current + 1, target_version + 1):
        migrate = migrations.get(v)
        if migrate is not None:
            migrate(conn)
        conn.execute(f"PRAGMA user_version = {v}")
    return conn.execute("PRAGMA user_version").fetchone()[0]


class ScriptDB:
    """SQLite wrapper - manages saved scripts."""

    def __init__(self, db_path: Path = DB_PATH, runs_dir: Path | None = None):
        self.db_path = db_path
        self.runs_dir = runs_dir
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
            conn.commit()
        except NewerDatabaseError:
            # A deliberate refusal, said to the person; not a fault to log.
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            _log.exception("DB error")
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self._connect() as conn:
            # Before anything writes: a database a newer RYOS reshaped is
            # refused whole, never half-migrated.
            needs = _compatible_from(conn)
            if needs > COMPATIBLE_FROM:
                raise NewerDatabaseError(self.db_path, needs)
            self._ensure_baseline(conn)
            # Stamp pre-versioning databases (and brand-new ones) at the
            # baseline schema, then apply any later migrations exactly once.
            if conn.execute("PRAGMA user_version").fetchone()[0] < _BASELINE_VERSION:
                conn.execute(f"PRAGMA user_version = {_BASELINE_VERSION}")
            _run_migrations(conn, _MIGRATIONS, SCHEMA_VERSION)
            conn.commit()

    def _ensure_baseline(self, conn):
        """Bring a database of any prior vintage up to the baseline (v1)
        schema by creating tables and adding missing columns. Idempotent.
        Frozen: future schema changes belong in _MIGRATIONS, not here."""
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scripts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                name        TEXT NOT NULL,
                path        TEXT NOT NULL,
                params      TEXT DEFAULT '',
                interpreter TEXT DEFAULT '',
                created_at  TEXT NOT NULL,
                last_run_at     TEXT,
                last_run_status TEXT,
                order_index     INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS groups (
                id   INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            )
            """
        )
        # migrate existing databases that lack newer columns
        cols = [r[1] for r in conn.execute("PRAGMA table_info(scripts)")]
        if "order_index" not in cols:
            conn.execute("ALTER TABLE scripts ADD COLUMN order_index INTEGER DEFAULT 0")
            conn.execute("UPDATE scripts SET order_index = id")
        if "last_run_status" not in cols:
            conn.execute("ALTER TABLE scripts ADD COLUMN last_run_status TEXT")
        if "group_name" not in cols:
            conn.execute("ALTER TABLE scripts ADD COLUMN group_name TEXT DEFAULT ''")
        if "temp_param" not in cols:
            conn.execute("ALTER TABLE scripts ADD COLUMN temp_param INTEGER DEFAULT 0")
        if "is_favorite" not in cols:
            conn.execute("ALTER TABLE scripts ADD COLUMN is_favorite INTEGER DEFAULT 0")
        if "detached" not in cols:
            conn.execute("ALTER TABLE scripts ADD COLUMN detached INTEGER DEFAULT 0")
        # populate groups table from existing script group_name values
        existing_groups = {r[0] for r in conn.execute("SELECT name FROM groups")}
        named = conn.execute(
            "SELECT DISTINCT group_name FROM scripts "
            "WHERE group_name != '' AND group_name IS NOT NULL"
        ).fetchall()
        for (g,) in named:
            if g not in existing_groups:
                conn.execute("INSERT OR IGNORE INTO groups (name) VALUES (?)", (g,))
        gcols = [r[1] for r in conn.execute("PRAGMA table_info(groups)")]
        if "sort_order" not in gcols:
            conn.execute("ALTER TABLE groups ADD COLUMN sort_order INTEGER DEFAULT 0")
            conn.execute("UPDATE groups SET sort_order = id")
        if "base_dir" not in gcols:
            conn.execute("ALTER TABLE groups ADD COLUMN base_dir TEXT DEFAULT ''")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS pipelines (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                name       TEXT NOT NULL,
                group_name TEXT NOT NULL DEFAULT '',
                sort_order INTEGER DEFAULT 0
            )
        """)
        pcols = [r[1] for r in conn.execute("PRAGMA table_info(pipelines)")]
        if "is_favorite" not in pcols:
            conn.execute("ALTER TABLE pipelines ADD COLUMN is_favorite INTEGER DEFAULT 0")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS pipeline_steps (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                pipeline_id INTEGER NOT NULL,
                script_id   INTEGER NOT NULL,
                step_order  INTEGER DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS script_param_presets (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                script_id  INTEGER NOT NULL,
                label      TEXT NOT NULL,
                params     TEXT DEFAULT '',
                sort_order INTEGER DEFAULT 0
            )
        """)
        pscols = [r[1] for r in conn.execute("PRAGMA table_info(pipeline_steps)")]
        if "params_override" not in pscols:
            conn.execute("ALTER TABLE pipeline_steps ADD COLUMN params_override TEXT DEFAULT NULL")
    def add(self, name: str, path: str, params: str, interpreter: str, group_name: str = "",
            temp_param: int = 0, detached: int = 0,
            env_vars: str | None = None, work_dir: str = "") -> int:
        with self._connect() as conn:
            max_order = conn.execute("SELECT COALESCE(MAX(order_index), 0) FROM scripts").fetchone()[0]
            cur = conn.execute(
                "INSERT INTO scripts (name, path, params, interpreter, created_at, order_index, "
                "group_name, temp_param, detached, env_vars, work_dir) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (name, path, params, interpreter, datetime.now().isoformat(timespec="seconds"),
                 max_order + 1, group_name, int(temp_param), int(detached),
                 env_vars or None, work_dir or ""),
            )
            conn.commit()
            return cur.lastrowid

    def update(self, script_id: int, name: str, path: str, params: str, interpreter: str,
               group_name: str = "", temp_param: int | None = None,
               detached: int | None = None,
               env_vars: str | None = None, work_dir: str | None = None):
        """Update a script. Any of temp_param/detached/env_vars/work_dir left as
        None leaves that field untouched, so a caller that doesn't know about a
        field can't blank it."""
        with self._connect() as conn:
            if temp_param is None:
                conn.execute(
                    "UPDATE scripts SET name=?, path=?, params=?, interpreter=?, group_name=? WHERE id=?",
                    (name, path, params, interpreter, group_name, script_id),
                )
            else:
                conn.execute(
                    "UPDATE scripts SET name=?, path=?, params=?, interpreter=?, group_name=?, temp_param=? WHERE id=?",
                    (name, path, params, interpreter, group_name, int(temp_param), script_id),
                )
            if detached is not None:
                conn.execute("UPDATE scripts SET detached=? WHERE id=?",
                             (int(detached), script_id))
            if env_vars is not None:
                conn.execute("UPDATE scripts SET env_vars=? WHERE id=?",
                             (env_vars or None, script_id))
            if work_dir is not None:
                conn.execute("UPDATE scripts SET work_dir=? WHERE id=?",
                             (work_dir or "", script_id))
            conn.commit()

    def is_detached(self, script_id: int) -> bool:
        """True if the script is a launcher (fire-and-forget; not kept in Running)."""
        with self._connect() as conn:
            row = conn.execute("SELECT COALESCE(detached, 0) FROM scripts WHERE id=?",
                               (script_id,)).fetchone()
            return bool(row[0]) if row else False

    def delete(self, script_id: int):
        self.delete_many([script_id])

    def delete_many(self, ids: list[int]):
        with self._connect() as conn:
            for i in ids:
                _forget_scripts(conn, "id=?", (i,))
                conn.execute("DELETE FROM scripts WHERE id=?", (i,))
            conn.commit()

    def delete_all(self):
        with self._connect() as conn:
            _forget_scripts(conn, "1")
            conn.execute("DELETE FROM scripts")
            conn.commit()

    def pipelines_using(self, script_ids) -> list[str]:
        """Names of the pipelines with a step running any of ``script_ids``,
        for a delete prompt to say what else changes."""
        ids = list(script_ids)
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        with self._connect() as conn:
            return [r[0] for r in conn.execute(
                "SELECT DISTINCT p.name FROM pipelines p "
                "JOIN pipeline_steps ps ON ps.pipeline_id = p.id "
                f"WHERE ps.script_id IN ({marks}) ORDER BY p.name COLLATE NOCASE",
                ids)]

    def export_to_file(self, path: str, group_name: str | None = None):
        with self._connect() as conn:
            if group_name is not None:
                scripts = conn.execute(
                    "SELECT id, name, path, params, interpreter, order_index, group_name, "
                    "COALESCE(temp_param, 0), COALESCE(detached, 0), "
                    "COALESCE(is_favorite, 0), label_color, "
                    "env_vars, COALESCE(work_dir, '') "
                    "FROM scripts WHERE COALESCE(group_name,'')=? "
                    "ORDER BY order_index ASC, id ASC",
                    (group_name,),
                ).fetchall()
                pipelines = conn.execute(
                    "SELECT id, name, group_name, sort_order FROM pipelines "
                    "WHERE group_name=? ORDER BY sort_order ASC, id ASC",
                    (group_name,),
                ).fetchall()
                groups = conn.execute(
                    "SELECT name, sort_order, COALESCE(base_dir, '') FROM groups WHERE name=?",
                    (group_name,),
                ).fetchall()
            else:
                scripts = conn.execute(
                    "SELECT id, name, path, params, interpreter, order_index, group_name, "
                    "COALESCE(temp_param, 0), COALESCE(detached, 0), "
                    "COALESCE(is_favorite, 0), label_color, "
                    "env_vars, COALESCE(work_dir, '') "
                    "FROM scripts ORDER BY "
                    "CASE WHEN COALESCE(group_name,'')='' THEN 1 ELSE 0 END, "
                    "group_name ASC, order_index ASC, id ASC"
                ).fetchall()
                pipelines = conn.execute(
                    "SELECT id, name, group_name, sort_order FROM pipelines "
                    "ORDER BY sort_order ASC, id ASC"
                ).fetchall()
                groups = conn.execute(
                    "SELECT name, sort_order, COALESCE(base_dir, '') FROM groups "
                    "ORDER BY sort_order ASC, id ASC"
                ).fetchall()

            script_data = []
            for s in scripts:
                presets = conn.execute(
                    "SELECT label, params FROM script_param_presets "
                    "WHERE script_id=? ORDER BY sort_order ASC, id ASC",
                    (s[0],),
                ).fetchall()
                failure_patterns = [r[0] for r in conn.execute(
                    "SELECT pattern FROM failure_rules WHERE script_id=? "
                    "ORDER BY sort_order ASC, id ASC", (s[0],))]
                fail_on_common = conn.execute(
                    "SELECT COALESCE(fail_on_common, 0) FROM scripts WHERE id=?",
                    (s[0],),
                ).fetchone()[0]
                secrets = [r[0] for r in conn.execute(
                    "SELECT name FROM script_secrets WHERE script_id=? ORDER BY name",
                    (s[0],))]
                script_data.append({
                    "name": s[1], "path": s[2], "params": s[3],
                    "interpreter": s[4], "order_index": s[5],
                    "group_name": s[6] or "",
                    "temp_param": s[7], "detached": s[8],
                    "is_favorite": s[9], "label_color": s[10],
                    "env_vars": s[11], "work_dir": s[12],
                    "presets": [{"label": lbl, "params": prm} for lbl, prm in presets],
                    "failure_patterns": failure_patterns,
                    "fail_on_common": fail_on_common,
                    "secrets": secrets,
                })

            pipeline_data = []
            for p_id, p_name, p_group, p_order in pipelines:
                steps = conn.execute(
                    "SELECT s.path, ps.params_override, ps.trigger_mode, "
                    "ps.on_failure, ps.retries, ps.run_when "
                    "FROM pipeline_steps ps "
                    "JOIN scripts s ON s.id=ps.script_id "
                    "WHERE ps.pipeline_id=? ORDER BY ps.step_order ASC, ps.id ASC",
                    (p_id,),
                ).fetchall()
                params = conn.execute(
                    "SELECT name, default_value FROM pipeline_params "
                    "WHERE pipeline_id=? ORDER BY sort_order ASC, id ASC",
                    (p_id,),
                ).fetchall()
                pipeline_data.append({
                    "name": p_name,
                    "group_name": p_group,
                    "sort_order": p_order,
                    "steps": [{"script_path": path,
                               "params_override": override,
                               "trigger_mode": mode,
                               "on_failure": on_fail,
                               "retries": retries,
                               "run_when": when}
                              for path, override, mode, on_fail, retries, when
                              in steps],
                    "params": [{"name": name, "default": default}
                               for name, default in params],
                })

        data = {
            # v4 added the per-script flags (temp_param / detached /
            # is_favorite / label_color) and the per-step params_override and
            # trigger_mode; v5 added env_vars / work_dir; v6 added the per-step
            # failure policy. Every one of them is defaulted on read, so older
            # files still import unchanged.
            "version": 9,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "groups": [{"name": g[0], "sort_order": g[1], "base_dir": g[2]} for g in groups],
            "scripts": script_data,
            "pipelines": pipeline_data,
        }
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        return len(script_data), len(pipeline_data)

    def import_from_file(self, path: str, replace: bool = False) -> tuple[int, int]:
        """Returns (scripts_added, scripts_skipped)."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        groups    = data.get("groups", [])
        scripts   = data.get("scripts", [])
        pipelines = data.get("pipelines", [])
        now = datetime.now().isoformat(timespec="seconds")
        added = skipped = 0
        # Groups covered by this import file (used to scope a replace)
        imported_group_names: set[str] = {g["name"] for g in groups}
        for s in scripts:
            imported_group_names.add(s.get("group_name") or "")
        for p in pipelines:
            imported_group_names.add(p.get("group_name") or "")

        old_secret_keys: dict[tuple[str, str, str], dict[str, str]] = {}
        with self._connect() as conn:
            if replace:
                old_secret_keys = _kept_secret_keys(conn, scripts)
                # Only clear data belonging to the imported groups, leave others untouched
                for gname in imported_group_names:
                    pipe_ids = [r[0] for r in conn.execute(
                        "SELECT id FROM pipelines WHERE COALESCE(group_name,'')=?", (gname,)
                    )]
                    for pid in pipe_ids:
                        conn.execute("DELETE FROM pipeline_steps WHERE pipeline_id=?", (pid,))
                        conn.execute("DELETE FROM pipeline_params WHERE pipeline_id=?", (pid,))
                        conn.execute("DELETE FROM triggers WHERE kind='pipeline' "
                                     "AND pipeline_id=?", (pid,))
                    conn.execute("DELETE FROM pipelines WHERE COALESCE(group_name,'')=?", (gname,))
                    conn.execute("DELETE FROM failure_rules WHERE script_id IN (SELECT id "
                                 "FROM scripts WHERE COALESCE(group_name,'')=?)", (gname,))
                    conn.execute("DELETE FROM script_secrets WHERE script_id IN (SELECT id "
                                 "FROM scripts WHERE COALESCE(group_name,'')=?)", (gname,))
                    conn.execute("DELETE FROM triggers WHERE kind='script' AND script_id IN "
                                 "(SELECT id FROM scripts WHERE COALESCE(group_name,'')=?)",
                                 (gname,))
                    conn.execute("DELETE FROM scripts   WHERE COALESCE(group_name,'')=?", (gname,))
                    if gname:
                        conn.execute("DELETE FROM groups WHERE name=?", (gname,))

            # Ensure every referenced group exists
            existing_groups: set[str] = {r[0] for r in conn.execute("SELECT name FROM groups")}

            def _ensure_group(gname: str):
                if gname and gname not in existing_groups:
                    max_ord = conn.execute(
                        "SELECT COALESCE(MAX(sort_order), -1) FROM groups"
                    ).fetchone()[0]
                    conn.execute(
                        "INSERT OR IGNORE INTO groups (name, sort_order) VALUES (?, ?)",
                        (gname, max_ord + 1),
                    )
                    existing_groups.add(gname)

            for g in groups:
                gname = g["name"]
                if gname not in existing_groups:
                    conn.execute(
                        "INSERT OR IGNORE INTO groups (name, sort_order, base_dir) VALUES (?, ?, ?)",
                        (gname, g.get("sort_order", 0), g.get("base_dir", "")),
                    )
                    existing_groups.add(gname)

            # Import scripts; build path→id map for pipeline wiring
            path_to_id: dict[str, int] = {
                r[0]: r[1] for r in conn.execute("SELECT path, id FROM scripts")
            }
            existing_paths = set(path_to_id)
            for s in scripts:
                spath = s["path"]
                if not replace and spath in existing_paths:
                    skipped += 1
                    continue
                _ensure_group(s.get("group_name", ""))
                cur = conn.execute(
                    "INSERT INTO scripts "
                    "(name, path, params, interpreter, created_at, order_index, "
                    " group_name, temp_param, detached, is_favorite, label_color, "
                    " env_vars, work_dir, fail_on_common) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (s["name"], spath, s.get("params", ""),
                     s.get("interpreter", ""), now,
                     s.get("order_index", 0), s.get("group_name", ""),
                     int(s.get("temp_param", 0) or 0),
                     int(s.get("detached", 0) or 0),
                     int(s.get("is_favorite", 0) or 0),
                     # An unrecognised highlight key is left as-is rather than
                     # validated here: db.py must not import from the UI, and
                     # the card layer already falls back to the normal label
                     # colour for any key it doesn't know.
                     s.get("label_color") or None,
                     s.get("env_vars") or None,
                     s.get("work_dir") or "",
                     int(bool(s.get("fail_on_common", 0)))),
                )
                new_sid = cur.lastrowid
                path_to_id[spath] = new_sid
                for i, pr in enumerate(s.get("presets", [])):
                    conn.execute(
                        "INSERT INTO script_param_presets (script_id, label, params, sort_order) "
                        "VALUES (?, ?, ?, ?)",
                        (new_sid, pr.get("label", ""), pr.get("params", ""), i),
                    )
                for i, pattern in enumerate(s.get("failure_patterns") or []):
                    conn.execute(
                        "INSERT INTO failure_rules (script_id, pattern, sort_order) "
                        "VALUES (?, ?, ?)",
                        (new_sid, pattern, i),
                    )
                old_keys = old_secret_keys.get(_identity(s), {})
                for name in _usable_secret_names(s.get("secrets")):
                    conn.execute(
                        "INSERT INTO script_secrets (script_id, name, secret_key) "
                        "VALUES (?, ?, ?)",
                        (new_sid, name, old_keys.get(name.upper()) or uuid4().hex),
                    )
                added += 1

            # Import pipelines
            for p in pipelines:
                p_name  = p["name"]
                p_group = p.get("group_name", "")
                _ensure_group(p_group)
                if not replace and conn.execute(
                    "SELECT id FROM pipelines WHERE name=? AND group_name=?",
                    (p_name, p_group),
                ).fetchone():
                    continue
                max_ord = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), -1) FROM pipelines WHERE group_name=?",
                    (p_group,),
                ).fetchone()[0]
                cur = conn.execute(
                    "INSERT INTO pipelines (name, group_name, sort_order) VALUES (?, ?, ?)",
                    (p_name, p_group, p.get("sort_order", max_ord + 1)),
                )
                p_id = cur.lastrowid
                for i, step in enumerate(p.get("steps", [])):
                    sid = path_to_id.get(step.get("script_path"))
                    if sid:
                        # Anything but the one known alternative becomes 'after'.
                        # trigger_mode is NOT NULL, and a stray value would make
                        # the step neither sequential nor concurrent at runtime.
                        mode = (TRIGGER_WITH if step.get("trigger_mode") == TRIGGER_WITH
                                else TRIGGER_AFTER)
                        on_fail = (FAIL_CONTINUE
                                   if step.get("on_failure") == FAIL_CONTINUE
                                   else FAIL_STOP)
                        when = step.get("run_when")
                        when = (when if when in (WHEN_ON_SUCCESS, WHEN_ON_FAILURE)
                                else WHEN_ALWAYS)
                        try:
                            retries = max(0, int(step.get("retries") or 0))
                        except (TypeError, ValueError):
                            retries = 0
                        conn.execute(
                            "INSERT INTO pipeline_steps "
                            "(pipeline_id, script_id, step_order, params_override, "
                            " trigger_mode, on_failure, retries, run_when) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (p_id, sid, i * 10,
                             step.get("params_override"), mode,
                             on_fail, retries, when),
                        )
                # A hand-edited or reordered file could leave a leading 'with',
                # which has no previous step to run alongside.
                self._normalize_first_step(conn, p_id)
                _insert_pipeline_params(conn, p_id,
                                        pipelineparams.clean(p.get("params")))

            conn.commit()
        return added, skipped

    def mark_run(self, script_id: int):
        with self._connect() as conn:
            conn.execute(
                "UPDATE scripts SET last_run_at=?, last_run_status=NULL WHERE id=?",
                (datetime.now().isoformat(timespec="seconds"), script_id),
            )
            conn.commit()

    def mark_run_status(self, script_id: int, status: str):
        with self._connect() as conn:
            conn.execute(
                "UPDATE scripts SET last_run_status=? WHERE id=?",
                (status, script_id),
            )
            conn.commit()

    def set_favorite_script(self, script_id: int, fav: bool) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE scripts SET is_favorite=? WHERE id=?", (1 if fav else 0, script_id))

    def set_favorite_pipeline(self, pipeline_id: int, fav: bool) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE pipelines SET is_favorite=? WHERE id=?", (1 if fav else 0, pipeline_id))

    # ---- schedules -------------------------------------------------------

    def add_schedule(self, kind: str, *, script_id: int | None = None,
                     pipeline_id: int | None = None, spec_type: str,
                     spec: str, catch_up: str = "once",
                     enabled: bool = False, next_run_at=None) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO schedules (kind, script_id, pipeline_id, spec_type, "
                "spec, enabled, catch_up, next_run_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (kind, script_id, pipeline_id, spec_type, spec,
                 1 if enabled else 0, catch_up, _iso(next_run_at),
                 datetime.now().isoformat(timespec="seconds")),
            )
            conn.commit()
            return cur.lastrowid

    def update_schedule(self, schedule_id: int, *, spec_type: str, spec: str,
                        catch_up: str, enabled: bool, next_run_at=None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE schedules SET spec_type=?, spec=?, catch_up=?, enabled=?, "
                "next_run_at=? WHERE id=?",
                (spec_type, spec, catch_up, 1 if enabled else 0,
                 _iso(next_run_at), schedule_id),
            )
            conn.commit()

    def delete_schedule(self, schedule_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM schedules WHERE id=?", (schedule_id,))
            conn.commit()

    def get_schedule(self, *, script_id: int | None = None,
                     pipeline_id: int | None = None):
        """The schedule for one item, or None. An item carries at most one."""
        rows = self.list_schedules(script_id=script_id, pipeline_id=pipeline_id)
        return rows[0] if rows else None

    def list_schedules(self, *, script_id: int | None = None,
                       pipeline_id: int | None = None,
                       enabled_only: bool = False) -> list:
        """(id, kind, script_id, pipeline_id, spec_type, spec, enabled,
        catch_up, next_run_at, last_run_at, created_at)."""
        sql = ("SELECT id, kind, script_id, pipeline_id, spec_type, spec, "
               "enabled, catch_up, next_run_at, last_run_at, created_at "
               "FROM schedules")
        where, args = [], []
        if script_id is not None:
            where.append("script_id=?")
            args.append(script_id)
        if pipeline_id is not None:
            where.append("pipeline_id=?")
            args.append(pipeline_id)
        if enabled_only:
            where.append("enabled=1")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id ASC"
        with self._connect() as conn:
            return conn.execute(sql, args).fetchall()

    def due_schedules(self, now) -> list:
        """Enabled schedules whose next_run_at has passed, or is unset.

        A NULL next_run_at is included so a schedule enabled without one gets
        scheduled on the next tick rather than sitting inert forever.
        """
        with self._connect() as conn:
            return conn.execute(
                "SELECT id, kind, script_id, pipeline_id, spec_type, spec, "
                "enabled, catch_up, next_run_at, last_run_at, created_at "
                "FROM schedules WHERE enabled=1 AND "
                "(next_run_at IS NULL OR next_run_at <= ?) ORDER BY id ASC",
                (_iso(now),),
            ).fetchall()

    def mark_schedule_fired(self, schedule_id: int, next_run_at,
                            last_run_at=None) -> None:
        with self._connect() as conn:
            if last_run_at is None:
                conn.execute("UPDATE schedules SET next_run_at=? WHERE id=?",
                             (_iso(next_run_at), schedule_id))
            else:
                conn.execute(
                    "UPDATE schedules SET next_run_at=?, last_run_at=? WHERE id=?",
                    (_iso(next_run_at), _iso(last_run_at), schedule_id))
            conn.commit()

    def set_schedule_enabled(self, schedule_id: int, enabled: bool) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE schedules SET enabled=? WHERE id=?",
                         (1 if enabled else 0, schedule_id))
            conn.commit()

    def scheduled_ids(self) -> tuple:
        """(script_ids, pipeline_ids) carrying an enabled schedule.

        Fetched once per card refresh, so the badge costs one query for the
        whole list rather than one per card.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT script_id, pipeline_id FROM schedules WHERE enabled=1"
            ).fetchall()
        return ({r[0] for r in rows if r[0] is not None},
                {r[1] for r in rows if r[1] is not None})

    def add_trigger(self, kind: str, *, script_id: int | None = None,
                    pipeline_id: int | None = None, folder: str,
                    rule: str = "skip", enabled: bool = False) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO triggers (kind, script_id, pipeline_id, folder, rule, "
                "enabled, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (kind, script_id, pipeline_id, folder, rule, 1 if enabled else 0,
                 datetime.now().isoformat(timespec="seconds")),
            )
            conn.commit()
            return cur.lastrowid

    def update_trigger(self, trigger_id: int, *, folder: str, rule: str,
                       enabled: bool) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE triggers SET folder=?, rule=?, enabled=? WHERE id=?",
                         (folder, rule, 1 if enabled else 0, trigger_id))
            conn.commit()

    def delete_trigger(self, trigger_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM triggers WHERE id=?", (trigger_id,))
            conn.commit()

    def get_trigger(self, *, script_id: int | None = None,
                    pipeline_id: int | None = None):
        """The trigger for one item, or None. An item carries at most one."""
        rows = self.list_triggers(script_id=script_id, pipeline_id=pipeline_id)
        return rows[0] if rows else None

    def list_triggers(self, *, script_id: int | None = None,
                      pipeline_id: int | None = None,
                      enabled_only: bool = False) -> list:
        """(id, kind, script_id, pipeline_id, folder, rule, enabled, created_at)."""
        sql = ("SELECT id, kind, script_id, pipeline_id, folder, rule, enabled, "
               "created_at FROM triggers")
        where, args = [], []
        if script_id is not None:
            where.append("script_id=?")
            args.append(script_id)
        if pipeline_id is not None:
            where.append("pipeline_id=?")
            args.append(pipeline_id)
        if enabled_only:
            where.append("enabled=1")
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._connect() as conn:
            return conn.execute(sql + " ORDER BY id ASC", args).fetchall()

    def set_trigger_enabled(self, trigger_id: int, enabled: bool) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE triggers SET enabled=? WHERE id=?",
                         (1 if enabled else 0, trigger_id))
            conn.commit()

    # ---- run history -----------------------------------------------------

    def record_run(self, kind: str, *, name: str, started_at, finished_at=None,
                   script_id: int | None = None, pipeline_id: int | None = None,
                   status: str | None = None, exit_code: int | None = None,
                   step_index: int | None = None,
                   trigger_source: str = SOURCE_MANUAL,
                   failed_by: dict | None = None,
                   output_key: str | None = None) -> int:
        """Append one completed run. Returns its row id.

        Timestamps accept a datetime or an ISO string; storing seconds-
        resolution ISO keeps them sortable as text, like every other timestamp
        in this schema. ``failed_by`` is the failure pattern that failed it.
        """
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO runs (script_id, pipeline_id, kind, name, started_at, "
                "finished_at, status, exit_code, step_index, trigger_source, failed_by, "
                "output_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (script_id, pipeline_id, kind, name or "",
                 _iso(started_at), _iso(finished_at), status,
                 None if exit_code is None else int(exit_code),
                 step_index, trigger_source,
                 None if failed_by is None else failurepatterns.to_json(failed_by),
                 output_key),
            )
            conn.commit()
            return cur.lastrowid

    def run_failures(self, run_ids) -> dict[int, dict]:
        """{run id: why a failure pattern failed it}, for the runs that have one."""
        ids = [int(i) for i in run_ids]
        if not ids:
            return {}
        found: dict[int, dict] = {}
        with self._connect() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                rows = conn.execute(
                    f"SELECT id, failed_by FROM runs WHERE id IN "
                    f"({','.join('?' * len(chunk))}) AND failed_by IS NOT NULL",
                    chunk).fetchall()
                for run_id, text in rows:
                    reason = failurepatterns.from_json(text)
                    if reason is not None:
                        found[run_id] = reason
        return found

    def run_outputs(self, run_ids) -> dict[int, str]:
        ids = [int(i) for i in run_ids]
        found: dict[int, str] = {}
        if not ids:
            return found
        with self._connect() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                found.update(conn.execute(
                    f"SELECT id, output_key FROM runs WHERE id IN "
                    f"({','.join('?' * len(chunk))}) AND output_key IS NOT NULL",
                    chunk).fetchall())
        return found

    def list_runs(self, *, script_id: int | None = None,
                  pipeline_id: int | None = None, kinds: tuple | None = None,
                  limit: int = 50, statuses: tuple | None = None) -> list:
        """Most recent runs first: (id, script_id, pipeline_id, kind, name,
        started_at, finished_at, status, exit_code, step_index, trigger_source).

        script_id and pipeline_id narrow the list; passing neither returns the
        whole history.
        """
        sql = ("SELECT id, script_id, pipeline_id, kind, name, started_at, "
               "finished_at, status, exit_code, step_index, trigger_source FROM runs")
        where, args = [], []
        if script_id is not None:
            where.append("script_id=?")
            args.append(script_id)
        if pipeline_id is not None:
            where.append("pipeline_id=?")
            args.append(pipeline_id)
        if kinds:
            where.append(f"kind IN ({','.join('?' * len(kinds))})")
            args.extend(kinds)
        if statuses:
            where.append(f"status IN ({','.join('?' * len(statuses))})")
            args.extend(statuses)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY started_at DESC, id DESC LIMIT ?"
        args.append(max(1, int(limit)))
        with self._connect() as conn:
            return conn.execute(sql, args).fetchall()

    def last_pipeline_status(self) -> dict:
        """{pipeline_id: status} from each pipeline's most recent run.

        Pipelines have no last_run_status column of their own -- scripts do,
        but a pipeline's outcome only exists in the history table. Fetched as
        one query per card refresh rather than one per card.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT pipeline_id, status FROM runs r WHERE kind=? "
                "AND pipeline_id IS NOT NULL AND started_at = ("
                "  SELECT MAX(started_at) FROM runs WHERE kind=r.kind "
                "  AND pipeline_id=r.pipeline_id)",
                (RUN_PIPELINE,),
            ).fetchall()
        return {pid: status for pid, status in rows if pid is not None}

    def prune_runs(self, days: int) -> int:
        """Drop history older than `days`; returns the number removed.

        days <= 0 disables pruning rather than deleting everything — an
        off-by-one here would silently destroy the user's whole history.
        """
        days = int(days)
        if days <= 0:
            return 0
        cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        return self._delete_runs("started_at < ?", (cutoff,))

    def clear_runs(self, *, script_id: int | None = None,
                   pipeline_id: int | None = None) -> int:
        """Delete history for one item, or all of it when given neither."""
        if script_id is not None:
            return self._delete_runs("script_id=?", (script_id,))
        if pipeline_id is not None:
            return self._delete_runs("pipeline_id=?", (pipeline_id,))
        return self._delete_runs("1")

    def _delete_runs(self, where: str, args: tuple = ()) -> int:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            keys = self._output_keys(conn, where, args)
            removed = conn.execute(f"DELETE FROM runs WHERE {where}", args).rowcount
            keys -= self._output_keys(conn)
            conn.commit()
        if self.runs_dir is not None:
            runoutput.remove(self.runs_dir, keys)
        return removed

    @staticmethod
    def _output_keys(conn, where: str = "1", args: tuple = ()) -> set[str]:
        return {r[0] for r in conn.execute(
            "SELECT DISTINCT output_key FROM runs WHERE output_key IS NOT NULL "
            f"AND ({where})", args)}

    def sweep_outputs(self) -> int:
        if self.runs_dir is None:
            return 0
        with self._connect() as conn:
            keep = self._output_keys(conn)
        return runoutput.sweep(self.runs_dir, keep, datetime.now())

    def set_script_color(self, script_id: int, color: str | None) -> None:
        """Set (or clear, with None) a script's card-label highlight key."""
        with self._connect() as conn:
            conn.execute("UPDATE scripts SET label_color=? WHERE id=?",
                         (color or None, script_id))
            conn.commit()

    def set_pipeline_color(self, pipeline_id: int, color: str | None) -> None:
        """Set (or clear, with None) a pipeline's card-label highlight key."""
        with self._connect() as conn:
            conn.execute("UPDATE pipelines SET label_color=? WHERE id=?",
                         (color or None, pipeline_id))
            conn.commit()

    def list_all(self):
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT id, name, path, params, interpreter, created_at, last_run_at, last_run_status, group_name, "
                "COALESCE(temp_param, 0), COALESCE(is_favorite, 0), label_color "
                "FROM scripts "
                "ORDER BY CASE WHEN COALESCE(group_name,'')='' THEN 1 ELSE 0 END, "
                "group_name ASC, order_index ASC, id ASC"
            )
            return cur.fetchall()

    def script_work_dirs(self) -> dict[int, str]:
        """script id -> working folder, for the scripts that set one. Apart
        from `list_all` so that row's pinned width does not grow."""
        with self._connect() as conn:
            return {r[0]: r[1] for r in conn.execute(
                "SELECT id, work_dir FROM scripts "
                "WHERE COALESCE(TRIM(work_dir),'') <> ''")}

    def list_groups(self) -> list[str]:
        with self._connect() as conn:
            cur = conn.execute("SELECT name FROM groups ORDER BY sort_order ASC, id ASC")
            return [r[0] for r in cur.fetchall()]

    def list_groups_with_meta(self) -> list[tuple[str, str]]:
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT name, COALESCE(base_dir, '') FROM groups ORDER BY sort_order ASC, id ASC"
            )
            return [(r[0], r[1]) for r in cur.fetchall()]

    def get_group_base_dir(self, name: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(base_dir, '') FROM groups WHERE name=?", (name,)
            ).fetchone()
            return row[0] if row else ""

    def set_group_base_dir(self, name: str, new_dir: str) -> tuple[int, list[str]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(base_dir, '') FROM groups WHERE name=?", (name,)
            ).fetchone()
            old_dir = row[0] if row else ""

            remapped = 0
            untouched = []

            if old_dir:
                norm_old = os.path.normcase(os.path.normpath(old_dir))
                scripts = conn.execute(
                    "SELECT id, path FROM scripts WHERE COALESCE(group_name,'')=?", (name,)
                ).fetchall()
                norm_new = os.path.normcase(os.path.normpath(new_dir)) if new_dir else ""
                for sid, spath in scripts:
                    norm_path = os.path.normcase(os.path.normpath(spath))
                    if norm_path == norm_old or norm_path.startswith(norm_old + os.sep):
                        if new_dir:
                            if norm_path == norm_new or norm_path.startswith(norm_new + os.sep):
                                continue  # already inside new_dir, no remap needed
                            rel = os.path.relpath(spath, old_dir)
                            new_path = os.path.join(new_dir, rel)
                        else:
                            new_path = spath
                        conn.execute("UPDATE scripts SET path=? WHERE id=?", (new_path, sid))
                        remapped += 1
                    else:
                        untouched.append(spath)

                if new_dir:
                    # Decided apart from the path: a script outside the old
                    # base can still run from inside it, and vice versa.
                    wdirs = conn.execute(
                        "SELECT id, work_dir FROM scripts "
                        "WHERE COALESCE(group_name,'')=? AND COALESCE(work_dir,'')!=''",
                        (name,)).fetchall()
                    for sid, wdir in wdirs:
                        norm_w = os.path.normcase(os.path.normpath(wdir))
                        if not (norm_w == norm_old or norm_w.startswith(norm_old + os.sep)):
                            continue
                        if norm_w == norm_new or norm_w.startswith(norm_new + os.sep):
                            continue
                        rel = os.path.relpath(wdir, old_dir)
                        new_w = new_dir if rel == "." else os.path.join(new_dir, rel)
                        conn.execute("UPDATE scripts SET work_dir=? WHERE id=?", (new_w, sid))
                        remapped += 1

            conn.execute("UPDATE groups SET base_dir=? WHERE name=?", (new_dir, name))
            conn.commit()
            return remapped, untouched

    def create_group(self, name: str, base_dir: str = ""):
        with self._connect() as conn:
            max_order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM groups").fetchone()[0]
            conn.execute("INSERT OR IGNORE INTO groups (name, sort_order, base_dir) VALUES (?, ?, ?)",
                         (name, max_order + 1, base_dir))
            conn.commit()

    def reorder_groups(self, names: list[str]):
        with self._connect() as conn:
            for i, name in enumerate(names):
                conn.execute("UPDATE groups SET sort_order=? WHERE name=?", (i, name))
            conn.commit()

    def rename_group(self, old: str, new: str):
        with self._connect() as conn:
            conn.execute("UPDATE groups SET name=? WHERE name=?", (new, old))
            conn.execute("UPDATE scripts SET group_name=? WHERE group_name=?", (new, old))
            conn.execute("UPDATE pipelines SET group_name=? WHERE group_name=?", (new, old))
            conn.commit()

    def delete_group(self, name: str):
        with self._connect() as conn:
            conn.execute("DELETE FROM groups WHERE name=?", (name,))
            conn.execute("UPDATE scripts SET group_name='' WHERE group_name=?", (name,))
            conn.execute("UPDATE pipelines SET group_name='' WHERE group_name=?", (name,))
            conn.commit()

    def clone_group(self, source: str, new_name: str) -> tuple[int, int]:
        """Copy a group with its scripts, pipelines, steps and presets.

        Everything that defines an item comes along, including `detached` --
        a cloned launcher that lost that flag would block its pipeline, which
        is the behaviour issue #5 existed to remove. Only run history is left
        behind: the copy has not run yet.
        """
        with self._connect() as conn:
            max_order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM groups").fetchone()[0]
            src_base = conn.execute(
                "SELECT COALESCE(base_dir, '') FROM groups WHERE name=?", (source,)
            ).fetchone()
            src_base_dir = src_base[0] if src_base else ""
            conn.execute(
                "INSERT OR IGNORE INTO groups (name, sort_order, base_dir) VALUES (?, ?, ?)",
                (new_name, max_order + 1, src_base_dir),
            )
            now = datetime.now().isoformat(timespec="seconds")
            source_scripts = conn.execute(
                "SELECT id, name, path, params, interpreter, order_index, "
                "COALESCE(temp_param, 0), env_vars, COALESCE(work_dir, ''), "
                "COALESCE(detached, 0), COALESCE(is_favorite, 0), label_color, "
                "COALESCE(fail_on_common, 0) "
                "FROM scripts WHERE group_name=?",
                (source,),
            ).fetchall()
            id_map: dict[int, int] = {}
            for (old_id, s_name, path, params, interpreter, order_index,
                 temp_param, env_vars, work_dir, detached, is_favorite,
                 label_color, fail_on_common) in source_scripts:
                cur = conn.execute(
                    "INSERT INTO scripts (name, path, params, interpreter, created_at, "
                    "last_run_at, last_run_status, order_index, group_name, temp_param, "
                    "env_vars, work_dir, detached, is_favorite, label_color, "
                    "fail_on_common) "
                    "VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (s_name, path, params, interpreter, now, order_index, new_name,
                     temp_param, env_vars, work_dir, detached, is_favorite,
                     label_color, fail_on_common),
                )
                new_id = cur.lastrowid
                id_map[old_id] = new_id
                conn.execute(
                    "INSERT INTO failure_rules (script_id, pattern, sort_order) "
                    "SELECT ?, pattern, sort_order FROM failure_rules WHERE script_id=? "
                    "ORDER BY sort_order ASC, id ASC",
                    (new_id, old_id),
                )
                conn.execute(
                    "INSERT INTO script_secrets (script_id, name, secret_key) "
                    "SELECT ?, name, secret_key FROM script_secrets WHERE script_id=?",
                    (new_id, old_id),
                )
                presets = conn.execute(
                    "SELECT label, params, sort_order FROM script_param_presets "
                    "WHERE script_id=? ORDER BY sort_order ASC, id ASC",
                    (old_id,),
                ).fetchall()
                for label, preset_params, sort_order in presets:
                    conn.execute(
                        "INSERT INTO script_param_presets (script_id, label, params, sort_order) "
                        "VALUES (?, ?, ?, ?)",
                        (new_id, label, preset_params, sort_order),
                    )
            source_pipelines = conn.execute(
                "SELECT id, name, sort_order, COALESCE(is_favorite, 0), label_color "
                "FROM pipelines WHERE group_name=?",
                (source,),
            ).fetchall()
            for old_pipe_id, p_name, sort_order, p_fav, p_color in source_pipelines:
                cur = conn.execute(
                    "INSERT INTO pipelines (name, group_name, sort_order, "
                    "is_favorite, label_color) VALUES (?, ?, ?, ?, ?)",
                    (p_name, new_name, sort_order, p_fav, p_color),
                )
                new_pipe_id = cur.lastrowid
                steps = conn.execute(
                    "SELECT script_id, step_order, params_override, trigger_mode, "
                    "on_failure, retries, run_when FROM pipeline_steps "
                    "WHERE pipeline_id=? ORDER BY step_order ASC, id ASC",
                    (old_pipe_id,),
                ).fetchall()
                for (script_id, step_order, params_override, trigger_mode,
                     on_failure, retries, run_when) in steps:
                    new_script_id = id_map.get(script_id, script_id)
                    conn.execute(
                        "INSERT INTO pipeline_steps (pipeline_id, script_id, step_order, "
                        "params_override, trigger_mode, on_failure, retries, run_when) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (new_pipe_id, new_script_id, step_order, params_override,
                         trigger_mode, on_failure, retries, run_when),
                    )
                _copy_pipeline_params(conn, old_pipe_id, new_pipe_id)
            conn.commit()
            return len(source_scripts), len(source_pipelines)

    def pipeline_identity(self, pipeline_id: int) -> tuple[str, str] | None:
        """(name, group) of a pipeline, or None if it is gone."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT name, COALESCE(group_name, '') FROM pipelines WHERE id=?",
                (pipeline_id,),
            ).fetchone()
        return (row[0], row[1]) if row else None

    def copy_pipeline_to_group(self, pipeline_id: int, group_name: str,
                               script_map: dict, name: str) -> int:
        """Copy a pipeline into ``group_name`` as ``name``, its steps pointed at
        ``script_map[old script id]`` (unmapped scripts are kept as they are).

        Every step field comes along, as in clone_pipeline: a step that lost
        its params_override or policy would run differently from its source.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(is_favorite, 0), label_color FROM pipelines WHERE id=?",
                (pipeline_id,),
            ).fetchone()
            if not row:
                raise ValueError(f"Pipeline {pipeline_id} not found")
            is_favorite, label_color = row
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM pipelines WHERE group_name=?",
                (group_name,),
            ).fetchone()[0]
            new_id = conn.execute(
                "INSERT INTO pipelines (name, group_name, sort_order, is_favorite, "
                "label_color) VALUES (?, ?, ?, ?, ?)",
                (name, group_name, max_order + 1, is_favorite, label_color),
            ).lastrowid
            steps = conn.execute(
                "SELECT script_id, step_order, params_override, trigger_mode, "
                "on_failure, retries, run_when FROM pipeline_steps "
                "WHERE pipeline_id=? ORDER BY step_order ASC, id ASC",
                (pipeline_id,),
            ).fetchall()
            for (script_id, step_order, params_override, trigger_mode,
                 on_failure, retries, run_when) in steps:
                conn.execute(
                    "INSERT INTO pipeline_steps (pipeline_id, script_id, step_order, "
                    "params_override, trigger_mode, on_failure, retries, run_when) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (new_id, script_map.get(script_id, script_id), step_order,
                     params_override, trigger_mode, on_failure, retries, run_when),
                )
            _copy_pipeline_params(conn, pipeline_id, new_id)
            conn.commit()
            return new_id

    def list_param_presets(self, script_id: int) -> list:
        with self._connect() as conn:
            return conn.execute(
                "SELECT id, label, params FROM script_param_presets "
                "WHERE script_id=? ORDER BY sort_order ASC, id ASC",
                (script_id,),
            ).fetchall()

    def replace_param_presets(self, script_id: int, presets: list):
        """Replace all presets for script_id. presets = [(label, params), ...]"""
        with self._connect() as conn:
            conn.execute("DELETE FROM script_param_presets WHERE script_id=?", (script_id,))
            for i, (label, params) in enumerate(presets):
                conn.execute(
                    "INSERT INTO script_param_presets (script_id, label, params, sort_order) "
                    "VALUES (?, ?, ?, ?)",
                    (script_id, label, params, i),
                )
            conn.commit()

    def failure_rules(self, script_id: int) -> tuple[list[str], bool]:
        """A script's own failure patterns in order, and whether it also uses
        the common set."""
        with self._connect() as conn:
            patterns = [r[0] for r in conn.execute(
                "SELECT pattern FROM failure_rules WHERE script_id=? "
                "ORDER BY sort_order ASC, id ASC", (script_id,))]
            row = conn.execute("SELECT COALESCE(fail_on_common, 0) FROM scripts "
                               "WHERE id=?", (script_id,)).fetchone()
        return patterns, bool(row[0]) if row else False

    def set_failure_rules(self, script_id: int, patterns, use_common: bool) -> None:
        """Replace a script's failure patterns and its common-set tick."""
        with self._connect() as conn:
            conn.execute("DELETE FROM failure_rules WHERE script_id=?", (script_id,))
            for i, pattern in enumerate(patterns):
                conn.execute("INSERT INTO failure_rules (script_id, pattern, sort_order) "
                             "VALUES (?, ?, ?)", (script_id, pattern, i))
            conn.execute("UPDATE scripts SET fail_on_common=? WHERE id=?",
                         (1 if use_common else 0, script_id))
            conn.commit()

    def script_secrets(self, script_id: int) -> dict[str, str]:
        """The secrets a script refers to: variable name -> key in the store."""
        with self._connect() as conn:
            return dict(conn.execute(
                "SELECT name, secret_key FROM script_secrets WHERE script_id=? "
                "ORDER BY name", (script_id,)).fetchall())

    def set_script_secret(self, script_id: int, name: str, key: str) -> None:
        """Point ``name``, in whatever case it was written, at ``key``."""
        with self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO script_secrets (script_id, name, secret_key) "
                         "VALUES (?, ?, ?)", (script_id, name, key))
            conn.commit()

    def remove_script_secret(self, script_id: int, name: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM script_secrets WHERE script_id=? AND name=?",
                         (script_id, name))
            conn.commit()

    def secret_references(self) -> list[tuple[int, str, str, str]]:
        with self._connect() as conn:
            return conn.execute(
                "SELECT s.id, s.name, x.name, x.secret_key FROM script_secrets x "
                "JOIN scripts s ON s.id = x.script_id ORDER BY s.id, x.name").fetchall()

    def create_pipeline(self, name: str, group_name: str) -> int:
        with self._connect() as conn:
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM pipelines WHERE group_name=?", (group_name,)
            ).fetchone()[0]
            cur = conn.execute(
                "INSERT INTO pipelines (name, group_name, sort_order) VALUES (?, ?, ?)",
                (name, group_name, max_order + 1),
            )
            conn.commit()
            return cur.lastrowid

    def clone_pipeline(self, pipeline_id: int) -> int:
        """Copy a pipeline, its steps, and everything that defines them.

        A clone differs from its source only in name and id. That includes the
        per-step params_override -- omitting it produced a copy that looked
        right in the editor and ran with the wrong arguments.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT name, group_name, COALESCE(is_favorite, 0), label_color "
                "FROM pipelines WHERE id=?", (pipeline_id,)
            ).fetchone()
            if not row:
                raise ValueError(f"Pipeline {pipeline_id} not found")
            name, group_name, is_favorite, label_color = row
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM pipelines WHERE group_name=?",
                (group_name,),
            ).fetchone()[0]
            cur = conn.execute(
                "INSERT INTO pipelines (name, group_name, sort_order, "
                "is_favorite, label_color) VALUES (?, ?, ?, ?, ?)",
                (f"{name} (copy)", group_name, max_order + 1,
                 is_favorite, label_color),
            )
            new_id = cur.lastrowid
            steps = conn.execute(
                "SELECT script_id, step_order, params_override, trigger_mode, "
                "on_failure, retries, run_when FROM pipeline_steps "
                "WHERE pipeline_id=? ORDER BY step_order ASC, id ASC",
                (pipeline_id,),
            ).fetchall()
            for (script_id, step_order, params_override, trigger_mode,
                 on_failure, retries, run_when) in steps:
                conn.execute(
                    "INSERT INTO pipeline_steps (pipeline_id, script_id, step_order, "
                    "params_override, trigger_mode, on_failure, retries, run_when) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (new_id, script_id, step_order, params_override, trigger_mode,
                     on_failure, retries, run_when),
                )
            _copy_pipeline_params(conn, pipeline_id, new_id)
            conn.commit()
            return new_id

    def delete_pipeline(self, pipeline_id: int):
        with self._connect() as conn:
            conn.execute("DELETE FROM schedules WHERE kind='pipeline' AND pipeline_id=?",
                         (pipeline_id,))
            conn.execute("DELETE FROM triggers WHERE kind='pipeline' AND pipeline_id=?",
                         (pipeline_id,))
            conn.execute("DELETE FROM pipeline_steps WHERE pipeline_id=?", (pipeline_id,))
            conn.execute("DELETE FROM pipeline_params WHERE pipeline_id=?", (pipeline_id,))
            conn.execute("DELETE FROM pipelines WHERE id=?", (pipeline_id,))
            conn.commit()

    def rename_pipeline(self, pipeline_id: int, name: str):
        with self._connect() as conn:
            conn.execute("UPDATE pipelines SET name=? WHERE id=?", (name, pipeline_id))
            conn.commit()

    def pipeline_params(self, pipeline_id: int) -> list[tuple[str, str]]:
        """A pipeline's parameters in order, as (name, default)."""
        with self._connect() as conn:
            return conn.execute(
                "SELECT name, default_value FROM pipeline_params "
                "WHERE pipeline_id=? ORDER BY sort_order ASC, id ASC",
                (pipeline_id,),
            ).fetchall()

    def set_pipeline_params(self, pipeline_id: int, params) -> None:
        """Replace a pipeline's parameters. params = [(name, default), ...]"""
        with self._connect() as conn:
            conn.execute("DELETE FROM pipeline_params WHERE pipeline_id=?", (pipeline_id,))
            _insert_pipeline_params(conn, pipeline_id, params)
            conn.commit()

    def list_pipelines(self, group_name: str) -> list:
        with self._connect() as conn:
            return conn.execute(
                "SELECT id, name, COALESCE(is_favorite, 0), label_color FROM pipelines "
                "WHERE group_name=? ORDER BY sort_order ASC, id ASC",
                (group_name,),
            ).fetchall()

    def group_match_counts(self, query: str) -> list[tuple[str, int]]:
        """(group_name, count) for each group containing a script or pipeline
        whose name matches `query` (case-insensitive substring); count is the
        total matching scripts + pipelines in that group. Group sort order with
        the ungrouped bucket ('') last. Blank query returns []. The LIKE pattern
        is escaped so '%'/'_' behave as literals, matching the plain-substring
        search used by the UI filter."""
        q = (query or "").strip().lower()
        if not q:
            return []
        esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{esc}%"
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT g, SUM(c) FROM ("
                "  SELECT COALESCE(group_name, '') AS g, COUNT(*) AS c FROM scripts "
                "  WHERE LOWER(name) LIKE ? ESCAPE '\\' GROUP BY g "
                "  UNION ALL "
                "  SELECT COALESCE(group_name, '') AS g, COUNT(*) AS c FROM pipelines "
                "  WHERE LOWER(name) LIKE ? ESCAPE '\\' GROUP BY g"
                ") GROUP BY g",
                (like, like),
            ).fetchall()
        counts = {r[0]: r[1] for r in rows}
        ordered = [(g, counts[g]) for g in self.list_groups() if g in counts]
        if "" in counts:
            ordered.append(("", counts[""]))
        return ordered

    def groups_with_match(self, query: str) -> list[str]:
        """Group names containing a script or pipeline matching `query`, in the
        same order as group_match_counts (ungrouped last). Blank query → []."""
        return [g for g, _ in self.group_match_counts(query)]

    def list_pipeline_steps(self, pipeline_id: int) -> list:
        """Returns (step_id, script_id, name, path, params, interpreter,
        params_override, trigger_mode, env_vars, work_dir, on_failure, retries,
        run_when, detached).

        env_vars/work_dir come from the script, not the step: a step inherits
        its script's execution environment and has no override of its own. So
        does detached -- a launcher step is released once it has started rather
        than waited on, so a first step that just opens an app doesn't hold the
        rest of the pipeline.

        Consumers must slice this row (row[:N]) rather than unpack it whole --
        it has grown three times, and each time a fixed-arity unpack broke.
        TestRowWidthsArePinned guards the width."""
        with self._connect() as conn:
            return conn.execute(
                "SELECT ps.id, s.id, s.name, s.path, s.params, s.interpreter, "
                "ps.params_override, ps.trigger_mode, "
                "s.env_vars, COALESCE(s.work_dir, ''), "
                "ps.on_failure, ps.retries, ps.run_when, "
                "COALESCE(s.detached, 0) "
                "FROM pipeline_steps ps JOIN scripts s ON s.id = ps.script_id "
                "WHERE ps.pipeline_id=? ORDER BY ps.step_order ASC, ps.id ASC",
                (pipeline_id,),
            ).fetchall()

    def set_step_policy(self, step_id: int, *, on_failure: str | None = None,
                        retries: int | None = None,
                        run_when: str | None = None) -> None:
        """Set any of a step's failure-handling fields; None leaves one alone.

        Values are clamped to the known set rather than trusted: these columns
        are NOT NULL and drive branching in handle_step_done, where an
        unrecognised value would mean a step that is neither one thing nor the
        other at runtime.
        """
        updates: list[str] = []
        args: list = []          # mixed str/int SQL parameters
        if on_failure is not None:
            updates.append("on_failure=?")
            args.append(FAIL_CONTINUE if on_failure == FAIL_CONTINUE else FAIL_STOP)
        if retries is not None:
            updates.append("retries=?")
            args.append(max(0, int(retries)))
        if run_when is not None:
            updates.append("run_when=?")
            args.append(run_when if run_when in
                        (WHEN_ON_SUCCESS, WHEN_ON_FAILURE) else WHEN_ALWAYS)
        if not updates:
            return
        args.append(step_id)
        with self._connect() as conn:
            conn.execute(f"UPDATE pipeline_steps SET {', '.join(updates)} WHERE id=?",
                         args)
            conn.commit()

    def set_step_trigger_mode(self, step_id: int, mode: str):
        """Set one step's start rule; the pipeline's first step is always 'after'."""
        with self._connect() as conn:
            conn.execute("UPDATE pipeline_steps SET trigger_mode=? WHERE id=?",
                         (mode if mode == TRIGGER_WITH else TRIGGER_AFTER, step_id))
            row = conn.execute("SELECT pipeline_id FROM pipeline_steps WHERE id=?",
                               (step_id,)).fetchone()
            if row:
                self._normalize_first_step(conn, row[0])
            conn.commit()

    def _normalize_first_step(self, conn, pipeline_id: int):
        """A step at position 1 can never be 'with' — there's no previous step
        to run alongside. Called wherever a step could be promoted into
        position 1: trigger-mode changes, removal, and reordering."""
        conn.execute(
            "UPDATE pipeline_steps SET trigger_mode='after' WHERE id = ("
            "  SELECT id FROM pipeline_steps WHERE pipeline_id=? "
            "  ORDER BY step_order ASC, id ASC LIMIT 1)",
            (pipeline_id,),
        )

    def update_pipeline_step_params(self, step_id: int, params_override):
        with self._connect() as conn:
            conn.execute("UPDATE pipeline_steps SET params_override=? WHERE id=?",
                         (params_override, step_id))
            conn.commit()

    def add_pipeline_step(self, pipeline_id: int, script_id: int) -> int:
        with self._connect() as conn:
            max_order = conn.execute(
                "SELECT COALESCE(MAX(step_order), -1) FROM pipeline_steps WHERE pipeline_id=?",
                (pipeline_id,),
            ).fetchone()[0]
            cur = conn.execute(
                "INSERT INTO pipeline_steps (pipeline_id, script_id, step_order) VALUES (?, ?, ?)",
                (pipeline_id, script_id, max_order + 1),
            )
            conn.commit()
            return cur.lastrowid

    def remove_pipeline_step(self, step_id: int):
        with self._connect() as conn:
            row = conn.execute("SELECT pipeline_id FROM pipeline_steps WHERE id=?",
                               (step_id,)).fetchone()
            conn.execute("DELETE FROM pipeline_steps WHERE id=?", (step_id,))
            if row:
                self._normalize_first_step(conn, row[0])
            conn.commit()

    def reorder_pipeline_steps(self, pipeline_id: int, ordered_step_ids: list[int]):
        with self._connect() as conn:
            for i, sid in enumerate(ordered_step_ids):
                conn.execute("UPDATE pipeline_steps SET step_order=? WHERE id=?", (i * 10, sid))
            self._normalize_first_step(conn, pipeline_id)
            conn.commit()

    def swap_order(self, id_a: int, id_b: int):
        with self._connect() as conn:
            oa = conn.execute("SELECT order_index FROM scripts WHERE id=?", (id_a,)).fetchone()[0]
            ob = conn.execute("SELECT order_index FROM scripts WHERE id=?", (id_b,)).fetchone()[0]
            conn.execute("UPDATE scripts SET order_index=? WHERE id=?", (ob, id_a))
            conn.execute("UPDATE scripts SET order_index=? WHERE id=?", (oa, id_b))
            conn.commit()

    def move_to_top(self, script_id: int):
        with self._connect() as conn:
            row = conn.execute("SELECT group_name FROM scripts WHERE id=?", (script_id,)).fetchone()
            grp = (row[0] or "") if row else ""
            min_order = conn.execute(
                "SELECT COALESCE(MIN(order_index), 0) FROM scripts WHERE COALESCE(group_name,'')=?", (grp,)
            ).fetchone()[0]
            conn.execute("UPDATE scripts SET order_index=? WHERE id=?", (min_order - 1, script_id))
            conn.commit()

    def reorder_script(self, script_id: int, group_name: str, before_id: int | None):
        """Place script_id before before_id within group_name (None = append at end)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM scripts WHERE COALESCE(group_name,'')=? AND id!=? "
                "ORDER BY order_index ASC, id ASC",
                (group_name, script_id),
            ).fetchall()
            ids = [r[0] for r in rows]
            if before_id is not None and before_id in ids:
                ids.insert(ids.index(before_id), script_id)
            else:
                ids.append(script_id)
            for i, sid in enumerate(ids):
                conn.execute("UPDATE scripts SET order_index=? WHERE id=?", (i * 10, sid))
            conn.commit()

    def move_to_group(self, script_id: int, new_group: str):
        """Move script to a different group, appended at the end."""
        with self._connect() as conn:
            max_order = conn.execute(
                "SELECT COALESCE(MAX(order_index), -1) FROM scripts WHERE COALESCE(group_name,'')=?",
                (new_group,),
            ).fetchone()[0]
            conn.execute(
                "UPDATE scripts SET group_name=?, order_index=? WHERE id=?",
                (new_group, max_order + 10, script_id),
            )
            conn.commit()

    def reorder_pipeline(self, pipeline_id: int, group_name: str, before_id: int | None):
        """Place pipeline_id before before_id within group_name (None = append at end)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM pipelines WHERE group_name=? AND id!=? "
                "ORDER BY sort_order ASC, id ASC",
                (group_name, pipeline_id),
            ).fetchall()
            ids = [r[0] for r in rows]
            if before_id is not None and before_id in ids:
                ids.insert(ids.index(before_id), pipeline_id)
            else:
                ids.append(pipeline_id)
            for i, pid in enumerate(ids):
                conn.execute("UPDATE pipelines SET sort_order=? WHERE id=?", (i * 10, pid))
            conn.commit()

    def move_pipeline_to_group(self, pipeline_id: int, new_group: str):
        """Move pipeline to a different group, appended at the end."""
        with self._connect() as conn:
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM pipelines WHERE group_name=?",
                (new_group,),
            ).fetchone()[0]
            conn.execute(
                "UPDATE pipelines SET group_name=?, sort_order=? WHERE id=?",
                (new_group, max_order + 10, pipeline_id),
            )
            conn.commit()

    def get(self, script_id: int):
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT id, name, path, params, interpreter, group_name, "
                "COALESCE(temp_param, 0), env_vars, COALESCE(work_dir, '') "
                "FROM scripts WHERE id=?",
                (script_id,),
            )
            return cur.fetchone()
