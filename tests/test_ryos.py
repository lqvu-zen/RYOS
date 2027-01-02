# -*- coding: utf-8 -*-
"""
Unit tests for RYOS non-UI layers: ScriptDB, detect_interpreter, build_command.
Run with:  uv run python -m pytest tests/test_ryos.py -v
       or: uv run python -m unittest discover -s tests -v
"""
import ast
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest.mock as mock  # noqa: E402

from ryos.db import TRIGGER_AFTER, TRIGGER_WITH, ScriptDB  # noqa: E402
from ryos.interpreter import detect_interpreter, build_command  # noqa: E402
import time  # noqa: E402
from ryos import quickrun_index  # noqa: E402
from ryos import quickrun as qr_mod  # noqa: E402
from ryos import quickrun_actions as qra  # noqa: E402
from ryos import schedule_runner  # noqa: E402
from ryos import cardmenu, failurepatterns, grouping, pipelineparams, themes  # noqa: E402
from ryos import stepvalues  # noqa: E402
from ryos.jobs import RETRYING, RUNNING, live_statuses  # noqa: E402
from ryos import selection  # noqa: E402
from ryos import configio  # noqa: E402
from ryos import traypolicy  # noqa: E402
import types  # noqa: E402
from ryos.quickrun_index import (  # noqa: E402
    INDEX_VERSION, QuickRunIndex, index_path, load_disk_index,
    save_disk_index, scan,
)
from ryos import (marquee, outputpanel, pipelinesteps,  # noqa: E402
                  scheduleform, scriptform, settings_schema, themeform,
                  verdict)
from ryos.qtui.stylesheet import (  # noqa: E402
    REQUIRED_KEYS as QSS_REQUIRED_KEYS,
    MissingPaletteKeys,
    missing_keys as qss_missing_keys,
    stylesheet as qss,
    stylesheet_for as qss_for,
)
from ryos.grouping import (  # noqa: E402
    active_after_delete, active_after_rename, unique_clone_name,
    validate_group_name,
)
from ryos.dragdrop import (  # noqa: E402
    DRAG_THRESHOLD, MOVE_TO_GROUP, NOTHING, PIPELINE, REORDER, SCRIPT,
    apply_move, apply_reorder, compute_insertion, first_rect_at,
    outside_base_warning, passed_threshold, resolve_drop,
    shows_insertion_indicator,
)
from ryos.screens import relocate_geometry  # noqa: E402
from ryos.themes import (  # noqa: E402
    ADVANCED_KEYS, BUILTIN_THEMES, PRESETS_DIR, REFERENCE, SEED_KEYS, SEEDS, THEME_LABELS,
    THEME_MODES, THEME_ORDER, _REFERENCE_FALLBACK, _rel_luminance, _shade,
    build_palette, contrast_ratio, contrast_warnings, delete_user_theme,
    disabled_pair, disambiguate_custom_labels, export_theme, import_theme,
    ink_on, is_hex_color, load_base_themes, load_custom_themes, load_presets,
    ON_FILL_MIN_RATIO,
    load_user_themes, resolve_user_themes_dir, save_custom_themes,
    save_user_theme, validate_seed,
)

# sqlite3 context managers commit/rollback but don't close — suppress the noise in Python 3.13+
warnings.filterwarnings("ignore", category=ResourceWarning)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_db() -> ScriptDB:
    """Return a fresh in-memory ScriptDB backed by a temp file."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    return ScriptDB(Path(tmp.name))


# ---------------------------------------------------------------------------
# detect_interpreter
# ---------------------------------------------------------------------------

class TestDetectInterpreter(unittest.TestCase):

    def test_python(self):
        self.assertEqual(detect_interpreter("hello.py"), sys.executable)

    def test_node(self):
        self.assertEqual(detect_interpreter("app.js"), "node")

    def test_typescript(self):
        self.assertEqual(detect_interpreter("app.ts"), "ts-node")

    def test_bash(self):
        self.assertEqual(detect_interpreter("run.sh"), "bash")

    def test_powershell(self):
        # Bypass for this one run: Windows' default policy refuses to run any
        # .ps1, so plain "powershell file.ps1" failed on a fresh machine.
        self.assertEqual(detect_interpreter("setup.ps1"),
                         "powershell -ExecutionPolicy Bypass -File")

    def test_batch_no_interpreter(self):
        self.assertEqual(detect_interpreter("install.bat"), "")

    def test_cmd_no_interpreter(self):
        self.assertEqual(detect_interpreter("launch.cmd"), "")

    def test_exe_no_interpreter(self):
        self.assertEqual(detect_interpreter("app.exe"), "")

    def test_unknown_extension(self):
        # Unknown extensions default to cmd (see commit 4fdf2e0)
        self.assertEqual(detect_interpreter("file.xyz"), "cmd")

    def test_case_insensitive(self):
        self.assertEqual(detect_interpreter("SCRIPT.PY"), sys.executable)

    def test_no_extension(self):
        # No extension also falls through to the cmd default
        self.assertEqual(detect_interpreter("Makefile"), "cmd")


# ---------------------------------------------------------------------------
# build_command
# ---------------------------------------------------------------------------

class TestBuildCommand(unittest.TestCase):

    def test_no_interpreter_no_params(self):
        self.assertEqual(build_command("script.bat", "", ""), ["script.bat"])

    def test_with_interpreter(self):
        self.assertEqual(
            build_command("script.py", "", sys.executable),
            [sys.executable, "script.py"],
        )

    def test_with_params(self):
        cmd = build_command("script.py", "hello world", sys.executable)
        self.assertEqual(cmd, [sys.executable, "script.py", "hello", "world"])

    def test_quoted_param(self):
        # On Windows shlex uses posix=False, so quotes are kept as-is by the shell.
        # On POSIX, quotes are stripped by shlex.
        cmd = build_command("script.py", '"hello world"', sys.executable)
        if os.name == "nt":
            self.assertEqual(cmd, [sys.executable, "script.py", '"hello world"'])
        else:
            self.assertEqual(cmd, [sys.executable, "script.py", "hello world"])

    def test_multi_word_interpreter(self):
        cmd = build_command("script.py", "", "python -u")
        self.assertEqual(cmd, ["python", "-u", "script.py"])

    def test_blank_interpreter_whitespace(self):
        cmd = build_command("script.bat", "", "   ")
        self.assertEqual(cmd, ["script.bat"])


# ---------------------------------------------------------------------------
# ScriptDB — basic CRUD
# ---------------------------------------------------------------------------

class TestScriptDBCRUD(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()

    def test_add_and_list(self):
        self.db.add("Hello", "/path/hello.py", "", "")
        scripts = self.db.list_all()
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0][1], "Hello")
        self.assertEqual(scripts[0][2], "/path/hello.py")

    def test_add_returns_id(self):
        sid = self.db.add("A", "/a.py", "", "")
        self.assertIsInstance(sid, int)
        self.assertGreater(sid, 0)

    def test_get(self):
        sid = self.db.add("GetMe", "/get.py", "arg", "python")
        rec = self.db.get(sid)
        self.assertIsNotNone(rec)
        self.assertEqual(rec[1], "GetMe")
        self.assertEqual(rec[3], "arg")
        self.assertEqual(rec[4], "python")

    def test_get_nonexistent(self):
        self.assertIsNone(self.db.get(9999))

    def test_update(self):
        sid = self.db.add("Old", "/old.py", "", "")
        self.db.update(sid, "New", "/new.py", "p", "node")
        rec = self.db.get(sid)
        self.assertEqual(rec[1], "New")
        self.assertEqual(rec[2], "/new.py")
        self.assertEqual(rec[3], "p")
        self.assertEqual(rec[4], "node")

    def test_delete(self):
        sid = self.db.add("ToDelete", "/del.py", "", "")
        self.db.delete(sid)
        self.assertIsNone(self.db.get(sid))
        self.assertEqual(self.db.list_all(), [])

    def test_delete_many(self):
        ids = [self.db.add(f"S{i}", f"/s{i}.py", "", "") for i in range(4)]
        self.db.delete_many(ids[:2])
        remaining = self.db.list_all()
        self.assertEqual(len(remaining), 2)
        remaining_ids = [r[0] for r in remaining]
        self.assertNotIn(ids[0], remaining_ids)
        self.assertNotIn(ids[1], remaining_ids)

    def test_delete_all(self):
        for i in range(3):
            self.db.add(f"S{i}", f"/s{i}.py", "", "")
        self.db.delete_all()
        self.assertEqual(self.db.list_all(), [])

    def test_mark_run_updates_timestamp(self):
        sid = self.db.add("Runner", "/run.py", "", "")
        before = self.db.list_all()[0][6]  # last_run_at
        self.assertIsNone(before)
        self.db.mark_run(sid)
        after = self.db.list_all()[0][6]
        self.assertIsNotNone(after)

    def test_list_empty(self):
        self.assertEqual(self.db.list_all(), [])


# ---------------------------------------------------------------------------
# ScriptDB — ordering
# ---------------------------------------------------------------------------

class TestScriptDBOrdering(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.ids = [self.db.add(f"S{i}", f"/s{i}.py", "", "") for i in range(4)]

    def _names(self):
        return [r[1] for r in self.db.list_all()]

    def test_initial_order(self):
        self.assertEqual(self._names(), ["S0", "S1", "S2", "S3"])

    def test_swap_order(self):
        self.db.swap_order(self.ids[0], self.ids[1])
        names = self._names()
        self.assertEqual(names[0], "S1")
        self.assertEqual(names[1], "S0")

    def test_move_to_top(self):
        self.db.move_to_top(self.ids[3])
        names = self._names()
        self.assertEqual(names[0], "S3")

    def test_swap_is_reversible(self):
        self.db.swap_order(self.ids[1], self.ids[2])
        self.db.swap_order(self.ids[1], self.ids[2])  # swap back
        self.assertEqual(self._names(), ["S0", "S1", "S2", "S3"])


# ---------------------------------------------------------------------------
# ScriptDB — export / import
# ---------------------------------------------------------------------------

class TestScriptDBExportImport(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.db.add("Alpha", "/alpha.py", "", "")
        self.db.add("Beta",  "/beta.js",  "x", "node")

    def test_export_creates_valid_json(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        self.db.export_to_file(path)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 9)
        self.assertIn("exported_at", data)
        self.assertEqual(len(data["scripts"]), 2)
        names = [s["name"] for s in data["scripts"]]
        self.assertIn("Alpha", names)
        self.assertIn("Beta", names)

    def test_export_preserves_fields(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        self.db.export_to_file(path)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        beta = next(s for s in data["scripts"] if s["name"] == "Beta")
        self.assertEqual(beta["path"], "/beta.js")
        self.assertEqual(beta["params"], "x")
        self.assertEqual(beta["interpreter"], "node")

    def _write_config(self, scripts: list) -> str:
        with tempfile.NamedTemporaryFile(suffix=".json", mode="w",
                                         delete=False, encoding="utf-8") as f:
            json.dump({"version": 1, "scripts": scripts}, f)
            return f.name

    def test_import_merge_skips_duplicates(self):
        path = self._write_config([
            {"name": "Alpha",  "path": "/alpha.py", "params": "", "interpreter": ""},
            {"name": "Gamma",  "path": "/gamma.py", "params": "", "interpreter": ""},
        ])
        added, skipped = self.db.import_from_file(path, replace=False)
        self.assertEqual(added, 1)
        self.assertEqual(skipped, 1)
        names = [r[1] for r in self.db.list_all()]
        self.assertIn("Gamma", names)
        self.assertEqual(names.count("Alpha"), 1)  # no duplicate

    def test_import_replace_clears_existing(self):
        path = self._write_config([
            {"name": "NewOnly", "path": "/new.py", "params": "", "interpreter": ""},
        ])
        added, skipped = self.db.import_from_file(path, replace=True)
        self.assertEqual(added, 1)
        self.assertEqual(skipped, 0)
        scripts = self.db.list_all()
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0][1], "NewOnly")

    def test_import_empty_scripts(self):
        path = self._write_config([])
        added, skipped = self.db.import_from_file(path, replace=False)
        self.assertEqual(added, 0)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(self.db.list_all()), 2)  # unchanged

    def test_roundtrip(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        self.db.export_to_file(path)

        db2 = _make_db()
        added, skipped = db2.import_from_file(path, replace=False)
        self.assertEqual(added, 2)
        self.assertEqual(skipped, 0)
        names2 = {r[1] for r in db2.list_all()}
        self.assertEqual(names2, {"Alpha", "Beta"})


# ---------------------------------------------------------------------------
# ScriptDB — migration (DB created without order_index)
# ---------------------------------------------------------------------------

class TestScriptDBMigration(unittest.TestCase):

    def test_migrates_old_schema(self):
        import sqlite3
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)

        # Create old-style table without order_index
        with sqlite3.connect(db_path) as conn:
            conn.execute("""
                CREATE TABLE scripts (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    name        TEXT NOT NULL,
                    path        TEXT NOT NULL,
                    params      TEXT DEFAULT '',
                    interpreter TEXT DEFAULT '',
                    created_at  TEXT NOT NULL,
                    last_run_at TEXT
                )
            """)
            conn.execute(
                "INSERT INTO scripts (name, path, params, interpreter, created_at) "
                "VALUES ('Old', '/old.py', '', '', '2024-01-01')"
            )
            conn.commit()

        # Opening via ScriptDB should migrate
        db = ScriptDB(db_path)
        scripts = db.list_all()
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0][1], "Old")
        # Should be able to add and reorder without error
        db.add("New", "/new.py", "", "")
        self.assertEqual(len(db.list_all()), 2)


# ---------------------------------------------------------------------------
# Integration — batch script calls uv run
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# ScriptDB — param presets
# ---------------------------------------------------------------------------

class TestParamPresets(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.sid = self.db.add("MyScript", "/my.bat", "--default", "")

    def test_replace_and_list(self):
        self.db.replace_param_presets(self.sid, [("dev", "--env dev"), ("prod", "--env prod")])
        presets = self.db.list_param_presets(self.sid)
        self.assertEqual(len(presets), 2)
        labels = [p[1] for p in presets]
        self.assertEqual(labels, ["dev", "prod"])

    def test_params_values_stored(self):
        self.db.replace_param_presets(self.sid, [("dev", "--env dev --port 3000")])
        presets = self.db.list_param_presets(self.sid)
        self.assertEqual(presets[0][2], "--env dev --port 3000")

    def test_order_preserved(self):
        self.db.replace_param_presets(self.sid, [("a", "1"), ("b", "2"), ("c", "3")])
        labels = [p[1] for p in self.db.list_param_presets(self.sid)]
        self.assertEqual(labels, ["a", "b", "c"])

    def test_replace_clears_previous(self):
        self.db.replace_param_presets(self.sid, [("old", "--old")])
        self.db.replace_param_presets(self.sid, [("new", "--new")])
        presets = self.db.list_param_presets(self.sid)
        self.assertEqual(len(presets), 1)
        self.assertEqual(presets[0][1], "new")

    def test_replace_with_empty_clears_all(self):
        self.db.replace_param_presets(self.sid, [("x", "1")])
        self.db.replace_param_presets(self.sid, [])
        self.assertEqual(self.db.list_param_presets(self.sid), [])

    def test_presets_isolated_per_script(self):
        sid2 = self.db.add("Other", "/other.bat", "", "")
        self.db.replace_param_presets(self.sid, [("dev", "--env dev")])
        self.assertEqual(self.db.list_param_presets(sid2), [])

    def test_no_presets_by_default(self):
        self.assertEqual(self.db.list_param_presets(self.sid), [])

    # Integration: run echo_args.bat with each preset's params
    BAT = Path(__file__).parent / "echo_args.bat"

    @unittest.skipUnless(os.name == "nt", "batch scripts only run on Windows")
    def test_batch_runs_with_each_preset(self):
        self.db.replace_param_presets(self.sid, [
            ("dev",  "--env dev --port 3000"),
            ("prod", "--env prod"),
        ])
        for _, label, preset_params in self.db.list_param_presets(self.sid):
            with self.subTest(preset=label):
                cmd = build_command(str(self.BAT), preset_params, "")
                result = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=10,
                    shell=True, cwd=str(self.BAT.parent),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(preset_params, result.stdout)


# ---------------------------------------------------------------------------
# groups_with_match (cross-group search hint)
# ---------------------------------------------------------------------------

class TestScriptDBGroupsWithMatch(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.db.create_group("Alpha")
        self.db.create_group("Beta")
        self.db.add("deploy", "/a/deploy.py", "", "", "Alpha")
        self.db.add("backup", "/b/backup.py", "", "", "Beta")
        self.db.add("loose", "/loose.py", "", "")  # ungrouped

    def test_blank_query_returns_empty(self):
        self.assertEqual(self.db.groups_with_match(""), [])
        self.assertEqual(self.db.groups_with_match("   "), [])

    def test_finds_group_by_script_name(self):
        self.assertEqual(self.db.groups_with_match("backup"), ["Beta"])

    def test_case_insensitive(self):
        self.assertEqual(self.db.groups_with_match("BACKUP"), ["Beta"])

    def test_substring_match(self):
        self.assertEqual(self.db.groups_with_match("ploy"), ["Alpha"])

    def test_no_match_returns_empty(self):
        self.assertEqual(self.db.groups_with_match("nonexistent"), [])

    def test_ungrouped_reported_last(self):
        self.db.add("zdeploy", "/z.py", "", "")  # ungrouped, also matches "deploy"
        self.assertEqual(self.db.groups_with_match("deploy"), ["Alpha", ""])

    def test_matches_pipeline_name(self):
        self.db.create_pipeline("nightly", "Beta")
        self.assertEqual(self.db.groups_with_match("nightly"), ["Beta"])

    def test_underscore_is_literal_not_wildcard(self):
        self.db.add("a_b", "/ab.py", "", "", "Alpha")
        # 'axb' must not match 'a_b' — underscore is escaped to a literal.
        self.assertEqual(self.db.groups_with_match("axb"), [])
        self.assertEqual(self.db.groups_with_match("a_b"), ["Alpha"])

    def test_counts_blank_query(self):
        self.assertEqual(self.db.group_match_counts(""), [])

    def test_counts_single_match(self):
        self.assertEqual(self.db.group_match_counts("backup"), [("Beta", 1)])

    def test_counts_sum_scripts_and_pipelines(self):
        self.db.add("deploy2", "/a/deploy2.py", "", "", "Alpha")
        self.db.create_pipeline("deploy-nightly", "Alpha")
        # 'deploy', 'deploy2' (scripts) + 'deploy-nightly' (pipeline) = 3 in Alpha.
        self.assertEqual(self.db.group_match_counts("deploy"), [("Alpha", 3)])

    def test_counts_ordering_and_ungrouped_last(self):
        self.db.add("backup-x", "/x.py", "", "", "Alpha")
        self.db.add("backup-z", "/z.py", "", "")  # ungrouped
        # Alpha first (group order), Beta next, ungrouped last.
        self.assertEqual(
            self.db.group_match_counts("backup"),
            [("Alpha", 1), ("Beta", 1), ("", 1)],
        )


# ---------------------------------------------------------------------------
# relocate_geometry (multi-monitor window placement)
# ---------------------------------------------------------------------------

class TestRelocateGeometry(unittest.TestCase):
    PRIMARY = (0, 0, 1920, 1040)        # work area (taskbar trimmed)
    RIGHT   = (1920, 0, 1920, 1040)     # monitor to the right
    LEFT    = (-1920, 0, 1920, 1040)    # monitor to the left

    def test_preserves_relative_offset(self):
        # 100,200 from primary origin -> same offset from right monitor origin.
        self.assertEqual(
            relocate_geometry("540x640+100+200", self.PRIMARY, self.RIGHT),
            "540x640+2020+200",
        )

    def test_relocate_to_left_monitor_negative_coords(self):
        self.assertEqual(
            relocate_geometry("540x640+100+200", self.PRIMARY, self.LEFT),
            "540x640+-1820+200",
        )

    def test_parses_negative_source_origin(self):
        # Window was on the left monitor; move it to primary keeps the offset.
        self.assertEqual(
            relocate_geometry("540x640+-1820+200", self.LEFT, self.PRIMARY),
            "540x640+100+200",
        )

    def test_clamps_to_destination_right_edge(self):
        # Near the right edge of a wide monitor -> clamped onto a narrow one.
        narrow = (1920, 0, 800, 600)
        out = relocate_geometry("540x640+1700+50", self.PRIMARY, narrow)
        # width 540 > 600? no; height 640 > 600 -> y pinned to top (1920..), x clamped.
        self.assertEqual(out, "540x640+2180+0")

    def test_size_only_geometry_unchanged(self):
        self.assertEqual(
            relocate_geometry("540x640", self.PRIMARY, self.RIGHT),
            "540x640",
        )

    def test_unparseable_returns_input(self):
        self.assertEqual(relocate_geometry("garbage", self.PRIMARY, self.RIGHT), "garbage")


# ---------------------------------------------------------------------------
# Theme engine (seed -> palette derivation)
# ---------------------------------------------------------------------------

class TestThemeEngine(unittest.TestCase):
    HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
    REF_KEYS = set(REFERENCE["light"])

    def test_reference_themes_share_key_set(self):
        self.assertEqual(set(REFERENCE["dark"]), self.REF_KEYS)

    def test_builtins_identical_to_reference(self):
        # Phase 1 must not change the look of light/dark.
        self.assertEqual(BUILTIN_THEMES["light"], REFERENCE["light"])
        self.assertEqual(BUILTIN_THEMES["dark"], REFERENCE["dark"])

    def test_build_palette_key_parity(self):
        for name in ("light", "dark"):
            with self.subTest(seed=name):
                self.assertEqual(set(build_palette(SEEDS[name])), self.REF_KEYS)

    def test_build_palette_all_valid_hex(self):
        for name in ("light", "dark"):
            p = build_palette(SEEDS[name])
            bad = [k for k, v in p.items() if not self.HEX.match(v)]
            self.assertEqual(bad, [], f"non-hex values: {bad}")

    def test_synthetic_seed_derives_complete_palette(self):
        nord = {"mode": "dark", "bg": "#2e3440", "surface": "#3b4252",
                "border": "#434c5e", "accent": "#88c0d0", "text": "#eceff4",
                "text_muted": "#9aa3b5", "header_bg": "#272c36"}
        p = build_palette(nord)
        self.assertEqual(set(p), self.REF_KEYS)
        self.assertTrue(all(self.HEX.match(v) for v in p.values()))
        self.assertEqual(p["accent"], "#88c0d0")
        self.assertEqual(p["bg"], "#2e3440")

    def test_overrides_pin_exact_values(self):
        p = build_palette(SEEDS["light"], overrides={"accent": "#ff0000"})
        self.assertEqual(p["accent"], "#ff0000")

    def test_builtin_seeds_meet_contrast(self):
        for name in ("light", "dark"):
            s = SEEDS[name]
            self.assertGreaterEqual(contrast_ratio(s["text"], s["bg"]), 4.5)
            self.assertGreaterEqual(contrast_ratio(s["text"], s["surface"]), 4.5)
            self.assertGreaterEqual(contrast_ratio(s["text_muted"], s["bg"]), 3.0)

    def test_contrast_ratio_known_values(self):
        self.assertAlmostEqual(contrast_ratio("#000000", "#ffffff"), 21.0, places=1)
        self.assertEqual(contrast_ratio("#ffffff", "#ffffff"), 1.0)

    def test_theme_registry_consistent(self):
        self.assertEqual(set(BUILTIN_THEMES), set(THEME_ORDER))
        for name in THEME_ORDER:
            self.assertIn(name, THEME_LABELS, f"{name} missing label")
            self.assertIn(name, THEME_MODES, f"{name} missing mode")
            self.assertIn(name, SEEDS, f"{name} missing seed")

    def test_every_builtin_palette_complete_and_valid(self):
        for name in THEME_ORDER:
            p = BUILTIN_THEMES[name]
            self.assertEqual(set(p), self.REF_KEYS, f"{name} key parity")
            bad = [k for k, v in p.items() if not self.HEX.match(v)]
            self.assertEqual(bad, [], f"{name} non-hex: {bad}")

    def test_every_theme_meets_contrast(self):
        for name in THEME_ORDER:
            s = SEEDS[name]
            self.assertGreaterEqual(contrast_ratio(s["text"], s["bg"]), 4.5, name)
            self.assertGreaterEqual(contrast_ratio(s["text"], s["surface"]), 4.5, name)
            self.assertGreaterEqual(contrast_ratio(s["text_muted"], s["bg"]), 3.0, name)

    def test_advanced_override_with_companion(self):
        seed = {**SEEDS["light"], "btn_run_bg": "#ff0000"}
        p = build_palette(seed)
        self.assertEqual(p["btn_run_bg"], "#ff0000")
        self.assertEqual(p["btn_run_hover"], _shade("#ff0000", -0.12))

    def test_advanced_accent2_drives_button_hovers(self):
        p = build_palette({**SEEDS["light"], "accent2": "#123456"})
        self.assertEqual(p["accent2"], "#123456")
        self.assertEqual(p["btn_mod_hover"], "#123456")
        self.assertEqual(p["btn_create_hover"], "#123456")

    def test_advanced_absent_keeps_derived(self):
        p = build_palette(SEEDS["light"])
        self.assertEqual(p["btn_run_bg"], REFERENCE["light"]["btn_run_bg"])

    def test_advanced_invalid_hex_ignored_in_build(self):
        p = build_palette({**SEEDS["light"], "error": "not-a-color"})
        self.assertEqual(p["error"], REFERENCE["light"]["error"])

    def test_advanced_preserves_key_parity(self):
        seed = {**SEEDS["dark"], "out_bg": "#101010", "pipe_accent": "#aa00aa"}
        self.assertEqual(set(build_palette(seed)), self.REF_KEYS)

    def test_advanced_keys_are_real_palette_keys(self):
        for key, _label in ADVANCED_KEYS:
            self.assertIn(key, self.REF_KEYS, f"{key} not a palette key")

    def test_validate_optional_advanced(self):
        good = SEEDS["dark"]
        self.assertEqual(validate_seed({**good, "out_bg": "#101010"}), [])
        self.assertTrue(any("out_bg" in p for p in validate_seed({**good, "out_bg": "x"})))


# ---------------------------------------------------------------------------
# Bundled preset themes (loaded from JSON)
# ---------------------------------------------------------------------------

class TestBundledThemes(unittest.TestCase):
    """Only Light and Dark ship with the app; extra themes live in the gallery
    and are imported by the user."""

    def test_only_light_dark_bundled(self):
        self.assertEqual(THEME_ORDER, ["light", "dark"])
        self.assertEqual(set(BUILTIN_THEMES), {"light", "dark"})

    def test_no_bundled_presets(self):
        self.assertEqual(load_presets(), [])

    def test_load_presets_missing_dir_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load_presets(Path(d)), [])


class TestThemeGallery(unittest.TestCase):
    GALLERY = Path(__file__).resolve().parents[1] / "theme-gallery"
    # Core themes that must always be in the gallery; more may be added freely.
    EXPECTED = {"light", "dark", "nord", "solarized-light", "solarized-dark",
                "high-contrast", "sepia"}

    def test_core_gallery_files_present(self):
        names = {p.stem for p in self.GALLERY.glob("*.json")}
        missing = self.EXPECTED - names
        self.assertEqual(missing, set(), f"missing gallery themes: {missing}")

    def test_gallery_themes_importable(self):
        for fp in self.GALLERY.glob("*.json"):
            name, seed = import_theme(fp)  # raises if invalid
            self.assertTrue(name, f"{fp.name} has no name")
            self.assertEqual(validate_seed(seed), [], f"{fp.name} invalid seed")


class TestDisambiguateLabels(unittest.TestCase):
    IDS = ["light", "dark"]
    LABELS = ["Light", "Dark"]

    def test_no_collision_keeps_name(self):
        out = disambiguate_custom_labels(["Ocean"], self.IDS, self.LABELS)
        self.assertEqual(out, [("Ocean", "Ocean")])

    def test_collision_with_builtin_label_suffixed(self):
        out = dict(disambiguate_custom_labels(["Light", "Dark"], self.IDS, self.LABELS))
        self.assertEqual(out["Light"], "Light (custom)")
        self.assertEqual(out["Dark"], "Dark (custom)")

    def test_collision_with_builtin_id_suffixed(self):
        # 'dark' (id form) collides too.
        out = dict(disambiguate_custom_labels(["dark"], self.IDS, self.LABELS))
        self.assertEqual(out["dark"], "dark (custom)")

    def test_name_unchanged_only_label_suffixed(self):
        out = disambiguate_custom_labels(["Light"], self.IDS, self.LABELS)
        self.assertEqual(out[0][0], "Light")  # id/name preserved


class TestBaseThemes(unittest.TestCase):
    """light/dark are full-palette JSON files loaded into REFERENCE, with a
    hardcoded fallback so the look never changes."""

    def test_base_theme_files_present(self):
        self.assertTrue((PRESETS_DIR / "light.json").exists())
        self.assertTrue((PRESETS_DIR / "dark.json").exists())

    def test_load_base_themes_full_palettes(self):
        bases = {bid: (label, pal, seed)
                 for bid, label, pal, seed in load_base_themes()}
        self.assertEqual(set(bases), {"light", "dark"})
        for bid, (_label, pal, seed) in bases.items():
            self.assertEqual(set(pal), set(_REFERENCE_FALLBACK[bid]))
            self.assertEqual(validate_seed(seed), [], f"{bid} seed invalid")

    def test_json_matches_hardcoded_fallback(self):
        # Guard against the JSON drifting from the in-code fallback.
        self.assertEqual(REFERENCE["light"], _REFERENCE_FALLBACK["light"])
        self.assertEqual(REFERENCE["dark"], _REFERENCE_FALLBACK["dark"])

    def test_builtins_used_verbatim(self):
        self.assertEqual(BUILTIN_THEMES["light"], REFERENCE["light"])
        self.assertEqual(BUILTIN_THEMES["dark"], REFERENCE["dark"])

    def test_missing_dir_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load_base_themes(Path(d)), [])


# ---------------------------------------------------------------------------
# User theme folder (per-file, auto-scanned, configurable)
# ---------------------------------------------------------------------------

class TestUserThemeFolder(unittest.TestCase):
    GOOD = {"mode": "dark", "bg": "#2e3440", "surface": "#3b4252", "border": "#434c5e",
            "accent": "#88c0d0", "text": "#eceff4", "text_muted": "#aab1c0",
            "header_bg": "#272c36"}

    def test_resolve_default_when_unset(self):
        self.assertEqual(resolve_user_themes_dir("").name, "themes")
        self.assertEqual(resolve_user_themes_dir(None).name, "themes")

    def test_resolve_uses_configured_path(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(resolve_user_themes_dir(d), Path(d))

    def test_save_load_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load_user_themes(d), {})
            p = save_user_theme(d, "My Theme", self.GOOD)
            self.assertEqual(p.name, "my-theme.json")
            self.assertEqual(load_user_themes(d), {"My Theme": self.GOOD})

    def test_dropped_bare_seed_uses_filename(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "dropped.json").write_text(json.dumps(self.GOOD), encoding="utf-8")
            self.assertEqual(load_user_themes(d), {"dropped": self.GOOD})

    def test_invalid_file_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "bad.json").write_text(json.dumps({"seed": {"mode": "dark"}}),
                                              encoding="utf-8")
            self.assertEqual(load_user_themes(d), {})

    def test_delete_by_name(self):
        with tempfile.TemporaryDirectory() as d:
            save_user_theme(d, "My Theme", self.GOOD)
            delete_user_theme(d, "My Theme")
            self.assertFalse((Path(d) / "my-theme.json").exists())
            self.assertEqual(load_user_themes(d), {})


# ---------------------------------------------------------------------------
# Custom themes (validation + persistence)
# ---------------------------------------------------------------------------

class TestCustomThemes(unittest.TestCase):
    GOOD = {"mode": "dark", "bg": "#2e3440", "surface": "#3b4252", "border": "#434c5e",
            "accent": "#88c0d0", "text": "#eceff4", "text_muted": "#aab1c0",
            "header_bg": "#272c36"}

    def test_is_hex_color(self):
        self.assertTrue(is_hex_color("#aabbcc"))
        self.assertFalse(is_hex_color("#abc"))
        self.assertFalse(is_hex_color("red"))
        self.assertFalse(is_hex_color(123))

    def test_valid_seed_has_no_problems(self):
        self.assertEqual(validate_seed(self.GOOD), [])

    def test_validate_flags_bad_mode_and_hex(self):
        self.assertIn("mode must be 'light' or 'dark'",
                      validate_seed({**self.GOOD, "mode": "x"}))
        self.assertTrue(any("bg" in p for p in validate_seed({**self.GOOD, "bg": "red"})))

    def test_validate_non_dict(self):
        self.assertEqual(validate_seed("nope"), ["theme must be an object"])

    def test_contrast_warnings(self):
        self.assertEqual(contrast_warnings(self.GOOD), [])
        low = {**self.GOOD, "text": "#3b4252"}
        self.assertTrue(contrast_warnings(low))

    def test_persistence_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "themes.json"
            self.assertEqual(load_custom_themes(p), {})
            save_custom_themes({"My Theme": self.GOOD}, p)
            self.assertEqual(load_custom_themes(p), {"My Theme": self.GOOD})

    def test_corrupt_file_returns_empty(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "themes.json"
            p.write_text("{ not json", encoding="utf-8")
            self.assertEqual(load_custom_themes(p), {})

    def test_invalid_entry_dropped_on_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "themes.json"
            save_custom_themes({"ok": self.GOOD, "bad": {"mode": "dark"}}, p)
            loaded = load_custom_themes(p)
            self.assertIn("ok", loaded)
            self.assertNotIn("bad", loaded)

    def test_export_import_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.json"
            export_theme("My Theme", self.GOOD, p)
            name, seed = import_theme(p)
            self.assertEqual(name, "My Theme")
            self.assertEqual(seed, self.GOOD)

    def test_import_bare_seed(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bare.json"
            p.write_text(json.dumps(self.GOOD), encoding="utf-8")
            name, seed = import_theme(p)
            self.assertEqual(name, "")
            self.assertEqual(seed, self.GOOD)

    def test_import_single_map(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "map.json"
            p.write_text(json.dumps({"Cool": self.GOOD}), encoding="utf-8")
            name, seed = import_theme(p)
            self.assertEqual(name, "Cool")
            self.assertEqual(seed, self.GOOD)

    def test_import_invalid_seed_raises(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.json"
            p.write_text(json.dumps({"name": "x", "seed": {"mode": "dark"}}),
                         encoding="utf-8")
            with self.assertRaises(ValueError):
                import_theme(p)

    def test_import_non_theme_raises(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "no.json"
            p.write_text(json.dumps({"foo": 1, "bar": 2}), encoding="utf-8")
            with self.assertRaises(ValueError):
                import_theme(p)


# ---------------------------------------------------------------------------
# Batch + uv execution
# ---------------------------------------------------------------------------

class TestBatchUvExecution(unittest.TestCase):
    BAT = Path(__file__).parent / "uv_runner.bat"

    @unittest.skipUnless(os.name == "nt", "batch scripts only run on Windows")
    def test_batch_runs_python_via_uv(self):
        result = subprocess.run(
            [str(self.BAT)],
            capture_output=True,
            text=True,
            timeout=60,
            shell=True,
            cwd=str(self.BAT.parent),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Hello from uv!", result.stdout)

    @unittest.skipUnless(os.name == "nt", "batch scripts only run on Windows")
    def test_batch_exits_zero_with_args(self):
        result = subprocess.run(
            [str(self.BAT), "foo", "bar"],
            capture_output=True,
            text=True,
            timeout=60,
            shell=True,
            cwd=str(self.BAT.parent),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("['foo', 'bar']", result.stdout)     # the arguments arrive


# ---------------------------------------------------------------------------
# Quick Run index TTL logic
# ---------------------------------------------------------------------------

class TestQuickRunIndexTTL(unittest.TestCase):
    """Stale-while-revalidate, against the real index.

    This used to build a dict literal and assert arithmetic about
    time.monotonic() -- it exercised no RYOS code at all, because the logic was
    unreachable inside RYOSApp. QuickRunIndex made it testable for real
    (docs/archive/qt-migration.md phase 1.2).
    """

    def setUp(self):
        self.builds = []
        self.tmp = tempfile.mkdtemp()
        Path(self.tmp, "a.py").write_text("x", encoding="utf-8")
        self.idx = QuickRunIndex(schedule=lambda fn: fn(),
                                 spawn=self._spawn)

    def _spawn(self, fn):
        self.builds.append(fn)
        fn()

    def test_a_fresh_entry_does_not_trigger_a_rebuild(self):
        self.idx.get(self.tmp, ttl=300, allowed_exts=set(), max_files=5000)
        before = len(self.builds)
        self.idx.get(self.tmp, ttl=300, allowed_exts=set(), max_files=5000)
        self.assertEqual(len(self.builds), before, "a fresh index was rebuilt")

    def test_a_stale_entry_triggers_a_rebuild(self):
        self.idx.get(self.tmp, ttl=300, allowed_exts=set(), max_files=5000)
        before = len(self.builds)
        self.idx.get(self.tmp, ttl=-1, allowed_exts=set(), max_files=5000)
        self.assertEqual(len(self.builds), before + 1,
                         "a stale index was not rebuilt")

    def test_a_stale_entry_is_still_served_during_the_rebuild(self):
        self.idx.get(self.tmp, ttl=300, allowed_exts=set(), max_files=5000)
        served = self.idx.get(self.tmp, ttl=-1, allowed_exts=set(),
                              max_files=5000)
        self.assertIsNotNone(served,
                             "suggestions went blank while reindexing")

# ---------------------------------------------------------------------------
# Update-check version parsing (ryos.notifications._parse_version)
# ---------------------------------------------------------------------------

from ryos.notifications import _parse_version  # noqa: E402


class TestParseVersion(unittest.TestCase):
    """The tuple returned is what the update check compares to decide whether
    to show the 'update available' banner, so ordering must be correct."""

    def test_basic_semver(self):
        self.assertEqual(_parse_version("1.7.2"), ((1, 7, 2), 1, 0))

    def test_strips_v_prefix(self):
        self.assertEqual(_parse_version("v1.7.2"), ((1, 7, 2), 1, 0))

    def test_reads_prerelease_suffix(self):
        self.assertEqual(_parse_version("1.7.2-dev"), ((1, 7, 2), 0, 0))
        self.assertEqual(_parse_version("v2.0.0-rc1"), ((2, 0, 0), 0, 1))

    def test_two_component_version(self):
        self.assertEqual(_parse_version("v2.0"), ((2, 0), 1, 0))

    def test_malformed_returns_zero_tuple(self):
        self.assertEqual(_parse_version("not-a-version"), ((0,), 0, 0))
        self.assertEqual(_parse_version(""), ((0,), 0, 0))

    def test_non_string_tag_returns_zero_tuple(self):
        # AttributeError path (tag is not a str) still sorts lowest.
        self.assertEqual(_parse_version(None), ((0,), 0, 0))

    def test_newer_compares_greater(self):
        self.assertGreater(_parse_version("v1.7.3"), _parse_version("v1.7.2"))
        self.assertGreater(_parse_version("v1.8.0"), _parse_version("v1.7.9"))
        self.assertGreater(_parse_version("v2.0.0"), _parse_version("v1.9.9"))

    def test_prerelease_sorts_before_its_release(self):
        chain = ["2.3.1-dev", "2.3.1-rc1", "2.3.1-rc2", "2.3.1-rc9", "2.3.1-rc10",
                 "2.3.1", "v2.3.2-rc1", "v2.3.2"]
        parsed = [_parse_version(t) for t in chain]
        for older, newer, a, b in zip(parsed, parsed[1:], chain, chain[1:]):
            self.assertLess(older, newer, f"{a} should sort before {b}")
        self.assertLess(_parse_version("v2.0"), _parse_version("2.0.0"))

    def test_malformed_sorts_lowest(self):
        self.assertGreater(_parse_version("v1.0.0"), _parse_version("garbage"))
        self.assertLess(_parse_version("garbage"), _parse_version("v0.0.1-rc1"))

# ---------------------------------------------------------------------------
# Quick Run suggestion ranking (ryos.quickrun)
# ---------------------------------------------------------------------------

from ryos.quickrun import build_entry, rank_suggestions  # noqa: E402


class TestQuickRunRanking(unittest.TestCase):
    """Ranking drives the autocomplete dropdown order, so tiers and
    tie-breaks must stay stable."""

    def test_build_entry_shape(self):
        self.assertEqual(
            build_entry("sub/Foo.py", "Foo.py"),
            ("sub/Foo.py", "foo.py", "foo", "sub/foo.py"),
        )

    def test_build_entry_multi_suffix_stem(self):
        # Path.stem drops only the final suffix.
        self.assertEqual(build_entry("a/x.tar.gz", "x.tar.gz")[2], "x.tar")

    def _index(self):
        return [
            build_entry("foo.py", "foo.py"),            # tier 0: stem == query
            build_entry("foobar.py", "foobar.py"),      # tier 1: stem startswith
            build_entry("src/afoo.py", "afoo.py"),      # tier 3: name contains
            build_entry("foo/zzz.py", "zzz.py"),        # tier 4: only path contains
            build_entry("unrelated.py", "unrelated.py"),  # no match
        ]

    def test_tier_ordering(self):
        self.assertEqual(
            rank_suggestions(self._index(), "foo", 10),
            ["foo.py", "foobar.py", "src/afoo.py", "foo/zzz.py"],
        )

    def test_non_matches_excluded(self):
        self.assertNotIn("unrelated.py", rank_suggestions(self._index(), "foo", 10))

    def test_no_match_returns_empty(self):
        self.assertEqual(rank_suggestions(self._index(), "qqq", 10), [])

    def test_max_n_limit(self):
        self.assertEqual(rank_suggestions(self._index(), "foo", 2), ["foo.py", "foobar.py"])

    def test_tiebreak_shorter_stem_first(self):
        idx = [build_entry("abcd.py", "abcd.py"), build_entry("ab.py", "ab.py")]
        # both stem-prefix matches (tier 1); shorter stem "ab" wins.
        self.assertEqual(rank_suggestions(idx, "ab", 10), ["ab.py", "abcd.py"])

    def test_tiebreak_alphabetical_relpath(self):
        idx = [build_entry("dir2/abc.py", "abc.py"), build_entry("dir1/abd.py", "abd.py")]
        # same tier, same stem length -> sorted by relative path.
        self.assertEqual(rank_suggestions(idx, "ab", 10), ["dir1/abd.py", "dir2/abc.py"])

    def test_case_insensitive(self):
        idx = [build_entry("Deploy.PY", "Deploy.PY")]
        self.assertEqual(rank_suggestions(idx, "DEPLOY", 10), ["Deploy.PY"])


from ryos.quickrun import should_index, serialize_index, deserialize_index  # noqa: E402


class TestQuickRunIndexHelpers(unittest.TestCase):
    """Extension filtering and the compact on-disk index format."""

    def test_should_index_filters_by_extension(self):
        exts = {".py", ".sh"}
        self.assertTrue(should_index("deploy.py", exts))
        self.assertTrue(should_index("run.sh", exts))
        self.assertFalse(should_index("notes.txt", exts))
        self.assertFalse(should_index("data.csv", exts))

    def test_should_index_case_insensitive(self):
        self.assertTrue(should_index("Deploy.PY", {".py"}))

    def test_should_index_empty_allowlist_indexes_everything(self):
        # Falsy allowed_exts is the escape hatch: keep every file.
        self.assertTrue(should_index("notes.txt", []))
        self.assertTrue(should_index("noextension", set()))

    def test_should_index_extensionless_excluded_when_filtering(self):
        self.assertFalse(should_index("Makefile", {".py"}))

    def test_serialize_keeps_only_relpath(self):
        entries = [build_entry("sub/Foo.py", "Foo.py"), build_entry("bar.sh", "bar.sh")]
        self.assertEqual(serialize_index(entries), ["sub/Foo.py", "bar.sh"])

    def test_serialize_deserialize_round_trip(self):
        # The lowercased fields are derivable, so a round trip through the
        # compact form must reproduce the original entries exactly.
        entries = [build_entry("sub/Foo.py", "Foo.py"), build_entry("a/x.tar.gz", "x.tar.gz")]
        self.assertEqual(deserialize_index(serialize_index(entries)), entries)

# ---------------------------------------------------------------------------
# Schema versioning (ryos.db PRAGMA user_version migration scheme)
# ---------------------------------------------------------------------------

import sqlite3  # noqa: E402

from ryos.db import SCHEMA_VERSION, _BASELINE_VERSION, _run_migrations  # noqa: E402


def _user_version(path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


class TestSchemaVersioning(unittest.TestCase):
    """A fresh or legacy database must end up stamped at the current schema."""

    def test_fresh_db_is_stamped_current(self):
        db = _make_db()
        self.assertEqual(_user_version(db.db_path), SCHEMA_VERSION)
        self.assertGreaterEqual(SCHEMA_VERSION, _BASELINE_VERSION)

    def test_reopen_is_idempotent(self):
        db = _make_db()
        first = _user_version(db.db_path)
        ScriptDB(db.db_path)  # re-init the same file
        self.assertEqual(_user_version(db.db_path), first)

    def test_legacy_unversioned_db_gets_stamped(self):
        db = _make_db()
        conn = sqlite3.connect(db.db_path)
        conn.execute("PRAGMA user_version = 0")  # mimic a pre-versioning database
        conn.commit()
        conn.close()
        ScriptDB(db.db_path)  # re-init should bring it up and stamp it
        self.assertEqual(_user_version(db.db_path), SCHEMA_VERSION)

    def test_trigger_mode_migration_is_idempotent(self):
        # Opening an already-migrated database a second (or third) time must
        # not re-run the ALTER TABLE (which would error on a duplicate column).
        db = _make_db()
        cols = [r[1] for r in sqlite3.connect(db.db_path).execute(
            "PRAGMA table_info(pipeline_steps)")]
        self.assertIn("trigger_mode", cols)
        ScriptDB(db.db_path)
        ScriptDB(db.db_path)
        cols_again = [r[1] for r in sqlite3.connect(db.db_path).execute(
            "PRAGMA table_info(pipeline_steps)")]
        self.assertEqual(cols_again.count("trigger_mode"), 1)

    def test_label_color_migration_adds_both_tables(self):
        db = _make_db()
        for table in ("scripts", "pipelines"):
            cols = [r[1] for r in sqlite3.connect(db.db_path).execute(
                f"PRAGMA table_info({table})")]
            self.assertIn("label_color", cols, table)

    def test_label_color_migration_is_idempotent(self):
        # Replaying it (a version-0 reset over a current schema) must not raise
        # a duplicate-column error or add the column twice.
        db = _make_db()
        conn = sqlite3.connect(db.db_path)
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
        conn.close()
        ScriptDB(db.db_path)
        for table in ("scripts", "pipelines"):
            cols = [r[1] for r in sqlite3.connect(db.db_path).execute(
                f"PRAGMA table_info({table})")]
            self.assertEqual(cols.count("label_color"), 1, table)


class TestRunMigrations(unittest.TestCase):
    """The migration runner advances user_version, runs each step once, in order."""

    def _mem(self):
        return sqlite3.connect(":memory:")

    def test_runs_in_order_and_stamps(self):
        conn = self._mem()
        calls = []
        migs = {1: lambda c: calls.append(1),
                2: lambda c: calls.append(2),
                3: lambda c: calls.append(3)}
        final = _run_migrations(conn, migs, 3)
        self.assertEqual(calls, [1, 2, 3])
        self.assertEqual(final, 3)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)
        conn.close()

    def test_runs_only_pending(self):
        conn = self._mem()
        conn.execute("PRAGMA user_version = 2")
        calls = []
        migs = {2: lambda c: calls.append(2), 3: lambda c: calls.append(3)}
        _run_migrations(conn, migs, 3)
        self.assertEqual(calls, [3])  # version 2 already applied
        conn.close()

    def test_tolerates_version_gaps(self):
        conn = self._mem()
        calls = []
        migs = {3: lambda c: calls.append(3)}  # no 1 or 2 registered
        final = _run_migrations(conn, migs, 3)
        self.assertEqual(calls, [3])
        self.assertEqual(final, 3)
        conn.close()

    def test_noop_when_up_to_date(self):
        conn = self._mem()
        conn.execute("PRAGMA user_version = 5")
        calls = []
        _run_migrations(conn, {}, 5)
        self.assertEqual(calls, [])
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 5)
        conn.close()

# ---------------------------------------------------------------------------
# Quick Run path containment and name resolution (ryos.quickrun)
# ---------------------------------------------------------------------------

import tempfile as _tempfile  # noqa: E402

from ryos.quickrun import _is_inside, resolve  # noqa: E402


class TestIsInside(unittest.TestCase):
    """Directory-traversal guard for user-typed quick-run paths."""

    def test_direct_child_is_inside(self):
        self.assertTrue(_is_inside("/base/sub/x.py", "/base"))

    def test_base_itself_is_inside(self):
        self.assertTrue(_is_inside("/base", "/base"))

    def test_sibling_is_outside(self):
        self.assertFalse(_is_inside("/other/x.py", "/base"))

    def test_prefix_lookalike_is_outside(self):
        # "/baseball" must not count as inside "/base".
        self.assertFalse(_is_inside("/baseball/x.py", "/base"))

    def test_a_root_base_holds_everything_under_it(self):
        root = os.path.abspath(os.sep)
        self.assertTrue(_is_inside(os.path.join(root, "x", "a.py"), root))
        self.assertTrue(_is_inside(root, root))

    def test_empty_args_are_outside(self):
        self.assertFalse(_is_inside("", "/base"))
        self.assertFalse(_is_inside("/base/x", ""))


class TestResolve(unittest.TestCase):
    """Resolving a typed name/path to a script under a base directory."""

    def _touch(self, base, *parts):
        p = Path(base, *parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# x", encoding="utf-8")
        return p

    def test_empty_query(self):
        with _tempfile.TemporaryDirectory() as base:
            self.assertEqual(resolve(base, "   "), (None, [], "Please enter a script name."))

    def test_single_match(self):
        with _tempfile.TemporaryDirectory() as base:
            self._touch(base, "foo.py")
            abs_path, candidates, err = resolve(base, "foo")
            self.assertEqual((candidates, err), ([], ""))
            self.assertEqual(os.path.basename(abs_path), "foo.py")

    def test_no_match(self):
        with _tempfile.TemporaryDirectory() as base:
            self._touch(base, "foo.py")
            abs_path, candidates, err = resolve(base, "nope")
            self.assertIsNone(abs_path)
            self.assertEqual(candidates, [])
            self.assertIn("No script found", err)

    def test_multiple_matches(self):
        with _tempfile.TemporaryDirectory() as base:
            self._touch(base, "a", "foo.py")
            self._touch(base, "b", "foo.py")
            abs_path, candidates, err = resolve(base, "foo")
            self.assertIsNone(abs_path)
            self.assertEqual(err, "")
            self.assertEqual(len(candidates), 2)

    def test_path_style_query_inside(self):
        with _tempfile.TemporaryDirectory() as base:
            self._touch(base, "sub", "bar.py")
            abs_path, candidates, err = resolve(base, "sub/bar.py")
            self.assertEqual((candidates, err), ([], ""))
            self.assertEqual(os.path.basename(abs_path), "bar.py")

    def test_traversal_attempt_rejected(self):
        with _tempfile.TemporaryDirectory() as base:
            abs_path, candidates, err = resolve(base, "../escape.txt")
            self.assertIsNone(abs_path)
            self.assertEqual(candidates, [])
            self.assertIn("outside the base folder", err)

    def test_skip_dirs_ignored(self):
        with _tempfile.TemporaryDirectory() as base:
            self._touch(base, "__pycache__", "hidden.py")  # only match is in a skipped dir
            abs_path, candidates, err = resolve(base, "hidden")
            self.assertIsNone(abs_path)
            self.assertIn("No script found", err)

# ---------------------------------------------------------------------------
# Job container + elapsed-time formatting (ryos.jobs)
# ---------------------------------------------------------------------------

from datetime import datetime as _dt  # noqa: E402

from ryos.jobs import Job, format_elapsed  # noqa: E402


class TestFormatElapsed(unittest.TestCase):
    """The running-row time label shown next to each job."""

    def test_seconds_only(self):
        start = _dt(2026, 6, 10, 14, 3, 9)
        self.assertEqual(format_elapsed(start, _dt(2026, 6, 10, 14, 3, 14)), "14:03:09  ·  5s")

    def test_zero(self):
        start = _dt(2026, 6, 10, 9, 0, 0)
        self.assertEqual(format_elapsed(start, start), "09:00:00  ·  0s")

    def test_one_minute_pads_seconds(self):
        start = _dt(2026, 6, 10, 0, 0, 0)
        self.assertEqual(format_elapsed(start, _dt(2026, 6, 10, 0, 1, 5)), "00:00:00  ·  1m 05s")

    def test_exact_minute(self):
        start = _dt(2026, 6, 10, 0, 0, 0)
        self.assertEqual(format_elapsed(start, _dt(2026, 6, 10, 0, 10, 0)), "00:00:00  ·  10m 00s")

    def test_minutes_not_capped_at_60(self):
        start = _dt(2026, 6, 10, 0, 0, 0)
        self.assertEqual(format_elapsed(start, _dt(2026, 6, 10, 1, 1, 1)), "00:00:00  ·  61m 01s")


class TestJob(unittest.TestCase):
    """Job state container construction and defaults."""

    def test_defaults(self):
        j = Job(1, "script", 5, None, "Test", "tab1", "grp")
        self.assertEqual((j.job_id, j.kind, j.script_id), (1, "script", 5))
        self.assertEqual(j.pipeline_queue, [])
        self.assertEqual(j.pipeline_total, 0)
        self.assertFalse(j.stopped)
        self.assertIsNone(j.current_process)

    def test_pipeline_queues_are_independent(self):
        # Guards against a shared mutable default argument.
        a = Job(1, "s", 1, None, "a", "t", "g")
        b = Job(2, "s", 2, None, "b", "t", "g")
        a.pipeline_queue.append("step")
        self.assertEqual(b.pipeline_queue, [])

    def test_active_processes_filters_exited_and_none(self):
        class _FakeProc:
            def __init__(self, exit_code):
                self._exit_code = exit_code

            def poll(self):
                return self._exit_code

        running1 = _FakeProc(None)
        running2 = _FakeProc(None)
        exited = _FakeProc(0)
        j = Job(1, "pipeline", None, 9, "P", "t", "g")
        j.processes = {None: None, "a": running1, "b": exited, "c": running2}
        self.assertEqual(set(j.active_processes()), {running1, running2})

# ---------------------------------------------------------------------------
# resolve_interpreter + _script_tag (ryos.interpreter)
# ---------------------------------------------------------------------------

from ryos.interpreter import resolve_interpreter, _script_tag  # noqa: E402


class TestResolveInterpreter(unittest.TestCase):
    """Effective interpreter: stored value wins, else auto-detect; never RYOS.exe."""

    def test_stored_value_used(self):
        self.assertEqual(resolve_interpreter("x.py", "python3"), "python3")

    def test_blank_stored_falls_back_to_detect(self):
        self.assertEqual(resolve_interpreter("x.py", ""), sys.executable)
        self.assertEqual(resolve_interpreter("x.js", "   "), "node")

    def test_stored_is_trimmed(self):
        self.assertEqual(resolve_interpreter("x.py", "  node  "), "node")

    def test_ryos_exe_is_rejected_and_redetected(self):
        # A stored interpreter pointing at RYOS itself (a stale compiled-build
        # entry) must not relaunch the app — it falls back to detection.
        self.assertEqual(resolve_interpreter("x.py", "RYOS.exe"), sys.executable)
        self.assertEqual(resolve_interpreter("x.js", "/usr/local/bin/ryos.exe"), "node")
        self.assertEqual(resolve_interpreter("x.js", "ryos"), "node")

    def test_old_powershell_defaults_run_under_bypass(self):
        # Dropping a file and Quick Run store the detected interpreter, so
        # scripts added before the fix hold "powershell"; the dialog offered
        # "powershell -File". Both were refused by the default policy.
        bypass = "powershell -ExecutionPolicy Bypass -File"
        for stored in ("powershell", "powershell -File", "  PowerShell -file ",
                       "powershell.exe", "powershell.exe -File"):
            with self.subTest(stored=stored):
                self.assertEqual(resolve_interpreter("x.ps1", stored), bypass)
        # Anything else the user typed is theirs.
        self.assertEqual(resolve_interpreter("x.ps1", "pwsh -File"), "pwsh -File")
        self.assertEqual(resolve_interpreter("x.ps1", "powershell -NoProfile -File"),
                         "powershell -NoProfile -File")
        # And only for .ps1 files.
        self.assertEqual(resolve_interpreter("x.txt", "powershell"), "powershell")

    @unittest.skipUnless(sys.platform == "win32", "PowerShell execution policy is Windows")
    def test_a_ps1_really_runs(self):
        # Under the machine's own policy -- Restricted by default -- through
        # the same path a run takes. It failed before the fix.
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "hi.ps1")
            with open(script, "w", encoding="utf-8") as f:
                f.write('Write-Output "ps1 ran with $($args -join \',\')"\n')
            for stored in ("", "powershell"):
                with self.subTest(stored=stored):
                    cmd = build_command(script, "a b",
                                        resolve_interpreter(script, stored))
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertIn("ps1 ran with a,b", r.stdout)


class TestScriptTag(unittest.TestCase):
    """Badge label/colour shown on a script card."""

    def test_known_extension(self):
        self.assertEqual(_script_tag("a.py"), ("Python", "#2B5B84"))
        self.assertEqual(_script_tag("a.ps1"), ("PowerShell", "#1A3A6C"))

    def test_case_insensitive(self):
        self.assertEqual(_script_tag("DEPLOY.PY"), ("Python", "#2B5B84"))

    def test_unknown_extension_uppercased(self):
        self.assertEqual(_script_tag("data.xyz"), ("XYZ", "#555555"))

    def test_no_extension(self):
        self.assertEqual(_script_tag("Makefile"), ("Script", "#555555"))


# ---------------------------------------------------------------------------
# Settings load/save (ryos.settings) — the #2 error-handling fix
# ---------------------------------------------------------------------------

import ryos.settings as _settings_mod  # noqa: E402

from ryos.settings import _SETTINGS_DEFAULTS, _load_settings, _save_settings  # noqa: E402


class TestSettings(unittest.TestCase):
    """Loading tolerates missing/corrupt files; saving round-trips."""

    def setUp(self):
        self._orig_path = _settings_mod._SETTINGS_PATH
        self._dir = tempfile.mkdtemp()
        _settings_mod._SETTINGS_PATH = Path(self._dir) / "settings.json"

    def tearDown(self):
        _settings_mod._SETTINGS_PATH = self._orig_path

    def test_missing_file_returns_defaults(self):
        self.assertEqual(_load_settings(), dict(_SETTINGS_DEFAULTS))

    def test_corrupt_file_falls_back_to_defaults(self):
        _settings_mod._SETTINGS_PATH.write_text("{ not valid json", encoding="utf-8")
        loaded = _load_settings()
        self.assertEqual(loaded["theme"], _SETTINGS_DEFAULTS["theme"])
        self.assertEqual(len(loaded), len(_SETTINGS_DEFAULTS))

    def test_stored_values_override_defaults(self):
        _settings_mod._SETTINGS_PATH.write_text(
            json.dumps({"theme": "dark", "window_width": 999}), encoding="utf-8")
        loaded = _load_settings()
        self.assertEqual(loaded["theme"], "dark")
        self.assertEqual(loaded["window_width"], 999)
        self.assertEqual(loaded["card_size"], _SETTINGS_DEFAULTS["card_size"])  # untouched

    def test_unknown_keys_preserved(self):
        # Forward-compat: a key written by a newer version survives the merge.
        _settings_mod._SETTINGS_PATH.write_text(json.dumps({"future_flag": True}), encoding="utf-8")
        self.assertTrue(_load_settings()["future_flag"])

    def test_save_then_load_roundtrip(self):
        d = dict(_SETTINGS_DEFAULTS)
        d["theme"] = "dark"
        d["window_height"] = 720
        _save_settings(d)
        loaded = _load_settings()
        self.assertEqual(loaded["theme"], "dark")
        self.assertEqual(loaded["window_height"], 720)

    def test_close_to_tray_roundtrips(self):
        d = dict(_SETTINGS_DEFAULTS)
        d["close_to_tray"] = True
        _save_settings(d)
        loaded = _load_settings()
        self.assertTrue(loaded["close_to_tray"])

    def test_close_to_tray_defaults_false_for_old_settings_file(self):
        # An old settings.json written before this feature existed simply
        # lacks the key; the merge with _SETTINGS_DEFAULTS must fill it in.
        _settings_mod._SETTINGS_PATH.write_text(
            json.dumps({"theme": "dark"}), encoding="utf-8")
        loaded = _load_settings()
        self.assertEqual(loaded["close_to_tray"], _SETTINGS_DEFAULTS["close_to_tray"])
        self.assertFalse(loaded["close_to_tray"])

    def test_prompt_close_to_tray_defaults_true_for_old_settings_file(self):
        # An old settings.json written before this feature existed simply
        # lacks the key; the merge with _SETTINGS_DEFAULTS must fill it in.
        _settings_mod._SETTINGS_PATH.write_text(
            json.dumps({"theme": "dark"}), encoding="utf-8")
        loaded = _load_settings()
        self.assertEqual(loaded["prompt_close_to_tray"], _SETTINGS_DEFAULTS["prompt_close_to_tray"])
        self.assertTrue(loaded["prompt_close_to_tray"])

    def test_prompt_close_to_tray_roundtrips(self):
        d = dict(_SETTINGS_DEFAULTS)
        d["prompt_close_to_tray"] = False
        _save_settings(d)
        loaded = _load_settings()
        self.assertFalse(loaded["prompt_close_to_tray"])


# ---------------------------------------------------------------------------
# single_instance — mutex + localhost socket handshake guard
# ---------------------------------------------------------------------------

import ryos.single_instance as _single_instance_mod  # noqa: E402


class TestSignalExisting(unittest.TestCase):
    """_signal_existing() must never raise, only return False, on any bad input."""

    def setUp(self):
        self._orig_lock_path = _single_instance_mod._LOCK_PATH
        self._dir = tempfile.mkdtemp()
        _single_instance_mod._LOCK_PATH = Path(self._dir) / "instance.lock"

    def tearDown(self):
        _single_instance_mod._LOCK_PATH = self._orig_lock_path

    def test_missing_lock_file(self):
        self.assertFalse(_single_instance_mod._signal_existing("RESTORE"))

    def test_truncated_invalid_json(self):
        _single_instance_mod._LOCK_PATH.write_text("{ not valid json", encoding="utf-8")
        self.assertFalse(_single_instance_mod._signal_existing("RESTORE"))

    def test_unreachable_closed_port(self):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
        probe.close()  # port is now closed; nothing is listening on it
        _single_instance_mod._LOCK_PATH.write_text(
            json.dumps({"port": closed_port, "token": "tok", "pid": 1}), encoding="utf-8")
        self.assertFalse(_single_instance_mod._signal_existing("RESTORE"))


class TestInstanceListener(unittest.TestCase):
    """The running app's side of the handshake, over a real loopback socket."""

    def setUp(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(4)
        self.port = sock.getsockname()[1]
        self.lock = _single_instance_mod.SingleInstance(sock=sock, token="tok")
        self.addCleanup(self.lock.release)

    def _send(self, *parts, pause=0.0):
        import time as _time
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as c:
            for i, part in enumerate(parts):
                if i:
                    _time.sleep(pause)
                c.sendall(part)
            return c.recv(16)

    def _verb(self):
        return self.lock.signals.get(timeout=3)

    def test_a_whole_message(self):
        self.assertEqual(self._send(b"tok RESTORE_CURSOR\n"), b"OK\n")
        self.assertEqual(self._verb(), "RESTORE_CURSOR")

    def test_a_message_in_two_pieces_keeps_its_verb(self):
        # The listener read one chunk and closed: the verb was lost, and
        # closing with the rest unread reset the connection on Windows.
        self.assertEqual(self._send(b"tok", b" RESTORE_CURSOR\n", pause=0.2), b"OK\n")
        self.assertEqual(self._verb(), "RESTORE_CURSOR")

    def test_the_caller_closes_first(self):
        # The listener used to shut its side down right after replying, which
        # made it the side that closed first: Windows then kept each
        # connection in TIME_WAIT on the listener's port, and a new
        # connection that reused a client port collided with one and was
        # reset (WinError 10054) -- about 1 handshake in 100 when they came
        # quickly. The caller reads the reply and closes; the listener waits.
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as c:
            c.sendall(b"nope RESTORE\n")
            self.assertEqual(c.recv(16), b"NO\n")
            c.settimeout(0.3)
            with self.assertRaises(socket.timeout, msg="the listener closed first"):
                c.recv(16)

    def test_a_wrong_token_is_refused_without_a_signal(self):
        # An explicit refusal, not just a close: on Windows loopback a close
        # with nothing sent was sometimes never seen, and the caller hung.
        for _ in range(20):
            self.assertEqual(self._send(b"nope RESTORE\n"), b"NO\n")
        self.assertTrue(self.lock.signals.empty())


# ---------------------------------------------------------------------------
# JobRegistry — job bookkeeping extracted from RYOSApp (ryos.jobs)
# ---------------------------------------------------------------------------

from ryos.jobs import JobRegistry  # noqa: E402


class TestJobRegistry(unittest.TestCase):
    """Id allocation, add/get/remove, group filtering, and emptiness checks."""

    def _job(self, jid, group="g"):
        return Job(jid, "script", jid, None, f"n{jid}", f"job:{jid}", group)

    def test_new_id_is_monotonic(self):
        r = JobRegistry()
        self.assertEqual([r.new_id(), r.new_id(), r.new_id()], [1, 2, 3])

    def test_add_get_all(self):
        r = JobRegistry()
        j = self._job(1)
        r.add(j)
        self.assertIs(r.get(1), j)
        self.assertEqual(r.all(), [j])

    def test_get_missing_returns_none(self):
        self.assertIsNone(JobRegistry().get(99))

    def test_remove(self):
        r = JobRegistry()
        r.add(self._job(1))
        r.remove(1)
        self.assertIsNone(r.get(1))
        self.assertEqual(r.all(), [])

    def test_remove_missing_is_noop(self):
        r = JobRegistry()
        r.remove(123)
        self.assertEqual(len(r), 0)

    def test_in_group_filters(self):
        r = JobRegistry()
        r.add(self._job(1, "a"))
        r.add(self._job(2, "b"))
        r.add(self._job(3, "a"))
        self.assertEqual({j.job_id for j in r.in_group("a")}, {1, 3})
        self.assertEqual(r.in_group("none"), [])

    def test_len_and_bool(self):
        r = JobRegistry()
        self.assertFalse(r)
        self.assertEqual(len(r), 0)
        r.add(self._job(1))
        self.assertTrue(r)
        self.assertEqual(len(r), 1)

    def test_all_is_a_snapshot(self):
        # all() returns a list copy, so removing during iteration is safe.
        r = JobRegistry()
        r.add(self._job(1))
        r.add(self._job(2))
        for j in r.all():
            r.remove(j.job_id)
        self.assertEqual(len(r), 0)


# ---------------------------------------------------------------------------
# ScriptDB — groups
# ---------------------------------------------------------------------------

class TestDeletesLeaveNothingBehind(unittest.TestCase):
    """Deleting a script takes its steps, presets and schedule with it.

    Nothing in the schema cascades. Before this, a deleted script's pipeline
    steps stayed -- invisible, because every step query joins the scripts
    table -- so a pipeline showed and ran as empty while its steps were still
    stored. A real database was found with 59 such steps and no scripts.
    """

    def setUp(self):
        import json as _json
        self.json = _json
        self.db = _make_db()
        self.db.create_group("G")
        self.gone = self.db.add("Gone", "/gone.py", "", "", "G")
        self.kept = self.db.add("Kept", "/kept.py", "", "", "G")
        self.pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(self.pid, self.gone)
        self.db.add_pipeline_step(self.pid, self.kept)
        for sid in (self.gone, self.kept):
            self.db.replace_param_presets(sid, [("a", "--a")])
            self.db.add_schedule("script", script_id=sid, spec_type="daily",
                                 spec=self.json.dumps({"at": "09:00"}))
        self.db.record_run("script", name="Gone", script_id=self.gone,
                           started_at="2026-09-25T10:00:00", status="ok")

    def _count(self, sql, *args):
        conn = sqlite3.connect(self.db.db_path)
        try:
            return conn.execute(sql, args).fetchone()[0]
        finally:
            conn.close()

    def _left_for(self, sid):
        return (self._count("SELECT COUNT(*) FROM pipeline_steps WHERE script_id=?", sid),
                self._count("SELECT COUNT(*) FROM script_param_presets WHERE script_id=?", sid),
                self._count("SELECT COUNT(*) FROM schedules WHERE script_id=?", sid))

    def test_delete_takes_steps_presets_and_schedule(self):
        self.db.delete(self.gone)
        self.assertEqual(self._left_for(self.gone), (0, 0, 0))
        self.assertEqual(self._left_for(self.kept), (1, 1, 1))
        self.assertEqual([s[1] for s in self.db.list_pipeline_steps(self.pid)], [self.kept])

    def test_run_history_is_kept(self):
        self.db.delete(self.gone)
        self.assertEqual(self._count("SELECT COUNT(*) FROM runs WHERE script_id=?",
                                     self.gone), 1)

    def test_delete_many(self):
        self.db.delete_many([self.gone, self.kept])
        self.assertEqual(self._left_for(self.gone), (0, 0, 0))
        self.assertEqual(self._left_for(self.kept), (0, 0, 0))

    def test_delete_all_keeps_the_pipelines(self):
        self.db.delete_all()
        self.assertEqual(self._count("SELECT COUNT(*) FROM pipeline_steps"), 0)
        self.assertEqual(self._count("SELECT COUNT(*) FROM script_param_presets"), 0)
        self.assertEqual(self._count("SELECT COUNT(*) FROM schedules"), 0)
        self.assertEqual(self._count("SELECT COUNT(*) FROM pipelines"), 1)

    def test_delete_pipeline_takes_its_schedule(self):
        self.db.add_schedule("pipeline", pipeline_id=self.pid, spec_type="daily",
                             spec=self.json.dumps({"at": "09:00"}))
        self.db.delete_pipeline(self.pid)
        self.assertIsNone(self.db.get_schedule(pipeline_id=self.pid))
        # A script's schedule is not the pipeline's.
        self.assertIsNotNone(self.db.get_schedule(script_id=self.kept))

    def test_pipelines_using(self):
        other = self.db.create_pipeline("another", "G")
        self.db.add_pipeline_step(other, self.gone)
        self.assertEqual(self.db.pipelines_using([self.gone]), ["another", "P"])
        self.assertEqual(self.db.pipelines_using([self.kept]), ["P"])
        self.assertEqual(self.db.pipelines_using([]), [])
        lone = self.db.add("Lone", "/lone.py", "", "", "G")
        self.assertEqual(self.db.pipelines_using([lone]), [])


class TestOrphanMigration(unittest.TestCase):
    """Migration 8 clears what earlier deletes left behind, and only that."""

    def _orphaned_db(self):
        import json as _json
        db = _make_db()
        db.create_group("G")
        sid = db.add("S", "/s.py", "", "", "G")
        pid = db.create_pipeline("P", "G")
        db.add_pipeline_step(pid, sid)
        empty = db.create_pipeline("Empty", "G")
        db.replace_param_presets(sid, [("a", "--a")])
        db.add_schedule("script", script_id=sid, spec_type="daily",
                        spec=_json.dumps({"at": "09:00"}))
        doomed = db.create_pipeline("Doomed", "G")
        db.add_schedule("pipeline", pipeline_id=doomed, spec_type="daily",
                        spec=_json.dumps({"at": "09:00"}))
        # The old deletes: the row only.
        conn = sqlite3.connect(db.db_path)
        conn.execute("DELETE FROM scripts WHERE id=?", (sid,))
        conn.execute("DELETE FROM pipelines WHERE id=?", (doomed,))
        conn.execute("PRAGMA user_version = 7")
        conn.commit()
        conn.close()
        return db, pid, empty

    def _count(self, db, table):
        conn = sqlite3.connect(db.db_path)
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    def test_orphans_are_cleared_on_open(self):
        db, pid, empty = self._orphaned_db()
        self.assertEqual(self._count(db, "pipeline_steps"), 1)
        reopened = ScriptDB(db.db_path)
        for table in ("pipeline_steps", "script_param_presets", "schedules"):
            with self.subTest(table=table):
                self.assertEqual(self._count(reopened, table), 0)
        self.assertEqual(_user_version(reopened.db_path), SCHEMA_VERSION)

    def test_pipelines_themselves_stay(self):
        db, pid, empty = self._orphaned_db()
        reopened = ScriptDB(db.db_path)
        names = sorted(p[1] for p in reopened.list_pipelines("G"))
        self.assertEqual(names, ["Empty", "P"])

    def test_live_rows_are_untouched_and_it_is_safe_twice(self):
        from ryos.db import _migrate_drop_orphans
        import json as _json
        db = _make_db()
        db.create_group("G")
        sid = db.add("S", "/s.py", "", "", "G")
        pid = db.create_pipeline("P", "G")
        db.add_pipeline_step(pid, sid)
        db.replace_param_presets(sid, [("a", "--a")])
        db.add_schedule("pipeline", pipeline_id=pid, spec_type="daily",
                        spec=_json.dumps({"at": "09:00"}))
        conn = sqlite3.connect(db.db_path)
        _migrate_drop_orphans(conn)
        _migrate_drop_orphans(conn)
        conn.commit()
        conn.close()
        for table in ("pipeline_steps", "script_param_presets", "schedules"):
            with self.subTest(table=table):
                self.assertEqual(self._count(db, table), 1)


class TestCompatibleFrom(unittest.TestCase):
    """The guard against data a newer RYOS reshaped (release-2.3.0 plan, A3):
    refused whole, before anything writes; additive upgrades never trip it."""

    def _db_at(self, value):
        db = _make_db()
        with sqlite3.connect(db.db_path) as conn:
            conn.execute("UPDATE meta SET value=? WHERE key='compatible_from'", (value,))
        return db.db_path

    def test_a_new_database_records_it(self):
        from ryos.db import COMPATIBLE_FROM
        db = _make_db()
        with sqlite3.connect(db.db_path) as conn:
            self.assertEqual(conn.execute(
                "SELECT value FROM meta WHERE key='compatible_from'").fetchone(),
                (str(COMPATIBLE_FROM),))

    def test_equal_older_or_missing_opens(self):
        from ryos.db import COMPATIBLE_FROM
        for value in (str(COMPATIBLE_FROM), "0", "junk"):
            with self.subTest(value=value):
                ScriptDB(self._db_at(value))
        # A database from before the table (2.2.0 and older) opens and gets it.
        path = self._db_at(str(COMPATIBLE_FROM))
        with sqlite3.connect(path) as conn:
            conn.execute("DROP TABLE meta")
            conn.execute("PRAGMA user_version = 9")
        ScriptDB(path)

    def test_newer_is_refused_and_left_alone(self):
        from ryos.db import COMPATIBLE_FROM, NewerDatabaseError
        path = self._db_at(str(COMPATIBLE_FROM + 1))
        before = Path(path).read_bytes()
        with self.assertRaises(NewerDatabaseError) as cm:
            ScriptDB(path)
        self.assertIn("newer RYOS", str(cm.exception))
        self.assertIn("Nothing was changed", str(cm.exception))
        self.assertEqual(Path(path).read_bytes(), before)

    def test_the_cli_refuses_with_125(self):
        import io as _io
        from ryos import cli as _cli
        from ryos.db import COMPATIBLE_FROM
        path = self._db_at(str(COMPATIBLE_FROM + 1))
        err = _io.StringIO()
        with mock.patch("ryos.cli.ScriptDB", side_effect=lambda: ScriptDB(path)):
            code = _cli.main(["list"], settings={}, out=_io.StringIO(), err=err)
        self.assertEqual(code, _cli.EXIT_REFUSED)
        self.assertIn("newer RYOS", err.getvalue())

    def test_read_compatible_from_reads_without_writing(self):
        from ryos.db import read_compatible_from
        missing = Path(tempfile.mkdtemp()) / "nothing.db"
        self.assertEqual(read_compatible_from(missing), 1)
        self.assertFalse(missing.exists())
        path = self._db_at("4")
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        self.assertEqual(read_compatible_from(path), 4)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
        with sqlite3.connect(path) as conn:
            conn.execute("DROP TABLE meta")
        self.assertEqual(read_compatible_from(path), 1)
        garbage = Path(tempfile.mkdtemp()) / "garbage.db"
        garbage.write_bytes(b"this is not a database, " * 100)
        self.assertIsNone(read_compatible_from(garbage))
        self.assertEqual(garbage.read_bytes(), b"this is not a database, " * 100)


FIXTURE_DBS = Path(__file__).resolve().parent / "fixtures" / "db"
FIXTURE_TABLES = ("groups", "scripts", "pipelines", "pipeline_steps",
                  "script_param_presets", "runs", "schedules")


def fixture_counts(path) -> dict:
    """Rows per table, and how many items an agent may run, read without
    upgrading anything (tests/release_check.py counts the same way)."""
    from contextlib import closing
    with closing(sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in FIXTURE_TABLES if t in tables}
        cols = [r[1] for r in conn.execute("PRAGMA table_info(scripts)")]
        if "agent_exposed" in cols:
            counts["exposed"] = sum(conn.execute(
                f"SELECT COUNT(*) FROM {t} WHERE agent_exposed=1").fetchone()[0]
                for t in ("scripts", "pipelines"))
        counts["user_version"] = conn.execute("PRAGMA user_version").fetchone()[0]
    return counts


class TestFixtureUpgrades(unittest.TestCase):
    """A database written by each past release (tests/fixtures/db, made by
    make_fixtures.py from the release's own code) upgrades with nothing lost.
    Only copies are opened: the committed files never change."""

    def setUp(self):
        self.fixtures = sorted(FIXTURE_DBS.glob("*.db"))
        self.assertTrue(self.fixtures, f"no fixture databases in {FIXTURE_DBS}")
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_every_fixture_upgrades_with_nothing_lost(self):
        from contextlib import closing
        for fixture in self.fixtures:
            with self.subTest(fixture=fixture.name):
                copy = self.tmp / fixture.name
                shutil.copyfile(fixture, copy)
                before = fixture_counts(copy)
                with closing(sqlite3.connect(copy)) as conn:
                    names = sorted(r[0] for r in conn.execute("SELECT name FROM scripts"))
                db = ScriptDB(copy)
                after = fixture_counts(copy)
                self.assertEqual(after.pop("user_version"), SCHEMA_VERSION)
                before.pop("user_version")
                if "exposed" not in before:          # older than agent exposure
                    self.assertEqual(after.pop("exposed"), 0)
                self.assertEqual(after, before)
                self.assertEqual(sorted(r[1] for r in db.list_all()), names)
                with closing(sqlite3.connect(copy)) as conn:
                    self.assertEqual(conn.execute(
                        "SELECT value FROM meta WHERE key='compatible_from'").fetchone(),
                        ("1",))

    def test_upgrades_turn_no_failure_pattern_on(self):
        from contextlib import closing
        for fixture in self.fixtures:
            with self.subTest(fixture=fixture.name):
                copy = self.tmp / fixture.name
                shutil.copyfile(fixture, copy)
                db = ScriptDB(copy)
                with closing(sqlite3.connect(copy)) as conn:
                    self.assertEqual(conn.execute(
                        "SELECT COUNT(*) FROM failure_rules").fetchone(), (0,))
                    self.assertEqual(conn.execute(
                        "SELECT COUNT(*) FROM scripts WHERE fail_on_common != 0").fetchone(),
                        (0,))
                    self.assertEqual(conn.execute(
                        "SELECT COUNT(*) FROM runs WHERE failed_by IS NOT NULL").fetchone(),
                        (0,))
                for row in db.list_all():
                    self.assertEqual(db.failure_rules(row[0]), ([], False))

    def test_fixtures_hold_no_real_paths(self):
        from contextlib import closing
        for fixture in self.fixtures:
            with self.subTest(fixture=fixture.name):
                uri = f"file:{fixture.as_posix()}?mode=ro"
                with closing(sqlite3.connect(uri, uri=True)) as conn:
                    cells = [r[0] for r in conn.execute("SELECT path FROM scripts")]
                    cells += [r[0] for r in conn.execute("SELECT work_dir FROM scripts")]
                    cells += [r[0] for r in conn.execute("SELECT base_dir FROM groups")]
                for cell in filter(None, cells):
                    self.assertTrue(cell.startswith("C:\\RYOS-fixture"), cell)
                raw = fixture.read_bytes()
                for bad in (b"Users\\", b"AppData", "Users\\".encode("utf-16-le")):
                    self.assertNotIn(bad, raw)

    def test_a_fixture_per_released_schema(self):
        versions = {fixture_counts(f)["user_version"] for f in self.fixtures}
        self.assertTrue({7, 8, 9, 10} <= versions, versions)


class TestStoredAgentTicks(unittest.TestCase):
    """The ticks RYOS 2.2 and 2.3 stored for AI agents (schema v9). 2.4 has no
    use for them: it keeps each one as it is, and never sets one on a copy."""

    def setUp(self):
        self.db = _make_db()
        self.db.create_group("G")
        self.db.create_group("H")
        self.sid = self.db.add("S", "/s.py", "", "", "G")
        self.pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(self.pid, self.sid)

    def tick_both(self):
        with self.db._connect() as conn:
            conn.execute("UPDATE scripts SET agent_exposed=1")
            conn.execute("UPDATE pipelines SET agent_exposed=1")
            conn.commit()

    @staticmethod
    def ticked(db):
        with db._connect() as conn:
            return tuple([r[0] for r in conn.execute(
                f"SELECT id FROM {table} WHERE agent_exposed=1 ORDER BY id")]
                for table in ("scripts", "pipelines"))

    def test_a_new_database_still_has_the_column(self):
        with self.db._connect() as conn:
            for table in ("scripts", "pipelines"):
                with self.subTest(table=table):
                    self.assertIn("agent_exposed", [
                        r[1] for r in conn.execute(f"PRAGMA table_info({table})")])

    def test_the_migration_ticks_nothing_and_is_safe_twice(self):
        from ryos.db import _migrate_agent_exposed
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE scripts (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("CREATE TABLE pipelines (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO scripts (name) VALUES ('old')")
        conn.execute("INSERT INTO pipelines (name) VALUES ('old')")
        _migrate_agent_exposed(conn)
        _migrate_agent_exposed(conn)
        for table in ("scripts", "pipelines"):
            with self.subTest(table=table):
                self.assertEqual(conn.execute(f"SELECT agent_exposed FROM {table}").fetchall(),
                                 [(0,)])
        conn.close()

    def test_saves_and_moves_leave_them_as_they_are(self):
        self.tick_both()
        want = ([self.sid], [self.pid])
        self.db.update(self.sid, "S2", "/other.py", "--x", "", "G")
        self.assertEqual(self.ticked(self.db), want)
        self.db.rename_pipeline(self.pid, "P2")
        self.db.add_pipeline_step(self.pid, self.sid)
        self.assertEqual(self.ticked(self.db), want)
        apply_move(self.db, "script", self.sid, "H")
        apply_move(self.db, "pipeline", self.pid, "H")
        self.assertEqual(self.ticked(self.db), want)

    def test_reopening_the_database_leaves_them_as_they_are(self):
        self.tick_both()
        self.assertEqual(self.ticked(ScriptDB(self.db.db_path)), ([self.sid], [self.pid]))

    def test_clones_and_copies_start_unticked(self):
        self.tick_both()
        self.db.clone_group("G", "G2")
        cardmenu.clone(self.db, "script", self.sid)
        cardmenu.copy_to_group(self.db, "script", self.sid, "H")
        cardmenu.clone(self.db, "pipeline", self.pid)
        cardmenu.copy_to_group(self.db, "pipeline", self.pid, "H")
        self.assertGreaterEqual(len(self.db.list_all()), 4)
        self.assertEqual(len(self.db.list_pipelines("G") + self.db.list_pipelines("G2")
                             + self.db.list_pipelines("H")), 4)
        self.assertEqual(self.ticked(self.db), ([self.sid], [self.pid]))

    def test_an_import_is_unticked(self):
        self.tick_both()
        path = Path(tempfile.mkdtemp()) / "g.json"
        self.db.export_to_file(str(path), "G")
        self.assertNotIn("agent_exposed", path.read_text(encoding="utf-8"))
        other = _make_db()
        other.import_from_file(str(path))
        self.assertEqual(len(other.list_all()), 1)
        self.assertEqual(self.ticked(other), ([], []))


class TestDeletePromptsNamePipelines(unittest.TestCase):
    """A delete that removes pipeline steps says so, naming the pipelines."""

    def test_one_script(self):
        self.assertEqual(cardmenu.delete_prompt(cardmenu.SCRIPT, "A"),
                         ("Delete", "Delete 'A'?"))
        _t, q = cardmenu.delete_prompt(cardmenu.SCRIPT, "A", ["Build"])
        self.assertIn("Its steps in pipeline 'Build' will be removed too.", q)

    def test_many_pipelines_are_capped(self):
        _t, q = cardmenu.delete_prompt(cardmenu.SCRIPT, "A", list("PQRST"))
        self.assertIn("pipelines 'P', 'Q', 'R' and 2 more", q)

    def test_a_pipeline_delete_has_no_note(self):
        self.assertEqual(cardmenu.delete_prompt(cardmenu.PIPELINE, "P", ["X"]),
                         ("Delete Pipeline", "Delete pipeline 'P'?"))

    def test_selection_and_dialog(self):
        _t, q = selection.delete_prompt(2, ["X"])
        self.assertIn("Their steps in pipeline 'X'", q)
        self.assertEqual(scriptform.delete_prompt(), scriptform.DELETE_PROMPT)
        self.assertIn("pipeline 'X'", scriptform.delete_prompt(["X"])[1])

    def test_delete_all_counts_pipelines_left_empty(self):
        self.assertNotIn("pipeline", configio.delete_all_prompt(2)[1])
        self.assertIn("Your pipeline will be kept, with no steps left.",
                      configio.delete_all_prompt(2, 1)[1])
        self.assertIn("Your 3 pipelines", configio.delete_all_prompt(2, 3)[1])

    def test_delete_all_prompt_from_the_database(self):
        db = _make_db()
        db.create_group("G")
        a = db.add("A", "/a.py", "", "", "G")
        db.add("B", "/b.py", "", "", "G")
        pid = db.create_pipeline("P", "G")
        db.add_pipeline_step(pid, a)
        db.create_pipeline("Empty already", "G")
        _t, q = configio.delete_all_prompt_from(db)
        self.assertIn("all 2 scripts", q)
        self.assertIn("Your pipeline will be kept", q)
        self.assertIsNone(configio.delete_all_prompt_from(_make_db()))


class TestScriptDBGroups(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()

    def test_create_and_list_in_sort_order(self):
        self.db.create_group("Beta")
        self.db.create_group("Alpha")
        self.assertEqual(self.db.list_groups(), ["Beta", "Alpha"])

    def test_create_group_is_idempotent(self):
        self.db.create_group("G")
        self.db.create_group("G")
        self.assertEqual(self.db.list_groups().count("G"), 1)

    def test_base_dir_get_set(self):
        self.db.create_group("G")
        self.assertEqual(self.db.get_group_base_dir("G"), "")
        self.db.set_group_base_dir("G", "/some/dir")
        self.assertEqual(self.db.get_group_base_dir("G"), "/some/dir")

    def test_list_groups_with_meta(self):
        self.db.create_group("G", base_dir="/x")
        self.assertEqual(self.db.list_groups_with_meta(), [("G", "/x")])

    def test_reorder_groups(self):
        for n in ("A", "B", "C"):
            self.db.create_group(n)
        self.db.reorder_groups(["C", "A", "B"])
        self.assertEqual(self.db.list_groups(), ["C", "A", "B"])

    def test_rename_group_propagates_to_scripts_and_pipelines(self):
        self.db.create_group("Old")
        sid = self.db.add("S", "/s.py", "", "", "Old")
        self.db.create_pipeline("P", "Old")
        self.db.rename_group("Old", "New")
        self.assertIn("New", self.db.list_groups())
        self.assertNotIn("Old", self.db.list_groups())
        rec = [r for r in self.db.list_all() if r[0] == sid][0]
        self.assertEqual(rec[8], "New")  # group_name column
        self.assertEqual([p[1] for p in self.db.list_pipelines("New")], ["P"])

    def test_delete_group_orphans_scripts_and_pipelines(self):
        self.db.create_group("G")
        sid = self.db.add("S", "/s.py", "", "", "G")
        self.db.create_pipeline("P", "G")
        self.db.delete_group("G")
        self.assertNotIn("G", self.db.list_groups())
        rec = [r for r in self.db.list_all() if r[0] == sid][0]
        self.assertEqual(rec[8], "")            # script survives, ungrouped
        self.assertEqual(self.db.list_pipelines("G"), [])

    def test_clone_group_deep_copies(self):
        self.db.create_group("Src", base_dir="/b")
        self.db.add("S1", "/b/s1.py", "a", "", "Src")
        self.db.create_pipeline("P", "Src")
        n_scripts, n_pipes = self.db.clone_group("Src", "Dst")
        self.assertEqual((n_scripts, n_pipes), (1, 1))
        self.assertEqual(self.db.get_group_base_dir("Dst"), "/b")
        self.assertEqual(len(self.db.list_pipelines("Dst")), 1)
        self.assertEqual(len([r for r in self.db.list_all() if r[8] == "Dst"]), 1)


# ---------------------------------------------------------------------------
# ScriptDB — pipelines
# ---------------------------------------------------------------------------

class TestScriptDBPipelines(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.db.create_group("G")
        self.s1 = self.db.add("One", "/one.py", "p1", "python", "G")
        self.s2 = self.db.add("Two", "/two.py", "", "node", "G")

    def test_create_and_list(self):
        pid = self.db.create_pipeline("Deploy", "G")
        self.assertEqual(self.db.list_pipelines("G"), [(pid, "Deploy", 0, None)])

    def test_add_and_list_steps_join_script_fields(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.s1)
        self.db.add_pipeline_step(pid, self.s2)
        steps = self.db.list_pipeline_steps(pid)
        # (step_id, script_id, name, path, params, interpreter, params_override)
        self.assertEqual([s[1] for s in steps], [self.s1, self.s2])
        self.assertEqual(steps[0][2:6], ("One", "/one.py", "p1", "python"))
        self.assertIsNone(steps[0][6])

    def test_update_step_params_override(self):
        pid = self.db.create_pipeline("P", "G")
        st = self.db.add_pipeline_step(pid, self.s1)
        self.db.update_pipeline_step_params(st, "--flag")
        self.assertEqual(self.db.list_pipeline_steps(pid)[0][6], "--flag")

    def test_remove_step(self):
        pid = self.db.create_pipeline("P", "G")
        st1 = self.db.add_pipeline_step(pid, self.s1)
        self.db.add_pipeline_step(pid, self.s2)
        self.db.remove_pipeline_step(st1)
        self.assertEqual([s[1] for s in self.db.list_pipeline_steps(pid)], [self.s2])

    def test_reorder_steps(self):
        pid = self.db.create_pipeline("P", "G")
        st1 = self.db.add_pipeline_step(pid, self.s1)
        st2 = self.db.add_pipeline_step(pid, self.s2)
        self.db.reorder_pipeline_steps(pid, [st2, st1])
        self.assertEqual([s[0] for s in self.db.list_pipeline_steps(pid)], [st2, st1])

    def test_new_step_defaults_to_after(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.s1)
        self.assertEqual(self.db.list_pipeline_steps(pid)[0][7], TRIGGER_AFTER)

    def test_set_step_trigger_mode(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.s1)
        st2 = self.db.add_pipeline_step(pid, self.s2)
        self.db.set_step_trigger_mode(st2, TRIGGER_WITH)
        self.assertEqual(self.db.list_pipeline_steps(pid)[1][7], TRIGGER_WITH)

    def test_set_step_trigger_mode_normalizes_first_step(self):
        # A step can never be 'with' once it lands in position 1: reordering,
        # removal, or a direct toggle can all promote a step there.
        pid = self.db.create_pipeline("P", "G")
        st1 = self.db.add_pipeline_step(pid, self.s1)
        st2 = self.db.add_pipeline_step(pid, self.s2)
        self.db.set_step_trigger_mode(st2, TRIGGER_WITH)
        # Directly toggling step 1 itself must always stay 'after'.
        self.db.set_step_trigger_mode(st1, TRIGGER_WITH)
        self.assertEqual(self.db.list_pipeline_steps(pid)[0][7], TRIGGER_AFTER)

    def test_reorder_normalizes_promoted_first_step(self):
        pid = self.db.create_pipeline("P", "G")
        st1 = self.db.add_pipeline_step(pid, self.s1)
        st2 = self.db.add_pipeline_step(pid, self.s2)
        self.db.set_step_trigger_mode(st2, TRIGGER_WITH)
        self.db.reorder_pipeline_steps(pid, [st2, st1])  # promotes st2 to position 1
        steps = self.db.list_pipeline_steps(pid)
        self.assertEqual(steps[0][0], st2)
        self.assertEqual(steps[0][7], TRIGGER_AFTER)

    def test_remove_normalizes_promoted_first_step(self):
        pid = self.db.create_pipeline("P", "G")
        st1 = self.db.add_pipeline_step(pid, self.s1)
        st2 = self.db.add_pipeline_step(pid, self.s2)
        self.db.set_step_trigger_mode(st2, TRIGGER_WITH)
        self.db.remove_pipeline_step(st1)  # promotes st2 to position 1
        steps = self.db.list_pipeline_steps(pid)
        self.assertEqual(steps[0][0], st2)
        self.assertEqual(steps[0][7], TRIGGER_AFTER)

    def test_delete_pipeline_cascades_steps(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.s1)
        self.db.delete_pipeline(pid)
        self.assertEqual(self.db.list_pipelines("G"), [])
        self.assertEqual(self.db.list_pipeline_steps(pid), [])

    def test_rename_pipeline(self):
        pid = self.db.create_pipeline("Old", "G")
        self.db.rename_pipeline(pid, "New")
        self.assertEqual(self.db.list_pipelines("G"), [(pid, "New", 0, None)])

    def test_clone_pipeline_copies_steps(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.s1)
        self.db.add_pipeline_step(pid, self.s2)
        new_id = self.db.clone_pipeline(pid)
        self.assertNotEqual(new_id, pid)
        self.assertIn("P (copy)", [p[1] for p in self.db.list_pipelines("G")])
        self.assertEqual([s[1] for s in self.db.list_pipeline_steps(new_id)], [self.s1, self.s2])

    def test_clone_missing_pipeline_raises(self):
        with self.assertRaises(ValueError):
            self.db.clone_pipeline(9999)

    def test_mark_run_status(self):
        self.db.mark_run_status(self.s1, "error")
        rec = [r for r in self.db.list_all() if r[0] == self.s1][0]
        self.assertEqual(rec[7], "error")  # last_run_status column


# ---------------------------------------------------------------------------
# ScriptDB — drag-and-drop reordering and moving between groups
# ---------------------------------------------------------------------------

class TestScriptDBReorderMove(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.db.create_group("G")

    def _script_ids(self, group):
        return [r[0] for r in self.db.list_all() if r[8] == group]

    def test_reorder_script_before(self):
        a = self.db.add("A", "/a.py", "", "", "G")
        b = self.db.add("B", "/b.py", "", "", "G")
        c = self.db.add("C", "/c.py", "", "", "G")
        self.db.reorder_script(c, "G", before_id=a)   # C jumps in front of A
        self.assertEqual(self._script_ids("G"), [c, a, b])

    def test_reorder_script_append_when_before_none(self):
        a = self.db.add("A", "/a.py", "", "", "G")
        b = self.db.add("B", "/b.py", "", "", "G")
        self.db.reorder_script(a, "G", before_id=None)  # A goes to the end
        self.assertEqual(self._script_ids("G"), [b, a])

    def test_move_script_to_group(self):
        self.db.create_group("H")
        a = self.db.add("A", "/a.py", "", "", "G")
        self.db.move_to_group(a, "H")
        self.assertEqual([r[8] for r in self.db.list_all() if r[0] == a], ["H"])
        self.assertEqual(self._script_ids("G"), [])

    def test_reorder_pipeline_before(self):
        p1 = self.db.create_pipeline("P1", "G")
        p2 = self.db.create_pipeline("P2", "G")
        p3 = self.db.create_pipeline("P3", "G")
        self.db.reorder_pipeline(p3, "G", before_id=p1)
        self.assertEqual([p[0] for p in self.db.list_pipelines("G")], [p3, p1, p2])

    def test_move_pipeline_to_group(self):
        self.db.create_group("H")
        p = self.db.create_pipeline("P", "G")
        self.db.move_pipeline_to_group(p, "H")
        self.assertEqual([x[0] for x in self.db.list_pipelines("H")], [p])
        self.assertEqual(self.db.list_pipelines("G"), [])


# ---------------------------------------------------------------------------
# ScriptDB — export/import round-trip with pipelines (and the preset boundary)
# ---------------------------------------------------------------------------

class TestExportImportPipelines(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()

    def test_roundtrip_preserves_pipeline_steps_and_base_dir(self):
        self.db.create_group("Deploy", base_dir="/srv")
        s1 = self.db.add("Build", "/srv/build.py", "", "python", "Deploy")
        s2 = self.db.add("Ship", "/srv/ship.sh", "", "bash", "Deploy")
        pid = self.db.create_pipeline("Release", "Deploy")
        self.db.add_pipeline_step(pid, s1)
        self.db.add_pipeline_step(pid, s2)
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        self.db.export_to_file(path)

        db2 = _make_db()
        db2.import_from_file(path, replace=False)
        self.assertEqual(db2.get_group_base_dir("Deploy"), "/srv")
        pipes = db2.list_pipelines("Deploy")
        self.assertEqual([p[1] for p in pipes], ["Release"])
        steps = db2.list_pipeline_steps(pipes[0][0])
        self.assertEqual([s[3] for s in steps], ["/srv/build.py", "/srv/ship.sh"])  # wired by path, in order

    def test_roundtrip_preserves_param_presets(self):
        # Param presets are embedded per-script in the export (format v3) and
        # restored on import, wired to the re-created script.
        sid = self.db.add("S", "/s.py", "", "")
        self.db.replace_param_presets(sid, [("Fast", "--fast"), ("Slow", "--slow")])
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        self.db.export_to_file(path)
        db2 = _make_db()
        db2.import_from_file(path, replace=False)
        imported_id = db2.list_all()[0][0]
        presets = db2.list_param_presets(imported_id)
        self.assertEqual([(p[1], p[2]) for p in presets], [("Fast", "--fast"), ("Slow", "--slow")])


# ---------------------------------------------------------------------------
# Quick Run input parsing + display path (ryos.quickrun)
# ---------------------------------------------------------------------------

from ryos.quickrun import display_relpath, parse_input  # noqa: E402


class TestParseInput(unittest.TestCase):
    """Splitting a quick-run entry into query + params."""

    def test_query_only(self):
        self.assertEqual(parse_input("build"), ("build", "", False))

    def test_query_with_params(self):
        self.assertEqual(parse_input("build --fast"), ("build", "--fast", True))

    def test_multiple_param_tokens_rejoined(self):
        self.assertEqual(parse_input("deploy a b c"), ("deploy", "a b c", True))

    def test_empty_and_whitespace(self):
        self.assertEqual(parse_input(""), ("", "", False))
        self.assertEqual(parse_input("   "), ("", "", False))

    def test_quoting_is_platform_aware(self):
        q, params, given = parse_input('run "hello world"')
        self.assertEqual((q, given), ("run", True))
        if os.name == "nt":
            self.assertEqual(params, '"hello world"')   # posix=False keeps quotes
        else:
            self.assertEqual(params, "hello world")      # posix strips them

    def test_unbalanced_quotes_fall_back_to_split(self):
        # shlex would raise; we fall back to a plain whitespace split.
        self.assertEqual(parse_input('a "b'), ("a", '"b', True))


class TestDisplayRelpath(unittest.TestCase):
    """The label shown for a resolved quick-run script."""

    def test_inside_base_is_relative(self):
        with tempfile.TemporaryDirectory() as base:
            abs_path = os.path.join(base, "sub", "x.py")
            self.assertEqual(display_relpath(abs_path, base), os.path.join("sub", "x.py"))

    def test_outside_base_uses_name(self):
        with tempfile.TemporaryDirectory() as base:
            outside = os.path.join(os.path.dirname(base), "zzz_other.py")
            self.assertEqual(display_relpath(outside, base), "zzz_other.py")


# ---------------------------------------------------------------------------
# working_dir_for — cwd selection for a launched command (ryos.interpreter)
# ---------------------------------------------------------------------------

from ryos.interpreter import working_dir_for  # noqa: E402


class TestWorkingDirFor(unittest.TestCase):
    """The directory a script runs from, derived from its command list."""

    def test_script_only(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "run.py")
            open(script, "w").close()
            self.assertEqual(working_dir_for([script]), d)

    def test_interpreter_prefixed_uses_script_dir(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "run.py")
            open(script, "w").close()
            # The interpreter ("python") isn't a file; the script is -> its dir wins.
            self.assertEqual(working_dir_for(["python", script, "--flag"]), d)

    def test_falls_back_to_first_arg_when_no_file(self):
        # Nothing exists on disk -> parent of cmd[0].
        self.assertEqual(working_dir_for(["python", "ghost.py"]), str(Path("python").parent))

    def test_absolute_interpreter_does_not_win_over_the_script(self):
        # Regression: the search used to start at argument 0, so a detected
        # interpreter -- which is an absolute path to a real executable, e.g.
        # sys.executable for .py -- matched first and every Python script ran
        # in the Python install directory instead of its own folder.
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "run.py")
            open(script, "w").close()
            self.assertEqual(working_dir_for([sys.executable, script]), d)

    def test_multi_token_interpreter_still_finds_the_script(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "run.ps1")
            open(script, "w").close()
            self.assertEqual(working_dir_for(["powershell", "-File", script]), d)

    def test_real_detected_command_runs_in_the_script_dir(self):
        # Through the real detection path, not a hand-built command list.
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "run.py")
            open(script, "w").close()
            cmd = build_command(script, "", resolve_interpreter(script, ""))
            self.assertEqual(working_dir_for(cmd), d)


# ---------------------------------------------------------------------------
# run_subprocess — the job execution worker (ryos.runner)
# ---------------------------------------------------------------------------

import queue as _queue  # noqa: E402

from ryos.runner import run_subprocess  # noqa: E402


class TestRunSubprocess(unittest.TestCase):
    """Runs real subprocesses and checks the queue protocol the UI consumes."""

    def _job(self):
        return Job(1, "script", 1, None, "t", "job:1", "g")

    def _drain(self, q):
        items = []
        while not q.empty():
            items.append(q.get_nowait())
        return items

    def test_success_streams_stdout_then_done_ok(self):
        q = _queue.Queue()
        run_subprocess(q, self._job(), [sys.executable, "-c", "print('hello')"], "t", 1)
        items = self._drain(q)
        self.assertIn(("stdout", 1, "hello\n"), items)
        done = items[-1]
        self.assertEqual(done[0], "done_tag")
        self.assertEqual(done[3], "ok")          # status
        self.assertIn("exit code 0", done[5])    # footer

    def test_nonzero_exit_reports_error(self):
        q = _queue.Queue()
        run_subprocess(q, self._job(), [sys.executable, "-c", "import sys; sys.exit(3)"], "t", 1)
        done = self._drain(q)[-1]
        self.assertEqual(done[0], "done_tag")
        self.assertEqual(done[3], "error")
        self.assertIn("exit code 3", done[5])

    def test_a_python_scripts_output_keeps_its_order(self):
        # stdout and stderr share one pipe; Python buffered stdout into it but
        # not stderr, so an error printed after a line arrived before it.
        q = _queue.Queue()
        code = ("import sys; print('first'); print('second', file=sys.stderr); "
                "print('third')")
        run_subprocess(q, self._job(), [sys.executable, "-c", code], "t", 1)
        lines = [i[2].strip() for i in self._drain(q) if i[0] == "stdout"]
        self.assertEqual(lines, ["first", "second", "third"])

    def test_child_env_adds_unbuffered_unless_already_set(self):
        from ryos.runner import child_env
        self.assertEqual(child_env(None, base={"PATH": "x"}),
                         {"PATH": "x", "PYTHONUNBUFFERED": "1"})
        self.assertEqual(child_env({"A": "1"}), {"A": "1", "PYTHONUNBUFFERED": "1"})
        # The machine's or the script's own value wins.
        self.assertIsNone(child_env(None, base={"PYTHONUNBUFFERED": "0"}))
        self.assertEqual(child_env({"PYTHONUNBUFFERED": "0"}), {"PYTHONUNBUFFERED": "0"})

    def test_sets_current_process(self):
        q = _queue.Queue()
        job = self._job()
        run_subprocess(q, job, [sys.executable, "-c", "pass"], "t", 1)
        self.assertIsNotNone(job.current_process)

    def test_missing_binary_reports_done_error_without_raising(self):
        q = _queue.Queue()
        run_subprocess(q, self._job(), ["__definitely_not_a_real_binary__"], "t", 7)
        items = self._drain(q)
        done = [it for it in items if it[0] == "done"]
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0][2], 7)          # script_id echoed back
        self.assertEqual(done[0][3], "error")

    def test_done_comes_when_the_script_exits_with_all_its_output_first(self):
        # Issue #26: the script leaves a process holding its output pipe
        # (a batch file's start /b, a build server) and exits. The run is
        # finished then, not when that process lets go of the pipe.
        import threading
        tmp = Path(tempfile.mkdtemp())
        pidfile = tmp / "leftover.pid"
        self.addCleanup(_kill_leftovers, pidfile)
        script = tmp / "bake.py"
        # A last line with no newline (a prompt) must not be lost either.
        script.write_text(_leaves_a_process_running(
            pidfile, tail="Press any key to continue . . . "), encoding="utf-8")
        q = _queue.Queue()
        t = threading.Thread(target=run_subprocess,
                             args=(q, self._job(), [sys.executable, str(script)], "bake", 1),
                             daemon=True)
        started = time.monotonic()
        t.start()
        t.join(_PROMPT)
        self.assertFalse(t.is_alive(), "the run waited for the process it left running")
        self.assertLess(time.monotonic() - started, _PROMPT)
        items = self._drain(q)
        kinds = [i[0] for i in items]
        self.assertEqual(kinds[-1], "done_tag")
        self.assertEqual(kinds.count("done_tag"), 1)
        self.assertEqual(items[-1][3], "error")
        self.assertIn("exit code 1", items[-1][5])
        text = "".join(i[2] for i in items if i[0] == "stdout")
        self.assertIn(_ERROR_LINE + "\n", text)
        self.assertTrue(text.endswith("Press any key to continue . . . "), repr(text))

    def _launcher_with_a_late_child(self):
        tmp = Path(tempfile.mkdtemp())
        pidfile = tmp / "child.pid"
        self.addCleanup(_kill_leftovers, pidfile)
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        script = tmp / "launcher.py"
        script.write_text(
            "import subprocess, sys\n"
            "p = subprocess.Popen([sys.executable, '-c', "
            "'import time; time.sleep(1.5); print(\"late line\", flush=True)'])\n"
            f"open({str(pidfile)!r}, 'a').write(str(p.pid) + '\\n')\n"
            "print('launched', flush=True)\n", encoding="utf-8")
        return [sys.executable, str(script)]

    def test_a_launcher_follows_its_output_to_the_end_of_the_pipe(self):
        q = _queue.Queue()
        with mock.patch("ryos.runner.DRAIN_SECONDS", 0.2):
            run_subprocess(q, self._job(), self._launcher_with_a_late_child(), "l", 1,
                           follow_leftovers=True)
        items = self._drain(q)
        text = "".join(i[2] for i in items if i[0] == "stdout")
        self.assertIn("launched\n", text)
        self.assertIn("late line\n", text)
        self.assertEqual(items[-1][0], "done_tag")

    def test_any_other_step_stops_reading_after_the_drain_window(self):
        q = _queue.Queue()
        started = time.monotonic()
        with mock.patch("ryos.runner.DRAIN_SECONDS", 0.2):
            run_subprocess(q, self._job(), self._launcher_with_a_late_child(), "l", 1)
        self.assertLess(time.monotonic() - started, 1.4)
        items = self._drain(q)
        text = "".join(i[2] for i in items if i[0] == "stdout")
        self.assertIn("launched\n", text)
        self.assertNotIn("late line", text)
        self.assertEqual(items[-1][0], "done_tag")
        time.sleep(1.8)
        self.assertEqual(self._drain(q), [])

    def test_a_byte_the_locale_cannot_decode_does_not_kill_the_run(self):
        # 0x81 is undefined in cp1252 and invalid alone in UTF-8. A strict
        # decode raised inside the worker thread, which then never posted its
        # done item: the run (and a pipeline) waited forever.
        import threading
        script = Path(tempfile.mkdtemp()) / "bytes.py"
        script.write_text("import sys\nsys.stdout.buffer.write(bytes([111, 107, 10, 0x81, 10]))\n",
                          encoding="utf-8")
        q = _queue.Queue()
        t = threading.Thread(target=run_subprocess,
                             args=(q, self._job(), [sys.executable, str(script)], "t", 1),
                             daemon=True)
        t.start()
        t.join(_PROMPT)
        items = list(q.queue)
        self.assertTrue(items and items[-1][0] == "done_tag", items)
        self.assertEqual(items[-1][3], "ok")
        self.assertIn(("stdout", 1, "ok\n"), items)


#: How long a leftover process holds the pipe: far longer than _PROMPT, so a
#: pass cannot be the leftover ending on its own.
_LINGER = 20
#: How long a run may take to be reported done after its script exits.
_PROMPT = 8
_ERROR_LINE = "error: 1 received when making data"


def _leaves_a_process_running(pidfile, tail=""):
    """A Python script that starts a process inheriting its stdout, then exits 1.

    Popen with stdout=None hands the child this process's stdout -- the RYOS
    pipe -- on Windows and Linux alike.
    """
    return (
        "import subprocess, sys\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep({_LINGER})'])\n"
        f"open({str(pidfile)!r}, 'a').write(str(p.pid) + '\\n')\n"
        f"print({_ERROR_LINE!r}, flush=True)\n"
        f"sys.stdout.write({tail!r}); sys.stdout.flush()\n"
        "sys.exit(1)\n"
    )


def _kill_leftovers(pidfile):
    # RYOS leaves the leftover alone (it may be a build server), so the test
    # cleans up after itself.
    import signal
    try:
        pids = pidfile.read_text().split()
    except OSError:
        return
    for pid in pids:
        try:
            os.kill(int(pid), signal.SIGTERM)
        except (OSError, ValueError):
            pass


class TestLogOptions(unittest.TestCase):
    """Write a log file (logging_enabled, log_level) and Log script output too
    (log_runs_output), into throwaway files and handlers."""

    def setUp(self):
        import logging
        self.logging = logging
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        root = logging.getLogger("ryos")
        saved = (list(root.handlers), root.level, root.propagate)

        def restore():
            for h in list(root.handlers):
                if h not in saved[0]:
                    h.close()
            root.handlers[:] = saved[0]
            root.setLevel(saved[1])
            root.propagate = saved[2]
        self.addCleanup(restore)

    def _flush(self):
        for h in self.logging.getLogger("ryos").handlers:
            h.flush()

    def _log_text(self, enabled, level):
        from ryos.logger import get_logger, setup_logging
        self._n = getattr(self, "_n", 0) + 1
        path = self.tmp / f"t{self._n}.log"
        setup_logging(enabled, level, path=path)
        log = get_logger("opts")
        log.debug("debug-line")
        log.info("info-line")
        log.error("error-line")
        self._flush()
        return path.read_text(encoding="utf-8") if path.exists() else None

    def test_off_writes_no_file(self):
        self.assertIsNone(self._log_text(False, "DEBUG"))

    def test_on_writes_lines_at_or_above_the_level(self):
        text = self._log_text(True, "INFO")
        self.assertNotIn("debug-line", text)
        self.assertIn("info-line", text)
        self.assertIn("error-line", text)
        text = self._log_text(True, "ERROR")
        self.assertNotIn("info-line", text)
        self.assertIn("error-line", text)
        text = self._log_text(True, "DEBUG")
        self.assertIn("debug-line", text)

    def test_script_output_reaches_the_log_only_when_asked(self):
        records = []

        class Catch(self.logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        catcher = Catch(level=self.logging.DEBUG)
        root = self.logging.getLogger("ryos")
        root.addHandler(catcher)
        root.setLevel(self.logging.DEBUG)
        for asked in (True, False):
            records.clear()
            q = _queue.Queue()
            run_subprocess(q, Job(1, "script", 1, None, "t", "job:1", "g"),
                           [sys.executable, "-c", "print('secret-output')"], "t", 1,
                           log_output=asked)
            self.assertEqual(any("secret-output" in m for m in records), asked)
            self.assertIn(("stdout", 1, "secret-output\n"), list(q.queue))

    def test_the_run_host_passes_the_option_to_every_run(self):
        from ryos.jobhost import JobHost
        for asked in (True, False):
            seen = []

            def fake_run(*args, **kwargs):
                seen.append(kwargs["log_output"])

            db = ScriptDB(self.tmp / f"{asked}.db")
            db.create_group("G")
            script = self.tmp / "s.py"
            script.write_text("pass\n", encoding="utf-8")
            sid = db.add("s", str(script), "", sys.executable, "G")
            host = JobHost(db, {"launcher_release_seconds": 0, "log_runs_output": asked},
                           call_later=lambda s, fn: None, on_output=lambda *a, **k: None)
            with mock.patch("ryos.jobhost.run_subprocess", fake_run):
                host.run_script(sid, "s", str(script), "", sys.executable)
                end = time.time() + 5
                while not seen and time.time() < end:
                    time.sleep(0.01)
            self.assertEqual(seen, [asked])


from ryos.runner import decode_output_item  # noqa: E402


class TestDecodeOutputItem(unittest.TestCase):
    """The queue protocol decoded from the consumer side (pairs with run_subprocess)."""

    def test_stdout(self):
        a = decode_output_item(("stdout", 5, "line\n"))
        self.assertEqual((a.text, a.tag, a.status, a.step_done), ("line\n", None, None, False))

    def test_stderr(self):
        a = decode_output_item(("stderr", 5, "boom\n"))
        self.assertEqual((a.text, a.tag, a.status, a.step_done), ("boom\n", "stderr", None, False))

    def test_done(self):
        a = decode_output_item(("done", 5, 9, "error", "msg"))
        self.assertEqual((a.text, a.tag, a.status, a.sid, a.step_done),
                         ("msg", "info", "error", 9, True))

    def test_done_tag(self):
        a = decode_output_item(("done_tag", 5, 9, "ok", "ok", "footer"))
        self.assertEqual((a.text, a.tag, a.status, a.sid, a.step_done),
                         ("footer", "ok", "ok", 9, True))

    def test_no_token_decodes_none(self):
        a = decode_output_item(("stdout", 5, "line\n"))
        self.assertIsNone(a.token)

    def test_stdout_with_token(self):
        a = decode_output_item(("stdout", 5, "line\n", "tok"))
        self.assertEqual((a.text, a.tag, a.token), ("line\n", None, "tok"))

    def test_stderr_with_token(self):
        a = decode_output_item(("stderr", 5, "boom\n", "tok"))
        self.assertEqual((a.text, a.tag, a.token), ("boom\n", "stderr", "tok"))

    def test_done_with_token(self):
        a = decode_output_item(("done", 5, 9, "error", "msg", "tok"))
        self.assertEqual((a.status, a.sid, a.step_done, a.token), ("error", 9, True, "tok"))

    def test_done_tag_with_token(self):
        a = decode_output_item(("done_tag", 5, 9, "ok", "ok", "footer", "tok"))
        self.assertEqual((a.status, a.sid, a.step_done, a.token), ("ok", 9, True, "tok"))

    def test_error_and_warning_lines(self):
        for kind in ("error_line", "warning_line"):
            with self.subTest(kind=kind):
                a = decode_output_item((kind, 5, "x\n"))
                self.assertEqual((a.text, a.tag, a.status, a.step_done, a.token),
                                 ("x\n", kind, None, False, None))
                a = decode_output_item((kind, 5, "x\n", "tok"))
                self.assertEqual((a.text, a.tag, a.token), ("x\n", kind, "tok"))

    def test_round_trip_with_runner(self):
        # An item produced by run_subprocess decodes to a completed step.
        q = _queue.Queue()
        run_subprocess(q, Job(1, "script", 1, None, "t", "job:1", "g"),
                       [sys.executable, "-c", "pass"], "t", 1)
        done = [decode_output_item(it) for it in list(q.queue) if it[0] == "done_tag"][0]
        self.assertTrue(done.step_done)
        self.assertEqual(done.status, "ok")


from ryos.job_controller import JobController  # noqa: E402


class _FakeDB:
    """Records mark_run_status calls so pump() can be tested without SQLite."""

    def __init__(self):
        self.marked = []

    def mark_run_status(self, sid, status):
        self.marked.append((sid, status))


class TestJobController(unittest.TestCase):
    """Pipeline sequencing, step completion, and the drain loop (pump).

    The controller is UI-free: it reaches the window only via injected
    callbacks, so it is exercised here without any Tk display.
    """

    def setUp(self):
        self.rec = {
            "output": [], "status": [], "notify": [],
            "finish": [], "rename": [], "launch": [], "started": [],
        }
        self.q = _queue.Queue()
        self.reg = JobRegistry()
        self.db = _FakeDB()
        self.ctl = JobController(
            self.reg, self.q, self.db,
            on_output=lambda tab, text, tag=None, step=None: self.rec["output"].append((tab, text, tag)),
            on_status=lambda text: self.rec["status"].append(text),
            on_notify=lambda title, body: self.rec["notify"].append((title, body)),
            on_started=lambda job: self.rec["started"].append(job.job_id),
            on_finish=lambda job: self.rec["finish"].append(job.job_id),
            on_rename=lambda job: self.rec["rename"].append(job.name),
            launch=lambda job, cmd, name, sid, token=None: self.rec["launch"].append((cmd, name, sid, token)),
            now=lambda: _dt(2020, 1, 1, 12, 0, 0),
        )
        self._tmp = tempfile.NamedTemporaryFile(suffix=".py", delete=False)
        self._tmp.write(b"print('hi')\n")
        self._tmp.close()

    def tearDown(self):
        os.unlink(self._tmp.name)

    def _step(self, sid=1, name="s1", params="", override=None, trigger_mode=TRIGGER_AFTER):
        return (sid, sid, name, self._tmp.name, params, "", override, trigger_mode)

    def _job(self, kind="script", queue=None, total=0):
        job = Job(1, kind, 1, None, "n", "job:1", "g",
                  pipeline_name="P", pipeline_queue=queue, pipeline_total=total)
        job.start_time = _dt(2020, 1, 1, 12, 0, 0)
        return job

    def test_script_ok_finishes_and_notifies(self):
        job = self._job("script")
        self.ctl.handle_step_done(job, 1, "ok")
        self.assertEqual(self.rec["status"], ["Done."])
        self.assertEqual(self.rec["finish"], [1])
        self.assertEqual(len(self.rec["notify"]), 1)
        self.assertIn("passed", self.rec["notify"][0][0])

    def test_script_error_finishes_and_notifies_failure(self):
        job = self._job("script")
        self.ctl.handle_step_done(job, 1, "error")
        self.assertEqual(self.rec["status"], ["Failed."])
        self.assertEqual(self.rec["finish"], [1])
        self.assertIn("failed", self.rec["notify"][0][0])

    def test_pipeline_ok_with_remaining_advances_not_finishes(self):
        job = self._job("pipeline", queue=[self._step(2, "s2")], total=2)
        self.ctl.handle_step_done(job, 1, "ok")
        self.assertEqual(len(self.rec["launch"]), 1)
        self.assertEqual(self.rec["launch"][0][2], 2)
        self.assertEqual(self.rec["finish"], [])
        self.assertEqual(self.rec["notify"], [])
        self.assertEqual(job.pipeline_step_idx, 1)

    def test_pipeline_ok_empty_queue_completes(self):
        job = self._job("pipeline", queue=[], total=1)
        self.ctl.handle_step_done(job, 1, "ok")
        self.assertEqual(self.rec["status"], ["Pipeline complete."])
        self.assertEqual(self.rec["finish"], [1])
        self.assertIn("Pipeline passed", self.rec["notify"][0][0])

    def test_pipeline_error_stops_and_clears_queue(self):
        job = self._job("pipeline", queue=[self._step(2, "s2")], total=2)
        job.pipeline_step_idx = 1
        self.ctl.handle_step_done(job, 1, "error")
        self.assertEqual(job.pipeline_queue, [])
        self.assertEqual(self.rec["finish"], [1])
        self.assertIn("Pipeline failed", self.rec["notify"][0][0])
        self.assertIn("step 1/2", self.rec["notify"][0][1])

    def test_run_next_advances_and_launches(self):
        job = self._job("pipeline", queue=[self._step(7, "build")], total=1)
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(job.pipeline_step_idx, 1)
        self.assertEqual(self.rec["launch"][0][2], 7)
        self.assertEqual(self.rec["rename"], [job.name])
        self.assertIn("Step 1/1", job.name)

    def test_run_next_noop_when_stopped(self):
        job = self._job("pipeline", queue=[self._step()], total=1)
        job.stopped = True
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(self.rec["launch"], [])

    def test_run_next_missing_file_posts_error_no_launch(self):
        bad = (1, 1, "gone", "/no/such/file.py", "", "", None, TRIGGER_AFTER)
        job = self._job("pipeline", queue=[bad], total=1)
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(self.rec["launch"], [])
        kinds = [self.q.get_nowait()[0] for _ in range(self.q.qsize())]
        self.assertIn("stderr", kinds)
        self.assertIn("done", kinds)

    def test_run_next_param_override_applied(self):
        job = self._job("pipeline", queue=[self._step(3, "s", params="orig", override="NEW")],
                        total=1)
        self.ctl.run_next_pipeline_step(job)
        cmd = self.rec["launch"][0][0].cmd
        self.assertIn("NEW", cmd)
        self.assertNotIn("orig", cmd)

    def test_pump_appends_stdout_text(self):
        job = self._job("script")
        self.reg.add(job)
        self.q.put(("stdout", job.job_id, "hello\n"))
        self.ctl.pump()
        self.assertEqual(self.rec["output"], [(job.tab_key, "hello\n", None)])
        self.assertEqual(self.db.marked, [])

    def test_pump_done_tag_persists_status_and_dispatches(self):
        job = self._job("script")
        self.reg.add(job)
        self.q.put(("done_tag", job.job_id, 5, "ok", "ok", "footer"))
        self.ctl.pump()
        self.assertEqual(self.db.marked, [(5, "ok")])
        self.assertEqual(self.rec["status"], ["Done."])
        self.assertEqual(self.rec["finish"], [job.job_id])

    def test_pump_empty_queue_is_noop(self):
        self.ctl.pump()
        self.assertEqual(self.rec["output"], [])
        self.assertEqual(self.db.marked, [])

    def test_pump_persists_status_even_without_registered_job(self):
        self.q.put(("done_tag", 999, 7, "error", "error", "f"))
        self.ctl.pump()
        self.assertEqual(self.db.marked, [(7, "error")])
        self.assertEqual(self.rec["finish"], [])

    def test_pump_drains_multiple_items_in_order(self):
        job = self._job("script")
        self.reg.add(job)
        self.q.put(("stdout", job.job_id, "a\n"))
        self.q.put(("stdout", job.job_id, "b\n"))
        self.ctl.pump()
        self.assertEqual([t[1] for t in self.rec["output"]], ["a\n", "b\n"])

    # --- new_job allocation + capacity ---

    def test_new_job_registers_and_fires_started(self):
        job = self.ctl.new_job("script", 1, None, "n", "g")
        self.assertEqual(job.tab_key, "job:1")
        self.assertIs(self.reg.get(job.job_id), job)
        self.assertEqual(self.rec["started"], [job.job_id])

    def test_new_job_sets_pipeline_fields(self):
        steps = [self._step(2, "s2")]
        job = self.ctl.new_job("pipeline", None, 9, "P", "g",
                               pipeline_name="P", pipeline_queue=steps, pipeline_total=1)
        self.assertEqual(job.kind, "pipeline")
        self.assertEqual(job.pipeline_total, 1)
        self.assertEqual(job.pipeline_queue, steps)

    def test_new_job_allocates_monotonic_ids(self):
        a = self.ctl.new_job("script", 1, None, "a", "g")
        b = self.ctl.new_job("script", 2, None, "b", "g")
        self.assertNotEqual(a.job_id, b.job_id)
        self.assertEqual(self.rec["started"], [a.job_id, b.job_id])

    def test_at_capacity(self):
        self.assertFalse(self.ctl.at_capacity(0))   # 0 == unlimited
        self.assertFalse(self.ctl.at_capacity(2))
        self.ctl.new_job("script", 1, None, "a", "g")
        self.ctl.new_job("script", 2, None, "b", "g")
        self.assertTrue(self.ctl.at_capacity(2))
        self.assertFalse(self.ctl.at_capacity(0))   # still unlimited
        self.assertFalse(self.ctl.at_capacity(3))

    # --- concurrent ("with previous") groups ---

    def test_a_launcher_run_on_its_own_is_released(self):
        # A launcher that opened something long-lived never reached
        # end-of-file, so it sat in Running for as long as that was up.
        job = self._job("script")
        self.reg.add(job)
        self.assertTrue(self.ctl.release_launcher_script(job, 1))
        self.assertEqual(self.rec["finish"], [1])
        self.assertIn((1, "ok"), self.db.marked)
        # What it opened keeps writing to its tab...
        self.q.put(("stdout", 1, "listening on :8080\n"))
        # ...and its eventual exit is not a second verdict on the run.
        self.q.put(("done_tag", 1, 1, "error", "stderr", "\n  exit code 1\n"))
        self.ctl.pump()
        self.assertIn(("job:1", "listening on :8080\n", None), self.rec["output"])
        self.assertNotIn((1, "error"), self.db.marked)
        self.assertEqual(self.rec["finish"], [1])

    def test_a_launcher_that_already_finished_is_not_released(self):
        job = self._job("script")
        self.reg.add(job)
        self.ctl.handle_step_done(job, 1, "ok")
        self.reg.remove(job.job_id)
        self.assertFalse(self.ctl.release_launcher_script(job, 1))
        stopped = self._job("script")
        stopped.stopped = True
        self.reg.add(stopped)
        self.assertFalse(self.ctl.release_launcher_script(stopped, 1))

    def test_parallel_steps_report_their_state_and_tag_their_lines(self):
        # Steps running side by side: each one's chip goes running -> its own
        # result, and its output lines carry the step, so the tab can colour
        # and filter them.
        steps = []
        self.ctl._on_step = lambda *a: steps.append(a)
        outputs = []
        self.ctl._on_output = lambda *a: outputs.append(a)
        queue = [self._step(1, "build"), self._step(2, "test", trigger_mode=TRIGGER_WITH)]
        job = self._job("pipeline", queue=queue, total=2)
        self.reg.add(job)
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(steps, [("job:1", 1, "build", "running"),
                                 ("job:1", 2, "test", "running")])
        self.q.put(("stdout", job.job_id, "compiling\n", 1))
        self.ctl.pump()
        self.assertEqual(outputs[-1], ("job:1", "[build] compiling\n", None, (1, "build")))
        self.ctl.handle_step_done(job, 2, "error", token=2)
        self.ctl.handle_step_done(job, 1, "ok", token=1)
        self.assertIn(("job:1", 2, "test", "error"), steps)
        self.assertIn(("job:1", 1, "build", "ok"), steps)

    def test_a_single_step_has_no_chip_and_untagged_lines(self):
        steps = []
        self.ctl._on_step = lambda *a: steps.append(a)
        outputs = []
        self.ctl._on_output = lambda *a: outputs.append(a)
        job = self._job("pipeline", queue=[self._step(1, "build")], total=1)
        self.reg.add(job)
        self.ctl.run_next_pipeline_step(job)
        self.q.put(("stdout", job.job_id, "compiling\n", 1))
        self.ctl.pump()
        self.assertEqual(steps, [])
        self.assertEqual(outputs[-1], ("job:1", "compiling\n", None))

    def test_group_detection_absorbs_consecutive_with_steps(self):
        # Leader (a, its own mode irrelevant) + b,c marked "with" form one
        # group; d (mode "after") stays queued for the next call.
        queue = [
            self._step(1, "a"),
            self._step(2, "b", trigger_mode=TRIGGER_WITH),
            self._step(3, "c", trigger_mode=TRIGGER_WITH),
            self._step(4, "d", trigger_mode=TRIGGER_AFTER),
        ]
        job = self._job("pipeline", queue=queue, total=4)
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(job.group_size, 3)
        self.assertEqual(len(self.rec["launch"]), 3)
        self.assertEqual(len(job.pipeline_queue), 1)
        self.assertEqual(job.pipeline_queue[0][2], "d")

    def test_group_launch_failure_does_not_block_siblings(self):
        # One member's launch failure (missing file) must not stop the other
        # concurrent-group members from still launching -- `continue`, not
        # `return`, in the per-member launch loop.
        bad = (1, 1, "gone", "/no/such/file.py", "", "", None, TRIGGER_AFTER)
        good = self._step(2, "b", trigger_mode=TRIGGER_WITH)
        job = self._job("pipeline", queue=[bad, good], total=2)
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(job.group_size, 2)
        self.assertEqual(len(self.rec["launch"]), 1)
        self.assertEqual(self.rec["launch"][0][2], 2)  # sid of the good sibling, still launched

    def test_group_advances_only_after_last_member_done(self):
        queue = [self._step(1, "a"), self._step(2, "b", trigger_mode=TRIGGER_WITH),
                 self._step(3, "c")]
        job = self._job("pipeline", queue=queue, total=3)
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(len(self.rec["launch"]), 2)   # group of 2 launched together

        # First member finishes: the group must NOT advance while b is pending.
        self.ctl.handle_step_done(job, 1, "ok", token=1)
        self.assertEqual(len(self.rec["launch"]), 2)
        self.assertEqual(self.rec["finish"], [])

        # Last member finishes: only now does the pipeline advance to step c.
        self.ctl.handle_step_done(job, 2, "ok", token=2)
        self.assertEqual(len(self.rec["launch"]), 3)
        self.assertEqual(self.rec["launch"][2][2], 3)  # sid of step c
        self.assertEqual(self.rec["finish"], [])

    def test_group_mid_failure_waits_for_sibling_without_terminating_it(self):
        queue = [self._step(1, "a"), self._step(2, "b", trigger_mode=TRIGGER_WITH)]
        job = self._job("pipeline", queue=queue, total=2)
        self.ctl.run_next_pipeline_step(job)

        # a fails while b is still running: pipeline must not advance/finish,
        # and b's token must remain pending (the controller never terminates
        # siblings — that's the app layer's job, but it must not even try by
        # treating the group as settled early).
        self.ctl.handle_step_done(job, 1, "error", token=1)
        self.assertEqual(self.rec["finish"], [])
        self.assertEqual(self.rec["notify"], [])
        self.assertIn(2, job.group_pending)
        self.assertTrue(job.group_failed)
        self.assertEqual(job.group_failed_at, 1)

    def test_group_settles_failed_when_last_sibling_succeeds(self):
        queue = [self._step(1, "a"), self._step(2, "b", trigger_mode=TRIGGER_WITH)]
        job = self._job("pipeline", queue=queue, total=2)
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "error", token=1)  # a fails first
        self.ctl.handle_step_done(job, 2, "ok", token=2)     # b succeeds last

        # The group as a whole is a failure even though the last-reporting
        # member succeeded, and the pipeline stops instead of advancing.
        self.assertEqual(job.pipeline_queue, [])
        self.assertEqual(self.rec["finish"], [job.job_id])
        self.assertIn("Pipeline failed", self.rec["notify"][0][0])

    def test_group_failure_notification_names_actual_failing_step(self):
        # Token 1 (step 1) fails; token 2 (step 2, launched in the same
        # group) is the one whose "done" happens to settle the group. The
        # notification must still name step 1 as the failure, not step 2.
        queue = [self._step(1, "a"), self._step(2, "b", trigger_mode=TRIGGER_WITH)]
        job = self._job("pipeline", queue=queue, total=2)
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "error", token=1)
        self.ctl.handle_step_done(job, 2, "ok", token=2)
        self.assertIn("step 1/2", self.rec["notify"][0][1])

    def test_single_step_group_is_unaffected(self):
        # Group size 1 must behave exactly like the pre-existing sequential
        # path: byte-identical header/status text and no group interception.
        job = self._job("pipeline", queue=[self._step(7, "build")], total=1)
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(job.group_size, 1)
        self.assertEqual(self.rec["output"][0][1], f"{'─' * 40}\nStep 1/1:  build\n{'─' * 40}\n")
        self.assertEqual(self.rec["status"], ["Pipeline step 1/1: build"])


class TestPumpBudget(unittest.TestCase):
    """Issue #29a: a step printing faster than the window could draw kept
    pump() draining until the step stopped printing, so the window never got
    a turn -- maximised, watching a chatty pipeline froze RYOS."""

    def setUp(self):
        self.t = 0.0          # the controller's clock, in seconds
        self.out = []
        self.stepped = []     # (text, step) as the window's tab gets them
        self.finished = []
        self.feed = 0         # lines the reader still has ready
        self.q = _CostlyQueue(self)
        self.reg = JobRegistry()
        self.db = _FakeDB()
        self.ctl = JobController(
            self.reg, self.q, self.db,
            on_output=self._output, on_status=lambda _t: None,
            on_notify=lambda *_a: None, on_started=lambda _j: None,
            on_finish=lambda job: self.finished.append(job.job_id),
            on_rename=lambda _j: None, launch=lambda *_a: None,
            now=lambda: _dt(2020, 1, 1, 12, 0, 0), clock=lambda: self.t)
        self.reg.add(Job(1, "script", 1, None, "n", "job:1", "g"))

    def _output(self, tab, text, tag=None, step=None):
        self.t += 0.001       # drawing it takes the window a millisecond
        self.out.append((text, tag))
        self.stepped.append((text, step))
        if self.feed:         # ...by which time the reader has posted another
            self.feed -= 1
            self.q.put(("stdout", 1, "more\n"))

    def texts(self):
        return [text for text, _tag in self.out]

    def test_a_pump_hands_back_control_while_output_keeps_coming(self):
        self.feed = 5000
        self.q.put(("stdout", 1, "first\n"))
        self.assertTrue(self.ctl.pump(budget=0.05))
        self.assertLessEqual(len(self.out), 51)
        self.assertFalse(self.q.empty())

    def test_budgeted_pumps_deliver_every_line_in_order_then_the_done_once(self):
        for i in range(300):
            self.q.put(("stdout", 1, f"{i}\n"))
        self.q.put(("done_tag", 1, 5, "ok", "ok", "footer"))
        turns = 1
        while self.ctl.pump(budget=0.05):
            turns += 1
            self.assertLess(turns, 100)
        self.assertGreater(turns, 1)
        self.assertEqual(self.texts(), [f"{i}\n" for i in range(300)] + ["footer"])
        self.assertEqual(self.finished, [1])
        self.assertEqual(self.db.marked, [(5, "ok")])

    def test_a_pump_always_handles_at_least_one_item(self):
        self.q.put(("stdout", 1, "a\n"))
        self.q.put(("stdout", 1, "b\n"))
        self.assertTrue(self.ctl.pump(budget=0))
        self.assertEqual(self.texts(), ["a\n"])
        self.ctl.pump(budget=0)
        self.assertEqual(self.texts(), ["a\n", "b\n"])

    def test_without_a_budget_a_pump_drains_everything(self):
        # The command line and the MCP server pump this way: one call, all of it.
        self.feed = 2000
        self.q.put(("stdout", 1, "first\n"))
        self.assertFalse(self.ctl.pump())
        self.assertEqual(len(self.out), 2001)
        self.assertTrue(self.q.empty())

    def test_coalescing_joins_a_runs_consecutive_lines_and_keeps_their_order(self):
        for item in (("stdout", 1, "a\n"), ("stdout", 1, "b\n"), ("stderr", 1, "e\n"),
                     ("stdout", 1, "c\n"), ("stdout", 1, "Press any key"),
                     ("done_tag", 1, 5, "error", "stderr", "\n  exit code 1\n")):
            self.q.put(item)
        self.ctl.pump(coalesce=True)
        self.assertEqual(self.out, [("a\nb\n", None), ("e\n", "stderr"),
                                    ("c\nPress any key", None),
                                    ("\n  exit code 1\n", "stderr")])
        self.assertEqual(self.finished, [1])

    def test_coalescing_never_joins_onto_an_unfinished_line(self):
        self.q.put(("stdout", 1, "no newline"))
        self.q.put(("stdout", 1, "next\n"))
        self.ctl.pump(coalesce=True)
        self.assertEqual(self.texts(), ["no newline", "next\n"])

    def test_coalescing_keeps_parallel_steps_apart_and_tagged(self):
        job = self.reg.get(1)
        job.kind = "pipeline"
        job.group_size = 2
        job.group_labels = {1: "build", 2: "test"}
        for item in (("stdout", 1, "x\n", 1), ("stdout", 1, "y\n", 1),
                     ("stdout", 1, "z\n", 2), ("stdout", 1, "w\n", 1)):
            self.q.put(item)
        self.ctl.pump(coalesce=True)
        self.assertEqual(self.stepped, [("[build] x\n[build] y\n", (1, "build")),
                               ("[test] z\n", (2, "test")),
                               ("[build] w\n", (1, "build"))])

    def test_coalesced_text_is_handed_over_before_a_budgeted_pump_returns(self):
        # Coalesced lines cost the controller next to nothing to gather, so
        # here the time goes on taking items off the queue.
        self.q.cost = 0.03
        for i in range(10):
            self.q.put(("stdout", 1, f"{i}\n"))
        self.q.put(("done_tag", 1, 5, "ok", "ok", "footer"))
        self.assertTrue(self.ctl.pump(budget=0.05, coalesce=True))
        first = "".join(self.texts())
        self.assertTrue(first and "".join(f"{i}\n" for i in range(10)).startswith(first))
        self.assertFalse(self.q.empty())
        while self.ctl.pump(budget=0.05, coalesce=True):
            pass
        self.assertEqual("".join(self.texts()),
                         "".join(f"{i}\n" for i in range(10)) + "footer")
        self.assertEqual(self.finished, [1])


class _CostlyQueue(_queue.Queue):
    """A queue whose every take moves the test's clock on."""

    def __init__(self, test):
        super().__init__()
        self._test, self.cost = test, 0.0

    def get_nowait(self):
        item = super().get_nowait()
        self._test.t += self.cost
        return item


class TestSplitOutputLines(unittest.TestCase):
    """One output item may now hold many lines (issue #29a): the tab keeps
    each as its own line, so the cap counts what is on screen."""

    def test_one_line(self):
        self.assertEqual(outputpanel.split_lines("a\n"), ["a"])

    def test_many_lines_and_a_blank_one(self):
        self.assertEqual(outputpanel.split_lines("a\n\nb\n"), ["a", "", "b"])

    def test_a_blank_line_alone(self):
        self.assertEqual(outputpanel.split_lines("\n"), [""])

    def test_unfinished_last_line(self):
        self.assertEqual(outputpanel.split_lines("a\nPress any key"), ["a", "Press any key"])


class TestSourceIntegrity(unittest.TestCase):
    """Guard shipped source against corruption and bad merges.

    Catches the failure modes that actually bite this repo: NUL bytes or
    truncation from a flaky filesystem, non-UTF-8 bytes, and leftover merge
    conflict markers. Pure and fast, so it runs headless in CI.
    """

    _ROOT = Path(__file__).resolve().parents[1]
    _CONFLICT = ("<<<<<<< ", ">>>>>>> ", "||||||| ")

    def _py_files(self):
        files = sorted((self._ROOT / "ryos").rglob("*.py"))
        files += sorted((self._ROOT / "tests").glob("*.py"))
        return [p for p in files if "__pycache__" not in p.parts and p.exists()]

    def test_files_found(self):
        # Sanity: the walk actually discovers the package (guards against a
        # silently-empty scan making the other checks vacuously pass).
        self.assertGreater(len(self._py_files()), 5)

    def test_no_nul_bytes(self):
        for p in self._py_files():
            self.assertNotIn(b"\x00", p.read_bytes(), f"NUL byte found in {p}")

    def test_valid_utf8(self):
        for p in self._py_files():
            try:
                p.read_bytes().decode("utf-8")
            except UnicodeDecodeError as e:
                self.fail(f"{p} is not valid UTF-8: {e}")

    def test_no_merge_conflict_markers(self):
        for p in self._py_files():
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                for marker in self._CONFLICT:
                    self.assertFalse(
                        line.startswith(marker),
                        f"merge conflict marker at {p}:{n}",
                    )


from ryos.search import HintLink, SearchHint, compute_hint, matches, normalize_query  # noqa: E402
from ryos.search import link_name, link_text, match_counts  # noqa: E402


class TestSearchNormalizeAndMatch(unittest.TestCase):
    def test_placeholder_is_no_query(self):
        self.assertEqual(normalize_query("Search…", True), "")

    def test_normalize_lowercases_and_strips(self):
        self.assertEqual(normalize_query("  Deploy ", False), "deploy")

    def test_matches_empty_query_is_true(self):
        self.assertTrue(matches("anything", ""))

    def test_matches_is_case_insensitive_substring(self):
        self.assertTrue(matches("Deploy Prod", "prod"))
        self.assertFalse(matches("Deploy Prod", "stage"))


class TestComputeHint(unittest.TestCase):
    def test_no_query_returns_none(self):
        self.assertIsNone(compute_hint("", "A", [("A", 1)]))

    def test_no_active_group_returns_none(self):
        self.assertIsNone(compute_hint("x", None, [("A", 1)]))

    def test_dismissed_query_returns_none(self):
        self.assertIsNone(compute_hint("x", "A", [("B", 1)], dismissed="x"))

    def test_active_group_has_match_returns_none(self):
        self.assertIsNone(compute_hint("x", "A", [("A", 2), ("B", 1)]))

    def test_no_other_group_matches_returns_none(self):
        self.assertIsNone(compute_hint("x", "A", []))

    def test_other_groups_produce_links(self):
        hint = compute_hint("x", "A", [("B", 3), ("C", 1)])
        self.assertIsInstance(hint, SearchHint)
        self.assertEqual(hint.links,
                         [HintLink("B", "B", 3), HintLink("C", "C", 1)])

    def test_unnamed_group_maps_to_other_label_and_none_target(self):
        hint = compute_hint("x", "A", [("", 2)])
        self.assertEqual(hint.links, [HintLink("Other", None, 2)])

    def test_unnamed_label_is_the_callers(self):
        hint = compute_hint("x", "A", [("", 2)], unnamed_label="Ungrouped")
        self.assertEqual(hint.links, [HintLink("Ungrouped", None, 2)])


class TestSearchMatchCounts(unittest.TestCase):
    def test_counts_per_group_in_order_and_zero_groups_left_out(self):
        groups = [("A", ["alpha"]), ("B", ["Deploy web", "deploy db", "x"]),
                  ("", ["deploy loose"]), ("C", ["nothing"])]
        self.assertEqual(match_counts(groups, "deploy"), [("B", 2), ("", 1)])

    def test_accents_match_across_case(self):
        self.assertEqual(match_counts([("A", ["ÉTÉ"])], "été"), [("A", 1)])

    def test_no_query_counts_every_item(self):
        self.assertEqual(match_counts([("A", ["a", "b"]), ("B", [])], ""), [("A", 2)])


class TestHintWords(unittest.TestCase):
    def test_link_text(self):
        self.assertEqual(link_text(HintLink("B", "B", 3)), "B (3)")

    def test_link_name_plural_and_singular(self):
        self.assertEqual(link_name(HintLink("B", "B", 3)), "Show the 3 matches in B")
        self.assertEqual(link_name(HintLink("C", "C", 1)), "Show the 1 match in C")


class TestComputeInsertion(unittest.TestCase):
    # ids 10/20/30 at tops 0/20/40, height 20 -> mids 10/30/50.
    CARDS = [(10, 0, 20), (20, 20, 20), (30, 40, 20)]

    def test_empty_returns_none_none(self):
        self.assertEqual(compute_insertion(5, []), (None, None))

    def test_drop_above_first_mid_lands_before_first(self):
        self.assertEqual(compute_insertion(5, self.CARDS), (10, 0))

    def test_boundary_at_mid_is_inclusive(self):
        self.assertEqual(compute_insertion(10, self.CARDS), (10, 0))

    def test_drop_in_middle_lands_before_that_card(self):
        self.assertEqual(compute_insertion(25, self.CARDS), (20, 20))

    def test_drop_below_all_mids_appends(self):
        self.assertEqual(compute_insertion(100, self.CARDS), (None, 60))


class TestFirstRectAt(unittest.TestCase):
    RECTS = [("a", 0, 0, 10, 10), ("b", 20, 0, 10, 10)]

    def test_point_inside_returns_key(self):
        self.assertEqual(first_rect_at(5, 5, self.RECTS), "a")
        self.assertEqual(first_rect_at(25, 5, self.RECTS), "b")

    def test_point_in_gap_returns_none(self):
        self.assertIsNone(first_rect_at(15, 5, self.RECTS))

    def test_edge_is_inclusive(self):
        self.assertEqual(first_rect_at(0, 0, self.RECTS), "a")
        self.assertEqual(first_rect_at(10, 10, self.RECTS), "a")

    def test_first_match_wins_on_overlap(self):
        rects = [("a", 0, 0, 100, 100), ("b", 0, 0, 10, 10)]
        self.assertEqual(first_rect_at(5, 5, rects), "a")

    def test_empty_returns_none(self):
        self.assertIsNone(first_rect_at(5, 5, []))


from ryos.screens import center_in_work_area, geometry_origin  # noqa: E402


class TestGeometryOrigin(unittest.TestCase):
    def test_positive_origin(self):
        self.assertEqual(geometry_origin("540x640+100+200"), (100, 200))

    def test_negative_origin(self):
        self.assertEqual(geometry_origin("540x640+-1920+0"), (-1920, 0))

    def test_unparseable_returns_zero(self):
        self.assertEqual(geometry_origin(""), (0, 0))
        self.assertEqual(geometry_origin("garbage"), (0, 0))
        self.assertEqual(geometry_origin(None), (0, 0))


class TestCenterInWorkArea(unittest.TestCase):
    def test_centers_on_primary(self):
        self.assertEqual(center_in_work_area(540, 640, (0, 0, 1920, 1080)),
                         "540x640+690+220")

    def test_centers_in_offset_work_area(self):
        self.assertEqual(center_in_work_area(540, 640, (100, 50, 800, 600)),
                         "540x640+230+50")

    def test_window_larger_than_area_clamps_to_origin(self):
        self.assertEqual(center_in_work_area(2000, 2000, (10, 20, 800, 600)),
                         "2000x2000+10+20")


from ryos.grouping import bucket_by_group  # noqa: E402


class TestBucketByGroup(unittest.TestCase):
    @staticmethod
    def _key(r):
        return r[1]

    def test_named_groups_always_present_even_if_empty(self):
        self.assertEqual(bucket_by_group([], ["A", "B"], self._key),
                         {"A": [], "B": [], "": []})

    def test_ungrouped_key_always_present(self):
        self.assertEqual(bucket_by_group([], [], self._key), {"": []})

    def test_records_bucketed_and_order_preserved(self):
        recs = [(1, "A"), (2, ""), (3, "A"), (4, "B")]
        out = bucket_by_group(recs, ["A", "B"], self._key)
        self.assertEqual(out["A"], [(1, "A"), (3, "A")])
        self.assertEqual(out["B"], [(4, "B")])
        self.assertEqual(out[""], [(2, "")])

    def test_unknown_group_bucket_created_on_demand(self):
        out = bucket_by_group([(1, "Z")], ["A"], self._key)
        self.assertEqual(out["Z"], [(1, "Z")])
        self.assertEqual(out["A"], [])


class TestScriptDBDetached(unittest.TestCase):
    """The per-script 'launcher' (detached) flag: add/update/is_detached."""

    def setUp(self):
        self.db = _make_db()

    def test_default_is_not_detached(self):
        sid = self.db.add("s", "/tmp/s.py", "", "")
        self.assertFalse(self.db.is_detached(sid))

    def test_add_detached(self):
        sid = self.db.add("s", "/tmp/s.py", "", "", detached=1)
        self.assertTrue(self.db.is_detached(sid))

    def test_update_sets_and_clears_detached(self):
        sid = self.db.add("s", "/tmp/s.py", "", "")
        self.db.update(sid, "s", "/tmp/s.py", "", "", detached=1)
        self.assertTrue(self.db.is_detached(sid))
        self.db.update(sid, "s", "/tmp/s.py", "", "", detached=0)
        self.assertFalse(self.db.is_detached(sid))

    def test_update_none_leaves_detached_untouched(self):
        sid = self.db.add("s", "/tmp/s.py", "", "", detached=1)
        # A plain edit (no detached arg) must not clear the flag.
        self.db.update(sid, "renamed", "/tmp/s.py", "", "")
        self.assertTrue(self.db.is_detached(sid))

    def test_is_detached_unknown_script_is_false(self):
        self.assertFalse(self.db.is_detached(9999))


# ---------------------------------------------------------------------------
# Per-item highlight colours (card label tint)
# ---------------------------------------------------------------------------
from ryos.cardmenu import HIGHLIGHTS as HIGHLIGHT_LABELS  # noqa: E402
from ryos.themes import HIGHLIGHT_MIN_RATIO, HIGHLIGHT_SEEDS  # noqa: E402
# The shared rule both menus and cards use (Tk's highlight_fg wrapped it).
from ryos.themes import readable_highlight as highlight_fg  # noqa: E402


class TestLabelColorDB(unittest.TestCase):
    """label_color is an optional palette key, defaulting to NULL everywhere."""

    def setUp(self):
        self.db = _make_db()
        self.sid = self.db.add("s", "/tmp/s.py", "", "", "G")
        self.pid = self.db.create_pipeline("P", "G")

    def _script_row(self):
        return [r for r in self.db.list_all() if r[0] == self.sid][0]

    def test_script_default_is_none(self):
        self.assertIsNone(self._script_row()[11])

    def test_pipeline_default_is_none(self):
        self.assertIsNone(self.db.list_pipelines("G")[0][3])

    def test_set_and_read_script_color(self):
        self.db.set_script_color(self.sid, "teal")
        self.assertEqual(self._script_row()[11], "teal")

    def test_set_and_read_pipeline_color(self):
        self.db.set_pipeline_color(self.pid, "purple")
        self.assertEqual(self.db.list_pipelines("G")[0][3], "purple")

    def test_clear_script_color(self):
        self.db.set_script_color(self.sid, "red")
        self.db.set_script_color(self.sid, None)
        self.assertIsNone(self._script_row()[11])

    def test_empty_string_is_stored_as_null(self):
        # "" and NULL must not both mean "no highlight" in the database, or
        # every read site would need to normalise it.
        self.db.set_script_color(self.sid, "")
        self.db.set_pipeline_color(self.pid, "")
        self.assertIsNone(self._script_row()[11])
        self.assertIsNone(self.db.list_pipelines("G")[0][3])

    def test_color_does_not_disturb_earlier_columns(self):
        # The column is appended, so existing index-based readers are unmoved.
        before = self._script_row()[:11]
        self.db.set_script_color(self.sid, "green")
        self.assertEqual(self._script_row()[:11], before)

    def test_setting_unknown_id_is_a_noop(self):
        self.db.set_script_color(99999, "red")
        self.db.set_pipeline_color(99999, "red")
        self.assertIsNone(self._script_row()[11])


class TestHighlightPalette(unittest.TestCase):
    """Every highlight seed must stay readable on every shipped palette.

    The seeds are deliberately *not* final colours: highlight_fg shades them
    until they clear AA, so this is the test that certifies the shading
    actually converges rather than silently returning an unreadable value.
    """

    @classmethod
    def setUpClass(cls):
        cls.palettes = dict(BUILTIN_THEMES)
        gallery = Path(__file__).resolve().parents[1] / "theme-gallery"
        for fp in sorted(gallery.glob("*.json")):
            _name, seed = import_theme(fp)
            cls.palettes[fp.stem] = build_palette(seed)

    def test_gallery_palettes_were_loaded(self):
        # Guards against the loop below passing vacuously if the gallery moves.
        self.assertGreater(len(self.palettes), len(BUILTIN_THEMES))

    def test_seeds_clear_aa_on_card_surfaces(self):
        for theme, P in self.palettes.items():
            for key in HIGHLIGHT_SEEDS:
                with self.subTest(theme=theme, color=key):
                    fg = highlight_fg(key, P["card_bg"], P["card_hover"])
                    for surface in ("card_bg", "card_hover"):
                        self.assertGreaterEqual(
                            contrast_ratio(fg, P[surface]), HIGHLIGHT_MIN_RATIO,
                            f"{key} on {theme}.{surface}")

    def test_seeds_clear_aa_on_menu_surface(self):
        # The context-menu swatches are drawn on menu_bg, not on a card.
        for theme, P in self.palettes.items():
            for key in HIGHLIGHT_SEEDS:
                with self.subTest(theme=theme, color=key):
                    fg = highlight_fg(key, P["menu_bg"])
                    self.assertGreaterEqual(
                        contrast_ratio(fg, P["menu_bg"]), HIGHLIGHT_MIN_RATIO,
                        f"{key} on {theme}.menu_bg")

    def test_unset_returns_none(self):
        self.assertIsNone(highlight_fg(None))
        self.assertIsNone(highlight_fg(""))

    def test_unknown_key_returns_none(self):
        # A key written by a future/other build must fall back to the normal
        # label colour, never render as an invalid Tk colour.
        self.assertIsNone(highlight_fg("chartreuse"))

    def test_labels_cover_every_seed(self):
        self.assertEqual(set(HIGHLIGHT_LABELS), set(HIGHLIGHT_SEEDS))

    def test_seeds_are_valid_hex(self):
        for key, value in HIGHLIGHT_SEEDS.items():
            with self.subTest(color=key):
                self.assertTrue(is_hex_color(value))

    def test_result_tracks_the_surface_not_a_stale_cache(self):
        # The cache is keyed by surface, so switching theme must re-resolve.
        light = highlight_fg("red", BUILTIN_THEMES["light"]["card_bg"])
        dark = highlight_fg("red", BUILTIN_THEMES["dark"]["card_bg"])
        self.assertNotEqual(light, dark)

    def test_seeds_stay_distinguishable_from_each_other(self):
        # A palette that collapsed to seven near-identical pastels would still
        # pass the contrast tests but be useless for telling cards apart.
        for theme, P in self.palettes.items():
            resolved = [highlight_fg(k, P["card_bg"], P["card_hover"])
                        for k in HIGHLIGHT_SEEDS]
            with self.subTest(theme=theme):
                self.assertEqual(len(set(resolved)), len(HIGHLIGHT_SEEDS))


# ---------------------------------------------------------------------------
# Tray status (live tooltip + running-job menu)
# ---------------------------------------------------------------------------
from ryos.traypolicy import MENU_LABEL_MAX, TIP_MAX, _ellipsize, tray_title  # noqa: E402


class TestTrayTitle(unittest.TestCase):
    """The tooltip must always fit NOTIFYICONDATAW.szTip (WCHAR[128]).

    ctypes raises on an over-long assignment rather than truncating, so a
    tooltip that overflows would not be a cosmetic bug -- the update would
    fail outright.
    """

    BASE = "RYOS v9.9.9"

    def test_idle_is_just_the_base_title(self):
        self.assertEqual(tray_title([], self.BASE), self.BASE)

    def test_single_job_shows_its_full_label(self):
        title = tray_title(["⚡ Deploy — Step 2/5: build"], self.BASE)
        self.assertIn("Step 2/5: build", title)
        self.assertTrue(title.startswith(self.BASE))

    def test_several_jobs_collapse_to_a_count(self):
        title = tray_title(["a", "b", "c"], self.BASE)
        self.assertIn("3 running", title)
        self.assertIn("a, b, c", title)

    def test_long_label_is_clamped(self):
        title = tray_title(["X" * 500], self.BASE)
        self.assertLessEqual(len(title), TIP_MAX)
        self.assertTrue(title.endswith("…"))

    def test_many_jobs_are_clamped(self):
        title = tray_title([f"job-number-{i}" for i in range(50)], self.BASE)
        self.assertLessEqual(len(title), TIP_MAX)

    def test_absurd_base_is_clamped(self):
        # Even with no jobs at all the base has to survive the cap.
        self.assertLessEqual(len(tray_title([], "R" * 500)), TIP_MAX)

    def test_newlines_do_not_leak_into_the_tooltip(self):
        # A tooltip is single-line; an embedded newline would render as a box.
        title = tray_title(["one" + chr(10) + "two" + chr(9) + "three"], self.BASE)
        self.assertNotIn(chr(10), title)
        self.assertNotIn(chr(9), title)

    def test_one_job_keeps_its_note_however_long_the_name(self):
        title = tray_title(["N" * 200], self.BASE, ["about 4 min left"])
        self.assertLessEqual(len(title), TIP_MAX)
        self.assertTrue(title.endswith("(about 4 min left)"))
        self.assertTrue(title.startswith(self.BASE))

    def test_several_jobs_carry_their_notes(self):
        title = tray_title(["A", "B"], self.BASE, ["about 4 min left", ""])
        self.assertIn("2 running: A (about 4 min left), B", title)
        self.assertEqual(tray_title(["A"], self.BASE, [""]), f"{self.BASE} — A")

    def test_ellipsize_leaves_short_text_alone(self):
        self.assertEqual(_ellipsize("short", 20), "short")

    def test_ellipsize_never_exceeds_the_limit(self):
        for n in range(1, 40):
            with self.subTest(n=n):
                self.assertLessEqual(len(_ellipsize("y" * 100, n)), n)


class TestTrayMenuLabels(unittest.TestCase):
    """Menu entries are built from the snapshot, not from live Job objects."""

    def test_long_job_labels_are_clamped(self):
        self.assertLessEqual(len(_ellipsize("Z" * 300, MENU_LABEL_MAX)),
                             MENU_LABEL_MAX)


# ---------------------------------------------------------------------------
# Multi-monitor popup / dialog placement
# ---------------------------------------------------------------------------
from ryos.screens import (  # noqa: E402
    anchored_position, center_on_rect, clamp_to_work_area,
)


class _MultiMonitor(unittest.TestCase):
    """Work areas for the layouts that actually break naive placement.

    BELOW reproduces the reported setup: a second monitor stacked underneath
    the primary, so every y beyond 1040 lies outside what Tk's
    winfo_screenheight() reports.
    """

    PRIMARY = (0, 0, 1920, 1040)
    RIGHT   = (1920, 0, 1920, 1040)
    LEFT    = (-1920, 0, 1920, 1040)     # negative origin: left of primary
    BELOW   = (0, 1080, 1536, 824)       # smaller monitor underneath


class TestClampToWorkArea(_MultiMonitor):

    def test_inside_is_untouched(self):
        self.assertEqual(clamp_to_work_area(100, 200, 400, 300, self.PRIMARY),
                         (100, 200))

    def test_overflow_right_is_pulled_back(self):
        x, _ = clamp_to_work_area(1800, 0, 400, 300, self.PRIMARY)
        self.assertEqual(x, 1920 - 400)

    def test_clamps_into_the_given_monitor_not_the_primary(self):
        # The whole bug in one assertion: a point on the lower monitor must
        # stay there rather than being dragged up onto the primary.
        _, y = clamp_to_work_area(0, 1900, 400, 300, self.BELOW)
        self.assertGreaterEqual(y, 1080)
        self.assertLessEqual(y + 300, 1080 + 824)

    def test_negative_coordinates_are_left_alone(self):
        # A max(0, ...) style clamp would drag this onto the primary monitor.
        x, _ = clamp_to_work_area(-1900, 100, 400, 300, self.LEFT)
        self.assertEqual(x, -1900)

    def test_overflow_past_a_negative_origin_clamps_to_that_origin(self):
        x, _ = clamp_to_work_area(-2000, 100, 400, 300, self.LEFT)
        self.assertEqual(x, -1920)

    def test_oversized_pins_to_origin(self):
        # Too big to fit: keep the top-left reachable rather than pushing the
        # title bar off the opposite edge.
        self.assertEqual(clamp_to_work_area(500, 500, 4000, 4000, self.BELOW),
                         (0, 1080))


class TestCenterOnRect(_MultiMonitor):

    def test_centers_on_the_parent(self):
        parent = (100, 100, 800, 600)
        self.assertEqual(center_on_rect(parent, 400, 300, self.PRIMARY),
                         (100 + 200, 100 + 150))

    def test_dialog_follows_its_parent_to_the_second_monitor(self):
        # The reported bug: opening a dialog from a window on the lower
        # monitor put the dialog on the primary one.
        parent = (200, 1200, 900, 700)
        _x, y = center_on_rect(parent, 440, 520, self.BELOW)
        self.assertGreaterEqual(y, 1080)

    def test_parent_near_an_edge_does_not_push_the_dialog_off(self):
        parent = (1800, 900, 400, 300)          # hanging off the bottom-right
        x, y = center_on_rect(parent, 600, 500, self.PRIMARY)
        self.assertLessEqual(x + 600, 1920)
        self.assertLessEqual(y + 500, 1040)

    def test_result_is_always_inside_the_work_area(self):
        for area in (self.PRIMARY, self.RIGHT, self.LEFT, self.BELOW):
            left, top, aw, ah = area
            for px in range(left, left + aw, 311):
                for py in range(top, top + ah, 211):
                    with self.subTest(area=area, px=px, py=py):
                        x, y = center_on_rect((px, py, 500, 400), 440, 520, area)
                        self.assertGreaterEqual(x, left)
                        self.assertGreaterEqual(y, top)
                        self.assertLessEqual(x + 440, left + aw)
                        self.assertLessEqual(y + 520, top + ah)


class TestAnchoredPosition(_MultiMonitor):

    def test_default_is_below_right_of_the_anchor(self):
        self.assertEqual(anchored_position(100, 100, 200, 150, self.PRIMARY, 12, 12),
                         (112, 112))

    def test_flips_instead_of_clamping_at_the_right_edge(self):
        # Clamping here would slide the popup back under the pointer, which
        # re-triggers <Leave> on the card and flickers it open/closed.
        x, _ = anchored_position(1900, 100, 200, 150, self.PRIMARY, 12, 12)
        self.assertLess(x + 200, 1900)

    def test_flips_at_the_bottom_edge(self):
        _, y = anchored_position(100, 1030, 200, 150, self.PRIMARY, 12, 12)
        self.assertLess(y + 150, 1030)

    def test_popup_on_the_lower_monitor_stays_there(self):
        # A naive min(y, screenheight - h) would land this on the primary.
        _, y = anchored_position(400, 1500, 200, 150, self.BELOW, 12, 12)
        self.assertGreaterEqual(y, 1080)

    def test_popup_on_a_negative_origin_monitor_stays_there(self):
        x, _ = anchored_position(-1000, 100, 200, 150, self.LEFT, 12, 12)
        self.assertLess(x + 200, 0)

    def test_never_leaves_the_work_area(self):
        for area in (self.PRIMARY, self.RIGHT, self.LEFT, self.BELOW):
            left, top, aw, ah = area
            for ax in range(left, left + aw, 197):
                for ay in range(top, top + ah, 143):
                    with self.subTest(area=area, ax=ax, ay=ay):
                        x, y = anchored_position(ax, ay, 260, 180, area, 16, 20)
                        self.assertGreaterEqual(x, left)
                        self.assertGreaterEqual(y, top)
                        self.assertLessEqual(x + 260, left + aw)
                        self.assertLessEqual(y + 180, top + ah)

    def test_oversized_popup_still_lands_on_the_right_monitor(self):
        x, y = anchored_position(400, 1500, 4000, 4000, self.BELOW, 12, 12)
        self.assertEqual((x, y), (0, 1080))


# ---------------------------------------------------------------------------
# Export / import fidelity (payload v4)
# ---------------------------------------------------------------------------

class TestExportImportFidelity(unittest.TestCase):
    """Everything a script or step carries must survive a round trip.

    Before v4 the exporter wrote a pipeline step as {"script_path": ...} and
    nothing else, so params_override and trigger_mode were silently dropped --
    a pipeline with concurrent steps came back fully sequential. The per-script
    flags went the same way. These lock the whole payload down.
    """

    def _tmp_json(self) -> str:
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            return f.name

    def _populated_db(self):
        """A group exercising every field the payload is supposed to carry."""
        db = _make_db()
        a = db.add("Alpha", "/alpha.py", "--a", "python", "G", temp_param=1)
        b = db.add("Beta", "/beta.js", "--b", "node", "G", detached=1)
        c = db.add("Gamma", "/gamma.ps1", "", "", "G")
        db.set_favorite_script(a, True)
        db.set_script_color(a, "teal")
        db.set_script_color(b, "purple")
        db.replace_param_presets(a, [("fast", "--fast"), ("slow", "--slow")])
        pid = db.create_pipeline("Deploy", "G")
        db.set_favorite_pipeline(pid, True)
        for sid in (a, b, c):
            db.add_pipeline_step(pid, sid)
        steps = db.list_pipeline_steps(pid)
        db.update_pipeline_step_params(steps[1][0], "--override")
        db.set_step_trigger_mode(steps[1][0], TRIGGER_WITH)
        return db, pid

    def _round_trip(self):
        src, pid = self._populated_db()
        path = self._tmp_json()
        src.export_to_file(path)
        dst = _make_db()
        dst.import_from_file(path)
        return src, dst, path

    # ---- scripts ----------------------------------------------------------

    def test_script_flags_survive(self):
        _src, dst, _ = self._round_trip()
        by_name = {r[1]: r for r in dst.list_all()}
        self.assertEqual(by_name["Alpha"][9], 1, "temp_param lost")
        self.assertEqual(by_name["Alpha"][10], 1, "is_favorite lost")
        self.assertEqual(by_name["Alpha"][11], "teal", "label_color lost")
        self.assertEqual(by_name["Beta"][11], "purple")

    def test_detached_survives(self):
        _src, dst, _ = self._round_trip()
        beta = next(r for r in dst.list_all() if r[1] == "Beta")
        self.assertTrue(dst.is_detached(beta[0]), "detached lost")

    def test_unset_colour_stays_none(self):
        _src, dst, _ = self._round_trip()
        gamma = next(r for r in dst.list_all() if r[1] == "Gamma")
        self.assertIsNone(gamma[11])

    def test_presets_still_survive(self):
        _src, dst, _ = self._round_trip()
        alpha = next(r for r in dst.list_all() if r[1] == "Alpha")
        self.assertEqual([p[2] for p in dst.list_param_presets(alpha[0])],
                         ["--fast", "--slow"])

    # ---- pipeline steps ---------------------------------------------------

    def test_step_trigger_mode_survives(self):
        # The headline regression: a concurrent step came back sequential.
        _src, dst, _ = self._round_trip()
        pid = dst.list_pipelines("G")[0][0]
        modes = [st[7] for st in dst.list_pipeline_steps(pid)]
        self.assertEqual(modes, [TRIGGER_AFTER, TRIGGER_WITH, TRIGGER_AFTER])

    def test_step_params_override_survives(self):
        _src, dst, _ = self._round_trip()
        pid = dst.list_pipelines("G")[0][0]
        overrides = [st[6] for st in dst.list_pipeline_steps(pid)]
        self.assertEqual(overrides, [None, "--override", None])

    def test_step_order_survives(self):
        _src, dst, _ = self._round_trip()
        pid = dst.list_pipelines("G")[0][0]
        self.assertEqual([st[2] for st in dst.list_pipeline_steps(pid)],
                         ["Alpha", "Beta", "Gamma"])

    def test_pipeline_name_and_group_survive(self):
        _src, dst, _ = self._round_trip()
        pipes = dst.list_pipelines("G")
        self.assertEqual(len(pipes), 1)
        self.assertEqual(pipes[0][1], "Deploy")

    # ---- payload shape ----------------------------------------------------

    def test_payload_declares_v4(self):
        src, _pid = self._populated_db()
        path = self._tmp_json()
        src.export_to_file(path)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 9)

    def test_payload_carries_the_new_step_fields(self):
        src, _pid = self._populated_db()
        path = self._tmp_json()
        src.export_to_file(path)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        step = data["pipelines"][0]["steps"][1]
        self.assertEqual(step["params_override"], "--override")
        self.assertEqual(step["trigger_mode"], TRIGGER_WITH)

    def test_failure_patterns_round_trip(self):
        src, _pid = self._populated_db()
        sid = next(r[0] for r in src.list_all() if r[1] == "Alpha")
        src.set_failure_rules(sid, ["z", "a"], True)
        path = self._tmp_json()
        src.export_to_file(path)
        dst = _make_db()
        dst.import_from_file(path)
        by_name = {r[1]: r[0] for r in dst.list_all()}
        self.assertEqual(dst.failure_rules(by_name["Alpha"]), (["z", "a"], True))
        self.assertEqual(dst.failure_rules(by_name["Beta"]), ([], False))

    def test_an_older_file_imports_with_none(self):
        db = _make_db()
        db.import_from_file(self._write(self._v3_payload()))
        for row in db.list_all():
            self.assertEqual(db.failure_rules(row[0]), ([], False))

    # ---- backward compatibility ------------------------------------------

    def _write(self, payload) -> str:
        with tempfile.NamedTemporaryFile(suffix=".json", mode="w",
                                         delete=False, encoding="utf-8") as f:
            json.dump(payload, f)
            return f.name

    def _v3_payload(self):
        """A file exactly as the previous exporter wrote it."""
        return {
            "version": 3,
            "groups": [{"name": "G", "sort_order": 0, "base_dir": ""}],
            "scripts": [
                {"name": "Alpha", "path": "/alpha.py", "params": "",
                 "interpreter": "", "order_index": 0, "group_name": "G",
                 "presets": []},
                {"name": "Beta", "path": "/beta.py", "params": "",
                 "interpreter": "", "order_index": 1, "group_name": "G",
                 "presets": []},
            ],
            "pipelines": [{
                "name": "P", "group_name": "G", "sort_order": 0,
                "steps": [{"script_path": "/alpha.py"},
                          {"script_path": "/beta.py"}],
            }],
        }

    def test_v3_file_still_imports(self):
        db = _make_db()
        added, _skipped = db.import_from_file(self._write(self._v3_payload()))
        self.assertEqual(added, 2)
        pid = db.list_pipelines("G")[0][0]
        self.assertEqual(len(db.list_pipeline_steps(pid)), 2)

    def test_v3_file_gets_the_new_defaults(self):
        db = _make_db()
        db.import_from_file(self._write(self._v3_payload()))
        alpha = next(r for r in db.list_all() if r[1] == "Alpha")
        self.assertEqual(alpha[9], 0)       # temp_param
        self.assertEqual(alpha[10], 0)      # is_favorite
        self.assertIsNone(alpha[11])        # label_color
        pid = db.list_pipelines("G")[0][0]
        self.assertEqual([st[7] for st in db.list_pipeline_steps(pid)],
                         [TRIGGER_AFTER, TRIGGER_AFTER])

    # ---- hostile input ----------------------------------------------------

    def test_unknown_trigger_mode_falls_back(self):
        # trigger_mode is NOT NULL; a stray value would leave the step neither
        # sequential nor concurrent at runtime.
        payload = self._v3_payload()
        payload["version"] = 4
        payload["pipelines"][0]["steps"][1]["trigger_mode"] = "whenever"
        db = _make_db()
        db.import_from_file(self._write(payload))
        pid = db.list_pipelines("G")[0][0]
        self.assertEqual(db.list_pipeline_steps(pid)[1][7], TRIGGER_AFTER)

    def test_leading_with_is_normalised(self):
        # A first step has no previous step to run alongside.
        payload = self._v3_payload()
        payload["version"] = 4
        payload["pipelines"][0]["steps"][0]["trigger_mode"] = TRIGGER_WITH
        db = _make_db()
        db.import_from_file(self._write(payload))
        pid = db.list_pipelines("G")[0][0]
        self.assertEqual(db.list_pipeline_steps(pid)[0][7], TRIGGER_AFTER)

    def test_empty_colour_string_becomes_null(self):
        payload = self._v3_payload()
        payload["scripts"][0]["label_color"] = ""
        db = _make_db()
        db.import_from_file(self._write(payload))
        alpha = next(r for r in db.list_all() if r[1] == "Alpha")
        self.assertIsNone(alpha[11])

    def test_unknown_colour_key_is_kept_not_rejected(self):
        # db.py can't import the UI palette to validate; the card layer already
        # falls back for any key it doesn't recognise.
        payload = self._v3_payload()
        payload["scripts"][0]["label_color"] = "chartreuse"
        db = _make_db()
        db.import_from_file(self._write(payload))
        alpha = next(r for r in db.list_all() if r[1] == "Alpha")
        self.assertEqual(alpha[11], "chartreuse")

    def test_step_with_missing_script_is_skipped_not_fatal(self):
        payload = self._v3_payload()
        payload["pipelines"][0]["steps"].append({"script_path": "/nope.py"})
        db = _make_db()
        db.import_from_file(self._write(payload))
        pid = db.list_pipelines("G")[0][0]
        self.assertEqual(len(db.list_pipeline_steps(pid)), 2)


# ---------------------------------------------------------------------------
# Per-script environment and working directory
# ---------------------------------------------------------------------------
from ryos.interpreter import (  # noqa: E402
    RunSpec, build_run_spec, format_env_text, parse_env_text, parse_env_vars,
)


class TestParseEnvVars(unittest.TestCase):
    """The stored blob sits on the run path, so nothing in it may raise."""

    def test_none_and_empty_yield_nothing(self):
        for raw in (None, "", "   ", 0):
            with self.subTest(raw=raw):
                self.assertEqual(parse_env_vars(raw), {})

    def test_json_object_is_decoded(self):
        self.assertEqual(parse_env_vars('{"A": "1", "B": "2"}'), {"A": "1", "B": "2"})

    def test_a_dict_is_accepted_directly(self):
        self.assertEqual(parse_env_vars({"A": "1"}), {"A": "1"})

    def test_malformed_json_degrades_to_empty(self):
        # A bad blob must not be able to stop a script from launching.
        self.assertEqual(parse_env_vars("{not json"), {})

    def test_non_object_json_degrades_to_empty(self):
        self.assertEqual(parse_env_vars("[1, 2]"), {})
        self.assertEqual(parse_env_vars('"a string"'), {})

    def test_values_are_coerced_to_strings(self):
        # Popen requires str values; a number from a hand-edited export would
        # otherwise raise at launch time.
        self.assertEqual(parse_env_vars('{"N": 1, "T": true}'), {"N": "1", "T": "True"})

    def test_null_value_becomes_empty_string(self):
        self.assertEqual(parse_env_vars('{"A": null}'), {"A": ""})

    def test_blank_keys_are_dropped(self):
        self.assertEqual(parse_env_vars('{"  ": "x", "A": "1"}'), {"A": "1"})


class TestParseEnvText(unittest.TestCase):
    """The dialog edits a KEY=value block in .env style."""

    def test_basic_pairs(self):
        self.assertEqual(parse_env_text("A=1\nB=2"), {"A": "1", "B": "2"})

    def test_blank_lines_and_comments_are_ignored(self):
        self.assertEqual(parse_env_text("\n# note\nA=1\n\n"), {"A": "1"})

    def test_value_may_contain_equals(self):
        # Connection strings and query params routinely do.
        self.assertEqual(parse_env_text("DSN=postgres://h/db?x=1"),
                         {"DSN": "postgres://h/db?x=1"})

    def test_surrounding_whitespace_is_trimmed(self):
        self.assertEqual(parse_env_text("  A  =  1  "), {"A": "1"})

    def test_line_without_equals_is_skipped(self):
        self.assertEqual(parse_env_text("novalue\nA=1"), {"A": "1"})

    def test_orphan_equals_is_skipped(self):
        # "=x" would otherwise become a variable with an empty name.
        self.assertEqual(parse_env_text("=x\nA=1"), {"A": "1"})

    def test_empty_value_is_kept(self):
        self.assertEqual(parse_env_text("A="), {"A": ""})

    def test_round_trips_through_format(self):
        text = "A=1\nB=two words"
        self.assertEqual(parse_env_text(format_env_text(json.dumps(parse_env_text(text)))),
                         {"A": "1", "B": "two words"})

    def test_format_of_nothing_is_empty(self):
        self.assertEqual(format_env_text(None), "")


class TestBuildRunSpec(unittest.TestCase):

    BASE = {"PATH": "/usr/bin", "HOME": "/home/u"}
    CMD = ["python", "/proj/run.py"]

    def test_no_overrides_inherits_the_environment(self):
        # env=None is what Popen already defaults to, so a script with no
        # overrides produces the identical call this app made before.
        spec = build_run_spec(self.CMD, base_env=self.BASE)
        self.assertIsNone(spec.env)

    def test_no_work_dir_falls_back_to_the_script_folder(self):
        spec = build_run_spec(self.CMD, base_env=self.BASE)
        self.assertEqual(spec.cwd, working_dir_for(self.CMD))

    def test_work_dir_overrides_the_default(self):
        spec = build_run_spec(self.CMD, work_dir="/elsewhere", base_env=self.BASE)
        self.assertEqual(spec.cwd, "/elsewhere")

    def test_blank_work_dir_is_treated_as_unset(self):
        spec = build_run_spec(self.CMD, work_dir="   ", base_env=self.BASE)
        self.assertEqual(spec.cwd, working_dir_for(self.CMD))

    def test_overlay_preserves_the_parent_environment(self):
        # A bare env has no PATH, which breaks the interpreter lookup on
        # Windows -- the overlay must never replace, only add.
        spec = build_run_spec(self.CMD, env_vars='{"API_KEY": "abc"}', base_env=self.BASE)
        self.assertEqual(spec.env["PATH"], "/usr/bin")
        self.assertEqual(spec.env["HOME"], "/home/u")
        self.assertEqual(spec.env["API_KEY"], "abc")

    def test_overlay_can_shadow_a_parent_variable(self):
        spec = build_run_spec(self.CMD, env_vars='{"PATH": "/custom"}', base_env=self.BASE)
        self.assertEqual(spec.env["PATH"], "/custom")

    def test_malformed_blob_leaves_the_environment_inherited(self):
        spec = build_run_spec(self.CMD, env_vars="{broken", base_env=self.BASE)
        self.assertIsNone(spec.env)

    def test_empty_object_leaves_the_environment_inherited(self):
        spec = build_run_spec(self.CMD, env_vars="{}", base_env=self.BASE)
        self.assertIsNone(spec.env)

    def test_command_is_passed_through_untouched(self):
        spec = build_run_spec(self.CMD, base_env=self.BASE)
        self.assertEqual(spec.cmd, self.CMD)

    def test_default_spec_matches_the_pre_feature_call(self):
        # The safety property for this whole change: an unconfigured script must
        # produce exactly the Popen arguments used before RunSpec existed.
        spec = build_run_spec(self.CMD, base_env=self.BASE)
        self.assertEqual((spec.cmd, spec.cwd, spec.env),
                         (self.CMD, working_dir_for(self.CMD), None))


class TestScriptEnvStorage(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()

    def test_defaults_are_empty(self):
        sid = self.db.add("s", "/s.py", "", "")
        rec = self.db.get(sid)
        self.assertIsNone(rec[7])       # env_vars
        self.assertEqual(rec[8], "")    # work_dir

    def test_add_stores_both(self):
        sid = self.db.add("s", "/s.py", "", "", env_vars='{"A":"1"}', work_dir="/w")
        rec = self.db.get(sid)
        self.assertEqual(parse_env_vars(rec[7]), {"A": "1"})
        self.assertEqual(rec[8], "/w")

    def test_update_sets_both(self):
        sid = self.db.add("s", "/s.py", "", "")
        self.db.update(sid, "s", "/s.py", "", "", env_vars='{"A":"1"}', work_dir="/w")
        rec = self.db.get(sid)
        self.assertEqual(parse_env_vars(rec[7]), {"A": "1"})
        self.assertEqual(rec[8], "/w")

    def test_update_none_leaves_them_untouched(self):
        # A caller that predates these fields must not be able to blank them.
        sid = self.db.add("s", "/s.py", "", "", env_vars='{"A":"1"}', work_dir="/w")
        self.db.update(sid, "renamed", "/s.py", "", "")
        rec = self.db.get(sid)
        self.assertEqual(parse_env_vars(rec[7]), {"A": "1"})
        self.assertEqual(rec[8], "/w")

    def test_update_empty_string_clears_them(self):
        sid = self.db.add("s", "/s.py", "", "", env_vars='{"A":"1"}', work_dir="/w")
        self.db.update(sid, "s", "/s.py", "", "", env_vars="", work_dir="")
        rec = self.db.get(sid)
        self.assertIsNone(rec[7])
        self.assertEqual(rec[8], "")

    def test_pipeline_step_inherits_from_its_script(self):
        sid = self.db.add("s", "/s.py", "", "", "G", env_vars='{"A":"1"}', work_dir="/w")
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, sid)
        step = self.db.list_pipeline_steps(pid)[0]
        self.assertEqual(parse_env_vars(step[8]), {"A": "1"})
        self.assertEqual(step[9], "/w")

    def test_clone_group_carries_them(self):
        self.db.create_group("Src")
        self.db.add("s", "/s.py", "", "", "Src", env_vars='{"A":"1"}', work_dir="/w")
        self.db.clone_group("Src", "Dst")
        rec = [r for r in self.db.list_all() if r[8] == "Dst"][0]
        full = self.db.get(rec[0])
        self.assertEqual(parse_env_vars(full[7]), {"A": "1"})
        self.assertEqual(full[8], "/w")

    def test_export_import_round_trip(self):
        self.db.add("s", "/s.py", "", "", "G", env_vars='{"A":"1"}', work_dir="/w")
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        self.db.export_to_file(path)
        other = _make_db()
        other.import_from_file(path)
        sid = other.list_all()[0][0]
        rec = other.get(sid)
        self.assertEqual(parse_env_vars(rec[7]), {"A": "1"})
        self.assertEqual(rec[8], "/w")


class TestRunSpecReachesTheProcess(unittest.TestCase):
    """End-to-end through the real runner and a real subprocess."""

    def _job(self):
        return Job(1, "script", 1, None, "t", "job:1", "g")

    def _drain(self, q):
        out = []
        while not q.empty():
            out.append(q.get_nowait())
        return out

    def test_env_override_is_visible_to_the_child(self):
        q = _queue.Queue()
        spec = build_run_spec(
            [sys.executable, "-c", "import os; print(os.environ['RYOS_TEST_VAR'])"],
            env_vars='{"RYOS_TEST_VAR": "reached"}')
        run_subprocess(q, self._job(), spec, "t", 1)
        text = "".join(i[2] for i in self._drain(q) if i[0] == "stdout")
        self.assertIn("reached", text)

    def test_path_still_reaches_the_child_alongside_an_override(self):
        q = _queue.Queue()
        spec = build_run_spec(
            [sys.executable, "-c", "import os; print('PATH' in os.environ)"],
            env_vars='{"RYOS_TEST_VAR": "x"}')
        run_subprocess(q, self._job(), spec, "t", 1)
        text = "".join(i[2] for i in self._drain(q) if i[0] == "stdout")
        self.assertIn("True", text)

    def test_work_dir_is_where_the_child_runs(self):
        q = _queue.Queue()
        target = os.path.realpath(tempfile.mkdtemp())
        spec = build_run_spec([sys.executable, "-c", "import os; print(os.getcwd())"],
                              work_dir=target)
        run_subprocess(q, self._job(), spec, "t", 1)
        text = "".join(i[2] for i in self._drain(q) if i[0] == "stdout")
        self.assertEqual(os.path.realpath(text.strip()), target)

    def test_a_bare_command_list_still_works(self):
        # The runner accepts a plain list for callers predating RunSpec.
        q = _queue.Queue()
        run_subprocess(q, self._job(), [sys.executable, "-c", "print('plain')"], "t", 1)
        text = "".join(i[2] for i in self._drain(q) if i[0] == "stdout")
        self.assertIn("plain", text)


class TestControllerBuildsRunSpec(unittest.TestCase):
    """Pipeline steps must reach _launch as a RunSpec carrying their script's
    environment -- the controller is the only place that assembles one for a step."""

    def setUp(self):
        self.rec = {"launch": []}
        self.reg = JobRegistry()
        self.q = _queue.Queue()
        self.ctl = JobController(
            self.reg, self.q, _make_db(),
            on_output=lambda *a: None, on_status=lambda *a: None,
            on_notify=lambda *a: None, on_started=lambda *a: None,
            on_finish=lambda *a: None, on_rename=lambda *a: None,
            launch=lambda job, spec, name, sid, tok=None:
                self.rec["launch"].append((spec, name, sid, tok)),
        )

    def _job(self, queue_):
        job = Job(1, "pipeline", None, 1, "p", "job:1", "g",
                  pipeline_name="p", pipeline_queue=queue_, pipeline_total=len(queue_))
        self.reg.add(job)
        return job

    def _step(self, sid, name, path, env_vars=None, work_dir=""):
        return (sid, sid, name, path, "", "", None, TRIGGER_AFTER, env_vars, work_dir)

    def test_step_env_reaches_the_spec(self):
        here = str(Path(__file__).resolve())
        job = self._job([self._step(1, "s", here, env_vars='{"A":"1"}')])
        self.ctl.run_next_pipeline_step(job)
        spec = self.rec["launch"][0][0]
        self.assertIsInstance(spec, RunSpec)
        self.assertEqual(spec.env["A"], "1")

    def test_step_work_dir_reaches_the_spec(self):
        here = str(Path(__file__).resolve())
        target = tempfile.mkdtemp()
        job = self._job([self._step(1, "s", here, work_dir=target)])
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual(self.rec["launch"][0][0].cwd, target)

    def test_step_without_env_inherits(self):
        here = str(Path(__file__).resolve())
        job = self._job([self._step(1, "s", here)])
        self.ctl.run_next_pipeline_step(job)
        self.assertIsNone(self.rec["launch"][0][0].env)

    def test_short_legacy_step_tuple_still_launches(self):
        # 8-tuples predate these columns; they must yield the default spec
        # rather than an IndexError on the run path.
        here = str(Path(__file__).resolve())
        job = self._job([(1, 1, "s", here, "", "", None, TRIGGER_AFTER)])
        self.ctl.run_next_pipeline_step(job)
        spec = self.rec["launch"][0][0]
        self.assertIsNone(spec.env)
        self.assertEqual(spec.cwd, working_dir_for([here]))


# ---------------------------------------------------------------------------
# Run history — storage, retention, formatting, and the controller hooks
# ---------------------------------------------------------------------------
from ryos.db import (  # noqa: E402
    RUN_PIPELINE, RUN_SCRIPT, RUN_STEP, SOURCE_MANUAL, SOURCE_PIPELINE,
)
import datetime  # noqa: E402
from ryos.history import (  # noqa: E402
    describe, format_duration, format_exit_code, format_run_row, format_status,
    format_when, header_row, parse_stamp, summarize,
)


def _run_row(**kw):
    """A list_runs-shaped tuple with sensible defaults."""
    base = dict(id=1, script_id=1, pipeline_id=None, kind=RUN_SCRIPT, name="s",
                started_at="2026-09-14T10:00:00", finished_at="2026-09-14T10:00:04",
                status="ok", exit_code=0, step_index=None,
                trigger_source=SOURCE_MANUAL)
    base.update(kw)
    return (base["id"], base["script_id"], base["pipeline_id"], base["kind"],
            base["name"], base["started_at"], base["finished_at"], base["status"],
            base["exit_code"], base["step_index"], base["trigger_source"])


class TestRunHistoryStorage(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.sid = self.db.add("s", "/s.py", "", "", "G")
        self.now = datetime.datetime.now()

    def test_records_and_reads_back(self):
        self.db.record_run(RUN_SCRIPT, name="s", script_id=self.sid,
                           started_at=self.now, finished_at=self.now,
                           status="ok", exit_code=0)
        rows = self.db.list_runs(script_id=self.sid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][3], RUN_SCRIPT)
        self.assertEqual(rows[0][7], "ok")
        self.assertEqual(rows[0][8], 0)

    def test_exit_code_is_preserved_including_zero(self):
        # 0 is falsy; a naive `if exit_code:` would drop the success case.
        self.db.record_run(RUN_SCRIPT, name="s", script_id=self.sid,
                           started_at=self.now, status="ok", exit_code=0)
        self.assertEqual(self.db.list_runs(script_id=self.sid)[0][8], 0)

    def test_missing_exit_code_stays_null(self):
        self.db.record_run(RUN_SCRIPT, name="s", script_id=self.sid,
                           started_at=self.now, status="error")
        self.assertIsNone(self.db.list_runs(script_id=self.sid)[0][8])

    def test_default_trigger_is_manual(self):
        self.db.record_run(RUN_SCRIPT, name="s", script_id=self.sid,
                           started_at=self.now)
        self.assertEqual(self.db.list_runs(script_id=self.sid)[0][10], SOURCE_MANUAL)

    def test_newest_first(self):
        for i, when in enumerate(["2026-01-01T00:00:00", "2026-06-01T00:00:00",
                                  "2026-03-01T00:00:00"]):
            self.db.record_run(RUN_SCRIPT, name=f"r{i}", script_id=self.sid,
                               started_at=when)
        names = [r[4] for r in self.db.list_runs(script_id=self.sid)]
        self.assertEqual(names, ["r1", "r2", "r0"])

    def test_statuses_narrow_the_list(self):
        for status in ("ok", "error", "stopped", "ok"):
            self.db.record_run(RUN_SCRIPT, name=status, script_id=self.sid,
                               started_at=self.now, status=status)
        got = self.db.list_runs(script_id=self.sid, statuses=("ok",))
        self.assertEqual([r[7] for r in got], ["ok", "ok"])
        got = self.db.list_runs(script_id=self.sid, statuses=("error", "stopped"))
        self.assertEqual(sorted(r[7] for r in got), ["error", "stopped"])
        self.assertEqual(len(self.db.list_runs(script_id=self.sid)), 4)
        self.assertEqual(len(self.db.list_runs(script_id=self.sid, statuses=("ok",),
                                               limit=1)), 1)

    def test_limit_is_respected(self):
        for i in range(10):
            self.db.record_run(RUN_SCRIPT, name=f"r{i}", script_id=self.sid,
                               started_at=self.now)
        self.assertEqual(len(self.db.list_runs(script_id=self.sid, limit=3)), 3)

    def test_filters_by_script(self):
        other = self.db.add("o", "/o.py", "", "", "G")
        self.db.record_run(RUN_SCRIPT, name="mine", script_id=self.sid, started_at=self.now)
        self.db.record_run(RUN_SCRIPT, name="theirs", script_id=other, started_at=self.now)
        self.assertEqual([r[4] for r in self.db.list_runs(script_id=self.sid)], ["mine"])

    def test_filters_by_pipeline(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.record_run(RUN_PIPELINE, name="P", pipeline_id=pid, started_at=self.now)
        self.db.record_run(RUN_SCRIPT, name="s", script_id=self.sid, started_at=self.now)
        self.assertEqual([r[4] for r in self.db.list_runs(pipeline_id=pid)], ["P"])

    def test_accepts_a_datetime_or_a_string(self):
        self.db.record_run(RUN_SCRIPT, name="dt", script_id=self.sid, started_at=self.now)
        self.db.record_run(RUN_SCRIPT, name="str", script_id=self.sid,
                           started_at="2026-09-14T10:00:00")
        for row in self.db.list_runs(script_id=self.sid):
            with self.subTest(name=row[4]):
                self.assertIsNotNone(parse_stamp(row[5]))

    def test_clear_for_one_item_leaves_others(self):
        other = self.db.add("o", "/o.py", "", "", "G")
        self.db.record_run(RUN_SCRIPT, name="mine", script_id=self.sid, started_at=self.now)
        self.db.record_run(RUN_SCRIPT, name="theirs", script_id=other, started_at=self.now)
        self.db.clear_runs(script_id=self.sid)
        self.assertEqual(self.db.list_runs(script_id=self.sid), [])
        self.assertEqual(len(self.db.list_runs(script_id=other)), 1)


class TestRunHistoryRetention(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.sid = self.db.add("s", "/s.py", "", "")
        now = datetime.datetime.now()
        self.db.record_run(RUN_SCRIPT, name="recent", script_id=self.sid,
                           started_at=now - datetime.timedelta(days=1))
        self.db.record_run(RUN_SCRIPT, name="old", script_id=self.sid,
                           started_at=now - datetime.timedelta(days=200))

    def test_prunes_only_what_is_past_the_window(self):
        removed = self.db.prune_runs(90)
        self.assertEqual(removed, 1)
        self.assertEqual([r[4] for r in self.db.list_runs(script_id=self.sid)], ["recent"])

    def test_zero_disables_pruning(self):
        # An off-by-one that treated 0 as "keep nothing" would silently destroy
        # the user's entire history.
        self.assertEqual(self.db.prune_runs(0), 0)
        self.assertEqual(len(self.db.list_runs(script_id=self.sid)), 2)

    def test_negative_disables_pruning(self):
        self.assertEqual(self.db.prune_runs(-5), 0)
        self.assertEqual(len(self.db.list_runs(script_id=self.sid)), 2)

    def test_pruning_is_idempotent(self):
        self.db.prune_runs(90)
        self.assertEqual(self.db.prune_runs(90), 0)

    def test_sub_second_runs_keep_a_real_duration(self):
        # Stored at seconds resolution, every fast script would read "0.0s".
        db = _make_db()
        sid = db.add("s", "/s.py", "", "")
        start = datetime.datetime.now()
        db.record_run(RUN_SCRIPT, name="quick", script_id=sid, started_at=start,
                      finished_at=start + datetime.timedelta(milliseconds=420),
                      status="ok", exit_code=0)
        row = db.list_runs(script_id=sid)[0]
        self.assertEqual(format_duration(row[5], row[6]), "0.4s")

    def test_millisecond_stamps_still_sort_and_prune(self):
        db = _make_db()
        sid = db.add("s", "/s.py", "", "")
        now = datetime.datetime.now()
        db.record_run(RUN_SCRIPT, name="new", script_id=sid, started_at=now)
        db.record_run(RUN_SCRIPT, name="old", script_id=sid,
                      started_at=now - datetime.timedelta(days=200))
        self.assertEqual([r[4] for r in db.list_runs(script_id=sid)], ["new", "old"])
        self.assertEqual(db.prune_runs(90), 1)
        self.assertEqual([r[4] for r in db.list_runs(script_id=sid)], ["new"])


class TestRunHistoryFormatting(unittest.TestCase):

    def test_when_has_no_year(self):
        self.assertEqual(format_when("2026-09-14T14:03:09"), "09-14 14:03:09")

    def test_unparseable_stamp_renders_as_a_dash(self):
        # History outlives the code that wrote it; a bad stamp must not raise
        # inside a list redraw.
        self.assertEqual(format_when("not-a-date"), "—")
        self.assertIsNone(parse_stamp("not-a-date"))

    def test_seconds_below_a_minute(self):
        self.assertEqual(format_duration("2026-09-14T10:00:00", "2026-09-14T10:00:04"), "4.0s")

    def test_minutes_are_zero_padded(self):
        self.assertEqual(format_duration("2026-09-14T10:00:00", "2026-09-14T10:02:05"), "2m 05s")

    def test_missing_finish_has_no_duration(self):
        self.assertEqual(format_duration("2026-09-14T10:00:00", None), "—")

    def test_negative_duration_is_rejected(self):
        # A clock change shouldn't render "-3600.0s".
        self.assertEqual(format_duration("2026-09-14T10:00:00", "2026-09-14T09:00:00"), "—")

    def test_status_marks(self):
        # The rows' own words for an outcome, so the two never disagree.
        self.assertEqual(format_status("ok"), "✓ OK")
        self.assertEqual(format_status("error"), "✗ Failed")
        self.assertEqual(format_status(None), "—")

    def test_clear_prompt_counts_and_warns(self):
        from ryos.history import clear_prompt
        self.assertEqual(clear_prompt(1),
                         "Delete the 1 recorded run shown here? This can't be undone.")
        self.assertIn("12 recorded runs", clear_prompt(12))

    def test_unknown_status_passes_through(self):
        self.assertEqual(format_status("weird"), "weird")

    def test_exit_zero_is_shown_not_blanked(self):
        self.assertEqual(format_exit_code(0), "0")
        self.assertEqual(format_exit_code(None), "—")

    def test_step_rows_name_their_position(self):
        self.assertEqual(describe(_run_row(kind=RUN_STEP, step_index=3, name="build")),
                         "step 3  build")

    def test_non_step_rows_are_just_the_name(self):
        self.assertEqual(describe(_run_row(name="build")), "build")

    def test_columns_line_up_with_the_header(self):
        # The list is monospace; a row wider than its columns would shear the
        # whole table.
        header = header_row()
        at = header.index("WHAT")
        for row in (_run_row(name="probe"),
                    _run_row(name="probe", status="error", exit_code=127),
                    _run_row(name="probe", finished_at=None, status="stopped",
                             exit_code=None),
                    _run_row(name="probe", kind=RUN_STEP, step_index=12),
                    _run_row(name="probe", started_at="bad", finished_at=None,
                             status=None, exit_code=None)):
            with self.subTest(row=row):
                # Positional, not a search: the name can also occur inside an
                # earlier column's text.
                self.assertTrue(format_run_row(row)[at:].startswith(describe(row)))

    def test_who_started_it(self):
        from ryos.history import format_source
        for source, word in (("manual", "You"), ("schedule", "Schedule"),
                             ("pipeline", "Pipeline"), ("cli", "CLI"), ("agent", "Agent"),
                             ("trigger", "Trigger"), ("startup", "Startup"), ("other", "other"), (None, "—")):
            with self.subTest(source=source):
                self.assertEqual(format_source(source), word)
        header = header_row()
        row = format_run_row(_run_row(trigger_source="agent"))
        self.assertEqual(row[header.index("BY"):].split()[0], "Agent")

    def test_summarize_counts(self):
        rows = [_run_row(status="ok"), _run_row(status="error"), _run_row(status="ok")]
        self.assertEqual(summarize(rows), "3 runs · 2 passed · 1 failed")

    def test_summarize_singular(self):
        self.assertIn("1 run ", summarize([_run_row()]))

    def test_summarize_empty(self):
        self.assertEqual(summarize([]), "No runs recorded yet.")

    def test_a_pattern_failure_shows_its_rule_and_line(self):
        from ryos.history import format_failure, run_lines
        reason = {"rule": "error:", "common": True, "line": "gcc: error: x", "line_no": 12}
        self.assertEqual(format_failure(reason),
                         '    ↳ matched "error:" (common pattern) on line 12: gcc: error: x')
        failed, passed = _run_row(id=2, status="error", exit_code=0), _run_row(id=1)
        self.assertEqual(run_lines([failed, passed], {2: reason}),
                         [header_row(), format_run_row(failed), format_failure(reason),
                          format_run_row(passed)])
        self.assertEqual(run_lines([passed], {}), [header_row(), format_run_row(passed)])


class _FakeProc:
    def __init__(self, returncode):
        self.returncode = returncode

    def poll(self):
        return self.returncode


class TestControllerWritesHistory(unittest.TestCase):
    """The controller is the only place a run gets recorded, so both the ad-hoc
    and the pipeline paths must land there."""

    def setUp(self):
        self.db = _make_db()
        self.reg = JobRegistry()
        self.q = _queue.Queue()
        self.finished = []
        self.ctl = JobController(
            self.reg, self.q, self.db,
            on_output=lambda *a: None, on_status=lambda *a: None,
            on_notify=lambda *a: None, on_started=lambda *a: None,
            on_finish=lambda j: self.finished.append(j),
            on_rename=lambda *a: None,
            launch=lambda *a, **k: None,
        )

    def _script_job(self, trigger=SOURCE_MANUAL):
        job = Job(1, "script", 7, None, "build", "job:1", "g", trigger=trigger)
        self.reg.add(job)
        return job

    def _pipeline_job(self, steps, total=None):
        job = Job(2, "pipeline", None, 3, "p", "job:2", "g", pipeline_name="Nightly",
                  pipeline_queue=list(steps), pipeline_total=total or len(steps))
        self.reg.add(job)
        return job

    def _step(self, sid, name, trigger_mode=TRIGGER_AFTER):
        return (sid, sid, name, __file__, "", "", None, trigger_mode)

    # ---- ad-hoc scripts ---------------------------------------------------

    def test_script_run_is_recorded(self):
        job = self._script_job()
        self.ctl.handle_step_done(job, 7, "ok")
        rows = self.db.list_runs(script_id=7)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][3], RUN_SCRIPT)
        self.assertEqual(rows[0][7], "ok")

    def test_script_failure_is_recorded(self):
        job = self._script_job()
        self.ctl.handle_step_done(job, 7, "error")
        self.assertEqual(self.db.list_runs(script_id=7)[0][7], "error")

    def test_exit_code_comes_from_the_process_handle(self):
        job = self._script_job()
        job.processes[None] = _FakeProc(3)
        self.ctl.handle_step_done(job, 7, "error")
        self.assertEqual(self.db.list_runs(script_id=7)[0][8], 3)

    def test_no_process_means_no_exit_code(self):
        # A launch failure never produced one.
        job = self._script_job()
        self.ctl.handle_step_done(job, 7, "error")
        self.assertIsNone(self.db.list_runs(script_id=7)[0][8])

    def test_a_pattern_failure_records_its_rule_and_line(self):
        from ryos.failurepatterns import Hit
        job = self._script_job()
        job.processes[None] = _FakeProc(0)
        job.rule_hits[None] = Hit("error:", True, "gcc: error: x", 4)
        self.ctl.handle_step_done(job, 7, "error")
        row = self.db.list_runs(script_id=7)[0]
        self.assertEqual((row[7], row[8]), ("error", 0))
        reason = {"rule": "error:", "common": True, "line": "gcc: error: x", "line_no": 4}
        self.assertEqual(self.db.run_failures([row[0]]), {row[0]: reason})
        self.assertEqual(job.failed_by, reason)
        self.assertEqual(job.rule_hits, {})

    def test_a_stopped_run_records_no_pattern(self):
        from ryos.failurepatterns import Hit
        from ryos.jobs import STOPPED
        job = self._script_job()
        job.rule_hits[None] = Hit("error:", True, "gcc: error: x", 4)
        self.ctl.handle_step_done(job, 7, STOPPED)
        row = self.db.list_runs(script_id=7)[0]
        self.assertEqual(row[7], STOPPED)
        self.assertEqual(self.db.run_failures([row[0]]), {})
        self.assertIsNone(job.failed_by)

    def test_job_trigger_is_carried_into_the_row(self):
        # Nothing sets a non-manual trigger yet; the scheduler will.
        job = self._script_job(trigger="schedule")
        self.ctl.handle_step_done(job, 7, "ok")
        self.assertEqual(self.db.list_runs(script_id=7)[0][10], "schedule")

    # ---- pipelines --------------------------------------------------------

    def test_each_step_gets_its_own_row(self):
        job = self._pipeline_job([self._step(1, "a"), self._step(2, "b")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "ok", token=1)
        self.ctl.handle_step_done(job, 2, "ok", token=2)
        steps = [r for r in self.db.list_runs(pipeline_id=3) if r[3] == RUN_STEP]
        self.assertEqual(len(steps), 2)
        self.assertEqual(sorted(r[4] for r in steps), ["a", "b"])

    def test_step_rows_use_the_pipeline_trigger_source(self):
        job = self._pipeline_job([self._step(1, "a")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "ok", token=1)
        step = [r for r in self.db.list_runs(pipeline_id=3) if r[3] == RUN_STEP][0]
        self.assertEqual(step[10], SOURCE_PIPELINE)

    def test_pipeline_summary_row_on_success(self):
        job = self._pipeline_job([self._step(1, "a")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "ok", token=1)
        summary = [r for r in self.db.list_runs(pipeline_id=3) if r[3] == RUN_PIPELINE]
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0][7], "ok")
        self.assertEqual(summary[0][4], "Nightly")

    def test_pipeline_summary_row_on_failure_names_the_failed_step(self):
        job = self._pipeline_job([self._step(1, "a"), self._step(2, "b")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "error", token=1)
        summary = [r for r in self.db.list_runs(pipeline_id=3) if r[3] == RUN_PIPELINE][0]
        self.assertEqual(summary[7], "error")
        self.assertEqual(summary[9], 1)

    def test_no_summary_row_while_steps_remain(self):
        job = self._pipeline_job([self._step(1, "a"), self._step(2, "b")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "ok", token=1)
        self.assertEqual([r for r in self.db.list_runs(pipeline_id=3)
                          if r[3] == RUN_PIPELINE], [])

    def test_concurrent_group_members_each_get_a_row(self):
        # Settlement rewrites the group's status; the per-member rows must
        # still carry each member's own result.
        job = self._pipeline_job([self._step(1, "a"),
                                  self._step(2, "b", TRIGGER_WITH)])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "ok", token=1)
        self.ctl.handle_step_done(job, 2, "error", token=2)
        steps = {r[4]: r[7] for r in self.db.list_runs(pipeline_id=3) if r[3] == RUN_STEP}
        self.assertEqual(steps, {"a": "ok", "b": "error"})

    def test_a_history_failure_does_not_break_the_run(self):
        # History is secondary; a DB problem must not stop a pipeline.
        job = self._script_job()
        with mock.patch.object(self.db, "record_run", side_effect=RuntimeError("boom")):
            self.ctl.handle_step_done(job, 7, "ok")
        self.assertEqual(len(self.finished), 1)


# ---------------------------------------------------------------------------
# Scheduling — the date maths, then the storage
# ---------------------------------------------------------------------------
from ryos.scheduling import (  # noqa: E402
    CATCH_UP_ALL, CATCH_UP_ONCE, CATCH_UP_SKIP, DAILY, INTERVAL, MAX_CATCH_UP,
    WEEKLY, describe_spec, next_occurrence, normalize_spec,
    parse_time_of_day,
    preview, resolve_due,
)

MON = datetime.datetime(2026, 9, 14, 8, 30)   # a Monday morning


class TestNormalizeSpec(unittest.TestCase):
    """A corrupt or hand-edited row must disable its schedule, never raise."""

    def test_interval_minutes(self):
        self.assertEqual(normalize_spec(INTERVAL, {"minutes": 30}), {"minutes": 30})

    def test_interval_accepts_a_numeric_string(self):
        # The dialog hands over whatever was typed into the entry.
        self.assertEqual(normalize_spec(INTERVAL, {"minutes": "45"}), {"minutes": 45})

    def test_interval_below_one_minute_is_rejected(self):
        # Anything under the tick interval would fire faster than it is serviced.
        for bad in (0, -5):
            with self.subTest(minutes=bad):
                self.assertIsNone(normalize_spec(INTERVAL, {"minutes": bad}))

    def test_interval_garbage_is_rejected(self):
        for bad in ({"minutes": "soon"}, {"minutes": None}, {}, None, "nope"):
            with self.subTest(spec=bad):
                self.assertIsNone(normalize_spec(INTERVAL, bad))

    def test_daily_time_is_padded(self):
        self.assertEqual(normalize_spec(DAILY, {"at": "9:5"}), {"at": "09:05"})

    def test_daily_out_of_range_is_rejected(self):
        for bad in ("24:00", "12:60", "-1:00", "noon", ""):
            with self.subTest(at=bad):
                self.assertIsNone(normalize_spec(DAILY, {"at": bad}))

    def test_weekly_days_are_deduped_and_sorted(self):
        self.assertEqual(normalize_spec(WEEKLY, {"at": "09:00", "days": [4, 0, 4]}),
                         {"at": "09:00", "days": [0, 4]})

    def test_weekly_out_of_range_days_are_dropped(self):
        self.assertEqual(normalize_spec(WEEKLY, {"at": "09:00", "days": [1, 9, -2]}),
                         {"at": "09:00", "days": [1]})

    def test_weekly_with_no_days_is_rejected(self):
        # It would never fire, so it must not be storable as enabled.
        self.assertIsNone(normalize_spec(WEEKLY, {"at": "09:00", "days": []}))
        self.assertIsNone(normalize_spec(WEEKLY, {"at": "09:00", "days": "mon"}))

    def test_unknown_spec_type_is_rejected(self):
        self.assertIsNone(normalize_spec("cron", {"expr": "* * * * *"}))

    def test_parse_time_of_day_passes_through_a_time(self):
        t = datetime.time(7, 30)
        self.assertEqual(parse_time_of_day(t), t)


class TestNextOccurrence(unittest.TestCase):

    def test_interval_adds_the_delta(self):
        self.assertEqual(next_occurrence(INTERVAL, {"minutes": 30}, MON),
                         MON + datetime.timedelta(minutes=30))

    def test_daily_later_today(self):
        self.assertEqual(next_occurrence(DAILY, {"at": "09:00"}, MON),
                         datetime.datetime(2026, 9, 14, 9, 0))

    def test_daily_already_passed_rolls_to_tomorrow(self):
        self.assertEqual(next_occurrence(DAILY, {"at": "08:00"}, MON),
                         datetime.datetime(2026, 9, 15, 8, 0))

    def test_exactly_now_still_advances(self):
        # Strictly-after, or a just-fired schedule would hand back the same
        # moment and fire again on the next tick forever.
        at_nine = datetime.datetime(2026, 9, 14, 9, 0)
        self.assertEqual(next_occurrence(DAILY, {"at": "09:00"}, at_nine),
                         datetime.datetime(2026, 9, 15, 9, 0))

    def test_weekly_picks_today_when_it_is_still_ahead(self):
        self.assertEqual(next_occurrence(WEEKLY, {"at": "18:30", "days": [0]}, MON),
                         datetime.datetime(2026, 9, 14, 18, 30))

    def test_weekly_wraps_to_next_week(self):
        # Monday 08:30 asking for Mondays at 08:00 -> next Monday.
        self.assertEqual(next_occurrence(WEEKLY, {"at": "08:00", "days": [0]}, MON),
                         datetime.datetime(2026, 9, 21, 8, 0))

    def test_weekly_finds_the_nearest_of_several_days(self):
        nxt = next_occurrence(WEEKLY, {"at": "09:00", "days": [0, 2, 4]}, MON)
        self.assertEqual(nxt, datetime.datetime(2026, 9, 14, 9, 0))

    def test_month_rollover(self):
        eve = datetime.datetime(2026, 9, 30, 23, 0)
        self.assertEqual(next_occurrence(DAILY, {"at": "09:00"}, eve),
                         datetime.datetime(2026, 10, 1, 9, 0))

    def test_year_rollover(self):
        eve = datetime.datetime(2026, 12, 31, 23, 0)
        self.assertEqual(next_occurrence(DAILY, {"at": "09:00"}, eve),
                         datetime.datetime(2027, 1, 1, 9, 0))

    def test_leap_day(self):
        eve = datetime.datetime(2028, 2, 28, 23, 0)
        self.assertEqual(next_occurrence(DAILY, {"at": "09:00"}, eve),
                         datetime.datetime(2028, 2, 29, 9, 0))

    def test_unusable_spec_yields_none(self):
        self.assertIsNone(next_occurrence(DAILY, {"at": "25:00"}, MON))
        self.assertIsNone(next_occurrence("cron", {}, MON))


class TestDaylightSaving(unittest.TestCase):
    """'Daily at 09:00' means 09:00 on the wall clock, both sides of a change.

    The maths is naive-local by design, and the next run is recomputed from a
    real timestamp rather than by adding a fixed delta -- adding deltas is what
    drifts by an hour twice a year.
    """

    def test_spring_forward_keeps_the_wall_clock_time(self):
        # 2026-03-29 is the European spring-forward Sunday.
        before = datetime.datetime(2026, 3, 28, 10, 0)
        runs = preview(DAILY, {"at": "09:00"}, before, 3)
        self.assertTrue(all(r.hour == 9 and r.minute == 0 for r in runs), runs)
        self.assertEqual([r.date().isoformat() for r in runs],
                         ["2026-03-29", "2026-03-30", "2026-03-31"])

    def test_autumn_back_keeps_the_wall_clock_time(self):
        before = datetime.datetime(2026, 10, 24, 10, 0)
        runs = preview(DAILY, {"at": "09:00"}, before, 3)
        self.assertTrue(all(r.hour == 9 for r in runs), runs)

    def test_weekly_keeps_its_weekday_across_the_change(self):
        runs = preview(WEEKLY, {"at": "09:00", "days": [6]},
                       datetime.datetime(2026, 3, 20, 10, 0), 3)
        self.assertTrue(all(r.weekday() == 6 for r in runs), runs)


class TestPreview(unittest.TestCase):

    def test_returns_the_requested_count_in_order(self):
        runs = preview(INTERVAL, {"minutes": 15}, MON, 4)
        self.assertEqual(len(runs), 4)
        self.assertEqual(runs, sorted(runs))

    def test_each_entry_is_strictly_later(self):
        runs = preview(DAILY, {"at": "09:00"}, MON, 5)
        self.assertTrue(all(b > a for a, b in zip(runs, runs[1:])))

    def test_unusable_spec_previews_nothing(self):
        self.assertEqual(preview(WEEKLY, {"at": "09:00", "days": []}, MON, 5), [])

    def test_zero_count(self):
        self.assertEqual(preview(DAILY, {"at": "09:00"}, MON, 0), [])


class TestResolveDue(unittest.TestCase):
    """What a schedule owes after RYOS has been closed."""

    SPEC = (DAILY, {"at": "09:00"})

    def test_not_due_yet_changes_nothing(self):
        later = datetime.datetime(2026, 9, 15, 9, 0)
        times, nxt = resolve_due(*self.SPEC, later, MON)
        self.assertEqual((times, nxt), (0, later))

    def test_never_scheduled_just_gets_a_next_time(self):
        times, nxt = resolve_due(*self.SPEC, None, MON)
        self.assertEqual(times, 0)
        self.assertEqual(nxt, datetime.datetime(2026, 9, 14, 9, 0))

    def test_skip_runs_nothing_but_moves_on(self):
        missed = datetime.datetime(2026, 9, 12, 9, 0)
        now = datetime.datetime(2026, 9, 14, 10, 0)
        times, nxt = resolve_due(*self.SPEC, missed, now, CATCH_UP_SKIP)
        self.assertEqual(times, 0)
        self.assertGreater(nxt, now)

    def test_once_runs_exactly_one_however_many_were_missed(self):
        missed = datetime.datetime(2026, 8, 1, 9, 0)      # six weeks of misses
        now = datetime.datetime(2026, 9, 14, 10, 0)
        times, nxt = resolve_due(*self.SPEC, missed, now, CATCH_UP_ONCE)
        self.assertEqual(times, 1)
        self.assertGreater(nxt, now)

    def test_all_runs_each_missed_occurrence(self):
        missed = datetime.datetime(2026, 9, 12, 9, 0)
        now = datetime.datetime(2026, 9, 14, 10, 0)
        times, _ = resolve_due(*self.SPEC, missed, now, CATCH_UP_ALL)
        self.assertEqual(times, 3)                        # 12th, 13th, 14th

    def test_all_is_capped(self):
        # A laptop closed for a fortnight must not come back to a stampede.
        missed = datetime.datetime(2026, 9, 1, 0, 0)
        now = datetime.datetime(2026, 9, 14, 0, 0)
        times, _ = resolve_due(INTERVAL, {"minutes": 1}, missed, now, CATCH_UP_ALL)
        self.assertEqual(times, MAX_CATCH_UP)

    def test_next_is_always_in_the_future(self):
        now = datetime.datetime(2026, 9, 14, 10, 0)
        for mode in (CATCH_UP_SKIP, CATCH_UP_ONCE, CATCH_UP_ALL):
            with self.subTest(mode=mode):
                _times, nxt = resolve_due(*self.SPEC,
                                          datetime.datetime(2026, 9, 1, 9, 0),
                                          now, mode)
                self.assertGreater(nxt, now)

    def test_a_clock_jump_backwards_does_not_rewind_the_schedule(self):
        # next_run_at is recomputed from `now`, never from the stale value.
        stale = datetime.datetime(2026, 9, 20, 9, 0)
        now = datetime.datetime(2026, 9, 14, 10, 0)
        times, nxt = resolve_due(*self.SPEC, stale, now, CATCH_UP_ONCE)
        self.assertEqual((times, nxt), (0, stale))

    def test_unusable_spec_stops_scheduling(self):
        times, nxt = resolve_due(WEEKLY, {"at": "09:00", "days": []}, MON, MON)
        self.assertEqual(times, 0)
        self.assertIsNone(nxt)


class TestDescribe(unittest.TestCase):

    def test_minutes(self):
        self.assertEqual(describe_spec(INTERVAL, {"minutes": 30}), "Every 30 minutes")

    def test_singular_minute(self):
        self.assertEqual(describe_spec(INTERVAL, {"minutes": 1}), "Every 1 minute")

    def test_whole_hours_read_as_hours(self):
        self.assertEqual(describe_spec(INTERVAL, {"minutes": 120}), "Every 2 hours")

    def test_daily(self):
        self.assertEqual(describe_spec(DAILY, {"at": "09:00"}), "Daily at 09:00")

    def test_weekly_names_its_days(self):
        self.assertEqual(describe_spec(WEEKLY, {"at": "18:30", "days": [0, 2]}),
                         "Mon, Wed at 18:30")

    def test_invalid_says_so(self):
        self.assertEqual(describe_spec(DAILY, {"at": "nope"}), "Invalid schedule")


class TestScheduleStorage(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.sid = self.db.add("s", "/s.py", "", "", "G")
        self.now = datetime.datetime(2026, 9, 14, 10, 0)

    def _add(self, **kw):
        opts = dict(script_id=self.sid, spec_type=DAILY,
                    spec=json.dumps({"at": "09:00"}))
        opts.update(kw)
        return self.db.add_schedule("script", **opts)

    def test_disabled_by_default(self):
        # A schedule that started firing before its owner saw the preview
        # would be a nasty surprise.
        self._add()
        self.assertEqual(self.db.get_schedule(script_id=self.sid)[6], 0)

    def test_round_trip(self):
        self._add(enabled=True, catch_up=CATCH_UP_SKIP,
                  next_run_at=self.now)
        row = self.db.get_schedule(script_id=self.sid)
        self.assertEqual(row[4], DAILY)
        self.assertEqual(json.loads(row[5]), {"at": "09:00"})
        self.assertEqual(row[6], 1)
        self.assertEqual(row[7], CATCH_UP_SKIP)

    def test_due_when_next_run_has_passed(self):
        self._add(enabled=True, next_run_at=self.now - datetime.timedelta(hours=1))
        self.assertEqual(len(self.db.due_schedules(self.now)), 1)

    def test_not_due_before_its_time(self):
        self._add(enabled=True, next_run_at=self.now + datetime.timedelta(hours=1))
        self.assertEqual(self.db.due_schedules(self.now), [])

    def test_disabled_is_never_due(self):
        self._add(enabled=False, next_run_at=self.now - datetime.timedelta(days=1))
        self.assertEqual(self.db.due_schedules(self.now), [])

    def test_null_next_run_is_due(self):
        # Otherwise a schedule enabled without one would sit inert forever.
        self._add(enabled=True, next_run_at=None)
        self.assertEqual(len(self.db.due_schedules(self.now)), 1)

    def test_marking_fired_advances_and_clears_due(self):
        sched = self._add(enabled=True, next_run_at=self.now - datetime.timedelta(hours=1))
        self.db.mark_schedule_fired(sched, self.now + datetime.timedelta(days=1), self.now)
        self.assertEqual(self.db.due_schedules(self.now), [])
        row = self.db.get_schedule(script_id=self.sid)
        self.assertIsNotNone(row[9])            # last_run_at recorded

    def test_marking_without_a_last_run_leaves_it_alone(self):
        # A skipped run advances next_run_at but must not claim it ran.
        sched = self._add(enabled=True, next_run_at=self.now)
        self.db.mark_schedule_fired(sched, self.now + datetime.timedelta(days=1))
        self.assertIsNone(self.db.get_schedule(script_id=self.sid)[9])

    def test_scheduled_ids_only_lists_enabled(self):
        self._add(enabled=True)
        other = self.db.add("o", "/o.py", "", "", "G")
        self.db.add_schedule("script", script_id=other, spec_type=DAILY,
                             spec=json.dumps({"at": "09:00"}), enabled=False)
        scripts, pipelines = self.db.scheduled_ids()
        self.assertEqual(scripts, {self.sid})
        self.assertEqual(pipelines, set())

    def test_pipeline_schedules_are_separate(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.add_schedule("pipeline", pipeline_id=pid, spec_type=DAILY,
                             spec=json.dumps({"at": "09:00"}), enabled=True)
        scripts, pipelines = self.db.scheduled_ids()
        self.assertEqual(pipelines, {pid})
        self.assertEqual(scripts, set())
        self.assertIsNotNone(self.db.get_schedule(pipeline_id=pid))

    def test_delete(self):
        sched = self._add()
        self.db.delete_schedule(sched)
        self.assertIsNone(self.db.get_schedule(script_id=self.sid))

    def test_update_replaces_the_spec(self):
        sched = self._add()
        self.db.update_schedule(sched, spec_type=INTERVAL,
                                spec=json.dumps({"minutes": 15}),
                                catch_up=CATCH_UP_ALL, enabled=True,
                                next_run_at=self.now)
        row = self.db.get_schedule(script_id=self.sid)
        self.assertEqual(row[4], INTERVAL)
        self.assertEqual(row[7], CATCH_UP_ALL)
        self.assertEqual(row[6], 1)

    def test_no_schedule_reads_as_none(self):
        self.assertIsNone(self.db.get_schedule(script_id=self.sid))


# ---------------------------------------------------------------------------
# Row widths (tripwire for the widened-tuple regression class)
# ---------------------------------------------------------------------------

class TestRowWidthsArePinned(unittest.TestCase):
    """Widening a DB row has broken a fixed-arity unpack in the UI three times.

    db.get() grew temp_param and later env_vars/work_dir, breaking
    ScriptCard._run; list_pipeline_steps grew trigger_mode and later the same
    two columns, breaking the pipeline editor so its step list came up empty
    (issue #2). Both shipped, because the headless suite mocks Tk and never
    executes those widget paths.

    These pins do not stop anyone widening a row -- they make it deliberate.
    When one fails, update the number here AND check that accessor's consumers
    slice (row[:N]) rather than unpacking a fixed number of names.
    """

    EXPECTED_WIDTHS = {
        "list_all": 12,
        "get": 9,
        "list_pipelines": 4,
        "list_pipeline_steps": 14,
        "list_param_presets": 3,
        "list_runs": 11,
        "list_schedules": 11,
        "list_triggers": 8,
        "list_groups_with_meta": 2,
        "pipeline_params": 2,
    }

    @classmethod
    def setUpClass(cls):
        cls.db = _make_db()
        cls.db.create_group("G")     # db.add() doesn't create the group row
        cls.sid = cls.db.add("s", "/s.py", "--p", "python", "G")
        cls.pid = cls.db.create_pipeline("P", "G")
        cls.db.add_pipeline_step(cls.pid, cls.sid)
        cls.db.set_pipeline_params(cls.pid, [("TARGET", "staging")])
        cls.db.replace_param_presets(cls.sid, [("fast", "--fast")])
        cls.db.record_run(RUN_SCRIPT, name="s", script_id=cls.sid,
                          started_at=datetime.datetime.now(), status="ok")
        cls.db.add_schedule("script", script_id=cls.sid, spec_type=DAILY,
                            spec=json.dumps({"at": "09:00"}))
        cls.db.add_trigger("script", script_id=cls.sid, folder="/in")

    def _rows(self, name):
        calls = {
            "list_all": lambda: self.db.list_all(),
            "get": lambda: [self.db.get(self.sid)],
            "list_pipelines": lambda: self.db.list_pipelines("G"),
            "list_pipeline_steps": lambda: self.db.list_pipeline_steps(self.pid),
            "list_param_presets": lambda: self.db.list_param_presets(self.sid),
            "list_runs": lambda: self.db.list_runs(script_id=self.sid),
            "list_schedules": lambda: self.db.list_schedules(script_id=self.sid),
            "list_triggers": lambda: self.db.list_triggers(script_id=self.sid),
            "list_groups_with_meta": lambda: self.db.list_groups_with_meta(),
            "pipeline_params": lambda: self.db.pipeline_params(self.pid),
        }
        return calls[name]()

    def test_widths(self):
        for name, width in self.EXPECTED_WIDTHS.items():
            with self.subTest(accessor=name):
                rows = self._rows(name)
                self.assertTrue(rows, f"{name} returned nothing to measure")
                self.assertEqual(
                    len(rows[0]), width,
                    f"{name} row width changed ({len(rows[0])} != {width}). "
                    f"Update the pin AND check its consumers slice row[:N] "
                    f"instead of unpacking a fixed number of names.")

    def test_every_pinned_accessor_still_exists(self):
        for name in self.EXPECTED_WIDTHS:
            with self.subTest(accessor=name):
                self.assertTrue(callable(getattr(self.db, name, None)))


class TestPipelineEditorUnpacksDefensively(unittest.TestCase):
    """The editor's step rows must be sliced, not unpacked whole.

    tests/qt_smoke.py covers this behaviourally; this catches a
    reintroduction in the headless suite too.
    """

    SRC = Path(__file__).resolve().parents[1] / "ryos" / "qtui" / "pipeline.py"

    def test_no_fixed_arity_unpack_of_a_step_row(self):
        tree = ast.parse(self.SRC.read_text(encoding="utf-8"))
        offenders = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                target = node.targets[0]
                value = node.value
            elif isinstance(node, ast.For):
                target, value = node.target, node.iter
            else:
                continue
            if not isinstance(target, ast.Tuple):
                continue
            # A slice (row[:8]) or a starred name is width-tolerant.
            if isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Slice):
                continue
            if any(isinstance(e, ast.Starred) for e in target.elts):
                continue
            if len(target.elts) >= 6:
                offenders.append(node.lineno)
        self.assertEqual(offenders, [],
                         "pipeline.py unpacks a wide row at these lines; "
                         "slice it (row[:8]) so a new column can't empty the list")


# ---------------------------------------------------------------------------
# Per-step failure policy (on_failure / retries / run_when)
# ---------------------------------------------------------------------------
from ryos.db import (  # noqa: E402
    FAIL_CONTINUE, FAIL_STOP, WHEN_ALWAYS, WHEN_ON_FAILURE, WHEN_ON_SUCCESS,
)
from ryos.job_controller import (  # noqa: E402
    should_run_step, step_on_failure, step_retries, step_run_when,
)
# Moved to ryos.pipelinesteps for the Qt editor (phase 2.5); the existing
# tests below follow it rather than being duplicated.
from ryos.pipelinesteps import policy_marks as _policy_marks  # noqa: E402


def _policy_step(name="s", *, mode=TRIGGER_AFTER, on_failure=FAIL_STOP,
                 retries=0, run_when=WHEN_ALWAYS, path=None):
    """A 13-wide step row, the shape list_pipeline_steps returns."""
    return (1, 1, name, path or __file__, "", "", None, mode, None, "",
            on_failure, retries, run_when)


class TestStepPolicyReaders(unittest.TestCase):
    """Rows narrower than 13 predate these columns and must read as defaults."""

    def test_defaults_from_a_full_row(self):
        row = _policy_step()
        self.assertEqual(step_on_failure(row), FAIL_STOP)
        self.assertEqual(step_retries(row), 0)
        self.assertEqual(step_run_when(row), WHEN_ALWAYS)

    def test_short_row_reads_as_default(self):
        short = (1, 1, "s", "/s.py", "", "", None, TRIGGER_AFTER)
        self.assertEqual(step_on_failure(short), FAIL_STOP)
        self.assertEqual(step_retries(short), 0)
        self.assertEqual(step_run_when(short), WHEN_ALWAYS)

    def test_values_are_read_back(self):
        row = _policy_step(on_failure=FAIL_CONTINUE, retries=3,
                           run_when=WHEN_ON_FAILURE)
        self.assertEqual(step_on_failure(row), FAIL_CONTINUE)
        self.assertEqual(step_retries(row), 3)
        self.assertEqual(step_run_when(row), WHEN_ON_FAILURE)

    def test_unusable_retries_read_as_zero(self):
        # This sits on the run path; a bad value must not raise mid-pipeline.
        for bad in ("lots", None, -4):
            with self.subTest(retries=bad):
                self.assertEqual(step_retries(_policy_step(retries=bad)), 0)


class TestShouldRunStep(unittest.TestCase):
    """The condition is the whole of run_when's behaviour, so pin every case."""

    def test_always_runs_normally(self):
        self.assertTrue(should_run_step(_policy_step(), failed=False, stopping=False))
        self.assertTrue(should_run_step(_policy_step(), failed=True, stopping=False))

    def test_always_is_skipped_once_stopping(self):
        # This is what reproduces the original behaviour, where a failure
        # cleared the queue outright.
        self.assertFalse(should_run_step(_policy_step(), failed=True, stopping=True))

    def test_on_success_needs_a_clean_run(self):
        step = _policy_step(run_when=WHEN_ON_SUCCESS)
        self.assertTrue(should_run_step(step, failed=False, stopping=False))
        self.assertFalse(should_run_step(step, failed=True, stopping=False))

    def test_on_success_is_skipped_after_a_tolerated_failure(self):
        # A continue step's failure still counts as "something has failed".
        step = _policy_step(run_when=WHEN_ON_SUCCESS)
        self.assertFalse(should_run_step(step, failed=True, stopping=False))

    def test_on_failure_needs_a_failure(self):
        step = _policy_step(run_when=WHEN_ON_FAILURE)
        self.assertFalse(should_run_step(step, failed=False, stopping=False))
        self.assertTrue(should_run_step(step, failed=True, stopping=False))

    def test_on_failure_survives_stopping(self):
        # Cleanup steps are precisely the ones that must still run.
        step = _policy_step(run_when=WHEN_ON_FAILURE)
        self.assertTrue(should_run_step(step, failed=True, stopping=True))

    def test_short_rows_behave_like_always(self):
        short = (1, 1, "s", "/s.py", "", "", None, TRIGGER_AFTER)
        self.assertTrue(should_run_step(short, failed=False, stopping=False))
        self.assertFalse(should_run_step(short, failed=True, stopping=True))


class TestPolicyMarks(unittest.TestCase):
    """Only deviations are marked, so ordinary pipelines look untouched."""

    def test_all_defaults_mark_nothing(self):
        self.assertEqual(_policy_marks(_policy_step()), "")

    def test_short_row_marks_nothing(self):
        self.assertEqual(_policy_marks((1, 1, "s", "/s.py", "", "", None, "after")), "")

    def test_continue(self):
        self.assertIn("keeps going", _policy_marks(_policy_step(on_failure=FAIL_CONTINUE)))

    def test_retries(self):
        self.assertIn("3 retries", _policy_marks(_policy_step(retries=3)))
        self.assertIn("1 retry", _policy_marks(_policy_step(retries=1)))

    def test_conditions(self):
        self.assertIn("only if nothing has failed", _policy_marks(_policy_step(run_when=WHEN_ON_SUCCESS)))
        self.assertIn("only if something has failed", _policy_marks(_policy_step(run_when=WHEN_ON_FAILURE)))


class TestStepPolicyStorage(unittest.TestCase):

    def setUp(self):
        self.db = _make_db()
        self.sid = self.db.add("s", "/s.py", "", "", "G")
        self.pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(self.pid, self.sid)
        self.step_id = self.db.list_pipeline_steps(self.pid)[0][0]

    def _row(self):
        return self.db.list_pipeline_steps(self.pid)[0]

    def test_defaults_reproduce_the_old_behaviour(self):
        row = self._row()
        self.assertEqual((row[10], row[11], row[12]),
                         (FAIL_STOP, 0, WHEN_ALWAYS))

    def test_set_and_read_back(self):
        self.db.set_step_policy(self.step_id, on_failure=FAIL_CONTINUE,
                                retries=2, run_when=WHEN_ON_FAILURE)
        row = self._row()
        self.assertEqual((row[10], row[11], row[12]),
                         (FAIL_CONTINUE, 2, WHEN_ON_FAILURE))

    def test_none_leaves_a_field_untouched(self):
        self.db.set_step_policy(self.step_id, retries=4)
        self.db.set_step_policy(self.step_id, on_failure=FAIL_CONTINUE)
        row = self._row()
        self.assertEqual(row[11], 4, "retries was clobbered")
        self.assertEqual(row[10], FAIL_CONTINUE)

    def test_unknown_values_are_clamped(self):
        # These columns are NOT NULL and drive branching; a stray value would
        # make a step neither one thing nor the other at runtime.
        self.db.set_step_policy(self.step_id, on_failure="maybe",
                                retries=-3, run_when="whenever")
        row = self._row()
        self.assertEqual((row[10], row[11], row[12]),
                         (FAIL_STOP, 0, WHEN_ALWAYS))

    def test_no_arguments_is_a_noop(self):
        self.db.set_step_policy(self.step_id)
        self.assertEqual(self._row()[10], FAIL_STOP)

    def test_clone_pipeline_carries_the_policy(self):
        self.db.set_step_policy(self.step_id, on_failure=FAIL_CONTINUE,
                                retries=2, run_when=WHEN_ON_FAILURE)
        new_id = self.db.clone_pipeline(self.pid)
        row = self.db.list_pipeline_steps(new_id)[0]
        self.assertEqual((row[10], row[11], row[12]),
                         (FAIL_CONTINUE, 2, WHEN_ON_FAILURE))

    def test_clone_group_carries_the_policy(self):
        self.db.create_group("G")
        self.db.set_step_policy(self.step_id, on_failure=FAIL_CONTINUE, retries=1)
        self.db.clone_group("G", "G2")
        new_pid = self.db.list_pipelines("G2")[0][0]
        row = self.db.list_pipeline_steps(new_pid)[0]
        self.assertEqual((row[10], row[11]), (FAIL_CONTINUE, 1))

    def test_export_import_round_trip(self):
        self.db.set_step_policy(self.step_id, on_failure=FAIL_CONTINUE,
                                retries=2, run_when=WHEN_ON_FAILURE)
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        self.db.export_to_file(path)
        other = _make_db()
        other.import_from_file(path)
        pid = other.list_pipelines("G")[0][0]
        row = other.list_pipeline_steps(pid)[0]
        self.assertEqual((row[10], row[11], row[12]),
                         (FAIL_CONTINUE, 2, WHEN_ON_FAILURE))

    def test_import_clamps_hostile_values(self):
        with tempfile.NamedTemporaryFile(suffix=".json", mode="w",
                                         delete=False, encoding="utf-8") as f:
            json.dump({
                "version": 6,
                "groups": [{"name": "G", "sort_order": 0, "base_dir": ""}],
                "scripts": [{"name": "a", "path": "/a.py", "params": "",
                             "interpreter": "", "order_index": 0,
                             "group_name": "G", "presets": []}],
                "pipelines": [{"name": "P2", "group_name": "G", "sort_order": 0,
                               "steps": [{"script_path": "/a.py",
                                          "on_failure": "sometimes",
                                          "retries": "many",
                                          "run_when": "whenever"}]}],
            }, f)
            path = f.name
        other = _make_db()
        other.import_from_file(path)
        pid = [p[0] for p in other.list_pipelines("G") if p[1] == "P2"][0]
        row = other.list_pipeline_steps(pid)[0]
        self.assertEqual((row[10], row[11], row[12]),
                         (FAIL_STOP, 0, WHEN_ALWAYS))


class TestPipelineFailurePolicy(unittest.TestCase):
    """End-to-end through the real controller, with scripted step outcomes.

    The default case must stay byte-identical to the behaviour before any of
    this existed: a failure stops the run and later steps never start.
    """

    def setUp(self):
        self.outcomes: dict = {}
        self.launched: list = []
        self.notified: list = []
        self.reg = JobRegistry()
        self.q = _queue.Queue()
        self.ctl = JobController(
            self.reg, self.q, _make_db(),
            on_output=lambda *a: None, on_status=lambda *a: None,
            on_notify=lambda t, b: self.notified.append(t),
            on_started=lambda *a: None, on_finish=lambda *a: None,
            on_rename=lambda *a: None, launch=self._launch,
        )

    def _launch(self, job, spec, name, sid, token=None):
        self.launched.append(name)
        seq = self.outcomes.get(name, ["ok"])
        status = seq.pop(0) if len(seq) > 1 else (seq[0] if seq else "ok")
        self.q.put(("done_tag", job.job_id, sid, status, "ok", "", token))

    def _run(self, steps, outcomes=None):
        self.outcomes = {k: list(v) for k, v in (outcomes or {}).items()}
        job = Job(1, "pipeline", None, 1, "p", "job:1", "g", pipeline_name="P",
                  pipeline_queue=list(steps), pipeline_total=len(steps))
        self.reg.add(job)
        self.ctl.run_next_pipeline_step(job)
        for _ in range(200):
            if self.q.empty():
                break
            self.ctl.pump()
        return job

    @property
    def verdict(self):
        if not self.notified:
            return "unfinished"
        return "ok" if "passed" in self.notified[-1] else "error"

    # ---- the default must not have changed ----

    def test_default_failure_stops_the_run(self):
        self._run([_policy_step("a"), _policy_step("b"), _policy_step("c")],
                  {"b": ["error"]})
        self.assertEqual(self.launched, ["a", "b"])
        self.assertEqual(self.verdict, "error")

    def test_default_clean_run_passes(self):
        self._run([_policy_step("a"), _policy_step("b")])
        self.assertEqual(self.launched, ["a", "b"])
        self.assertEqual(self.verdict, "ok")

    # ---- continue ----

    def test_continue_lets_the_run_carry_on(self):
        self._run([_policy_step("a"),
                   _policy_step("b", on_failure=FAIL_CONTINUE),
                   _policy_step("c")], {"b": ["error"]})
        self.assertEqual(self.launched, ["a", "b", "c"])

    def test_a_tolerated_failure_does_not_fail_the_run(self):
        self._run([_policy_step("a", on_failure=FAIL_CONTINUE)], {"a": ["error"]})
        self.assertEqual(self.verdict, "ok")

    # ---- retries ----

    def test_retry_until_success(self):
        self._run([_policy_step("a", retries=2)], {"a": ["error", "error", "ok"]})
        self.assertEqual(self.launched, ["a", "a", "a"])
        self.assertEqual(self.verdict, "ok")

    def test_retries_are_bounded(self):
        self._run([_policy_step("a", retries=1)], {"a": ["error"]})
        self.assertEqual(self.launched, ["a", "a"])
        self.assertEqual(self.verdict, "error")

    def test_no_retry_on_success(self):
        self._run([_policy_step("a", retries=3)])
        self.assertEqual(self.launched, ["a"])

    def test_retry_then_continue(self):
        # Retries exhaust first, then the failure policy decides.
        self._run([_policy_step("a", retries=1, on_failure=FAIL_CONTINUE),
                   _policy_step("b")], {"a": ["error"]})
        self.assertEqual(self.launched, ["a", "a", "b"])
        self.assertEqual(self.verdict, "ok")

    # ---- run_when ----

    def test_on_failure_step_runs_after_a_failure(self):
        self._run([_policy_step("a"), _policy_step("b"),
                   _policy_step("cleanup", run_when=WHEN_ON_FAILURE)],
                  {"b": ["error"]})
        self.assertEqual(self.launched, ["a", "b", "cleanup"])

    def test_the_run_still_fails_after_a_successful_cleanup(self):
        # A cleanup step succeeding must not turn the pipeline green.
        self._run([_policy_step("a"),
                   _policy_step("cleanup", run_when=WHEN_ON_FAILURE)],
                  {"a": ["error"]})
        self.assertEqual(self.verdict, "error")

    def test_on_failure_step_is_skipped_on_a_clean_run(self):
        self._run([_policy_step("a"),
                   _policy_step("cleanup", run_when=WHEN_ON_FAILURE)])
        self.assertEqual(self.launched, ["a"])
        self.assertEqual(self.verdict, "ok")

    def test_on_success_step_is_skipped_after_a_tolerated_failure(self):
        self._run([_policy_step("a", on_failure=FAIL_CONTINUE),
                   _policy_step("b", run_when=WHEN_ON_SUCCESS)],
                  {"a": ["error"]})
        self.assertEqual(self.launched, ["a"])

    # ---- failure patterns ----

    def _launch_with_patterns(self, job, spec, name, sid, token=None):
        from ryos.failurepatterns import Hit
        self.launched.append(name)
        seq = self.outcomes.get(name, ["ok"])
        outcome = seq.pop(0) if len(seq) > 1 else (seq[0] if seq else "ok")
        if outcome == "pattern":
            attempt = self.launched.count(name)
            job.rule_hits[token] = Hit("FAILED", True, f"{name} FAILED {attempt}", attempt)
        status = "ok" if outcome == "ok" else "error"
        self.q.put(("done_tag", job.job_id, sid, status, "ok", "", token))

    def test_a_pattern_failure_stops_by_policy(self):
        self.ctl._launch = self._launch_with_patterns
        self._run([_policy_step("a"), _policy_step("b"), _policy_step("c")],
                  {"b": ["pattern"]})
        self.assertEqual(self.launched, ["a", "b"])
        self.assertEqual(self.verdict, "error")

    def test_a_pattern_failure_continues_when_told(self):
        self.ctl._launch = self._launch_with_patterns
        job = self._run([_policy_step("a", on_failure=FAIL_CONTINUE), _policy_step("b")],
                        {"a": ["pattern"]})
        self.assertEqual(self.launched, ["a", "b"])
        self.assertEqual(self.verdict, "ok")
        self.assertIsNone(job.failed_by)

    def test_each_retry_attempt_records_its_own_match(self):
        self.ctl._launch = self._launch_with_patterns
        self._run([_policy_step("a", retries=2)], {"a": ["pattern", "error", "pattern"]})
        self.assertEqual(self.launched, ["a", "a", "a"])
        db = self.ctl._db
        steps = sorted((r for r in db.list_runs(pipeline_id=1, limit=100) if r[3] == RUN_STEP),
                       key=lambda r: r[0])
        reasons = db.run_failures([r[0] for r in steps])
        self.assertEqual([reasons.get(r[0], {}).get("line") for r in steps],
                         ["a FAILED 1", None, "a FAILED 3"])

    def test_job_failed_by_names_the_failing_step(self):
        self.ctl._launch = self._launch_with_patterns
        job = self._run([_policy_step("a"), _policy_step("b")], {"b": ["pattern"]})
        self.assertEqual(job.failed_by, {"rule": "FAILED", "common": True,
                                         "line": "b FAILED 1", "line_no": 1, "step": 2})
        summary = [r for r in self.ctl._db.list_runs(pipeline_id=1) if r[3] == RUN_PIPELINE]
        self.assertEqual(self.ctl._db.run_failures([summary[0][0]]), {})

    def test_a_later_attempt_failing_by_exit_code_clears_the_match(self):
        self.ctl._launch = self._launch_with_patterns
        job = self._run([_policy_step("a", retries=1)], {"a": ["pattern", "error"]})
        self.assertEqual(self.verdict, "error")
        self.assertIsNone(job.failed_by)

    def test_a_queue_of_only_skippable_steps_still_finishes(self):
        # Regression: skipping emptied the queue without anything reaching a
        # terminal state, so the job sat in Running forever.
        self._run([_policy_step("a"),
                   _policy_step("b", run_when=WHEN_ON_FAILURE)])
        self.assertNotEqual(self.verdict, "unfinished")

    # ---- concurrent groups ----

    def test_a_tolerated_member_failure_does_not_poison_the_group(self):
        self._run([_policy_step("a"),
                   _policy_step("b", mode=TRIGGER_WITH, on_failure=FAIL_CONTINUE),
                   _policy_step("c")], {"b": ["error"]})
        self.assertEqual(self.launched, ["a", "b", "c"])
        self.assertEqual(self.verdict, "ok")

    def test_a_stop_member_failure_fails_the_group(self):
        self._run([_policy_step("a"), _policy_step("b", mode=TRIGGER_WITH),
                   _policy_step("c")], {"b": ["error"]})
        self.assertEqual(self.launched, ["a", "b"])
        self.assertEqual(self.verdict, "error")

    def test_retry_relaunches_only_the_failing_member(self):
        # Retrying the group would re-run siblings that already succeeded.
        self._run([_policy_step("a"),
                   _policy_step("b", mode=TRIGGER_WITH, retries=1)],
                  {"b": ["error", "ok"]})
        self.assertEqual(self.launched, ["a", "b", "b"])
        self.assertEqual(self.verdict, "ok")


# ---------------------------------------------------------------------------
# Output-panel find (ryos.search)
# ---------------------------------------------------------------------------
from ryos.search import find_spans, step_match  # noqa: E402


class TestFindSpans(unittest.TestCase):
    """Offsets, not line/column: Tk takes '1.0 + N chars' directly."""

    def test_single_match(self):
        self.assertEqual(find_spans("hello world", "world"), [(6, 11)])

    def test_several_matches(self):
        self.assertEqual(find_spans("ab ab ab", "ab"), [(0, 2), (3, 5), (6, 8)])

    def test_case_insensitive(self):
        self.assertEqual(find_spans("Hello HELLO hello", "hello"),
                         [(0, 5), (6, 11), (12, 17)])

    def test_matches_do_not_overlap(self):
        # "aa" in "aaaa" is two matches, not three.
        self.assertEqual(find_spans("aaaa", "aa"), [(0, 2), (2, 4)])

    def test_blank_needle_matches_nothing(self):
        # Highlighting every character the moment the box is focused would be
        # useless and slow.
        self.assertEqual(find_spans("anything", ""), [])

    def test_empty_haystack(self):
        self.assertEqual(find_spans("", "x"), [])

    def test_no_match(self):
        self.assertEqual(find_spans("abc", "zzz"), [])

    def test_needle_longer_than_haystack(self):
        self.assertEqual(find_spans("ab", "abcdef"), [])

    def test_spans_are_usable_slices(self):
        hay = "the ERROR was an ERROR"
        for start, end in find_spans(hay, "error"):
            with self.subTest(start=start):
                self.assertEqual(hay[start:end].lower(), "error")

    def test_newlines_are_just_characters(self):
        # The offsets index the raw buffer, newlines included.
        self.assertEqual(find_spans("a\nb\nab", "ab"), [(4, 6)])


class TestStepMatch(unittest.TestCase):

    def test_no_matches(self):
        self.assertIsNone(step_match(0, None))
        self.assertIsNone(step_match(0, 3))

    def test_first_step_forward_lands_on_the_first(self):
        self.assertEqual(step_match(3, None, True), 0)

    def test_first_step_backward_lands_on_the_last(self):
        self.assertEqual(step_match(3, None, False), 2)

    def test_forward_advances(self):
        self.assertEqual([step_match(3, c, True) for c in (0, 1)], [1, 2])

    def test_forward_wraps(self):
        self.assertEqual(step_match(3, 2, True), 0)

    def test_backward_wraps(self):
        self.assertEqual(step_match(3, 0, False), 2)

    def test_single_match_stays_put(self):
        self.assertEqual(step_match(1, 0, True), 0)
        self.assertEqual(step_match(1, 0, False), 0)

    def test_round_trip_returns_to_the_start(self):
        idx = None
        for _ in range(4):
            idx = step_match(4, idx, True)
        self.assertEqual(idx, 3)
        self.assertEqual(step_match(4, idx, True), 0)


# ---------------------------------------------------------------------------
# Bulk-run capacity (ryos.jobs.split_by_capacity)
# ---------------------------------------------------------------------------
from ryos.jobs import split_by_capacity  # noqa: E402


class TestSplitByCapacity(unittest.TestCase):
    """Resolved once, up front, so the caller refuses the remainder with a
    single message instead of one rejection box per script."""

    def test_everything_fits(self):
        self.assertEqual(split_by_capacity(5, 0, 10), (5, 0))

    def test_partial_fit(self):
        self.assertEqual(split_by_capacity(5, 8, 10), (2, 3))

    def test_exactly_full(self):
        self.assertEqual(split_by_capacity(5, 10, 10), (0, 5))

    def test_fills_the_last_slot(self):
        self.assertEqual(split_by_capacity(1, 9, 10), (1, 0))

    def test_zero_cap_means_unlimited(self):
        # The setting uses <= 0 for "no limit".
        self.assertEqual(split_by_capacity(5, 99, 0), (5, 0))

    def test_negative_cap_means_unlimited(self):
        self.assertEqual(split_by_capacity(4, 99, -1), (4, 0))

    def test_nothing_requested(self):
        self.assertEqual(split_by_capacity(0, 3, 10), (0, 0))

    def test_registry_over_the_cap(self):
        # Shouldn't happen, but must not yield negative capacity.
        self.assertEqual(split_by_capacity(3, 20, 10), (0, 3))

    def test_negative_inputs_are_clamped(self):
        self.assertEqual(split_by_capacity(-2, 0, 10), (0, 0))
        self.assertEqual(split_by_capacity(3, -5, 10), (3, 0))

    def test_the_two_halves_always_account_for_everything(self):
        for requested in range(0, 8):
            for running in range(0, 8):
                for cap in (0, 1, 5, 10):
                    with self.subTest(requested=requested, running=running, cap=cap):
                        can, skipped = split_by_capacity(requested, running, cap)
                        self.assertEqual(can + skipped, requested)
                        self.assertGreaterEqual(can, 0)
                        self.assertGreaterEqual(skipped, 0)

    def test_never_exceeds_the_cap(self):
        for running in range(0, 12):
            with self.subTest(running=running):
                can, _ = split_by_capacity(20, running, 10)
                self.assertLessEqual(running + can, max(running, 10))


# ---------------------------------------------------------------------------
# Launcher steps (issue #5)
# ---------------------------------------------------------------------------

class TestLauncherStepRelease(unittest.TestCase):
    """A launcher step is settled without waiting for its process to exit.

    The ordering is the delicate part: the step must be settled through the
    normal completion path *first*, and only then marked released -- marking it
    first would make handle_step_done ignore the very call releasing it, which
    is exactly the bug the first attempt shipped.
    """

    def setUp(self):
        self.db = _make_db()
        self.launched = []
        self.finished = []
        self.reg = JobRegistry()
        self.q = _queue.Queue()
        self.ctl = JobController(
            self.reg, self.q, self.db,
            on_output=lambda *a: None, on_status=lambda *a: None,
            on_notify=lambda *a: None, on_started=lambda *a: None,
            on_finish=lambda j: self.finished.append(j),
            on_rename=lambda *a: None,
            launch=lambda job, spec, name, sid, tok=None:
                self.launched.append((name, tok)),
        )

    def _job(self, steps):
        job = Job(1, "pipeline", None, 1, "p", "job:1", "g", pipeline_name="P",
                  pipeline_queue=list(steps), pipeline_total=len(steps))
        self.reg.add(job)
        return job

    def _step(self, sid, name):
        return (sid, sid, name, __file__, "", "", None, TRIGGER_AFTER,
                None, "", FAIL_STOP, 0, WHEN_ALWAYS, 0)

    def test_release_advances_to_the_next_step(self):
        job = self._job([self._step(1, "launcher"), self._step(2, "next")])
        self.ctl.run_next_pipeline_step(job)
        self.assertEqual([n for n, _ in self.launched], ["launcher"])
        released = self.ctl.release_launcher_step(job, 1, 1)
        self.assertTrue(released)
        self.assertEqual([n for n, _ in self.launched], ["launcher", "next"])

    def test_release_settles_before_marking(self):
        # If the token were marked released first, handle_step_done would
        # ignore it and the pipeline would never move.
        job = self._job([self._step(1, "launcher"), self._step(2, "next")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.release_launcher_step(job, 1, 1)
        self.assertIn(1, job.released_steps)
        self.assertNotIn(1, job.group_pending)

    def test_the_real_completion_is_ignored_afterwards(self):
        job = self._job([self._step(1, "launcher"), self._step(2, "next")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.release_launcher_step(job, 1, 1)
        before = list(self.launched)
        # The launcher finally exits, long after it was released.
        self.ctl.handle_step_done(job, 1, "error", token=1)
        self.assertEqual(self.launched, before,
                         "a late launcher completion disturbed the run")
        self.assertFalse(job.pipeline_stopping,
                         "a late launcher failure failed the pipeline")

    def test_a_late_completion_cannot_consume_another_pending_step(self):
        # Without the released_steps guard this hits the untagged fallback,
        # which pops an unrelated pending token -- corrupting a later group.
        job = self._job([self._step(1, "launcher"), self._step(2, "next")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.release_launcher_step(job, 1, 1)
        pending_now = set(job.group_pending)
        self.ctl.handle_step_done(job, 1, "ok", token=1)
        self.assertEqual(job.group_pending, pending_now,
                         "a late completion consumed the running step")

    def test_release_records_history_for_the_step(self):
        job = self._job([self._step(7, "launcher")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.release_launcher_step(job, 1, 7)
        steps = [r for r in self.db.list_runs(pipeline_id=1) if r[3] == RUN_STEP]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0][7], "ok")

    def test_release_is_a_noop_once_the_step_finished(self):
        job = self._job([self._step(1, "launcher"), self._step(2, "next")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.handle_step_done(job, 1, "ok", token=1)     # exited on its own
        launched_after = list(self.launched)
        self.assertFalse(self.ctl.release_launcher_step(job, 1, 1))
        self.assertEqual(self.launched, launched_after)

    def test_release_is_a_noop_on_a_stopped_run(self):
        job = self._job([self._step(1, "launcher"), self._step(2, "next")])
        self.ctl.run_next_pipeline_step(job)
        job.stopped = True
        self.assertFalse(self.ctl.release_launcher_step(job, 1, 1))

    def test_release_completes_a_one_step_pipeline(self):
        job = self._job([self._step(1, "launcher")])
        self.ctl.run_next_pipeline_step(job)
        self.ctl.release_launcher_step(job, 1, 1)
        self.assertEqual(len(self.finished), 1,
                         "releasing the only step did not finish the pipeline")

    def test_detached_flag_reaches_the_step_row(self):
        db = _make_db()
        db.create_group("G")
        sid = db.add("launcher", "/l.py", "", "", "G", detached=1)
        plain = db.add("plain", "/p.py", "", "", "G")
        pid = db.create_pipeline("P", "G")
        db.add_pipeline_step(pid, sid)
        db.add_pipeline_step(pid, plain)
        rows = db.list_pipeline_steps(pid)
        self.assertEqual(rows[0][13], 1)
        self.assertEqual(rows[1][13], 0)


# ---------------------------------------------------------------------------
# Documentation drift
# ---------------------------------------------------------------------------

class TestDocsMatchTheCode(unittest.TestCase):
    """The reference docs drifted three months behind the code once already.

    By the time anyone noticed, API_REFERENCE documented list_pipeline_steps as
    a 7-tuple that had been 14 fields for months, and 23 of 61 public ScriptDB
    methods were missing entirely. Stale prose is cheap to tolerate and
    expensive to trust, so the parts that can be checked mechanically are
    checked here, on every push.

    These assertions are deliberately shallow -- they check that names exist
    and that specific known-wrong claims are gone. They cannot tell whether a
    description is *good*, only whether it is about something real.
    """

    ROOT = Path(__file__).resolve().parents[1]

    def _read(self, *parts):
        return (self.ROOT.joinpath(*parts)).read_text(encoding="utf-8")

    def test_every_public_scriptdb_method_is_documented(self):
        import inspect
        api = self._read("docs", "API_REFERENCE.md")
        section = api[api.index("## `ryos.db`"):api.index("## `ryos.interpreter`")]
        documented = {n for n in re.findall(r"`([a-z_][a-z0-9_]*)\(", section)
                      if not n.startswith("_")}
        actual = {n for n, _ in inspect.getmembers(ScriptDB, inspect.isfunction)
                  if not n.startswith("_")}
        missing = sorted(actual - documented)
        self.assertEqual(missing, [],
                         f"undocumented ScriptDB methods: {missing}")

    def test_the_reference_documents_no_phantom_methods(self):
        import inspect
        api = self._read("docs", "API_REFERENCE.md")
        section = api[api.index("## `ryos.db`"):api.index("## `ryos.interpreter`")]
        documented = {n for n in re.findall(r"`([a-z_][a-z0-9_]*)\(", section)
                      if not n.startswith("_")}
        actual = {n for n, _ in inspect.getmembers(ScriptDB, inspect.isfunction)
                  if not n.startswith("_")}
        phantom = sorted(documented - actual - {"max", "int"})
        self.assertEqual(phantom, [],
                         f"documented but nonexistent: {phantom}")

    def test_row_shapes_in_the_docs_match_the_queries(self):
        # The exact failure that shipped twice: a widened row, documented at
        # its old width.
        api = self._read("docs", "API_REFERENCE.md")
        db = _make_db()
        db.create_group("G")
        sid = db.add("s", "/s.py", "", "", "G")
        pid = db.create_pipeline("P", "G")
        db.add_pipeline_step(pid, sid)
        for claim in (f"list of **{len(db.list_pipeline_steps(pid)[0])}-tuples**",
                      f"{len(db.get(sid))}-tuple or `None`",
                      f"list of {len(db.list_all()[0])}-tuples"):
            # Assert on a short message: dumping the whole document here makes
            # the real failure unreadable.
            self.assertTrue(claim in api,
                            f"API_REFERENCE does not say {claim!r} -- a row "
                            f"was widened without updating the docs")

    def test_architecture_names_every_core_module(self):
        arch = self._read("docs", "ARCHITECTURE.md")
        core = [f.stem for f in (self.ROOT / "ryos").glob("*.py")
                if not f.stem.startswith("_")]
        unmentioned = sorted(m for m in core if m not in arch)
        self.assertEqual(unmentioned, [],
                         f"ARCHITECTURE.md never mentions: {unmentioned}")

    def test_claude_md_describes_process_termination_correctly(self):
        # Handles moved to Job.processes when concurrent steps landed; the old
        # claim sent readers to a field that is empty for any pipeline.
        claude = self._read("CLAUDE.md")
        self.assertIn("Job.processes", claude)
        self.assertNotIn("stored in `self.current_process`; `Stop` button", claude)


# ---------------------------------------------------------------------------
# Cloning carries everything that defines an item
# ---------------------------------------------------------------------------

class TestCloneCarriesEverything(unittest.TestCase):
    """Clone used to copy the obvious fields and silently drop the rest.

    Each of these is a field that was lost. The worst two were not cosmetic:
    a cloned launcher lost `detached` and went back to blocking its pipeline
    (the behaviour issue #5 removed), and a cloned pipeline lost its per-step
    params_override, so the copy looked correct in the editor and ran with the
    wrong arguments.

    The rule these pin down: a clone differs from its source in name, id and
    group only. Run history is the one deliberate exception -- the copy has
    not run yet.
    """

    def setUp(self):
        self.db = _make_db()
        self.db.create_group("G")
        self.sid = self.db.add("launcher", "/l.py", "", "", "G", detached=1)
        self.db.set_script_color(self.sid, "red")
        self.db.set_favorite_script(self.sid, True)
        self.pid = self.db.create_pipeline("P", "G")
        self.db.set_pipeline_color(self.pid, "blue")
        self.db.set_favorite_pipeline(self.pid, True)
        self.step = self.db.add_pipeline_step(self.pid, self.sid)
        self.db.update_pipeline_step_params(self.step, "--override-me")

    def _script_in(self, group):
        return [r for r in self.db.list_all() if r[8] == group][0]

    # -- clone_group ------------------------------------------------------
    def test_clone_group_keeps_a_launcher_a_launcher(self):
        self.db.clone_group("G", "G copy")
        clone = self._script_in("G copy")
        self.assertTrue(self.db.is_detached(clone[0]),
                        "cloned launcher lost `detached` and would block its "
                        "pipeline")

    def test_clone_group_carries_script_colour_and_favourite(self):
        self.db.clone_group("G", "G copy")
        clone = self._script_in("G copy")
        self.assertEqual(clone[10], 1)          # is_favorite
        self.assertEqual(clone[11], "red")      # label_color

    def test_clone_group_carries_pipeline_colour_and_favourite(self):
        self.db.clone_group("G", "G copy")
        _pid, _name, fav, color = self.db.list_pipelines("G copy")[0]
        self.assertEqual((fav, color), (1, "blue"))

    def test_clone_group_carries_step_param_overrides(self):
        self.db.clone_group("G", "G copy")
        new_pid = self.db.list_pipelines("G copy")[0][0]
        self.assertEqual(self.db.list_pipeline_steps(new_pid)[0][6],
                         "--override-me")

    def test_clone_group_leaves_run_history_behind(self):
        # The deliberate exception: the copy has not run.
        self.db.mark_run(self.sid)
        self.db.mark_run_status(self.sid, "error")
        self.db.clone_group("G", "G copy")
        clone = self._script_in("G copy")
        self.assertIsNone(clone[6], "clone inherited last_run_at")
        self.assertIsNone(clone[7], "clone inherited last_run_status")

    def test_failure_patterns(self):
        self.db.set_failure_rules(self.sid, ["z", "a"], True)
        self.db.clone_group("G", "G copy")
        clone = self._script_in("G copy")
        self.assertEqual(self.db.failure_rules(clone[0]), (["z", "a"], True))

    # -- clone_pipeline ---------------------------------------------------
    def test_clone_pipeline_carries_step_param_overrides(self):
        new_id = self.db.clone_pipeline(self.pid)
        self.assertEqual(self.db.list_pipeline_steps(new_id)[0][6],
                         "--override-me",
                         "the copy would run with the wrong arguments")

    def test_clone_pipeline_carries_colour_and_favourite(self):
        new_id = self.db.clone_pipeline(self.pid)
        row = [p for p in self.db.list_pipelines("G") if p[0] == new_id][0]
        self.assertEqual((row[2], row[3]), (1, "blue"))


class TestDesignSystemIsCurrent(unittest.TestCase):
    """The published design system's derived files must match the live code.

    design-system/build.py regenerates tokens.json and the app-icon assets from
    ryos.themes, ryos.interpreter and icon.ico. If a palette, a script-tag fill,
    a highlight seed or the icon changes without the design system being
    rebuilt, the two drift apart silently -- this is the tripwire.

    Fix a failure with:  python design-system/build.py
    """

    def setUp(self):
        self.root = Path(__file__).resolve().parents[1]
        if not (self.root / "design-system" / "build.py").exists():
            self.skipTest("design-system/ not present in this checkout")

    def test_generated_files_are_up_to_date(self):
        proc = subprocess.run(
            [sys.executable, str(self.root / "design-system" / "build.py"), "--check"],
            cwd=self.root, capture_output=True, text=True)
        self.assertEqual(
            proc.returncode, 0,
            "design-system/project is stale -- run: python design-system/build.py\n"
            + proc.stdout + proc.stderr)

    def test_every_palette_key_has_a_usage_note(self):
        """A new palette key must arrive with a note saying what it is for."""
        spec = importlib.util.spec_from_file_location(
            "_ds_build", self.root / "design-system" / "build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        documented = {k for k, _ in build.USAGE}
        for theme in build.palettes().values():
            self.assertEqual(
                set(theme) - documented, set(),
                "palette key(s) with no usage note in design-system/build.py")

    def test_components_have_guidelines_and_a_preview(self):
        """Every component card needs both halves; Cover needs only a preview."""
        comp = self.root / "design-system" / "project" / "components"
        for d in sorted(p for p in comp.iterdir() if p.is_dir()):
            preview = d / "preview.html"
            self.assertTrue(preview.exists(), f"{d.name} has no preview.html")
            first = preview.read_text(encoding="utf-8").splitlines()[0]
            self.assertTrue(
                first.startswith("<!-- @dsCard"),
                f"{d.name}/preview.html must open with a @dsCard marker")
            readme = (d / "README.md").exists()
            if d.name == "Cover":
                self.assertFalse(
                    readme, "Cover/ must stay bare or it becomes an ordinary card")
            else:
                self.assertTrue(readme, f"{d.name} has no README.md")
# ---------------------------------------------------------------------------
# Disabled controls must read as disabled (issue #7)
# ---------------------------------------------------------------------------

class TestDisabledState(unittest.TestCase):
    """A disabled button was indistinguishable from a working one.

    The palette had no disabled colours at all, so Tk fell back to a Windows
    system colour that has no relationship to the theme. These pin the derived
    state instead: dimmer than enabled on every theme, still legible, and never
    a wholesale colour change that would read as a different control.
    """

    def _all_seeds(self):
        seeds = dict(SEEDS)
        for pid, _label, seed in load_presets():
            seeds[pid] = seed
        for fp in sorted((Path(__file__).resolve().parents[1]
                          / "theme-gallery").glob("*.json")):
            data = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(data.get("seed"), dict):
                seeds.setdefault(fp.stem, data["seed"])
        return seeds

    def test_the_palette_carries_disabled_colours(self):
        for name in ("light", "dark"):
            pal = build_palette(SEEDS[name])
            self.assertIn("btn_disabled_bg", pal)
            self.assertIn("btn_disabled_fg", pal)
            self.assertTrue(is_hex_color(pal["btn_disabled_bg"]))
            self.assertTrue(is_hex_color(pal["btn_disabled_fg"]))

    def test_disabled_label_is_dimmer_than_enabled_on_every_theme(self):
        for name, seed in self._all_seeds().items():
            with self.subTest(theme=name):
                pal = build_palette(seed)
                enabled = contrast_ratio(pal["btn_neutral_fg"],
                                         pal["btn_neutral_bg"])
                dis_bg, dis_fg = disabled_pair(pal["btn_neutral_bg"],
                                               pal["btn_neutral_fg"],
                                               pal["card_bg"])
                dimmed = contrast_ratio(dis_fg, dis_bg)
                self.assertLess(dimmed, enabled,
                                f"{name}: disabled label is not dimmer")

    def test_disabled_label_stays_legible(self):
        # WCAG exempts disabled controls from 4.5, but invisible is not a
        # state -- the user still has to see which control is off.
        for name, seed in self._all_seeds().items():
            for style in ("btn_neutral", "btn_dark"):
                with self.subTest(theme=name, style=style):
                    pal = build_palette(seed)
                    bg = pal[f"{style}_bg"]
                    fg = pal["btn_neutral_fg" if style == "btn_neutral"
                             else "btn_fg"]
                    dis_bg, dis_fg = disabled_pair(bg, fg, pal["card_bg"])
                    r = contrast_ratio(dis_fg, dis_bg)
                    self.assertGreaterEqual(r, 1.8, f"{name}/{style}: {r:.2f}")
                    self.assertLessEqual(r, 3.8, f"{name}/{style}: {r:.2f}")

    def test_disabled_slab_is_derived_from_the_button_not_a_global(self):
        # One global disabled colour turned a dark button near-white on a
        # light theme -- a change so large it read as a different control.
        pal = build_palette(SEEDS["light"])
        dark_bg, _ = disabled_pair(pal["btn_dark_bg"], pal["btn_fg"],
                                   pal["card_bg"])
        neutral_bg, _ = disabled_pair(pal["btn_neutral_bg"],
                                      pal["btn_neutral_fg"], pal["card_bg"])
        self.assertNotEqual(dark_bg, neutral_bg,
                            "every button disables to the same colour")
        # the dark button must stay recognisably dark
        self.assertLess(contrast_ratio(dark_bg, pal["card_bg"]),
                        contrast_ratio(pal["btn_dark_bg"], pal["card_bg"]),
                        "disabling made the dark button louder, not quieter")
        self.assertGreater(contrast_ratio(dark_bg, pal["card_bg"]), 1.5,
                           "the disabled dark button washed out to the card")

    def test_disabled_slab_always_differs_from_enabled(self):
        for name, seed in self._all_seeds().items():
            with self.subTest(theme=name):
                pal = build_palette(seed)
                dis_bg, _ = disabled_pair(pal["btn_dark_bg"], pal["btn_fg"],
                                          pal["card_bg"])
                self.assertNotEqual(dis_bg.lower(), pal["btn_dark_bg"].lower())


# ---------------------------------------------------------------------------
# The run/ok/error ink family (issue: white text on the green run button
# measured 2.10:1 -- shading a fill toward itself can't fix a colour that has
# nowhere to run from, so the ink is chosen between two fixed poles instead)
# ---------------------------------------------------------------------------

from ryos import cardstyle  # noqa: E402


def _all_theme_seeds():
    """{name: seed} for every shipped theme -- built-ins, bundled presets and
    the theme gallery -- the same merge TestDisabledState uses."""
    seeds = dict(SEEDS)
    for pid, _label, seed in load_presets():
        seeds[pid] = seed
    for fp in sorted((Path(__file__).resolve().parents[1]
                      / "theme-gallery").glob("*.json")):
        data = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(data.get("seed"), dict):
            seeds.setdefault(fp.stem, data["seed"])
    return seeds


class TestRunFillInk(unittest.TestCase):
    """btn_run_fg/ok_fg/error_fg clear 4.5:1 on their fill(s) for every
    shipped theme, and a fill a user pins gets ink chosen from that fill.

    Note the scope: ink_on guarantees 4.5:1 for a SINGLE fill, not for the
    two-fill (idle + hover) case -- roughly 10% of arbitrary pins land
    between 4.08 and 4.5 there. These assertions cover the shipped themes,
    which all sit at 5.4-10.0:1, plus two hand-picked pins that exercise the
    pole flip. They are not a proof that every possible pin clears AA.
    """

    def test_run_fill_ink_clears_aa_on_every_shipped_theme(self):
        for name, seed in _all_theme_seeds().items():
            with self.subTest(theme=name):
                pal = build_palette(seed)
                self.assertGreaterEqual(
                    contrast_ratio(pal["btn_run_fg"], pal["btn_run_bg"]), 4.5,
                    f"{name}: btn_run_fg on btn_run_bg")
                self.assertGreaterEqual(
                    contrast_ratio(pal["btn_run_fg"], pal["btn_run_hover"]), 4.5,
                    f"{name}: btn_run_fg on btn_run_hover")
                self.assertGreaterEqual(
                    contrast_ratio(pal["ok_fg"], pal["ok"]), 4.5,
                    f"{name}: ok_fg on ok")
                self.assertGreaterEqual(
                    contrast_ratio(pal["error_fg"], pal["error"]), 4.5,
                    f"{name}: error_fg on error")
                # build_palette must actually be wired to ink_on, not a copy
                # of what ink_on happened to return when this test was written.
                self.assertEqual(
                    pal["btn_run_fg"],
                    ink_on(pal["btn_run_bg"], pal["btn_run_hover"]))
                self.assertEqual(pal["ok_fg"], ink_on(pal["ok"]))
                self.assertEqual(pal["error_fg"], ink_on(pal["error"]))

    def _pinned_ink(self, run_fill: str) -> tuple[str, dict]:
        seed = dict(SEEDS["light"])
        seed["btn_run_bg"] = run_fill
        pal = build_palette(seed)
        return pal["btn_run_fg"], pal

    def test_pinned_dark_run_colour_gets_legible_light_ink(self):
        ink, pal = self._pinned_ink("#10301c")
        self.assertGreaterEqual(contrast_ratio(ink, pal["btn_run_bg"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(ink, pal["btn_run_hover"]), 4.5)
        self.assertGreater(_rel_luminance(ink), _rel_luminance(pal["btn_run_bg"]),
                           "a dark user-pinned run colour must get LIGHTER ink")

    def test_pinned_light_run_colour_gets_legible_dark_ink(self):
        ink, pal = self._pinned_ink("#d6f5e3")
        self.assertGreaterEqual(contrast_ratio(ink, pal["btn_run_bg"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(ink, pal["btn_run_hover"]), 4.5)
        self.assertLess(_rel_luminance(ink), _rel_luminance(pal["btn_run_bg"]),
                        "a light user-pinned run colour must get DARKER ink")

    def test_dark_and_light_pinned_fills_get_different_ink(self):
        # A fix that pins one constant ink (e.g. always name_fg) would pass
        # the two tests above individually on some seeds and still be wrong.
        dark_ink, _ = self._pinned_ink("#10301c")
        light_ink, _ = self._pinned_ink("#d6f5e3")
        self.assertNotEqual(dark_ink.lower(), light_ink.lower())


class TestRunButtonInkIsWired(unittest.TestCase):
    """Palette-level correctness (TestRunFillInk) is not enough on its own --
    the Run button has to be drawn from the right keys. The Qt card paints
    cardstyle.run_button()'s fg on bg, and on hover ink_on(hover fill)."""

    def test_run_button_ink_clears_aa_for_every_theme_and_status(self):
        for name, seed in _all_theme_seeds().items():
            pal = build_palette(seed)
            for status in (None, "ok", "error"):
                with self.subTest(theme=name, status=status):
                    spec = cardstyle.run_button(status)
                    fg, bg = pal[spec.fg_key], pal[spec.bg_key]
                    self.assertGreaterEqual(
                        contrast_ratio(fg, bg), ON_FILL_MIN_RATIO,
                        f"{name}/{status}: run button fg={fg} on bg={bg}")
                    # The retry state hovers from a mid red to a near-black
                    # one; the hovered ink is chosen for that fill.
                    hover = pal[spec.hover_key]
                    ink = ink_on(pal[spec.hover_fg_key])
                    self.assertGreaterEqual(
                        contrast_ratio(ink, hover), ON_FILL_MIN_RATIO,
                        f"{name}/{status}: hovered ink={ink} on hover={hover}")

    def test_builtin_palettes_carry_legible_ink_verbatim(self):
        # BUILTIN_THEMES["light"|"dark"] come straight from REFERENCE, NOT
        # through build_palette, so the literals in _REFERENCE_FALLBACK and
        # the preset JSONs are not covered by the seed-driven tests above.
        for name in ("light", "dark"):
            pal = BUILTIN_THEMES[name]
            for ink, fill in (("btn_run_fg", "btn_run_bg"),
                              ("btn_run_fg", "btn_run_hover"),
                              ("ok_fg", "ok"), ("error_fg", "error")):
                with self.subTest(theme=name, pair=f"{ink}/{fill}"):
                    self.assertGreaterEqual(
                        contrast_ratio(pal[ink], pal[fill]), ON_FILL_MIN_RATIO,
                        f"{name}: {ink}={pal[ink]} on {fill}={pal[fill]}")
class TestMypyScopeIsCurrent(unittest.TestCase):
    """Every module is either type-checked or deliberately excluded.

    The scope list in pyproject silently fell behind: themes.py, tray.py and
    single_instance.py were all added to the project *after* the list was last
    reviewed, so 1,128 lines of UI-free core sat outside the type-check for a
    quarter without anyone deciding that. Nothing failed, because nothing was
    watching.

    This makes a new module a decision rather than an omission: add it to
    [tool.mypy] files, or name it here with a reason.
    """

    ROOT = Path(__file__).resolve().parents[1]

    # Excluded on purpose. Each entry is a claim someone has to justify.
    EXCLUDED = {
        "ryos/__init__.py": "two lines, just __version__",
        "ryos/__main__.py": "thin entry point",
        "ryos/startup.py": "Windows-only (winreg); fails --platform linux, "
                           "which is where the typecheck job runs",
        "ryos/qtui/widgets.py": "Qt module not typed yet; checked by "
                                "tests/qt_smoke.py instead",
        "ryos/qtui/cards.py": "Qt module not typed yet",
        "ryos/qtui/dialogs.py": "Qt module not typed yet",
        "ryos/qtui/pipeline.py": "Qt module not typed yet",
        "ryos/qtui/shell.py": "Qt module not typed yet",
        "ryos/qtui/jobs.py": "Qt module not typed yet",
        "ryos/qtui/running.py": "Qt module not typed yet",
        "ryos/qtui/detail.py": "Qt module not typed yet",
        "ryos/qtui/rail.py": "Qt module not typed yet",
        "ryos/qtui/activity.py": "Qt module not typed yet",
        "ryos/qtui/icons.py": "Qt module not typed yet",
        "ryos/qtui/smalldialogs.py": "Qt module not typed yet",
        "ryos/qtui/quickrun.py": "Qt module not typed yet",
        "ryos/qtui/dragdrop.py": "Qt module not typed yet",
        "ryos/qtui/menus.py": "Qt module not typed yet",
        "ryos/qtui/tray.py": "Qt module not typed yet",
        "ryos/qtui/placement.py": "Qt module not typed yet",
        "ryos/qtui/sections.py": "Qt module not typed yet",
        "ryos/qtui/theme_editor.py": "Qt module not typed yet",
        "ryos/qtui/appearance.py": "Qt module not typed yet",
        "ryos/qtui/main.py": "Qt module not typed yet",
    }

    def _scope(self):
        text = (self.ROOT / "pyproject.toml").read_text(encoding="utf-8")
        block = re.search(r"\[tool\.mypy\](.*?)(?=\n\[|\Z)", text, re.S)
        self.assertIsNotNone(block, "no [tool.mypy] section")
        files = re.search(r"^files\s*=\s*\[(.*?)\]", block.group(1), re.S | re.M)
        self.assertIsNotNone(files, "no files list under [tool.mypy]")
        return {e.replace("\\", "/") for e in re.findall(r'"([^"]+)"', files.group(1))}

    def _modules(self):
        out = set()
        for f in (self.ROOT / "ryos").rglob("*.py"):
            if "__pycache__" in f.parts:
                continue
            out.add(str(f.relative_to(self.ROOT)).replace("\\", "/"))
        return out

    def test_every_module_is_checked_or_excluded(self):
        unaccounted = sorted(self._modules() - self._scope() - set(self.EXCLUDED))
        self.assertEqual(
            unaccounted, [],
            "these modules are neither type-checked nor listed as excluded: "
            f"{unaccounted}. Add them to [tool.mypy] files in pyproject.toml "
            "(confirm with `uvx mypy --platform linux <file>` first), or add "
            "them to EXCLUDED here with the reason.")

    def test_the_scope_list_names_only_real_files(self):
        missing = sorted(f for f in self._scope()
                         if not (self.ROOT / f).exists())
        self.assertEqual(missing, [],
                         f"[tool.mypy] lists files that do not exist: {missing}")

    def test_nothing_is_both_checked_and_excluded(self):
        both = sorted(self._scope() & set(self.EXCLUDED))
        self.assertEqual(both, [],
                         f"listed in [tool.mypy] but also marked excluded: {both}")


class TestDragDropRules(unittest.TestCase):
    """The decisions a drag makes, now that they are out of RYOSApp.

    These were four nested branches inside _card_drag_release, reachable only
    through real Tk events -- which this environment cannot synthesise, so they
    had no direct coverage at all. Extracted for the Qt migration
    (docs/archive/qt-migration.md phase 1.1); the rules outlive the toolkit.
    """

    def test_a_click_is_not_a_drag(self):
        # No ghost means the press never passed the threshold. Reordering on a
        # plain click would shuffle the list every time someone runs a script.
        action = resolve_drop(dragged=False, target_group="B", card_group="A",
                              in_favorites=False, active_group="A",
                              insert_before=7)
        self.assertEqual(action.kind, NOTHING)

    def test_dropping_on_another_tab_moves_the_card(self):
        action = resolve_drop(dragged=True, target_group="B", card_group="A",
                              in_favorites=False, active_group="A",
                              insert_before=None)
        self.assertEqual((action.kind, action.group), (MOVE_TO_GROUP, "B"))

    def test_dropping_on_its_own_tab_does_nothing(self):
        # Not a redundant write -- a no-op, so the card does not jump.
        action = resolve_drop(dragged=True, target_group="A", card_group="A",
                              in_favorites=False, active_group="A",
                              insert_before=None)
        self.assertEqual(action.kind, NOTHING)

    def test_a_favorite_reorders_within_its_own_group(self):
        # Favorites span groups, so the reorder targets the card's group, not
        # whichever tab happens to be open.
        action = resolve_drop(dragged=True, target_group=None, card_group="A",
                              in_favorites=True, active_group="B",
                              insert_before=3)
        self.assertEqual((action.kind, action.group, action.before_id),
                         (REORDER, "A", 3))

    def test_a_favorite_reorders_even_in_the_all_view(self):
        action = resolve_drop(dragged=True, target_group=None, card_group="A",
                              in_favorites=True, active_group=None,
                              insert_before=None)
        self.assertEqual((action.kind, action.group), (REORDER, "A"))

    def test_a_normal_card_reorders_within_the_open_group(self):
        action = resolve_drop(dragged=True, target_group=None, card_group="A",
                              in_favorites=False, active_group="A",
                              insert_before=5)
        self.assertEqual((action.kind, action.group, action.before_id),
                         (REORDER, "A", 5))

    def test_a_normal_card_cannot_reorder_in_the_all_view(self):
        # The All view interleaves groups, so there is no single order to
        # insert into.
        action = resolve_drop(dragged=True, target_group=None, card_group="A",
                              in_favorites=False, active_group=None,
                              insert_before=2)
        self.assertEqual(action.kind, NOTHING)

    def test_none_before_id_means_append(self):
        action = resolve_drop(dragged=True, target_group=None, card_group="A",
                              in_favorites=False, active_group="A",
                              insert_before=None)
        self.assertEqual((action.kind, action.before_id), (REORDER, None))

    # -- the threshold gate ------------------------------------------------
    def test_threshold_needs_only_one_axis(self):
        self.assertTrue(passed_threshold(0, 9, 8))
        self.assertTrue(passed_threshold(9, 0, 8))
        self.assertTrue(passed_threshold(-9, 0, 8))

    def test_threshold_is_inclusive(self):
        self.assertTrue(passed_threshold(8, 0, 8))
        self.assertFalse(passed_threshold(7, 7, 8))

    def test_no_movement_is_not_a_drag(self):
        self.assertFalse(passed_threshold(0, 0, 8))

    # -- when an insertion line makes sense ---------------------------------
    def test_indicator_hidden_with_nothing_to_drop_against(self):
        self.assertFalse(shows_insertion_indicator(
            in_favorites=True, active_group="A", has_targets=False))

    def test_indicator_hidden_for_a_normal_card_in_the_all_view(self):
        self.assertFalse(shows_insertion_indicator(
            in_favorites=False, active_group=None, has_targets=True))

    def test_indicator_shown_for_a_favorite_in_the_all_view(self):
        self.assertTrue(shows_insertion_indicator(
            in_favorites=True, active_group=None, has_targets=True))

    def test_indicator_shown_inside_a_group(self):
        self.assertTrue(shows_insertion_indicator(
            in_favorites=False, active_group="A", has_targets=True))

    def test_indicator_agrees_with_the_drop_rule(self):
        # If no indicator is shown, releasing must not reorder -- otherwise the
        # card moves somewhere the user was never shown.
        for in_favs in (True, False):
            for group in ("A", None):
                with self.subTest(in_favorites=in_favs, active_group=group):
                    shown = shows_insertion_indicator(
                        in_favorites=in_favs, active_group=group,
                        has_targets=True)
                    action = resolve_drop(
                        dragged=True, target_group=None, card_group="A",
                        in_favorites=in_favs, active_group=group,
                        insert_before=1)
                    self.assertEqual(shown, action.kind == REORDER)


class TestQuickRunIndexController(unittest.TestCase):
    """The Quick Run index's caching and single-flight rules.

    These lived inside RYOSApp, tangled with `self.after` and a background
    thread, so none of them had a test. Extracted for the Qt migration
    (docs/archive/qt-migration.md phase 1.2).

    Both injection points are exercised synchronously here: `spawn` runs the
    worker inline and `schedule` runs the callback inline, so a test sees the
    finished state without sleeping or polling.
    """

    def setUp(self):
        self.ready = []
        self.idx = QuickRunIndex(
            schedule=lambda fn: fn(),          # "UI thread" is this thread
            on_ready=self.ready.append,
            spawn=lambda fn: fn(),             # run the worker inline
        )
        self.tmp = tempfile.mkdtemp()
        for name in ("a.py", "b.py", "c.txt"):
            Path(self.tmp, name).write_text("x", encoding="utf-8")
        self.args = dict(ttl=300, allowed_exts=set(), max_files=5000)

    def test_first_get_returns_none_then_fills(self):
        # Nothing cached yet, so the first call starts a build and reports
        # nothing -- the bar shows "Indexing files..." on the strength of this.
        first = self.idx.get(self.tmp, **self.args)
        self.assertIsNone(first)
        # spawn/schedule ran inline, so by now it is populated.
        self.assertIsNotNone(self.idx.cached(self.tmp))
        self.assertEqual(self.ready, [self.tmp])

    def test_second_get_serves_the_cache(self):
        self.idx.get(self.tmp, **self.args)
        again = self.idx.get(self.tmp, **self.args)
        self.assertIsNotNone(again)

    def test_a_stale_entry_is_served_while_it_rebuilds(self):
        # Showing slightly old suggestions beats showing none during a rescan.
        self.idx.get(self.tmp, **self.args)
        before = self.idx.cached(self.tmp)
        self.assertIsNotNone(before)
        stale = dict(self.args, ttl=-1)         # everything is stale
        served = self.idx.get(self.tmp, **stale)
        self.assertIsNotNone(served, "a stale index was withheld")

    def test_single_flight_while_a_build_runs(self):
        # Without this, every keystroke during a slow scan spawns its own
        # full-tree walk and they pile up.
        spawned = []
        idx = QuickRunIndex(schedule=lambda fn: fn(),
                            spawn=lambda fn: spawned.append(fn))  # never runs
        idx.get(self.tmp, **self.args)
        idx.get(self.tmp, **self.args)
        idx.get(self.tmp, **self.args)
        self.assertEqual(len(spawned), 1, "concurrent builds were started")
        self.assertTrue(idx.is_indexing(self.tmp))

    def test_the_in_flight_flag_clears_when_the_build_finishes(self):
        self.idx.get(self.tmp, **self.args)
        self.assertFalse(self.idx.is_indexing(self.tmp))

    def test_disk_is_read_only_once_per_directory(self):
        # The disk-loaded gate is flipped on the UI thread so two rapid
        # keystrokes cannot both decide to read disk.
        reads = []
        idx = QuickRunIndex(schedule=lambda fn: fn(), spawn=lambda fn: fn())
        real = quickrun_index.load_disk_index

        def counting(base, ttl):
            reads.append(base)
            return real(base, ttl)

        quickrun_index.load_disk_index = counting
        try:
            idx.get(self.tmp, **self.args)
            idx.clear()                        # memory only; gate stays set
            idx.get(self.tmp, **self.args)
        finally:
            quickrun_index.load_disk_index = real
        self.assertEqual(len(reads), 1,
                         f"read disk {len(reads)} times; clearing the cache "
                         f"must not reload it from disk")

    def test_clear_forgets_everything(self):
        self.idx.get(self.tmp, **self.args)
        self.idx.clear()
        self.assertIsNone(self.idx.cached(self.tmp))

    def test_suggestions_are_empty_until_the_index_exists(self):
        idx = QuickRunIndex(schedule=lambda fn: fn(),
                            spawn=lambda fn: None)   # build never completes
        self.assertEqual(idx.suggestions(self.tmp, "a", max_n=5, **self.args), [])

    def test_suggestions_rank_once_the_index_exists(self):
        self.idx.get(self.tmp, **self.args)
        hits = self.idx.suggestions(self.tmp, "a", max_n=5, **self.args)
        self.assertTrue(any("a.py" in h for h in hits), hits)

    # -- the scan itself ---------------------------------------------------
    def test_scan_honours_the_extension_filter(self):
        entries, _ = scan(self.tmp, {".py"}, 5000)
        names = {e[0] for e in entries}
        self.assertIn("a.py", names)
        self.assertNotIn("c.txt", names)

    def test_scan_caps_and_reports_it(self):
        entries, capped = scan(self.tmp, set(), 2)
        self.assertEqual(len(entries), 2)
        self.assertTrue(capped)

    def test_scan_prunes_skipped_directories(self):
        junk = Path(self.tmp, "node_modules")
        junk.mkdir()
        (junk / "huge.py").write_text("x", encoding="utf-8")
        entries, _ = scan(self.tmp, set(), 5000)
        self.assertFalse(any("node_modules" in e[0] for e in entries))

    # -- the on-disk round trip --------------------------------------------
    def test_disk_round_trip(self):
        entries, _ = scan(self.tmp, set(), 5000)
        save_disk_index(self.tmp, time.time(), entries)
        loaded = load_disk_index(self.tmp, ttl=300)
        self.assertIsNotNone(loaded)
        self.assertEqual(len(loaded[1]), len(entries))

    def test_an_expired_disk_index_is_rejected(self):
        entries, _ = scan(self.tmp, set(), 5000)
        save_disk_index(self.tmp, time.time() - 1000, entries)
        self.assertIsNone(load_disk_index(self.tmp, ttl=10))

    def test_an_older_format_is_rejected_rather_than_misread(self):
        entries, _ = scan(self.tmp, set(), 5000)
        save_disk_index(self.tmp, time.time(), entries)
        fp = index_path(self.tmp)
        data = json.loads(fp.read_text(encoding="utf-8"))
        data["v"] = INDEX_VERSION - 1
        fp.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(load_disk_index(self.tmp, ttl=300))

    def test_a_hash_collision_is_caught(self):
        # The filename is an md5 prefix; the stored base_dir is what proves it.
        entries, _ = scan(self.tmp, set(), 5000)
        save_disk_index(self.tmp, time.time(), entries)
        fp = index_path(self.tmp)
        data = json.loads(fp.read_text(encoding="utf-8"))
        data["base_dir"] = self.tmp + "_someone_else"
        fp.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(load_disk_index(self.tmp, ttl=300))

    def test_unreadable_cache_is_not_fatal(self):
        index_path(self.tmp).write_text("{not json", encoding="utf-8")
        self.assertIsNone(load_disk_index(self.tmp, ttl=300))


class TestLaunchPlanning(unittest.TestCase):
    """Why a run is refused, decided away from the messagebox.

    These were three early returns in _run_script and two in _run_pipeline,
    each calling messagebox directly -- so the conditions could not be tested
    without a display, and the choice between an info and an error dialog was
    invisible. Extracted for the Qt migration (phase 1.3); the Qt port shows
    the same strings through a different dialog.
    """

    def setUp(self):
        self.db = _make_db()
        self.db.create_group("G")
        self.tmp = tempfile.mkdtemp()
        self.script = Path(self.tmp, "ok.py")
        self.script.write_text("print(1)\n", encoding="utf-8")
        self.sid = self.db.add("ok", str(self.script), "", sys.executable, "G")
        self.reg = JobRegistry()
        self.ctl = JobController(
            self.reg, _queue.Queue(), self.db,
            on_output=lambda *a: None, on_status=lambda *a: None,
            on_notify=lambda *a: None, on_started=lambda *a: None,
            on_finish=lambda *a: None, on_rename=lambda *a: None,
            launch=lambda *a, **k: None,
        )

    def _fill(self, n):
        for i in range(n):
            self.reg.add(Job(self.reg.new_id(), "script", None, None,
                             f"j{i}", f"job:{i}", "G"))

    # -- scripts -----------------------------------------------------------
    def test_a_runnable_script_plans_cleanly(self):
        plan = self.ctl.plan_script(self.sid, str(self.script), "", "",
                                    max_jobs=4, active_group="G")
        self.assertTrue(plan.ok)
        self.assertEqual(plan.group, "G")
        self.assertTrue(plan.cmd)
        self.assertIsNotNone(plan.spec)

    def test_the_job_cap_refuses_as_a_notice_not_an_error(self):
        # Hitting the cap is ordinary; showing a red error icon for it is not.
        self._fill(4)
        plan = self.ctl.plan_script(self.sid, str(self.script), "", "",
                                    max_jobs=4, active_group="G")
        self.assertFalse(plan.ok)
        self.assertEqual(plan.refusal.title, "Too many jobs")
        self.assertEqual(plan.refusal.severity, "info")

    def test_zero_max_jobs_means_no_cap(self):
        self._fill(50)
        plan = self.ctl.plan_script(self.sid, str(self.script), "", "",
                                    max_jobs=0, active_group="G")
        self.assertTrue(plan.ok, "a zero cap was treated as a limit of zero")

    def test_a_missing_file_is_an_error(self):
        plan = self.ctl.plan_script(self.sid, str(Path(self.tmp, "gone.py")),
                                    "", "", max_jobs=4, active_group="G")
        self.assertFalse(plan.ok)
        self.assertEqual(plan.refusal.title, "File Not Found")
        self.assertEqual(plan.refusal.severity, "error")

    def test_unparseable_parameters_are_an_error(self):
        plan = self.ctl.plan_script(self.sid, str(self.script), 'a "unclosed',
                                    "", max_jobs=4, active_group="G")
        self.assertFalse(plan.ok)
        self.assertEqual(plan.refusal.title, "Parameter Error")

    def test_the_cap_is_checked_before_the_file(self):
        # Cheapest check first, and the one the user is likeliest to hit.
        self._fill(4)
        plan = self.ctl.plan_script(self.sid, str(Path(self.tmp, "gone.py")),
                                    "", "", max_jobs=4, active_group="G")
        self.assertEqual(plan.refusal.title, "Too many jobs")

    def test_the_group_comes_from_the_record_not_the_open_tab(self):
        plan = self.ctl.plan_script(self.sid, str(self.script), "", "",
                                    max_jobs=4, active_group="SomethingElse")
        self.assertEqual(plan.group, "G")

    def test_an_unknown_script_falls_back_to_the_open_tab(self):
        plan = self.ctl.plan_script(9999, str(self.script), "", "",
                                    max_jobs=4, active_group="G")
        self.assertTrue(plan.ok)
        self.assertEqual(plan.group, "G")

    # -- pipelines ---------------------------------------------------------
    def test_a_pipeline_with_steps_plans_cleanly(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.sid)
        plan = self.ctl.plan_pipeline(pid, max_jobs=4, active_group="G",
                                      candidate_groups=["G"])
        self.assertTrue(plan.ok)
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.group, "G")

    def test_an_empty_pipeline_refuses_as_a_notice(self):
        pid = self.db.create_pipeline("P", "G")
        plan = self.ctl.plan_pipeline(pid, max_jobs=4, active_group="G",
                                      candidate_groups=["G"])
        self.assertFalse(plan.ok)
        self.assertEqual(plan.refusal.title, "Empty Pipeline")
        self.assertEqual(plan.refusal.severity, "info")

    def test_a_pipeline_lands_in_its_own_group_from_the_all_view(self):
        # active_group is None in the All view; the pipeline's real group wins,
        # so the run shows up in the right running section.
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.sid)
        plan = self.ctl.plan_pipeline(pid, max_jobs=4, active_group=None,
                                      candidate_groups=["G"])
        self.assertEqual(plan.group, "G")

    def test_the_pipeline_cap_refuses_before_the_step_lookup(self):
        pid = self.db.create_pipeline("P", "G")
        self._fill(2)
        plan = self.ctl.plan_pipeline(pid, max_jobs=2, active_group="G",
                                      candidate_groups=["G"])
        self.assertEqual(plan.refusal.title, "Too many jobs")

    def test_steps_are_copied_not_aliased(self):
        # The job mutates its queue as it advances; handing it the db's list
        # would be a surprise waiting to happen.
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.sid)
        plan = self.ctl.plan_pipeline(pid, max_jobs=4, active_group="G",
                                      candidate_groups=["G"])
        plan.steps.clear()
        self.assertEqual(len(self.db.list_pipeline_steps(pid)), 1)


class TestGroupCrudRules(unittest.TestCase):
    """Naming a clone, and which tab survives a rename or delete.

    These sat between dialog calls in RYOSApp, so they were unreachable
    without a display. Extracted for the Qt migration (phase 1.4).
    """

    # -- clone naming ------------------------------------------------------
    def test_the_first_copy_is_unnumbered(self):
        self.assertEqual(unique_clone_name("Build", ["Build"]),
                         "Build (copy)")

    def test_the_second_copy_starts_at_two(self):
        # Not "(copy 1)": the unnumbered name is already the first copy.
        self.assertEqual(
            unique_clone_name("Build", ["Build", "Build (copy)"]),
            "Build (copy 2)")

    def test_numbering_skips_what_exists(self):
        existing = ["Build", "Build (copy)", "Build (copy 2)", "Build (copy 3)"]
        self.assertEqual(unique_clone_name("Build", existing), "Build (copy 4)")

    def test_numbering_fills_a_gap_it_finds(self):
        # (copy 2) is free even though (copy 3) is taken; take the free one
        # rather than always appending past the highest.
        existing = ["Build", "Build (copy)", "Build (copy 3)"]
        self.assertEqual(unique_clone_name("Build", existing), "Build (copy 2)")

    def test_cloning_something_never_cloned_needs_no_number(self):
        self.assertEqual(unique_clone_name("Fresh", ["Other"]), "Fresh (copy)")

    def test_clone_naming_accepts_any_iterable(self):
        self.assertEqual(unique_clone_name("B", {"B", "B (copy)"}),
                         "B (copy 2)")

    # -- name validation ---------------------------------------------------
    def test_a_cancelled_dialog_is_not_a_validation_failure(self):
        self.assertIsNone(validate_group_name(None, ["A"]))

    def test_a_blank_name_is_rejected(self):
        self.assertIsNotNone(validate_group_name("   ", ["A"]))

    def test_a_duplicate_name_is_rejected_and_says_which(self):
        problem = validate_group_name("A", ["A"])
        self.assertIsNotNone(problem)
        self.assertIn("A", problem)

    def test_a_duplicate_is_caught_after_trimming(self):
        # "  A  " and "A" are the same group as far as anyone is concerned.
        self.assertIsNotNone(validate_group_name("  A  ", ["A"]))

    def test_a_free_name_passes(self):
        self.assertIsNone(validate_group_name("B", ["A"]))

    # -- which tab stays selected -----------------------------------------
    def test_renaming_the_open_group_follows_it(self):
        self.assertEqual(active_after_rename("A", "A", "B"), "B")

    def test_renaming_another_group_leaves_the_selection(self):
        self.assertEqual(active_after_rename("A", "C", "D"), "A")

    def test_renaming_while_in_the_all_view_stays_there(self):
        self.assertIsNone(active_after_rename(None, "A", "B"))

    def test_deleting_the_open_group_falls_back_to_the_first(self):
        self.assertEqual(active_after_delete("A", "A", ["B", "C"]), "B")

    def test_deleting_the_last_group_falls_back_to_the_all_view(self):
        # Never a name that no longer exists -- that renders an empty tab.
        self.assertIsNone(active_after_delete("A", "A", []))

    def test_deleting_another_group_leaves_the_selection(self):
        self.assertEqual(active_after_delete("A", "B", ["A", "C"]), "A")

    def test_deleting_while_in_the_all_view_stays_there(self):
        self.assertIsNone(active_after_delete(None, "A", ["B"]))

    # -- the two rules together, against a real database -------------------
    def test_delete_never_selects_a_group_that_is_gone(self):
        db = _make_db()
        for name in ("A", "B", "C"):
            db.create_group(name)
        active = "B"
        for victim in ("B", "A", "C"):
            db.delete_group(victim)
            active = active_after_delete(active, victim, db.list_groups())
            self.assertIn(active, list(db.list_groups()) + [None],
                          f"selected {active!r}, which no longer exists")
        self.assertIsNone(active)

    def test_a_clone_name_is_always_free_in_a_real_database(self):
        db = _make_db()
        db.create_group("Build")
        for _ in range(4):
            name = unique_clone_name("Build", db.list_groups())
            self.assertNotIn(name, db.list_groups())
            db.clone_group("Build", name)
        self.assertEqual(len(db.list_groups()), 5)


class TestQtStylesheet(unittest.TestCase):
    """The Qt stylesheet generator.

    Pure: a function of the palette, with no Qt import, so it runs in this
    suite alongside everything else. Whether the generated CSS actually reaches
    real widgets is a separate question, answered by tests/qt_smoke.py --
    Qt parses QSS leniently and drops bad rules silently, so valid-looking text
    is not proof.
    """

    def _all_seeds(self):
        seeds = dict(SEEDS)
        for pid, _label, seed in load_presets():
            seeds[pid] = seed
        gallery = Path(__file__).resolve().parents[1] / "theme-gallery"
        for fp in sorted(gallery.glob("*.json")):
            data = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(data.get("seed"), dict):
                seeds.setdefault(fp.stem, data["seed"])
        return seeds

    def test_every_shipped_theme_generates(self):
        for name, seed in sorted(self._all_seeds().items()):
            with self.subTest(theme=name):
                css = qss(build_palette(seed))
                self.assertIn("QPushButton", css)
                self.assertNotIn("None", css)

    def test_a_missing_key_raises_rather_than_emitting_a_hole(self):
        # CSS with a hole in it leaves the widget on Qt's default theme, which
        # on a dark palette is dark-on-dark: easy to miss, unusable in practice.
        with self.assertRaises(MissingPaletteKeys):
            qss({"bg": "#000000"})

    def test_the_error_names_what_is_missing(self):
        try:
            qss({"bg": "#000000"})
        except MissingPaletteKeys as e:
            self.assertIn("card_bg", str(e))
        else:
            self.fail("no error raised")

    def test_missing_keys_reports_in_declaration_order(self):
        gaps = qss_missing_keys({})
        self.assertEqual(gaps, list(QSS_REQUIRED_KEYS))

    def test_a_full_palette_has_no_gaps(self):
        self.assertEqual(qss_missing_keys(build_palette(SEEDS["dark"])), [])

    def test_the_palette_values_actually_appear(self):
        pal = build_palette(SEEDS["dark"])
        css = qss(pal)
        for key in ("bg", "card_bg", "accent", "btn_run_bg", "out_bg"):
            with self.subTest(key=key):
                self.assertIn(pal[key], css, f"{key} never reached the CSS")

    def test_two_themes_produce_different_css(self):
        light = qss(build_palette(SEEDS["light"]))
        dark = qss(build_palette(SEEDS["dark"]))
        self.assertNotEqual(light, dark)

    def test_generation_is_deterministic(self):
        pal = build_palette(SEEDS["dark"])
        self.assertEqual(qss(pal), qss(pal))

    def test_disabled_state_is_styled_at_all(self):
        # Issue #7's rule, carried into Qt: a disabled control must not look
        # like a working one.
        css = qss(build_palette(SEEDS["dark"]))
        self.assertIn("QPushButton:disabled", css)

    def test_braces_balance(self):
        # An unbalanced brace makes Qt drop everything after it, silently.
        css = qss(build_palette(SEEDS["dark"]))
        self.assertEqual(css.count("{"), css.count("}"))

    def test_no_stray_format_placeholders(self):
        css = qss(build_palette(SEEDS["dark"]))
        self.assertNotIn("{c[", css)

    def test_stylesheet_for_rejects_an_unknown_theme(self):
        with self.assertRaises(KeyError):
            qss_for("no-such-theme")

    def test_stylesheet_for_works_on_the_built_ins(self):
        for name in ("light", "dark"):
            with self.subTest(theme=name):
                self.assertIn("QMainWindow", qss_for(name))

    def test_output_line_highlights_read_in_every_theme(self):
        from ryos.qtui.stylesheet import TEXT_MIN, output_line_colors
        for name, seed in self._all_seeds().items():
            pal = build_palette(seed)
            lines = output_line_colors(pal)
            for kind in ("error", "warn"):
                for fill in (lines[f"line_{kind}_bg"], pal["out_bg"]):
                    with self.subTest(theme=name, kind=kind, fill=fill):
                        self.assertGreaterEqual(
                            contrast_ratio(lines[f"line_{kind}_fg"], fill), TEXT_MIN)
            with self.subTest(theme=name):
                self.assertNotEqual(lines["line_error_bg"], pal["out_bg"])
                self.assertNotEqual(lines["line_error_bg"], lines["line_warn_bg"])

    def test_drawn_text_reads_in_every_shipped_theme(self):
        # Measured rendering every theme: tooltips were about 1.2:1 on the
        # light themes, white on Nord's accent 2.0:1, the favourite star
        # 1.2:1 on a light wash.
        from ryos.qtui.stylesheet import DRAWN_PAIRS, drawn_colors
        for name, seed in self._all_seeds().items():
            pal = build_palette(seed)
            drawn = drawn_colors(pal)
            css = qss(pal)
            for key, fills, floor in DRAWN_PAIRS:
                with self.subTest(theme=name, text=key):
                    for fill in fills:
                        self.assertGreaterEqual(
                            contrast_ratio(drawn[key], pal[fill]), floor,
                            f"{key} {drawn[key]} on {fill} {pal[fill]}")
                    self.assertIn(drawn[key], css)

    def test_running_rows_read_on_their_tint(self):
        # The Running list's rows are tinted toward the strip colour so they
        # stand apart from the cards; the name and time drawn on them must
        # still read, on a script's tint and a pipeline's, in every theme.
        from ryos.qtui.stylesheet import drawn_colors
        for name, seed in self._all_seeds().items():
            pal = build_palette(seed)
            d = drawn_colors(pal)
            for fill in ("running_wash", "pipe_wash"):
                with self.subTest(theme=name, fill=fill):
                    self.assertGreaterEqual(
                        contrast_ratio(d["running_name_fg"], d[fill]), 4.5)
                    self.assertGreaterEqual(
                        contrast_ratio(d["running_time_fg"], d[fill]), 4.5)
                    self.assertNotEqual(d[fill], pal["bg"])

    def test_running_heading(self):
        from ryos.jobs import running_heading
        self.assertEqual(running_heading(1), "● RUNNING  ·  1")
        self.assertEqual(running_heading(3), "● RUNNING  ·  3")

    def test_step_colours_read_on_the_output(self):
        # Parallel steps' prefixes, and their chips' words, on the output
        # background of every theme.
        from ryos.themes import STEP_HUES, step_colour
        for name, seed in self._all_seeds().items():
            pal = build_palette(seed)
            for token in range(1, len(STEP_HUES) + 2):
                with self.subTest(theme=name, step=token):
                    self.assertGreaterEqual(
                        contrast_ratio(step_colour(token, pal["out_bg"]), pal["out_bg"]), 4.5)

    def test_every_image_it_names_exists(self):
        # Qt draws nothing for a url() it cannot open -- a ticked box with no
        # tick -- and says nothing either.
        import re
        for name in ("light", "dark"):
            for url in re.findall(r'url\("([^"]+)"\)', qss_for(name)):
                with self.subTest(theme=name, url=url):
                    self.assertTrue(Path(url).is_file())

    def test_the_tick_reads_on_the_accent(self):
        # A white tick on a light accent vanishes; the ink is chosen per accent.
        pale = dict(REFERENCE["light"], accent="#f0f0a0")
        deep = dict(REFERENCE["light"], accent="#1a237e")
        self.assertIn("check-dark.svg", qss(pale))
        self.assertIn("check-light.svg", qss(deep))


class TestMarquee(unittest.TestCase):
    """Scroll arithmetic shared by the Tk and Qt marquee widgets.

    It lived inline in a tk.Canvas subclass, where it could only be exercised
    by running the animation. Extracted for the Qt port (phase 2.2) so both
    toolkits run one implementation rather than two that drift.
    """

    def test_text_that_fits_does_not_scroll(self):
        self.assertFalse(marquee.needs_scroll(100, 200))

    def test_text_exactly_as_wide_does_not_scroll(self):
        # Nudging it would hide the last pixel for no reason.
        self.assertFalse(marquee.needs_scroll(200, 200))

    def test_text_one_pixel_too_wide_scrolls(self):
        self.assertTrue(marquee.needs_scroll(201, 200))

    def test_a_step_moves_by_the_speed(self):
        self.assertEqual(marquee.advance(0, 500, speed=3), (3, False))

    def test_a_pass_wraps_back_to_the_start(self):
        offset, wrapped = marquee.advance(500 + marquee.GAP - 1, 500, speed=1)
        self.assertEqual((offset, wrapped), (0, True))

    def test_the_gap_is_traversed_before_wrapping(self):
        # The blank run after the text is what stops the wrap looking like a
        # jump cut.
        offset, wrapped = marquee.advance(500, 500, gap=80, speed=1)
        self.assertFalse(wrapped)
        self.assertEqual(offset, 501)

    def test_wrapping_pauses_and_stepping_does_not(self):
        self.assertEqual(marquee.next_delay(True), marquee.IDLE_MS)
        self.assertEqual(marquee.next_delay(False), marquee.TICK_MS)

    def test_a_full_pass_wraps_exactly_once(self):
        width, offset, wraps = 300, 0, 0
        for _ in range(marquee.pass_steps(width) + 2):
            offset, wrapped = marquee.advance(offset, width)
            wraps += wrapped
        self.assertEqual(wraps, 1)

    def test_pass_steps_covers_the_text_plus_the_gap(self):
        self.assertEqual(marquee.pass_steps(100, gap=20, speed=1), 120)

    def test_pass_steps_rounds_up_for_a_coarse_speed(self):
        # 120 pixels at 7 per step is 17.1 steps; a 17th step must exist or
        # the label never returns to the start.
        self.assertEqual(marquee.pass_steps(100, gap=20, speed=7), 18)

    def test_a_zero_speed_is_rejected(self):
        with self.assertRaises(ValueError):
            marquee.pass_steps(100, speed=0)

    def test_the_widget_does_not_reimplement_the_maths(self):
        # The point of the module is one implementation: the widget calls it
        # rather than inlining the arithmetic again.
        src = (Path(__file__).resolve().parents[1]
               / "ryos/qtui/widgets.py").read_text(encoding="utf-8")
        self.assertIn("marquee", src, "qtui/widgets.py does not use ryos.marquee")


class TestScriptFormValidation(unittest.TestCase):
    """The add/edit-script form's rules.

    These lived inside ScriptDialog._save between messagebox calls, so they
    had no coverage at all -- dialogs.py is the largest untested module in the
    project (register item 5). Extracted for the Qt port (phase 2.4).
    """

    def test_a_complete_form_saves(self):
        self.assertTrue(scriptform.validate(
            name="build", path="/x/build.py", interpreter="").ok)

    def test_a_missing_name_is_refused(self):
        check = scriptform.validate(name="  ", path="/x/a.py", interpreter="")
        self.assertEqual(check.kind, scriptform.REFUSE)
        self.assertIn("Name", check.message)

    def test_a_missing_name_is_a_warning_not_an_error(self):
        # An empty field the user has not reached yet is not a red-icon event.
        check = scriptform.validate(name="", path="/x/a.py", interpreter="")
        self.assertEqual(check.severity, "warning")

    def test_a_path_is_required_without_an_interpreter(self):
        check = scriptform.validate(name="x", path="", interpreter="")
        self.assertEqual(check.kind, scriptform.REFUSE)
        self.assertIn("Script file", check.message)

    def test_an_interpreter_alone_is_enough(self):
        # "python -c" style entries and bare-command launchers have no path.
        self.assertTrue(scriptform.validate(
            name="x", path="", interpreter="python").ok)

    def test_a_path_outside_the_group_base_dir_asks(self):
        # Outside is warned about, not forbidden: refusing made a script kept
        # outside (a copy or move that found no matching file) impossible to edit.
        check = scriptform.validate(
            name="x", path="/elsewhere/a.py", interpreter="",
            base_dir="/base", group_name="G")
        self.assertEqual(check.kind, scriptform.CONFIRM)
        self.assertIn("outside", check.title.lower())
        self.assertIn("G", check.message)

    def test_a_bad_pattern_is_refused_with_its_line(self):
        text = "ok\n\nfoo("
        check = scriptform.validate(name="x", path="/x/a.py", interpreter="",
                                    fail_on_text=text)
        self.assertEqual((check.kind, check.title),
                         (scriptform.REFUSE, "Failure patterns"))
        self.assertTrue(check.message.startswith('Line 3: "foo(" is not a valid pattern'),
                        check.message)
        self.assertEqual(scriptform.bad_failure_line(text), 3)
        self.assertIsNone(scriptform.bad_failure_line("ok\r\n\nerror:"))

    def test_a_bad_pattern_is_refused_before_the_path_question(self):
        check = scriptform.validate(name="x", path="/elsewhere/a.py", interpreter="",
                                    base_dir="/base", group_name="G",
                                    path_exists=False, fail_on_text="foo(")
        self.assertEqual((check.kind, check.title),
                         (scriptform.REFUSE, "Failure patterns"))

    def test_the_relative_box_only_for_a_path_inside(self):
        base = os.path.join(os.sep, "base")
        self.assertTrue(scriptform.shows_relative(os.path.join(base, "a.py"), base))
        self.assertTrue(scriptform.shows_relative("", base))
        self.assertFalse(scriptform.shows_relative(os.path.join(os.sep, "x", "a.py"), base))
        self.assertFalse(scriptform.shows_relative(os.path.join(base, "a.py"), ""))

    def test_a_path_inside_the_base_dir_is_fine(self):
        self.assertTrue(scriptform.validate(
            name="x", path=os.path.join("/base", "sub", "a.py"),
            interpreter="", base_dir="/base", group_name="G").ok)

    def test_a_missing_file_asks_rather_than_refusing(self):
        # The file may not be written yet, or live on an offline share.
        check = scriptform.validate(name="x", path="/x/a.py", interpreter="",
                                    path_exists=False)
        self.assertEqual(check.kind, scriptform.CONFIRM)
        self.assertTrue(check.needs_confirmation)
        self.assertFalse(check.ok)

    def test_a_missing_file_is_not_questioned_when_an_interpreter_is_set(self):
        # The interpreter may create it, or the path may be its argument.
        self.assertTrue(scriptform.validate(
            name="x", path="/x/a.py", interpreter="python",
            path_exists=False).ok)

    def test_the_base_dir_question_comes_before_the_existence_question(self):
        # Where it is matters more than whether it is there yet: one question.
        check = scriptform.validate(
            name="x", path="/elsewhere/a.py", interpreter="",
            base_dir="/base", group_name="G", path_exists=False)
        self.assertEqual(check.kind, scriptform.CONFIRM)
        self.assertIn("outside", check.title.lower())

    def test_required_fields_are_checked_before_the_path_location(self):
        check = scriptform.validate(name="", path="/elsewhere/a.py",
                                    interpreter="", base_dir="/base")
        self.assertIn("Name", check.message)

    # -- resolve_path ------------------------------------------------------
    def test_an_absolute_path_is_used_as_typed(self):
        self.assertEqual(
            scriptform.resolve_path(base_dir="/base", relative="",
                                    absolute="  /x/a.py ", use_relative=False),
            "/x/a.py")

    def test_a_relative_path_joins_the_base_dir(self):
        got = scriptform.resolve_path(base_dir=os.sep + "base",
                                      relative="sub/a.py", absolute="",
                                      use_relative=True)
        self.assertEqual(got, os.path.normpath(os.sep + "base/sub/a.py"))

    def test_a_leading_separator_does_not_escape_the_base_dir(self):
        # "/sub/a.py" in the relative box means "under the base", not "at the
        # filesystem root" -- os.path.join would otherwise discard the base.
        got = scriptform.resolve_path(base_dir=os.sep + "base",
                                      relative="/sub/a.py", absolute="",
                                      use_relative=True)
        self.assertEqual(got, os.path.normpath(os.sep + "base/sub/a.py"))

    def test_an_empty_relative_box_yields_no_path(self):
        self.assertEqual(
            scriptform.resolve_path(base_dir="/base", relative="   ",
                                    absolute="", use_relative=True), "")

    def test_relative_mode_is_ignored_without_a_base_dir(self):
        self.assertEqual(
            scriptform.resolve_path(base_dir="", relative="sub/a.py",
                                    absolute="/x/a.py", use_relative=True),
            "/x/a.py")


class TestSettingsSchema(unittest.TestCase):
    """What each setting is, and how a form's raw text becomes a value.

    The numeric parsing was five near-identical try/except blocks inside
    AdvancedOptionsDialog._save, unreachable without a display. Extracted for
    the Qt options form (phase 2.4).
    """

    def test_every_field_has_a_real_default(self):
        for f in settings_schema.FIELDS:
            with self.subTest(key=f.key):
                self.assertIn(f.key, _SETTINGS_DEFAULTS)

    def test_every_field_lands_on_a_known_tab(self):
        for f in settings_schema.FIELDS:
            with self.subTest(key=f.key):
                self.assertIn(f.tab, settings_schema.TABS)

    def test_every_field_has_a_known_kind(self):
        kinds = {settings_schema.BOOL, settings_schema.INT,
                 settings_schema.TEXT, settings_schema.CHOICE,
                 settings_schema.LIST}
        for f in settings_schema.FIELDS:
            with self.subTest(key=f.key):
                self.assertIn(f.kind, kinds)

    def test_keys_are_unique(self):
        keys = [f.key for f in settings_schema.FIELDS]
        self.assertEqual(len(keys), len(set(keys)))

    def test_background_download_is_on_by_default_beside_the_check(self):
        keys = [f.key for f in settings_schema.FIELDS]
        field = settings_schema.BY_KEY["auto_download_update"]
        self.assertEqual(keys.index("auto_download_update"),
                         keys.index("auto_check_update") + 1)
        self.assertEqual(field.kind, settings_schema.BOOL)
        self.assertEqual(field.tab, settings_schema.LOGGING)
        self.assertIs(field.default, True)
        self.assertIn("still checks", field.help)
        self.assertIn("never downloads", field.help)

    def test_release_candidates_are_off_by_default_beside_the_download(self):
        keys = [f.key for f in settings_schema.FIELDS]
        field = settings_schema.BY_KEY["offer_release_candidates"]
        self.assertEqual(keys.index("offer_release_candidates"),
                         keys.index("auto_download_update") + 1)
        self.assertEqual(field.kind, settings_schema.BOOL)
        self.assertEqual(field.tab, settings_schema.LOGGING)
        self.assertIs(field.default, False)
        self.assertEqual(field.label, "Offer release candidates (for testing)")

    def test_a_choice_fields_default_is_one_of_its_choices(self):
        # Otherwise coerce() would reject the default and loop back to it.
        for f in settings_schema.FIELDS:
            if f.kind == settings_schema.CHOICE:
                with self.subTest(key=f.key):
                    self.assertIn(f.default, f.choices)

    def test_every_tab_has_fields(self):
        for tab in settings_schema.TABS:
            with self.subTest(tab=tab):
                self.assertTrue(settings_schema.fields_for(tab))

    def test_only_internal_settings_are_left_out(self):
        # A new user-facing setting should be added to the schema; these are
        # driven by their own controls (the Appearance dialog owns theme,
        # accent and the themes folder) or written by the app itself (the
        # rail's Activity toggle remembers activity_shown).
        uncovered = set(_SETTINGS_DEFAULTS) - set(settings_schema.BY_KEY)
        self.assertEqual(uncovered, {"accent_color", "activity_shown", "last_group",
                                     "theme", "themes_dir", "window_geometry"})

    # -- coercion ----------------------------------------------------------
    def test_a_number_below_the_minimum_is_clamped(self):
        self.assertEqual(settings_schema.coerce("max_output_lines", "50"), 100)

    def test_a_negative_job_cap_becomes_zero(self):
        self.assertEqual(settings_schema.coerce("max_parallel_jobs", "-3"), 0)

    def test_unparseable_text_falls_back_to_the_default(self):
        self.assertEqual(settings_schema.coerce("max_output_lines", "abc"),
                         _SETTINGS_DEFAULTS["max_output_lines"])

    def test_an_unknown_choice_falls_back_to_the_default(self):
        self.assertEqual(settings_schema.coerce("card_size", "huge"), "medium")

    def test_a_valid_choice_is_kept(self):
        self.assertEqual(settings_schema.coerce("card_size", "large"), "large")

    def test_a_list_setting_survives_a_list(self):
        self.assertEqual(
            settings_schema.coerce("quick_run_index_extensions", [".py"]),
            [".py"])

    def test_indexed_extensions_are_tidied(self):
        # Qt's form takes them comma-separated as typed; Tk's list editor
        # tidied each one. Quick Run lowercases but adds no dot, so "py"
        # indexed nothing.
        self.assertEqual(
            settings_schema.coerce("quick_run_index_extensions",
                                   ["py", " .JS ", "", ".py", "Code-Workspace"]),
            [".py", ".js", ".code-workspace"])
        self.assertEqual(settings_schema.normalize_ext("  "), "")

    def test_a_list_setting_rejects_a_non_list(self):
        self.assertEqual(
            settings_schema.coerce("quick_run_index_extensions", "nope"),
            _SETTINGS_DEFAULTS["quick_run_index_extensions"])

    def test_an_unknown_key_passes_through(self):
        self.assertEqual(settings_schema.coerce("not_a_setting", "x"), "x")

    def test_coerce_all_leaves_unknown_keys_alone(self):
        got = settings_schema.coerce_all({"card_size": "huge", "other": 1})
        self.assertEqual(got, {"card_size": "medium", "other": 1})

    def test_coerce_never_raises(self):
        for f in settings_schema.FIELDS:
            for raw in (None, "", "  ", "abc", -999, 10 ** 9, [], {}):
                with self.subTest(key=f.key, raw=raw):
                    settings_schema.coerce(f.key, raw)

    # -- parity with the hand-written code it replaced ---------------------
    def test_an_empty_box_behaves_exactly_as_it_used_to(self):
        # The old dialog wrote `int(entry.get() or N)`, where N was sometimes
        # the minimum rather than the default: clearing "Maximum parallel
        # jobs" meant *no limit*, not "back to 10". Preserved deliberately.
        for key, before in (("max_output_lines", 100),
                            ("max_parallel_jobs", 0),
                            ("launcher_release_seconds", 0),
                            ("window_width", 540),
                            ("window_height", 640),
                            ("quick_run_index_max_files", 0)):
            with self.subTest(key=key):
                self.assertEqual(settings_schema.coerce(key, ""), before)

    def test_clamping_matches_the_old_bounds(self):
        for key, raw, want in (("max_output_lines", "1", 100),
                               ("max_parallel_jobs", "-1", 0),
                               ("launcher_release_seconds", "-5", 0),
                               ("window_width", "10", 400),
                               ("window_height", "10", 300),
                               ("quick_run_index_max_files", "-1", 0)):
            with self.subTest(key=key):
                self.assertEqual(settings_schema.coerce(key, raw), want)

    def test_the_dialog_no_longer_hand_parses_these(self):
        # The point of the module is one implementation; hand parsing in
        # the form would silently diverge from it.
        src = (Path(__file__).resolve().parents[1]
               / "ryos/qtui/dialogs.py").read_text(encoding="utf-8")
        self.assertIn("settings_schema.coerce", src)
        self.assertNotIn("max(100, int(", src)
        self.assertNotIn("max(400, int(", src)


class TestPipelineStepRows(unittest.TestCase):
    """How a step reads in the editor list, and what reordering does.

    The label was built inline while filling a Tk listbox and the two move
    handlers each rebuilt the id list by hand, so neither could be tested
    without a display. Extracted for the Qt editor (phase 2.5).
    """

    def _step(self, sid=1, name="build", override=None, trigger=TRIGGER_AFTER,
              on_failure=FAIL_STOP, retries=0, run_when=WHEN_ALWAYS,
              detached=0):
        return (sid, sid, name, "/x.py", "", "", override, trigger,
                None, "", on_failure, retries, run_when, detached)

    # -- labels ------------------------------------------------------------
    def test_a_plain_step_is_numbered_from_one(self):
        self.assertEqual(pipelinesteps.step_label(self._step(), 0),
                         "  1.  build")

    def test_a_concurrent_step_is_marked_and_stays_aligned(self):
        # The two-space prefix on ordinary rows lines their numbers up under
        # the ∥, so a mixed list does not look ragged.
        with_prev = pipelinesteps.step_label(
            self._step(trigger=TRIGGER_WITH), 1)
        plain = pipelinesteps.step_label(self._step(), 1)
        self.assertTrue(with_prev.startswith("∥ 2."))
        self.assertTrue(plain.startswith("  2."))
        self.assertEqual(len(with_prev.split("2.")[0]),
                         len(plain.split("2.")[0]))

    def test_a_params_override_is_shown(self):
        label = pipelinesteps.step_label(self._step(override="--fast"), 0)
        self.assertIn("[--fast]", label)

    def test_an_empty_override_is_still_shown(self):
        # "" is a deliberate override meaning "no parameters", distinct from
        # None meaning "use the script's own".
        self.assertIn("[]", pipelinesteps.step_label(self._step(override=""), 0))

    def test_policy_marks_ride_along(self):
        label = pipelinesteps.step_label(
            self._step(on_failure=FAIL_CONTINUE, retries=2), 0)
        self.assertIn("keeps going", label)
        self.assertIn("2 retries", label)

    def test_labels_are_numbered_in_order(self):
        steps = [self._step(sid=i, name=f"s{i}") for i in range(3)]
        labels = pipelinesteps.step_labels(steps)
        self.assertEqual([lab.strip()[:2] for lab in labels],
                         ["1.", "2.", "3."])

    def test_a_short_row_from_an_older_schema_still_labels(self):
        self.assertEqual(
            pipelinesteps.step_label((1, 1, "old", "/x.py", "", "", None,
                                      TRIGGER_AFTER), 0),
            "  1.  old")

    # -- reordering --------------------------------------------------------
    def test_moving_up_swaps_with_the_one_above(self):
        self.assertEqual(pipelinesteps.reorder([10, 20, 30], 1, -1),
                         [20, 10, 30])

    def test_moving_down_swaps_with_the_one_below(self):
        self.assertEqual(pipelinesteps.reorder([10, 20, 30], 1, +1),
                         [10, 30, 20])

    def test_the_first_step_cannot_move_up(self):
        self.assertFalse(pipelinesteps.can_move(0, 3, -1))
        self.assertEqual(pipelinesteps.reorder([10, 20], 0, -1), [10, 20])

    def test_the_last_step_cannot_move_down(self):
        self.assertFalse(pipelinesteps.can_move(2, 3, +1))
        self.assertEqual(pipelinesteps.reorder([10, 20, 30], 2, +1),
                         [10, 20, 30])

    def test_nothing_selected_cannot_move(self):
        self.assertFalse(pipelinesteps.can_move(None, 3, -1))
        self.assertEqual(pipelinesteps.reorder([10, 20], None, -1), [10, 20])

    def test_reorder_does_not_mutate_the_caller_s_list(self):
        # The caller hands the result straight to the database; mutating in
        # place would leave the editor inconsistent if that write failed.
        original = [10, 20, 30]
        pipelinesteps.reorder(original, 0, +1)
        self.assertEqual(original, [10, 20, 30])

    def test_a_single_step_cannot_move_either_way(self):
        self.assertFalse(pipelinesteps.can_move(0, 1, -1))
        self.assertFalse(pipelinesteps.can_move(0, 1, +1))

    def test_moving_is_reversible(self):
        ids = [10, 20, 30]
        once = pipelinesteps.reorder(ids, 0, +1)
        back = pipelinesteps.reorder(once, 1, -1)
        self.assertEqual(back, ids)

    def test_run_with_previous_is_meaningless_on_the_first_step(self):
        self.assertTrue(pipelinesteps.first_step_cannot_run_with_previous(0))
        self.assertTrue(pipelinesteps.first_step_cannot_run_with_previous(None))
        self.assertFalse(pipelinesteps.first_step_cannot_run_with_previous(1))


class TestThemeFormRules(unittest.TestCase):
    """Naming a custom theme, and what an advanced row shows.

    These sat inside ThemeEditorDialog between colorchooser and messagebox
    calls. Extracted for the Qt editor (phase 2.5).
    """

    def _seed(self):
        return dict(SEEDS["dark"])

    def test_a_named_valid_theme_saves(self):
        self.assertTrue(themeform.validate("Midnight", self._seed()).ok)

    def test_a_blank_name_is_refused_as_a_warning(self):
        check = themeform.validate("   ", self._seed())
        self.assertFalse(check.ok)
        self.assertEqual(check.severity, verdict.WARNING)

    def test_a_taken_name_is_refused(self):
        check = themeform.validate("Nord", self._seed(), taken=["Nord"])
        self.assertFalse(check.ok)
        self.assertIn("Nord", check.message)

    def test_names_collide_case_insensitively(self):
        # Two themes differing only in case are indistinguishable in the
        # picker, and collide on disk on Windows.
        self.assertFalse(themeform.validate("NORD", self._seed(),
                                            taken=["nord"]).ok)

    def test_the_name_is_trimmed_before_comparison(self):
        self.assertFalse(themeform.validate("  Nord  ", self._seed(),
                                            taken=["nord"]).ok)

    def test_an_invalid_seed_is_refused_and_lists_the_problems(self):
        seed = self._seed()
        seed["accent"] = "not-a-colour"
        check = themeform.validate("X", seed)
        self.assertFalse(check.ok)
        self.assertIn("accent", check.message)

    def test_the_name_is_checked_before_the_seed(self):
        # Telling someone their colours are wrong when they have not named the
        # theme yet is the wrong first complaint.
        seed = self._seed()
        seed["accent"] = "nope"
        self.assertEqual(themeform.validate("", seed).severity,
                         verdict.WARNING)

    # -- advanced rows -----------------------------------------------------
    def test_an_unset_advanced_row_shows_the_derived_colour(self):
        # Never an empty swatch for a colour the app will nonetheless paint.
        seed = self._seed()
        key = ADVANCED_KEYS[0][0]
        seed.pop(key, None)
        self.assertEqual(themeform.effective_color(seed, key),
                         build_palette(seed)[key])
        self.assertFalse(themeform.is_overridden(seed, key))

    def test_an_overridden_advanced_row_shows_the_override(self):
        seed = self._seed()
        key = ADVANCED_KEYS[0][0]
        seed[key] = "#123456"
        self.assertEqual(themeform.effective_color(seed, key), "#123456")
        self.assertTrue(themeform.is_overridden(seed, key))

    def test_a_malformed_override_falls_back_to_derived(self):
        seed = self._seed()
        key = ADVANCED_KEYS[0][0]
        seed[key] = "banana"
        self.assertEqual(themeform.effective_color(seed, key),
                         build_palette(seed)[key])
        self.assertFalse(themeform.is_overridden(seed, key))

    def test_every_required_seed_colour_has_a_label(self):
        for key in SEED_KEYS:
            with self.subTest(key=key):
                self.assertIn(key, themeform.COLOR_LABELS)


class TestVerdict(unittest.TestCase):
    """The shared verdict shape.

    Three modules had grown their own copy of this -- the launch preflight,
    the script form and the theme editor -- which is how wording and severity
    conventions drift apart.
    """

    def test_proceed_is_ok_and_asks_nothing(self):
        self.assertTrue(verdict.PROCEED.ok)
        self.assertFalse(verdict.PROCEED.needs_confirmation)

    def test_a_refusal_is_neither_ok_nor_a_question(self):
        v = verdict.refuse("T", "M")
        self.assertFalse(v.ok)
        self.assertFalse(v.needs_confirmation)

    def test_a_refusal_defaults_to_error(self):
        self.assertEqual(verdict.refuse("T", "M").severity, verdict.ERROR)

    def test_a_confirmation_is_a_question_not_a_refusal(self):
        v = verdict.confirm("T", "M?")
        self.assertTrue(v.needs_confirmation)
        self.assertFalse(v.ok)

    def test_the_script_form_uses_the_shared_shape(self):
        # scriptform.Check is an alias; if it diverged again the two would
        # drift on severity names.
        self.assertIs(scriptform.Check, verdict.Verdict)

    def test_a_verdict_is_immutable(self):
        with self.assertRaises(Exception):
            verdict.PROCEED.kind = "nope"


class TestOutputRouting(unittest.TestCase):
    """Where a line of output goes, and when the buffer is trimmed.

    Decided inline while writing into a Tk Text widget, so neither rule could
    be tested without a display. Extracted for the Qt shell (phase 2.6).
    """

    OPEN = ("all", "job:1", "job:2")

    def test_a_job_writes_to_its_own_tab_and_the_mirror(self):
        self.assertEqual(
            outputpanel.target_tabs("job:1", "job:2", self.OPEN),
            ["job:1", "all"])

    def test_a_job_reaches_its_tab_even_while_another_is_in_front(self):
        # Background jobs keep writing wherever the user is looking.
        self.assertIn("job:1",
                      outputpanel.target_tabs("job:1", "all", self.OPEN))

    def test_the_mirror_is_never_written_twice(self):
        # A job whose own tab *is* the mirror must not get two copies.
        self.assertEqual(outputpanel.target_tabs("all", "all", self.OPEN),
                         ["all"])

    def test_a_closed_job_tab_still_reaches_the_mirror(self):
        # Closing the tab of a running job must not discard the rest of its
        # output; the mirror is what makes that safe.
        self.assertEqual(
            outputpanel.target_tabs("job:gone", "all", self.OPEN), ["all"])

    def test_untagged_text_goes_to_whatever_is_in_front(self):
        self.assertEqual(outputpanel.target_tabs(None, "job:2", self.OPEN),
                         ["job:2", "all"])

    def test_untagged_text_is_dropped_when_its_tab_has_gone(self):
        self.assertEqual(outputpanel.target_tabs(None, "job:gone", self.OPEN),
                         [])

    def test_untagged_text_is_dropped_with_no_active_tab(self):
        self.assertEqual(outputpanel.target_tabs(None, None, self.OPEN), [])

    def test_no_mirror_means_only_the_job_tab(self):
        self.assertEqual(
            outputpanel.target_tabs("job:1", "job:1", ("job:1",)), ["job:1"])

    def test_routing_never_repeats_a_key(self):
        for tab_key in (None, "all", "job:1", "job:gone"):
            for active in (None, "all", "job:1", "job:gone"):
                with self.subTest(tab_key=tab_key, active=active):
                    keys = outputpanel.target_tabs(tab_key, active, self.OPEN)
                    self.assertEqual(len(keys), len(set(keys)))

    def test_clearing_between_runs_empties_all(self):
        self.assertEqual(
            outputpanel.cleared_when_run_starts(self.OPEN, enabled=True),
            [outputpanel.ALL])

    def test_with_the_option_off_nothing_is_cleared(self):
        self.assertEqual(
            outputpanel.cleared_when_run_starts(self.OPEN, enabled=False), [])

    def test_a_run_going_in_another_tab_is_not_wiped(self):
        cleared = outputpanel.cleared_when_run_starts(self.OPEN, enabled=True)
        self.assertNotIn("job:1", cleared)
        self.assertNotIn("job:2", cleared)

    def test_finished_run_tabs_are_kept(self):
        self.assertEqual(outputpanel.cleared_when_run_starts(
            ("all", "job:3", "job:1", "job:2"), enabled=True), ["all"])

    def test_nothing_to_clear_without_all(self):
        self.assertEqual(
            outputpanel.cleared_when_run_starts(("job:1",), enabled=True), [])

    # -- the buffer cap ----------------------------------------------------
    def test_a_buffer_within_the_cap_is_not_trimmed(self):
        self.assertEqual(outputpanel.overflow_lines(50, 100), 0)

    def test_a_buffer_exactly_at_the_cap_is_not_trimmed(self):
        self.assertEqual(outputpanel.overflow_lines(100, 100), 0)

    def test_the_overflow_is_the_excess(self):
        self.assertEqual(outputpanel.overflow_lines(150, 100), 50)

    def test_a_zero_cap_means_no_limit_not_keep_nothing(self):
        # The reading that does not silently erase everything the user ran.
        self.assertEqual(outputpanel.overflow_lines(5000, 0), 0)

    def test_a_negative_cap_also_means_no_limit(self):
        self.assertEqual(outputpanel.overflow_lines(5000, -1), 0)

    # -- section visibility ------------------------------------------------
    def test_an_empty_section_always_shows(self):
        # It is holding an empty-state placeholder; hiding the header would
        # leave that floating with nothing to explain it.
        self.assertTrue(outputpanel.section_is_visible(
            query_active=True, has_cards=False, any_match=False))

    def test_a_section_shows_when_no_search_is_active(self):
        self.assertTrue(outputpanel.section_is_visible(
            query_active=False, has_cards=True, any_match=False))

    def test_a_section_hides_when_a_search_excludes_everything_in_it(self):
        self.assertFalse(outputpanel.section_is_visible(
            query_active=True, has_cards=True, any_match=False))

    def test_a_section_shows_when_something_in_it_matches(self):
        self.assertTrue(outputpanel.section_is_visible(
            query_active=True, has_cards=True, any_match=True))


class TestScheduleForm(unittest.TestCase):
    """The schedule dialog's form rules, shared by the Tk and Qt dialogs.

    These lived inside the Tk ScheduleDialog: which fields make up a spec per
    mode, how a stored schedule loads back into the form, and when to offer
    starting RYOS at login. Extracted for the Qt port.
    """

    # -- building a spec from the form -------------------------------------
    def test_interval_takes_only_minutes(self):
        self.assertEqual(scheduleform.raw_spec("interval", minutes=" 15 ",
                                               at="09:00", days=[1]),
                         {"minutes": "15"})

    def test_daily_takes_only_the_time(self):
        self.assertEqual(scheduleform.raw_spec("daily", minutes="15",
                                               at=" 07:30 ", days=[1]),
                         {"at": "07:30"})

    def test_weekly_takes_time_and_days(self):
        self.assertEqual(scheduleform.raw_spec("weekly", at="07:30",
                                               days=[4, 1, 4]),
                         {"at": "07:30", "days": [1, 4]})

    def test_switching_mode_carries_nothing_stale(self):
        # Only the fields the mode uses are included, so a weekday picked
        # before switching to interval cannot leak into the saved spec.
        self.assertNotIn("days", scheduleform.raw_spec("interval",
                                                        minutes="5", days=[3]))

    def test_weekly_drops_impossible_days(self):
        self.assertEqual(scheduleform.raw_spec("weekly", at="07:00",
                                               days=[0, 7, -1, 6])["days"],
                         [0, 6])

    # -- loading a stored schedule ----------------------------------------
    def test_no_schedule_opens_on_the_defaults(self):
        self.assertEqual(scheduleform.form_values(None),
                         scheduleform.DEFAULT_FORM)

    def test_defaults_are_not_shared_between_calls(self):
        # A caller editing the days list must not edit the defaults.
        v = scheduleform.form_values(None)
        v["days"].append(3)
        self.assertEqual(scheduleform.form_values(None)["days"], [0])

    def _row(self, spec_type, spec, enabled=1, catch_up="skip"):
        return (1, "script", 1, None, spec_type, spec, enabled, catch_up,
                None, None, "2026-01-01")

    def test_a_weekly_schedule_loads_back(self):
        v = scheduleform.form_values(self._row(
            "weekly", '{"at": "07:45", "days": [4, 1]}'))
        self.assertEqual((v["mode"], v["at"], v["days"], v["catch_up"],
                          v["enabled"]),
                         ("weekly", "07:45", [1, 4], "skip", True))

    def test_an_interval_schedule_keeps_the_default_time(self):
        v = scheduleform.form_values(self._row("interval", '{"minutes": 5}'))
        self.assertEqual((v["mode"], v["minutes"], v["at"]),
                         ("interval", "5", "09:00"))

    def test_a_broken_spec_still_opens(self):
        # The dialog is how someone repairs a bad schedule, so it must load.
        v = scheduleform.form_values(self._row("daily", "not json"))
        self.assertEqual((v["mode"], v["at"]), ("daily", "09:00"))

    def test_a_stored_spec_that_is_not_an_object_still_opens(self):
        v = scheduleform.form_values(self._row("weekly", "[1, 2]"))
        self.assertEqual(v["mode"], "weekly")
        self.assertEqual(v["days"], [])

    def test_garbage_days_are_dropped_not_fatal(self):
        v = scheduleform.form_values(self._row(
            "weekly", '{"at": "07:00", "days": [4, "x", 9, null, 1]}'))
        self.assertEqual(v["days"], [1, 4])

    def test_an_unknown_catch_up_becomes_once(self):
        v = scheduleform.form_values(self._row("daily", '{"at": "07:00"}',
                                               catch_up="bogus"))
        self.assertEqual(v["catch_up"], "once")

    def test_an_unknown_mode_keeps_the_default(self):
        v = scheduleform.form_values(self._row("fortnightly", "{}"))
        self.assertEqual(v["mode"], "interval")

    # -- labels and previews --------------------------------------------------
    def test_catch_up_labels_round_trip(self):
        for key, label in scheduleform.CATCH_UP_LABELS.items():
            with self.subTest(key=key):
                self.assertEqual(scheduleform.catch_up_from_label(label), key)

    def test_an_unknown_catch_up_label_means_once(self):
        # The gentlest reading: neither drops missed runs nor floods the queue.
        self.assertEqual(scheduleform.catch_up_from_label("??"), "once")

    def test_day_names_are_the_scheduling_modules(self):
        # One copy: the Tk dialog used to carry its own tuple.
        from ryos import scheduling
        self.assertIs(scheduleform.DAY_NAMES, scheduling._DAY_NAMES)

    def test_a_bad_spec_previews_nothing(self):
        self.assertEqual(scheduleform.preview_lines("daily", None), [])

    def test_a_good_spec_previews_the_requested_count(self):
        from datetime import datetime
        lines = scheduleform.preview_lines(
            "interval", {"minutes": 30}, datetime(2026, 1, 5, 12, 0), 3)
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("Mon 05 Jan"))

    def test_a_bad_spec_is_refused_as_a_warning(self):
        v = scheduleform.check(None)
        self.assertFalse(v.ok)
        self.assertEqual(v.severity, verdict.WARNING)

    def test_a_good_spec_proceeds(self):
        self.assertTrue(scheduleform.check({"minutes": 30}).ok)

    # -- run at login ----------------------------------------------------------
    def test_login_is_offered_for_an_enabled_schedule_on_windows(self):
        self.assertTrue(scheduleform.should_offer_run_at_login(
            enabled=True, platform="win32", startup_enabled=False))

    def test_login_is_not_offered_for_a_disabled_schedule(self):
        self.assertFalse(scheduleform.should_offer_run_at_login(
            enabled=False, platform="win32", startup_enabled=False))

    def test_login_is_not_offered_off_windows(self):
        self.assertFalse(scheduleform.should_offer_run_at_login(
            enabled=True, platform="linux", startup_enabled=False))

    def test_login_is_not_offered_when_already_on(self):
        # Asking someone to turn on what is already on is noise.
        self.assertFalse(scheduleform.should_offer_run_at_login(
            enabled=True, platform="win32", startup_enabled=True))


class TestParamOptions(unittest.TestCase):
    """What the parameter picker offers, shared by both pickers."""

    def test_default_comes_first(self):
        opts = scriptform.param_options("--all", [])
        self.assertEqual(opts, [(scriptform.DEFAULT_OPTION, "Default", "--all")])

    def test_presets_follow_in_order_with_string_keys(self):
        opts = scriptform.param_options("", [(7, "Fast", "--fast"),
                                             (9, "Slow", "--slow")])
        self.assertEqual([o[0] for o in opts],
                         [scriptform.DEFAULT_OPTION, "7", "9"])

    def test_a_label_that_is_its_params_is_shown_once(self):
        opts = scriptform.param_options("", [(1, "--dry", "--dry")])
        self.assertEqual(opts[1], ("1", "--dry", "--dry"))

    def test_a_distinct_label_is_kept(self):
        opts = scriptform.param_options("", [(1, "Fast", "--fast")])
        self.assertEqual(opts[1][1], "Fast")


class TestDocumentedHarnessesAreTracked(unittest.TestCase):
    """Every test harness the docs point people at must be in the repo.

    tests/ is ignored by default in .gitignore, with named files allowlisted
    back in. tests/qt_smoke.py was never added to that list, so for the whole
    of Qt migration phase 2 it existed only on one disk while the docs and a
    dozen commit messages described it as part of the repository. Nothing
    failed, because an ignored file is simply invisible.
    """

    ROOT = Path(__file__).resolve().parents[1]

    def test_every_documented_tests_file_is_allowlisted(self):
        gitignore = (self.ROOT / ".gitignore").read_text(encoding="utf-8")
        allowed = {line.strip()[1:] for line in gitignore.splitlines()
                   if line.strip().startswith("!tests/")}
        docs = ""
        for rel in ("docs/ARCHITECTURE.md", "CLAUDE.md",
                    "docs/archive/qt-migration.md"):
            fp = self.ROOT / rel
            if fp.exists():
                docs += fp.read_text(encoding="utf-8")
        named = set(re.findall(r"tests/[A-Za-z0-9_]+\.(?:py|bat)", docs))
        missing = sorted(n for n in named
                         if (self.ROOT / n).exists() and n not in allowed)
        self.assertEqual(missing, [],
                         f"documented but gitignored: {missing}. Add "
                         f"'!<path>' to the tests/ allowlist in .gitignore.")

    def test_every_smoke_harness_is_allowlisted(self):
        gitignore = (self.ROOT / ".gitignore").read_text(encoding="utf-8")
        for fp in sorted((self.ROOT / "tests").glob("*_smoke.py")):
            with self.subTest(harness=fp.name):
                self.assertIn(f"!tests/{fp.name}", gitignore)


class TestQuickRunBarRules(unittest.TestCase):
    """How the Quick Run bar behaves, shared by the Tk and Qt bars."""

    def test_empty_text_hides_suggestions(self):
        self.assertIsNone(qr_mod.suggestion_query("   "))

    def test_a_name_is_searched_for(self):
        self.assertEqual(qr_mod.suggestion_query("  build "), "build")

    def test_typing_parameters_hides_suggestions(self):
        # A filename list popping up over the parameters would be in the way.
        self.assertIsNone(qr_mod.suggestion_query("build.py --fast"))

    def test_the_indexing_placeholder_is_never_accepted(self):
        self.assertFalse(qr_mod.is_selectable(qr_mod.INDEXING))
        self.assertFalse(qr_mod.is_selectable(""))
        self.assertTrue(qr_mod.is_selectable("tools/build.py"))

    def test_down_from_nothing_selects_the_first(self):
        self.assertEqual(qr_mod.move_selection(None, 5, +1), 0)

    def test_up_from_nothing_selects_the_last(self):
        self.assertEqual(qr_mod.move_selection(None, 5, -1), 4)

    def test_movement_clamps_rather_than_wraps(self):
        self.assertEqual(qr_mod.move_selection(4, 5, +1), 4)
        self.assertEqual(qr_mod.move_selection(0, 5, -1), 0)

    def test_an_empty_list_has_nothing_to_select(self):
        self.assertIsNone(qr_mod.move_selection(None, 0, +1))

    def test_tab_leaves_room_for_parameters(self):
        self.assertEqual(qr_mod.accepted_text("b.py", submit=False), "b.py ")

    def test_return_runs_the_name_as_it_stands(self):
        self.assertEqual(qr_mod.accepted_text("b.py", submit=True), "b.py")

    def test_escape_closes_one_layer_at_a_time(self):
        self.assertEqual(qr_mod.escape_action(True), qr_mod.CLOSE_SUGGESTIONS)
        self.assertEqual(qr_mod.escape_action(False), qr_mod.CLOSE_BAR)

    def test_no_bar_hardcodes_the_placeholder_text(self):
        # It used to be written out in four places in app.py; a reworded
        # placeholder in one of them would become an acceptable "file".
        root = Path(__file__).resolve().parents[1]
        for rel in ("ryos/qtui/quickrun.py",):
            with self.subTest(module=rel):
                src = (root / rel).read_text(encoding="utf-8")
                self.assertNotIn("Indexing files", src)


class TestScheduleRunner(unittest.TestCase):
    """The due-schedule sweep, shared by the Tk app and the Qt bridge."""

    EVERY_HOUR = '{"minutes": 60}'

    def setUp(self):
        self.db = _make_db()
        self.now = datetime.datetime(2026, 9, 23, 12, 0)
        self.past = self.now - datetime.timedelta(minutes=5)
        self.sid = self.db.add("s", "/x/s.py", "", "", "")
        self.launched = []

    def schedule(self, **kw):
        kw.setdefault("script_id", self.sid)
        kind = "pipeline" if "pipeline_id" in kw else "script"
        return self.db.add_schedule(kind, spec_type="interval",
                                    spec=kw.pop("spec", self.EVERY_HOUR),
                                    enabled=True, next_run_at=self.past, **kw)

    def sweep(self, *, full=False, busy=False, exists=True):
        def launch(row):
            if exists:
                self.launched.append(row[0])
            return exists
        return schedule_runner.run_due(
            self.db, self.now, at_capacity=lambda: full,
            running=lambda row: busy, launch=launch)

    def row(self, sched_id):
        return next(r for r in self.db.list_schedules() if r[0] == sched_id)

    def test_fires_once_and_advances(self):
        sched = self.schedule()
        self.assertEqual(self.sweep(), 1)
        self.assertEqual(self.launched, [sched])
        self.assertGreater(datetime.datetime.fromisoformat(self.row(sched)[8]), self.now)
        self.assertEqual(self.sweep(), 0)

    def test_skips_at_capacity_but_still_advances(self):
        sched = self.schedule()
        self.assertEqual(self.sweep(full=True), 0)
        self.assertTrue(self.row(sched)[6])
        self.assertGreater(datetime.datetime.fromisoformat(self.row(sched)[8]), self.now)

    def test_never_stacks_on_a_running_target(self):
        self.schedule()
        self.assertEqual(self.sweep(busy=True), 0)
        self.assertEqual(self.launched, [])

    def test_missing_target_disables(self):
        sched = self.schedule()
        self.sweep(exists=False)
        self.assertFalse(self.row(sched)[6])

    def test_unusable_spec_disables_without_launching(self):
        sched = self.schedule(spec="not json")
        self.assertEqual(self.sweep(), 0)
        self.assertFalse(self.row(sched)[6])

    def test_is_running_matches_by_kind(self):
        job = types.SimpleNamespace(script_id=7, pipeline_id=None)
        self.assertTrue(schedule_runner.is_running((1, "script", 7, None), [job]))
        self.assertFalse(schedule_runner.is_running((1, "pipeline", None, 7), [job]))

    def test_pipeline_name_finds_ungrouped_pipelines(self):
        pid = self.db.create_pipeline("loose", "")
        self.assertEqual(schedule_runner.pipeline_name(self.db, pid), "loose")
        self.assertIsNone(schedule_runner.pipeline_name(self.db, pid + 99))


class TestCardSecondLine(unittest.TestCase):
    """What a card shows under its name, shared by Tk and Qt.

    Found comparing the two side by side: Qt showed the whole path where Tk
    showed it relative to the group's folder, no last-run time, and only a
    pipeline's step count where Tk named the steps.
    """

    def test_path_is_relative_inside_the_base_folder(self):
        from ryos import cardstyle
        base = os.path.join(os.sep, "proj")
        inside = os.path.join(base, "scripts", "build.py")
        outside = os.path.join(os.sep, "elsewhere", "x.py")
        self.assertEqual(cardstyle.display_path(inside, base),
                         os.path.join("scripts", "build.py"))
        self.assertEqual(cardstyle.display_path(outside, base), outside)
        self.assertEqual(cardstyle.display_path(inside, ""), inside)
        self.assertEqual(cardstyle.display_path("", base), "")

    def test_last_run_to_the_minute(self):
        from ryos import cardstyle
        self.assertEqual(cardstyle.last_run_text("2026-09-26T00:19:28"), "2026-09-26 00:19")
        self.assertEqual(cardstyle.last_run_text(None), "")
        self.assertEqual(cardstyle.last_run_text("-"), "")

    def test_steps_summary(self):
        from ryos import cardstyle
        self.assertEqual(cardstyle.steps_summary(["Lint"]), "1 step  ·  Lint")
        self.assertEqual(cardstyle.steps_summary(list("ABCDEF")),
                         "6 steps  ·  A  →  B  →  C  →  D  →  +2 more")
        self.assertEqual(cardstyle.steps_summary([]), f"0 steps  ·  {cardstyle.NO_STEPS}")


class TestFileDropAndCardDetails(unittest.TestCase):
    """Dropped files, card badges, previews and the banner -- shared rules."""

    def test_drop_plan(self):
        base = os.path.join(os.sep, "base")
        inside = os.path.join(base, "a.py")
        outside = os.path.join(os.sep, "else", "b.py")
        folder = os.path.join(base, "dir")
        is_file = lambda p: p != folder                  # noqa: E731
        self.assertEqual(scriptform.plan_file_drop([inside, folder, outside], base, is_file),
                         ([inside], [outside]))
        self.assertEqual(scriptform.plan_file_drop([inside, outside], "", is_file),
                         ([inside, outside], []))

    def test_dropped_script_normalises_the_path(self):
        name, path, _interp = scriptform.dropped_script("C:/tools/build.bat")
        self.assertEqual(name, "build")
        self.assertEqual(path, os.path.normpath("C:/tools/build.bat"))

    def test_outside_notice(self):
        title, text = scriptform.outside_base_notice("G", ["x"] * 12)
        self.assertEqual(title, "Files outside base folder")
        self.assertIn("12 file(s)", text)
        self.assertEqual(text.count("x"), 10)

    def test_the_search_box_offers_quick_run_only_when_it_can(self):
        from ryos import sections
        offered = sections.search_placeholder(True)
        plain = sections.search_placeholder(False)
        self.assertIn("quick-run", offered)
        self.assertNotIn("quick-run", plain)
        self.assertIn("Search", offered)
        self.assertIn("Search", plain)

    def test_badges(self):
        from ryos import cardstyle
        self.assertEqual(cardstyle.script_badges(temp_param=False, scheduled=False), [])
        self.assertEqual(cardstyle.script_badges(temp_param=True, scheduled=True),
                         [cardstyle.TEMP_PARAM_BADGE, cardstyle.SCRIPT_SCHEDULED_BADGE])
        self.assertEqual(cardstyle.pipeline_badges(scheduled=True),
                         [cardstyle.PIPELINE_SCHEDULED_BADGE])
        for badge in (cardstyle.TEMP_PARAM_BADGE, cardstyle.SCRIPT_SCHEDULED_BADGE,
                      cardstyle.PIPELINE_SCHEDULED_BADGE):
            self.assertIn(badge.bg_key, themes.BUILTIN_THEMES["light"])

    def test_preview_rows(self):
        from ryos import cardstyle
        self.assertEqual(cardstyle.script_preview_rows("", "--x"),
                         [("Path", cardstyle.NO_VALUE, True), ("Parameters", "--x", False)])
        steps = [(1, 7, "a", "/a.py", "", "", None, "after"),
                 (2, 8, "b", "/b.py", "", "", "--x", "with")]
        self.assertEqual(cardstyle.pipeline_preview_rows(steps),
                         [("1.", "a", "/a.py", None), ("∥", "b", "/b.py", "--x")])

    def test_banner(self):
        from ryos import sections
        # The folder icon is drawn beside it (qtui/icons.py), not an emoji.
        self.assertEqual(sections.banner_text("C:/x"), "C:/x")
        self.assertIn(sections.NO_BASE_DIR, sections.banner_text(""))


class TestOutputTabOrder(unittest.TestCase):
    """A run's output tab opens right after All, so the newest is in view
    (#31). A pipeline's tab is placed like a script's: its steps are chips
    inside the one tab (PL-08), so there is no step-tab order."""

    @staticmethod
    def opened(keys, key):
        keys = list(keys)
        keys.insert(outputpanel.new_tab_index(keys, key), key)
        return keys

    def test_all_goes_first(self):
        self.assertEqual(outputpanel.new_tab_index([], outputpanel.ALL), 0)
        self.assertEqual(self.opened([], outputpanel.ALL), [outputpanel.ALL])

    def test_new_run_goes_right_after_all(self):
        a = outputpanel.ALL
        self.assertEqual(self.opened([a, "job:1", "job:2"], "job:3"),
                         [a, "job:3", "job:1", "job:2"])

    def test_a_rerun_gets_a_new_tab_in_front(self):
        a = outputpanel.ALL
        # A re-run is a new job, so a new key: the earlier tab stays, shifted.
        self.assertEqual(self.opened([a, "job:1"], "job:2"), [a, "job:2", "job:1"])

    def test_runs_started_together_read_newest_first(self):
        a = outputpanel.ALL
        keys = [a]
        for k in ("job:4", "job:5", "job:6"):
            keys = self.opened(keys, k)
        self.assertEqual(keys, [a, "job:6", "job:5", "job:4"])

    def test_an_open_tab_does_not_move(self):
        self.assertEqual(outputpanel.new_tab_index(
            [outputpanel.ALL, "job:2", "job:1"], "job:1"), 2)

    def test_without_all_it_goes_first(self):
        self.assertEqual(outputpanel.new_tab_index(["job:1"], "job:2"), 0)


class TestOutputPanelRules(unittest.TestCase):
    """The output header's rules, shared by the Tk and Qt panels."""

    def test_folded_summary_with_no_runs(self):
        self.assertEqual(outputpanel.folded_summary(0, 0), "Output")

    def test_folded_summary_with_one_run(self):
        self.assertEqual(outputpanel.folded_summary(1, 0), "Output · 1 run")

    def test_folded_summary_with_several_and_one_failed(self):
        self.assertEqual(outputpanel.folded_summary(3, 1),
                         "Output · 3 runs · 1 failed")

    def test_folded_summary_when_all_failed(self):
        self.assertEqual(outputpanel.folded_summary(2, 2),
                         "Output · 2 runs · 2 failed")

    def test_run_counts_skip_all_and_count_errors_only(self):
        keys = [outputpanel.ALL, "job:1", "job:2", "job:3"]
        outcomes = {"job:1": "ok", "job:2": "error", "job:3": "stopped"}
        self.assertEqual(outputpanel.run_counts(keys, [], outcomes), (3, 1))

    def test_run_counts_keep_a_running_run_whose_tab_was_closed(self):
        self.assertEqual(
            outputpanel.run_counts([outputpanel.ALL], ["job:4"], {}), (1, 0))

    def test_run_counts_after_close_all(self):
        self.assertEqual(
            outputpanel.run_counts([outputpanel.ALL, "job:2"], ["job:2"],
                                   {"job:1": "error"}), (1, 0))

    def test_errors_only_keeps_stderr(self):
        self.assertTrue(outputpanel.shown_when_filtered("stderr", True))
        for tag in (None, "stdout", "info", "ok"):
            self.assertFalse(outputpanel.shown_when_filtered(tag, True))
            self.assertTrue(outputpanel.shown_when_filtered(tag, False))

    def test_errors_only_keeps_pattern_matched_lines(self):
        self.assertTrue(outputpanel.shown_when_filtered("error_line", True))
        self.assertFalse(outputpanel.shown_when_filtered("warning_line", True))
        self.assertTrue(outputpanel.shown_when_filtered("warning_line", False))

    def test_match_label(self):
        self.assertEqual(outputpanel.match_label("", 3, 1), "")
        self.assertEqual(outputpanel.match_label("x", 0, None), "no matches")
        self.assertEqual(outputpanel.match_label("x", 5, None), "0/5")
        self.assertEqual(outputpanel.match_label("x", 5, 1), "2/5")

    def test_tab_menu(self):
        self.assertEqual(outputpanel.tab_menu(outputpanel.ALL),
                         [outputpanel.TAB_COPY, outputpanel.TAB_SAVE])
        self.assertEqual(outputpanel.tab_menu("job:1")[-1], outputpanel.TAB_CLOSE)

    def test_close_all_keeps_all_and_running(self):
        keys = [outputpanel.ALL, "job:1", "job:2", "job:3"]
        self.assertEqual(outputpanel.closable(keys, ["job:2"]), ["job:1", "job:3"])
        self.assertEqual(outputpanel.closable([outputpanel.ALL], []), [])

    def test_close_all_with_nothing_going_empties_all(self):
        self.assertEqual(
            outputpanel.kept_on_close_all(["job:1", "job:1", "job:2"], []),
            [False] * 3)

    def test_close_all_keeps_a_running_runs_lines_in_all(self):
        self.assertEqual(
            outputpanel.kept_on_close_all(
                ["job:1", "job:2", "job:1", "job:2"], ["job:2"]),
            [False, True, False, True])

    def test_close_all_keeps_a_running_run_whose_tab_was_closed(self):
        self.assertEqual(outputpanel.closable([outputpanel.ALL], ["job:3"]), [])
        self.assertEqual(
            outputpanel.kept_on_close_all(["job:1", "job:3", "job:3"], ["job:3"]),
            [False, True, True])

    def test_close_all_drops_lines_of_no_run(self):
        self.assertEqual(
            outputpanel.kept_on_close_all([None, "job:2"], ["job:2"]),
            [False, True])

    def test_saved_status(self):
        self.assertEqual(outputpanel.saved_status("C:/x.txt"), "Saved to C:/x.txt")


class TestRunParams(unittest.TestCase):
    """The card drop-down, the temp-param prompt and ▶+, shared by both cards."""

    def test_no_presets_no_drop_down(self):
        self.assertIsNone(scriptform.card_param_choices("--x", []))

    def test_drop_down_entries_and_selection(self):
        presets = [(1, "fast", "--fast"), (2, "blank", ""), (3, "slow", "--slow")]
        entries, selected = scriptform.card_param_choices("--slow", presets)
        self.assertEqual(entries, [scriptform.NO_PARAMS_LABEL, "--fast", "--slow"])
        self.assertEqual(selected, "--slow")
        # The script's own parameters are offered and selected even when no
        # preset matches them -- they used to be dropped, running it bare.
        entries, selected = scriptform.card_param_choices("--other", presets)
        self.assertEqual(entries, [scriptform.NO_PARAMS_LABEL, "--other", "--fast", "--slow"])
        self.assertEqual(selected, "--other")
        self.assertEqual(scriptform.card_param_choices("", presets)[1],
                         scriptform.NO_PARAMS_LABEL)

    def test_choice_to_params(self):
        self.assertEqual(scriptform.params_from_choice(scriptform.NO_PARAMS_LABEL), "")
        self.assertEqual(scriptform.params_from_choice("--fast"), "--fast")

    def test_temp_param_is_appended_once(self):
        self.assertEqual(scriptform.with_temp_param("--saved", " --once "),
                         "--saved --once")
        self.assertEqual(scriptform.with_temp_param("", "--once"), "--once")
        self.assertEqual(scriptform.with_temp_param("--saved", ""), "--saved")
        self.assertEqual(scriptform.with_temp_param("--saved", None), "--saved")

    def test_saved_line(self):
        self.assertIsNone(scriptform.saved_params_line(""))
        self.assertIn("--x", scriptform.saved_params_line("--x"))

    def test_remember_run_params(self):
        db = _make_db()
        sid = db.add("s", "/s.py", "--old", "py", "G")
        db.replace_param_presets(sid, [("--a", "--a")])
        scriptform.remember_run_params(db, sid, "--new")
        self.assertEqual(db.get(sid)[3], "--new")
        self.assertEqual(db.get(sid)[5], "G")
        self.assertEqual([p[2] for p in db.list_param_presets(sid)], ["--a", "--new"])
        scriptform.remember_run_params(db, sid, "--a")          # already a preset
        self.assertEqual([p[2] for p in db.list_param_presets(sid)], ["--a", "--new"])
        scriptform.remember_run_params(db, 999, "--x")          # gone: no error


class TestScriptFormAdvanced(unittest.TestCase):

    def test_a_blank_form_has_nothing_set_and_stays_closed(self):
        form = scriptform.ScriptForm()
        self.assertEqual(scriptform.advanced_summary(form), "Nothing set")
        self.assertFalse(scriptform.opens_advanced(form))

    def test_everything_set_is_named_in_the_dialogs_order(self):
        form = scriptform.ScriptForm(
            interpreter="python", work_dir="/w",
            env_text="TOKEN=secret\n# a comment\nnot a variable\nB=2",
            detached=True, fail_on_text="boom\n\n",
            fail_on_common=True)
        self.assertEqual(
            scriptform.advanced_summary(form),
            "Interpreter · working folder · 2 environment variables · launcher · "
            "1 failure pattern · common failure patterns")
        self.assertTrue(scriptform.opens_advanced(form))

    def test_counts_are_singular_or_plural_and_the_first_is_capitalised(self):
        form = scriptform.ScriptForm(env_text="A=1", fail_on_text="a\nb")
        self.assertEqual(scriptform.advanced_summary(form),
                         "1 environment variable · 2 failure patterns")
        self.assertEqual(scriptform.advanced_summary(
            scriptform.ScriptForm(detached=True)), "Launcher")

    def test_each_advanced_field_alone_opens_it(self):
        for field, value in (("interpreter", "python"), ("work_dir", "/w"),
                             ("env_text", "A=1"), ("detached", True),
                             ("fail_on_text", "boom"),
                             ("fail_on_common", True)):
            with self.subTest(field=field):
                self.assertTrue(scriptform.opens_advanced(
                    scriptform.ScriptForm(**{field: value})))

    def test_the_visible_fields_do_not_open_it(self):
        for field, value in (("name", "n"), ("path", "/p.py"), ("params", "--x"),
                             ("presets", [("--x", "--x")]), ("group", "G"),
                             ("temp_param", True)):
            with self.subTest(field=field):
                self.assertFalse(scriptform.opens_advanced(
                    scriptform.ScriptForm(**{field: value})))

    def test_the_header_marks_the_fold(self):
        self.assertEqual(scriptform.advanced_header(False), "▸  ADVANCED")
        self.assertEqual(scriptform.advanced_header(True), "▾  ADVANCED")


class TestScriptFormLoadSave(unittest.TestCase):
    """The script dialog's load and save, shared by the Tk and Qt dialogs."""

    def test_blank_form_takes_the_default_group(self):
        self.assertEqual(scriptform.load_form(_make_db(), None, "G"),
                         scriptform.ScriptForm(group="G"))
        self.assertEqual(scriptform.load_form(_make_db(), 999, "G").group, "G")

    def test_round_trip_keeps_every_field(self):
        db = _make_db()
        form = scriptform.ScriptForm(
            name="n", path="/p.py", params="--x", interpreter="python",
            group="G", temp_param=True, detached=True, work_dir="/w",
            env_text="A=1\nB=x=y", presets=[("--x", "--x"), ("fast", "--f")])
        sid = scriptform.save_form(db, None, form)
        self.assertEqual(scriptform.load_form(db, sid), form)
        self.assertEqual(scriptform.save_form(db, sid, form), sid)
        self.assertEqual(scriptform.load_form(db, sid), form)

    def test_save_strips_and_clears(self):
        db = _make_db()
        sid = scriptform.save_form(db, None, scriptform.ScriptForm(
            name=" n ", path=" /p.py ", env_text="A=1"))
        self.assertEqual(db.get(sid)[1:3], ("n", "/p.py"))
        scriptform.save_form(db, sid, scriptform.ScriptForm(name="n", path="/p.py"))
        self.assertFalse(db.get(sid)[7])
        self.assertEqual(scriptform.load_form(db, sid).env_text, "")

    def test_failure_patterns_round_trip(self):
        db = _make_db()
        form = scriptform.ScriptForm(name="n", path="/p.py",
                                     fail_on_text="boom\n^E[0-9]+ ", fail_on_common=True)
        sid = scriptform.save_form(db, None, form)
        self.assertEqual(db.failure_rules(sid), (["boom", "^E[0-9]+ "], True))
        self.assertEqual(scriptform.load_form(db, sid), form)
        scriptform.save_form(db, sid, scriptform.ScriptForm(name="n", path="/p.py"))
        self.assertEqual(db.failure_rules(sid), ([], False))

    def test_relative_field(self):
        base = os.path.join(os.sep, "base")
        inside = os.path.join(base, "sub", "x.py")
        self.assertEqual(scriptform.relative_field(inside, base),
                         os.path.join("sub", "x.py"))
        self.assertEqual(scriptform.relative_field(os.path.join(os.sep, "o", "y.py"),
                                                   base), "y.py")
        self.assertEqual(scriptform.relative_field("", base), "")
        self.assertIsNone(scriptform.relative_under_base(base, base))

    def test_browse_refusal(self):
        base = os.path.join(os.sep, "base")
        self.assertIsNone(scriptform.browse_refusal(os.path.join(base, "a.py"), base))
        self.assertIsNone(scriptform.browse_refusal("/anywhere.py", ""))
        refusal = scriptform.browse_refusal(os.path.join(os.sep, "o.py"), base)
        self.assertEqual(refusal.kind, scriptform.REFUSE)

    def test_small_rules(self):
        self.assertEqual(scriptform.name_from_path("/a/b/tool.py"), "tool")
        self.assertEqual(scriptform.name_from_path(""), "")
        self.assertEqual(scriptform.with_preset([], " --x "), [("--x", "--x")])
        self.assertIsNone(scriptform.with_preset([("--x", "--x")], "--x"))
        self.assertIsNone(scriptform.with_preset([], "  "))


class TestPipelineEditorRules(unittest.TestCase):
    """The editor controls both pipeline editors draw from `pipelinesteps`."""

    def step(self, **kw):
        from ryos.db import FAIL_STOP, TRIGGER_AFTER, WHEN_ALWAYS
        return (1, 7, "s", "/s.py", "", "", kw.get("override"),
                kw.get("trigger", TRIGGER_AFTER), None, "",
                kw.get("on_failure", FAIL_STOP), kw.get("retries", 0),
                kw.get("run_when", WHEN_ALWAYS), 0)

    def test_policy_of_defaults_and_tolerates_old_rows(self):
        from ryos.db import FAIL_STOP, WHEN_ALWAYS
        self.assertEqual(pipelinesteps.policy_of(self.step()[:8]),
                         (FAIL_STOP, 0, WHEN_ALWAYS))
        self.assertEqual(pipelinesteps.policy_of(self.step(on_failure="bogus",
                                                           run_when="bogus")),
                         (FAIL_STOP, 0, WHEN_ALWAYS))

    def test_policy_round_trips_through_the_labels(self):
        from ryos.db import FAIL_CONTINUE, WHEN_ON_SUCCESS
        kw = pipelinesteps.policy_from_labels(
            pipelinesteps.FAIL_LABELS[FAIL_CONTINUE], "4",
            pipelinesteps.WHEN_LABELS[WHEN_ON_SUCCESS])
        self.assertEqual(kw, {"on_failure": FAIL_CONTINUE, "retries": 4,
                              "run_when": WHEN_ON_SUCCESS})
        self.assertEqual(pipelinesteps.policy_from_labels("?", "x", "?")["retries"], 0)

    def test_trigger_toggle(self):
        from ryos.db import TRIGGER_AFTER, TRIGGER_WITH
        after, with_ = self.step(), self.step(trigger=TRIGGER_WITH)
        self.assertEqual(pipelinesteps.trigger_button_label(after), "∥ With Prev")
        self.assertEqual(pipelinesteps.trigger_button_label(with_), "→ After Prev")
        self.assertEqual(pipelinesteps.toggled_trigger(after), TRIGGER_WITH)
        self.assertEqual(pipelinesteps.toggled_trigger(with_), TRIGGER_AFTER)

    def test_presets(self):
        choices = pipelinesteps.preset_choices([(1, "fast", "--fast")])
        self.assertEqual(choices, [pipelinesteps.DEFAULT_PRESET, "--fast"])
        self.assertEqual(pipelinesteps.preset_shown("--fast", choices), "--fast")
        self.assertEqual(pipelinesteps.preset_shown("--gone", choices),
                         pipelinesteps.DEFAULT_PRESET)
        self.assertIsNone(pipelinesteps.override_from_choice(
            pipelinesteps.DEFAULT_PRESET))
        self.assertEqual(pipelinesteps.override_from_choice("--fast"), "--fast")

    def test_add_step_choices_are_the_groups_and_disambiguated(self):
        rows = [(1, "build", "/a/build.py", "", "", "", "", "", "G"),
                (2, "build", "/b/make.py", "", "", "", "", "", "G"),
                (3, "test", "/t.py", "", "", "", "", "", "G"),
                (4, "other", "/o.py", "", "", "", "", "", "H"),
                (5, "loose", "/l.py", "", "", "", "", "", None)]
        self.assertEqual(pipelinesteps.add_step_choices(rows, "G"),
                         {"build  (build.py)": 1, "build  (make.py)": 2, "test": 3})
        self.assertEqual(pipelinesteps.add_step_choices(rows, ""), {"loose": 5})

    def test_labels_cover_every_value(self):
        from ryos.db import (FAIL_CONTINUE, FAIL_STOP, WHEN_ALWAYS,
                             WHEN_ON_FAILURE, WHEN_ON_SUCCESS)
        self.assertEqual(set(pipelinesteps.FAIL_LABELS), {FAIL_STOP, FAIL_CONTINUE})
        self.assertEqual(set(pipelinesteps.WHEN_LABELS),
                         {WHEN_ALWAYS, WHEN_ON_SUCCESS, WHEN_ON_FAILURE})
        # Only the one symbol the list still uses needs explaining.
        self.assertIn("∥", pipelinesteps.LEGEND)


class TestPaletteFor(unittest.TestCase):
    """Theme name + accent -> palette, the same for Tk and Qt."""

    def test_builtins_and_fallbacks(self):
        self.assertEqual(themes.resolve_palette("dark", {}), themes.BUILTIN_THEMES["dark"])
        self.assertEqual(themes.resolve_palette("gone", {}), themes.BUILTIN_THEMES["light"])

    def test_resolve_returns_a_copy(self):
        p = themes.resolve_palette("light", {})
        p["bg"] = "#000000"
        self.assertNotEqual(themes.BUILTIN_THEMES["light"]["bg"], "#000000")

    def test_custom_theme(self):
        seed = dict(themes.SEEDS["dark"], accent="#ff00aa")
        p = themes.resolve_palette("Mine", {"Mine": seed})
        self.assertEqual(p, themes.build_palette(seed))
        self.assertEqual(themes.mode_of("Mine", {"Mine": seed}), "dark")
        self.assertEqual(themes.mode_of("Mine", {}), "light")

    def test_accent_replaces_the_family(self):
        p = themes.palette_for("light", "#3366cc", {})
        for key in ("accent", "btn_mod_bg", "btn_create_bg"):
            self.assertEqual(p[key], "#3366cc")
        self.assertEqual(p["btn_mod_hover"], p["accent2"])
        self.assertNotEqual(p["accent_wash"], themes.BUILTIN_THEMES["light"]["accent_wash"])
        self.assertEqual(themes.palette_for("light", None, {}), themes.BUILTIN_THEMES["light"])

    def test_wash_follows_the_base(self):
        light = themes.palette_for("light", "#3366cc", {})["accent_wash"]
        dark = themes.palette_for("dark", "#3366cc", {})["accent_wash"]
        self.assertGreater(themes._rel_luminance(light), themes._rel_luminance(dark))

    def test_choices_label_clashing_customs(self):
        choices = themes.theme_choices({"Dark": dict(themes.SEEDS["dark"])})
        labels = [label for _id, label in choices]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertIn(("Dark", "Dark (custom)"), choices)


class TestAppearanceRules(unittest.TestCase):
    """What the Appearance tab shows and writes, shared by Tk and Qt."""

    def test_seed_and_accent_shown(self):
        mine = dict(themes.SEEDS["dark"], accent="#ff00aa")
        customs = {"Mine": mine}
        self.assertEqual(themeform.current_seed("Mine", customs), mine)
        self.assertEqual(themeform.current_seed("gone", customs), themes.SEEDS["light"])
        self.assertEqual(themeform.accent_shown("Mine", None, customs), "#ff00aa")
        self.assertEqual(themeform.accent_shown("Mine", "#010203", customs), "#010203")
        self.assertEqual(themeform.accent_shown("dark", None, {}),
                         themes.BUILTIN_THEMES["dark"]["accent"])

    def test_names(self):
        taken = themeform.taken_names({"Mine": {}}, exclude=None)
        self.assertIn("Light", taken)
        self.assertIn("Mine", taken)
        self.assertNotIn("Mine", themeform.taken_names({"Mine": {}}, exclude="Mine"))
        self.assertEqual(themeform.unique_theme_name("mine", {"Mine"}), "mine (2)")
        self.assertEqual(themeform.unique_theme_name("  ", set()), "Imported theme")

    def test_save_rename_delete_on_disk(self):
        d = tempfile.mkdtemp()
        seed = dict(themes.SEEDS["dark"])
        self.assertEqual(set(themeform.save_theme(d, "A", seed)), {"A"})
        self.assertEqual(set(themeform.save_theme(d, "B", seed, replacing="A")), {"B"})
        self.assertEqual(set(themeform.save_theme(d, "B", seed, replacing="B")), {"B"})
        self.assertEqual(themeform.delete_theme(d, "B"), {})
        self.assertIn("“B”", themeform.delete_prompt("B")[1])


class TestAllViewAndLastGroup(unittest.TestCase):
    """The All view's blocks, and which group opens -- shared by Tk and Qt."""

    def test_blocks(self):
        from ryos import sections
        self.assertEqual(sections.all_view_groups(["A", "b"], True),
                         [("A", "A"), ("b", "B"), ("", "OTHER")])
        self.assertEqual(sections.all_view_groups(["A"], False), [("A", "A")])
        self.assertEqual(sections.all_view_groups([], True), [("", None)])
        self.assertEqual(sections.all_view_groups([], False), [])

    def test_empty_message_names_the_button(self):
        from ryos import sections
        self.assertIn(f"'{sections.ADD_SCRIPT_LABEL}'", sections.ALL_EMPTY)

    def test_initial_group(self):
        s = {"remember_last_group": True, "last_group": "B"}
        self.assertEqual(grouping.initial_group(s, ["A", "B"]), "B")
        self.assertEqual(grouping.initial_group(s, ["A"]), "A")      # gone
        self.assertEqual(grouping.initial_group(dict(s, remember_last_group=False),
                                                ["A", "B"]), "A")
        self.assertIsNone(grouping.initial_group(s, []))

    def test_remember_group(self):
        s = {"remember_last_group": True}
        grouping.remember_group(s, "B")
        self.assertEqual(s["last_group"], "B")
        grouping.remember_group(s, None)                  # the All view
        self.assertIsNone(s["last_group"])
        off = {"remember_last_group": False, "last_group": "X"}
        grouping.remember_group(off, "B")
        self.assertEqual(off["last_group"], "X")


class TestSections(unittest.TestCase):
    """Which cards go in which section, shared by the Tk and Qt pages."""

    RECS = [{"id": 1, "kind": "script", "favorite": True},
            {"id": 2, "kind": "pipeline", "favorite": False},
            {"id": 3, "kind": "script", "favorite": False},
            {"id": 4, "kind": "pipeline", "favorite": True}]

    def ids(self, recs):
        return [(r["kind"], r["id"]) for r in recs]

    def test_split(self):
        from ryos import sections
        out = sections.split(self.RECS)
        self.assertEqual(self.ids(out[sections.FAVORITES]),
                         [("pipeline", 4), ("script", 1)])
        self.assertEqual(self.ids(out[sections.PIPELINES]),
                         [("pipeline", 2), ("pipeline", 4)])
        self.assertEqual(self.ids(out[sections.SCRIPTS]),
                         [("script", 1), ("script", 3)])

    def test_missing_kind_is_a_script(self):
        from ryos import sections
        self.assertEqual(len(sections.split([{"id": 9}])[sections.SCRIPTS]), 1)

    def test_every_section_has_words(self):
        from ryos import sections
        for key in (sections.RUNNING, *sections.ORDER):
            self.assertIn(key, sections.LABELS)
            self.assertIn(key, sections.EMPTY)
        self.assertEqual(sections.header_text(sections.SCRIPTS, True), "▸  SCRIPTS")
        self.assertEqual(sections.header_text(sections.SCRIPTS, False), "▾  SCRIPTS")

    def test_collapse_state(self):
        from ryos import sections
        c = sections.CollapseState()
        self.assertFalse(c.is_collapsed("G", sections.SCRIPTS))
        self.assertTrue(c.toggle("G", sections.SCRIPTS))
        self.assertTrue(c.is_collapsed("G", sections.SCRIPTS))
        self.assertFalse(c.is_collapsed("H", sections.SCRIPTS))
        self.assertFalse(c.toggle("G", sections.SCRIPTS))
        c.toggle("G", sections.PIPELINES)
        c.forget("G")
        self.assertFalse(c.is_collapsed("G", sections.PIPELINES))


class TestWindowPlacement(unittest.TestCase):
    """Where the main window opens -- every branch Tk's inline code had."""

    A, B = (0, 0, 1000, 800), (1000, 0, 900, 800)

    def place(self, settings, target):
        from ryos import screens
        return screens.initial_geometry(
            settings, size=(540, 640), target=target,
            work_area_at=lambda x, y: self.A if x < 1000 else self.B)

    def test_no_target_restores_saved_as_is(self):
        s = {"window_geometry": "540x640+100+50"}
        self.assertEqual(self.place(s, None), "540x640+100+50")

    def test_no_target_and_nothing_saved_leaves_it(self):
        self.assertIsNone(self.place({}, None))

    def test_no_target_while_snapping_leaves_it_to_the_snap(self):
        s = {"window_geometry": "540x640+100+50", "snap_corner": "top-left"}
        self.assertIsNone(self.place(s, None))

    def test_saved_moves_to_the_target_monitor(self):
        s = {"window_geometry": "540x640+100+50"}
        self.assertEqual(self.place(s, self.B), "540x640+1100+50")

    def test_nothing_saved_centres_on_the_target(self):
        self.assertEqual(self.place({}, self.B), "540x640+1180+80")

    def test_not_remembering_ignores_the_saved_one(self):
        s = {"window_geometry": "540x640+100+50", "remember_window_geometry": False}
        self.assertEqual(self.place(s, self.B), "540x640+1180+80")
        self.assertIsNone(self.place(s, None))

    def test_snapping_only_puts_it_on_the_target_monitor(self):
        s = {"window_geometry": "540x640+100+50", "snap_corner": "bottom-left"}
        self.assertEqual(self.place(s, self.B), "540x640+1000+0")

    def test_snap_corner_none_is_no_snap(self):
        from ryos import screens
        self.assertEqual(screens.snapping({"snap_corner": "none"}), "")
        self.assertEqual(screens.snapping({}), "")
        s = {"window_geometry": "540x640+100+50", "snap_corner": "none"}
        self.assertEqual(self.place(s, self.B), "540x640+1100+50")

    def test_follows_cursor(self):
        from ryos import screens
        self.assertTrue(screens.follows_cursor({}, False))
        self.assertFalse(screens.follows_cursor({}, True))
        self.assertFalse(screens.follows_cursor({"open_on_cursor_monitor": False}, False))

    def test_snap_position(self):
        from ryos import screens
        self.assertEqual(screens.snap_position("top-left", 540, 640, self.B), (1010, 10))
        self.assertEqual(screens.snap_position("bottom-right", 540, 640, self.B),
                         (1350, 150))

    def test_geometry_strings(self):
        from ryos import screens
        self.assertEqual(screens.parse_geometry("540x640+-1920+5"), (540, 640, -1920, 5))
        self.assertIsNone(screens.parse_geometry("540x640"))
        self.assertEqual(screens.format_geometry(1, 2, -3, 4), "1x2+-3+4")


class TestUpdateStatus(unittest.TestCase):
    """What an update-check result means, shared by the Tk and Qt banners."""

    def test_statuses(self):
        from ryos import notifications as n
        self.assertEqual(n.update_status(None, "1.2.3"), (n.UNREACHABLE, "", ""))
        self.assertEqual(n.update_status(("v1.2.4", "u"), "1.2.3"), (n.NEWER, "v1.2.4", "u"))
        self.assertEqual(n.update_status(("v1.2.3", "u"), "1.2.3")[0], n.CURRENT)
        self.assertEqual(n.update_status(("v1.2.2", "u"), "1.2.3")[0], n.CURRENT)
        self.assertEqual(n.update_status(("v1.10.0", "u"), "1.9.9")[0], n.NEWER)

    def test_a_release_candidate_sees_its_final_as_newer(self):
        from ryos import notifications as n
        self.assertEqual(n.update_status(("v2.3.1", "u"), "2.3.1-rc1")[0], n.NEWER)
        self.assertEqual(n.update_status(("v2.3.0", "u"), "2.3.1-rc1")[0], n.CURRENT)
        self.assertEqual(n.update_status(("v2.3.1-rc2", "u"), "2.3.1")[0], n.CURRENT)

    def test_unparseable_tag_is_never_newer(self):
        from ryos import notifications as n
        self.assertEqual(n.update_status(("nightly", "u"), "1.0.0")[0], n.CURRENT)

    def test_wording(self):
        from ryos import notifications as n
        self.assertEqual(n.up_to_date_notice("1.2.3"),
                         ("Up to date", "You are running the latest version (1.2.3)."))
        self.assertIn("v2.0.0", n.banner_text("v2.0.0", "1.0.0"))
        self.assertIn("you have v1.0.0", n.banner_text("v2.0.0", "1.0.0"))

    def test_the_banner_names_this_downloads_zip(self):
        from ryos import notifications as n
        self.assertIn("get RYOS-agent.zip", n.banner_text("v2.0.0", "1.0.0", "RYOS-agent.zip"))
        self.assertNotIn("get", n.banner_text("v2.0.0", "1.0.0"))

    def test_version_check_wording(self):
        from ryos import notifications as n
        newer = n.version_check_text(n.NEWER, "v2.3.1", "https://x/r", "2.3.0", "RYOS-agent.zip")
        self.assertEqual(newer, "RYOS 2.3.1 is out (you have 2.3.0). "
                                "Download RYOS-agent.zip from https://x/r")
        self.assertIn("Up to date", n.version_check_text(n.CURRENT, "v2.3.0", "u", "2.3.0", "z"))
        self.assertIn("GitHub", n.version_check_text(n.UNREACHABLE, "", "", "2.3.0", "z"))


class TestReleaseZipChecks(unittest.TestCase):
    """build_release.problems_in: what each download must and must not hold.
    A check that passes a broken zip would publish it."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import build_release
        self.check = build_release.problems_in

    def test_good_downloads_pass(self):
        self.assertEqual(self.check("RYOS-windows.zip",
                                    ["RYOS.exe", "ryos-cli.exe",
                                     "lib/PySide6/Qt6Core.dll"]), [])
        self.assertEqual(self.check("RYOS-portable.zip",
                                    ["pyproject.toml", "run.bat", "install_uv.bat",
                                     "icon.ico", "ryos/__init__.py"]), [])

    def test_broken_downloads_fail(self):
        self.assertTrue(self.check("RYOS-windows.zip", ["RYOS.exe"]))
        self.assertTrue(self.check("RYOS-windows.zip", ["ryos-cli.exe"]))
        self.assertTrue(self.check("RYOS-portable.zip",
                                   ["pyproject.toml", "run.bat", "install_uv.bat", "icon.ico",
                                    "ryos/__init__.py", "ryos/__pycache__/db.pyc"]))

    def test_a_leftover_mcp_sdk_is_reported(self):
        self.assertEqual(self.check("RYOS-windows.zip",
                                    ["RYOS.exe", "ryos-cli.exe", "lib/mcp/__init__.pyc"]),
                         ["the MCP SDK is in the build"])

    def test_each_frozen_zip_carries_the_release_key_and_no_test_mark(self):
        import marshal

        import build_release
        from ryos import buildinfo
        test_key = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"

        def reader(text):
            entries = {build_release.BUILD_INFO_ENTRY: b"\0" * 16 + marshal.dumps(
                compile(text, "_build_info.py", "exec"))}
            return entries.__getitem__

        good = reader(buildinfo.build_info_source("windows", "1a2b3c4",
                                                  buildinfo.RELEASE_PUBLIC_KEY))
        check = build_release.release_key_problems
        self.assertEqual(check("RYOS-windows.zip", good), [])
        self.assertEqual(check("RYOS-windows.zip",
                               reader(buildinfo.build_info_source("windows", None, test_key))),
                         ["it does not carry the release key"])
        self.assertEqual(
            check("RYOS-windows.zip", reader(buildinfo.build_info_source(
                "windows", None, test_key, test_updates=True))),
            ["it does not carry the release key", "it is a test build (TEST_UPDATES)"])
        marked = reader(buildinfo.build_info_source("windows", None,
                                                    buildinfo.RELEASE_PUBLIC_KEY)
                        + "TEST_UPDATES = True\n")
        self.assertEqual(check("RYOS-windows.zip", marked),
                         ["it is a test build (TEST_UPDATES)"])
        self.assertEqual(check("RYOS-windows.zip", {}.__getitem__),
                         [f"no {build_release.BUILD_INFO_ENTRY}, so its release key "
                          "cannot be checked"])
        self.assertEqual(check("RYOS-portable.zip", {}.__getitem__), [])

    def test_the_windows_build_carries_no_cryptography(self):
        good = ["RYOS.exe", "ryos-cli.exe", "lib/PySide6/Qt6Core.dll"]
        self.assertEqual(self.check("RYOS-windows.zip",
                                    good + ["lib/cryptography/__init__.pyc"]),
                         ["cryptography is in the build"])


def _build_release():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import build_release
    return build_release


class TestPortableZip(unittest.TestCase):
    """build_release.zip_portable zips HEAD's own bytes, not the working tree."""

    def git(self, *args: str) -> bytes:
        done = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false",
                               *args], cwd=self.root, capture_output=True, env=self.env)
        if done.returncode != 0:
            raise AssertionError(done.stderr.decode("utf-8", "replace"))
        return done.stdout

    def setUp(self):
        self.br = _build_release()
        self.root = Path(tempfile.mkdtemp(prefix="ryos-portable-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.env = dict(os.environ, GIT_AUTHOR_NAME="Tester", GIT_AUTHOR_EMAIL="t@example.com",
                        GIT_COMMITTER_NAME="Tester", GIT_COMMITTER_EMAIL="t@example.com",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "-b", "main")
        files = {"ryos/__init__.py": b"__version__ = '1'\n", "ryos/a.py": b"a = 1\nb = 2\n",
                 "pyproject.toml": b"[project]\nname = 'ryos'\n", "run.bat": b"uv run ryos\n",
                 "install_uv.bat": b"echo uv\n", "icon.ico": b"\x00\x01\r\n\x02"}
        for name, body in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(body)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "first")
        (self.root / "ryos" / "a.py").write_bytes(b"a = 1\r\nb = 2\r\n")
        (self.root / "ryos" / "untracked.py").write_bytes(b"x = 1\n")
        (self.root / "ryos" / "__pycache__").mkdir()
        (self.root / "ryos" / "__pycache__" / "a.cpython-313.pyc").write_bytes(b"pyc")
        (self.root / "ryos" / "_build_info.py").write_bytes(b"VARIANT = 'x'\n")
        self.patch = mock.patch.object(self.br, "ROOT", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.out = Path(tempfile.mkdtemp(prefix="ryos-portable-out-"))
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)

    def build(self, name: str = "RYOS-portable.zip") -> Path:
        target = self.out / name
        self.br.zip_portable(target)
        return target

    def test_the_zip_is_the_commit_not_the_working_tree(self):
        import zipfile
        tracked = self.git("ls-tree", "-r", "--name-only", "HEAD", "--", "ryos").decode().split()
        want = sorted(tracked + list(self.br.PORTABLE_FILES))
        with zipfile.ZipFile(self.build()) as z:
            self.assertEqual(sorted(z.namelist()), want)
            for name in z.namelist():
                with self.subTest(name=name):
                    self.assertEqual(z.read(name), self.git("cat-file", "blob", f"HEAD:{name}"))
            self.assertEqual(z.read("ryos/a.py"), b"a = 1\nb = 2\n")
            self.assertEqual(z.read("icon.ico"), b"\x00\x01\r\n\x02")

    def test_the_same_commit_zips_to_the_same_bytes(self):
        import hashlib
        first = hashlib.sha256(self.build("one.zip").read_bytes()).hexdigest()
        later = time.time() + 7200
        for p in self.root.rglob("*"):
            if p.is_file() and ".git" not in p.parts:
                os.utime(p, (later, later))
        second = hashlib.sha256(self.build("two.zip").read_bytes()).hexdigest()
        self.assertEqual(first, second)

    def test_pycache_and_build_info_are_left_out(self):
        import zipfile
        with zipfile.ZipFile(self.build()) as z:
            names = z.namelist()
        self.assertFalse([n for n in names if "__pycache__" in n or n.endswith("_build_info.py")])
        self.assertNotIn("ryos/untracked.py", names)
        self.assertEqual(self.br.problems_in("RYOS-portable.zip", names), [])


class TestReleaseStamp(unittest.TestCase):
    """release_check's pass stamp: written only for a clean run on an unmoved HEAD."""

    HEAD = "a" * 40
    SUMS = "b" * 64
    SIG = "e" * 64
    RELEASE_CHECK = Path(__file__).resolve().parent / "release_check.py"

    def setUp(self):
        self.br = _build_release()

    def stamp(self, results, head=HEAD, sums=SUMS, head_after=HEAD, sums_after=SUMS,
              sig=SIG, sig_after=SIG):
        return self.br.stamp_for(results, head, sums, head_after, sums_after, "3.13.5",
                                 sig=sig, sig_after=sig_after)

    def test_a_clean_run_stamps_head_sums_signature_and_counts(self):
        text = self.stamp([("zips", "PASS", ""), ("launch_visible", "SKIP", "one monitor"),
                           ("portable", "PASS", "")])
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\r", text)
        self.assertEqual(json.loads(text), {"head": self.HEAD, "sha256sums": self.SUMS,
                                            "sha256sums_sig": self.SIG,
                                            "passed": 2, "skipped": 1, "python": "3.13.5"})

    def test_no_stamp_without_a_signature_or_with_a_moved_one(self):
        self.assertIsNone(self.stamp([("zips", "PASS", "")], sig="", sig_after=""))
        self.assertIsNone(self.stamp([("zips", "PASS", "")], sig_after="f" * 64))

    def test_stamp_for_needs_the_signature(self):
        with self.assertRaises(TypeError):
            self.br.stamp_for([("zips", "PASS", "")], self.HEAD, self.SUMS, self.HEAD,
                              self.SUMS, "3.13.5")

    def test_sig_digest(self):
        import hashlib
        dist = Path(tempfile.mkdtemp(prefix="ryos-stamp-"))
        self.addCleanup(shutil.rmtree, dist, ignore_errors=True)
        self.assertEqual(self.br.sig_digest(dist), "")
        (dist / "SHA256SUMS.txt.sig").write_bytes(b"sig\n")
        self.assertEqual(self.br.sig_digest(dist), hashlib.sha256(b"sig\n").hexdigest())

    def test_release_check_binds_the_signature_before_and_after_the_run(self):
        tree = ast.parse(self.RELEASE_CHECK.read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and node.func.attr == "stamp_for"]
        self.assertEqual(len(calls), 1)
        keywords = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
        self.assertEqual(set(keywords), {"sig", "sig_after"})
        self.assertIn("sig_digest", keywords["sig_after"])

    def test_no_stamp_for_a_failure_or_a_moved_head_or_sums(self):
        self.assertIsNone(self.stamp([("zips", "PASS", ""), ("portable", "FAIL", "differs")]))
        self.assertIsNone(self.stamp([("zips", "PASS", "")], head_after="c" * 40))
        self.assertIsNone(self.stamp([("zips", "PASS", "")], sums_after="d" * 64))
        self.assertIsNone(self.stamp([("zips", "PASS", "")], head="", head_after=""))
        self.assertIsNone(self.stamp([("zips", "PASS", "")], sums="", sums_after=""))

    def test_a_skipped_signature_never_stamps(self):
        self.assertIsNone(self.stamp([("zips", "PASS", ""),
                                      ("signature", "SKIP", "needs Vu's signature"),
                                      ("portable", "PASS", "")]))
        text = self.stamp([("zips", "PASS", ""), ("signature", "PASS", ""),
                           ("launch_visible", "SKIP", "one monitor")])
        self.assertEqual(json.loads(text)["passed"], 2)
        self.assertEqual(json.loads(text)["skipped"], 1)

    def test_clear_stamp_and_sums_digest(self):
        import hashlib
        dist = Path(tempfile.mkdtemp(prefix="ryos-stamp-"))
        self.addCleanup(shutil.rmtree, dist, ignore_errors=True)
        self.br.clear_stamp(dist)
        (dist / self.br.STAMP).write_text("{}\n", encoding="utf-8")
        self.br.clear_stamp(dist)
        self.assertFalse((dist / self.br.STAMP).exists())
        self.assertEqual(self.br.sums_digest(dist), "")
        (dist / "SHA256SUMS.txt").write_bytes(b"00  RYOS-agent.zip\n")
        self.assertEqual(self.br.sums_digest(dist),
                         hashlib.sha256(b"00  RYOS-agent.zip\n").hexdigest())


class TestReleaseChecksPython(unittest.TestCase):
    """release_check refuses at once on a Python other than the builds'."""

    BUILT = bytes.fromhex("f30d0d0a")
    OTHER = bytes.fromhex("2b0e0d0a")

    def setUp(self):
        self.br = _build_release()
        self.dist = Path(tempfile.mkdtemp(prefix="ryos-python-"))
        self.addCleanup(shutil.rmtree, self.dist, ignore_errors=True)

    def frozen(self, name: str, dll: str | None = "python313.dll") -> None:
        import zipfile
        with zipfile.ZipFile(self.dist / name, "w") as z:
            z.writestr(self.br.BUILD_INFO_ENTRY, self.BUILT + b"\0" * 12)
            z.writestr("ryos-cli.exe", b"MZ")
            z.writestr("python3.dll", b"dll")
            if dll:
                z.writestr(dll, b"dll")

    def test_another_python_is_refused_and_the_right_one_named(self):
        self.frozen("RYOS-windows.zip")
        said = self.br.python_refusal(self.dist, magic=self.OTHER, running="3.14.5")
        self.assertIsNotNone(said)
        self.assertIn("3.13", said)
        self.assertIn("3.14.5", said)
        self.assertIn("uv run --python 3.13 python tests/release_check.py", said)

    def test_the_builds_python_is_accepted(self):
        self.frozen("RYOS-windows.zip")
        self.assertIsNone(self.br.python_refusal(self.dist, magic=self.BUILT, running="3.13.5"))

    def test_no_zips_is_left_to_the_zips_case(self):
        self.assertIsNone(self.br.python_refusal(self.dist, magic=self.OTHER, running="3.14.5"))
        import zipfile
        with zipfile.ZipFile(self.dist / "RYOS-portable.zip", "w") as z:
            z.writestr("ryos/__init__.py", "")
        self.assertIsNone(self.br.python_refusal(self.dist, magic=self.OTHER, running="3.14.5"))

    def test_without_a_python_dll_it_says_another_python(self):
        self.frozen("RYOS-windows.zip", dll=None)
        said = self.br.python_refusal(self.dist, magic=self.OTHER, running="3.14.5")
        self.assertIn("another Python", said)
        self.assertIn("3.14.5", said)


class TestBuildInfo(unittest.TestCase):
    """Which download this RYOS is (ryos/buildinfo.py)."""

    def test_release_key_comes_only_from_the_build(self):
        from ryos import buildinfo
        key = "ab" * 32
        with mock.patch.dict(sys.modules, {"ryos._build_info": None}):
            self.assertIsNone(buildinfo.release_key())
        for fake, want in (
                (types.SimpleNamespace(VARIANT="windows", RELEASE_KEY=key), bytes.fromhex(key)),
                (types.SimpleNamespace(VARIANT="agent", RELEASE_KEY=key), None),
                (types.SimpleNamespace(VARIANT="windows"), None),
                (types.SimpleNamespace(VARIANT="portable", RELEASE_KEY=key), None),
                (types.SimpleNamespace(VARIANT="odd", RELEASE_KEY=key), None),
                (types.SimpleNamespace(VARIANT="windows", RELEASE_KEY=key.upper()), None),
                (types.SimpleNamespace(VARIANT="windows", RELEASE_KEY=key[:-2]), None),
                (types.SimpleNamespace(VARIANT="windows", RELEASE_KEY=bytes.fromhex(key)), None)):
            with self.subTest(fake=fake), \
                    mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
                self.assertEqual(buildinfo.release_key(), want)
        with mock.patch.dict(sys.modules, {"ryos._build_info": None}), \
                mock.patch.dict(os.environ, {"RYOS_RELEASE_KEY": key}):
            self.assertIsNone(buildinfo.release_key())
        self.assertNotIn("RELEASE_KEY", buildinfo.build_info_source("windows", "1a2b3c4"))

    def test_a_build_carries_the_release_key_the_project_publishes(self):
        from ryos import buildinfo
        text = buildinfo.build_info_source("windows", "1a2b3c4", buildinfo.RELEASE_PUBLIC_KEY)
        namespace = {}
        exec(text, namespace)
        self.assertEqual(namespace["RELEASE_KEY"], buildinfo.RELEASE_PUBLIC_KEY)
        fake = types.SimpleNamespace(**{k: namespace[k] for k in ("VARIANT", "RELEASE_KEY")})
        with mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
            self.assertEqual(buildinfo.release_key(),
                             bytes.fromhex(buildinfo.RELEASE_PUBLIC_KEY))
        self.assertEqual(len(bytes.fromhex(buildinfo.RELEASE_PUBLIC_KEY)), 32)
        for bad in ("", "ab" * 31, "AB" * 32, "zz" * 32):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                buildinfo.build_info_source("windows", None, bad)

    def test_test_updates_only_in_a_marked_build(self):
        from ryos import buildinfo
        fake = types.SimpleNamespace(VARIANT="windows", TEST_UPDATES=True)
        with mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
            self.assertTrue(buildinfo.test_updates())
        for fake in (types.SimpleNamespace(VARIANT="windows"),
                     types.SimpleNamespace(VARIANT="portable", TEST_UPDATES=True),
                     types.SimpleNamespace(VARIANT="windows", TEST_UPDATES="1"),
                     types.SimpleNamespace(VARIANT="windows", TEST_UPDATES=1)):
            with self.subTest(fake=fake), \
                    mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
                self.assertFalse(buildinfo.test_updates())
        with mock.patch.dict(sys.modules, {"ryos._build_info": None}):
            self.assertFalse(buildinfo.test_updates())

    def test_the_test_releases_source_needs_the_mark_and_loopback(self):
        from ryos import buildinfo
        marked = types.SimpleNamespace(VARIANT="windows", TEST_UPDATES=True)
        unmarked = types.SimpleNamespace(VARIANT="windows")
        good = "http://127.0.0.1:8123/releases"

        def source(fake, url):
            with mock.patch.dict(sys.modules, {"ryos._build_info": fake}), \
                    mock.patch.dict(os.environ, {buildinfo.TEST_RELEASES_ENV: url}):
                return buildinfo.test_releases_api()

        self.assertEqual(source(marked, good), good)
        self.assertEqual(source(marked, good + "/"), good)
        self.assertIsNone(source(unmarked, good))
        self.assertIsNone(source(None, good))
        for bad in ("https://127.0.0.1:8123/releases", "http://localhost:8123/releases",
                    "http://127.0.0.1:1@evil/", "http://127.0.0.1/releases",
                    "http://127.0.0.1:8123/releases?x=1", ""):
            with self.subTest(bad=bad):
                self.assertIsNone(source(marked, bad))
        with mock.patch.dict(sys.modules, {"ryos._build_info": marked}), \
                mock.patch.dict(os.environ):
            os.environ.pop(buildinfo.TEST_RELEASES_ENV, None)
            self.assertIsNone(buildinfo.test_releases_api())

    def test_a_test_build_never_carries_the_release_key(self):
        from ryos import buildinfo
        test_key = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
        for key in (buildinfo.RELEASE_PUBLIC_KEY, None):
            with self.subTest(key=key), self.assertRaises(ValueError):
                buildinfo.build_info_source("windows", "1a2b3c4", key, test_updates=True)
        text = buildinfo.build_info_source("windows", "1a2b3c4", test_key, test_updates=True)
        self.assertIn("TEST_UPDATES = True", text)
        namespace: dict = {}
        exec(text, namespace)
        self.assertIs(namespace["TEST_UPDATES"], True)
        self.assertEqual(namespace["RELEASE_KEY"], test_key)
        self.assertNotIn("TEST_UPDATES",
                         buildinfo.build_info_source("windows", "1a2b3c4", test_key))
        self.assertNotIn("TEST_UPDATES", buildinfo.build_info_source(
            "windows", "1a2b3c4", buildinfo.RELEASE_PUBLIC_KEY))

    def test_setup_never_marks_a_test_build(self):
        source = (Path(__file__).resolve().parents[1] / "setup_cxfreeze.py").read_text(
            encoding="utf-8")
        self.assertNotIn("test_updates", source)
        self.assertNotIn("TEST_UPDATES", source)

    def test_setup_embeds_the_release_key(self):
        source = (Path(__file__).resolve().parents[1] / "setup_cxfreeze.py").read_text(
            encoding="utf-8")
        self.assertIn("buildinfo.RELEASE_PUBLIC_KEY", source)

    def test_from_source_without_a_builds_file(self):
        from ryos import buildinfo
        with mock.patch.dict(sys.modules, {"ryos._build_info": None}):
            self.assertEqual(buildinfo.variant(), buildinfo.PORTABLE)
            self.assertEqual(buildinfo.describe(), "from source")
            self.assertEqual(buildinfo.download_name(), "RYOS-portable.zip")

    def test_a_builds_file_names_its_variant(self):
        from ryos import buildinfo
        with mock.patch.dict(sys.modules,
                             {"ryos._build_info": types.SimpleNamespace(VARIANT="windows")}):
            self.assertEqual(buildinfo.variant(), buildinfo.WINDOWS)
            self.assertEqual(buildinfo.describe(), "Windows build")
            self.assertEqual(buildinfo.download_name(), "RYOS-windows.zip")
        for unknown in ("odd", "windows-ai", "agent"):
            fake = types.SimpleNamespace(VARIANT=unknown)
            with self.subTest(unknown=unknown), \
                    mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
                self.assertEqual(buildinfo.variant(), buildinfo.PORTABLE)

    def test_each_download_has_its_folder_and_zip(self):
        from ryos import buildinfo
        self.assertEqual(buildinfo.BUILD_FOLDERS, {"windows": "dist/cxfreeze"})
        self.assertEqual(buildinfo.DOWNLOADS, {"windows": "RYOS-windows.zip",
                                               "portable": "RYOS-portable.zip"})

    def test_frozen_builds_refuse_any_python_but_the_pinned_one(self):
        from ryos import buildinfo
        self.assertIsNone(buildinfo.build_python_refusal((3, 14)))
        for other in ((3, 10), (3, 12), (3, 13)):
            with self.subTest(other=other):
                message = buildinfo.build_python_refusal(other)
                self.assertIn("uv run --python 3.14", message)
                self.assertIn("%d.%d" % other, message)

    def test_the_file_a_build_writes(self):
        from ryos import buildinfo
        namespace: dict = {}
        exec(buildinfo.build_info_source(buildinfo.WINDOWS), namespace)
        self.assertEqual(namespace["VARIANT"], "windows")
        self.assertNotIn("COMMIT", namespace)
        with_commit: dict = {}
        exec(buildinfo.build_info_source(buildinfo.WINDOWS, "1a2b3c4-dirty"), with_commit)
        self.assertEqual(with_commit["COMMIT"], "1a2b3c4-dirty")
        for unknown in ("other", "windows-ai", "agent"):
            with self.subTest(unknown=unknown), self.assertRaises(ValueError):
                buildinfo.build_info_source(unknown)
        for bad in ("x; y", "", "1a2b3c", "1A2B3C4"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                buildinfo.build_info_source(buildinfo.WINDOWS, bad)
        # Never in the tree: the build removes it again.
        self.assertFalse((Path(__file__).resolve().parents[1] / "ryos" / "_build_info.py").exists())

    def test_the_bug_report_says_which_download(self):
        from ryos import bugreport
        env = dict(bugreport.environment("2.3.0", frozen=True, os_name="W", python="3",
                                         qt="6", theme="light", layout="normal",
                                         build="Windows build"))
        self.assertEqual(env["RYOS"], "2.3.0 (Windows build)")

    def test_a_build_names_its_commit(self):
        from ryos import buildinfo
        fake = types.SimpleNamespace(VARIANT="windows", COMMIT="1a2b3c4")
        with mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
            self.assertEqual(buildinfo.commit(), "1a2b3c4")
            self.assertEqual(buildinfo.describe_build(),
                             "Windows build, 1a2b3c4")
            self.assertEqual(buildinfo.describe(), "Windows build")
        fake = types.SimpleNamespace(VARIANT="windows", COMMIT="1a2b3c4-dirty")
        with mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
            self.assertEqual(buildinfo.commit(), "1a2b3c4-dirty")
            self.assertEqual(buildinfo.describe_build(),
                             "Windows build, 1a2b3c4-dirty")

    def test_without_a_commit_the_words_are_todays(self):
        from ryos import buildinfo
        with mock.patch.dict(sys.modules, {
                "ryos._build_info": types.SimpleNamespace(VARIANT="windows")}):
            self.assertIsNone(buildinfo.commit())
            self.assertEqual(buildinfo.describe_build(), "Windows build")
        for bad in ("x; y", 123):
            fake = types.SimpleNamespace(VARIANT="windows", COMMIT=bad)
            with self.subTest(bad=bad), mock.patch.dict(
                    sys.modules, {"ryos._build_info": fake}):
                self.assertIsNone(buildinfo.commit())
                self.assertEqual(buildinfo.describe_build(), "Windows build")
        with mock.patch.dict(sys.modules, {"ryos._build_info": None}):
            self.assertIsNone(buildinfo.commit())
            self.assertEqual(buildinfo.describe_build(), "from source")

    def test_git_commit(self):
        from ryos import buildinfo

        def runner(head=("e4ed9f3\n", 0), status=("", 0)):
            def run(cmd, **kw):
                out, rc = head if cmd[1] == "rev-parse" else status
                return types.SimpleNamespace(stdout=out, returncode=rc)
            return run

        def missing(cmd, **kw):
            raise FileNotFoundError("git")

        self.assertIsNone(buildinfo.git_commit(".", run=missing))
        self.assertIsNone(buildinfo.git_commit(".", run=runner(head=("", 128))))
        self.assertIsNone(buildinfo.git_commit(".", run=runner(head=("not a commit", 0))))
        self.assertEqual(buildinfo.git_commit(".", run=runner()), "e4ed9f3")
        self.assertEqual(
            buildinfo.git_commit(".", run=runner(status=(" M ryos/__init__.py\n", 0))),
            "e4ed9f3-dirty")
        self.assertEqual(buildinfo.git_commit(".", run=runner(status=("", 128))),
                         "e4ed9f3")

    def test_the_publisher(self):
        import unicodedata
        from ryos import buildinfo
        self.assertEqual(buildinfo.COMPANY, "Zenitus (Lê Quang Vũ)")
        self.assertEqual(buildinfo.COPYRIGHT, "© 2026 Lê Quang Vũ (Zenitus)")
        for text in (buildinfo.COMPANY, buildinfo.COPYRIGHT):
            self.assertTrue(unicodedata.is_normalized("NFC", text))

    def test_a_missing_or_wrong_publisher_in_the_version_resource_is_named(self):
        from ryos import buildinfo
        good = {"CompanyName": buildinfo.COMPANY, "LegalCopyright": buildinfo.COPYRIGHT,
                "FileVersion": "2.4.0"}
        self.assertEqual(buildinfo.publisher_problems(good), [])
        self.assertEqual(buildinfo.publisher_problems(None), ["no version resource"])
        self.assertEqual(buildinfo.publisher_problems({}), ["no version resource"])
        no_company = {k: v for k, v in good.items() if k != "CompanyName"}
        self.assertEqual(len(buildinfo.publisher_problems(no_company)), 1)
        self.assertIn("CompanyName", buildinfo.publisher_problems(no_company)[0])
        wrong = dict(good, LegalCopyright="(c) someone else")
        self.assertIn("LegalCopyright", buildinfo.publisher_problems(wrong)[0])
        self.assertEqual(len(buildinfo.publisher_problems({"FileVersion": "2.4.0"})), 2)

    def test_the_bug_report_names_the_commit(self):
        from ryos import buildinfo, bugreport
        fake = types.SimpleNamespace(VARIANT="windows", COMMIT="1a2b3c4")
        with mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
            env = dict(bugreport.environment(
                "2.3.1", frozen=True, os_name="W", python="3", qt="6",
                theme="light", layout="normal", build=buildinfo.describe_build()))
        self.assertEqual(env["RYOS"], "2.3.1 (Windows build, 1a2b3c4)")


class TestTrayPolicy(unittest.TestCase):
    """Tray contents and the window's life (traypolicy), drawn by qtui/tray.py."""

    def test_menu_lists_jobs_then_show_and_exit(self):
        keys = [e.key for e in traypolicy.tray_menu([(3, "a"), (7, "b")])]
        self.assertEqual(keys, [traypolicy.job_key(3), traypolicy.job_key(7), None,
                                traypolicy.SHOW, None, traypolicy.EXIT])
        idle = traypolicy.tray_menu([])
        self.assertEqual([e.key for e in idle], [traypolicy.SHOW, None, traypolicy.EXIT])
        self.assertTrue(idle[0].default)

    def test_menu_labels_are_clamped(self):
        entry = traypolicy.tray_menu([(1, "x" * 500)])[0]
        self.assertLessEqual(len(entry.label), traypolicy.MENU_LABEL_MAX)

    def test_job_keys_round_trip(self):
        self.assertEqual(traypolicy.job_from_key(traypolicy.job_key(42)), 42)
        self.assertIsNone(traypolicy.job_from_key(traypolicy.SHOW))
        self.assertIsNone(traypolicy.job_from_key("job:nope"))

    def test_close_without_a_tray_quits(self):
        self.assertEqual(traypolicy.on_close({"close_to_tray": True}, False),
                         traypolicy.QUIT)

    def test_close_with_a_tray(self):
        self.assertEqual(traypolicy.on_close({"close_to_tray": True}, True),
                         traypolicy.HIDE)
        self.assertEqual(traypolicy.on_close({}, True), traypolicy.PROMPT)
        self.assertEqual(traypolicy.on_close({"prompt_close_to_tray": False}, True),
                         traypolicy.QUIT)

    def test_prompt_answers(self):
        s = {}
        self.assertEqual(traypolicy.after_prompt(s, "tray", False),
                         (traypolicy.HIDE, True))
        self.assertEqual(s, {"close_to_tray": True, "prompt_close_to_tray": False})
        s = {}
        self.assertEqual(traypolicy.after_prompt(s, "quit", False), (traypolicy.QUIT, False))
        self.assertEqual(s, {})
        self.assertEqual(traypolicy.after_prompt(s, "quit", True), (traypolicy.QUIT, True))
        self.assertFalse(s["prompt_close_to_tray"])

    def test_cancel_never_quits_or_saves(self):
        s = {}
        self.assertEqual(traypolicy.after_prompt(s, "cancel", True),
                         (traypolicy.NOTHING, False))
        # As in Tk: "don't ask" still sticks in memory, saved at the next quit.
        self.assertFalse(s["prompt_close_to_tray"])

    def test_minimize_and_start(self):
        self.assertEqual(traypolicy.on_minimize({}, True, False), traypolicy.HIDE)
        self.assertEqual(traypolicy.on_minimize({}, True, True), traypolicy.NOTHING)
        self.assertEqual(traypolicy.on_minimize({}, False, False), traypolicy.NOTHING)
        self.assertEqual(traypolicy.on_start({}, True), traypolicy.NOTHING)
        self.assertEqual(traypolicy.on_start({"start_minimized": True}, True),
                         traypolicy.HIDE)
        self.assertEqual(traypolicy.on_start({"start_minimized": True}, False),
                         traypolicy.MINIMIZE)

    def test_minimising_can_stay_on_the_taskbar(self):
        # Issue #21: minimise without hiding to the tray.
        off = {"minimize_to_tray": False}
        self.assertEqual(traypolicy.on_minimize(off, True, False), traypolicy.NOTHING)
        self.assertEqual(traypolicy.on_minimize({"minimize_to_tray": True}, True, False),
                         traypolicy.HIDE)

    def test_the_window_comes_back_as_it_went(self):
        # Issue #22: a maximised window hidden to the tray came back
        # un-maximised, at a wrong size.
        here, there = (0, 0, 1920, 1040), (1920, 0, 1536, 816)
        self.assertEqual(traypolicy.restore_plan(True, None, None),
                         (False, traypolicy.SHOW_MAXIMIZED))
        self.assertEqual(traypolicy.restore_plan(False, None, None),
                         (False, traypolicy.SHOW_NORMAL))
        # Relaunched with the cursor on the window's own monitor: nothing to
        # move -- re-applying the same geometry to the hidden window broke it.
        self.assertEqual(traypolicy.restore_plan(True, here, here),
                         (False, traypolicy.SHOW_MAXIMIZED))
        # On another monitor: moved there, and still maximised.
        self.assertEqual(traypolicy.restore_plan(True, there, here),
                         (True, traypolicy.SHOW_MAXIMIZED))
        self.assertEqual(traypolicy.restore_plan(False, there, here),
                         (True, traypolicy.SHOW_NORMAL))

    def test_a_second_launch_keeps_a_maximised_window_maximised(self):
        self.assertTrue(traypolicy.restore_maximized(True, True, False))
        self.assertFalse(traypolicy.restore_maximized(True, False, True))
        self.assertTrue(traypolicy.restore_maximized(False, False, True))
        self.assertFalse(traypolicy.restore_maximized(False, True, False))

    def test_quit_prompt_and_verbs(self):
        self.assertIsNone(traypolicy.quit_prompt(0))
        self.assertIn("1 script job is", traypolicy.quit_prompt(1)[1])
        self.assertIn("3 script jobs are", traypolicy.quit_prompt(3)[1])
        self.assertTrue(traypolicy.restore_follows_cursor("RESTORE_CURSOR"))
        self.assertFalse(traypolicy.restore_follows_cursor("RESTORE"))


class TestConfigIO(unittest.TestCase):
    """Export / import / Delete All wording, shared by both UIs."""

    def test_export_names(self):
        self.assertEqual(configio.export_title(None), "Export All Groups")
        self.assertEqual(configio.export_title("G"), "Export Group: G")
        self.assertEqual(configio.export_filename(None), "ryos_all.json")
        self.assertEqual(configio.export_filename("G"), "ryos_G.json")

    def test_export_status_names_the_file_not_the_folder(self):
        status = configio.export_status(3, 1, os.path.join("x", "y", "out.json"))
        self.assertIn("3 script(s), 1 pipeline(s)", status)
        self.assertTrue(status.endswith("out.json"))
        self.assertNotIn(os.path.join("x", "y"), status)

    def test_import_asks_with_named_choices(self):
        # Buttons that name the choice, Merge first -- not "Yes = Replace".
        title, question = configio.IMPORT_MODE
        self.assertIn("Merge", question)
        self.assertIn("Replace", question)
        self.assertNotIn("Yes", question)
        self.assertEqual([m for m, _l in configio.IMPORT_CHOICES],
                         [configio.MERGE, configio.REPLACE])

    def test_delete_all_counts_what_it_deletes(self):
        self.assertIsNone(configio.delete_all_prompt(0))
        self.assertIn("all 1 script in", configio.delete_all_prompt(1)[1])
        self.assertIn("all 5 scripts in every group", configio.delete_all_prompt(5)[1])

    def test_group_order_drops_ungrouped(self):
        self.assertEqual(grouping.group_order(["", "B", "A"]), ["B", "A"])
        self.assertEqual(grouping.group_order([]), [])


class TestSelection(unittest.TestCase):
    """Select mode's wording and decisions, shared by both select bars."""

    def test_bar_text(self):
        self.assertEqual(selection.bar_text(0, 5), selection.HINT)
        self.assertEqual(selection.bar_text(2, 5), "2 of 5 selected")

    def test_select_all_label_and_target(self):
        self.assertEqual(selection.select_all_label(3, 3), "Deselect All")
        self.assertEqual(selection.select_all_label(2, 3), "Select All")
        self.assertEqual(selection.select_all_label(0, 0), "Select All")
        self.assertFalse(selection.select_all_target([True, True]))
        self.assertTrue(selection.select_all_target([True, False]))
        self.assertTrue(selection.select_all_target([]))

    def test_nothing_selected_explains(self):
        plan = selection.plan_run(0, 0, 4)
        self.assertEqual((plan.start, plan.notice), (0, selection.NOTHING_TO_RUN))

    def test_all_fit(self):
        plan = selection.plan_run(3, 1, 10)
        self.assertEqual((plan.start, plan.skipped, plan.notice, plan.status),
                         (3, 0, None, "Started 3 scripts."))
        self.assertEqual(selection.plan_run(1, 0, 10).status, "Started 1 script.")

    def test_past_the_cap_one_notice_with_counts(self):
        plan = selection.plan_run(3, 0, 2)
        self.assertEqual((plan.start, plan.skipped, plan.status), (2, 1, None))
        self.assertEqual(plan.notice[0], "Job limit reached")
        self.assertIn("Started 2 of 3", plan.notice[1])
        self.assertIn("limit of 2", plan.notice[1])

    def test_unlimited_cap(self):
        self.assertEqual(selection.plan_run(50, 40, 0).start, 50)

    def test_delete_prompt(self):
        self.assertEqual(selection.delete_prompt(2),
                         ("Delete Selected", "Delete 2 scripts?"))


class TestSelectionTakesPipelines(unittest.TestCase):
    """Issue #27: select mode ticks pipelines as well as scripts, so what it
    says and plans names both kinds."""

    S, P = cardmenu.SCRIPT, cardmenu.PIPELINE

    def test_wording_names_scripts_and_pipelines(self):
        for text in (selection.ENTER_LABEL, selection.HINT,
                     selection.NOTHING_TO_RUN[1], selection.NOTHING_TO_DELETE[1]):
            self.assertIn("scripts or pipelines", text)

    def test_count_words(self):
        self.assertEqual(selection.count_words(1, 0), "1 script")
        self.assertEqual(selection.count_words(3, 0), "3 scripts")
        self.assertEqual(selection.count_words(0, 1), "1 pipeline")
        self.assertEqual(selection.count_words(0, 2), "2 pipelines")
        self.assertEqual(selection.count_words(2, 1), "2 scripts and 1 pipeline")

    def test_run_plan_counts_each_kind(self):
        S, P = self.S, self.P
        plan = selection.plan_run([P, S, S], 0, 10)
        self.assertEqual((plan.start, plan.skipped, plan.notice, plan.status),
                         (3, 0, None, "Started 2 scripts and 1 pipeline."))
        self.assertEqual(selection.plan_run([P], 0, 10).status,
                         "Started 1 pipeline.")

    def test_a_pipeline_is_one_job_against_the_cap(self):
        S, P = self.S, self.P
        # Launch order is the order given: the third is the one skipped.
        plan = selection.plan_run([S, P, S], 1, 3)
        self.assertEqual((plan.start, plan.skipped, plan.status), (2, 1, None))
        self.assertEqual(plan.notice[0], "Job limit reached")
        self.assertIn("Started 2 of 3 selected scripts and pipelines", plan.notice[1])
        only = selection.plan_run([P, P], 0, 1)
        self.assertIn("Started 1 of 2 selected pipelines", only.notice[1])

    def test_a_count_still_means_scripts(self):
        self.assertEqual(selection.plan_run(3, 0, 10).status, "Started 3 scripts.")
        self.assertEqual(selection.plan_run([], 0, 10).notice, selection.NOTHING_TO_RUN)
        self.assertIn("Started 2 of 3 selected scripts.",
                      selection.plan_run(3, 0, 2).notice[1])

    def test_delete_prompt_counts_both_kinds_in_one_question(self):
        title, q = selection.delete_prompt(2, ["X"], pipelines=1)
        self.assertEqual(title, "Delete Selected")
        self.assertTrue(q.startswith("Delete 2 scripts and 1 pipeline?"), q)
        self.assertIn("Their steps in pipeline 'X' will be removed too.", q)
        self.assertEqual(selection.delete_prompt(0, pipelines=2),
                         ("Delete Selected", "Delete 2 pipelines?"))
        self.assertEqual(selection.delete_prompt(1),
                         ("Delete Selected", "Delete 1 script?"))


class TestCardMenu(unittest.TestCase):
    """The right-click menus as data, and the actions behind them."""

    def keys(self, items):
        return [i.key for i in items]

    def test_script_menu_order(self):
        # Edit and Run with parameters lead: the row shows their buttons
        # only under the pointer, so the menu is the way in that is always there.
        items = cardmenu.script_menu(favorite=False, color=None,
                                     can_move_up=True, can_move_down=True)
        self.assertEqual(self.keys(items), [
            cardmenu.EDIT, cardmenu.RUN_WITH, None,
            cardmenu.FAVORITE, cardmenu.HIGHLIGHT, None, cardmenu.MOVE_TOP,
            cardmenu.MOVE_UP, cardmenu.MOVE_DOWN, None, cardmenu.SCHEDULE,
            cardmenu.HISTORY, cardmenu.CLONE, cardmenu.COPY, cardmenu.COPY_TO,
            None, cardmenu.DELETE])
        self.assertTrue(items[-1].danger)

    def test_group_menu_order(self):
        self.assertEqual(self.keys(cardmenu.group_menu()), [
            cardmenu.RENAME_GROUP, cardmenu.PASTE, cardmenu.CLONE_GROUP,
            cardmenu.BASE_DIR, cardmenu.EXPORT_GROUP, None, cardmenu.DELETE_GROUP])

    def test_pipeline_menu_leads_with_edit(self):
        items = cardmenu.pipeline_menu(favorite=False, color=None)
        self.assertEqual(items[0].key, cardmenu.EDIT)
        self.assertTrue(items[0].label.endswith("…"))

    def _entry(self, items, key):
        return next(i for i in items if i.key == key)

    def test_moves_disable_at_the_ends(self):
        items = {i.key: i for i in cardmenu.script_menu(
            favorite=False, color=None, can_move_up=False, can_move_down=True)}
        self.assertFalse(items[cardmenu.MOVE_UP].enabled)
        self.assertFalse(items[cardmenu.MOVE_TOP].enabled)
        self.assertTrue(items[cardmenu.MOVE_DOWN].enabled)

    def test_favorite_label_follows_state(self):
        on = self._entry(cardmenu.pipeline_menu(favorite=True, color=None),
                         cardmenu.FAVORITE)
        off = self._entry(cardmenu.pipeline_menu(favorite=False, color=None),
                          cardmenu.FAVORITE)
        self.assertIn("Remove", on.label)
        self.assertIn("Add", off.label)

    def test_highlight_submenu_marks_the_current_colour(self):
        sub = self._entry(cardmenu.pipeline_menu(favorite=False, color="teal"),
                          cardmenu.HIGHLIGHT)
        marked = [c.key for c in sub.children if c.label.startswith("\u25cf")]
        self.assertEqual(marked, [cardmenu.highlight_key("teal")])

    def test_unknown_stored_colour_marks_none(self):
        sub = self._entry(cardmenu.pipeline_menu(favorite=False, color="chartreuse"),
                          cardmenu.HIGHLIGHT)
        marked = [c.key for c in sub.children if c.label.startswith("\u25cf")]
        self.assertEqual(marked, [cardmenu.highlight_key(None)])

    def test_picked_highlight_round_trips(self):
        for color in [None, *cardmenu.HIGHLIGHTS]:
            self.assertEqual(cardmenu.picked_highlight(
                cardmenu.highlight_key(color)), (True, color))
        self.assertEqual(cardmenu.picked_highlight("highlight:nope"), (True, None))
        self.assertEqual(cardmenu.picked_highlight(cardmenu.CLONE), (False, None))

    def test_every_highlight_has_a_seed(self):
        self.assertEqual(set(cardmenu.HIGHLIGHTS), set(themes.HIGHLIGHT_SEEDS))

    def test_neighbours(self):
        self.assertEqual(cardmenu.neighbours([1, 2, 3], 1), (None, 2))
        self.assertEqual(cardmenu.neighbours([1, 2, 3], 3), (2, None))
        self.assertEqual(cardmenu.neighbours([1, 2, 3], 9), (None, None))

    def test_move_refuses_without_a_neighbour(self):
        db = _make_db()
        a = db.add("a", "/a.py", "", "", "G")
        self.assertFalse(cardmenu.move(db, cardmenu.MOVE_UP, a))
        self.assertFalse(cardmenu.move(db, cardmenu.CLONE, a, up_id=a))

    def test_move_up_and_to_top(self):
        db = _make_db()
        a, b, c = (db.add(n, f"/{n}.py", "", "", "G") for n in "abc")
        self.assertTrue(cardmenu.move(db, cardmenu.MOVE_UP, c, up_id=b))
        self.assertEqual([r[0] for r in db.list_all()], [a, c, b])
        self.assertTrue(cardmenu.move(db, cardmenu.MOVE_TOP, b, up_id=c))
        self.assertEqual([r[0] for r in db.list_all()][0], b)

    def test_clone_keeps_how_a_script_runs(self):
        db = _make_db()
        sid = db.add("L", "/l.py", "-x", "py", "G", 1, 1,
                     env_vars="A=1", work_dir="/w")
        copy = cardmenu.clone(db, cardmenu.SCRIPT, sid)
        rec = db.get(copy)
        self.assertEqual(tuple(rec[1:9]), ("L (copy)", "/l.py", "-x", "py",
                                           "G", 1, "A=1", "/w"))
        self.assertTrue(db.is_detached(copy))

    def test_clone_of_a_missing_script_is_none(self):
        self.assertIsNone(cardmenu.clone(_make_db(), cardmenu.SCRIPT, 999))

    def test_favorite_highlight_delete_by_kind(self):
        db = _make_db()
        sid = db.add("s", "/s.py", "", "", "G")
        pid = db.create_pipeline("p", "G")
        cardmenu.set_favorite(db, cardmenu.SCRIPT, sid, True)
        cardmenu.set_favorite(db, cardmenu.PIPELINE, pid, True)
        cardmenu.set_highlight(db, cardmenu.PIPELINE, pid, "red")
        self.assertEqual(db.list_all()[0][10], 1)
        self.assertEqual(tuple(db.list_pipelines("G")[0][2:]), (1, "red"))
        cardmenu.delete(db, cardmenu.PIPELINE, pid)
        cardmenu.delete(db, cardmenu.SCRIPT, sid)
        self.assertEqual((db.list_all(), db.list_pipelines("G")), ([], []))

    def test_delete_prompts_name_the_item(self):
        self.assertEqual(cardmenu.delete_prompt(cardmenu.PIPELINE, "P"),
                         ("Delete Pipeline", "Delete pipeline 'P'?"))
        self.assertIn("'G'", cardmenu.delete_group_prompt("G")[1])


class TestGroupMenuRules(unittest.TestCase):
    """Rename and base-folder decisions, shared by the Tk and Qt tab menus."""

    def test_rename_nothing_to_do(self):
        for answer in (None, "", "   ", "G", " G "):
            self.assertEqual(grouping.rename_target("G", answer, ["G", "H"]),
                             (None, None))

    def test_rename_clash_is_a_problem(self):
        new, problem = grouping.rename_target("G", "H", ["G", "H"])
        self.assertIsNone(new)
        self.assertIn("already exists", problem)

    def test_rename_strips(self):
        self.assertEqual(grouping.rename_target("G", " New ", ["G"]),
                         ("New", None))

    def test_base_dir_no_change(self):
        self.assertIsNone(grouping.base_dir_change("G", "/a", None))
        self.assertIsNone(grouping.base_dir_change("G", "/a", "/a"))
        self.assertIsNone(grouping.base_dir_change("G", "", ""))

    def test_base_dir_clear_always_confirms(self):
        change = grouping.base_dir_change("G", "/a", "")
        self.assertEqual(change.kind, grouping.BASE_DIR_CLEAR)
        self.assertEqual(change.confirm[0], "Clear base folder")

    def test_base_dir_first_set_needs_no_confirm(self):
        change = grouping.base_dir_change("G", "", "/b")
        self.assertEqual((change.kind, change.confirm),
                         (grouping.BASE_DIR_SET, None))

    def test_base_dir_move_confirms_the_remap(self):
        change = grouping.base_dir_change("G", "/a", "/b")
        self.assertEqual(change.confirm[0], "Re-map paths")
        self.assertIn("/a", change.confirm[1])

    def test_apply_reports_untouched_paths(self):
        base = tempfile.mkdtemp()
        db = _make_db()
        db.create_group("G", base_dir=base)
        db.add("in", os.path.join(base, "x.py"), "", "", "G")
        db.add("out", os.path.join(tempfile.mkdtemp(), "y.py"), "", "", "G")
        moved = tempfile.mkdtemp()
        status, warning = grouping.apply_base_dir_change(
            db, "G", grouping.base_dir_change("G", base, moved))
        self.assertIn("1 path(s) remapped", status)
        self.assertEqual(warning[0], "Some paths not remapped")
        status, warning = grouping.apply_base_dir_change(
            db, "G", grouping.base_dir_change("G", moved, ""))
        self.assertIn("cleared", status)
        self.assertIsNone(warning)
        self.assertEqual(db.get_group_base_dir("G"), "")


class TestBaseDirMovesWorkDir(unittest.TestCase):
    """Moving a group's base folder takes working folders along, apart from paths."""

    def setUp(self):
        self.old = tempfile.mkdtemp()
        self.new = tempfile.mkdtemp()
        self.other = tempfile.mkdtemp()
        self.db = _make_db()
        self.db.create_group("G", base_dir=self.old)

    def add(self, path, work_dir=""):
        return self.db.add("s", path, "", "", "G", work_dir=work_dir)

    def work_dir(self, sid):
        return self.db.get(sid)[8]

    def path(self, sid):
        return self.db.get(sid)[2]

    def test_subfolder_follows(self):
        sub = os.path.join(self.old, "sub", "deep")
        sid = self.add(os.path.join(self.old, "x.py"), sub)
        self.db.set_group_base_dir("G", self.new)
        self.assertEqual(self.work_dir(sid), os.path.join(self.new, "sub", "deep"))

    def test_equal_to_base_becomes_new_base(self):
        sid = self.add(os.path.join(self.old, "x.py"), self.old)
        self.db.set_group_base_dir("G", self.new)
        self.assertEqual(self.work_dir(sid), self.new)

    def test_outside_stays(self):
        sid = self.add(os.path.join(self.old, "x.py"), self.other)
        self.db.set_group_base_dir("G", self.new)
        self.assertEqual(self.work_dir(sid), self.other)

    def test_empty_stays_empty(self):
        sid = self.add(os.path.join(self.old, "x.py"))
        self.db.set_group_base_dir("G", self.new)
        self.assertEqual(self.work_dir(sid), "")

    def test_path_and_work_dir_decided_independently(self):
        a = self.add(os.path.join(self.old, "x.py"), self.other)
        b = self.add(os.path.join(self.other, "y.py"), os.path.join(self.old, "w"))
        remapped, untouched = self.db.set_group_base_dir("G", self.new)
        self.assertEqual(self.path(a), os.path.join(self.new, "x.py"))
        self.assertEqual(self.work_dir(a), self.other)
        self.assertEqual(self.path(b), os.path.join(self.other, "y.py"))
        self.assertEqual(self.work_dir(b), os.path.join(self.new, "w"))
        self.assertEqual((remapped, untouched), (2, [os.path.join(self.other, "y.py")]))

    def test_already_inside_new_dir_unchanged(self):
        new = os.path.join(self.old, "inner")
        wd = os.path.join(new, "w")
        sid = self.add(os.path.join(self.old, "x.py"), wd)
        self.db.set_group_base_dir("G", new)
        self.assertEqual(self.work_dir(sid), wd)

    def test_clearing_changes_no_work_dir(self):
        wd = os.path.join(self.old, "w")
        sid = self.add(os.path.join(self.old, "x.py"), wd)
        self.db.set_group_base_dir("G", "")
        self.assertEqual(self.work_dir(sid), wd)

    def test_count_includes_working_folders(self):
        self.add(os.path.join(self.old, "x.py"), os.path.join(self.old, "w"))
        remapped, untouched = self.db.set_group_base_dir("G", self.new)
        self.assertEqual((remapped, untouched), (2, []))

    def test_confirm_mentions_working_folders(self):
        change = grouping.base_dir_change("G", "/a", "/b")
        self.assertIn("working folders", change.confirm[1])


class TestReadableHighlight(unittest.TestCase):
    def test_needs_a_surface_and_a_known_key(self):
        self.assertIsNone(themes.readable_highlight("red"))
        self.assertIsNone(themes.readable_highlight("nope", "#000000"))


class TestApplyDrop(unittest.TestCase):
    """The database side of a drop, shared by the Tk and Qt card lists."""

    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.db = _make_db()
        self.db.create_group("G", base_dir=self.base)
        self.db.create_group("H", base_dir=os.path.join(self.base, "other"))
        self.ids = [self.db.add(n, os.path.join(self.base, n + ".py"), "", "", "G")
                    for n in ("a", "b", "c")]

    def order(self, group):
        return [r[0] for r in self.db.list_all() if (r[8] or "") == group]

    def test_threshold_is_the_one_tk_always_used(self):
        self.assertEqual(DRAG_THRESHOLD, 6)

    def test_reorder_places_before_the_target(self):
        a, b, c = self.ids
        apply_reorder(self.db, SCRIPT, c, "G", a)
        self.assertEqual(self.order("G"), [c, a, b])

    def test_reorder_to_none_appends(self):
        a, b, c = self.ids
        apply_reorder(self.db, SCRIPT, a, "G", None)
        self.assertEqual(self.order("G"), [b, c, a])

    def test_pipelines_reorder_in_their_own_ordering(self):
        p1 = self.db.create_pipeline("p1", "G")
        p2 = self.db.create_pipeline("p2", "G")
        apply_reorder(self.db, PIPELINE, p2, "G", p1)
        self.assertEqual([p[0] for p in self.db.list_pipelines("G")], [p2, p1])
        self.assertEqual(self.order("G"), self.ids)

    def test_move_inside_the_folder_says_nothing(self):
        self.db.create_group("Inner", base_dir=self.base)
        self.assertIsNone(apply_move(self.db, SCRIPT, self.ids[0], "Inner"))
        self.assertIn(self.ids[0], self.order("Inner"))

    def test_move_outside_the_folder_warns_but_still_moves(self):
        sid = self.db.add("far", os.path.join(tempfile.mkdtemp(), "far.py"), "", "", "G")
        warning = apply_move(self.db, SCRIPT, sid, "H")
        self.assertIn("outside", warning or "")
        self.assertIn("'H'", warning or "")
        self.assertEqual(self.order("H"), [sid])

    def test_move_to_ungrouped_has_no_folder_to_warn_about(self):
        self.assertIsNone(apply_move(self.db, SCRIPT, self.ids[0], ""))
        self.assertEqual(self.order(""), [self.ids[0]])

    def test_move_into_another_base_follows_the_path_and_does_not_warn(self):
        other = tempfile.mkdtemp()
        os.makedirs(os.path.join(other, "sub"))
        Path(other, "sub", "s.py").write_text("", encoding="utf-8")
        self.db.create_group("V", base_dir=other)
        sid = self.db.add("s", os.path.join(self.base, "sub", "s.py"), "--x", "python",
                          "G", 1, 1, env_vars="X=1", work_dir=self.base)
        self.assertIsNone(apply_move(self.db, SCRIPT, sid, "V"))
        rec = self.db.get(sid)
        self.assertEqual(rec[2], os.path.join(other, "sub", "s.py"))
        self.assertEqual(rec[8], other)
        # The rest of how it runs is untouched by the re-point.
        self.assertEqual(rec[3:8], ("--x", "python", "V", 1, "X=1"))
        self.assertTrue(self.db.is_detached(sid))

    def test_move_keeps_a_path_outside_the_old_folder_and_still_warns(self):
        other = tempfile.mkdtemp()
        self.db.create_group("V", base_dir=other)
        elsewhere = os.path.join(tempfile.mkdtemp(), "s.py")
        sid = self.db.add("s", elsewhere, "", "", "G")
        self.assertIn("outside", apply_move(self.db, SCRIPT, sid, "V") or "")
        self.assertEqual(self.db.get(sid)[2], elsewhere)

    def test_move_into_a_base_without_the_file_keeps_it_and_warns(self):
        other = tempfile.mkdtemp()
        self.db.create_group("V", base_dir=other)
        path = os.path.join(self.base, "a.py")
        self.assertIn("outside", apply_move(self.db, SCRIPT, self.ids[0], "V") or "")
        self.assertEqual(self.db.get(self.ids[0])[2], path)

    def test_move_to_ungrouped_keeps_the_path(self):
        apply_move(self.db, SCRIPT, self.ids[0], "")
        self.assertEqual(self.db.get(self.ids[0])[2], os.path.join(self.base, "a.py"))

    def test_pipeline_move_never_warns(self):
        pid = self.db.create_pipeline("p", "G")
        self.assertIsNone(apply_move(self.db, PIPELINE, pid, "H"))
        self.assertEqual([p[0] for p in self.db.list_pipelines("H")], [pid])

    def test_outside_base_warning_edges(self):
        self.assertIsNone(outside_base_warning("", "G", self.base))
        self.assertIsNone(outside_base_warning("/x/y.py", "G", ""))
        self.assertIsNone(outside_base_warning(
            os.path.join(self.base, "deep", "z.py"), "G", self.base))


class TestQuickRunSubmit(unittest.TestCase):
    """From typed text to a registered script, shared by both bars."""

    def setUp(self):
        self.base = tempfile.mkdtemp()
        for rel in ("build.py", "deploy.py", os.path.join("sub", "build.py")):
            path = Path(self.base, rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("print(1)\n", encoding="utf-8")
        self.db = _make_db()
        self.db.create_group("G", base_dir=self.base)

    # -- the plan ----------------------------------------------------------
    def test_nothing_typed_does_nothing(self):
        self.assertEqual(qra.plan_submit("   ", self.base).kind, qra.NOTHING)

    def test_a_unique_match_runs(self):
        plan = qra.plan_submit("deploy --fast", self.base)
        self.assertEqual(plan.kind, qra.RUN)
        self.assertTrue(plan.abs_path.endswith("deploy.py"))
        self.assertEqual((plan.params, plan.params_explicit), ("--fast", True))

    def test_several_matches_ask_which(self):
        plan = qra.plan_submit("build", self.base)
        self.assertEqual(plan.kind, qra.CHOOSE)
        self.assertEqual(len(plan.candidates), 2)

    def test_no_match_says_why(self):
        plan = qra.plan_submit("nothing_like_it", self.base)
        self.assertEqual(plan.kind, qra.ERROR)
        self.assertTrue(plan.error)

    def test_a_chosen_candidate_resolves_under_the_base(self):
        got = qra.chosen_path(self.base, os.path.join("sub", "build.py"))
        self.assertEqual(Path(got), Path(self.base, "sub", "build.py"))

    # -- ensure_script ---------------------------------------------------------
    def _path(self, rel):
        return str(Path(self.base, rel))

    def test_a_new_path_is_registered_with_its_parameters(self):
        got = qra.ensure_script(self.db, self._path("deploy.py"), "G",
                                "--fast", True)
        self.assertTrue(got.created)
        rec = self.db.get(got.script_id)
        self.assertEqual((rec[1], rec[3], rec[5]), ("deploy", "--fast", "G"))
        self.assertEqual([p[2] for p in self.db.list_param_presets(got.script_id)],
                         ["--fast"])

    def test_a_known_path_is_reused_not_duplicated(self):
        first = qra.ensure_script(self.db, self._path("deploy.py"), "G", "", False)
        again = qra.ensure_script(self.db, self._path("deploy.py"), "G", "", False)
        self.assertEqual(first.script_id, again.script_id)
        self.assertFalse(again.created)
        self.assertEqual(len(self.db.list_all()), 1)

    def test_the_same_file_in_another_group_is_a_separate_script(self):
        self.db.create_group("H")
        a = qra.ensure_script(self.db, self._path("deploy.py"), "G", "", False)
        b = qra.ensure_script(self.db, self._path("deploy.py"), "H", "", False)
        self.assertNotEqual(a.script_id, b.script_id)

    def test_untyped_parameters_leave_the_saved_ones_alone(self):
        # Running "build.py" must not wipe the "--release" saved last week.
        first = qra.ensure_script(self.db, self._path("deploy.py"), "G",
                                  "--release", True)
        again = qra.ensure_script(self.db, self._path("deploy.py"), "G",
                                  "", False)
        self.assertEqual(again.params, "--release")
        self.assertFalse(again.changed)
        self.assertEqual(self.db.get(first.script_id)[3], "--release")

    def test_typed_parameters_win_and_are_remembered_once(self):
        sid = qra.ensure_script(self.db, self._path("deploy.py"), "G",
                                "--a", True).script_id
        for _ in range(3):
            got = qra.ensure_script(self.db, self._path("deploy.py"), "G",
                                    "--b", True)
        self.assertEqual(got.params, "--b")
        self.assertEqual(self.db.get(sid)[3], "--b")
        presets = [p[2] for p in self.db.list_param_presets(sid)]
        self.assertEqual(presets.count("--b"), 1, presets)
        self.assertIn("--a", presets)

    # -- issue #30: the window must show what Quick Run registered ----------
    def test_a_new_script_needs_the_list_refreshed(self):
        got = qra.ensure_script(self.db, self._path("deploy.py"), "G", "", False)
        self.assertTrue(got.created)
        self.assertTrue(qra.needs_refresh(got, shown_ids=set()))

    def test_a_shown_script_run_as_saved_does_not(self):
        sid = qra.ensure_script(self.db, self._path("deploy.py"), "G", "", False).script_id
        again = qra.ensure_script(self.db, self._path("deploy.py"), "G", "", False)
        self.assertFalse(qra.needs_refresh(again, shown_ids={sid}))

    def test_typed_parameters_refresh_the_drop_down(self):
        sid = qra.ensure_script(self.db, self._path("deploy.py"), "G", "", False).script_id
        got = qra.ensure_script(self.db, self._path("deploy.py"), "G", "--x", True)
        self.assertTrue(qra.needs_refresh(got, shown_ids={sid}))

    def test_a_script_registered_elsewhere_but_not_shown_is_refreshed(self):
        # `ryos-cli add` beside a running window: in the database, no row yet.
        sid = self.db.add("deploy", self._path("deploy.py"), "", "", "G")
        got = qra.ensure_script(self.db, self._path("deploy.py"), "G", "", False)
        self.assertEqual(got.script_id, sid)
        self.assertTrue(qra.needs_refresh(got, shown_ids=set()))

    def test_reusing_a_script_keeps_its_launcher_flag(self):
        # update() is called with None for the fields it should not touch;
        # a regression there would quietly turn a launcher back into a
        # blocking step.
        sid = self.db.add("deploy", self._path("deploy.py"), "", "", "G",
                          detached=1)
        qra.ensure_script(self.db, self._path("deploy.py"), "G", "--x", True)
        self.assertTrue(self.db.is_detached(sid))


# --- the maximised layout ------------------------------------------------------------
from ryos import detail  # noqa: E402


class TestMaximisedLayout(unittest.TestCase):
    """When the list and detail go side by side, and what the pane says."""

    def test_only_with_the_room_and_when_wanted(self):
        self.assertTrue(detail.use_workspace(True, False))
        self.assertTrue(detail.use_workspace(False, True))
        self.assertFalse(detail.use_workspace(False, False))
        self.assertFalse(detail.use_workspace(True, True, enabled=False))

    def test_the_tabs_are_the_items_views(self):
        self.assertEqual(detail.TABS, ("Overview", "Output", "History"))

    def test_the_rail_is_places_with_names_the_working_ones_first(self):
        keys = [p.key for p in detail.RAIL]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(p.name and p.icon for p in detail.RAIL))
        feet = [p.foot for p in detail.RAIL]
        self.assertEqual(feet, sorted(feet), "a foot place sits among the top ones")
        self.assertEqual(detail.RAIL[0].key, "library")

    def test_the_output_tab_opens_for_the_chosen_items_run_only(self):
        chosen = ("script", 7, "scripts")
        self.assertEqual(detail.tab_when_run_starts(chosen, "script", 7, None),
                         detail.OUTPUT_TAB)
        self.assertIsNone(detail.tab_when_run_starts(chosen, "script", 8, None))
        # A pipeline that happens to share the id is another item.
        self.assertIsNone(detail.tab_when_run_starts(chosen, "pipeline", None, 7))
        self.assertEqual(detail.tab_when_run_starts(("pipeline", 3, "pipelines"),
                                                    "pipeline", None, 3),
                         detail.OUTPUT_TAB)
        self.assertIsNone(detail.tab_when_run_starts(None, "script", 7, None))

    def test_run_label_follows_the_row(self):
        self.assertEqual(detail.run_label(None), "Run")
        self.assertEqual(detail.run_label("ok"), "Run")
        self.assertEqual(detail.run_label("error"), "Retry")

    def test_subtitle_says_what_it_is_and_how_it_went(self):
        rec = {"path": "C:/p/tools/a.py", "base_dir": "C:/p",
               "status": "error", "last_run": "2026-09-20T20:43:10"}
        now = __import__("datetime").datetime(2026, 10, 5, 22, 0)
        self.assertEqual(detail.subtitle("script", rec, now=now),
                         f"{os.path.join('tools', 'a.py')}  ·  "
                         "last run 09-20 20:43, failed")
        this_week = dict(rec, last_run="2026-10-02T20:43:10")
        self.assertIn("last run Fri 20:43", detail.subtitle("script", this_week, now=now))
        today = dict(rec, last_run="2026-10-05T21:09:00")
        self.assertTrue(detail.subtitle("script", today, now=now).endswith(
            "last run today 21:09, failed"), "the box's words, not a second format")
        self.assertEqual(detail.subtitle("pipeline", {"status": "ok"}, 1),
                         "1 step  ·  last run OK")
        self.assertEqual(detail.subtitle("pipeline", {}, 3), "3 steps")

    def test_facts_fill_every_row_with_something(self):
        facts = dict(detail.script_facts({"path": "C:/a.py", "scheduled": True,
                                          "temp_param": True}))
        self.assertEqual(facts["Path"], "C:/a.py")
        self.assertEqual(facts["Parameters"], "—")
        self.assertEqual(facts["Asks each run"], "Yes")
        self.assertEqual(facts["Schedule"], "Runs on a schedule")
        self.assertNotIn("Last run", facts)       # the last-run box says it
        self.assertTrue(all(v for _k, v in detail.script_facts({})))
        self.assertEqual(dict(detail.pipeline_facts({}))["Schedule"], "None")


# --- one icon set ----------------------------------------------------------------------
class TestMenusUseTheIconSet(unittest.TestCase):
    """Menu entries draw an icon from qtui/icons.py; their words carry no glyph.

    They used to lead with emoji (🕒 🗑 📋) and font glyphs (✎ ⤒), each in its
    own style; the icon set is one style, tinted by the theme.
    """

    SHAPES_FILE = Path(__file__).resolve().parents[1] / "ryos" / "qtui" / "icons.py"

    def _entries(self):
        menus = [cardmenu.script_menu(favorite=f, color=None, can_move_up=True,
                                      can_move_down=True) for f in (False, True)]
        menus += [cardmenu.pipeline_menu(favorite=f, color=None) for f in (False, True)]
        menus.append(cardmenu.group_menu())
        return [i for m in menus for i in m if i.key is not None]

    def test_every_entry_has_a_known_icon(self):
        source = self.SHAPES_FILE.read_text(encoding="utf-8")
        for item in self._entries():
            with self.subTest(item.key):
                self.assertTrue(item.icon, f"{item.key} has no icon")
                self.assertIn(f'"{item.icon}":', source, f"no shape {item.icon!r}")

    def test_labels_are_words(self):
        for item in self._entries():
            with self.subTest(item.key):
                self.assertTrue(item.label[0].isalpha(), item.label)


class TestSearchEmptyState(unittest.TestCase):
    """What a group says when a search leaves nothing in it."""

    def test_names_the_query(self):
        from ryos import sections
        self.assertEqual(sections.no_match_text("  zzz "), "Nothing here matches “zzz”.")

    def test_the_favorites_hint_does_not_name_a_glyph(self):
        # The star is a drawn icon that shows under the pointer.
        from ryos import sections
        text = sections.EMPTY[sections.FAVORITES]
        self.assertIn("star", text)
        self.assertNotIn("☆", text)


class TestRowSteps(unittest.TestCase):
    """Which row the keyboard focus moves to."""

    def test_moves_and_stops_at_the_ends(self):
        from ryos.sections import step_row
        self.assertEqual(step_row(4, 1, "down"), 2)
        self.assertEqual(step_row(4, 3, "down"), 3)
        self.assertEqual(step_row(4, 0, "up"), 0)
        self.assertEqual(step_row(4, 2, "home"), 0)
        self.assertEqual(step_row(4, 0, "end"), 3)
        self.assertEqual(step_row(20, 2, "pagedown"), 7)
        self.assertEqual(step_row(20, 2, "pageup"), 0)

    def test_from_nowhere_and_with_nothing(self):
        from ryos.sections import step_row
        self.assertEqual(step_row(3, None, "down"), 0)
        self.assertEqual(step_row(3, None, "up"), 2)
        self.assertIsNone(step_row(0, None, "down"))


class TestStopAndLiveStatus(unittest.TestCase):
    """Issues #12 (Stop left a pipeline running) and #13 (show running/retrying)."""

    def _controller(self, launch, renamed=None):
        reg = JobRegistry()
        q = _queue.Queue()
        ctl = JobController(
            reg, q, _make_db(),
            on_output=lambda *a: None, on_status=lambda *a: None,
            on_notify=lambda *a: None, on_started=lambda *a: None,
            on_finish=lambda job: reg.remove(job.job_id),
            on_rename=(renamed or (lambda *a: None)), launch=launch)
        return reg, q, ctl

    def _pipeline(self, reg, steps):
        job = Job(1, "pipeline", None, 7, "p", "job:1", "g", pipeline_name="P",
                  pipeline_queue=list(steps), pipeline_total=len(steps))
        reg.add(job)
        return job

    def test_a_stopped_step_is_not_retried(self):
        launched = []
        reg, q, ctl = self._controller(
            lambda job, spec, name, sid, token=None: launched.append(token))
        job = self._pipeline(reg, [_policy_step("a", retries=3)])
        ctl.run_next_pipeline_step(job)
        job.stopped = True
        # The kill shows up as an ordinary failure.
        q.put(("done_tag", job.job_id, 1, "error", "stderr", "", launched[0]))
        ctl.pump()
        self.assertEqual(len(launched), 1)
        self.assertIsNone(reg.get(job.job_id))     # finished, row can go

    def test_a_retry_is_announced_and_tracked(self):
        launched, renames = [], []
        reg, q, ctl = self._controller(
            lambda job, spec, name, sid, token=None: launched.append(token),
            renamed=lambda job: renames.append(dict(job.retrying)))
        job = self._pipeline(reg, [_policy_step("a", retries=2)])
        ctl.run_next_pipeline_step(job)
        q.put(("done_tag", job.job_id, 1, "error", "stderr", "", launched[0]))
        ctl.pump()
        self.assertEqual(job.retrying, {launched[0]: "1/2"})
        self.assertIn({launched[0]: "1/2"}, renames)
        self.assertEqual(live_statuses(reg.all()),
                         {("pipeline", 7): RETRYING, ("script", 1): RETRYING})
        q.put(("done_tag", job.job_id, 1, "ok", "ok", "", launched[0]))
        ctl.pump()
        self.assertEqual(job.retrying, {})

    def test_live_statuses(self):
        script = Job(1, "script", 5, None, "s", "job:1", "g")
        self.assertEqual(live_statuses([script]), {("script", 5): RUNNING})
        self.assertEqual(live_statuses([]), {})
        pipe = Job(2, "pipeline", None, 3, "p", "job:2", "g")
        pipe.group_pending = {1}
        pipe.step_rows = {1: _policy_step("x")}
        self.assertEqual(live_statuses([pipe]),
                         {("pipeline", 3): RUNNING, ("script", 1): RUNNING})

    def test_run_becomes_stop_only_for_an_items_own_run(self):
        from ryos.jobs import own_runs
        script = Job(1, "script", 5, None, "s", "job:1", "g")
        pipe = Job(2, "pipeline", None, 3, "p", "job:2", "g")
        pipe.group_pending = {1}
        pipe.step_rows = {1: _policy_step("x")}          # step 1 runs script 1
        self.assertEqual(own_runs([script, pipe]), {("script", 5), ("pipeline", 3)})
        # Script 1 is running -- as the pipeline's step only: not its own.
        self.assertIn(("script", 1), live_statuses([pipe]))
        self.assertNotIn(("script", 1), own_runs([pipe]))
        spec = cardstyle.run_button("ok", own_run=True)
        self.assertTrue(spec.is_stop)
        self.assertEqual(spec.icon, "stop")
        self.assertTrue(cardstyle.run_button("error", own_run=True).is_stop,
                        "its own run going beats the last failure")
        self.assertFalse(cardstyle.run_button("running").is_stop)
        self.assertEqual(detail.run_label("ok", own_run=True), "Stop")
        self.assertEqual(detail.run_label("error"), "Retry")

    def test_badges_for_live_states(self):
        self.assertEqual(cardstyle.status_badge("running").text, "● Running")
        self.assertEqual(cardstyle.status_badge("retrying").text, "● Retrying")
        # Running is not a failure: the button is Run, not Retry.
        self.assertFalse(cardstyle.run_button("running").is_retry)

    def test_a_dot_chip_says_now_not_last_run_for_live_states(self):
        self.assertEqual(cardstyle.status_words("ok"), "Last run: OK")
        self.assertEqual(cardstyle.status_words("error"), "Last run: Failed")
        self.assertEqual(cardstyle.status_words("running"), "Running")
        self.assertEqual(cardstyle.status_words("retrying"), "Retrying")
        self.assertIsNone(cardstyle.status_words(None))

    def test_a_script_waiting_for_input_does_not_hang(self):
        q = _queue.Queue()
        job = Job(1, "script", 1, None, "t", "job:1", "g")
        code = "import sys; sys.stdin.read(); print('past the prompt')"
        t = __import__("threading").Thread(
            target=run_subprocess,
            args=(q, job, [sys.executable, "-c", code], "t", 1), daemon=True)
        t.start()
        t.join(20)
        self.assertFalse(t.is_alive(), "run blocked on stdin")

    def test_terminate_tree_uses_taskkill_on_windows(self):
        from ryos.runner import terminate_tree
        calls = []

        class Proc:
            pid = 42
            alive = True
            terminated = False

            def poll(self):
                return None if self.alive else 1

            def terminate(self):
                self.terminated = True

        def fake_run(cmd, **kw):
            calls.append(cmd)
            proc.alive = False

        proc = Proc()
        terminate_tree(proc, platform="win32", run=fake_run)
        self.assertEqual(calls, [["taskkill", "/T", "/F", "/PID", "42"]])
        self.assertFalse(proc.terminated)

        proc = Proc()
        terminate_tree(proc, platform="linux", run=fake_run)
        self.assertTrue(proc.terminated)

        proc = Proc()
        proc.alive = False
        terminate_tree(proc, platform="win32", run=fake_run)   # already gone
        self.assertEqual(len(calls), 1)


class TestParallelStepOutput(unittest.TestCase):
    """The chips and filter for a pipeline's steps running side by side."""

    def test_chip_text_names_the_step_and_its_state(self):
        from ryos import outputpanel as op
        self.assertEqual(op.step_chip_text(2, "build", op.STEP_RUNNING), "2. build ●")
        self.assertEqual(op.step_chip_text(3, "test", op.STEP_FAILED), "3. test ✗")
        self.assertEqual(op.step_chip_text(3, "test", op.STEP_OK), "3. test ✓")
        self.assertIn("failed", op.step_chip_tip(3, "test", op.STEP_FAILED))

    def test_the_prefix_is_the_one_lines_carry(self):
        from ryos import outputpanel as op
        from ryos.job_controller import _tag_lines
        self.assertEqual(_tag_lines("x\n", "a-very-long-step-name"),
                         op.step_prefix("a-very-long-step-name") + "x\n")

    def test_filtering_to_a_step(self):
        from ryos.outputpanel import shown_for_step
        self.assertTrue(shown_for_step(None, None))
        self.assertTrue(shown_for_step(2, None))
        self.assertTrue(shown_for_step(2, 2))
        self.assertFalse(shown_for_step(3, 2))
        self.assertFalse(shown_for_step(None, 2))      # headers belong to no step


from ryos import activity  # noqa: E402


class TestActivityBar(unittest.TestCase):
    """What the maximised window's Activity bar lists, and how it says it."""

    NOW = __import__("datetime").datetime(2026, 10, 5, 21, 30)

    def _schedule(self, kind, item_id, at, enabled=1, spec='{"at": "08:00"}'):
        # list_schedules rows: id, kind, script_id, pipeline_id, spec_type,
        # spec, enabled, catch_up, next_run_at, last_run_at, created_at
        sid, pid = (None, item_id) if kind == "pipeline" else (item_id, None)
        return (1, kind, sid, pid, "daily", spec, enabled, "once", at, None, None)

    def _run(self, kind, item_id, name, status, start, end, code=0):
        # list_runs rows: id, script_id, pipeline_id, kind, name, started_at,
        # finished_at, status, exit_code, step_index, trigger_source
        sid, pid = (None, item_id) if kind == "pipeline" else (item_id, None)
        return (1, sid, pid, kind, name, start, end, status, code, None, "manual")

    def test_day_words(self):
        dt = __import__("datetime").datetime
        self.assertEqual(activity.when_text(dt(2026, 10, 5, 22, 0), self.NOW), "Today 22:00")
        self.assertEqual(activity.when_text(dt(2026, 10, 6, 8, 0), self.NOW), "Tomorrow 08:00")
        self.assertEqual(activity.when_text(dt(2026, 10, 9, 8, 0), self.NOW), "Fri 08:00")
        self.assertEqual(activity.when_text(dt(2026, 11, 1, 8, 0), self.NOW), "11-01 08:00")
        self.assertEqual(activity.ago_text(dt(2026, 10, 5, 21, 9), self.NOW), "21:09")
        self.assertEqual(activity.ago_text(dt(2026, 10, 4, 21, 9), self.NOW),
                         "Yesterday 21:09")

    def test_up_next_soonest_first_and_only_what_will_run(self):
        names = {("pipeline", 1): "Morning report", ("script", 2): "Backup",
                 ("script", 3): "Off"}
        rows = [self._schedule("script", 2, "2026-10-07T09:00:00"),
                self._schedule("pipeline", 1, "2026-10-06T08:00:00"),
                self._schedule("script", 3, "2026-10-06T07:00:00", enabled=0),
                self._schedule("script", 9, "2026-10-06T06:00:00"),      # item gone
                self._schedule("script", 2, None)]                       # no time yet
        up = activity.up_next(rows, names, self.NOW)
        self.assertEqual([e.name for e in up], ["Morning report", "Backup"])
        self.assertEqual(up[0].meta, "Tomorrow 08:00  ·  Daily at 08:00")
        self.assertEqual((up[0].kind, up[0].item_id), ("pipeline", 1))

    def test_recent_runs_stand_for_their_steps_and_say_how_they_went(self):
        runs = [self._run("step", 5, "Flaky", "ok", "2026-10-05T21:09:00",
                          "2026-10-05T21:09:01"),
                self._run("pipeline", 4, "Resilient", "ok", "2026-10-05T21:09:00",
                          "2026-10-05T21:09:12"),
                self._run("script", 6, "Always fails", "error", "2026-10-05T21:08:00",
                          "2026-10-05T21:08:01", code=3),
                self._run("script", 7, "Missing", "error", "2026-10-04T10:00:00",
                          None, code=None)]
        got = activity.recent(runs, self.NOW)
        self.assertEqual([e.name for e in got], ["Resilient", "Always fails", "Missing"])
        self.assertEqual(got[0].meta, "OK  ·  21:09  ·  12.0s")
        self.assertEqual(got[1].meta, "Failed  ·  21:08  ·  exit code 3")
        self.assertEqual(got[2].meta, "Failed  ·  Yesterday 10:00  ·  did not start")
        self.assertEqual([e.status for e in got], ["ok", "error", "error"])
        self.assertEqual(len(activity.recent(runs * 5, self.NOW, limit=4)), 4)

    def test_badge_and_summary(self):
        self.assertEqual(activity.badge(0), "")
        self.assertEqual(activity.badge(3), "3")
        self.assertEqual(activity.badge(12), "9+")
        nxt = activity.Entry("pipeline", 1, "Morning report",
                             "Tomorrow 08:00  ·  Daily at 08:00")
        self.assertEqual(activity.summary(1, nxt),
                         "1 running  ·  next: Morning report, Tomorrow 08:00")
        self.assertEqual(activity.summary(0, None), "")
        self.assertEqual(activity.summary(2, None), "2 running")

    def test_summary_says_time_left_for_one_run(self):
        nxt = activity.Entry("pipeline", 1, "Morning report",
                             "Tomorrow 08:00  ·  Daily at 08:00")
        self.assertEqual(activity.summary(1, None, "about 4 min left"),
                         "1 running, about 4 min left")
        self.assertEqual(activity.summary(1, nxt, "about 4 min left"),
                         "1 running, about 4 min left  ·  next: Morning report, Tomorrow 08:00")
        self.assertEqual(activity.summary(1, None, ""), "1 running")
        self.assertEqual(activity.summary(0, None, "about 4 min left"), "")

    def test_the_rail_has_activity_among_the_working_places(self):
        place = next(p for p in detail.RAIL if p.key == "activity")
        self.assertFalse(place.foot)


class TestOverviewCards(unittest.TestCase):
    """The detail pane's Overview: steps as cards, the last-run box."""

    NOW = __import__("datetime").datetime(2026, 10, 5, 22, 0)

    @staticmethod
    def _step(script_id, name, path, override=None, trigger="after",
              on_failure="stop", retries=0, run_when="always", detached=0):
        # list_pipeline_steps: step_id, script_id, name, path, params,
        # interpreter, params_override, trigger_mode, env_vars, work_dir,
        # on_failure, retries, run_when, detached
        return (1, script_id, name, path, "", "", override, trigger, None, None,
                on_failure, retries, run_when, detached)

    def test_a_step_card_says_what_runs_and_only_what_differs(self):
        from ryos.db import FAIL_CONTINUE, TRIGGER_WITH
        steps = [self._step(5, "Flaky", r"C:\s\flaky.py", retries=3,
                            on_failure=FAIL_CONTINUE),
                 self._step(6, "Hello", "/home/s/hello.py", override="--name RYOS",
                            trigger=TRIGGER_WITH),
                 self._step(7, "Plain", "plain.bat", override="")]
        cards = detail.step_cards(steps, {5: "ok", 6: "error"})
        self.assertEqual([(c.number, c.name, c.file, c.status) for c in cards],
                         [(1, "Flaky", "flaky.py", "ok"),
                          (2, "Hello", "hello.py", "error"),
                          (3, "Plain", "plain.bat", None)])
        self.assertEqual(cards[0].notes, ("keeps going", "3 retries"))
        self.assertEqual(cards[1].notes, ("--name RYOS",))
        self.assertEqual(cards[2].notes, ("no parameters",))
        self.assertEqual([c.together for c in cards], [False, True, False])

    def test_running_line(self):
        dt = __import__("datetime").datetime
        start = dt(2026, 10, 5, 14, 3, 9)
        now = dt(2026, 10, 5, 14, 4, 14)
        self.assertEqual(detail.running_line(start, now, None),
                         "Running since 14:03:09  ·  1m 05s")
        self.assertEqual(detail.running_line(start, now, 720),
                         "Running since 14:03:09  ·  1m 05s  ·  usually 12 min"
                         "  ·  about 11 min left")
        self.assertEqual(detail.running_line(start, now, 30),
                         "Running since 14:03:09  ·  1m 05s  ·  usually 30s"
                         "  ·  taking longer than usual")

    def test_running_line_with_a_note(self):
        dt = __import__("datetime").datetime
        start = dt(2026, 10, 5, 14, 3, 9)
        now = dt(2026, 10, 5, 14, 4, 14)
        self.assertEqual(detail.running_line(start, now, None, "CLI"),
                         "Running since 14:03:09  ·  1m 05s  ·  CLI")
        self.assertEqual(detail.running_line(start, now, 30, "CLI  ·  quiet for 1 min"),
                         "Running since 14:03:09  ·  1m 05s  ·  CLI  ·  quiet for 1 min"
                         "  ·  usually 30s  ·  taking longer than usual")

    def test_the_last_run_box(self):
        self.assertIsNone(detail.last_run_lines(None, self.NOW))
        ok = (1, 5, None, "script", "a", "2026-10-05T21:09:00", "2026-10-05T21:09:12",
              "ok", 0, None, "manual")
        self.assertEqual(detail.last_run_lines(ok, self.NOW),
                         ("Last run  ·  OK", "Today 21:09  ·  12.0s"))
        bad = (2, 5, None, "script", "a", "2026-10-04T08:00:00", "2026-10-04T08:00:01",
               "error", 3, None, "manual")
        self.assertEqual(detail.last_run_lines(bad, self.NOW),
                         ("Last run  ·  Failed", "Yesterday 08:00  ·  1.0s  ·  exit code 3"))

    def test_a_pipelines_last_run_is_its_own_not_a_steps(self):
        step = (3, 5, 9, "step", "Flaky", "t", "t", "ok", 0, 1, "manual")
        own = (2, None, 9, "pipeline", "P", "t", "t", "error", None, None, "manual")
        self.assertIs(detail.last_run_row([step, own], "pipeline"), own)
        self.assertIs(detail.last_run_row([step, own], "script"), step)
        self.assertIsNone(detail.last_run_row([step], "pipeline"))


class TestToastsCanBeBlocked(unittest.TestCase):
    """RYOS_NO_TOASTS=1 keeps test runs from popping notifications on screen."""

    def test_no_toast_when_blocked(self):
        from unittest import mock
        from ryos import notifications
        with mock.patch.dict(os.environ, {"RYOS_NO_TOASTS": "1"}), \
                mock.patch.object(notifications.sys, "platform", "win32"), \
                mock.patch.object(notifications.subprocess, "Popen") as popen:
            notifications._show_notification("Done", "a finished")
        popen.assert_not_called()

    def test_a_toast_otherwise(self):
        from unittest import mock
        from ryos import notifications
        env = {k: v for k, v in os.environ.items() if k != "RYOS_NO_TOASTS"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(notifications.sys, "platform", "win32"), \
                mock.patch.object(notifications.subprocess, "Popen") as popen, \
                mock.patch.object(notifications.subprocess, "CREATE_NO_WINDOW", 0,
                                  create=True):
            notifications._show_notification("Done", "a finished")
        popen.assert_called_once()


class TestAStoppedRunIsStopped(unittest.TestCase):
    """Stop kills the process, which then exits non-zero -- that is the user's
    doing, not a failure: it is recorded as stopped, keeps Run (not Retry),
    and sends no "failed" notification."""

    def _controller(self):
        reg, q, notes = JobRegistry(), _queue.Queue(), []
        ctl = JobController(
            reg, q, _make_db(),
            on_output=lambda *a: None, on_status=lambda *a: None,
            on_notify=lambda title, body: notes.append(title),
            on_started=lambda *a: None,
            on_finish=lambda job: reg.remove(job.job_id),
            on_rename=lambda *a: None,
            launch=lambda job, spec, name, sid, token=None: None)
        return reg, q, ctl, notes

    def test_a_stopped_script(self):
        reg, q, ctl, notes = self._controller()
        job = Job(1, "script", 5, None, "s", "job:1", "g")
        reg.add(job)
        job.stopped = True
        q.put(("done", job.job_id, 5, "error", ""))
        ctl.pump()
        self.assertEqual([r[7] for r in ctl._db.list_runs(script_id=5)], ["stopped"])
        self.assertEqual(notes, [])
        self.assertIsNone(reg.get(job.job_id))

    def test_a_stopped_pipeline_and_its_step(self):
        reg, q, ctl, notes = self._controller()
        job = Job(1, "pipeline", None, 7, "p", "job:1", "g", pipeline_name="P",
                  pipeline_queue=[_policy_step("a"), _policy_step("b")],
                  pipeline_total=2)
        reg.add(job)
        ctl.run_next_pipeline_step(job)
        token = next(iter(job.group_pending)) if job.group_pending else None
        job.stopped = True
        job.pipeline_queue.clear()          # what the window's Stop does
        q.put(("done_tag", job.job_id, 1, "error", "stderr", "", token))
        ctl.pump()
        runs = {r[3]: r[7] for r in ctl._db.list_runs(pipeline_id=7)}
        self.assertEqual(runs, {"step": "stopped", "pipeline": "stopped"})
        self.assertEqual(notes, [])
        self.assertIsNone(reg.get(job.job_id))

    def test_a_run_that_finished_before_the_stop_still_counts(self):
        reg, q, ctl, notes = self._controller()
        job = Job(1, "script", 5, None, "s", "job:1", "g")
        reg.add(job)
        job.stopped = True
        q.put(("done", job.job_id, 5, "ok", ""))
        ctl.pump()
        self.assertEqual([r[7] for r in ctl._db.list_runs(script_id=5)], ["ok"])

    def test_stopped_reads_as_stopped_everywhere(self):
        from ryos import history
        self.assertFalse(cardstyle.run_button("stopped").is_retry)
        self.assertEqual(cardstyle.status_badge("stopped").text, "● Stopped")
        self.assertEqual(cardstyle.status_words("stopped"), "Last run: Stopped")
        row = (1, 5, None, "script", "s", "2026-10-05T21:00:00", "2026-10-05T21:00:30",
               "stopped", 1, None, "manual")
        now = __import__("datetime").datetime(2026, 10, 5, 22, 0)
        self.assertEqual(activity.recent([row], now)[0].meta, "Stopped  ·  21:00  ·  30.0s")
        self.assertEqual(detail.last_run_lines(row, now),
                         ("Last run  ·  Stopped", "Today 21:00  ·  30.0s"))
        self.assertEqual(detail.subtitle("pipeline", {"status": "stopped"}, 2),
                         "2 steps  ·  last run stopped")
        self.assertEqual(history.summarize([row, row[:7] + ("ok",) + row[8:]]),
                         "2 runs · 1 passed · 0 failed · 1 stopped")


class TestBugReport(unittest.TestCase):
    """Help -> Report a bug: a filled-in GitHub issue, nothing sent."""

    def _env(self, **kw):
        from ryos import bugreport
        args = dict(frozen=True, os_name="Windows-11-10.0.26200", python="3.13.1",
                    qt="6.9.0", theme="nord", layout="maximised")
        args.update(kw)
        return bugreport.environment("2.1.0", **args)

    def test_the_issue_says_what_the_maintainer_needs(self):
        from ryos import bugreport
        body = bugreport.issue_body(self._env())
        for want in ("**What happened?**", "**Steps to reproduce**",
                     "- RYOS: 2.1.0 (Windows build)", "- OS: Windows-11-10.0.26200",
                     "- Qt: 6.9.0", "- Theme: nord", "- Layout: maximised",
                     bugreport.LOG_HINT):
            self.assertIn(want, body)
        self.assertIn("from source", bugreport.issue_body(self._env(frozen=False)))

    def test_the_link_opens_a_new_issue_with_it_and_carries_no_user_name(self):
        from urllib.parse import parse_qs, urlparse
        from ryos import bugreport
        url = bugreport.issue_url(self._env())
        parts = urlparse(url)
        self.assertEqual(f"{parts.scheme}://{parts.netloc}{parts.path}", bugreport.NEW_ISSUE)
        query = parse_qs(parts.query)
        self.assertEqual(query["labels"], ["bug"])
        self.assertIn("- Theme: nord", query["body"][0])
        self.assertLess(len(url), bugreport.MAX_URL)
        self.assertNotIn(os.environ.get("USERNAME", "\0"), url)

    def test_the_log_note_keeps_the_warning(self):
        from ryos import bugreport
        on = bugreport.log_note(logging_on=True)
        off = bugreport.log_note(logging_on=False)
        self.assertIn("have a look first", on.lower())
        self.assertIn("script paths and output", on)
        self.assertIn("Write a log file", off)
        self.assertIn("have a look first", off.lower())
        self.assertIn("script paths and output", off)
        self.assertIn("Logging", off)

    def test_log_lines_name_who_writes_each(self):
        from ryos import bugreport
        lines = bugreport.log_lines("C:/logs", window=True, cli=True)
        self.assertEqual(lines[0], "Logs: C:/logs")
        self.assertEqual([ln.split()[0] for ln in lines[1:]], ["ryos.log", "ryos-cli.log"])
        self.assertIn("the window", lines[1])
        self.assertEqual(len({ln.index("the") for ln in lines[1:]}), 1)
        self.assertEqual(len(bugreport.log_lines("d", window=False, cli=True)), 2)

    def test_the_body_points_at_the_menu(self):
        from ryos import bugreport
        body = bugreport.issue_body(self._env())
        self.assertIn("Help → Open log folder", body)
        self.assertIn(bugreport.LOG_HINT, body)

    def test_every_log_lives_in_the_log_folder(self):
        from ryos import settings
        for path in (settings.LOG_PATH, settings.CLI_LOG_PATH):
            self.assertEqual(path.parent, settings.LOG_DIR)


class TestSuggestion(unittest.TestCase):
    """Help -> Suggest a feature: a new, titled, labelled GitHub issue with
    three questions and only the version -- nothing sent."""

    def _parts(self, url):
        from urllib.parse import parse_qs, urlparse
        parts = urlparse(url)
        return (f"{parts.scheme}://{parts.netloc}{parts.path}",
                parse_qs(parts.query), parts.query)

    def test_the_link_opens_a_new_titled_labelled_issue(self):
        from ryos import bugreport, suggestion
        url = suggestion.issue_url("2.3.1", "Windows build with AI agents")
        base, query, raw = self._parts(url)
        self.assertEqual(base, bugreport.NEW_ISSUE)
        self.assertEqual(query["labels"], ["enhancement"])
        self.assertEqual(query["title"], ["Suggestion: "])
        self.assertIn("title=Suggestion%3A+", raw)
        self.assertLess(len(url), bugreport.MAX_URL)

    def test_the_body_asks_three_things(self):
        from ryos import suggestion
        body = suggestion.issue_body("2.3.1", "Windows build")
        for want in ("**What would you like RYOS to do?**",
                     "**What are you trying to get done, and how do you do it today?**",
                     "**Anything else** (screenshots, examples)"):
            self.assertIn(want, body)

    def test_the_footer_is_version_and_download_only(self):
        from ryos import bugreport, suggestion
        body = suggestion.issue_body("2.3.1", "Windows build with AI agents")
        self.assertTrue(body.endswith("---\nRYOS 2.3.1 (Windows build with AI agents)"))
        for banned in ("OS:", "Python", "Qt", "Theme", "Layout",
                       bugreport.LOG_HINT, "%APPDATA%"):
            self.assertNotIn(banned, body)
        self.assertNotIn("log", body.lower())

    def test_every_download_names_itself(self):
        from ryos import buildinfo, suggestion
        for which in buildinfo.DOWNLOADS:
            word = buildinfo.describe(which)
            body = suggestion.issue_body("2.3.1", word)
            self.assertTrue(body.endswith(f"RYOS 2.3.1 ({word})"), which)
        self.assertEqual(buildinfo.describe(buildinfo.WINDOWS), "Windows build")

    def test_too_long_drops_the_body_but_keeps_title_and_label(self):
        from ryos import bugreport
        url = bugreport.new_issue_url(label="enhancement", title="Suggestion: ",
                                      body="x" * bugreport.MAX_URL)
        self.assertLessEqual(len(url), bugreport.MAX_URL)
        _, query, _ = self._parts(url)
        self.assertEqual(query["labels"], ["enhancement"])
        self.assertEqual(query["title"], ["Suggestion: "])
        self.assertNotIn("body", query)

    def test_the_bug_report_link_is_unchanged(self):
        from urllib.parse import urlencode
        from ryos import bugreport
        env = bugreport.environment("2.3.1", frozen=True, os_name="W", python="3",
                                    qt="6", theme="light", layout="normal")
        want = f"{bugreport.NEW_ISSUE}?" + urlencode(
            {"labels": "bug", "body": bugreport.issue_body(env)})
        self.assertEqual(bugreport.issue_url(env), want)
        self.assertNotIn("title=", want)

    def test_the_icon_exists_without_qt(self):
        root = Path(__file__).resolve().parents[1]
        src = (root / "ryos" / "qtui" / "icons.py").read_text(encoding="utf-8")
        self.assertIn('"lightbulb":', src)
        from ryos import suggestion
        self.assertNotIn("PySide6", Path(suggestion.__file__).read_text(encoding="utf-8"))


class TestCopyBetweenGroups(unittest.TestCase):
    """Copy / Paste and Copy to: a script or pipeline from one group into
    another, beside Clone (which copies within its own group)."""

    def setUp(self):
        self.db = _make_db()
        for g in ("A", "B"):
            self.db.create_group(g)
        self.build = self.db.add("build", "/w/build.py", "--fast", "python", "A",
                                 0, 1, env_vars="X=1", work_dir="/w")
        self.db.replace_param_presets(self.build, [("quick", "--quick")])
        self.test = self.db.add("test", "/w/test.py", "", "python", "A")

    def _scripts(self, group):
        return {r[1]: r for r in self.db.list_all() if (r[8] or "") == group}

    def test_a_script_copies_with_how_it_runs_and_its_presets(self):
        new_id = cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, self.build, "B")
        rec = self.db.get(new_id)
        self.assertEqual(rec[1:9], ("build", "/w/build.py", "--fast", "python", "B",
                                    0, "X=1", "/w"))
        self.assertTrue(self.db.is_detached(new_id))
        self.assertEqual([p[1:] for p in self.db.list_param_presets(new_id)],
                         [("quick", "--quick")])
        self.assertIn("build", self._scripts("A"))         # the original stays

    def test_a_copy_leaves_the_schedule_with_the_original(self):
        pid = self.db.create_pipeline("ship", "A")
        self.db.add_pipeline_step(pid, self.build)
        self.db.add_schedule("script", script_id=self.build, spec_type="daily",
                             spec='{"at": "09:00"}', enabled=True)
        self.db.add_schedule("pipeline", pipeline_id=pid, spec_type="daily",
                             spec='{"at": "09:00"}', enabled=True)
        for kind, item_id in ((cardmenu.SCRIPT, self.build), (cardmenu.PIPELINE, pid)):
            for how, new_id in (
                    ("copy", cardmenu.copy_to_group(self.db, kind, item_id, "B")),
                    ("clone", cardmenu.clone(self.db, kind, item_id))):
                with self.subTest(kind=kind, how=how):
                    key = "script_id" if kind == cardmenu.SCRIPT else "pipeline_id"
                    self.assertEqual(self.db.list_schedules(**{key: new_id}), [])
                    self.assertEqual(len(self.db.list_schedules(**{key: item_id})), 1)

    def test_copy_and_clone_carry_failure_patterns(self):
        self.db.set_failure_rules(self.build, ["z", "a"], True)
        for how, new_id in (
                ("copy", cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, self.build, "B")),
                ("clone", cardmenu.clone(self.db, cardmenu.SCRIPT, self.build))):
            with self.subTest(how=how):
                self.assertEqual(self.db.failure_rules(new_id), (["z", "a"], True))

    def test_a_script_with_other_rules_is_not_reused(self):
        pid = self.db.create_pipeline("ship", "A")
        self.db.add_pipeline_step(pid, self.build)
        there = cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, self.build, "B")
        for patterns, common in ((["boom"], False), ([], True)):
            with self.subTest(patterns=patterns, common=common):
                self.db.set_failure_rules(self.build, patterns, common)
                new_pid = cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, pid, "B")
                used = self.db.list_pipeline_steps(new_pid)[0][1]
                self.assertNotEqual(used, there)
                self.assertEqual(self.db.failure_rules(used), (patterns, common))

    def test_pasting_into_its_own_group_is_a_copy_beside_it(self):
        new_id = cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, self.build, "A")
        self.assertEqual(self.db.get(new_id)[1], "build (copy)")

    def test_a_pipeline_brings_its_scripts_and_keeps_its_steps(self):
        pid = self.db.create_pipeline("ship", "A")
        s1 = self.db.add_pipeline_step(pid, self.build)
        s2 = self.db.add_pipeline_step(pid, self.test)
        self.db.add_pipeline_step(pid, self.build)        # used twice
        self.db.update_pipeline_step_params(s1, "--x")
        self.db.set_step_trigger_mode(s2, TRIGGER_WITH)
        self.db.set_step_policy(s2, retries=2)
        # B already has the same test script: it is used, not duplicated.
        b_test = self.db.add("test", "/w/test.py", "", "python", "B")
        new_pid = cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, pid, "B")
        self.assertEqual(self.db.pipeline_identity(new_pid), ("ship", "B"))
        steps = self.db.list_pipeline_steps(new_pid)
        b = self._scripts("B")
        self.assertEqual([r[1] for r in steps], [b["build"][0], b_test, b["build"][0]])
        self.assertEqual(sorted(b), ["build", "test"])    # build copied once
        self.assertEqual(steps[0][6], "--x")
        self.assertEqual(steps[1][7], TRIGGER_WITH)
        self.assertEqual(steps[1][11], 2)
        # The source pipeline still runs group A's scripts.
        self.assertEqual([r[1] for r in self.db.list_pipeline_steps(pid)],
                         [self.build, self.test, self.build])

    def test_a_script_that_runs_differently_is_copied_not_reused(self):
        # B's "build" runs the same file with the same parameters, but each one
        # differs from A's in something else that changes how it runs; reusing
        # it would make the copied pipeline run differently from its source.
        twins = {
            "environment": dict(env_vars="", work_dir="/w", detached=1),
            "working folder": dict(env_vars="X=1", work_dir="/elsewhere", detached=1),
            "launcher": dict(env_vars="X=1", work_dir="/w", detached=0),
            "temp parameter": dict(env_vars="X=1", work_dir="/w", detached=1, temp=1),
        }
        for what, t in twins.items():
            with self.subTest(what):
                self.setUp()
                b_build = self.db.add("build", "/w/build.py", "--fast", "python", "B",
                                      t.get("temp", 0), t["detached"],
                                      env_vars=t["env_vars"], work_dir=t["work_dir"])
                pid = self.db.create_pipeline("ship", "A")
                self.db.add_pipeline_step(pid, self.build)
                new_pid = cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, pid, "B")
                step_script = self.db.list_pipeline_steps(new_pid)[0][1]
                self.assertNotEqual(step_script, b_build)
                self.assertEqual(self.db.get(step_script)[6:9], (0, "X=1", "/w"))
                self.assertTrue(self.db.is_detached(step_script))

    def test_copies_and_clones_keep_the_star_and_highlight(self):
        # A copy differs from its source in name, id and group only (the rule
        # clone_group and export/import already follow); scripts and
        # pipelines, cloned or copied, all behave the same.
        pid = self.db.create_pipeline("ship", "A")
        for kind, item_id in ((cardmenu.SCRIPT, self.build), (cardmenu.PIPELINE, pid)):
            cardmenu.set_favorite(self.db, kind, item_id, True)
            cardmenu.set_highlight(self.db, kind, item_id, "red")
            for how, new_id in (
                    ("clone", cardmenu.clone(self.db, kind, item_id)),
                    ("copy", cardmenu.copy_to_group(self.db, kind, item_id, "B"))):
                with self.subTest(kind=kind, how=how):
                    if kind == cardmenu.PIPELINE:
                        row = next(r for g in ("A", "B")
                                   for r in self.db.list_pipelines(g) if r[0] == new_id)
                        fav, color = row[2], row[3]
                    else:
                        row = next(r for r in self.db.list_all() if r[0] == new_id)
                        fav, color = row[10], row[11]
                        self.assertEqual([p[1:] for p in self.db.list_param_presets(new_id)],
                                         [("quick", "--quick")])
                    self.assertTrue(fav)
                    self.assertEqual(color, "red")

    def test_an_exact_twin_is_reused(self):
        twin = self.db.add("build", "/w/build.py", "--fast", "python", "B",
                           0, 1, env_vars="X=1", work_dir="/w")
        pid = self.db.create_pipeline("ship", "A")
        self.db.add_pipeline_step(pid, self.build)
        new_pid = cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, pid, "B")
        self.assertEqual([r[1] for r in self.db.list_pipeline_steps(new_pid)], [twin])

    def test_a_pipeline_pasted_into_its_own_group_reuses_its_scripts(self):
        pid = self.db.create_pipeline("ship", "A")
        self.db.add_pipeline_step(pid, self.build)
        new_pid = cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, pid, "A")
        self.assertEqual(self.db.pipeline_identity(new_pid), ("ship (copy)", "A"))
        self.assertEqual([r[1] for r in self.db.list_pipeline_steps(new_pid)], [self.build])
        self.assertEqual(len(self._scripts("A")), 2)

    def test_a_deleted_item_copies_nothing(self):
        self.db.delete(self.test)
        self.assertIsNone(cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, self.test, "B"))
        self.assertIsNone(cardmenu.item_name(self.db, cardmenu.SCRIPT, self.test))
        self.assertIsNone(cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, 999, "B"))

    def test_the_menus(self):
        self.assertEqual(cardmenu.copy_targets(["A", "B", "C"], "A"), ["B", "C"])
        items = cardmenu.pipeline_menu(favorite=False, color=None, copy_targets=["B"])
        copy_to = next(i for i in items if i.key == cardmenu.COPY_TO)
        self.assertTrue(copy_to.enabled)
        self.assertEqual(cardmenu.picked_copy_target(copy_to.children[0].key), "B")
        self.assertIsNone(cardmenu.picked_copy_target(cardmenu.CLONE))
        lonely = cardmenu.script_menu(favorite=False, color=None, can_move_up=False,
                                      can_move_down=False)
        self.assertFalse(next(i for i in lonely if i.key == cardmenu.COPY_TO).enabled)
        paste = next(i for i in cardmenu.group_menu() if i.key == cardmenu.PASTE)
        self.assertFalse(paste.enabled)
        paste = next(i for i in cardmenu.group_menu("ship") if i.key == cardmenu.PASTE)
        self.assertTrue(paste.enabled)
        self.assertIn('"ship"', paste.label)

    def _bases(self, a="A", b="B"):
        # Real folders: a path follows into the other base folder only when
        # what it would point at is there.
        self.src, self.dst = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.db.set_group_base_dir(a, self.src)
        self.db.set_group_base_dir(b, self.dst)

    @staticmethod
    def _touch(*parts) -> str:
        path = os.path.join(*parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_text("", encoding="utf-8")
        return path

    def test_path_and_work_dir_follow_into_the_other_groups_folder(self):
        self._bases()
        self._touch(self.dst, "sub", "build.py")
        sid = self.db.add("p", os.path.join(self.src, "sub", "build.py"), "", "python",
                          "A", work_dir=self.src)
        new = self.db.get(cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, sid, "B"))
        self.assertEqual(new[2], os.path.join(self.dst, "sub", "build.py"))
        self.assertEqual(new[8], self.dst)
        self.assertEqual(self.db.get(sid)[2], os.path.join(self.src, "sub", "build.py"))
        self.assertEqual(self.db.get(sid)[8], self.src)

    def test_path_and_work_dir_are_decided_independently(self):
        self._bases()
        self._touch(self.dst, "x.py")
        out = os.path.join(os.sep, "elsewhere")
        s1 = self.db.add("p1", os.path.join(self.src, "x.py"), "", "python", "A",
                         work_dir=out)
        s2 = self.db.add("p2", os.path.join(out, "x.py"), "", "python", "A",
                         work_dir=self.src)
        n1 = self.db.get(cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, s1, "B"))
        n2 = self.db.get(cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, s2, "B"))
        self.assertEqual((n1[2], n1[8]), (os.path.join(self.dst, "x.py"), out))
        self.assertEqual((n2[2], n2[8]), (os.path.join(out, "x.py"), self.dst))

    def test_nothing_is_repointed_without_both_folders(self):
        src = os.path.join(os.sep, "w")
        dst = os.path.join(os.sep, "v")
        cases = {"only A": (src, "", "A", "B"), "only B": ("", dst, "A", "B"),
                 "from Ungrouped": ("", dst, "", "B"), "to Ungrouped": (src, dst, "A", "")}
        for label, (abase, bbase, from_g, to_g) in cases.items():
            with self.subTest(label):
                self.db.set_group_base_dir("A", abase)
                self.db.set_group_base_dir("B", bbase)
                path = os.path.join(src, "x.py")
                sid = self.db.add("q" + label, path, "", "python", from_g, work_dir=src)
                new = self.db.get(cardmenu.copy_to_group(
                    self.db, cardmenu.SCRIPT, sid, to_g))
                self.assertEqual((new[2], new[8]), (path, src))

    def test_clone_and_own_group_paste_keep_the_path(self):
        self._bases()
        sid = self.db.add("p", os.path.join(self.src, "x.py"), "", "python", "A",
                          work_dir=self.src)
        for new_id in (cardmenu.clone(self.db, cardmenu.SCRIPT, sid),
                       cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, sid, "A")):
            rec = self.db.get(new_id)
            self.assertEqual((rec[2], rec[8]), (os.path.join(self.src, "x.py"), self.src))

    def test_a_pipeline_reuses_a_script_at_the_repointed_path_only(self):
        self._bases()
        self._touch(self.dst, "x.py")
        self._touch(self.dst, "y.py")
        sid = self.db.add("p", os.path.join(self.src, "x.py"), "", "python", "A")
        pid = self.db.create_pipeline("ship", "A")
        self.db.add_pipeline_step(pid, sid)
        old = self.db.add("p", os.path.join(self.src, "x.py"), "", "python", "B")
        new_pid = cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, pid, "B")
        used = self.db.list_pipeline_steps(new_pid)[0][1]
        self.assertNotEqual(used, old)
        self.assertEqual(self.db.get(used)[2], os.path.join(self.dst, "x.py"))
        right = self.db.add("p", os.path.join(self.dst, "y.py"), "", "python", "B")
        sid2 = self.db.add("p", os.path.join(self.src, "y.py"), "", "python", "A")
        pid2 = self.db.create_pipeline("ship2", "A")
        self.db.add_pipeline_step(pid2, sid2)
        new2 = cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, pid2, "B")
        self.assertEqual(self.db.list_pipeline_steps(new2)[0][1], right)

    def test_a_missing_target_keeps_the_original(self):
        # B's folder has no build.py: re-pointing would leave a copy that runs
        # nothing, so it keeps running A's file (and folder).
        self._bases()
        path = self._touch(self.src, "build.py")
        sid = self.db.add("p", path, "", "python", "A",
                          work_dir=os.path.join(self.src, "gone"))
        new = self.db.get(cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, sid, "B"))
        self.assertEqual((new[2], new[8]), (path, os.path.join(self.src, "gone")))

    def test_repointed_edges(self):
        w, v = os.path.join(os.sep, "w"), os.path.join(os.sep, "v")
        self.assertEqual(cardmenu._repointed(w, w, v), v)
        sibling = os.path.join(os.sep, "w2", "x.py")
        self.assertEqual(cardmenu._repointed(sibling, w, v), sibling)
        self.assertEqual(cardmenu._repointed(os.path.join(w, "x.py"), w, w),
                         os.path.join(w, "x.py"))
        self.assertEqual(cardmenu._repointed("", w, v), "")
        # One folder inside the other: a path already in the new one stays.
        inner = os.path.join(w, "sub")
        self.assertEqual(cardmenu._repointed(os.path.join(inner, "x.py"), w, inner),
                         os.path.join(inner, "x.py"))
        self.assertEqual(cardmenu._repointed(os.path.join(w, "x.py"), w, inner),
                         os.path.join(inner, "x.py"))


# --- scripts outside their group's base folder -------------------------------------------
class TestBaseFolder(unittest.TestCase):
    B = os.path.join(os.sep, "base")

    def test_no_base_means_nothing_is_outside(self):
        from ryos import basefolder
        self.assertEqual(basefolder.outside_parts("/x/a.py", "/y", ""), ())

    def test_inside_and_the_base_itself(self):
        from ryos import basefolder
        b = self.B
        self.assertEqual(basefolder.outside_parts(os.path.join(b, "s", "a.py"), "", b), ())
        self.assertEqual(basefolder.outside_parts(b, b, b), ())

    def test_a_sibling_sharing_the_prefix_is_outside(self):
        from ryos import basefolder
        self.assertEqual(basefolder.outside_parts(
            os.path.join(os.sep, "base2", "a.py"), "", self.B), ("file",))

    def test_each_part_alone_and_both(self):
        from ryos import basefolder
        inside = os.path.join(self.B, "a.py")
        away = os.path.join(os.sep, "elsewhere")
        self.assertEqual(basefolder.outside_parts(inside, away, self.B), ("working folder",))
        self.assertEqual(basefolder.outside_parts(os.path.join(away, "a.py"), self.B, self.B),
                         ("file",))
        self.assertEqual(basefolder.outside_parts(os.path.join(away, "a.py"), away, self.B),
                         ("file", "working folder"))

    def test_empty_path_and_blank_working_folder_are_not_checked(self):
        from ryos import basefolder
        self.assertEqual(basefolder.outside_parts("", "   ", self.B), ())

    @unittest.skipUnless(sys.platform == "win32", "Windows paths ignore case")
    def test_windows_ignores_case(self):
        from ryos import basefolder
        self.assertEqual(basefolder.outside_parts(r"c:\BASE\a.py", r"C:\Base", r"C:\base"), ())

    def test_a_relative_working_folder_is_outside(self):
        from ryos import basefolder
        base = os.path.abspath("base")
        self.assertEqual(basefolder.outside_parts(os.path.join(base, "a.py"), "sub", base),
                         ("working folder",))

    def test_run_note_wording(self):
        from ryos import basefolder
        self.assertEqual(basefolder.run_note((), "/p", "/w", "/b"), "")
        self.assertEqual(
            basefolder.run_note(("file",), "/p/a.py", "/b/w", "/b"),
            "Note: runs outside the group's base folder /b (file: /p/a.py)\n")
        self.assertEqual(
            basefolder.run_note(("file", "working folder"), "/p/a.py", " /w ", "/b"),
            "Note: runs outside the group's base folder /b "
            "(file: /p/a.py; working folder: /w)\n")
        self.assertEqual(
            basefolder.run_note(("working folder",), "/b/a.py", "/w", "/b"),
            "Note: runs outside the group's base folder /b (working folder: /w)\n")

    def test_tooltips_name_the_base(self):
        from ryos import basefolder
        self.assertEqual(basefolder.badge_tooltip(("file",), "/b"),
                         "Script file is outside the group's base folder:\n/b")
        self.assertEqual(basefolder.badge_tooltip(("working folder",), "/b"),
                         "Working folder is outside the group's base folder:\n/b")
        self.assertEqual(basefolder.badge_tooltip(("file", "working folder"), "/b"),
                         "Script file and working folder are outside the group's base folder:\n/b")
        self.assertEqual(basefolder.pipeline_badge_tooltip((2,), "/b"),
                         "Step 2 runs a script outside the group's base folder:\n/b")
        self.assertEqual(basefolder.pipeline_badge_tooltip((2, 4), "/b"),
                         "Steps 2, 4 run scripts outside the group's base folder:\n/b")

    def test_facts_value(self):
        from ryos import basefolder
        self.assertEqual(basefolder.facts_value(("file",)), "File")
        self.assertEqual(basefolder.facts_value(("working folder",)), "Working folder")
        self.assertEqual(basefolder.facts_value(("file", "working folder")),
                         "File, working folder")

    def test_badges_come_last_and_carry_the_base(self):
        from ryos import cardstyle
        got = cardstyle.script_badges(temp_param=True, scheduled=True,
                                      outside=("file",), base_dir="/B")
        self.assertEqual([b.text for b in got],
                         ["ASKS EACH RUN", "SCHEDULED", cardstyle.OUTSIDE_BADGE_TEXT])
        self.assertIn("/B", got[-1].tooltip)
        self.assertIn(got[-1].bg_key, themes.BUILTIN_THEMES["light"])
        self.assertIn(got[-1].bg_key, themes.BUILTIN_THEMES["dark"])
        pipe = cardstyle.pipeline_badges(scheduled=False, outside_steps=(2,), base_dir="/B")
        self.assertEqual([b.text for b in pipe], [cardstyle.OUTSIDE_BADGE_TEXT])
        self.assertIn("Step 2", pipe[0].tooltip)
        self.assertEqual(cardstyle.pipeline_badges(scheduled=False), [])

    def test_compact_rows_keep_the_warning_and_chips_show_none(self):
        from ryos import cardstyle
        both = cardstyle.script_badges(temp_param=True, scheduled=True,
                                       outside=("file",), base_dir="/B")
        self.assertEqual(len(cardstyle.badges_for(both, compact=False)), 3)
        self.assertEqual([b.text for b in cardstyle.badges_for(both, compact=True)],
                         [cardstyle.OUTSIDE_BADGE_TEXT])
        self.assertEqual(cardstyle.badges_for(both, compact=True, chip=True), [])
        pipe = cardstyle.pipeline_badges(scheduled=True, outside_steps=(1,), base_dir="/B")
        self.assertEqual([b.text for b in cardstyle.badges_for(pipe, compact=True)],
                         [cardstyle.OUTSIDE_BADGE_TEXT])

    def test_the_detail_row_appears_only_when_outside(self):
        from ryos import detail
        self.assertNotIn("Outside base folder", dict(detail.script_facts({"outside": ()})))
        self.assertEqual(dict(detail.script_facts({"outside": ("file",)}))["Outside base folder"],
                         "File")
        self.assertNotIn("Outside base folder", dict(detail.pipeline_facts({})))
        self.assertEqual(
            dict(detail.pipeline_facts({"outside_steps": (2, 4)}))["Outside base folder"],
            "Steps 2, 4")
        self.assertEqual(
            dict(detail.pipeline_facts({"outside_steps": (2,)}))["Outside base folder"],
            "Step 2")

    def test_script_work_dirs_lists_only_set_ones(self):
        tmp = tempfile.mkdtemp()
        db = ScriptDB(Path(tmp) / "t.db")
        a = db.add("a", "/a.py", "", "", "", work_dir="/w")
        db.add("b", "/b.py", "", "")
        db.add("c", "/c.py", "", "", work_dir="   ")
        self.assertEqual(db.script_work_dirs(), {a: "/w"})


class TestOutsideWarning(unittest.TestCase):
    """The warning before a run from the window, and its setting."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.base = self.tmp / "base"
        self.base.mkdir()
        self.db = ScriptDB(self.tmp / "t.db")
        self.db.create_group("G", base_dir=str(self.base))
        self.inside = self.db.add("in", str(self.base / "a.py"), "", "", "G")
        self.away = self.db.add("away", str(self.tmp / "x.py"), "", "", "G",
                                work_dir=str(self.tmp))

    def test_on_by_default_with_a_field_in_options(self):
        from ryos import basefolder, settings_schema
        from ryos.settings import _SETTINGS_DEFAULTS
        self.assertTrue(_SETTINGS_DEFAULTS[basefolder.SETTING])
        self.assertIn(basefolder.SETTING, [f.key for f in settings_schema.FIELDS])

    def test_what_is_outside(self):
        from ryos import basefolder
        self.assertEqual(basefolder.script_outside(self.db, self.inside)[0], ())
        parts, path, work_dir, base = basefolder.script_outside(self.db, self.away)
        self.assertEqual((parts, path, base),
                         (("file", "working folder"), str(self.tmp / "x.py"), str(self.base)))
        self.assertEqual(basefolder.script_outside(self.db, 999)[0], ())
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.inside)
        self.db.add_pipeline_step(pid, self.away)
        self.assertEqual(basefolder.pipeline_outside(self.db, pid, "G"), ((2,), str(self.base)))

    def test_when_to_warn(self):
        from ryos import basefolder
        self.assertFalse(basefolder.should_warn({}, ()))
        self.assertTrue(basefolder.should_warn({}, ("file",)))
        self.assertFalse(basefolder.should_warn({basefolder.SETTING: False}, (2,)))

    def test_an_answer(self):
        from ryos import basefolder
        s = {basefolder.SETTING: True}
        self.assertEqual(basefolder.after_warning(s, False, True), (False, False))
        self.assertTrue(s[basefolder.SETTING])          # Cancel ignores the box
        self.assertEqual(basefolder.after_warning(s, True, False), (True, False))
        self.assertEqual(basefolder.after_warning(s, True, True), (True, True))
        self.assertFalse(s[basefolder.SETTING])

    def test_wording(self):
        from ryos import basefolder
        text = basefolder.warning_text("away", ("file", "working folder"), "/p/x.py",
                                       " /w ", "/b")
        for part in ("“away”", "/b", "File: /p/x.py", "Working folder: /w",
                     "Run it anyway?"):
            self.assertIn(part, text)
        self.assertIn("Steps 1, 3 run scripts",
                      basefolder.pipeline_warning_text("P", (1, 3), "/b"))
        self.assertIn("Step 2 runs a script",
                      basefolder.pipeline_warning_text("P", (2,), "/b"))

    def test_the_compact_icon(self):
        from ryos import cardstyle
        badge = cardstyle.script_badges(temp_param=False, scheduled=False,
                                        outside=("file",), base_dir="/B")[0]
        self.assertEqual(badge.compact_icon, cardstyle.OUTSIDE_ICON)
        self.assertEqual(cardstyle.TEMP_PARAM_BADGE.compact_icon, "")


class TestBaseFolderNotes(unittest.TestCase):
    """The note is the window's: JobHost / JobController say it only when asked."""

    def setUp(self):
        from ryos.jobhost import JobHost
        self._JobHost = JobHost
        self.tmp = Path(tempfile.mkdtemp())
        self.base = self.tmp / "base"
        self.base.mkdir()
        self.away = self.tmp / "away"
        self.away.mkdir()
        self.db = ScriptDB(self.tmp / "t.db")
        self.db.create_group("G", base_dir=str(self.base))
        self.db.create_group("Free")
        self.out: list = []

    def host(self, **kw):
        host = self._JobHost(
            self.db, {"launcher_release_seconds": 0}, call_later=lambda s, fn: None,
            on_output=lambda tab, text, tag=None, step=None: self.out.append((tab, text, tag, step)),
            **kw)
        self.addCleanup(host.stop_all)
        return host

    def script(self, folder, group="G", work_dir=""):
        p = folder / "s.py"
        p.write_text("print('out')\n", encoding="utf-8")
        sid = self.db.add("s", str(p), "", sys.executable, group, work_dir=work_dir)
        return sid, str(p)

    def drain(self, host):
        end = time.time() + 20
        while host.registry.all() and time.time() < end:
            host.pump()
            time.sleep(0.02)

    def test_an_outside_script_gets_the_note_first(self):
        host = self.host(base_notes=True)
        sid, path = self.script(self.away)
        job = host.run_script(sid, "s", path, "", sys.executable)
        self.assertEqual(self.out[0][0], job.tab_key)
        self.assertTrue(self.out[0][1].startswith(
            "Note: runs outside the group's base folder"))
        self.assertEqual(self.out[0][2], "info")
        self.drain(host)
        self.assertIn("out", "".join(o[1] for o in self.out))

    def test_inside_ungrouped_and_default_get_no_note(self):
        host = self.host(base_notes=True)
        sid, path = self.script(self.base)
        host.run_script(sid, "s", path, "", sys.executable)
        self.drain(host)
        free, fpath = self.script(self.away, group="Free")
        host.run_script(free, "s", fpath, "", sys.executable)
        self.drain(host)
        self.assertFalse([o for o in self.out if o[1].startswith("Note:")])
        plain = self.host()
        aid, apath = self.script(self.away)
        plain.run_script(aid, "s", apath, "", sys.executable)
        self.drain(plain)
        self.assertFalse([o for o in self.out if o[1].startswith("Note:")])

    def test_only_the_working_folder_outside(self):
        host = self.host(base_notes=True)
        sid, path = self.script(self.base, work_dir=str(self.away))
        host.run_script(sid, "s", path, "", sys.executable)
        self.assertIn(f"(working folder: {self.away})", self.out[0][1])
        self.drain(host)

    def _pipeline(self, host, *, together=False, trigger=SOURCE_MANUAL):
        inside, ipath = self.script(self.base)
        outside = self.db.add("o", str(self.away / "o.py"), "", sys.executable, "G")
        (self.away / "o.py").write_text("print('o')\n", encoding="utf-8")
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, inside)
        s2 = self.db.add_pipeline_step(pid, outside)
        if together:
            self.db.set_step_trigger_mode(s2, TRIGGER_WITH)
        return host.run_pipeline(pid, "P", active_group="G", trigger=trigger)

    def test_a_pipeline_notes_only_the_outside_step(self):
        host = self.host(base_notes=True)
        self._pipeline(host)
        self.drain(host)
        heads = [o[1] for o in self.out if o[1].startswith("─")]
        self.assertEqual(len(heads), 2)
        self.assertNotIn("Note:", heads[0])
        self.assertIn("Note: runs outside the group's base folder", heads[1])
        self.assertEqual(sum("Note:" in o[1] for o in self.out), 1)

    def test_concurrent_steps_note_with_their_step(self):
        host = self.host(base_notes=True)
        self._pipeline(host, together=True)
        self.drain(host)
        notes = [o for o in self.out if "Note:" in o[1]]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0][3], (2, "o"))
        self.assertTrue(notes[0][1].startswith("[o] Note: runs outside the group's base folder"))

    def test_a_script_notes_only_when_started_from_the_window(self):
        from ryos.db import SOURCE_SCHEDULE, SOURCE_STARTUP
        for trigger, noted in ((SOURCE_MANUAL, True), (SOURCE_SCHEDULE, False),
                               (SOURCE_STARTUP, False)):
            with self.subTest(trigger=trigger):
                self.out.clear()
                host = self.host(base_notes=True)
                sid, path = self.script(self.away)
                host.run_script(sid, "s", path, "", sys.executable, trigger=trigger)
                self.drain(host)
                self.assertEqual(any(o[1].startswith("Note:") for o in self.out), noted)
                self.assertIn("out", "".join(o[1] for o in self.out))

    def test_a_pipeline_step_notes_only_when_started_from_the_window(self):
        from ryos.db import SOURCE_SCHEDULE, SOURCE_STARTUP
        for trigger, noted in ((SOURCE_MANUAL, True), (SOURCE_SCHEDULE, False),
                               (SOURCE_STARTUP, False)):
            for together in (False, True):
                with self.subTest(trigger=trigger, together=together):
                    self.out.clear()
                    host = self.host(base_notes=True)
                    self._pipeline(host, together=together, trigger=trigger)
                    self.drain(host)
                    self.assertEqual(sum("Note:" in o[1] for o in self.out),
                                     1 if noted else 0)

    def test_only_a_window_run_notes(self):
        from ryos import basefolder
        from ryos.db import SOURCE_AGENT, SOURCE_CLI, SOURCE_SCHEDULE, SOURCE_STARTUP
        self.assertTrue(basefolder.notes_for(SOURCE_MANUAL))
        for trigger in (SOURCE_SCHEDULE, SOURCE_STARTUP, SOURCE_PIPELINE,
                        SOURCE_CLI, SOURCE_AGENT, "trigger", ""):
            with self.subTest(trigger=trigger):
                self.assertFalse(basefolder.notes_for(trigger))

    def test_a_pipeline_by_default_has_no_note(self):
        host = self.host()
        self._pipeline(host)
        self.drain(host)
        self.assertFalse([o for o in self.out if "Note:" in o[1]])



class TestFailurePatterns(unittest.TestCase):
    def watch(self, patterns=(), common=False):
        return failurepatterns.Watch(failurepatterns.compile_rules(list(patterns), common))

    def test_nothing_without_rules_or_with_common_off(self):
        self.assertEqual(failurepatterns.compile_rules([], False), ())
        w = self.watch()
        w.feed("error: boom")
        self.assertIsNone(w.hit)

    def test_common_literals(self):
        for line, rule in (("gcc: error: x", "error:"), ("1 FAILED", "FAILED"),
                           ("Traceback (most recent call last):", "Traceback")):
            with self.subTest(line=line):
                w = self.watch(common=True)
                w.feed(line)
                self.assertEqual((w.hit.rule, w.hit.common), (rule, True))
        w = self.watch(common=True)
        w.feed("error.x and fail")
        self.assertIsNone(w.hit)

    def test_search_anywhere_and_case_sensitive(self):
        w = self.watch([r"\bboom\b"])
        w.feed("Boom")
        self.assertIsNone(w.hit)
        w.feed("it went boom here")
        self.assertEqual((w.hit.rule, w.hit.common, w.hit.line_no), (r"\bboom\b", False, 2))
        w = self.watch(common=True)
        w.feed("Error: nope")
        w.feed("failed")
        self.assertIsNone(w.hit)

    def test_first_hit_is_kept_and_user_rules_come_first(self):
        rules = failurepatterns.compile_rules(["x"], True)
        self.assertEqual([r.pattern for r in rules], ["x", *failurepatterns.COMMON_PATTERNS])
        w = failurepatterns.Watch(rules)
        w.feed("ok")
        w.feed("FAILED x")
        w.feed("error: later")
        self.assertEqual((w.hit.rule, w.hit.line, w.hit.line_no, w.lines),
                         ("x", "FAILED x", 2, 3))

    def test_ansi_is_stripped_for_the_match_and_the_stored_line(self):
        w = self.watch(["^error:"])
        w.feed("\x1b[31merror:\x1b[0m bad  \n")
        self.assertEqual(w.hit.line, "error: bad")
        self.assertEqual(failurepatterns.strip_ansi("plain"), "plain")

    def test_clipped_to_show_and_capped_to_match(self):
        w = self.watch(["boom"])
        w.feed("x" * 2000 + "boom")
        self.assertIsNone(w.hit)
        w.feed("boom" + "y" * 1000)
        self.assertEqual(len(w.hit.line), failurepatterns.MAX_SHOWN_CHARS + 1)
        self.assertTrue(w.hit.line.endswith("…"))

    def test_invalid_and_blank_are_skipped_without_raising(self):
        with self.assertLogs("ryos.failurepatterns", level="WARNING"):
            rules = failurepatterns.compile_rules(["(", "", "   ", "ok"], False)
        self.assertEqual([r.pattern for r in rules], ["ok"])

    def test_json_round_trip_and_junk(self):
        d = failurepatterns.Hit("error:", True, "gcc: error: é", 3).as_dict()
        self.assertEqual(failurepatterns.from_json(failurepatterns.to_json(d)), d)
        for junk in (None, "", "{", "[1]", '{"line": 1}', "3"):
            with self.subTest(junk=junk):
                self.assertIsNone(failurepatterns.from_json(junk))

    def test_describe_wording(self):
        d = {"rule": "error:", "common": True, "line": "gcc: error: x", "line_no": 12}
        self.assertEqual(failurepatterns.describe(d),
                         'matched "error:" (common pattern) on line 12: gcc: error: x')
        self.assertEqual(failurepatterns.describe({**d, "common": False, "rule": "x"}),
                         'matched "x" on line 12: gcc: error: x')
        self.assertEqual(failurepatterns.footer_line(d),
                         "  ✗ " + failurepatterns.describe(d) + "\n")

    def test_feed_marks_every_matching_line_and_keeps_the_first_hit(self):
        w = self.watch(["error:"])
        marks = [w.feed(line) for line in ("x error: a", "ok", "y error: b")]
        self.assertEqual(marks, [failurepatterns.ERROR_LINE, None, failurepatterns.ERROR_LINE])
        self.assertEqual((w.hit.line, w.hit.line_no, w.lines), ("x error: a", 1, 3))

    def test_warnings_only_with_the_common_set(self):
        for line in ("cc: warning: x", "UserWarning: y", "WARNING z"):
            with self.subTest(line=line):
                self.assertIsNone(self.watch(["boom"]).feed(line))
                w = self.watch(common=True)
                self.assertEqual(w.feed(line), failurepatterns.WARNING_LINE)
                self.assertIsNone(w.hit)
        self.assertIsNone(self.watch(common=True).feed("warnings are fine"))

    def test_an_error_rule_wins_over_a_warning(self):
        w = self.watch(common=True)
        self.assertEqual(w.feed("warning: and error: both"), failurepatterns.ERROR_LINE)
        self.assertEqual(w.hit.rule, "error:")
        w = self.watch(["careful"], common=True)
        self.assertEqual(w.feed("WARNING careful"), failurepatterns.ERROR_LINE)

    def test_bad_pattern_names_the_problem_and_passes_a_good_one(self):
        self.assertEqual(
            failurepatterns.bad_pattern("foo("),
            '"foo(" is not a valid pattern (missing ), unterminated subpattern at '
            "position 3). Write it as a Python regular expression, or put a backslash "
            "before ( ) [ ] * + ? to match it literally.")
        for good in ("error:", r"\bFAIL\w+", r"foo\("):
            with self.subTest(good=good):
                self.assertIsNone(failurepatterns.bad_pattern(good))
        for empty in (".*", "x?", "^$"):
            with self.subTest(empty=empty):
                self.assertIn("matches an empty line", failurepatterns.bad_pattern(empty))

    def test_patterns_from_text_skips_blank_lines(self):
        self.assertEqual(failurepatterns.patterns_from_text("a\r\n\n   \n b \nc\r"),
                         ["a", " b ", "c"])
        self.assertEqual(failurepatterns.patterns_from_text(""), [])
        self.assertEqual(failurepatterns.text_from_patterns(["a", " b "]), "a\n b ")
        self.assertEqual(failurepatterns.patterns_from_text(
            failurepatterns.text_from_patterns(["x", "y(z)"])), ["x", "y(z)"])


class TestFailurePatternStorage(unittest.TestCase):
    def setUp(self):
        self.db = _make_db()
        self.db.create_group("G")
        self.sid = self.db.add("S", "/s.py", "", "", "G")

    def test_round_trip_in_order_and_off_by_default(self):
        self.assertEqual(self.db.failure_rules(self.sid), ([], False))
        self.db.set_failure_rules(self.sid, ["b", "a", "c"], True)
        self.assertEqual(self.db.failure_rules(self.sid), (["b", "a", "c"], True))
        self.assertEqual(self.db.failure_rules(9999), ([], False))

    def test_set_replaces(self):
        self.db.set_failure_rules(self.sid, ["a", "b"], True)
        self.db.set_failure_rules(self.sid, ["c"], False)
        self.assertEqual(self.db.failure_rules(self.sid), (["c"], False))

    def test_the_migration_turns_nothing_on_and_is_safe_twice(self):
        from ryos.db import _migrate_failure_patterns
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE scripts (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, status TEXT)")
        conn.execute("INSERT INTO scripts (name) VALUES ('old')")
        conn.execute("INSERT INTO runs (status) VALUES ('ok')")
        _migrate_failure_patterns(conn)
        _migrate_failure_patterns(conn)
        self.assertEqual(conn.execute("SELECT fail_on_common FROM scripts").fetchall(), [(0,)])
        self.assertEqual(conn.execute("SELECT failed_by FROM runs").fetchall(), [(None,)])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM failure_rules").fetchone(), (0,))
        conn.close()

    def test_record_run_keeps_a_reason_and_list_runs_stays_11_wide(self):
        reason = {"rule": "x", "common": False, "line": "x", "line_no": 1}
        failed = self.db.record_run(RUN_SCRIPT, name="S", script_id=self.sid,
                                    started_at="2026-01-01T00:00:00", status="error",
                                    exit_code=0, failed_by=reason)
        passed = self.db.record_run(RUN_SCRIPT, name="S", script_id=self.sid,
                                    started_at="2026-01-01T00:00:01", status="ok")
        self.assertEqual(self.db.run_failures([failed, passed]), {failed: reason})
        self.assertEqual(self.db.run_failures([]), {})
        self.assertTrue(all(len(r) == 11 for r in self.db.list_runs()))

    def test_deleting_a_script_takes_its_failure_rules(self):
        other = self.db.add("T", "/t.py", "", "", "G")
        self.db.set_failure_rules(self.sid, ["a"], True)
        self.db.set_failure_rules(other, ["b"], False)
        self.db.delete(self.sid)
        self.assertEqual(self.db.failure_rules(self.sid), ([], False))
        self.assertEqual(self.db.failure_rules(other), (["b"], False))
        self.db.delete_all()
        with self.db._connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM failure_rules").fetchone(),
                             (0,))


class TestRunnerFailurePatterns(unittest.TestCase):
    def _job(self):
        return Job(1, "script", 1, None, "t", "job:1", "g")

    def _run(self, code, fail_on, token=None):
        q = _queue.Queue()
        job = self._job()
        run_subprocess(q, job, [sys.executable, "-c", code], "t", 1,
                       step_token=token, fail_on=fail_on)
        return list(q.queue), job

    def test_a_zero_exit_with_a_match_fails_and_keeps_the_hit(self):
        items, job = self._run("print('ok'); print('error: boom')",
                               failurepatterns.compile_rules([], True))
        done = items[-1]
        self.assertEqual((len(done), done[0], done[3], done[4]),
                         (6, "done_tag", "error", "stderr"))
        self.assertIn('✗ matched "error:" (common pattern) on line 2: error: boom',
                      done[5])
        self.assertIn("exit code 0", done[5])
        self.assertEqual(job.rule_hits[None].as_dict(),
                         {"rule": "error:", "common": True, "line": "error: boom",
                          "line_no": 2})
        self.assertIn(("error_line", 1, "error: boom\n"), items)

    def test_a_warning_line_never_fails_the_run(self):
        items, job = self._run("print('warning: careful'); print('ok')",
                               failurepatterns.compile_rules([], True))
        self.assertEqual(items[:2], [("warning_line", 1, "warning: careful\n"),
                                     ("stdout", 1, "ok\n")])
        self.assertEqual((items[-1][3], items[-1][4]), ("ok", "ok"))
        self.assertEqual(job.rule_hits, {})

    def test_matched_lines_carry_the_token(self):
        items, _job = self._run("print('ok'); print('WARNING x'); print('FAILED')",
                                failurepatterns.compile_rules([], True), token=4)
        self.assertEqual(items[:3], [("stdout", 1, "ok\n", 4),
                                     ("warning_line", 1, "WARNING x\n", 4),
                                     ("error_line", 1, "FAILED\n", 4)])

    def test_a_partial_last_line_is_marked(self):
        items, _job = self._run("import sys; sys.stdout.write('ok\\nFAILED')",
                                failurepatterns.compile_rules([], True))
        self.assertEqual(items[:2], [("stdout", 1, "ok\n"), ("error_line", 1, "FAILED")])

    def test_a_token_keeps_the_seven_wide_tuple(self):
        items, job = self._run("print('FAILED')", failurepatterns.compile_rules([], True),
                               token=4)
        self.assertEqual((len(items[-1]), items[-1][3], items[-1][6]), (7, "error", 4))
        self.assertEqual(job.rule_hits[4].rule, "FAILED")

    def test_a_partial_last_line_still_matches(self):
        _items, job = self._run("import sys; sys.stdout.write('ok\\nFAILED')",
                                failurepatterns.compile_rules([], True))
        self.assertEqual((job.rule_hits[None].line, job.rule_hits[None].line_no),
                         ("FAILED", 2))

    def test_no_rules_is_todays_path(self):
        items, job = self._run("print('error: boom')", None)
        self.assertEqual(items[0], ("stdout", 1, "error: boom\n"))
        self.assertEqual((len(items), items[-1][3], items[-1][4]), (2, "ok", "ok"))
        self.assertTrue(items[-1][5].startswith("\n  exit code 0  ·  "))
        self.assertEqual(job.rule_hits, {})

    def test_a_nonzero_exit_that_matches_keeps_the_hit(self):
        items, job = self._run("import sys; print('Traceback'); sys.exit(3)",
                               failurepatterns.compile_rules([], True))
        self.assertEqual((items[-1][3], items[-1][4]), ("error", "stderr"))
        self.assertIn("exit code 3", items[-1][5])
        self.assertEqual(job.rule_hits[None].rule, "Traceback")

    def test_the_done_log_names_the_rule_not_the_line(self):
        with self.assertLogs("ryos.runner", level="INFO") as logs:
            self._run("print('error: secret-text')", failurepatterns.compile_rules([], True))
        done = [m for m in logs.output if "Done:" in m]
        self.assertTrue(done and "'error:'" in done[0] and "line 1" in done[0], done)
        self.assertFalse([m for m in logs.output if "secret-text" in m])


class TestJobHostPassesFailurePatterns(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = ScriptDB(self.tmp / "t.db")
        self.db.create_group("G")
        self.script = self.tmp / "s.py"
        self.script.write_text("pass\n", encoding="utf-8")

    def _fail_on(self, sid):
        from ryos.jobhost import JobHost
        seen = []

        def fake_run(*args, **kwargs):
            seen.append(kwargs["fail_on"])

        host = JobHost(self.db, {"launcher_release_seconds": 0},
                       call_later=lambda s, fn: None, on_output=lambda *a, **k: None)
        with mock.patch("ryos.jobhost.run_subprocess", fake_run):
            host.run_script(sid, "s", str(self.script), "", sys.executable)
            end = time.time() + 5
            while not seen and time.time() < end:
                time.sleep(0.01)
        self.assertEqual(len(seen), 1)
        return seen[0]

    def test_none_without_rules(self):
        sid = self.db.add("s", str(self.script), "", sys.executable, "G")
        self.assertIsNone(self._fail_on(sid))

    def test_the_rules_when_set(self):
        sid = self.db.add("s", str(self.script), "", sys.executable, "G")
        self.db.set_failure_rules(sid, ["boom"], True)
        rules = self._fail_on(sid)
        self.assertEqual([r.pattern for r in rules],
                         ["boom", *failurepatterns.COMMON_PATTERNS])

    def test_none_for_a_launcher(self):
        sid = self.db.add("s", str(self.script), "", sys.executable, "G", 0, 1)
        self.db.set_failure_rules(sid, ["boom"], True)
        self.assertIsNone(self._fail_on(sid))


from ryos import estimate  # noqa: E402


class TestTimeLeft(unittest.TestCase):
    """The usual duration of an item, from its history, and how it is said."""

    def _row(self, status, seconds, start="2026-10-05T10:00:00"):
        started = datetime.datetime.fromisoformat(start)
        end = (started + datetime.timedelta(seconds=seconds)).isoformat()
        return (1, 5, None, "script", "s", start, end, status, 0, None, "manual")

    def _oks(self, *seconds):
        return [self._row("ok", sec) for sec in seconds]

    def test_nothing_before_three_successful_runs(self):
        self.assertIsNone(estimate.usual_seconds([]))
        self.assertIsNone(estimate.usual_seconds(self._oks(10, 20)))
        self.assertEqual(estimate.describe(None, 5), "")

    def test_appears_at_three(self):
        self.assertEqual(estimate.usual_seconds(self._oks(10, 20, 60)), 20)

    def test_median_of_the_ten_newest_only(self):
        rows = self._oks(*range(1, 11)) + self._oks(1000, 1000)
        self.assertEqual(estimate.usual_seconds(rows), 5.5)

    def test_an_even_count_takes_the_middle_two(self):
        self.assertEqual(estimate.usual_seconds(self._oks(10, 20, 30, 40)), 25)

    def test_failed_and_stopped_runs_do_not_count(self):
        noise = [self._row(s, 900) for s in ("error", "stopped", "error", "stopped")]
        self.assertIsNone(estimate.usual_seconds(self._oks(10, 20) + noise))
        self.assertEqual(estimate.usual_seconds(noise + self._oks(10, 20, 60)), 20)

    def test_unreadable_or_negative_stamps_are_skipped(self):
        broken = [(1, 5, None, "script", "s", "nonsense", None, "ok", 0, None, "manual"),
                  self._row("ok", -5)]
        self.assertIsNone(estimate.usual_seconds(broken + self._oks(10, 20)))
        self.assertEqual(estimate.usual_seconds(broken + self._oks(10, 20, 60)), 20)

    def test_time_left_words(self):
        self.assertEqual(estimate.time_left(720, 480), "about 4 min left")
        self.assertEqual(estimate.time_left(720, 450), "about 5 min left")
        self.assertEqual(estimate.time_left(40, 10), "about 30s left")
        self.assertEqual(estimate.time_left(40, 39.2), "about 1s left")
        self.assertEqual(estimate.time_left(4000, 0), "about 1 h 07 min left")
        self.assertEqual(estimate.time_left(None, 5), "")

    def test_past_the_median_it_stays_sensible(self):
        for elapsed in (720, 7200, 720000):
            with self.subTest(elapsed=elapsed):
                self.assertEqual(estimate.time_left(720, elapsed),
                                 "taking longer than usual")
        self.assertEqual(estimate.describe(1, 50),
                         "usually 1s  ·  taking longer than usual")

    def test_describe(self):
        self.assertEqual(estimate.describe(720, 480),
                         "usually 12 min  ·  about 4 min left")

    def test_span(self):
        self.assertEqual(estimate.span(45), "45s")
        self.assertEqual(estimate.span(0.2), "1s")
        self.assertEqual(estimate.span(720), "12 min")
        self.assertEqual(estimate.span(3900), "1 h 05 min")

    def test_for_item_reads_its_own_kind(self):
        db = _make_db()
        sid = db.add("s", "/s.py", "", "", "G")
        pid = db.create_pipeline("p", "G")
        start = datetime.datetime(2026, 10, 5, 10, 0, 0)

        def record(kind, secs, **ids):
            db.record_run(kind, name="x", started_at=start,
                          finished_at=start + datetime.timedelta(seconds=secs),
                          status="ok", exit_code=0, **ids)

        for secs in (10, 20, 30):
            record(RUN_SCRIPT, secs, script_id=sid)
            record(RUN_PIPELINE, secs * 2, pipeline_id=pid)
        for _ in range(5):
            db.record_run(RUN_STEP, name="step", started_at=start,
                          finished_at=start + datetime.timedelta(seconds=1),
                          status="ok", exit_code=0, script_id=sid, pipeline_id=pid,
                          step_index=1)
        self.assertEqual(estimate.for_item(db, "script", sid), 20)
        self.assertEqual(estimate.for_item(db, "pipeline", pid), 40)
        other = db.add("o", "/o.py", "", "", "G")
        self.assertIsNone(estimate.for_item(db, "script", other))


from ryos import stats  # noqa: E402


class TestRunStats(unittest.TestCase):
    BASE = datetime.datetime(2026, 10, 5, 10, 0, 0)

    def _record(self, db, kind, minute, status, seconds=1, **ids):
        start = self.BASE + datetime.timedelta(minutes=minute)
        db.record_run(kind, name=ids.pop("name", "x"), started_at=start,
                      finished_at=start + datetime.timedelta(seconds=seconds),
                      status=status, exit_code=None, **ids)

    def _row(self, status, seconds, minute=0, step=None, script=5, name="s"):
        start = self.BASE + datetime.timedelta(minutes=minute)
        end = start + datetime.timedelta(seconds=seconds)
        return (1, script, None, "script", name, start.isoformat(),
                end.isoformat(), status, 0, step, "manual")

    def _oks(self, *seconds):
        return [self._row("ok", sec) for sec in seconds]

    def test_a_script_counts_its_own_runs_only(self):
        db = _make_db()
        sid = db.add("s", "/s.py", "", "", "G")
        pid = db.create_pipeline("p", "G")
        older = [("error", 1), ("error", 1), ("stopped", 1), (None, 1)]
        newer = [("ok", 10), ("ok", 10), ("ok", 10), ("ok", 12), ("ok", 12), ("ok", 12)]
        for minute, (status, seconds) in enumerate(older + newer):
            self._record(db, RUN_SCRIPT, minute, status, seconds, script_id=sid)
        self._record(db, RUN_STEP, 30, "error", script_id=sid, pipeline_id=pid,
                     step_index=1)
        found = stats.for_item(db, "script", sid)
        self.assertEqual((found.runs, found.passed, found.failed, found.stopped),
                         (10, 6, 2, 1))
        self.assertEqual(stats.success_percent(found.passed, found.failed), 75)
        self.assertEqual(found.usual_seconds, 11.0)
        self.assertEqual(found.trend, stats.Trend("slower", 20))
        self.assertIsNone(found.fails_most)
        self.assertEqual(stats.summary_line(found),
                         "Success rate 75%, 6 of 8 finished runs  \u00b7  "
                         "Usual time 11s, lately 20% slower")

    def test_a_pipeline_names_the_step_that_fails_most(self):
        db = _make_db()
        fetch = db.add("fetch", "/f.py", "", "", "G")
        build = db.add("build", "/b.py", "", "", "G")
        pid = db.create_pipeline("p", "G")
        for minute, status in enumerate(("ok", "ok", "error", "error", "stopped")):
            self._record(db, RUN_PIPELINE, minute * 10, status, pipeline_id=pid)

        def step(minute, status, index, script, name):
            self._record(db, RUN_STEP, minute, status, script_id=script,
                         pipeline_id=pid, step_index=index, name=name)

        for minute in (0, 10, 20, 30):
            step(minute, "ok", 1, fetch, "fetch")
        step(40, "error", 1, fetch, "fetch")
        step(21, "error", 2, build, "build")
        step(22, "error", 2, build, "build")
        step(31, "error", 2, build, "build")
        found = stats.for_item(db, "pipeline", pid)
        self.assertEqual((found.runs, found.passed, found.failed, found.stopped),
                         (5, 2, 2, 1))
        self.assertEqual(stats.facts(found),
                         [("Success rate", "50%, 2 of 4 finished runs"),
                          ("Fails most", "step 2 build, 3 times")])

    def test_a_tie_goes_to_the_latest_failure(self):
        db = _make_db()
        one = db.add("one", "/1.py", "", "", "G")
        three = db.add("three", "/3.py", "", "", "G")
        pid = db.create_pipeline("p", "G")
        self._record(db, RUN_PIPELINE, 0, "error", pipeline_id=pid)
        for minute, index, script, name in ((2, 1, one, "one"), (3, 1, one, "one"),
                                            (1, 3, three, "old name"),
                                            (4, 3, three, "three")):
            self._record(db, RUN_STEP, minute, "error", script_id=script,
                         pipeline_id=pid, step_index=index, name=name)
        self.assertEqual(stats.for_item(db, "pipeline", pid).fails_most,
                         stats.StepFailures(3, "three", 2))

    def test_the_trend_limits(self):
        self.assertIsNone(stats.trend(self._oks(1, 2, 3, 4, 5)))
        self.assertEqual(stats.trend(self._oks(20, 20, 20, 10, 12, 14, 1000)),
                         stats.Trend("slower", 67))
        self.assertEqual(stats.trend(self._oks(8, 8, 8, 10, 10, 10)),
                         stats.Trend("faster", 20))
        self.assertEqual(stats.trend(self._oks(.2, .2, .2, .4, .4, .4)),
                         stats.Trend("steady", None))
        self.assertEqual(stats.trend(self._oks(105, 105, 105, 100, 100, 100)),
                         stats.Trend("steady", None))
        self.assertEqual(stats.trend(self._oks(5, 5, 5, 0, 0, 0)),
                         stats.Trend("slower", None))
        self.assertEqual(stats.trend(self._oks(0, 0, 0, 5, 5, 5)),
                         stats.Trend("faster", None))
        self.assertIn(("Usual time", "2s, lately slower"),
                      stats.facts(stats.compute(self._oks(5, 5, 5, 0, 0, 0))))
        self.assertIn(("Usual time", "10s, steady"),
                      stats.facts(stats.compute(self._oks(10, 10, 10, 10, 10, 10))))
        self.assertIn(("Usual time", "10s"),
                      stats.facts(stats.compute(self._oks(10, 10, 10))))

    def test_the_percent_and_nothing_finished(self):
        for passed, failed, want in ((199, 1, 99), (1, 199, 1), (0, 3, 0),
                                     (3, 0, 100), (2, 1, 67), (1, 7, 13),
                                     (0, 0, None)):
            with self.subTest(passed=passed, failed=failed):
                self.assertEqual(stats.success_percent(passed, failed), want)
        stopped = [self._row("stopped", 1), self._row(None, 1)]
        found = stats.compute(stopped, [self._row("error", 1, step=1)])
        self.assertEqual((stats.facts(found), stats.summary_line(found),
                          found.fails_most), ([], "", None))
        self.assertEqual(stats.facts(stats.compute(self._oks(1))),
                         [("Success rate", "100%, 1 of 1 finished run")])
        once = stats.compute([self._row("error", 1)],
                             [self._row("error", 1, name="build")])
        self.assertIn(("Fails most", "build, once"), stats.facts(once))

    def test_a_right_to_left_step_name_keeps_the_count_after_it(self):
        name = "\u0628\u0646\u0627\u0621"
        found = stats.compute([self._row("error", 1)],
                              [self._row("error", 1, step=2, name=name)])
        self.assertIn(("Fails most", f"step 2 {name}\u200e, once"), stats.facts(found))
        self.assertEqual(found.fails_most.name, name)

    def test_steps_older_than_the_counted_runs_are_left_out(self):
        runs = [self._row("ok", 1, minute=m) for m in range(300, 100, -1)]
        old = self._row("error", 1, minute=100, step=1, name="old")
        self.assertIsNone(stats.compute(runs, [old]).fails_most)
        first = self._row("error", 1, minute=101, step=2, name="first")
        self.assertEqual(stats.compute(runs, [first, old]).fails_most,
                         stats.StepFailures(2, "first", 1))
        self.assertEqual(stats.compute(runs[:199], [old]).fails_most,
                         stats.StepFailures(1, "old", 1))


from ryos import runoutput  # noqa: E402


class TestRunOutput(unittest.TestCase):
    """One run's saved output file (ryos/runoutput.py), with a small cap."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.path = self.tmp / "runs" / "20261224-101500-0a1b2c3d.txt"

    def output(self, limit=200):
        out = runoutput.RunOutput(self.path, limit)
        self.addCleanup(out.close)
        return out

    def test_the_limits(self):
        self.assertEqual((runoutput.MAX_BYTES, runoutput.MAX_TOTAL_BYTES,
                          runoutput.ORPHAN_DAYS), (1048576, 1073741824, 7))

    def test_a_key_starts_with_the_time_and_never_repeats(self):
        now = datetime.datetime(2026, 12, 24, 10, 15, 0)
        first, second = runoutput.new_key(now), runoutput.new_key(now)
        self.assertRegex(first, r"^20261224-101500-[0-9a-f]{8}$")
        self.assertNotEqual(first, second)

    def test_text_is_saved_as_it_came(self):
        out = self.output()
        out.write("")
        self.assertFalse(self.path.exists())
        out.write("one\n")
        out.write("caf\u00e9 \u2713 \udc80\n")
        out.flush()
        self.assertEqual(self.path.read_bytes(), b"one\ncaf\xc3\xa9 \xe2\x9c\x93 ?\n")

    def test_the_newest_lines_are_kept_under_the_marker(self):
        out = self.output()
        for i in range(500):
            out.write(f"line {i:03}\n")
            out.flush()
            self.assertLessEqual(self.path.stat().st_size, 400)
        out.close()
        data = self.path.read_bytes()
        self.assertLessEqual(len(data), 200)
        lines = data.decode("utf-8").splitlines()
        self.assertEqual(lines[0], "[Earlier output was dropped: RYOS keeps the "
                                   "newest 1 MB of a run.]")
        self.assertEqual(lines[-1], "line 499")
        self.assertGreaterEqual(len(lines), 8)
        self.assertEqual(lines[1:], [f"line {i:03}" for i in
                                     range(501 - len(lines), 500)])

    def test_one_write_past_the_cap_keeps_its_end(self):
        out = self.output()
        out.write("first\n")
        out.write("".join(f"line {i:03}\n" for i in range(500)))
        out.flush()
        data = self.path.read_bytes()
        self.assertLessEqual(len(data), 200)
        self.assertTrue(data.startswith(b"[Earlier output was dropped"))
        self.assertTrue(data.endswith(b"line 498\nline 499\n"))

    def test_a_long_line_is_cut_between_characters(self):
        for pad in range(3):
            with self.subTest(pad=pad):
                out = self.output(200 + pad)
                out.write("\u2713" * 400)
                out.close()
                data = self.path.read_bytes()
                self.assertLessEqual(len(data), 200 + pad)
                kept = data.decode("utf-8").splitlines()[1]
                self.assertEqual(set(kept), {"\u2713"})
                self.assertGreater(len(kept), 30)
                self.path.unlink()

    def test_text_after_a_close_is_added(self):
        out = self.output()
        out.write("before\n")
        out.close()
        out.write("after\n")
        out.close()
        self.assertEqual(self.path.read_bytes(), b"before\nafter\n")

    def test_a_folder_that_cannot_be_made_is_one_warning(self):
        self.path.parent.write_text("a file, not a folder", encoding="utf-8")
        out = self.output()
        with self.assertLogs("ryos.runoutput", "WARNING") as logs:
            out.write("one\n")
            out.write("two\n")
            out.flush()
            out.close()
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(self.path.parent.read_text(encoding="utf-8"),
                         "a file, not a folder")

    def test_a_write_that_fails_midway_is_one_warning(self):
        class Broken:
            closed = 0

            def write(self, _data):
                raise OSError(28, "No space left on device")

            def close(self):
                self.closed += 1
                raise OSError(28, "No space left on device")

        out = self.output()
        out.write("one\n")
        out._file.close()
        out._file = broken = Broken()
        with self.assertLogs("ryos.runoutput", "WARNING") as logs:
            out.write("two\n")
            out.write("three\n")
            out.close()
        self.assertEqual((len(logs.records), broken.closed), (1, 1))
        self.assertEqual(self.path.read_bytes(), b"one\n")


class TestRunOutputStorage(unittest.TestCase):
    """The key in the history row, and files that go with their rows."""

    OLD, NEW, SHARED = ("20260101-000000-00000001", "20260101-000000-00000002",
                        "20260101-000000-00000003")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.runs = self.tmp / "runs"
        self.runs.mkdir()
        self.db = ScriptDB(self.tmp / "t.db", runs_dir=self.runs)
        self.db.create_group("G")
        self.sid = self.db.add("S", "/s.py", "", "", "G")
        self.now = datetime.datetime.now()

    def saved(self, name, days_old=0.0, size=4):
        path = self.runs / name
        path.write_bytes(b"x" * size)
        stamp = (self.now - datetime.timedelta(days=days_old)).timestamp()
        os.utime(path, (stamp, stamp))
        return path

    def record(self, key, days_old=0, kind=RUN_SCRIPT, **ids):
        return self.db.record_run(
            kind, name="S", started_at=self.now - datetime.timedelta(days=days_old),
            status="ok", output_key=key, **(ids or {"script_id": self.sid}))

    def left(self):
        return sorted(p.name for p in self.runs.iterdir())

    def test_the_migration_adds_one_empty_column_and_is_safe_twice(self):
        from contextlib import closing
        from ryos.db import _migrate_run_output
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, status TEXT)")
            conn.execute("INSERT INTO runs (status) VALUES ('ok')")
            _migrate_run_output(conn)
            _migrate_run_output(conn)
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(runs)")],
                             ["id", "status", "output_key"])
            self.assertEqual(conn.execute("SELECT output_key FROM runs").fetchall(),
                             [(None,)])

    def test_every_fixture_upgrades_with_no_key_set(self):
        from contextlib import closing
        fixtures = sorted(FIXTURE_DBS.glob("*.db"))
        self.assertTrue(fixtures)
        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                copy = self.tmp / fixture.name
                shutil.copyfile(fixture, copy)
                ScriptDB(copy)
                with closing(sqlite3.connect(copy)) as conn:
                    self.assertEqual(
                        conn.execute("PRAGMA user_version").fetchone(), (SCHEMA_VERSION,))
                    self.assertEqual(conn.execute(
                        "SELECT COUNT(*) FROM runs WHERE output_key IS NOT NULL").fetchone(),
                        (0,))

    def test_run_outputs_gives_only_rows_with_a_key(self):
        with_key, without = self.record(self.NEW), self.record(None)
        self.assertEqual(self.db.run_outputs([with_key, without]), {with_key: self.NEW})
        self.assertEqual(self.db.run_outputs([]), {})
        self.assertEqual(self.db.run_outputs(range(with_key, with_key + 1200)),
                         {with_key: self.NEW})
        self.assertEqual({len(r) for r in self.db.list_runs()}, {11})

    def test_pruning_takes_the_file_with_its_row(self):
        self.record(self.OLD, days_old=200)
        self.record(self.NEW, days_old=1)
        self.saved(f"{self.OLD}.txt")
        self.saved(f"{self.NEW}.txt")
        self.assertEqual(self.db.prune_runs(0), 0)
        self.assertEqual(self.left(), [f"{self.OLD}.txt", f"{self.NEW}.txt"])
        self.assertEqual(self.db.prune_runs(90), 1)
        self.assertEqual(self.left(), [f"{self.NEW}.txt"])

    def test_a_shared_file_goes_with_its_last_row(self):
        pid = self.db.create_pipeline("P", "G")
        self.record(self.SHARED, kind=RUN_STEP, script_id=self.sid, pipeline_id=pid)
        self.record(self.SHARED, kind=RUN_PIPELINE, pipeline_id=pid)
        self.record(self.NEW)
        self.saved(f"{self.SHARED}.txt")
        self.saved(f"{self.NEW}.txt")
        self.assertEqual(self.db.clear_runs(script_id=self.sid), 2)
        self.assertEqual(self.left(), [f"{self.SHARED}.txt"])
        self.assertEqual(self.db.clear_runs(pipeline_id=pid), 1)
        self.assertEqual(self.left(), [])

    def test_deleting_the_script_keeps_its_file(self):
        self.record(self.NEW)
        self.saved(f"{self.NEW}.txt")
        self.db.delete(self.sid)
        self.assertEqual(self.left(), [f"{self.NEW}.txt"])
        self.assertEqual(self.db.clear_runs(), 1)
        self.assertEqual(self.left(), [])

    def test_without_a_runs_folder_nothing_is_deleted(self):
        self.record(self.NEW)
        self.saved(f"{self.NEW}.txt", days_old=30)
        plain = ScriptDB(self.tmp / "t.db")
        self.assertEqual(plain.clear_runs(), 1)
        self.assertEqual(plain.sweep_outputs(), 0)
        self.assertEqual(self.left(), [f"{self.NEW}.txt"])

    def test_the_start_up_tidy_takes_only_old_files_with_no_row(self):
        from ryos.history import prune_run_history
        self.record(self.NEW)
        self.saved(f"{self.NEW}.txt", days_old=30)
        self.saved("20260101-000000-0000000a.txt", days_old=8)
        self.saved("20260101-000000-0000000b.txt", days_old=6)
        self.saved("notes.txt", days_old=30)
        self.saved("20260101-000000-0000000c.log", days_old=30)
        self.assertEqual(prune_run_history(self.db, {"history_retention_days": 0}), 0)
        self.assertEqual(self.left(), [f"{self.NEW}.txt", "20260101-000000-0000000b.txt",
                                       "20260101-000000-0000000c.log", "notes.txt"])

    def test_a_tidy_that_fails_does_not_stop_start_up(self):
        from ryos.history import prune_run_history
        self.record(self.OLD, days_old=200)
        with (mock.patch.object(self.db, "sweep_outputs", side_effect=OSError("no")),
              self.assertLogs("ryos.history", "WARNING")):
            self.assertEqual(prune_run_history(self.db, {}), 1)

    def test_the_total_limit_removes_the_oldest_first(self):
        names = [f"20260101-000000-0000000{i}.txt" for i in range(1, 5)]
        for name, age in zip(names, (1, 4, 2, 3)):
            self.saved(name, days_old=age, size=100)
        self.saved("notes.txt", days_old=9, size=1000)
        keep = {n[:-4] for n in names}
        self.assertEqual(runoutput.sweep(self.runs, keep, self.now, max_total=400), 0)
        self.assertEqual(runoutput.sweep(self.runs, keep, self.now, max_total=250), 2)
        self.assertEqual(self.left(), [names[0], names[2], "notes.txt"])

    def test_a_file_that_cannot_be_removed_is_passed_over(self):
        names = [f"20260101-000000-0000000{i}.txt" for i in range(1, 4)]
        for name, age in zip(names, (3, 2, 1)):
            self.saved(name, days_old=age, size=100)
        real = Path.unlink

        def unlink(path, missing_ok=False):
            if path.name == names[0]:
                raise PermissionError(13, "in use")
            real(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", unlink):
            self.assertEqual(runoutput.sweep(self.runs, set(), self.now, max_total=200), 1)
        self.assertEqual(self.left(), [names[0], names[2]])

    def test_a_missing_folder_is_nothing_to_tidy(self):
        self.assertEqual(runoutput.sweep(self.tmp / "none", set(), self.now), 0)


class TestPipelineParamRules(unittest.TestCase):
    PARAMS = [("TARGET", "staging"), ("Note", "")]

    def test_the_box_reads_and_writes_the_same_list(self):
        text = "TARGET=staging\n\n  Note =\nURL=https://x/?a=b"
        params, problem = pipelineparams.parse_text(text)
        self.assertIsNone(problem)
        self.assertEqual(params, [("TARGET", "staging"), ("Note", ""),
                                  ("URL", "https://x/?a=b")])
        self.assertEqual(pipelineparams.format_text(params),
                         "TARGET=staging\nNote=\nURL=https://x/?a=b")
        self.assertEqual(pipelineparams.parse_text(""), ([], None))

    def test_a_bad_line_is_named_never_skipped(self):
        for bad in ("no equals", "=x", "# note=1", "1A=x", "A B=x", "A-B=x",
                    "Path=x", "comspec=x", "ok=again", "N" * 65 + "=x", "A=\0"):
            with self.subTest(line=bad):
                params, problem = pipelineparams.parse_text(f"\nOK=1\n{bad}\nLATER=2")
                self.assertEqual(params, [])
                self.assertEqual(problem.line, 3)
                self.assertTrue(problem.message.startswith("Line 3: "), problem.message)

    def test_names(self):
        for good in ("A", "_", "a1_B", "N" * 64, "PATHS"):
            self.assertIsNone(pipelineparams.name_problem(good), good)
        for bad in ("", "1a", "a b", "a=b", "N" * 65, "\u00e9", "A\n",
                    "PATH", "pathext", "SystemRoot", "ComSpec", "windir"):
            self.assertIsNotNone(pipelineparams.name_problem(bad), bad)

    def test_defaults_alone(self):
        for given in (None, {}):
            self.assertEqual(pipelineparams.resolve(self.PARAMS, given),
                             ({"TARGET": "staging", "Note": ""}, None))
        self.assertEqual(pipelineparams.resolve([], None), ({}, None))

    def test_a_given_value_wins_whatever_its_case(self):
        self.assertEqual(pipelineparams.resolve(self.PARAMS, {"target": "live", "NOTE": "hi"}),
                         ({"TARGET": "live", "Note": "hi"}, None))
        self.assertEqual(pipelineparams.resolve(self.PARAMS, {"TARGET": ""}),
                         ({"TARGET": "", "Note": ""}, None))

    def test_an_unknown_name_is_refused_with_the_ones_there_are(self):
        values, problem = pipelineparams.resolve(self.PARAMS, {"TRAGET": "live"})
        self.assertEqual(values, {})
        self.assertEqual(problem, "There is no parameter 'TRAGET'. "
                                  "This pipeline has: TARGET, Note.")
        self.assertIn("has: none", pipelineparams.resolve([], {"A": "1"})[1])

    def test_assignments(self):
        parse = pipelineparams.parse_assignments
        self.assertEqual(parse([]), ({}, None))
        self.assertEqual(parse(["A=1=2", "B="]), ({"A": "1=2", "B": ""}, None))
        self.assertEqual(parse(["A=1", "a=2", "A=3"]), ({"A": "3"}, None))
        for bad in ("A", "=1", ""):
            self.assertEqual(parse(["B=1", bad])[0], {})
            self.assertIn("NAME=VALUE", parse(["B=1", bad])[1])

    def test_it_asks_only_with_parameters_and_a_step(self):
        self.assertTrue(pipelineparams.should_ask(self.PARAMS, [("step",)]))
        self.assertFalse(pipelineparams.should_ask(self.PARAMS, []))
        self.assertFalse(pipelineparams.should_ask([], [("step",)]))

    def test_an_import_keeps_only_what_the_editor_could_show(self):
        raw = [{"name": "A", "default": " 1 "}, {"name": "a", "default": "2"},
               {"name": "B"}, {"name": "PATH", "default": "x"},
               {"name": "C", "default": "x\ny"}, {"name": "D", "default": "\0"},
               {"name": "E", "default": 5}, {"name": None}, "F=1", None]
        self.assertEqual(pipelineparams.clean(raw), [("A", "1"), ("B", "")])
        for junk in (None, "A=1", {"name": "A"}, 7):
            self.assertEqual(pipelineparams.clean(junk), [])


class TestPipelineParamStorage(unittest.TestCase):
    PARAMS = [("ZED", "1"), ("Alpha", ""), ("MID", "\u65e5\u672c")]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = _make_db()
        self.db.create_group("G")
        self.db.create_group("H")
        self.sid = self.db.add("S", "/s.py", "", "", "G")
        self.pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(self.pid, self.sid)
        self.db.set_pipeline_params(self.pid, self.PARAMS)
        self.other = self.db.create_pipeline("Other", "H")
        self.db.set_pipeline_params(self.other, [("KEEP", "me")])

    def rows(self, db=None):
        with (db or self.db)._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM pipeline_params").fetchone()[0]

    def test_kept_in_order_and_replaced(self):
        self.assertEqual(self.db.pipeline_params(self.pid), self.PARAMS)
        self.db.set_pipeline_params(self.pid, [("ONE", "x")])
        self.assertEqual(self.db.pipeline_params(self.pid), [("ONE", "x")])
        self.db.set_pipeline_params(self.pid, [])
        self.assertEqual(self.db.pipeline_params(self.pid), [])
        self.assertEqual(self.db.pipeline_params(self.other), [("KEEP", "me")])

    def test_the_migration_adds_an_empty_table_and_is_safe_twice(self):
        from contextlib import closing
        from ryos.db import _migrate_pipeline_params
        with closing(sqlite3.connect(":memory:")) as conn:
            _migrate_pipeline_params(conn)
            _migrate_pipeline_params(conn)
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(pipeline_params)")],
                             ["id", "pipeline_id", "name", "default_value", "sort_order"])
            self.assertEqual(conn.execute("SELECT * FROM pipeline_params").fetchall(), [])

    def test_every_fixture_upgrades_with_no_parameters(self):
        fixtures = sorted(FIXTURE_DBS.glob("*.db"))
        self.assertTrue(fixtures)
        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                copy = self.tmp / fixture.name
                shutil.copyfile(fixture, copy)
                self.assertEqual(self.rows(ScriptDB(copy)), 0)

    def test_deleting_a_pipeline_takes_its_parameters(self):
        self.db.delete_pipeline(self.pid)
        self.assertEqual(self.rows(), 1)
        self.assertEqual(self.db.pipeline_params(self.other), [("KEEP", "me")])

    def test_what_keeps_a_pipeline_keeps_its_parameters(self):
        self.db.delete_group("G")
        self.db.delete_all()
        self.assertEqual(self.db.pipeline_params(self.pid), self.PARAMS)

    def test_clone_and_copy_carry_them(self):
        self.db.clone_group("G", "G2")
        copies = {
            "clone": self.db.clone_pipeline(self.pid),
            "copy": cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, self.pid, "H"),
            "clone group": self.db.list_pipelines("G2")[0][0],
        }
        for how, new_id in copies.items():
            with self.subTest(how=how):
                self.assertNotEqual(new_id, self.pid)
                self.assertEqual(self.db.pipeline_params(new_id), self.PARAMS)
        self.db.set_pipeline_params(copies["clone"], [])
        self.assertEqual(self.db.pipeline_params(self.pid), self.PARAMS)

    def exported(self):
        path = self.tmp / "out.json"
        self.db.export_to_file(str(path))
        return path

    def test_a_round_trip_keeps_them_in_order(self):
        dst = _make_db()
        dst.import_from_file(str(self.exported()))
        self.assertEqual(dst.pipeline_params(dst.list_pipelines("G")[0][0]), self.PARAMS)
        self.assertEqual(dst.pipeline_params(dst.list_pipelines("H")[0][0]), [("KEEP", "me")])

    def test_import_replace_leaves_no_old_rows(self):
        path = self.exported()
        self.db.import_from_file(str(path), replace=True)
        self.assertEqual(self.rows(), len(self.PARAMS) + 1)
        new_id = self.db.list_pipelines("G")[0][0]
        self.assertNotEqual(new_id, self.pid)
        self.assertEqual(self.db.pipeline_params(new_id), self.PARAMS)

    def _import_with(self, change):
        data = json.loads(self.exported().read_text(encoding="utf-8"))
        change(data)
        path = self.tmp / "in.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        dst = _make_db()
        dst.import_from_file(str(path))
        return dst.pipeline_params(dst.list_pipelines("G")[0][0])

    def test_an_older_file_imports_with_none(self):
        def older(data):
            data["version"] = 7
            for p in data["pipelines"]:
                del p["params"]
        self.assertEqual(self._import_with(older), [])

    def test_hostile_entries_are_dropped(self):
        def hostile(data):
            data["pipelines"][0]["params"] = [
                {"name": "PATH", "default": "C:/evil"}, {"name": "OK", "default": "1"},
                {"name": "ok", "default": "2"}, {"name": "N", "default": "\0"}, 3]
        self.assertEqual(self._import_with(hostile), [("OK", "1")])


class TestPipelineParamsReachTheSteps(unittest.TestCase):
    def setUp(self):
        self.db = _make_db()
        self.db.create_group("G")
        self.path = str(Path(__file__).resolve())
        self.pid = self.db.create_pipeline("P", "G")
        self.reg = JobRegistry()
        self.q = _queue.Queue()
        self.outcomes = []
        self.launched = []
        self.ctl = JobController(
            self.reg, self.q, self.db,
            on_output=lambda *a: None, on_status=lambda *a: None,
            on_notify=lambda *a: None, on_started=lambda *a: None,
            on_finish=lambda *a: None, on_rename=lambda *a: None,
            launch=self._launch)

    def _launch(self, job, spec, name, sid, token=None):
        self.launched.append((name, spec.env))
        self.db.set_pipeline_params(self.pid, [("TARGET", "changed mid-run")])
        status = self.outcomes.pop(0) if self.outcomes else "ok"
        self.q.put(("done_tag", job.job_id, sid, status, "ok", "", token))

    def step(self, name, env_vars=None, **policy):
        sid = self.db.add(name, self.path, "", "python", "G", env_vars=env_vars)
        step_id = self.db.add_pipeline_step(self.pid, sid)
        if policy:
            self.db.set_step_policy(step_id, **policy)

    def plan(self, params=None):
        return self.ctl.plan_pipeline(self.pid, max_jobs=4, active_group="G",
                                      candidate_groups=["G"], params=params)

    def run_it(self, params=None):
        plan = self.plan(params)
        self.assertTrue(plan.ok, plan.refusal)
        job = self.ctl.new_job("pipeline", None, self.pid, "P", "G", pipeline_name="P",
                               pipeline_queue=plan.steps, pipeline_total=len(plan.steps),
                               param_values=plan.param_values)
        self.ctl.run_next_pipeline_step(job)
        self.ctl.pump()
        return self.launched

    def test_every_step_and_the_retry_get_the_values_fixed_at_start(self):
        self.step("one", retries=1)
        self.step("two")
        self.db.set_pipeline_params(self.pid, [("TARGET", "staging"), ("NOTE", "")])
        self.outcomes = ["error", "ok", "ok"]
        got = [(name, env["TARGET"], env["NOTE"])
               for name, env in self.run_it({"target": "live"})]
        self.assertEqual(got, [("one", "live", ""), ("one", "live", ""), ("two", "live", "")])

    def test_no_values_given_means_the_defaults(self):
        self.step("one")
        self.db.set_pipeline_params(self.pid, [("TARGET", "staging")])
        self.assertEqual(self.run_it()[0][1]["TARGET"], "staging")

    def test_the_value_wins_over_the_scripts_own_in_any_case(self):
        self.step("one", env_vars='{"Target": "script", "OWN": "kept"}')
        self.db.set_pipeline_params(self.pid, [("TARGET", "run")])
        env = self.run_it()[0][1]
        self.assertEqual({k: v for k, v in env.items() if k.upper() == "TARGET"},
                         {"TARGET": "run"})
        self.assertEqual(env["OWN"], "kept")
        self.assertIn("PATH", {k.upper() for k in env})

    def test_an_inherited_variable_gives_way_in_any_case(self):
        spec = build_run_spec(["python", "/s.py"], base_env={"tArGeT": "old", "PATH": "/bin"},
                              values={"TARGET": "new"})
        self.assertEqual(spec.env, {"PATH": "/bin", "TARGET": "new"})

    def test_a_pipeline_without_parameters_inherits_as_before(self):
        self.step("one")
        self.assertIsNone(self.run_it()[0][1])

    def test_an_unknown_name_is_refused(self):
        self.step("one")
        self.db.set_pipeline_params(self.pid, [("TARGET", "staging")])
        plan = self.plan({"NOPE": "1"})
        self.assertFalse(plan.ok)
        self.assertEqual((plan.refusal.title, plan.refusal.severity),
                         ("Unknown Parameter", "error"))
        self.assertIn("TARGET", plan.refusal.message)

    def test_an_empty_pipeline_keeps_its_own_refusal(self):
        self.db.set_pipeline_params(self.pid, [("TARGET", "staging")])
        self.assertEqual(self.plan({"NOPE": "1"}).refusal.title, "Empty Pipeline")


class TestStepValueLines(unittest.TestCase):
    def test_a_marked_line_gives_its_name_and_value(self):
        cases = {
            "::ryos set OUT=/tmp/a b\n": ("OUT", "/tmp/a b"),
            "::ryos set OUT=/tmp/a": ("OUT", "/tmp/a"),
            "\x1b[32m::ryos set OUT=green\x1b[0m\n": ("OUT", "green"),
            "::ryos set  OUT =  spaced  \n": ("OUT", "spaced"),
            "::ryos set OUT=k=v\n": ("OUT", "k=v"),
            "::ryos set OUT=\n": ("OUT", ""),
            '::ryos set OUT="q"\n': ("OUT", '"q"'),
            "::ryos set out_2=1\n": ("out_2", "1"),
            "::ryos set OUT=" + "x" * 32000 + "\n": ("OUT", "x" * 32000),
        }
        for line, (name, value) in cases.items():
            with self.subTest(line=line[:40]):
                self.assertEqual(stepvalues.parse_line(line), (name, value, None))

    def test_any_other_line_is_ordinary_output(self):
        for line in ("C:\\>echo ::ryos set OUT=1\n", "+ echo '::ryos set OUT=1'\n",
                     "print ::ryos set OUT=1 to pass it on\n", "  ::ryos set OUT=1\n",
                     "::RYOS set OUT=1\n", "::ryos settle OUT=1\n", "::ryos\n", "\n", ""):
            with self.subTest(line=line):
                self.assertIsNone(stepvalues.parse_line(line))

    def test_a_marked_line_that_cannot_be_used_says_why(self):
        cases = {
            "::ryos set OUT\n": "There is no =",
            "::ryos set\n": "There is no =",
            "::ryos set =1\n": "name is missing",
            "::ryos set 9x=1\n": "cannot be a name",
            "::ryos set PATH=x\n": "Windows needs",
            "::ryos set PythonPath=x\n": "changes how programs load",
            "::ryos set NODE_OPTIONS=x\n": "changes how programs load",
            "::ryos set PSModulePath=x\n": "changes how programs load",
            "::ryos set LD_PRELOAD=x\n": "changes how programs load",
            "::ryos set BASH_ENV=x\n": "changes how programs load",
            "::ryos set PYTHONHOME=x\n": "changes how programs load",
            "::ryos set PYTHONSTARTUP=x\n": "changes how programs load",
            "::ryos set OUT=a\0b\n": "cannot be passed on",
            "::ryos set OUT=" + "x" * 32001 + "\n": "longer than 32,000",
        }
        for line, words in cases.items():
            with self.subTest(line=line[:40]):
                _name, value, problem = stepvalues.parse_line(line)
                self.assertEqual(value, "")
                self.assertIn(words, problem)


class TestStepValuesReachLaterSteps(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = _make_db()
        self.db.create_group("G")
        self.pid = self.db.create_pipeline("P", "G")
        self.reg = JobRegistry()
        self.q = _queue.Queue()
        self.launched = []
        self.output = []
        self.ctl = JobController(
            self.reg, self.q, self.db,
            on_output=lambda tab, text, tag, step=None: self.output.append((text, tag)),
            on_status=lambda *a: None, on_notify=lambda *a: None,
            on_started=lambda *a: None, on_finish=lambda *a: None,
            on_rename=lambda *a: None,
            launch=lambda job, spec, name, sid, token=None: self.launched.append(
                (name, sid, token, spec.env)))

    def step(self, name, body="", env_vars=None, trigger=None, **policy):
        path = self.tmp / f"{name}.py"
        path.write_text(body, encoding="utf-8")
        sid = self.db.add(name, str(path), "", "python", "G", env_vars=env_vars)
        step_id = self.db.add_pipeline_step(self.pid, sid)
        if trigger:
            self.db.set_step_trigger_mode(step_id, trigger)
        if policy:
            self.db.set_step_policy(step_id, **policy)

    def start(self):
        plan = self.ctl.plan_pipeline(self.pid, max_jobs=4, active_group="G",
                                      candidate_groups=["G"])
        self.job = self.ctl.new_job("pipeline", None, self.pid, "P", "G", pipeline_name="P",
                                    pipeline_queue=plan.steps,
                                    pipeline_total=len(plan.steps),
                                    param_values=plan.param_values)
        self.ctl.run_next_pipeline_step(self.job)

    def latest(self, name):
        return [entry for entry in self.launched if entry[0] == name][-1]

    def say(self, name, *lines):
        token = self.latest(name)[2]
        for line in lines:
            self.q.put(("stdout", self.job.job_id, line, token))
        self.ctl.pump()

    def end(self, name, *lines, status="ok"):
        self.say(name, *lines)
        _name, sid, token, _env = self.latest(name)
        self.q.put(("done_tag", self.job.job_id, sid, status, "ok", "", token))
        self.ctl.pump()

    def env(self, name, *names):
        env = self.latest(name)[3] or {}
        wanted = {n.upper() for n in names}
        return {k: v for k, v in env.items() if k.upper() in wanted}

    def test_a_passed_value_beats_a_parameter_and_the_scripts_own_in_any_case(self):
        self.step("one")
        self.step("two", env_vars='{"Out": "script", "OWN": "kept"}')
        self.db.set_pipeline_params(self.pid, [("out", "param")])
        self.start()
        self.assertEqual(self.env("one", "out"), {"out": "param"})
        self.end("one", "::ryos set OUT=first\n", "::ryos set Out=last\n")
        self.assertEqual(self.env("two", "out"), {"Out": "last"})
        self.assertEqual(self.env("two", "own"), {"OWN": "kept"})

    def test_in_a_parallel_group_the_last_to_finish_wins(self):
        for order in (("left", "right"), ("right", "left")):
            with self.subTest(order=order):
                self.setUp()
                self.step("left", retries=1)
                self.step("right", trigger=TRIGGER_WITH)
                self.step("after")
                self.start()
                self.say("left", "::ryos set A=left\n")
                self.say("right", "::ryos set A=right\n")
                self.end(order[0])
                self.end(order[1])
                self.assertEqual(self.env("after", "A"), {"A": order[1]})

    def test_siblings_do_not_see_each_others_values_even_on_a_retry(self):
        self.step("left")
        self.step("right", trigger=TRIGGER_WITH, retries=1)
        self.step("after")
        self.start()
        self.end("left", "::ryos set A=left\n")
        self.end("right", status="error")
        self.assertEqual(self.env("right", "A"), {})

    def test_a_retried_attempts_values_are_dropped(self):
        self.step("one", retries=1)
        self.step("two")
        self.db.set_pipeline_params(self.pid, [("P", "1")])
        self.start()
        first = self.latest("one")[3]
        self.end("one", "::ryos set A=failed\n", "::ryos set P=failed\n", status="error")
        self.assertEqual(len(self.launched), 2)
        self.assertEqual(self.latest("one")[3], first)
        self.end("one")
        self.assertEqual(self.env("two", "A", "P"), {"P": "1"})

    def test_a_failed_final_attempt_still_passes_its_values_to_a_cleanup_step(self):
        self.step("one")
        self.step("cleanup", run_when="on_failure")
        self.start()
        self.end("one", "::ryos set MADE=half.zip\n", status="error")
        self.assertEqual(self.env("cleanup", "MADE"), {"MADE": "half.zip"})

    def test_a_launcher_passes_on_what_it_printed_before_it_was_released(self):
        self.step("server")
        self.step("two")
        self.step("three")
        self.start()
        self.say("server", "::ryos set A=before\n")
        _name, sid, token, _env = self.latest("server")
        self.assertTrue(self.ctl.release_launcher_step(self.job, token, sid))
        self.say("server", "::ryos set A=after\n", "::ryos set B=after\n")
        self.end("two")
        self.assertEqual(self.env("three", "A", "B"), {"A": "before"})

    def test_a_name_a_file_sets_but_the_run_did_not_is_empty(self):
        self.step("one", "print('::ryos set OUT=' + x)\n")
        self.step("skipped", "echo ::ryos set SKIPPED=1\n", run_when="on_failure")
        self.step("two")
        self.step("three", env_vars='{"Out": "own"}')
        with mock.patch.dict(os.environ, {"OUT": "inherited", "SKIPPED": "inherited"}):
            self.start()
            self.assertIsNone(self.latest("one")[3])
            self.end("one")
            self.assertEqual(self.env("two", "OUT", "SKIPPED"), {"OUT": "", "SKIPPED": ""})
            self.end("two")
            self.assertEqual(self.env("three", "OUT"), {"Out": "own"})

    def test_a_refused_line_is_shown_with_a_note_and_the_step_goes_on(self):
        self.step("one")
        self.step("two")
        self.start()
        self.output.clear()
        self.say("one", "::ryos set PATH=x")
        self.assertEqual(self.output[0], ("::ryos set PATH=x", None))
        self.assertEqual(self.output[1][1], "info")
        self.assertTrue(self.output[1][0].startswith("\n  \u21b3 value not passed on: PATH"),
                        self.output[1])
        self.end("one")
        self.assertEqual(self.latest("two")[3], None)

    def test_the_note_of_a_parallel_step_carries_its_prefix(self):
        self.step("left")
        self.step("right", trigger=TRIGGER_WITH)
        self.start()
        self.output.clear()
        self.say("right", "::ryos set OUT\n")
        note = self.output[1][0]
        self.assertIn("value not passed on", note)
        self.assertTrue(note.startswith(outputpanel.step_prefix("right")), note)


class TestStepValueFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def step(self, name, body, trigger="after", encoding="utf-8"):
        path = self.tmp / name
        path.write_text(body, encoding=encoding)
        return (0, 0, name, str(path), "", "", None, trigger)

    def test_what_each_language_sets_and_reads(self):
        steps = [
            self.step("a.bat", "@echo ::ryos set ZIP=%CD%\\a.zip\n", trigger="with"),
            self.step("b.ps1", 'Write-Output "::ryos set VER=1"\nWrite-Output $env:zip\n'),
            self.step("c.py", "import os\nprint('::ryos set TAG=' + os.environ['VER'])\n"),
            self.step("d.sh", 'echo "::ryos set URL=${TAG}/$ZIP"\n'),
            self.step("e.js", "console.log(process.env.URL, ZIPPED, process.env.TAGS)\n"),
            self.step("f.cmd", "echo !VER! %URL%\n"),
        ]
        self.assertEqual(stepvalues.flow(steps), [
            (("ZIP",), ()),
            (("VER",), ("ZIP",)),
            (("TAG",), ("VER",)),
            (("URL",), ("ZIP", "TAG")),
            ((), ("URL",)),
            ((), ("VER", "URL")),
        ])

    def test_a_step_does_not_use_what_a_step_beside_it_sets(self):
        steps = [
            self.step("a.py", "print('::ryos set A=1')\n"),
            self.step("b.py", "print('::ryos set B=1')\n"),
            self.step("c.py", "print('%A% %B%')\n", trigger="with"),
            self.step("d.py", "print('%B%')\n"),
        ]
        self.assertEqual(stepvalues.flow(steps), [
            (("A",), ()), (("B",), ()), ((), ("A",)), ((), ("B",))])
        steps[2] = self.step("c.py", "print('%A% %B%')\n")
        self.assertEqual(stepvalues.flow(steps)[2], ((), ("A", "B")))

    def test_only_usable_names_are_listed(self):
        self.assertEqual(stepvalues.names_set(
            "::ryos set PATH=1\n::ryos set PYTHONPATH=1\n::ryos set %N%=1\n"
            "::ryos set A=1\n::ryos set a=2\n"), ("A",))

    def test_missing_binary_and_utf16_files(self):
        self.assertEqual(stepvalues.file_text(str(self.tmp / "gone.py")), "")
        self.assertEqual(stepvalues.file_text(str(self.tmp)), "")
        binary = self.tmp / "tool.exe"
        binary.write_bytes(b"MZ\0\0::ryos set A=1")
        self.assertEqual(stepvalues.file_text(str(binary)), "")
        wide = self.step("w.ps1", "Write-Output '::ryos set A=1'\n", encoding="utf-16")
        self.assertEqual(stepvalues.flow([wide]), [(("A",), ())])

    def test_the_marks_a_row_gets(self):
        self.assertEqual(pipelinesteps.flow_marks(("A", "B"), ("C",)),
                         "  \u00b7  sets A, B  \u00b7  uses C")
        self.assertEqual(pipelinesteps.flow_marks((), ()), "")


class TestOutputTail(unittest.TestCase):
    """Following a run's saved output file while another process writes it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "20261224-101500-0a1b2c3d.txt"
        self.tail = runoutput.Tail(self.path)

    def test_only_new_whole_lines(self):
        self.path.write_bytes(b"one\ntw")
        self.assertEqual(self.tail.read(), (False, "one\n"))
        self.assertEqual(self.tail.read(), (False, ""))
        self.path.write_bytes(b"one\ntwo caf\xc3\xa9\nthr")
        self.assertEqual(self.tail.read(), (False, "two caf\u00e9\n"))

    def test_the_held_line_comes_at_the_end(self):
        self.path.write_bytes(b"one\nPress any key")
        self.assertEqual(self.tail.read(), (False, "one\n"))
        self.assertEqual(self.tail.read(final=True), (False, "Press any key"))

    def test_it_starts_over_when_the_file_is_cut(self):
        out = runoutput.RunOutput(self.path, 400)
        self.addCleanup(out.close)
        out.write("".join(f"line {i:03}\n" for i in range(80)))
        out.flush()
        self.assertEqual(self.tail.read()[1].splitlines()[-1], "line 079")
        out.write("".join(f"line {i:03}\n" for i in range(80, 100)))
        out.flush()
        restarted, text = self.tail.read()
        self.assertTrue(restarted)
        self.assertTrue(text.startswith("[Earlier output was dropped"), text)
        self.assertEqual(text.splitlines()[-1], "line 099")
        self.assertEqual(self.tail.read(), (False, ""))

    def test_a_cut_file_that_grew_back_starts_over(self):
        self.path.write_bytes(b"old line\n" * 4)
        self.tail.read()
        self.path.write_bytes(b"new line\n" * 9)
        self.assertEqual(self.tail.read(), (True, "new line\n" * 9))

    def test_missing_and_unreadable_are_told_apart(self):
        self.assertEqual(self.tail.read(), (False, ""))
        self.assertEqual(self.tail.state, runoutput.MISSING)
        self.path.mkdir()
        self.assertEqual(self.tail.read(), (False, ""))
        self.assertEqual(self.tail.state, runoutput.UNREADABLE)
        self.path.rmdir()
        self.path.write_bytes(b"back\n")
        self.assertEqual(self.tail.read(), (False, "back\n"))
        self.assertEqual(self.tail.state, runoutput.READ)

    def test_what_the_tab_says(self):
        say = outputpanel.live_output_message
        self.assertEqual(say(runoutput.MISSING, ended=False, path="p"), "No output yet.")
        self.assertEqual(say(runoutput.READ, ended=False, path="p"), "No output yet.")
        self.assertEqual(say(runoutput.MISSING, ended=True, path="p"),
                         "This run saved no output.")
        for ended in (False, True):
            self.assertEqual(say(runoutput.UNREADABLE, ended=ended, path="p"),
                             "RYOS could not read this run's output.\np")

    def test_only_the_newest_lines_are_drawn(self):
        self.assertEqual(outputpanel.newest_lines("a\nb\nc\n", 2), "b\nc\n")
        self.assertEqual(outputpanel.newest_lines("a\nb\n", 2), "a\nb\n")
        self.assertEqual(outputpanel.newest_lines("a\nb\nc", 0), "a\nb\nc")


from ryos import liveruns  # noqa: E402


class TestLiveRuns(unittest.TestCase):
    """The records command-line runs keep for the window (ryos/liveruns.py)."""

    KEY = "20261224-101500-0a1b2c3d"
    HOLDER = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ryos.jobs import Job
from ryos.liveruns import LiveRecord
record = LiveRecord(Path(sys.argv[2]), Job(1, "script", 7, None, "held", "t", "G",
                                           trigger="cli"))
print("held", flush=True)
time.sleep(120)
"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "live"
        self.runs = liveruns.LiveRuns(self.folder)

    def job(self, **kw):
        return Job(1, "pipeline", None, 5, "ship", "t", "G", trigger="cli", **kw)

    def record(self, job=None):
        record = liveruns.LiveRecord(self.folder, job or self.job())
        self.addCleanup(record.close)
        return record

    def files(self):
        return sorted(p.name for p in self.folder.iterdir())

    def hold(self, content: bytes):
        self.folder.mkdir(exist_ok=True)
        path = self.folder / f"{self.KEY}.json"
        file = open(path, "w+b", buffering=0)
        self.addCleanup(file.close)
        self.assertTrue(liveruns._try_lock(file))
        self.rewrite(file, content)
        return file

    @staticmethod
    def rewrite(file, content: bytes):
        file.seek(0)
        file.truncate()
        file.write(content)

    def content(self, **changes):
        base = {"format": 1, "kind": "script", "script_id": 7, "pipeline_id": None,
                "name": "caf\u00e9", "trigger": "cli", "start": "2026-12-24T10:15:00",
                "usual_seconds": None, "output_key": self.KEY, "last_output": None,
                "steps": []}
        return json.dumps({**base, **changes}).encode("utf-8")

    def test_no_folder_is_no_runs(self):
        self.assertFalse(self.runs.poll())
        self.assertEqual(self.runs.all(), [])

    def test_a_held_record_is_listed_until_it_is_closed(self):
        job = self.job(usual_seconds=12.5, output_key=self.KEY)
        record = self.record(job)
        self.assertTrue(self.runs.poll())
        self.assertFalse(self.runs.poll())
        (run,) = self.runs.all()
        self.assertEqual((run.kind, run.script_id, run.pipeline_id, run.name, run.trigger,
                          run.start_time, run.usual_seconds, run.output_key, run.elsewhere),
                         ("pipeline", None, 5, "ship", "cli", job.start_time, 12.5,
                          self.KEY, True))
        self.assertLess(run.job_id, 0)
        self.assertTrue(run.tab_key.startswith("cli:"))
        self.assertIs(self.runs.get(run.job_id), run)
        self.assertEqual(live_statuses([run]), {("pipeline", 5): RUNNING})

        job.name = "ship  \u2014  Step 1/2: build"
        job.group_pending = {1}
        job.step_rows = {1: (31, 9, "build")}
        job.retrying = {1: "1/2"}
        record.update(job)
        self.assertTrue(self.runs.poll())
        self.assertIs(self.runs.all()[0], run)
        self.assertEqual((run.name, run.retrying), (job.name, {1: "1/2"}))
        self.assertEqual(live_statuses([run]),
                         {("pipeline", 5): RETRYING, ("script", 9): RETRYING})

        record.close()
        self.assertEqual(self.files(), [])
        self.assertTrue(self.runs.poll())
        self.assertEqual(self.runs.all(), [])

    def test_the_record_holds_no_parameters_and_no_output(self):
        job = self.job()
        job.pipeline_queue = [(1, 2, "s", "p.py", "--token secret")]
        self.record(job)
        (path,) = self.folder.iterdir()
        self.assertEqual(set(json.loads(path.read_bytes())),
                         {"format", "kind", "script_id", "pipeline_id", "name", "trigger",
                          "start", "usual_seconds", "output_key", "last_output", "steps"})
        self.assertNotIn(b"secret", path.read_bytes())

    def test_last_output_is_written_at_most_once_a_second(self):
        record = self.record()
        self.runs.poll()
        (run,) = self.runs.all()
        first = datetime.datetime(2026, 12, 24, 10, 15, 0)
        for tenths, seen in ((0, 0), (5, 0), (9, 0), (10, 10)):
            now = first + datetime.timedelta(milliseconds=100 * tenths)
            record.heard(now)
            record.flush(now)
            self.assertFalse(self.runs.poll())
            self.assertEqual(run.last_output_at,
                             first + datetime.timedelta(milliseconds=100 * seen))

    def test_a_killed_process_takes_its_run_with_it(self):
        env = {**os.environ, "APPDATA": str(self.folder.parent / "appdata"),
               "LOCALAPPDATA": str(self.folder.parent / "local")}
        root = str(Path(__file__).resolve().parents[1])
        owner = subprocess.Popen([sys.executable, "-c", self.HOLDER, root, str(self.folder)],
                                 stdout=subprocess.PIPE, text=True, env=env)
        self.addCleanup(owner.stdout.close)
        self.addCleanup(owner.wait)
        self.addCleanup(owner.kill)
        self.assertEqual(owner.stdout.readline().strip(), "held")
        self.runs.poll()
        self.assertEqual([r.name for r in self.runs.all()], ["held"])
        owner.kill()
        owner.wait()
        deadline = time.monotonic() + 10
        while not (changed := self.runs.poll()) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(changed)
        self.assertEqual(self.runs.all(), [])
        self.assertEqual(self.files(), [])

    def test_torn_json_keeps_the_last_good_copy(self):
        file = self.hold(self.content())
        self.assertTrue(self.runs.poll())
        self.rewrite(file, self.content(name="changed")[:40])
        self.assertFalse(self.runs.poll())
        self.assertEqual([r.name for r in self.runs.all()], ["caf\u00e9"])
        self.rewrite(file, self.content(name="changed"))
        self.assertTrue(self.runs.poll())
        self.assertEqual([r.name for r in self.runs.all()], ["changed"])

    def test_malformed_records_are_not_listed(self):
        file = self.hold(b"{")
        for content in (b"[]", b"null", b"\xff\xfe", self.content(format=2),
                        self.content(kind="other"), self.content(start="soon"),
                        self.content(start="2026-12-24T10:15:00+07:00"),
                        self.content(usual_seconds=float("nan")),
                        self.content(steps=[{"token": 1}])):
            with self.subTest(content=content):
                self.rewrite(file, content)
                self.assertFalse(self.runs.poll())
                self.assertEqual(self.runs.all(), [])
        self.assertEqual(self.files(), [f"{self.KEY}.json"])

    def test_an_empty_file_is_left_while_new_then_deleted(self):
        self.folder.mkdir()
        path = self.folder / f"{self.KEY}.json"
        path.write_bytes(b"")
        self.assertFalse(self.runs.poll())
        self.assertEqual(self.files(), [path.name])
        old = time.time() - 61
        os.utime(path, (old, old))
        self.assertFalse(self.runs.poll())
        self.assertEqual(self.files(), [])

    def test_other_files_are_left_alone(self):
        self.folder.mkdir()
        (self.folder / "notes.json").write_text("{}", encoding="utf-8")
        self.runs.poll()
        self.assertEqual(self.files(), ["notes.json"])

    def test_a_bad_output_key_names_no_file(self):
        file = self.hold(self.content())
        self.runs.poll()
        (run,) = self.runs.all()
        self.assertEqual(run.output_key, self.KEY)
        for key in ("../../secret", self.KEY + "/x", "", 7):
            with self.subTest(key=key):
                self.rewrite(file, self.content(output_key=key))
                self.runs.poll()
                self.assertIsNone(run.output_key)

    def test_a_folder_that_cannot_be_written_never_raises(self):
        blocked = self.folder.parent / "file"
        blocked.write_text("", encoding="utf-8")
        with self.assertLogs("ryos.liveruns", "WARNING") as logged:
            record = liveruns.LiveRecord(blocked, self.job())
        self.assertEqual(len(logged.records), 1)
        record.heard(datetime.datetime.now())
        record.flush(datetime.datetime.now())
        record.update(self.job())
        record.close()

    def test_runs_are_listed_oldest_first(self):
        jobs = [self.job(), self.job(), self.job()]
        for i, minutes in enumerate((2, 0, 1)):
            jobs[i].name = f"r{minutes}"
            jobs[i].start_time = datetime.datetime(2026, 12, 24, 10, minutes, 0)
            self.record(jobs[i])
        self.runs.poll()
        self.assertEqual([r.name for r in self.runs.all()], ["r0", "r1", "r2"])

    def test_the_note_and_labels(self):
        self.hold(self.content())
        self.runs.poll()
        (run,) = self.runs.all()
        for seconds, text in ((0, "CLI"), (59, "CLI"), (-90, "CLI"),
                              (60, "CLI  \u00b7  quiet for 1 min"),
                              (119, "CLI  \u00b7  quiet for 1 min"),
                              (59 * 60 + 59, "CLI  \u00b7  quiet for 59 min"),
                              (65 * 60, "CLI  \u00b7  quiet for 1 h 05 min")):
            with self.subTest(seconds=seconds):
                now = run.last_output_at + datetime.timedelta(seconds=seconds)
                self.assertEqual(liveruns.note(run, now), text)
        self.assertEqual(liveruns.label(run), "CLI: caf\u00e9")
        self.assertEqual(liveruns.more(3), "and 3 more from the command line")

    def test_the_output_buttons_focus_edge_reads_in_every_theme(self):
        from ryos.qtui.stylesheet import drawn_colors, stylesheet
        for name, seed in TestQtStylesheet()._all_seeds().items():
            pal = build_palette(seed)
            d = drawn_colors(pal)
            with self.subTest(theme=name):
                for wash in ("running_wash", "pipe_wash"):
                    self.assertGreaterEqual(
                        contrast_ratio(d["running_name_fg"], d[wash]), 3.0)
                self.assertIn("QPushButton#runningOutput:focus {\n    border: 1px solid "
                              f"{d['running_name_fg']};", stylesheet(pal))


from ryos import credentials  # noqa: E402


class MemoryStore:
    """A secret store in a dict: no test reaches Credential Manager with it."""

    def __init__(self):
        self.held = {}

    def read(self, key):
        return self.held.get(key)

    def write(self, key, value, label):
        self.held[key] = value

    def delete(self, key):
        return self.held.pop(key, None) is not None

    def keys(self):
        return list(self.held)


class TestMasker(unittest.TestCase):
    def mask(self, line, *values):
        masker = credentials.Masker("cp1252")
        masker.add(values)
        return masker.mask(line)

    def test_a_value_anywhere_in_a_line(self):
        self.assertEqual(self.mask("a s3cret-token b s3cret-token", "s3cret-token"),
                         "a *** b ***")

    def test_colour_codes_inside_a_value(self):
        self.assertEqual(self.mask("\x1b[1ma s3c\x1b[31mret-to\x1b[0mken\x1b[0m z",
                                   "s3cret-token"), "\x1b[1ma ***\x1b[0m z")

    def test_an_unfinished_code_right_before_a_value(self):
        self.assertEqual(self.mask("\x1b[hunter2-long-value", "hunter2-long-value"),
                         "\x1b[***")
        self.assertEqual(self.mask("\x1b[hunter2-long-value h\x1b[1munter2-long-value\x1b[0m",
                                   "hunter2-long-value"), "\x1b[*** ***\x1b[0m")

    def test_values_with_only_a_code_between_them_become_one(self):
        self.assertEqual(self.mask("abcd\x1b[1mwxyz", "abcd", "wxyz"), "***")

    def test_overlapping_and_touching_values_become_one(self):
        self.assertEqual(self.mask("xabcdefghiy", "abcdef", "defghi"), "x***y")
        self.assertEqual(self.mask("xababababy", "abab"), "x***y")
        self.assertEqual(self.mask("xabcdefy", "bcde", "abcdef"), "x***y")
        self.assertEqual(self.mask("abcdwxyz", "abcd", "wxyz"), "***")

    def test_each_line_of_a_longer_value_but_not_a_very_short_one(self):
        value = "first line\r\n  end \n  last-line  \n"
        self.assertEqual([self.mask(line, value) for line in
                          ("> first line", "the end", "[last-line]")],
                         ["> ***", "the end", "[***]"])

    def test_utf8_read_in_another_code_page(self):
        self.assertEqual(self.mask("got p\xc3\xa4ssw\xc3\xb6rd!", "p\xe4ssw\xf6rd"), "got ***!")
        self.assertEqual(self.mask("got p\xe4ssw\xf6rd!", "p\xe4ssw\xf6rd"), "got ***!")

    def test_utf16_read_in_another_code_page(self):
        self.assertEqual(self.mask("s\0e\0c\0r\0e\0t\0", "secret"), "***")

    @unittest.skipUnless(sys.platform == "win32", "the OEM code page is Windows'")
    def test_the_oem_page_read_in_another_code_page(self):
        seen = "p\xe4ssw\xf6rd".encode("oem", "replace").decode("cp1252", "replace")
        self.assertEqual(self.mask(f"got {seen}!", "p\xe4ssw\xf6rd"), "got ***!")

    def test_a_form_that_lost_most_of_its_characters_masks_nothing_else(self):
        self.assertEqual(self.mask("what???ab", "\u65e5\u672c\u8a9eab"), "what???ab")

    def test_a_one_character_value(self):
        self.assertEqual(self.mask("a=x;", "x"), "a=***;")

    def test_without_values_the_line_is_untouched(self):
        line = "plain \x1b[1mline"
        masker = credentials.Masker("cp1252")
        self.assertIs(masker.mask(line), line)
        self.assertFalse(masker.active)
        masker.add([""])
        self.assertFalse(masker.active)

    def test_an_earlier_value_stays_masked(self):
        masker = credentials.Masker("cp1252")
        masker.add(["old-value"])
        masker.add(["new-value"])
        self.assertTrue(masker.active)
        self.assertEqual(masker.mask("old-value, new-value"), "***, ***")


class TestSecretsInTheRunner(unittest.TestCase):
    VALUE = "hunter2-long-value"

    def run_code(self, code, **kwargs):
        q = _queue.Queue()
        job = Job(1, "script", 1, None, "t", "job:1", "g")
        spec = build_run_spec(
            [sys.executable, "-c", "import os, sys, time; v = os.environ['TOKEN']; " + code],
            secrets={"TOKEN": self.VALUE})
        run_subprocess(q, job, spec, "t", 1, **kwargs)
        return list(q.queue), job

    def test_a_value_written_in_two_halves(self):
        items, _job = self.run_code(
            "sys.stdout.write('a ' + v[:7]); sys.stdout.flush(); time.sleep(0.5); "
            "print(v[7:] + ' b', len(v))")
        self.assertEqual(items[0], ("stdout", 1, "a *** b 18\n"))

    def test_a_last_line_with_no_newline(self):
        items, _job = self.run_code("sys.stdout.write('ok\\nkey ' + v)")
        self.assertEqual(items[:2], [("stdout", 1, "ok\n"), ("stdout", 1, "key ***")])

    def test_a_long_matched_line_is_masked_before_it_is_cut(self):
        for end in ("\\n", ""):
            with self.subTest(end=end):
                items, job = self.run_code(
                    f"sys.stdout.write('FAILED ' + 'x' * 285 + v + 'y' * 50 + '{end}')",
                    fail_on=failurepatterns.compile_rules([], True))
                self.assertEqual(job.rule_hits[None].line,
                                 "FAILED " + "x" * 285 + "***" + "yyyyy" + "\u2026")
                self.assertNotIn("hunter", repr(items))

    def test_the_log_gets_the_masked_line(self):
        with self.assertLogs("ryos.runner", level="DEBUG") as logs:
            self.run_code("sys.stdout.write('one ' + v + '\\ntwo ' + v)", log_output=True)
        said = [r.getMessage() for r in logs.records]
        self.assertEqual(said[:2], ["[t] one ***", "[t] two ***"])
        self.assertNotIn("hunter", repr(said))

    def test_a_launch_error_naming_the_value(self):
        for error in (FileNotFoundError, PermissionError):
            with self.subTest(error=error.__name__), \
                    mock.patch("ryos.runner.subprocess.Popen",
                               side_effect=error("no " + self.VALUE)), \
                    self.assertLogs("ryos.runner", level="ERROR") as logs:
                items, _job = self.run_code("pass")
                self.assertEqual(items[0], ("stderr", 1, "[ERROR] no ***\n"))
                self.assertIn("no ***", logs.output[0])
                self.assertNotIn("hunter", repr(items) + repr(logs.output))

    def test_the_spec_does_not_show_it(self):
        spec = build_run_spec(["python"], secrets={"TOKEN": self.VALUE})
        self.assertNotIn("hunter", repr(spec))


class _FakeApi:
    def __init__(self):
        self.held = {}
        self.fail = None

    def _check(self, found=True):
        if self.fail:
            raise credentials.ApiError(self.fail, "Access is denied.")
        if not found:
            raise credentials.ApiError(1168, "Element not found.")

    def read(self, target):
        self._check(target in self.held)
        return self.held[target][0]

    def write(self, target, blob, user):
        self._check()
        self.held[target] = (blob, user)

    def delete(self, target):
        self._check(target in self.held)
        del self.held[target]

    def enumerate(self, pattern):
        found = [t for t in self.held if t.startswith(pattern[:-1])]
        self._check(found)
        return found


class TestSecretStore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.api = _FakeApi()

    def store(self, name="a"):
        return credentials.WindowsStore(self.tmp / name, self.api)

    def test_the_target_name_is_pinned(self):
        with mock.patch("ryos.credentials.os.path.realpath", return_value="c:\\data\\ryos"):
            store = credentials.WindowsStore("x", self.api)
        store.write("k1", "va\u00e9lue", "TOKEN")
        self.assertEqual(self.api.held,
                         {"RYOS/a64a8b5875d12394/k1": (b"va\xc3\xa9lue", "TOKEN")})

    def test_each_data_folder_has_its_own(self):
        one, two = self.store("a"), self.store("b")
        one.write("k", "first", "N")
        self.assertIsNone(two.read("k"))
        two.write("k", "second", "N")
        self.assertEqual((one.read("k"), two.read("k")), ("first", "second"))
        self.assertEqual(len(self.api.held), 2)
        self.assertTrue(two.delete("k"))
        self.assertEqual((one.keys(), two.keys()), (["k"], []))

    def test_two_spellings_of_one_folder_share(self):
        self.store("a").write("k", "value", "N")
        spellings = [self.tmp / "b" / ".." / "a", str(self.tmp / "a") + os.sep]
        if sys.platform == "win32":
            spellings.append(str(self.tmp / "a").upper())
        for spelling in spellings:
            with self.subTest(spelling=str(spelling)):
                self.assertEqual(credentials.WindowsStore(spelling, self.api).read("k"), "value")

    def test_a_value_ryos_would_not_have_stored_is_changed_outside(self):
        store = self.store()
        db = _make_db()
        sid = db.add("S", "/s.py", "", "")
        db.set_script_secret(sid, "TOKEN", "k")
        store.write("k", "placeholder", "TOKEN")
        (target,) = self.api.held
        for blob in (b"", b"  \n", b"\x1b[31m", b"t\0o\0", b"\xff\xfe",
                     b"abc\nxyz", b"ab\r\ncd\r\nef", b"abc"):
            with self.subTest(blob=blob):
                self.api.held[target] = (blob, "TOKEN")
                with self.assertRaises(credentials.ChangedOutside):
                    store.read("k")
                self.assertEqual(
                    credentials.resolve(db, store, sid),
                    ({}, "The secret TOKEN was changed outside RYOS. Set it again."))

    def test_what_is_not_there(self):
        store = self.store()
        self.assertIsNone(store.read("k"))
        self.assertFalse(store.delete("k"))
        self.assertEqual(store.keys(), [])

    def test_any_other_failure_says_why(self):
        store = self.store()
        self.api.fail = 5
        for call in (lambda: store.read("k"), lambda: store.write("k", "value", "N"),
                     lambda: store.delete("k"), store.keys):
            with self.assertRaises(credentials.CredentialError) as caught:
                call()
            self.assertEqual(str(caught.exception), "Access is denied.")

    def test_which_values_can_be_secrets(self):
        for value in ("x" * 2560, "\u00e9" * 1280, "abcd", "ab\nlong enough", "a bc"):
            with self.subTest(good=value[:10]):
                self.assertIsNone(credentials.value_problem(value))
        for value, words in (("x" * 2561, "too long"), ("\u00e9" * 1281, "too long"),
                             ("", "missing"), ("abcd\0", "cannot be passed on"),
                             ("abcd\ud800", "cannot be passed on"), ("abc", "too short"),
                             ("abc\nabc\n", "too short"), ("\x1b[31m", "too short"),
                             ("\x1b[31mabc\x1b[0m", "too short"), ("  a    ", "too short")):
            with self.subTest(bad=value[:10]):
                self.assertIn(words, credentials.value_problem(value))

    def test_no_store_has_nothing_and_takes_nothing(self):
        store = credentials.NoStore()
        self.assertIsNone(store.read("k"))
        self.assertEqual(store.keys(), [])
        with self.assertRaises(credentials.CredentialError):
            store.write("k", "value", "N")
        with self.assertRaises(credentials.CredentialError):
            store.delete("k")


@unittest.skipUnless(sys.platform == "win32", "Credential Manager is Windows'")
class TestWindowsStoreRoundTrip(unittest.TestCase):
    """The real Credential Manager, only under a temporary folder's namespace."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.store = credentials.real(tmp.name)
        self.addCleanup(self.clear)

    def clear(self):
        for key in self.store.keys():
            self.store.delete(key)

    def test_write_read_list_delete(self):
        self.assertIsNone(self.store.read("one"))
        self.assertEqual(self.store.keys(), [])
        self.assertFalse(self.store.delete("one"))
        self.store.write("one", "p\u00e4ss \u65e5\u672c", "TOKEN")
        self.store.write("two", "x" * 2560, "BIG")
        self.assertEqual(self.store.read("one"), "p\u00e4ss \u65e5\u672c")
        self.assertEqual(self.store.read("two"), "x" * 2560)
        self.assertEqual(sorted(self.store.keys()), ["one", "two"])
        self.store.write("one", "replaced", "TOKEN")
        self.assertEqual(self.store.read("one"), "replaced")
        self.assertTrue(self.store.delete("one"))
        self.assertIsNone(self.store.read("one"))
        self.assertEqual(self.store.keys(), ["two"])

    def test_bytes_ryos_did_not_write(self):
        target = f"RYOS/{credentials.namespace(self.folder)}/odd"
        for blob in ("typed".encode("utf-16-le"), b"\xff\xfe\xfd"):
            with self.subTest(blob=blob):
                credentials._windows_api().write(target, blob, "ODD")
                with self.assertRaises(credentials.ChangedOutside):
                    self.store.read("odd")


class TestScriptSecretStorage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = _make_db()
        self.db.create_group("G")
        self.db.create_group("H")
        self.sid = self.db.add("S", "/s.py", "", "", "G")
        self.other = self.db.add("O", "/o.py", "", "", "H")
        self.db.set_script_secret(self.sid, "TOKEN", "k1")
        self.db.set_script_secret(self.other, "TOKEN", "k2")

    def rows(self):
        with self.db._connect() as conn:
            return conn.execute("SELECT script_id, name, secret_key FROM script_secrets "
                                "ORDER BY script_id, name").fetchall()

    def test_a_name_ignores_case(self):
        self.db.set_script_secret(self.sid, "Token", "k3")
        self.assertEqual(self.db.script_secrets(self.sid), {"Token": "k3"})
        self.assertEqual(self.db.script_secrets(self.other), {"TOKEN": "k2"})

    def test_a_cloned_group_refers_to_the_same_secret(self):
        self.db.clone_group("G", "G2")
        (new_id,) = [r[0] for r in self.db.list_all() if r[8] == "G2"]
        self.assertEqual(self.db.script_secrets(new_id), {"TOKEN": "k1"})

    def test_a_clone_and_a_copy_refer_to_the_same_secrets(self):
        self.db.set_script_secret(self.sid, "SECOND", "k3")
        for how, new_id in (
                ("clone", cardmenu.clone(self.db, cardmenu.SCRIPT, self.sid)),
                ("copy", cardmenu.copy_to_group(self.db, cardmenu.SCRIPT, self.sid, "H"))):
            with self.subTest(how=how):
                self.assertNotEqual(new_id, self.sid)
                self.assertEqual(self.db.script_secrets(new_id),
                                 {"TOKEN": "k1", "SECOND": "k3"})

    def test_a_copied_pipeline_never_reuses_a_script_with_other_secrets(self):
        pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(pid, self.sid)
        twin = self.db.add("S", "/s.py", "", "", "H")

        def step_script():
            new_pid = cardmenu.copy_to_group(self.db, cardmenu.PIPELINE, pid, "H")
            return self.db.list_pipeline_steps(new_pid)[0][1]

        without = step_script()
        self.assertNotIn(without, (twin, self.sid))
        self.assertEqual(self.db.script_secrets(without), {"TOKEN": "k1"})
        self.db.delete(without)
        self.db.set_script_secret(twin, "TOKEN", "k9")
        other = step_script()
        self.assertNotEqual(other, twin)
        self.db.delete(other)
        self.db.set_script_secret(twin, "TOKEN", "k1")
        self.assertEqual(step_script(), twin)

    def test_deleting_forgets(self):
        self.db.delete(self.sid)
        self.assertEqual(self.rows(), [(self.other, "TOKEN", "k2")])
        self.db.delete_all()
        self.assertEqual(self.rows(), [])

    def new_id(self, name="S"):
        return max(r[0] for r in self.db.list_all() if r[1] == name)

    def test_import_replace_keeps_the_key_of_a_script_it_brings_back(self):
        path = self.tmp / "out.json"
        self.db.export_to_file(str(path), group_name="G")
        self.assertNotIn("k1", path.read_text(encoding="utf-8"))
        self.db.import_from_file(str(path), replace=True)
        self.assertEqual(self.rows(), [(self.other, "TOKEN", "k2"),
                                       (self.new_id(), "TOKEN", "k1")])

    def test_import_replace_without_secrets_forgets_its_groups_only(self):
        path = self.tmp / "out.json"
        self.db.export_to_file(str(path), group_name="G")
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["scripts"][0]["secrets"]
        data["version"] = 8
        path.write_text(json.dumps(data), encoding="utf-8")
        self.db.import_from_file(str(path), replace=True)
        self.assertEqual(self.rows(), [(self.other, "TOKEN", "k2")])

    def test_the_migration_adds_an_empty_table_and_is_safe_twice(self):
        from contextlib import closing
        from ryos.db import _migrate_script_secrets
        with closing(sqlite3.connect(":memory:")) as conn:
            _migrate_script_secrets(conn)
            conn.execute("INSERT INTO script_secrets VALUES (1, 'A', 'k')")
            _migrate_script_secrets(conn)
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(script_secrets)")],
                             ["script_id", "name", "secret_key"])
            self.assertEqual(conn.execute("SELECT * FROM script_secrets").fetchall(),
                             [(1, "A", "k")])

    def test_setting_reuses_the_key_and_writes_the_store_first(self):
        store = MemoryStore()
        sid = self.db.add("N", "/n.py", "", "", "G")
        credentials.set_secret(self.db, store, sid, "API", "first value")
        ((name, key),) = self.db.script_secrets(sid).items()
        self.assertEqual((name, store.held), ("API", {key: "first value"}))
        credentials.set_secret(self.db, store, sid, "api", "second value")
        self.assertEqual(self.db.script_secrets(sid), {"api": key})
        self.assertEqual(store.held, {key: "second value"})
        with self.assertRaises(credentials.CredentialError):
            credentials.set_secret(self.db, credentials.NoStore(), sid, "OTHER", "a value")
        self.assertEqual(self.db.script_secrets(sid), {"api": key})
        for bad_name, bad_value in (("PATH", "a value"), ("9x", "a value"), ("OK", "abc")):
            with self.subTest(name=bad_name), self.assertRaises(ValueError):
                credentials.set_secret(self.db, store, sid, bad_name, bad_value)
        self.assertEqual(len(store.held), 1)


class _FailingStore(MemoryStore):
    def __init__(self, *fails):
        super().__init__()
        self.fails = set(fails)

    def _check(self, call):
        if call in self.fails:
            raise credentials.CredentialError("Access is denied.")

    def read(self, key):
        self._check("read")
        return super().read(key)

    def write(self, key, value, label):
        self._check("write")
        super().write(key, value, label)

    def delete(self, key):
        self._check("delete")
        return super().delete(key)

    def keys(self):
        self._check("keys")
        return super().keys()


class _SecretRules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = _make_db()
        self.db.create_group("G")
        self.store = MemoryStore()
        self.a = self.db.add("A", "/a.py", "", "", "G")
        self.b = self.db.add("B", "/b.py", "", "", "G")

    def refer(self, sid, name, key, value=None):
        self.db.set_script_secret(sid, name, key)
        if value is not None:
            self.store.held[key] = value


class TestUnusedSecrets(_SecretRules):
    def test_a_key_a_clone_still_uses_stays_until_the_clone_is_gone(self):
        self.refer(self.a, "TOKEN", "k1", "first value")
        twin = cardmenu.clone(self.db, cardmenu.SCRIPT, self.a)
        self.assertEqual(credentials.only_used_by(self.db, self.store, [self.a]), {})
        self.assertEqual(credentials.only_used_by(self.db, self.store, [self.a, twin]),
                         {"k1": "TOKEN"})
        self.db.delete(self.a)
        self.assertIsNone(credentials.discard_unused(self.db, self.store, {"k1": "TOKEN"}))
        self.assertEqual(self.store.held, {"k1": "first value"})
        self.db.delete(twin)
        self.assertIsNone(credentials.discard_unused(self.db, self.store, {"k1": "TOKEN"}))
        self.assertEqual(self.store.held, {})

    def test_only_what_the_given_scripts_alone_use(self):
        self.refer(self.a, "ONE", "k1", "value one")
        self.refer(self.a, "SHARED", "k2", "value two")
        self.refer(self.b, "SHARED", "k2")
        self.refer(self.b, "THREE", "k3", "value three")
        self.refer(self.b, "NOT_HERE", "k4")

        def found(*ids):
            return credentials.only_used_by(self.db, self.store, ids)

        self.assertEqual(found(), {})
        self.assertEqual(found(self.a), {"k1": "ONE"})
        self.assertEqual(found(self.b), {"k3": "THREE"})
        self.assertEqual(found(self.a, self.b), {"k1": "ONE", "k2": "SHARED", "k3": "THREE"})
        self.assertEqual(credentials.only_used_by(
            self.db, credentials.NoStore(), [self.a, self.b]), {})
        self.assertEqual(credentials.only_used_by(
            self.db, _FailingStore("keys"), [self.b]), {"k3": "THREE", "k4": "NOT_HERE"})

    def test_what_a_replace_leaves_unused(self):
        self.refer(self.a, "KEPT", "k1", "value one")
        self.store.held["k2"] = "value two"
        before = {"k1": "KEPT", "k2": "GONE", "k3": "NEVER_SET"}
        self.assertEqual(credentials.no_longer_used(self.db, self.store, before),
                         {"k2": "GONE"})
        self.assertEqual(
            credentials.no_longer_used(self.db, _FailingStore("keys"), before),
            {"k2": "GONE", "k3": "NEVER_SET"})
        self.assertEqual(
            credentials.no_longer_used(self.db, credentials.NoStore(), before), {})

    def test_a_delete_that_fails_is_said(self):
        store = _FailingStore("delete")
        self.assertEqual(
            credentials.discard_unused(self.db, store, {"k1": "ONE"}),
            "The secret ONE could not be deleted from Windows Credential Manager: "
            "Access is denied.")
        self.assertEqual(
            credentials.discard_unused(self.db, store, {"k1": "ONE", "k2": "TWO"}),
            "The secrets ONE, TWO could not be deleted from Windows Credential Manager: "
            "Access is denied.")

    def test_who_else_uses_one(self):
        self.refer(self.a, "TOKEN", "k1")
        self.refer(self.b, "TOKEN", "k9")
        self.assertEqual(credentials.also_used_by(self.db, self.a, "TOKEN"), [])
        cardmenu.clone(self.db, cardmenu.SCRIPT, self.a)
        self.assertEqual(credentials.also_used_by(self.db, self.a, "token"), ["A (copy)"])
        self.assertIsNone(credentials.shared_note([]))
        self.assertEqual(credentials.shared_note(["X"]),
                         "Also used by 'X'. It gets the new value too.")
        self.assertEqual(credentials.shared_note(["X", "Y"]),
                         "Also used by 'X' and 'Y'. They get the new value too.")
        self.assertEqual(credentials.shared_note(["X", "Y", "Z", "V", "W"]),
                         "Also used by 'X', 'Y', 'Z' and 2 more. They get the new value too.")

    def test_the_states_never_hold_a_value(self):
        self.refer(self.a, "HERE", "k1", "first value")
        self.refer(self.a, "GONE", "k2")
        self.assertEqual(credentials.states(self.db, self.store, self.a),
                         {"GONE": "missing", "HERE": "set"})
        self.assertEqual(credentials.states(self.db, _FailingStore("read"), self.a),
                         {"GONE": "unreadable", "HERE": "unreadable"})
        with mock.patch.object(self.store, "read",
                               side_effect=credentials.ChangedOutside("x")):
            self.assertEqual(credentials.states(self.db, self.store, self.a),
                             {"GONE": "changed", "HERE": "changed"})

    def test_setting_one_for_a_script_that_is_gone_writes_nothing(self):
        self.db.delete(self.a)
        with self.assertRaises(ValueError) as caught:
            credentials.set_secret(self.db, self.store, self.a, "TOKEN", "a long value")
        self.assertEqual(str(caught.exception), "The script is gone.")
        self.assertEqual(self.store.held, {})
        self.assertEqual(self.db.secret_references(), [])

    def test_names(self):
        self.assertEqual(credentials.name_problem(" "), "The name is missing.")
        self.assertIsNone(credentials.name_problem("TOKEN_2"))
        self.assertIn("a name Windows needs", credentials.name_problem("Path"))

    def test_references(self):
        self.refer(self.b, "TOKEN", "k2")
        self.refer(self.a, "TOKEN", "k1")
        self.assertEqual(self.db.secret_references(),
                         [(self.a, "A", "TOKEN", "k1"), (self.b, "B", "TOKEN", "k2")])
        self.db.remove_script_secret(self.a, "token")
        self.assertEqual(self.db.secret_references(), [(self.b, "B", "TOKEN", "k2")])


class TestSecretWording(unittest.TestCase):
    def test_the_offer_when_deleting(self):
        self.assertEqual(cardmenu.secrets_offer(["TOKEN"], 1),
                         "Also delete the secret TOKEN, which nothing else uses")
        self.assertEqual(cardmenu.secrets_offer(["B", "A"], 2),
                         "Also delete the 2 secrets nothing else uses: A, B")
        self.assertEqual(cardmenu.secrets_offer(["A", "B", "C", "D"], 4),
                         "Also delete the 4 secrets nothing else uses: A, B, C and 1 more")
        self.assertEqual(cardmenu.secrets_offer(["TOKEN", "TOKEN"], 2),
                         "Also delete the 2 secrets nothing else uses: TOKEN")

    def test_the_import_notice(self):
        self.assertIsNone(configio.missing_secrets_notice([]))
        title, text = configio.missing_secrets_notice([("deploy", ["API", "TOKEN"])])
        self.assertEqual(title, "Secrets to Set")
        self.assertIn("\n\ndeploy: API, TOKEN\n\n", text)
        self.assertIn("under Advanced", text)
        self.assertIn("ryos-cli secret set", text)
        _title, ten = configio.missing_secrets_notice([(f"s{i}", ["T"]) for i in range(10)])
        self.assertIn("s9: T", ten)
        self.assertNotIn("more", ten)
        _title, many = configio.missing_secrets_notice([(f"s{i}", ["T"]) for i in range(12)])
        self.assertIn("s9: T\nand 2 more\n", many)
        self.assertNotIn("s10", many)

    def test_the_question_after_a_replace(self):
        self.assertEqual(
            configio.unused_after_import_prompt(["TOKEN"]),
            ("Import config", "No script uses the secret TOKEN any more.\n\n"
                              "Delete it from Windows Credential Manager?"))
        self.assertIn("these 4 secrets any more: A, B, C and 1 more.",
                      configio.unused_after_import_prompt(["A", "B", "C", "D"])[1])

    def test_the_fold_counts_them(self):
        one = scriptform.ScriptForm(env_text="A=1", secrets=("TOKEN",))
        self.assertEqual(scriptform.advanced_summary(one),
                         "1 environment variable · 1 secret")
        two = scriptform.ScriptForm(secrets=("A", "B"))
        self.assertEqual(scriptform.advanced_summary(two), "2 secrets")
        self.assertTrue(scriptform.opens_advanced(two))

    def test_the_form_loads_names_and_never_writes_them(self):
        db = _make_db()
        sid = db.add("S", "/s.py", "", "")
        db.set_script_secret(sid, "TOKEN", "k1")
        form = scriptform.load_form(db, sid)
        self.assertEqual(form.secrets, ("TOKEN",))
        self.assertNotIn("k1", repr(form))
        form.secrets = ("OTHER",)
        scriptform.save_form(db, sid, form)
        self.assertEqual(db.script_secrets(sid), {"TOKEN": "k1"})


class TestSecretEdits(_SecretRules):
    VALUE = "hunter2-long-value"

    def edits(self):
        return credentials.SecretEdits(credentials.states(self.db, self.store, self.a))

    def test_nothing_is_written_before_apply(self):
        self.refer(self.a, "OLD", "k1", "first value")
        edits = self.edits()
        self.assertFalse(edits.pending)
        edits.add("NEW", self.VALUE)
        edits.remove("OLD")
        self.assertTrue(edits.pending)
        self.assertEqual(edits.names, ("NEW",))
        self.assertEqual(self.store.held, {"k1": "first value"})
        self.assertEqual(self.db.script_secrets(self.a), {"OLD": "k1"})
        self.assertIsNone(edits.apply(self.db, self.store, self.a))
        self.assertFalse(edits.pending)
        ((name, key),) = self.db.script_secrets(self.a).items()
        self.assertEqual((name, self.store.held), ("NEW", {key: self.VALUE}))

    def test_clear_forgets_it_all(self):
        self.refer(self.a, "OLD", "k1", "first value")
        edits = self.edits()
        edits.add("NEW", self.VALUE)
        edits.remove("OLD")
        edits.clear()
        self.assertEqual((edits.pending, edits.names), (False, ("OLD",)))
        edits.apply(self.db, self.store, self.a)
        self.assertEqual(self.store.held, {"k1": "first value"})

    def test_labels_say_the_state_and_nothing_shows_a_value(self):
        self.refer(self.a, "GONE", "k1")
        self.refer(self.a, "HERE", "k2", "first value")
        edits = self.edits()
        edits.add("NEW", self.VALUE)
        self.assertEqual([edits.label(n) for n in edits.names],
                         ["GONE (missing)", "HERE", "NEW (new value)"])
        self.assertEqual(repr(edits), "SecretEdits(GONE (missing), HERE, NEW (new value))")
        self.assertEqual(credentials.SecretEdits({"X": "changed", "Y": "unreadable"}).label("X"),
                         "X (changed outside RYOS)")
        self.assertEqual(credentials.SecretEdits({"Y": "unreadable"}).label("Y"),
                         "Y (cannot be read)")

    def test_what_is_refused(self):
        self.refer(self.a, "TOKEN", "k1", "first value")
        edits = self.edits()
        for call, words in (
                (lambda: edits.add("token", self.VALUE), "Use Replace"),
                (lambda: edits.add("", self.VALUE), "The name is missing."),
                (lambda: edits.add("OTHER", "abc"), "too short"),
                (lambda: edits.replace("TOKEN", "abc"), "too short"),
                (lambda: edits.replace("OTHER", self.VALUE), "no secret OTHER")):
            with self.subTest(words=words), self.assertRaises(ValueError) as caught:
                call()
            self.assertIn(words, str(caught.exception))
            self.assertNotIn("hunter2", str(caught.exception))
        self.assertFalse(edits.pending)

    def test_replace_reaches_a_clone_and_remove_then_add_does_not(self):
        self.refer(self.a, "TOKEN", "k1", "first value")
        self.refer(self.b, "TOKEN", "k1")
        edits = self.edits()
        edits.replace("token", "second value")
        self.assertIsNone(edits.apply(self.db, self.store, self.a))
        self.assertEqual(self.store.held, {"k1": "second value"})
        edits.remove("TOKEN")
        edits.add("TOKEN", "third value")
        self.assertIsNone(edits.apply(self.db, self.store, self.a))
        key = self.db.script_secrets(self.a)["TOKEN"]
        self.assertNotEqual(key, "k1")
        self.assertEqual(self.store.held, {"k1": "second value", key: "third value"})
        self.assertEqual(self.db.script_secrets(self.b), {"TOKEN": "k1"})

    def test_only_a_secret_it_still_has_shares_its_key(self):
        self.refer(self.a, "TOKEN", "k1", "first value")
        edits = self.edits()
        edits.replace("TOKEN", "second value")
        self.assertTrue(edits.shares_key("TOKEN"))
        edits.remove("TOKEN")
        edits.add("TOKEN", "third value")
        self.assertFalse(edits.shares_key("TOKEN"))
        self.assertEqual(edits.waiting, ("TOKEN",))

    def test_a_store_failure_keeps_the_rest_pending(self):
        self.store = _FailingStore()
        self.refer(self.a, "OLD", "k1", "first value")
        edits = self.edits()
        edits.remove("OLD")
        edits.add("ONE", self.VALUE)
        edits.add("TWO", "another value")
        self.store.fails = {"write"}
        self.assertEqual(edits.apply(self.db, self.store, self.a),
                         "The script was saved, but the secret ONE was not: "
                         "Access is denied.")
        self.assertEqual((edits.pending, edits.names), (True, ("ONE", "TWO")))
        self.assertEqual((self.store.held, self.db.script_secrets(self.a)), ({}, {}))
        self.store.fails = set()
        self.assertIsNone(edits.apply(self.db, self.store, self.a))
        self.assertEqual(sorted(self.store.held.values()), ["another value", self.VALUE])
        self.assertEqual(sorted(self.db.script_secrets(self.a)), ["ONE", "TWO"])

    def test_a_value_the_store_keeps_is_said_and_the_rest_is_saved(self):
        self.store = _FailingStore("delete")
        self.refer(self.a, "OLD", "k1", "first value")
        edits = self.edits()
        edits.remove("OLD")
        edits.add("NEW", self.VALUE)
        self.assertIn("The secret OLD could not be deleted",
                      edits.apply(self.db, self.store, self.a))
        self.assertFalse(edits.pending)
        self.assertEqual(list(self.db.script_secrets(self.a)), ["NEW"])


class TestSecretsInExports(_SecretRules):
    def write(self, *scripts, version=9):
        path = self.tmp / "in.json"
        path.write_text(json.dumps({"version": version, "scripts": list(scripts)}),
                        encoding="utf-8")
        return str(path)

    @staticmethod
    def entry(name, **fields):
        return {"name": name, "path": f"/{name}.py", "group_name": "New", **fields}

    def test_an_export_has_names_and_no_value_or_key(self):
        self.refer(self.a, "ZED", "key-one", "hunter2-long-value")
        self.refer(self.a, "API", "key-two", "other-long-value")
        for group in (None, "G"):
            with self.subTest(group=group):
                path = self.tmp / "out.json"
                self.db.export_to_file(str(path), group_name=group)
                raw = path.read_bytes()
                for hidden in (b"hunter2-long-value", b"other-long-value", b"key-one",
                               b"key-two"):
                    self.assertNotIn(hidden, raw)
                self.assertEqual([s["secrets"] for s in json.loads(raw)["scripts"]],
                                 [["API", "ZED"], []])

    def test_an_import_refers_to_secrets_that_are_missing(self):
        path = self.write(self.entry("one", secrets=["TOKEN", "API"]), self.entry("two"),
                          self.entry("three", secrets=["TOKEN"]))
        self.assertEqual(self.db.import_from_file(path), (3, 0))
        ids = {r[1]: r[0] for r in self.db.list_all()}
        keys = [r[3] for r in self.db.secret_references()]
        self.assertEqual(len(set(keys)), 3)
        self.assertEqual(credentials.missing_in(self.db, self.store, ids.values()),
                         [("one", ["API", "TOKEN"]), ("three", ["TOKEN"])])
        self.assertEqual(credentials.missing_in(self.db, self.store, [ids["two"]]), [])
        credentials.set_secret(self.db, self.store, ids["three"], "TOKEN", "a long value")
        self.assertEqual(credentials.missing_in(self.db, self.store, [ids["three"]]), [])
        self.assertIn(self.db.script_secrets(ids["three"])["TOKEN"], keys)

    def test_unusable_secrets_are_dropped(self):
        for raw, kept in (("TOKEN", []), ({"TOKEN": "x"}, []), (None, []), (7, []),
                          (["OK", "ok", "PATH", "9x", "A=b", "", 5, None, ["X"], "x" * 65,
                            "TWO"], ["OK", "TWO"])):
            with self.subTest(raw=raw):
                self.db.delete_all()
                self.db.import_from_file(self.write(self.entry("s", secrets=raw)))
                self.assertEqual([r[2] for r in self.db.secret_references()], kept)

    def test_a_version_8_file_brings_none(self):
        self.assertEqual(self.db.import_from_file(self.write(self.entry("s"), version=8)),
                         (1, 0))
        self.assertEqual(self.db.secret_references(), [])

    def test_replace_keeps_keys_only_for_the_same_script_and_name(self):
        self.refer(self.a, "TOKEN", "k1")
        self.refer(self.b, "TOKEN", "k2")
        path = self.write(
            {"name": "A", "path": "/a.py", "group_name": "G", "secrets": ["token", "NEW"]},
            {"name": "B", "path": "/moved.py", "group_name": "G", "secrets": ["TOKEN"]})
        self.db.import_from_file(path, replace=True)
        found = {(script, name): key for _i, script, name, key in self.db.secret_references()}
        self.assertEqual(found[("A", "token")], "k1")
        self.assertEqual(len(found), 3)
        self.assertFalse({"k1", "k2"} & {found[("A", "NEW")], found[("B", "TOKEN")]})

    def twins_after_a_round_trip(self, *secrets, swapped=False):
        self.db.delete_all()
        ids = [self.db.add("T", "/t.py", "", "", "G") for _ in secrets]
        for sid, held in zip(ids, secrets):
            for name, key in held.items():
                self.refer(sid, name, key)
        path = self.tmp / "out.json"
        self.db.export_to_file(str(path))
        if swapped:
            self.db.swap_order(*ids)
        self.db.import_from_file(str(path), replace=True)
        return [r[3] for r in self.db.secret_references()]

    def test_replace_never_guesses_between_twins_with_different_secrets(self):
        for swapped in (False, True):
            for secrets in (({"TOKEN": "k1"}, {"TOKEN": "k2"}),
                            ({"TOKEN": "k1"}, {"TOKEN": "k1", "API": "k2"})):
                with self.subTest(swapped=swapped, secrets=secrets):
                    keys = self.twins_after_a_round_trip(*secrets, swapped=swapped)
                    self.assertEqual(len(set(keys)), sum(map(len, secrets)))
                    self.assertFalse({"k1", "k2"} & set(keys))
        self.assertEqual(len(self.twins_after_a_round_trip({"TOKEN": "k1"}, {})), 1)
        self.assertNotIn("k1", [r[3] for r in self.db.secret_references()])

    def test_replace_keeps_the_key_twins_share(self):
        for swapped in (False, True):
            with self.subTest(swapped=swapped):
                self.assertEqual(self.twins_after_a_round_trip(
                    {"TOKEN": "k1"}, {"token": "k1"}, swapped=swapped), ["k1", "k1"])

    def test_replace_with_another_number_of_twins_gives_each_a_fresh_key(self):
        twin = {"name": "T", "path": "/t.py", "group_name": "G", "secrets": ["TOKEN"]}
        for here, coming in ((2, 1), (1, 2), (3, 2)):
            with self.subTest(here=here, coming=coming):
                self.db.delete_all()
                old = [f"k{i}" for i in range(here)]
                for key in old:
                    self.refer(self.db.add("T", "/t.py", "", "", "G"), "TOKEN", key,
                               "a long value")
                self.db.import_from_file(self.write(*[twin] * coming), replace=True)
                keys = [r[3] for r in self.db.secret_references()]
                self.assertEqual(len(set(keys)), coming)
                self.assertFalse(set(keys) & set(old))
                ids = [r[0] for r in self.db.list_all()]
                self.assertEqual(credentials.missing_in(self.db, self.store, ids),
                                 [("T", ["TOKEN"])] * coming)


class TestSecretsReachTheSteps(unittest.TestCase):
    def setUp(self):
        self.db = _make_db()
        self.db.create_group("G")
        self.path = str(Path(__file__).resolve())
        self.pid = self.db.create_pipeline("P", "G")
        self.store = MemoryStore()
        self.q = _queue.Queue()
        self.launched = []
        self.outcomes = []
        self.output = []
        self.ctl = JobController(
            JobRegistry(), self.q, self.db,
            on_output=lambda tab, text, tag, step=None: self.output.append(text),
            on_status=lambda *a: None, on_notify=lambda *a: None,
            on_started=lambda *a: None, on_finish=lambda *a: None,
            on_rename=lambda *a: None, launch=self._launch, secrets=self.store)

    def _launch(self, job, spec, name, sid, token=None):
        self.launched.append((name, spec))
        status = self.outcomes.pop(0) if self.outcomes else "ok"
        self.q.put(("done_tag", job.job_id, sid, status, "ok", "", token))

    def step(self, name, secret=None, **kwargs):
        sid = self.db.add(name, self.path, "", "python", "G", **kwargs)
        if secret:
            credentials.set_secret(self.db, self.store, sid, "TOKEN", secret)
        return sid, self.db.add_pipeline_step(self.pid, sid)

    def run_it(self):
        plan = self.ctl.plan_pipeline(self.pid, max_jobs=4, active_group="G",
                                      candidate_groups=["G"])
        self.assertTrue(plan.ok, plan.refusal)
        job = self.ctl.new_job("pipeline", None, self.pid, "P", "G", pipeline_name="P",
                               pipeline_queue=plan.steps, pipeline_total=len(plan.steps),
                               param_values=plan.param_values)
        self.ctl.run_next_pipeline_step(job)
        self.ctl.pump()
        return job

    def plan(self, sid):
        return self.ctl.plan_script(sid, self.path, "", "python", max_jobs=4,
                                    active_group="G")

    def test_a_secret_wins_over_everything_in_any_case(self):
        sid, _ = self.step("one", "the secret", env_vars='{"Token": "own", "OWN": "kept"}')
        self.db.set_pipeline_params(self.pid, [("token", "param")])
        with mock.patch.dict(os.environ, {"TOKEN": "inherited"}):
            self.run_it()
            script = self.plan(sid)
        self.assertTrue(script.ok, script.refusal)
        for spec in (self.launched[0][1], script.spec):
            self.assertEqual({k: v for k, v in spec.env.items() if k.upper() == "TOKEN"},
                             {"TOKEN": "the secret"})
            self.assertEqual(spec.env["OWN"], "kept")
            self.assertEqual(spec.secrets, ("the secret",))

    def test_a_blank_gives_way(self):
        spec = build_run_spec(["python", "/s.py"], base_env={"PATH": "/bin"},
                              blank=("TOKEN",), secrets={"Token": "value"})
        self.assertEqual(spec.env, {"PATH": "/bin", "Token": "value"})

    def test_a_script_without_secrets_inherits_as_before(self):
        sid, _ = self.step("one")
        spec = self.plan(sid).spec
        self.assertEqual((spec.env, spec.secrets), (None, ()))

    def test_a_missing_secret_refuses_the_script(self):
        sid, _ = self.step("one", "the secret")
        self.store.held.clear()
        refusal = self.plan(sid).refusal
        self.assertEqual((refusal.title, refusal.message, refusal.severity),
                         ("Secret Missing", "The secret TOKEN is not in Windows Credential "
                          "Manager. Set it again.", "error"))

    def test_an_unreadable_store_says_why(self):
        sid, _ = self.step("one", "the secret")
        for error, said in (
                (credentials.CredentialError("Access is denied."),
                 "The secret TOKEN could not be read from Windows Credential Manager: "
                 "Access is denied."),
                (credentials.ChangedOutside("x"),
                 "The secret TOKEN was changed outside RYOS. Set it again.")):
            with self.subTest(said=said), \
                    mock.patch.object(self.store, "read", side_effect=error):
                self.assertEqual(self.plan(sid).refusal.message, said)

    def test_a_missing_secret_fails_the_step_by_its_policy(self):
        _sid, step_id = self.step("one", "the secret")
        self.step("two")
        self.store.held.clear()
        job = self.run_it()
        self.assertEqual((self.launched, job.outcome), ([], "error"))
        self.assertIn("[ERROR] The secret TOKEN is not in Windows Credential Manager. "
                      "Set it again.\n", self.output)
        self.db.set_step_policy(step_id, on_failure="continue")
        self.assertEqual(self.run_it().outcome, "ok")
        self.assertEqual([name for name, _spec in self.launched], ["two"])

    def test_a_retry_gets_the_value(self):
        _sid, step_id = self.step("one", "the secret")
        self.db.set_step_policy(step_id, retries=1)
        self.outcomes = ["error", "ok"]
        self.run_it()
        self.assertEqual([spec.env["TOKEN"] for _name, spec in self.launched],
                         ["the secret", "the secret"])

    def test_a_masked_line_passes_nothing_on(self):
        self.step("one", "the secret")
        job = self.ctl.new_job("pipeline", None, self.pid, "P", "G")
        job.group_pending = {1}
        self.assertIsNone(self.ctl._take_value(job, 1, "::ryos set A=***\n"))
        self.assertEqual(job.step_set, {1: {"A": "***"}})
        job.step_set = {}
        job.masker.add(["the secret"])
        self.assertEqual(
            self.ctl._take_value(job, 1, "::ryos set A=x-***\n"),
            "  \u21b3 value not passed on: it holds a secret. Give the later script "
            "that secret instead.\n")
        self.assertEqual(job.step_set, {})
        self.assertIsNone(self.ctl._take_value(job, 1, "::ryos set B=plain\n"))
        self.assertEqual(job.step_set, {1: {"B": "plain"}})


from ryos import jobhost, trigger_runner, triggers  # noqa: E402
from ryos.triggers import QUEUE_ONE, SKIP, Listing, Seen, Watch  # noqa: E402


class TestTriggerRules(unittest.TestCase):
    """Which files in a listing are new, and when each has finished arriving."""

    def setUp(self):
        self.watch = Watch()
        self.see(0)

    def see(self, at, *, absorb=False, **files):
        return self.watch.take(
            Listing({name.replace("_", "."): seen for name, seen in files.items()}, at, at),
            absorb=absorb)

    def test_what_is_there_at_first_never_fires(self):
        self.watch = Watch()
        for at in (0, 6, 12, 18):
            with self.subTest(at=at):
                self.assertEqual(self.see(at, old_txt=Seen(1, 1, True)), [])
        self.assertEqual(self.watch.due(100), frozenset())

    def test_a_dropped_file_fires_once(self):
        new = Seen(1, 1, True)
        self.assertEqual([self.see(at, a_txt=new) for at in (2, 4, 6.9, 7, 9, 20, 60)],
                         [[], [], [], ["a.txt"], [], [], []])

    def test_a_growing_file_fires_once_at_the_end(self):
        seen = [(at, self.see(at, a_txt=Seen(size, 1, True)))
                for at, size in ((0, 10), (2, 20), (4, 30), (6, 30), (8, 30), (10, 30),
                                 (12, 30), (20, 30))]
        self.assertEqual([at for at, settled in seen if settled == ["a.txt"]], [10])

    def test_a_file_whose_time_moves_has_not_settled(self):
        self.assertEqual([self.see(at, a_txt=Seen(30, mtime, True))
                          for at, mtime in ((2, 1), (4, 2), (6, 3), (8, 3), (10, 3), (12, 3))],
                         [[], [], [], [], [], ["a.txt"]])

    def test_a_locked_file_fires_when_it_opens(self):
        locked, free = Seen(30, 1, False), Seen(30, 1, True)
        self.assertEqual([self.see(at, a_txt=seen) for at, seen in (
            (2, locked), (8, locked), (60, locked), (62, free), (64, free))],
            [[], [], [], ["a.txt"], []])

    def test_only_files_old_enough_are_opened(self):
        self.see(2, a_txt=Seen(1, 1))
        self.assertEqual(self.watch.due(6.9), frozenset())
        self.assertEqual(self.watch.due(7), frozenset({"a.txt"}))

    def test_a_listing_must_begin_five_seconds_after_the_last_one_ended(self):
        new = {"a.txt": Seen(1, 1, True)}
        self.watch.take(Listing(new, 2, 30), absorb=False)
        self.assertEqual(self.watch.take(Listing(new, 32, 60), absorb=False), [])
        self.assertEqual(self.watch.take(Listing(new, 35, 61), absorb=False), ["a.txt"])

    def test_a_rewrite_fires_again(self):
        first, second = Seen(1, 1, True), Seen(1, 2, True)
        self.assertEqual([self.see(at, a_txt=seen) for at, seen in (
            (2, first), (8, first), (10, second), (12, second), (16, second), (30, second))],
            [[], ["a.txt"], [], [], ["a.txt"], []])

    def test_deleted_before_it_settled_gives_nothing(self):
        self.see(2, a_txt=Seen(1, 1, True))
        self.assertEqual(self.see(4), [])
        self.assertEqual(self.see(8, a_txt=Seen(1, 1, True)), [])
        self.assertEqual(self.see(14, a_txt=Seen(1, 1, True)), ["a.txt"])

    def test_temporary_names_are_ignored_in_any_case(self):
        for name in ("a.tmp", "a.PART", "a.partial", "a.pdf.crdownload", "a.download",
                     "a.opdownload", "~$a.docx", ".~a.ods", "Desktop.ini", "Thumbs.db"):
            with self.subTest(name=name):
                self.assertTrue(triggers.ignored(name))
        for name in ("a.pdf", "tmp", "part.txt", "a.tmp.txt", "~a.txt", ".hidden"):
            with self.subTest(name=name):
                self.assertFalse(triggers.ignored(name))

    def test_an_unreadable_file_neither_fires_nor_fires_again(self):
        new = Seen(1, 1, True)
        self.assertEqual(self.see(2, a_txt=None), [])
        self.assertEqual(self.see(10, a_txt=None), [])
        self.assertEqual(self.see(12, a_txt=new), [])
        self.assertEqual(self.see(14, a_txt=None), [])
        self.assertEqual(self.see(18, a_txt=new), ["a.txt"])
        self.assertEqual(self.see(20, a_txt=None), [])
        self.assertEqual([self.see(at, a_txt=new) for at in (22, 30)], [[], []])

    def test_a_file_unreadable_at_first_was_still_there_at_first(self):
        self.watch = Watch()
        self.see(0, old_txt=None)
        self.assertEqual([self.see(at, old_txt=Seen(1, 1, True)) for at in (2, 8, 14)],
                         [[], [], []])

    def test_absorbing_makes_everything_known(self):
        new = Seen(1, 1, True)
        self.see(2, a_txt=new)
        self.assertEqual(self.see(8, absorb=True, a_txt=new, b_txt=new), [])
        self.assertEqual([self.see(at, a_txt=new, b_txt=new) for at in (10, 16)], [[], []])

    def test_settled_files_come_oldest_first(self):
        new = Seen(1, 1, True)
        self.see(2, z_txt=new)
        self.see(3, z_txt=new, b_txt=new, a_txt=new)
        self.assertEqual(self.see(20, a_txt=new, b_txt=new, z_txt=new),
                         ["z.txt", "a.txt", "b.txt"])

    def test_choosing_under_skip(self):
        for rule in (SKIP, "something else"):
            with self.subTest(rule=rule):
                self.assertEqual(self.watch.choose(["a", "b"], rule, True), "a")
                self.assertIsNone(self.watch.waiting)
                self.assertIsNone(self.watch.choose(["a", "b"], rule, False))
                self.assertIsNone(self.watch.waiting)
                self.assertIsNone(self.watch.choose([], rule, True))

    def test_choosing_under_queue_one(self):
        steps = [(["a", "b", "c"], True, "a", "c"), ([], False, None, "c"),
                 (["d"], False, None, "d"), (["e"], True, "d", "e"),
                 ([], True, "e", None), ([], True, None, None)]
        for settled, can_start, runs, waits in steps:
            with self.subTest(settled=settled, can_start=can_start):
                self.assertEqual(self.watch.choose(settled, QUEUE_ONE, can_start), runs)
                self.assertEqual(self.watch.waiting, waits)

    def test_a_waiting_file_that_is_unreadable_keeps_waiting(self):
        self.watch.waiting = "a.txt"
        self.see(2, a_txt=None)
        self.assertIsNone(self.watch.choose([], QUEUE_ONE, True))
        self.assertEqual(self.watch.waiting, "a.txt")

    def test_without_inherited(self):
        environ = {"PATH": "/bin", "Ryos_Trigger_File": "old"}
        self.assertEqual(triggers.without_inherited(environ), {"PATH": "/bin"})
        self.assertIsNone(triggers.without_inherited({"PATH": "/bin"}))
        self.assertEqual(len(environ), 2)


class TestTriggerRunner(unittest.TestCase):
    """The sweep, with a clock that moves two seconds a sweep and made-up folders."""

    def setUp(self):
        self.db = _make_db()
        self.now = 0.0
        self.folders = {"/in": {}}
        self.locked = set()
        self.listed = []
        self.launched = []
        self.busy = set()
        self.full = False
        self.found = True
        self.lasts = False
        self.sid = self.db.add("s", "/x/s.py", "", "", "")
        self.runner = self.make_runner()

    def make_runner(self, start=lambda fn: fn()):
        return trigger_runner.TriggerRunner(self.db, clock=lambda: self.now,
                                            lister=self.lister, start=start)

    def lister(self, folder, probe):
        self.listed.append(folder)
        files = self.folders[folder]
        if isinstance(files, Exception):
            raise files
        return {name: Seen(size, mtime, name in probe and name not in self.locked)
                for name, (size, mtime) in files.items()}

    def launch(self, row, file):
        if not self.found:
            return False
        self.launched.append((row[0], file))
        self.busy.add(row[0])
        return True

    def sweep(self, times=1):
        fired = 0
        for _ in range(times):
            self.now += 2
            fired += self.runner.sweep(at_capacity=lambda: self.full,
                                       running=lambda row: row[0] in self.busy,
                                       launch=self.launch)
            if not self.lasts:
                self.busy -= {trigger_id for trigger_id, _file in self.launched}
        return fired

    def trigger(self, folder="/in", rule=SKIP, **kw):
        kw.setdefault("script_id", self.sid)
        return self.db.add_trigger("script", folder=folder, rule=rule, enabled=True, **kw)

    def drop(self, *names, folder="/in", mtime=1):
        for name in names:
            self.folders[folder][name] = (1, mtime)

    def files(self):
        return [os.path.basename(file) for _id, file in self.launched]

    def test_a_dropped_file_runs_once_with_its_full_path(self):
        trigger_id = self.trigger()
        self.drop("old.txt")
        self.sweep(3)
        self.drop("a.txt")
        self.assertEqual(self.sweep(10), 1)
        self.assertEqual(self.launched, [(trigger_id, os.path.join("/in", "a.txt"))])

    def test_a_finished_download_runs_under_its_real_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.lister = trigger_runner.list_folder
            self.runner = self.make_runner()
            self.trigger(tmp)
            self.sweep(2)
            partial = Path(tmp) / "a.pdf.crdownload"
            partial.write_bytes(b"1")
            self.assertEqual(self.sweep(10), 0)
            partial.rename(Path(tmp) / "a.pdf")
            self.assertEqual(self.sweep(10), 1)
            self.assertEqual(self.launched[0][1], os.path.join(tmp, "a.pdf"))

    def test_a_disabled_trigger_lists_nothing(self):
        self.db.add_trigger("script", script_id=self.sid, folder="/in")
        self.sweep(3)
        self.assertEqual(self.listed, [])

    def test_skip_runs_the_first_of_a_burst(self):
        self.trigger()
        self.sweep(2)
        self.drop("b.txt", "a.txt", "c.txt")
        self.assertEqual(self.sweep(20), 1)
        self.assertEqual(self.files(), ["a.txt"])

    def test_queue_one_runs_the_first_then_the_newest(self):
        trigger_id = self.trigger(rule=QUEUE_ONE)
        self.lasts = True
        self.sweep(2)
        for name in ("a.txt", "b.txt", "c.txt"):
            self.drop(name)
            self.sweep()
        self.sweep(10)
        self.assertEqual(self.files(), ["a.txt"])
        self.busy.clear()
        self.sweep(3)
        self.assertEqual(self.files(), ["a.txt", "c.txt"])
        self.busy.discard(trigger_id)
        self.sweep(10)
        self.assertEqual(self.files(), ["a.txt", "c.txt"])

    def test_a_queued_file_waits_through_the_cap(self):
        self.trigger(rule=QUEUE_ONE)
        self.sweep(2)
        self.full = True
        self.drop("a.txt")
        self.assertEqual(self.sweep(10), 0)
        self.full = False
        self.sweep(3)
        self.assertEqual(self.files(), ["a.txt"])

    def test_a_queued_file_that_vanished_is_dropped(self):
        self.trigger(rule=QUEUE_ONE)
        self.sweep(2)
        self.full = True
        self.drop("a.txt")
        self.sweep(10)
        del self.folders["/in"]["a.txt"]
        self.sweep(2)
        self.full = False
        self.assertEqual(self.sweep(5), 0)

    def test_a_queued_file_that_changed_settles_again_first(self):
        self.trigger(rule=QUEUE_ONE)
        self.sweep(2)
        self.full = True
        self.drop("a.txt")
        self.sweep(10)
        self.drop("a.txt", mtime=2)
        self.sweep(2)
        self.full = False
        self.assertEqual(self.sweep(2), 0)
        self.assertEqual(self.sweep(10), 1)

    def test_switching_to_skip_forgets_the_queued_file(self):
        trigger_id = self.trigger(rule=QUEUE_ONE)
        self.sweep(2)
        self.full = True
        self.drop("a.txt")
        self.sweep(10)
        self.db.update_trigger(trigger_id, folder="/in", rule=SKIP, enabled=True)
        self.sweep(2)
        self.db.update_trigger(trigger_id, folder="/in", rule=QUEUE_ONE, enabled=True)
        self.full = False
        self.assertEqual(self.sweep(10), 0)

    def test_skip_drops_at_the_cap(self):
        self.trigger()
        self.sweep(2)
        self.full = True
        self.drop("a.txt")
        self.sweep(10)
        self.full = False
        self.assertEqual(self.sweep(10), 0)

    def test_skip_drops_what_arrives_during_a_run(self):
        self.trigger()
        self.lasts = True
        self.sweep(2)
        self.drop("a.txt")
        self.sweep(6)
        self.drop("result.txt")
        self.sweep(6)
        self.busy.clear()
        self.sweep(10)
        self.assertEqual(self.files(), ["a.txt"])
        self.drop("b.txt")
        self.sweep(10)
        self.assertEqual(self.files(), ["a.txt", "b.txt"])

    def test_what_a_run_wrote_just_before_it_ended_does_not_restart_it(self):
        self.trigger()
        self.lasts = True
        self.sweep(2)
        self.drop("a.txt")
        self.sweep(6)
        self.assertEqual(self.files(), ["a.txt"])
        self.drop("result.txt")
        self.busy.clear()
        self.assertEqual(self.sweep(20), 0)

    def test_what_a_run_shorter_than_a_sweep_wrote_does_not_restart_it(self):
        self.trigger()
        self.sweep(2)
        self.drop("a.txt")
        while not self.launched:
            self.sweep()
            self.assertLess(self.now, 60)
        self.drop("result.txt")
        self.assertEqual(self.sweep(20), 0)

    def test_what_a_run_wrote_is_still_known_after_an_outage(self):
        self.trigger()
        self.sweep(2)
        self.drop("a.txt")
        while not self.launched:
            self.sweep()
            self.assertLess(self.now, 60)
        files = {**self.folders["/in"], "result.txt": (1, 1)}
        self.folders["/in"] = OSError("gone")
        with self.assertLogs("ryos.trigger_runner", "WARNING"):
            self.sweep(5)
        self.folders["/in"] = files
        self.assertEqual(self.sweep(20), 0)

    def test_a_run_during_a_slow_listing_is_noticed(self):
        work = []
        self.runner = self.make_runner(start=work.append)
        trigger_id = self.trigger()
        self.sweep()
        work.pop()()
        self.sweep()
        self.busy.add(trigger_id)
        self.sweep()
        self.busy.clear()
        work.pop()()
        self.drop("result.txt")
        for _ in range(10):
            self.assertEqual(self.sweep(), 0)
            work.pop()()

    def test_a_missing_folder_is_retried_and_warned_of_once(self):
        trigger_id = self.trigger()
        self.drop("old.txt")
        self.sweep(2)
        files = self.folders["/in"]
        self.folders["/in"] = OSError("the share is gone")
        with self.assertLogs("ryos.trigger_runner", "WARNING") as logs:
            self.sweep(10)
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(self.db.get_trigger(script_id=self.sid)[6], 1)
        self.folders["/in"] = {**files, "new.txt": (1, 1)}
        self.sweep(10)
        self.assertEqual(self.launched, [(trigger_id, os.path.join("/in", "new.txt"))])
        self.folders["/in"] = OSError("gone again")
        with self.assertLogs("ryos.trigger_runner", "WARNING") as logs:
            self.sweep(5)
        self.assertEqual(len(logs.output), 1)

    def test_any_failure_to_list_leaves_the_trigger_working(self):
        self.trigger()
        self.folders["/in"] = ValueError("embedded null character")
        with self.assertLogs("ryos.trigger_runner", "WARNING"):
            self.sweep(3)
        self.folders["/in"] = {}
        self.sweep(2)
        self.drop("a.txt")
        self.assertEqual(self.sweep(10), 1)

    def test_a_used_up_file_is_not_tried_again(self):
        self.trigger()
        self.sweep(2)
        self.drop("a.txt")
        self.sweep(20)
        self.assertEqual(self.files(), ["a.txt"])
        self.assertEqual(self.db.get_trigger(script_id=self.sid)[6], 1)

    def test_a_missing_target_disables(self):
        self.trigger()
        self.found = False
        self.sweep(2)
        self.drop("a.txt")
        with self.assertLogs("ryos.trigger_runner", "WARNING"):
            self.assertEqual(self.sweep(10), 0)
        self.assertEqual(self.db.get_trigger(script_id=self.sid)[6], 0)

    def test_another_folder_starts_from_what_it_holds(self):
        trigger_id = self.trigger()
        self.sweep(3)
        self.folders["/other"] = {"old.txt": (1, 1)}
        self.db.update_trigger(trigger_id, folder="/other", rule=SKIP, enabled=True)
        self.assertEqual(self.sweep(10), 0)
        self.drop("new.txt", folder="/other")
        self.sweep(10)
        self.assertEqual(self.launched, [(trigger_id, os.path.join("/other", "new.txt"))])

    def test_enabling_again_starts_from_what_is_there(self):
        trigger_id = self.trigger()
        self.sweep(3)
        self.db.set_trigger_enabled(trigger_id, False)
        self.sweep()
        self.drop("meanwhile.txt")
        self.db.set_trigger_enabled(trigger_id, True)
        self.assertEqual(self.sweep(10), 0)

    def test_a_late_listing_of_the_folder_before_is_ignored(self):
        work = []
        self.runner = self.make_runner(start=work.append)
        trigger_id = self.trigger()
        self.sweep()
        late = work.pop()
        self.folders["/other"] = {"old.txt": (1, 1)}
        self.db.update_trigger(trigger_id, folder="/other", rule=SKIP, enabled=True)
        self.sweep()
        late()
        for _ in range(10):
            self.assertEqual(self.sweep(), 0)
            if work:
                work.pop()()
        self.assertEqual(self.launched, [])

    def test_one_slow_folder_holds_up_no_other(self):
        work = []
        other = self.db.add("o", "/x/o.py", "", "", "")
        self.folders["/slow"] = {}

        def start(fn):
            before = len(self.listed)
            fn()
            if self.listed[before] == "/slow":
                work.append(self.runner._results.queue.pop())

        self.runner = self.make_runner(start=start)
        self.trigger("/slow")
        fine = self.trigger(script_id=other)
        self.sweep(3)
        self.drop("a.txt")
        self.sweep(10)
        self.assertEqual(self.listed.count("/slow"), 1)
        self.assertEqual(self.launched, [(fine, os.path.join("/in", "a.txt"))])
        self.runner._results.put(work.pop())
        self.sweep()
        self.assertEqual(self.listed.count("/slow"), 2)

    def test_the_real_lister(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a.txt").write_bytes(b"12345")
            (folder / "b.txt").write_bytes(b"1")
            (folder / "c.crdownload").write_bytes(b"1")
            (folder / "sub").mkdir()
            (folder / "sub" / "deep.txt").write_bytes(b"1")
            found = trigger_runner.list_folder(tmp, frozenset({"a.txt"}))
            stamp = (folder / "a.txt").stat().st_mtime_ns
        self.assertEqual(sorted(found), ["a.txt", "b.txt"])
        self.assertEqual(found["a.txt"], Seen(5, stamp, True))
        self.assertFalse(found["b.txt"].free)
        with self.assertRaises(OSError):
            trigger_runner.list_folder(tmp, frozenset())

    def test_the_real_lister_says_what_it_cannot_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("gone.txt", "denied.txt", "locked.txt"):
                (Path(tmp) / name).write_bytes(b"1")
            real_stat = os.stat

            def stat(path, *args, **kw):
                name = os.path.basename(path)
                if name in ("gone.txt", "denied.txt"):
                    raise (FileNotFoundError if name == "gone.txt" else PermissionError)(name)
                return real_stat(path, *args, **kw)

            with mock.patch.object(trigger_runner.os, "stat", stat), \
                    mock.patch.object(trigger_runner, "open", create=True,
                                      side_effect=PermissionError("in use")):
                found = trigger_runner.list_folder(tmp, frozenset({"locked.txt"}))
        self.assertEqual(sorted(found), ["denied.txt", "locked.txt"])
        self.assertIsNone(found["denied.txt"])
        self.assertFalse(found["locked.txt"].free)

    @unittest.skipUnless(sys.platform == "win32", "only Windows refuses a file in use")
    def test_the_real_lister_sees_a_file_held_open_as_it_is_now(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                       wintypes.HANDLE]
        kernel.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        generic_write, create_new, normal = 0x40000000, 1, 0x80
        with tempfile.TemporaryDirectory() as tmp:
            handle = kernel.CreateFileW(str(Path(tmp) / "a.bin"), generic_write, 0, None,
                                        create_new, normal, None)
            self.assertNotEqual(handle, wintypes.HANDLE(-1).value)
            try:
                written = wintypes.DWORD()
                self.assertTrue(kernel.WriteFile(handle, b"x" * 9, 9,
                                                 ctypes.byref(written), None))
                held = trigger_runner.list_folder(tmp, frozenset({"a.bin"}))["a.bin"]
            finally:
                kernel.CloseHandle(handle)
            after = trigger_runner.list_folder(tmp, frozenset({"a.bin"}))["a.bin"]
        self.assertEqual((held.size, held.free), (9, False))
        self.assertEqual((after.size, after.free), (9, True))


class TestTriggeredRuns(unittest.TestCase):
    """What a triggered run is given, and what it is recorded as."""

    FILE = os.path.join("C:", "in", "a b.txt")

    def setUp(self):
        from ryos.db import SOURCE_TRIGGER
        self.source = SOURCE_TRIGGER
        self.tmp = Path(tempfile.mkdtemp())
        self.db = ScriptDB(self.tmp / "t.db")
        self.base = self.tmp / "base"
        self.base.mkdir()
        self.db.create_group("G", base_dir=str(self.base))
        self.path = str(self.tmp / "s.py")
        Path(self.path).write_text("pass\n", encoding="utf-8")
        self.launched = []
        self.outcomes = []
        self.statuses = []
        self.output = []
        self.host = self.make_host()

    def make_host(self, **kw):
        launched, outcomes = self.launched, self.outcomes

        class Host(jobhost.JobHost):
            def _launch(self, job, spec, name, script_id, step_token=None):
                launched.append(spec)
                status = outcomes.pop(0) if outcomes else "ok"
                self.queue.put(("done_tag", job.job_id, script_id, status, "ok", "",
                                step_token))

        return Host(self.db, {"max_parallel_jobs": 1}, call_later=lambda s, fn: None,
                    on_status=self.statuses.append, base_notes=True,
                    on_output=lambda tab, text, *rest: self.output.append(text), **kw)

    def script(self, name="s", **kw):
        return self.db.add(name, self.path, "", "python", "G", **kw)

    def pipeline(self, *scripts):
        pid = self.db.create_pipeline("P", "G")
        return pid, [self.db.add_pipeline_step(pid, sid) for sid in scripts]

    def fire(self, *, file=None, **target):
        kind = "pipeline" if "pipeline_id" in target else "script"
        self.db.add_trigger(kind, folder=str(self.tmp), enabled=True, **target)
        row = self.db.get_trigger(**target)
        found = self.host._launch_item(row, self.source, "Triggered", file or self.FILE)
        self.host.pump()
        return found

    def given(self):
        return [{name: value for name, value in (spec.env or {}).items()
                 if name.upper() == "RYOS_TRIGGER_FILE"} for spec in self.launched]

    def sources(self, **where):
        return [(row[3], row[10]) for row in self.db.list_runs(**where)]

    def test_a_script_gets_the_file(self):
        sid = self.script()
        self.assertTrue(self.fire(script_id=sid))
        self.assertEqual(self.given(), [{"RYOS_TRIGGER_FILE": self.FILE}])
        self.assertEqual(self.sources(script_id=sid), [("script", "trigger")])

    def test_every_step_of_a_pipeline_gets_the_file(self):
        pid, _steps = self.pipeline(self.script("one"), self.script("two"))
        self.assertTrue(self.fire(pipeline_id=pid))
        self.assertEqual(self.given(), [{"RYOS_TRIGGER_FILE": self.FILE}] * 2)
        self.assertIn(("pipeline", "trigger"), self.sources(pipeline_id=pid))

    def test_a_retry_gets_the_file(self):
        pid, (step,) = self.pipeline(self.script())
        self.db.set_step_policy(step, retries=1)
        self.outcomes[:] = ["error", "ok"]
        self.fire(pipeline_id=pid)
        self.assertEqual(self.given(), [{"RYOS_TRIGGER_FILE": self.FILE}] * 2)

    def test_the_file_wins_over_what_is_configured(self):
        sid = self.script(env_vars='{"Ryos_Trigger_File": "own", "OWN": "kept"}')
        pid, _steps = self.pipeline(sid)
        self.db.set_pipeline_params(pid, [("ryos_trigger_file", "parameter"), ("P", "1")])
        with mock.patch.dict(os.environ, {"RYOS_TRIGGER_FILE": "inherited"}):
            self.fire(script_id=sid)
            self.fire(pipeline_id=pid)
        self.assertEqual(self.given(), [{"RYOS_TRIGGER_FILE": self.FILE}] * 2)
        self.assertEqual([spec.env["OWN"] for spec in self.launched], ["kept", "kept"])
        self.assertEqual(self.launched[1].env["P"], "1")

    def test_a_secret_of_that_name_wins(self):
        sid = self.script()
        store = MemoryStore()
        credentials.set_secret(self.db, store, sid, "RYOS_TRIGGER_FILE", "the secret")
        self.host = self.make_host(secrets=store)
        self.fire(script_id=sid)
        self.assertEqual(self.given(), [{"RYOS_TRIGGER_FILE": "the secret"}])

    def manual(self, sid, pid):
        self.host.run_script(sid, "s", self.path, "", "python")
        self.host.pump()
        self.host.run_pipeline(pid, "P", active_group="G")
        self.host.pump()

    def test_a_manual_run_never_inherits_a_file(self):
        sid = self.script()
        pid, _steps = self.pipeline(sid)
        with mock.patch.dict(os.environ, {"RYOS_TRIGGER_FILE": "inherited", "STAYS": "1"}):
            self.manual(sid, pid)
        self.assertEqual(self.given(), [{}, {}])
        self.assertEqual([spec.env["STAYS"] for spec in self.launched], ["1", "1"])

    def test_a_manual_run_with_nothing_to_remove_inherits_as_before(self):
        sid = self.script()
        pid, _steps = self.pipeline(sid)
        with mock.patch.dict(os.environ):
            os.environ.pop("RYOS_TRIGGER_FILE", None)
            self.manual(sid, pid)
        self.assertEqual([spec.env for spec in self.launched], [None, None])

    def test_a_configured_value_reaches_a_manual_run(self):
        sid = self.script(env_vars='{"RYOS_TRIGGER_FILE": "sample.txt"}')
        pid, _steps = self.pipeline(sid)
        with mock.patch.dict(os.environ, {"RYOS_TRIGGER_FILE": "inherited"}):
            self.manual(sid, pid)
        self.assertEqual(self.given(), [{"RYOS_TRIGGER_FILE": "sample.txt"}] * 2)

    def test_an_outside_script_gets_no_note(self):
        sid = self.script()
        self.fire(script_id=sid)
        self.assertFalse([text for text in self.output if "Note:" in text])
        self.manual(sid, self.pipeline(sid)[0])
        self.assertTrue([text for text in self.output if "Note:" in text])

    def test_a_refusal_goes_to_the_status_line(self):
        sid = self.script()
        os.remove(self.path)
        self.assertTrue(self.fire(script_id=sid))
        self.assertEqual(self.statuses, ["Triggered run refused: File Not Found"])
        self.assertEqual(self.launched, [])

    def test_a_missing_item_is_told_apart(self):
        sid = self.script()
        self.db.add_trigger("script", script_id=sid, folder="/in")
        row = self.db.get_trigger(script_id=sid)
        self.db.delete(sid)
        self.assertFalse(self.host._launch_item(row, self.source, "Triggered", self.FILE))

    def test_the_host_sweeps_one_run_at_a_time(self):
        now = [0.0]
        files = {}
        runner = trigger_runner.TriggerRunner(
            self.db, clock=lambda: now[0], start=lambda fn: fn(),
            lister=lambda folder, probe: {n: Seen(1, 1, True) for n in files.get(folder, ())})
        self.host = self.make_host(triggers=runner)
        first, second = self.script("one"), self.script("two")
        self.db.add_trigger("script", script_id=first, folder="/one", enabled=True)
        self.db.add_trigger("script", script_id=second, folder="/two", enabled=True)

        def sweep():
            now[0] += 2
            return self.host.sweep_triggers()

        sweep()
        sweep()
        files.update({"/one": ["a.txt"], "/two": ["b.txt"]})
        self.assertEqual([sweep() for _ in range(8)].count(1), 1)
        self.assertEqual(len(self.launched), 1)
        self.host.pump()
        self.assertEqual(self.sources(script_id=first), [("script", "trigger")])
        self.assertEqual(self.sources(script_id=second), [])

    def test_a_host_lists_nothing_until_it_is_swept(self):
        self.db.add_trigger("script", script_id=self.script(), folder=str(self.tmp),
                            enabled=True)
        with mock.patch.object(trigger_runner.threading, "Thread") as thread:
            host = self.make_host()
            host.run_due_schedules()
            host.pump()
            thread.assert_not_called()
            host.sweep_triggers()
            thread.assert_called_once()


class TestTriggerStorage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = ScriptDB(self.tmp / "t.db")
        self.db.create_group("G")
        self.db.create_group("H")
        self.sid = self.db.add("s", "/s.py", "", "", "G")
        self.pid = self.db.create_pipeline("P", "G")
        self.db.add_pipeline_step(self.pid, self.sid)
        self.away = self.db.add("away", "/away.py", "", "", "H")
        self.on_script = self.db.add_trigger("script", script_id=self.sid, folder="/in",
                                             rule=QUEUE_ONE, enabled=True)
        self.on_pipeline = self.db.add_trigger("pipeline", pipeline_id=self.pid, folder="/p")
        self.on_away = self.db.add_trigger("script", script_id=self.away, folder="/a")

    def left(self):
        return [row[0] for row in self.db.list_triggers()]

    def test_a_trigger_is_as_it_was_after_a_restart(self):
        rows = ScriptDB(self.tmp / "t.db").list_triggers()
        self.assertEqual([row[:7] for row in rows], [
            (self.on_script, "script", self.sid, None, "/in", "queue", 1),
            (self.on_pipeline, "pipeline", None, self.pid, "/p", "skip", 0),
            (self.on_away, "script", self.away, None, "/a", "skip", 0)])

    def test_finding_changing_and_removing_one(self):
        self.assertEqual(self.db.get_trigger(script_id=self.sid)[0], self.on_script)
        self.assertEqual(self.db.get_trigger(pipeline_id=self.pid)[0], self.on_pipeline)
        self.assertIsNone(self.db.get_trigger(script_id=999))
        self.assertEqual([row[0] for row in self.db.list_triggers(enabled_only=True)],
                         [self.on_script])
        self.db.update_trigger(self.on_script, folder="/new", rule=SKIP, enabled=False)
        self.assertEqual(self.db.get_trigger(script_id=self.sid)[4:7], ("/new", "skip", 0))
        self.db.set_trigger_enabled(self.on_script, True)
        self.assertEqual(self.db.get_trigger(script_id=self.sid)[6], 1)
        self.db.delete_trigger(self.on_script)
        self.assertEqual(self.left(), [self.on_pipeline, self.on_away])

    def test_the_migration_adds_an_empty_table_and_is_safe_twice(self):
        from contextlib import closing
        from ryos.db import _migrate_triggers
        with closing(sqlite3.connect(":memory:")) as conn:
            _migrate_triggers(conn)
            _migrate_triggers(conn)
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(triggers)")],
                             ["id", "kind", "script_id", "pipeline_id", "folder", "rule",
                              "enabled", "created_at"])
            self.assertEqual(conn.execute("SELECT * FROM triggers").fetchall(), [])

    def test_every_fixture_upgrades_with_no_triggers(self):
        fixtures = sorted(FIXTURE_DBS.glob("*.db"))
        self.assertTrue(fixtures)
        for fixture in fixtures:
            with self.subTest(fixture=fixture.name):
                copy = self.tmp / fixture.name
                shutil.copyfile(fixture, copy)
                self.assertEqual(ScriptDB(copy).list_triggers(), [])
                self.assertEqual(_user_version(copy), SCHEMA_VERSION)

    def test_deleting_takes_the_trigger(self):
        for how, delete, left in (
                ("delete", lambda: self.db.delete(self.sid), [self.on_pipeline, self.on_away]),
                ("delete_pipeline", lambda: self.db.delete_pipeline(self.pid), [self.on_away]),
                ("delete_many", lambda: self.db.delete_many([self.away]), [])):
            with self.subTest(how=how):
                delete()
                self.assertEqual(self.left(), left)

    def test_deleting_every_script_keeps_the_pipeline_triggers(self):
        self.db.delete_all()
        self.assertEqual(self.left(), [self.on_pipeline])

    def test_a_replace_takes_only_the_imported_groups_triggers(self):
        path = str(self.tmp / "g.json")
        self.db.export_to_file(path, group_name="G")
        self.assertNotIn("trigger_id", Path(path).read_text(encoding="utf-8"))
        self.assertNotIn("/in", Path(path).read_text(encoding="utf-8"))
        self.db.import_from_file(path, replace=True)
        self.assertEqual(self.left(), [self.on_away])

    def test_copies_leave_the_trigger_with_the_original(self):
        everything = self.left()
        for kind, item in ((cardmenu.SCRIPT, self.sid), (cardmenu.PIPELINE, self.pid)):
            cardmenu.clone(self.db, kind, item)
            cardmenu.copy_to_group(self.db, kind, item, "H")
        self.db.clone_group("G", "G copy")
        self.assertEqual(self.left(), everything)
