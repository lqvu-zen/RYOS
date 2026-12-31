"""The command line: ``ryos list`` / ``run`` / ``pipeline``.

Most tests call ``cli.main`` with a throwaway database and a stand-in for
"tell the running window"; one runs the real entry point in a child process
with APPDATA pointed at a temp folder, to prove the CLI path never takes the
instance lock, writes run-at-login or imports Qt.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from ryos import __version__, cli, credentials  # noqa: E402
from ryos.db import FAIL_STOP, SOURCE_CLI, ScriptDB  # noqa: E402
from ryos.logger import setup_logging  # noqa: E402


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = ScriptDB(self.tmp / "t.db")
        for g in ("A", "B"):
            self.db.create_group(g)
        self.notified = 0

    def script(self, name, body, group="A", params="", env_vars=None):
        path = self.tmp / f"{name.replace(' ', '_')}_{group}.py"
        path.write_text(body, encoding="utf-8")
        return self.db.add(name, str(path), params, sys.executable, group,
                           env_vars=env_vars)

    def ryos(self, *argv):
        """(exit code, stdout, stderr) of one command."""
        out, err = io.StringIO(), io.StringIO()

        def notify():
            self.notified += 1
        code = cli.main(list(argv), db=self.db, settings={"launcher_release_seconds": 0},
                        out=out, err=err, notify_window=notify)
        return code, out.getvalue(), err.getvalue()


class TestWhichCommandLines(unittest.TestCase):
    def test_plain_ryos_still_opens_the_window(self):
        for argv in ([], ["--startup"]):
            self.assertFalse(cli.is_cli(argv), argv)
        for argv in (["list"], ["run", "x"], ["pipeline", "x"], ["--help"], ["--version"]):
            self.assertTrue(cli.is_cli(argv), argv)

    def test_version_and_help(self):
        out = io.StringIO()
        sys_stdout, sys.stdout = sys.stdout, out
        try:
            self.assertEqual(cli.main(["--version"]), 0)
            self.assertEqual(cli.main(["run", "--help"]), 0)
        finally:
            sys.stdout = sys_stdout
        self.assertIn(f"RYOS {__version__}", out.getvalue())
        self.assertIn("--preset", out.getvalue())

    def test_a_bad_command_line(self):
        err = io.StringIO()
        sys_stderr, sys.stderr = sys.stderr, err
        try:
            self.assertEqual(cli.main(["run", "x", "--preset", "a", "--params", "b"]),
                             cli.EXIT_USAGE)
        finally:
            sys.stderr = sys_stderr


class TestList(_Base):
    def test_lists_scripts_and_pipelines_without_their_environment(self):
        sid = self.script("build", "", env_vars="TOKEN=secret123")
        self.db.replace_param_presets(sid, [("quick", "--q")])
        pid = self.db.create_pipeline("ship", "B")
        self.db.add_pipeline_step(pid, sid)
        code, out, _ = self.ryos("list", "--json")
        self.assertEqual(code, 0)
        listing = json.loads(out)
        self.assertEqual(listing["scripts"], [
            {"id": sid, "name": "build", "group": "A", "ref": "A/build", "presets": ["quick"]}])
        self.assertEqual(listing["pipelines"], [
            {"id": pid, "name": "ship", "group": "B", "ref": "B/ship", "steps": 1}])
        code, out, _ = self.ryos("list")
        self.assertIn("A/build", out)
        self.assertIn("presets: quick", out)
        self.assertIn("1 step", out)
        for text in (out, json.dumps(listing)):
            self.assertNotIn("secret123", text)

    def test_nothing_yet(self):
        self.assertIn("No scripts", self.ryos("list")[1])

    def test_one_group(self):
        self.script("build", "", group="A")
        self.script("deploy", "", group="B")
        pid = self.db.create_pipeline("ship", "A")
        code, out, _ = self.ryos("list", "--group", "A")
        self.assertEqual(code, 0)
        self.assertIn("A/build", out)
        self.assertNotIn("B/deploy", out)
        code, out, _ = self.ryos("list", "--group", "A", "--json")
        listing = json.loads(out)
        self.assertEqual([s["ref"] for s in listing["scripts"]], ["A/build"])
        self.assertEqual([p["id"] for p in listing["pipelines"]], [pid])
        self.db.create_group("Empty")
        self.assertIn("Empty has no scripts or pipelines yet.",
                      self.ryos("list", "--group", "Empty")[1])

    def test_an_unknown_group(self):
        code, out, err = self.ryos("list", "--group", "Nope")
        self.assertEqual((code, out), (cli.EXIT_REFUSED, ""))
        self.assertIn("The groups are: A, B.", err)
        code, out, _ = self.ryos("list", "--group", "Nope", "--json")
        self.assertEqual((code, json.loads(out)["status"]), (cli.EXIT_REFUSED, "refused"))


class TestRun(_Base):
    def test_a_pass_streams_its_output_and_tells_the_window(self):
        self.script("hello", "print('hi there')\n")
        code, out, err = self.ryos("run", "hello")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("hi there", out)
        self.assertEqual(self.notified, 1)

    def test_a_failure_exits_with_the_scripts_code(self):
        self.script("boom", "import sys\nsys.exit(3)\n")
        self.assertEqual(self.ryos("run", "boom")[0], 3)

    def test_json(self):
        sid = self.script("args", "import sys\nprint(' '.join(sys.argv[1:]))\n")
        self.db.replace_param_presets(sid, [("quick", "--fast 1")])
        code, out, _ = self.ryos("run", "A/args", "--preset", "quick", "--json")
        result = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual((result["status"], result["exit_code"], result["ref"]),
                         ("ok", 0, "A/args"))
        self.assertEqual(result["output"][0], "--fast 1")
        self.assertGreaterEqual(result["duration_seconds"], 0)
        self.assertEqual(self.db.list_runs(script_id=sid)[0][10], SOURCE_CLI)

    def test_outside_the_base_folder_adds_nothing_to_the_output(self):
        base = self.tmp / "base"
        base.mkdir()
        self.db.set_group_base_dir("A", str(base))
        self.script("away", "print('hi')\n")
        code, out, _ = self.ryos("run", "away")
        self.assertEqual((code, out.strip().splitlines()[0]), (0, "hi"))
        self.assertNotIn("Note:", out)
        _, out, _ = self.ryos("run", "away", "--json")
        result = json.loads(out)
        self.assertEqual(result["output"][0], "hi")
        self.assertNotIn("Note:", out)

    def test_params(self):
        self.script("args", "import sys\nprint('got', *sys.argv[1:])\n", params="--own")
        # Parameters usually start with a dash, so they are given with "=".
        self.assertIn("got --x 1", self.ryos("run", "args", "--params=--x 1")[1])
        self.assertIn("got plain", self.ryos("run", "args", "--params", "plain")[1])

    def test_refusals(self):
        self.script("build", "")
        self.script("build", "", group="B")
        cases = {
            ("run", "build"): "'A/build'",              # ambiguous: lists both
            ("run", "nope"): "No script named 'nope'",
            ("run", "A/build", "--preset", "x"): "no preset 'x'",
        }
        for argv, words in cases.items():
            with self.subTest(argv):
                code, out, err = self.ryos(*argv)
                self.assertEqual(code, cli.EXIT_REFUSED)
                self.assertIn(words, err)
                self.assertEqual(out, "")
        code, out, _ = self.ryos("run", "nope", "--json")
        self.assertEqual((code, json.loads(out)["status"]), (cli.EXIT_REFUSED, "refused"))
        self.assertEqual(self.notified, 0)          # nothing ran

    def test_a_pattern_failure_exits_1_and_says_why(self):
        sid = self.script("tests", "print('3 passed')\nprint('1 FAILED')\n")
        self.db.set_failure_rules(sid, [], True)
        code, out, _ = self.ryos("run", "tests")
        self.assertEqual(code, cli.EXIT_FAILED)
        self.assertIn('matched "FAILED" (common pattern) on line 2: 1 FAILED', out)
        code, out, _ = self.ryos("run", "tests", "--json")
        result = json.loads(out)
        self.assertEqual((code, result["status"], result["exit_code"]),
                         (cli.EXIT_FAILED, "error", 0))
        self.assertEqual(result["failed_by"], {"rule": "FAILED", "common": True,
                                               "line": "1 FAILED", "line_no": 2})
        self.db.set_failure_rules(sid, [], False)
        code, out, _ = self.ryos("run", "tests", "--json")
        self.assertEqual((code, json.loads(out)["failed_by"]), (0, None))

    def test_a_timeout(self):
        self.script("slow", "import time\ntime.sleep(60)\n")
        code, _out, err = self.ryos("run", "slow", "--timeout", "0.5")
        self.assertEqual(code, cli.EXIT_TIMEOUT)
        self.assertIn("timed out", err)


class TestPipeline(_Base):
    def test_a_pass_and_a_failure(self):
        ok = self.script("ok", "print('step ok')\n")
        bad = self.script("bad", "import sys\nsys.exit(4)\n")
        good = self.db.create_pipeline("good", "A")
        self.db.add_pipeline_step(good, ok)
        broken = self.db.create_pipeline("broken", "A")
        step = self.db.add_pipeline_step(broken, bad)
        self.db.set_step_policy(step, on_failure=FAIL_STOP)
        code, out, _ = self.ryos("pipeline", "good")
        self.assertEqual(code, 0)
        self.assertIn("step ok", out)
        code, out, _ = self.ryos("pipeline", "broken", "--json")
        self.assertEqual((code, json.loads(out)["status"]), (cli.EXIT_FAILED, "error"))

    def with_params(self):
        sid = self.script("show", "import os\nprint('T=' + os.environ['TARGET'],"
                                  " 'N=' + os.environ['NOTE'])\n")
        pid = self.db.create_pipeline("ship", "A")
        self.db.add_pipeline_step(pid, sid)
        self.db.set_pipeline_params(pid, [("TARGET", "staging"), ("NOTE", "")])
        return pid

    def test_a_step_passes_a_path_on(self):
        made = str(self.tmp / "a folder" / "out.txt")
        one = self.script("one", f"print('::ryos set OUT=' + {made!r})\n")
        two = self.script("two", "print('middle')\n")
        three = self.script("three", "import os\nprint('got=' + os.environ['OUT'])\n")
        pid = self.db.create_pipeline("ship", "A")
        for sid in (one, two, three):
            self.db.add_pipeline_step(pid, sid)
        code, out, _ = self.ryos("pipeline", "ship")
        self.assertEqual(code, 0)
        self.assertIn("::ryos set OUT=" + made, out.splitlines())
        self.assertIn("got=" + made, out.splitlines())

    def test_param_gives_a_value_for_this_run(self):
        pid = self.with_params()
        for argv, said in (
                ((), "T=staging N="),
                (("--param", "target=live"), "T=live N="),
                (("--param", "TARGET=a", "--param", "NOTE=x y", "--param", "TARGET=b"),
                 "T=b N=x y"),
                (("--param", "NOTE=k=v=w"), "T=staging N=k=v=w"),
                (("--param", "TARGET="), "T= N=")):
            with self.subTest(argv=argv):
                code, out, _ = self.ryos("pipeline", "ship", *argv)
                self.assertEqual(code, 0)
                self.assertIn(said, out.splitlines())
        self.assertEqual(self.db.pipeline_params(pid), [("TARGET", "staging"), ("NOTE", "")])

    def test_a_bad_param_is_refused_and_nothing_runs(self):
        pid = self.with_params()
        for bad, said in (("TARGET", "NAME=VALUE"), ("=x", "NAME=VALUE"),
                          ("NOPE=1", "TARGET, NOTE")):
            with self.subTest(param=bad):
                code, out, err = self.ryos("pipeline", "ship", "--param", bad)
                self.assertEqual((code, out), (cli.EXIT_REFUSED, ""))
                self.assertIn(said, err)
                code, out, _ = self.ryos("pipeline", "ship", "--param", bad, "--json")
                self.assertEqual((code, json.loads(out)["status"]),
                                 (cli.EXIT_REFUSED, "refused"))
        self.assertEqual(self.db.list_runs(pipeline_id=pid), [])


class _Manage(_Base):
    """The management commands, through cli.main as a person would type them.
    ``answer`` is what the terminal says to a question: True, False, or None
    for no terminal (an agent calling ryos-cli)."""

    def setUp(self):
        super().setUp()
        self.answer = None
        self.questions = []
        self.rebuilt = 0

    def ryos(self, *argv):
        out, err = io.StringIO(), io.StringIO()

        def ask(question):
            self.questions.append(question)
            return self.answer

        def rebuild():
            self.rebuilt += 1
        code = cli.main(list(argv), db=self.db, settings={}, out=out, err=err,
                        notify_window=lambda: None, rebuild_window=rebuild, ask=ask)
        return code, out.getvalue(), err.getvalue()

    def file(self, name="backup.py", folder=None):
        folder = folder or self.tmp
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text("print('ok')\n", encoding="utf-8")
        return str(path)


class TestAdd(_Manage):
    def test_adds_as_the_dialog_would_and_makes_the_group(self):
        code, out, _ = self.ryos("add", self.file(), "--group", "Tools", "--params=--fast")
        self.assertEqual(code, 0)
        self.assertIn("Added Tools/backup", out)
        rec = self.db.get(next(r[0] for r in self.db.list_all() if r[1] == "backup"))
        self.assertEqual((rec[1], rec[3], rec[4], rec[5]), ("backup", "--fast", "", "Tools"))
        self.assertIn("Tools", self.db.list_groups())
        self.assertEqual(self.rebuilt, 1)

    def test_a_name_already_in_the_group_is_refused(self):
        self.ryos("add", self.file(), "--group", "Tools")
        code, _, err = self.ryos("add", self.file("other.py"), "--group", "Tools",
                                 "--name", "backup")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("already has a script named 'backup'", err)
        # In another group the same name is fine.
        self.assertEqual(self.ryos("add", self.file(), "--group", "Home")[0], 0)

    def test_questions_refuse_without_yes(self):
        missing = str(self.tmp / "not-yet.py")
        code, _, err = self.ryos("add", missing, "--group", "Tools")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("--yes", err)
        self.assertEqual(self.ryos("add", missing, "--group", "Tools", "--yes")[0], 0)
        base = self.tmp / "base"
        base.mkdir()
        self.db.create_group("Based", base_dir=str(base))
        code, _, err = self.ryos("add", self.file("away.py"), "--group", "Based")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("outside the base folder", err)

    def test_a_working_folder_must_exist(self):
        code, _, err = self.ryos("add", self.file(), "--workdir", str(self.tmp / "nope"))
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("existing folder", err)

class TestEditRemove(_Manage):
    def setUp(self):
        super().setUp()
        self.ryos("add", self.file(), "--group", "Tools", "--params=--a")
        self.sid = self.db.list_all()[0][0]
        self.db.replace_param_presets(self.sid, [("full", "--full")])
        self.rebuilt = 0

    def test_edit_changes_what_was_given_only(self):
        code, out, _ = self.ryos("edit", "Tools/backup", "--params=--b", "--name", "nightly")
        self.assertEqual(code, 0)
        rec = self.db.get(self.sid)
        self.assertEqual((rec[1], rec[3]), ("nightly", "--b"))
        self.assertEqual([p[1] for p in self.db.list_param_presets(self.sid)], ["full"])

    def test_edit_refuses_a_taken_name(self):
        self.ryos("add", self.file("x.py"), "--group", "Tools")
        code, _, err = self.ryos("edit", "Tools/x", "--name", "backup")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("already has", err)

    def test_remove_asks_and_names_its_pipelines(self):
        pid = self.db.create_pipeline("ship", "Tools")
        self.db.add_pipeline_step(pid, self.sid)
        code, _, err = self.ryos("remove", "Tools/backup")         # no terminal
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.answer = False
        code, _, err = self.ryos("remove", "Tools/backup")
        self.assertIn("Left as it was", err)
        self.assertIn("'ship'", self.questions[-1])
        self.assertIsNotNone(self.db.get(self.sid))
        self.assertEqual(self.ryos("remove", "Tools/backup", "--yes")[0], 0)
        self.assertIsNone(self.db.get(self.sid))
        self.assertEqual(self.rebuilt, 1)

    def test_fail_on_adds_in_order_and_skips_a_repeat(self):
        code, out, _ = self.ryos("edit", "Tools/backup", "--fail-on", "boom",
                                 "--fail-on=-x", "--fail-on", "boom")
        self.assertEqual(code, 0)
        self.assertIn("Failure patterns: 'boom', '-x'.", out)
        self.ryos("edit", "Tools/backup", "--fail-on", "late", "--fail-on", "boom")
        self.assertEqual(self.db.failure_rules(self.sid), (["boom", "-x", "late"], False))

    def test_no_fail_on_removes_and_names_what_it_has(self):
        self.db.set_failure_rules(self.sid, ["a", "b"], False)
        self.assertEqual(self.ryos("edit", "Tools/backup", "--no-fail-on", "a",
                                   "--fail-on", "c")[0], 0)
        self.assertEqual(self.db.failure_rules(self.sid), (["b", "c"], False))
        code, _, err = self.ryos("edit", "Tools/backup", "--no-fail-on", "x",
                                 "--name", "nightly")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("has no failure pattern 'x' (it has: 'b', 'c')", err)
        self.assertEqual(self.db.get(self.sid)[1], "backup")
        self.assertEqual(self.db.failure_rules(self.sid), (["b", "c"], False))

    def test_a_bad_pattern_is_refused_and_nothing_changes(self):
        for pattern, why in (("foo(", "not a valid pattern"), (".*", "empty line")):
            with self.subTest(pattern=pattern):
                code, _, err = self.ryos("edit", "Tools/backup", "--fail-on", "ok",
                                         "--fail-on", pattern, "--name", "nightly",
                                         "--group", "Elsewhere")
                self.assertEqual(code, cli.EXIT_REFUSED)
                self.assertIn(why, err)
                self.assertEqual(self.db.get(self.sid)[1], "backup")
                self.assertNotIn("Elsewhere", self.db.list_groups())
                self.assertEqual(self.db.failure_rules(self.sid), ([], False))

    def test_fail_on_common_on_and_off(self):
        code, out, _ = self.ryos("edit", "Tools/backup", "--fail-on-common", "on")
        self.assertEqual((code, self.db.failure_rules(self.sid)), (0, ([], True)))
        self.assertIn("Failure patterns: the common set.", out)
        _, out, _ = self.ryos("edit", "Tools/backup", "--fail-on", "boom")
        self.assertIn("Failure patterns: 'boom' (and the common set).", out)
        _, out, _ = self.ryos("edit", "Tools/backup", "--fail-on-common", "off",
                              "--no-fail-on", "boom")
        self.assertIn("Failure patterns: none.", out)
        self.assertEqual(self.db.failure_rules(self.sid), ([], False))

    def test_edit_without_fail_on_keeps_the_rules(self):
        self.db.set_failure_rules(self.sid, ["boom"], True)
        code, out, _ = self.ryos("edit", "Tools/backup", "--name", "nightly")
        self.assertEqual(code, 0)
        self.assertNotIn("Failure patterns", out)
        self.assertEqual(self.db.failure_rules(self.sid), (["boom"], True))

    def test_presets(self):
        self.assertEqual(self.ryos("preset", "add", "Tools/backup", "quick",
                                   "--params=--fast")[0], 0)
        self.assertEqual([p[1:] for p in self.db.list_param_presets(self.sid)],
                         [("full", "--full"), ("quick", "--fast")])
        code, _, err = self.ryos("preset", "add", "Tools/backup", "quick", "--params=--x")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertEqual(self.ryos("preset", "remove", "Tools/backup", "full")[0], 0)
        code, _, err = self.ryos("preset", "remove", "Tools/backup", "full")
        self.assertIn("has no preset 'full'", err)

    def test_history(self):
        self.assertIn("Nothing has run yet", self.ryos("history")[1])
        cli.main(["run", "Tools/backup"], db=self.db, settings={}, out=io.StringIO(),
                 err=io.StringIO(), notify_window=lambda: None)
        code, out, _ = self.ryos("history", "Tools/backup")
        self.assertEqual(code, 0)
        self.assertIn("backup", out.splitlines()[1])
        rows = json.loads(self.ryos("history", "--json")[1])
        self.assertEqual((rows[0]["name"], rows[0]["status"], rows[0]["by"]),
                         ("backup", "ok", SOURCE_CLI))
        self.assertEqual(self.rebuilt, 0)          # reading changes nothing

    def test_history_stats(self):
        start = datetime.datetime(2026, 10, 5, 10, 0, 0)

        def record(kind, minute, status, seconds=1, name="x", **ids):
            began = start + datetime.timedelta(minutes=minute)
            self.db.record_run(kind, name=name, started_at=began,
                               finished_at=began + datetime.timedelta(seconds=seconds),
                               status=status, **ids)

        pid = self.db.create_pipeline("ship", "Tools")
        self.assertEqual(self.ryos("history", "Tools/backup", "--stats"),
                         (0, "No finished runs yet.\n", ""))
        for minute, seconds in enumerate((10, 10, 10, 12, 12, 12)):
            record("script", minute, "ok", seconds, script_id=self.sid)
        code, out, _ = self.ryos("history", "Tools/backup", "--stats", "--limit", "1")
        self.assertEqual((code, out), (0, "Success rate: 100%, 6 of 6 finished runs\n"
                                          "Usual time: 11s, lately 20% slower\n"))
        found = json.loads(self.ryos("history", "Tools/backup", "--stats", "--json")[1])
        self.assertEqual(found["trend"], {"direction": "slower", "percent": 20})

        for minute, status in enumerate(("ok", "ok", "error", "error", "stopped")):
            record("pipeline", minute, status, pipeline_id=pid)
        for minute in (2, 3, 4):
            record("step", minute, "error", name="build", script_id=self.sid,
                   pipeline_id=pid, step_index=2)
        code, out, _ = self.ryos("history", "ship", "--pipeline", "--stats")
        self.assertEqual((code, out), (0, "Success rate: 50%, 2 of 4 finished runs\n"
                                          "Fails most: step 2 build, 3 times\n"))
        code, out, _ = self.ryos("history", "ship", "--pipeline", "--stats", "--json")
        self.assertEqual((code, json.loads(out)), (0, {
            "id": pid, "kind": "pipeline", "name": "ship", "runs": 5, "passed": 2,
            "failed": 2, "stopped": 1, "success_percent": 50, "usual_seconds": None,
            "trend": None, "fails_most": {"step": 2, "name": "build", "count": 3}}))

        code, out, err = self.ryos("history", "--stats")
        self.assertEqual((code, out), (125, ""))
        self.assertIn("--stats needs a script, or a pipeline with --pipeline.", err)
        self.assertEqual(self.rebuilt, 0)

    def test_history_shows_a_pattern_failure(self):
        cli.main(["run", "Tools/backup"], db=self.db, settings={}, out=io.StringIO(),
                 err=io.StringIO(), notify_window=lambda: None)
        self.db.set_failure_rules(self.sid, ["^ok$"], False)
        cli.main(["run", "Tools/backup"], db=self.db, settings={}, out=io.StringIO(),
                 err=io.StringIO(), notify_window=lambda: None)
        code, out, _ = self.ryos("history", "Tools/backup")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertIn("Failed", lines[1])
        self.assertEqual(lines[2], '    ↳ matched "^ok$" on line 1: ok')
        self.assertIn("OK", lines[3])
        self.assertEqual(len(lines), 4)
        rows = json.loads(self.ryos("history", "--json")[1])
        self.assertEqual([r["failed_by"] for r in rows],
                         [{"rule": "^ok$", "common": False, "line": "ok", "line_no": 1},
                          None])

    def test_history_prints_on_a_windows_console(self):
        # A console in cp1252 has no "✓": the mark is replaced, not a crash.
        cli.main(["run", "Tools/backup"], db=self.db, settings={}, out=io.StringIO(),
                 err=io.StringIO(), notify_window=lambda: None)
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="cp1252")
        code = cli.main(["history"], db=self.db, settings={}, out=out, err=io.StringIO(),
                        rebuild_window=lambda: None, ask=lambda q: None)
        out.flush()
        self.assertEqual(code, 0)
        self.assertIn(b"backup", raw.getvalue())


class TestVersion(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        self.local = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.local, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.local)})
        env.start()
        self.addCleanup(env.stop)

    def run_version(self, *argv, fetch=None):
        out = io.StringIO()
        code = cli.main(["version", *argv], db=None, settings={}, out=out,
                        err=io.StringIO(), fetch_release=fetch)
        return code, out.getvalue()

    def test_says_which_download(self):
        from ryos import buildinfo
        code, out = self.run_version()
        self.assertEqual(code, 0)
        self.assertIn(f"RYOS {__version__} ({buildinfo.describe_build()})", out)

    def test_names_the_build_commit(self):
        import types
        from unittest import mock
        fake = types.SimpleNamespace(VARIANT="windows", COMMIT="1a2b3c4")
        want = f"RYOS {__version__} (Windows build, 1a2b3c4)"
        with mock.patch.dict(sys.modules, {"ryos._build_info": fake}):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["--version"], db=None, settings={},
                                          err=io.StringIO()), 0)
            self.assertEqual(out.getvalue().strip(), want)
            code, text = self.run_version()
            self.assertEqual(code, 0)
            self.assertEqual(text.splitlines()[0], want)
        with mock.patch.dict(sys.modules, {"ryos._build_info": None}):
            code, text = self.run_version()
            self.assertEqual(text.splitlines()[0], f"RYOS {__version__} (from source)")

    def test_says_where_the_logs_are(self):
        from ryos import settings
        code, out = self.run_version()
        self.assertEqual(code, 0)
        self.assertIn(str(settings.LOG_DIR), out)
        self.assertIn("ryos-cli.log", out)

    def test_dash_dash_version_stays_one_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--version"], db=None, settings={},
                            err=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(len(out.getvalue().strip().splitlines()), 1)

    def test_check(self):
        from ryos import buildinfo
        code, out = self.run_version("--check", fetch=lambda: ("v99.0.0", "https://x/r"))
        self.assertEqual(code, 0)
        self.assertIn(f"Download {buildinfo.download_name()} from https://x/r", out)
        code, out = self.run_version("--check", fetch=lambda: (f"v{__version__}", "u"))
        self.assertIn("Up to date", out)
        code, out = self.run_version("--check", fetch=lambda: None)
        self.assertEqual(code, cli.EXIT_FAILED)
        self.assertIn("Could not reach GitHub", out)

    def test_check_says_whether_it_is_downloaded(self):
        import hashlib
        import types
        from unittest import mock
        from ryos import settings
        fetch = lambda: ("v99.0.0", "https://x/r")  # noqa: E731
        from ed25519_signer import TEST_PUBLIC, TEST_SEED, sig_file
        build = types.SimpleNamespace(VARIANT="windows", RELEASE_KEY=TEST_PUBLIC.hex())
        with mock.patch.dict(sys.modules, {"ryos._build_info": build}):
            code, out = self.run_version("--check", fetch=fetch)
            self.assertEqual(code, 0)
            self.assertIn("Download RYOS-windows.zip from https://x/r", out)
            self.assertIn("Not downloaded yet.", out)
            folder = settings.updates_dir("v99.0.0")
            folder.mkdir(parents=True)
            body = b"the new RYOS"
            (folder / "RYOS-windows.zip").write_bytes(body)
            sums = f"{hashlib.sha256(body).hexdigest()}  RYOS-windows.zip\n".encode()
            (folder / "SHA256SUMS.txt").write_bytes(sums)
            (folder / "SHA256SUMS.txt.sig").write_bytes(sig_file(TEST_SEED, "99.0.0", sums))
            code, out = self.run_version("--check", fetch=fetch)
        self.assertEqual(code, 0)
        self.assertIn("RYOS-windows.zip is downloaded and checked", out)
        self.assertIn(str(folder / "RYOS-windows.zip"), out)
        self.assertNotIn("Not downloaded yet", out)

    def test_check_from_source_keeps_todays_notice(self):
        from unittest import mock
        with mock.patch.dict(sys.modules, {"ryos._build_info": None}):
            code, out = self.run_version(
                "--check", fetch=lambda: ("v99.0.0", "https://x/r"))
        self.assertEqual(code, 0)
        self.assertIn("RYOS 99.0.0 is out (you have", out)
        self.assertIn("Download RYOS-portable.zip from https://x/r", out)
        self.assertNotIn("Not downloaded yet", out)
        self.assertNotIn("downloaded and checked", out)
        self.assertFalse((self.local / "RYOS").exists())


class TestVerify(unittest.TestCase):
    def setUp(self):
        import hashlib
        import types
        from ed25519_signer import TEST_PUBLIC, TEST_SEED, sig_file
        self.seed, self.sig_file = TEST_SEED, sig_file
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.zip = self.tmp / "RYOS-windows.zip"
        self.zip.write_bytes(b"the new RYOS")
        self.sums = (hashlib.sha256(b"the new RYOS").hexdigest().encode()
                     + b"  RYOS-windows.zip\n")
        self.sign("99.0.0")
        self.build = types.SimpleNamespace(VARIANT="windows", RELEASE_KEY=TEST_PUBLIC.hex())

    def sign(self, version, seed=None, sums=None):
        sums = self.sums if sums is None else sums
        (self.tmp / "SHA256SUMS.txt").write_bytes(sums)
        (self.tmp / "SHA256SUMS.txt.sig").write_bytes(
            self.sig_file(seed or self.seed, version, sums))

    def verify(self, path=None, build="default"):
        from unittest import mock
        out, err = io.StringIO(), io.StringIO()
        build = self.build if build == "default" else build
        with mock.patch.dict(sys.modules, {"ryos._build_info": build}):
            code = cli.main(["verify", str(path or self.zip)], db=None, settings=None,
                            out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def refused(self, *words, **kw):
        code, out, err = self.verify(**kw)
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("ryos: "), err)
        for said in words:
            self.assertIn(said, err)
        return err

    def test_verify_is_a_command(self):
        self.assertIn("verify", cli.COMMANDS)
        self.assertTrue(cli.is_cli(["verify", "x.zip"]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--help"], db=None, settings={}), 0)
        self.assertIn("verify", out.getvalue())

    def test_a_good_zip_exits_0_naming_its_version(self):
        code, out, err = self.verify()
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "RYOS-windows.zip is RYOS 99.0.0: signed with this "
                                      "RYOS's release key and matching SHA256SUMS.txt.")
        self.assertEqual(err, "")

    def test_a_tampered_zip_is_refused_with_125(self):
        self.zip.write_bytes(b"the new RYOS, changed")
        self.refused("does not match its line in SHA256SUMS.txt")

    def test_a_tampered_sums_is_refused_with_125(self):
        (self.tmp / "SHA256SUMS.txt").write_bytes(self.sums + b"0" * 64 + b"  x.zip\n")
        self.refused("has been changed")

    def test_a_missing_signature_is_refused_with_125(self):
        (self.tmp / "SHA256SUMS.txt.sig").unlink()
        self.refused("there is no SHA256SUMS.txt.sig")

    def test_a_wrong_key_is_refused_with_125(self):
        from ed25519_signer import OTHER_SEED
        self.sign("99.0.0", seed=OTHER_SEED)
        self.refused("different key")

    def test_a_signed_older_version_is_refused_with_125(self):
        self.sign("1.0.0")
        self.refused("RYOS 1.0.0, older than this RYOS")

    def test_without_a_release_key_it_says_so(self):
        import types
        self.refused("carries no release key", build=None)
        self.refused("carries no release key", build=types.SimpleNamespace(VARIANT="windows"))

    def test_a_missing_zip_is_refused(self):
        self.refused("There is no file at", path=self.tmp / "nothing.zip")
        (self.tmp / "SHA256SUMS.txt").unlink()
        self.refused("There is no SHA256SUMS.txt beside RYOS-windows.zip")

    def test_needs_no_database_or_settings(self):
        from unittest import mock

        from ryos import logger, settings

        def boom(*_a, **_k):
            raise AssertionError("verify must not need this")
        with mock.patch.object(cli, "ScriptDB", boom), \
                mock.patch.object(settings, "_load_settings", boom), \
                mock.patch.object(logger, "setup_logging", boom):
            code, _out, err = self.verify()
        self.assertEqual(code, 0, err)


class TestApplyUpdate(unittest.TestCase):
    OLD = {"RYOS.exe": b"old window", "ryos-cli.exe": b"old cli", "lib/a.pyc": b"old"}
    NEW = {"RYOS.exe": b"new window", "ryos-cli.exe": b"new cli!", "lib/a.pyc": b"new a"}

    def setUp(self):
        import types
        from unittest import mock

        from ed25519_signer import TEST_PUBLIC

        from ryos import logger
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(os.chdir, os.getcwd())
        for patch in (mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp / "local")}),
                      mock.patch.object(logger, "setup_logging", lambda *a, **k: None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.install = self.tmp / "apps" / "RYOS"
        self.write(self.install, self.OLD)
        self.build = types.SimpleNamespace(VARIANT="windows", RELEASE_KEY=TEST_PUBLIC.hex())
        self.spawned: list = []
        self.waited: list = []

    @staticmethod
    def write(folder, files):
        for name, body in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(body)

    def read(self):
        return {p.relative_to(self.install).as_posix(): p.read_bytes()
                for p in self.install.rglob("*") if p.is_file()}

    def stage(self, tag="v99.0.0"):
        import hashlib
        import zipfile

        from ed25519_signer import TEST_SEED, sig_file

        from ryos import settings
        folder = settings.updates_dir(tag)
        folder.mkdir(parents=True)
        zip_path = folder / "RYOS-windows.zip"
        with zipfile.ZipFile(zip_path, "w") as z:
            for name, body in self.NEW.items():
                z.writestr(name, body)
        sums = f"{hashlib.sha256(zip_path.read_bytes()).hexdigest()}  RYOS-windows.zip\n"
        (folder / "SHA256SUMS.txt").write_bytes(sums.encode())
        (folder / "SHA256SUMS.txt.sig").write_bytes(
            sig_file(TEST_SEED, tag.lstrip("v"), sums.encode()))

    def apply(self, *argv, build="default", install=None, **over):
        from unittest import mock

        from ryos import swap

        def wait(pid, timeout):
            self.waited.append(pid)
            return True

        def spawn(argv, cwd):
            self.spawned.append(list(argv))
        effects = swap.Effects(**{"wait_for_exit": wait, "spawn": spawn,
                                  "sleep": lambda s: None, **over})
        out, err = io.StringIO(), io.StringIO()
        build = self.build if build == "default" else build
        with mock.patch.dict(sys.modules, {"ryos._build_info": build}):
            code = cli.main(["apply-update", "--install", str(install or self.install), *argv],
                            db=None, settings=None, out=out, err=err,
                            swap_effects=effects)
        return code, out.getvalue(), err.getvalue()

    def test_is_a_hidden_cli_command(self):
        self.assertTrue(cli.is_cli(["apply-update", "--recover"]))
        self.assertNotIn("apply-update", cli.COMMANDS)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--help"], db=None, settings={}), 0)
        self.assertNotIn("apply-update", out.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["frobnicate"], db=None, settings={}), cli.EXIT_USAGE)
        self.assertNotIn("apply-update", err.getvalue())

    def test_refused_from_source(self):
        code, _out, err = self.apply("--version", "v99.0.0", build=None)
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("from source", err)
        self.assertEqual(self.read(), self.OLD)

    def test_refused_when_the_tag_is_not_downloaded(self):
        code, _out, err = self.apply("--version", "v99.0.0")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("not downloaded and checked", err)
        self.assertEqual(self.read(), self.OLD)

    def test_refused_when_the_helper_runs_inside_the_install(self):
        from unittest import mock
        self.stage()
        with mock.patch.object(cli, "_helper_dir", lambda: self.install / "lib"):
            code, _out, err = self.apply("--version", "v99.0.0")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("inside", err)
        self.assertEqual(self.read(), self.OLD)

    def test_applies_a_downloaded_update_and_rolls_back(self):
        self.stage()
        code, out, err = self.apply("--version", "v99.0.0", "--from-version", "1.0.0",
                                    "--wait-pid", "4242", "--restart")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertIn("now v99.0.0", out)
        self.assertEqual(self.read(), self.NEW)
        self.assertEqual(self.waited, [4242])
        self.assertEqual(self.spawned, [[str(self.install / "RYOS.exe")]])
        code, out, err = self.apply("--rollback", "--from-version", "99.0.0")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertEqual(self.read(), self.OLD)
        code, out, _err = self.apply("--recover")
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn("no unfinished update", out)

    def test_a_release_candidate_applies_like_a_release(self):
        self.stage("v99.0.0-rc2")
        code, out, err = self.apply("--version", "v99.0.0-rc2",
                                    "--from-version", "99.0.0-rc1")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertIn("now v99.0.0-rc2", out)
        self.assertEqual(self.read(), self.NEW)
        code, _out, err = self.apply("--rollback", "--from-version", "99.0.0-rc2")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertEqual(self.read(), self.OLD)

    def test_an_older_candidate_never_replaces_a_release(self):
        self.stage("v99.0.0-rc3")
        code, _out, _err = self.apply("--version", "v99.0.0-rc3",
                                      "--from-version", "99.0.0")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertEqual(self.read(), self.OLD)

    def test_a_failed_swap_exits_1_and_nothing_to_roll_back_125(self):
        code, _out, err = self.apply("--rollback")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("no earlier build", err)
        self.stage()

        def extract(*_a):
            raise OSError(5, "Access is denied")
        code, _out, err = self.apply("--version", "v99.0.0", extract=extract)
        self.assertEqual(code, cli.EXIT_FAILED)
        self.assertIn("antivirus", err)
        self.assertEqual(self.read(), self.OLD)

    def test_an_update_already_installed_is_refused(self):
        self.stage()
        code, _out, err = self.apply("--version", "v99.0.0", "--from-version", "99.0.0")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("already installed", err)
        self.assertEqual(self.read(), self.OLD)

    def test_recover_uses_that_installs_journal(self):
        from ryos import swap
        self.stage()
        other = self.tmp / "other" / "RYOS"
        self.write(other, self.OLD)
        renames: list = []

        class Crash(BaseException):
            pass

        def rename(src, dst):
            renames.append(src)
            if len(renames) == 3:
                raise Crash()
            swap._rename(src, dst)
        from ryos import updates
        with self.assertRaises(Crash):
            swap.apply_update(self.install, updates.downloaded("v99.0.0", key=bytes.fromhex(
                self.build.RELEASE_KEY), which="windows"), version="v99.0.0",
                which="windows", effects=swap.Effects(rename=rename))
        self.assertFalse(self.install.exists())
        code, out, _err = self.apply("--recover", install=other)
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn("no unfinished update", out)
        self.assertFalse(self.install.exists())
        code, _out, err = self.apply("--recover")
        self.assertEqual(code, cli.EXIT_FAILED)
        self.assertIn("undone", err)
        self.assertEqual(self.read(), self.OLD)

    def test_a_refusal_with_restart_starts_ryos_again(self):
        code, _out, err = self.apply("--version", "v99.0.0", "--wait-pid", "5", "--restart")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("not downloaded and checked", err)
        self.assertEqual(self.waited, [5])
        self.assertEqual(self.spawned, [[str(self.install / "RYOS.exe")]])
        self.spawned.clear()
        code, _out, _err = self.apply("--rollback", "--restart")
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertEqual(self.spawned, [[str(self.install / "RYOS.exe")]])

    def test_a_refusal_before_waiting_waits_then_starts_ryos_again(self):
        from ryos import swap
        self.NEW = {"ryos-cli.exe": b"new cli only", "lib/a.pyc": b"new a"}
        self.stage()
        waits: list = []

        def wait(pid, timeout):
            waits.append((pid, timeout))
            return True
        code, _out, err = self.apply("--version", "v99.0.0", "--wait-pid", "5", "--restart",
                                     wait_for_exit=wait)
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("RYOS.exe", err)
        self.assertEqual(waits, [(5, swap.WAIT_SECONDS)])
        self.assertEqual(self.spawned, [[str(self.install / "RYOS.exe")]])
        self.assertEqual(self.read(), self.OLD)

    def test_ryos_that_did_not_exit_is_not_started_again(self):
        self.stage()
        code, _out, err = self.apply("--version", "v99.0.0", "--wait-pid", "5", "--restart",
                                     wait_for_exit=lambda pid, t: False)
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn("did not exit", err)
        self.assertEqual(self.spawned, [])

    def test_a_swap_in_progress_starts_nothing(self):
        from ryos import swap
        self.stage()
        jdir = swap.journal_dir_for(self.install)
        jdir.mkdir(parents=True, exist_ok=True)
        release = swap._hold_lock(jdir / swap.LOCK_NAME)
        try:
            code, _out, err = self.apply("--version", "v99.0.0", "--restart")
        finally:
            release()
        self.assertEqual(code, cli.EXIT_REFUSED)
        self.assertIn(swap.IN_PROGRESS, err)
        self.assertEqual(self.spawned, [])

    def test_the_result_is_logged(self):
        self.stage()
        with self.assertLogs("ryos.cli", level="INFO") as logs:
            code, _out, err = self.apply("--version", "v99.0.0", "--from-version", "1.0.0")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertTrue(any("now v99.0.0" in line for line in logs.output), logs.output)

    def test_a_bad_command_line_exits_2(self):
        for argv in ([], ["--version", "v1", "--rollback"], ["--wait-pid", "x", "--recover"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = cli.main(["apply-update", *argv], db=None, settings=None)
            self.assertEqual(code, cli.EXIT_USAGE, argv)
            self.assertIn("ryos apply-update", err.getvalue())


class TestUpdate(unittest.TestCase):
    OLD = {"RYOS.exe": b"old window", "ryos-cli.exe": b"old cli", "lib/a.pyc": b"old"}
    NEW = {"RYOS.exe": b"new window", "ryos-cli.exe": b"new cli!", "lib/a.pyc": b"new a"}

    def setUp(self):
        import zipfile
        from unittest import mock

        from ryos import logger, settings, swap, updates
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(os.chdir, os.getcwd())
        self.db_path = self.tmp / "data" / "scripts.db"
        for patch in (mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp / "local")}),
                      mock.patch.object(logger, "setup_logging", lambda *a, **k: None),
                      mock.patch.object(settings, "DB_PATH", self.db_path)):
            patch.start()
            self.addCleanup(patch.stop)
        self.install = self.tmp / "apps" / "RYOS"
        TestApplyUpdate.write(self.install, self.OLD)
        self.zip = self.tmp / "RYOS-windows.zip"
        with zipfile.ZipFile(self.zip, "w") as z:
            for name, body in self.NEW.items():
                z.writestr(name, body)
        self.release = updates.Release("v99.0.0", "https://x/r", False, {})
        self.spawned: list = []
        self.downloads: list = []
        self.asked: list = []
        self.blockers: list = []
        self.problem = None
        self.swap = swap

    def updater(self, **over):
        from ryos import selfupdate
        base = dict(install=self.install, which="windows",
                    running_from=lambda _f: list(self.blockers),
                    write_problem=lambda _i: self.problem,
                    staged=lambda tag: self.zip if tag == "v99.0.0" else None,
                    spawn=lambda argv, cwd: self.spawned.append(list(argv)),
                    effects=self.swap.Effects(wait_for_exit=lambda p, t: True,
                                              spawn=lambda a, c: None,
                                              sleep=lambda s: None),
                    pid=4242)
        base.update(over)
        return selfupdate.Updater(**base)

    def update(self, *argv, updater="default", fetch="default", download=None, answer=None,
               settings=None):
        from ryos import updates
        out, err = io.StringIO(), io.StringIO()

        def ask(question):
            self.asked.append(question)
            return answer

        def fake_download(release):
            self.downloads.append(release.tag)
            return updates.Outcome(True, "ok", self.zip)
        code = cli.main(["update", *argv], db=None, settings=settings, out=out, err=err,
                        ask=ask, updater=self.updater() if updater == "default" else updater,
                        fetch_update=(lambda: self.release) if fetch == "default" else fetch,
                        download_update=download or fake_download)
        return code, out.getvalue(), err.getvalue()

    def refused(self, *words, argv=(), **kw):
        code, out, err = self.update(*argv, **kw)
        self.assertEqual(code, cli.EXIT_REFUSED, err)
        for said in words:
            self.assertIn(said, err)
        self.assertEqual(self.spawned, [])
        return err

    def updated_once(self, from_compatible=1):
        result = self.swap.apply_update(self.install, self.zip, version="v99.0.0",
                                        from_version="1.0.0", which="windows",
                                        effects=self.updater().effects,
                                        from_compatible=from_compatible)
        self.assertEqual(result.code, self.swap.DONE, result.message)

    def test_is_listed(self):
        self.assertIn("update", cli.COMMANDS)
        self.assertTrue(cli.is_cli(["update", "--rollback"]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--help"], db=None, settings={}), 0)
        self.assertIn("update", out.getvalue())

    def test_from_source(self):
        from ryos import selfupdate
        self.refused("from source does not update itself", updater=selfupdate.Updater())
        self.assertEqual(self.downloads, [])

    def test_a_terminal_inside_the_install(self):
        os.chdir(self.install / "lib")
        try:
            self.refused("cd out of it", argv=("--yes",))
        finally:
            os.chdir(ROOT)

    def test_the_window_open(self):
        self.blockers.append(self.swap_process(77, "RYOS.exe"))
        self.refused("RYOS is open (process 77)", "Restart to update", argv=("--yes",))
        self.assertEqual(self.downloads, [])

    @staticmethod
    def swap_process(pid, name):
        from ryos.selfupdate import Process
        return Process(pid, name)

    def test_a_ryos_cli_still_running(self):
        self.blockers.append(self.swap_process(31337, "ryos-cli.exe"))
        self.refused("process 31337", "Let it finish or close it", argv=("--yes",))
        self.blockers[:] = [self.swap_process(4242, "ryos-cli.exe")]
        code, _out, err = self.update("--yes")
        self.assertEqual(code, cli.EXIT_OK, err)

    def test_not_writable(self):
        from ryos.notifications import _RELEASES_PAGE
        self.problem = f"RYOS cannot write in {self.install.parent} (Access is denied)."
        self.refused("Access is denied", _RELEASES_PAGE, argv=("--yes",))
        self.assertEqual(self.downloads, [])
        self.assertFalse((self.tmp / "local").exists())

    def test_up_to_date(self):
        from ryos import updates
        code, out, _err = self.update(
            "--yes", fetch=lambda: updates.Release(f"v{__version__}", "u", False, {}))
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn("Up to date", out)
        self.assertEqual((self.downloads, self.spawned), ([], []))

    def test_the_default_fetch_follows_the_option(self):
        from unittest import mock

        from ryos import updates
        for settings, want in (({"offer_release_candidates": True}, True), ({}, False)):
            asked: list = []

            def recorder(prereleases=False, **_kw):
                asked.append(prereleases)
                return None
            with self.subTest(settings=settings), \
                    mock.patch.object(updates, "fetch_release", recorder):
                code, _out, _err = self.update("--yes", fetch=None, settings=settings)
            self.assertEqual(code, cli.EXIT_FAILED)
            self.assertEqual(asked, [want])

    def test_unreachable(self):
        code, _out, err = self.update("--yes", fetch=lambda: None)
        self.assertEqual(code, cli.EXIT_FAILED)
        self.assertIn("Could not reach GitHub", err)
        self.assertEqual(self.spawned, [])

    def test_a_download_that_fails(self):
        from ryos import updates
        code, _out, err = self.update(
            "--yes", download=lambda r: updates.Outcome(False, "cut off"))
        self.assertEqual(code, cli.EXIT_FAILED)
        self.assertIn("cut off", err)
        self.refused("carries no release key", argv=("--yes",),
                     download=lambda r: updates.Outcome(False, updates.NO_KEY))

    def test_needs_a_terminal_or_yes_then_starts_the_helper(self):
        self.refused("needs you at a terminal")
        self.assertEqual(self.asked, [f"Update RYOS in {self.install} from {__version__} "
                                      "to 99.0.0?"])
        self.refused("Left as it was", answer=False)
        code, out, err = self.update("--yes")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertEqual(len(self.spawned), 1)
        argv = self.spawned[0]
        self.assertEqual(argv[1:], ["apply-update", "--install", str(self.install),
                                    "--version", "v99.0.0", "--from-version", __version__,
                                    "--from-compatible", "1", "--wait-pid", "4242"])
        self.assertNotIn("--restart", argv)
        self.assertTrue(Path(argv[0]).is_file())
        self.assertIn("becomes 99.0.0 once this command ends", out)
        self.assertIn("ryos-cli.log", out)

    def test_rollback_with_nothing(self):
        self.refused("no earlier build", argv=("--rollback", "--yes"))

    def test_rollback(self):
        self.updated_once()
        code, out, err = self.update("--rollback", "--yes")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertEqual(self.downloads, [])
        argv = self.spawned[0]
        self.assertIn("--rollback", argv)
        self.assertNotIn("--restart", argv)
        self.assertEqual(argv[argv.index("--wait-pid") + 1], "4242")
        self.assertIn("goes back to 1.0.0", out)
        self.assertNotIn("warning", err)

    def test_rollback_across_a_raised_compatible_from_warns(self):
        import sqlite3
        self.updated_once(from_compatible=1)
        self.db_path.parent.mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO meta VALUES ('compatible_from', '2')")
            conn.commit()
        self.refused("needs you at a terminal", argv=("--rollback",))
        self.assertIn("layout 2", self.asked[0])
        code, _out, err = self.update("--rollback", "--yes")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertIn("warning", err)
        self.assertIn("layout 2", err)
        self.assertEqual(len(self.spawned), 1)

    def test_rollback_with_unreadable_data_warns(self):
        self.updated_once()
        self.db_path.parent.mkdir(parents=True)
        self.db_path.write_bytes(b"this is not a database, " * 100)
        self.refused("needs you at a terminal", argv=("--rollback",))
        self.assertIn("could not read your data", self.asked[0])
        code, _out, err = self.update("--rollback", "--yes")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertIn("could not read your data", err)

    def test_a_newer_database_does_not_block_it(self):
        import sqlite3
        from unittest import mock
        self.db_path.parent.mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO meta VALUES ('compatible_from', '99')")
            conn.commit()

        def boom(*_a, **_k):
            raise AssertionError("update must not open the database")
        with mock.patch.object(cli, "ScriptDB", boom):
            code, _out, err = self.update("--yes")
        self.assertEqual(code, cli.EXIT_OK, err)


class TestRemovedCommands(unittest.TestCase):
    def test_refused_with_a_reason_on_stderr_and_nothing_opened(self):
        from unittest import mock

        def boom(*_a, **_k):
            raise AssertionError("a removed command must not open the database")
        for argv, word in ((["mcp"], "MCP was removed"),
                           (["mcp", "--help"], "MCP was removed"),
                           (["expose", "x", "on"], "`expose` was removed")):
            with self.subTest(argv=argv):
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(cli, "ScriptDB", boom), \
                        mock.patch("ryos.logger.setup_logging", boom), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli.main(argv)
                self.assertEqual((code, out.getvalue()), (cli.EXIT_REFUSED, ""))
                self.assertIn(word, err.getvalue())
                self.assertTrue(err.getvalue().startswith("ryos: "))
                self.assertTrue(cli.is_cli(argv))

    def test_add_no_longer_takes_expose(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["add", "x.py", "--expose"]), cli.EXIT_USAGE)
        self.assertIn("--expose", err.getvalue())


class TestCtrlC(unittest.TestCase):
    """A real interrupt sent to a real `ryos run`: it stops the run, exits 130."""

    def test_an_interrupt_stops_the_run_and_exits_130(self):
        import signal
        import time
        data = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        env = {**os.environ, "APPDATA": str(data), "LOCALAPPDATA": str(data / "local"),
               "RYOS_NO_REGISTRY": "1", "RYOS_NO_TOASTS": "1"}
        beat = data / "beat.txt"
        started = data / "started.txt"
        script = data / "forever.py"
        script.write_text(
            "import pathlib, time\n"
            f"pathlib.Path({str(started)!r}).write_text('go')\n"
            "while True:\n"
            f"    pathlib.Path({str(beat)!r}).write_text(str(time.time()))\n"
            "    time.sleep(0.05)\n", encoding="utf-8")
        added = subprocess.run(
            [sys.executable, "-m", "ryos", "add", str(script), "--name", "forever",
             "--yes"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(added.returncode, 0, added.stdout + added.stderr)
        runner = (
            "import signal, sys\n"
            "if hasattr(signal, 'SIGBREAK'):\n"
            "    signal.signal(signal.SIGBREAK, signal.default_int_handler)\n"
            "import ryos.__main__ as m\n"
            "sys.argv = ['ryos', 'run', 'forever']\n"
            "sys.exit(m.main())\n"
        )
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen([sys.executable, "-c", runner], cwd=ROOT, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                creationflags=flags)
        self.addCleanup(proc.kill)
        end = time.time() + 60
        while not started.exists() and time.time() < end and proc.poll() is None:
            time.sleep(0.05)
        self.assertTrue(started.exists(), "the script never started")
        time.sleep(0.3)
        proc.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGINT))
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 130, out + err)
        self.assertIn("stopping", err)
        last = beat.read_text()
        time.sleep(0.5)
        self.assertEqual(beat.read_text(), last, "the script was still running")


class TestKeptOutput(unittest.TestCase):
    """A real `ryos run` in its own process: the output it leaves on disk."""

    def test_a_run_leaves_a_file_and_history_json_names_it(self):
        data = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        env = {**os.environ, "APPDATA": str(data), "LOCALAPPDATA": str(data / "local"),
               "RYOS_NO_REGISTRY": "1", "RYOS_NO_TOASTS": "1", "PYTHONIOENCODING": "utf-8"}
        script = data / "hello.py"
        script.write_text("print('kept on disk')\n", encoding="utf-8")

        def ryos(*argv):
            done = subprocess.run([sys.executable, "-m", "ryos", *argv], cwd=ROOT, env=env,
                                  capture_output=True, text=True, encoding="utf-8",
                                  timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return done.stdout

        ryos("add", str(script), "--name", "hello", "--yes")
        ryos("run", "hello")
        files = list((data / "RYOS" / "runs").iterdir())
        self.assertEqual(len(files), 1, files)
        self.assertTrue(files[0].read_text(encoding="utf-8").startswith("kept on disk\n"))

        ScriptDB(data / "RYOS" / "scripts.db").record_run(
            "script", name="unsaved", started_at="2020-01-01T00:00:00", status="ok")
        rows = json.loads(ryos("history", "--json"))
        self.assertEqual([(r["name"], r["output_file"]) for r in rows],
                         [("hello", str(files[0])), ("unsaved", None)])
        files[0].unlink()
        rows = json.loads(ryos("history", "--json"))
        self.assertEqual([r["output_file"] for r in rows], [None, None])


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


class TestSecrets(unittest.TestCase):
    VALUE = "hunter2-long-value"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.db = ScriptDB(self.data / "scripts.db", self.data / "runs")
        self.db.create_group("A")
        self.side = self.tmp / "side.txt"
        self.store = MemoryStore()

    def script(self):
        path = self.tmp / "deploy.py"
        path.write_text(
            "import os, pathlib, sys\n"
            "v = os.environ['TOKEN']\n"
            f"pathlib.Path({str(self.side)!r}).write_text(v)\n"
            "print('::ryos set OUT=' + v)\n"
            "print('FAILED with', v)\n"
            "sys.stdout.write('last ' + v)\n", encoding="utf-8")
        sid = self.db.add("deploy", str(path), "--go", sys.executable, "A")
        self.db.set_failure_rules(sid, [], True)
        return sid

    def log_everything(self):
        root = logging.getLogger("ryos")
        saved = (list(root.handlers), root.level, root.propagate)

        def restore():
            for handler in root.handlers:
                if handler not in saved[0]:
                    handler.close()
            root.handlers[:] = saved[0]
            root.setLevel(saved[1])
            root.propagate = saved[2]
        self.addCleanup(restore)
        self.log = self.data / "ryos-cli.log"
        setup_logging(True, "DEBUG", path=self.log)

    def ryos(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), db=self.db, settings={"log_runs_output": True},
                        out=out, err=err, notify_window=lambda: None, secrets=self.store)
        return code, out.getvalue(), err.getvalue()

    def test_the_value_is_in_nothing_a_run_leaves(self):
        self.log_everything()
        sid = self.script()
        credentials.set_secret(self.db, self.store, sid, "TOKEN", self.VALUE)
        pid = self.db.create_pipeline("ship", "A")
        self.db.add_pipeline_step(pid, sid)
        said = []
        for argv in (("run", "deploy"), ("run", "deploy", "--json"), ("pipeline", "ship"),
                     ("pipeline", "ship", "--json"), ("history", "--json"), ("list", "--json")):
            with self.subTest(argv=argv):
                self.side.unlink(missing_ok=True)
                code, out, err = self.ryos(*argv)
                said.append(out + err)
                if argv[0] in ("run", "pipeline"):
                    self.assertEqual(code, cli.EXIT_FAILED)
                    self.assertEqual(self.side.read_text(), "hunter2-long-value")
                    self.assertIn("FAILED with ***", out)
                    self.assertIn("last ***", out)
        for handler in logging.getLogger("ryos").handlers:
            handler.flush()
        self.assertIn("[deploy] FAILED with ***", self.log.read_text(encoding="utf-8"))
        saved = [p.read_text(encoding="utf-8") for p in (self.data / "runs").iterdir()]
        self.assertEqual(len(saved), 4)
        for text in saved:
            self.assertIn("FAILED with ***", text)
        ids = [row[0] for row in self.db.list_runs()]
        self.assertIn("FAILED with ***",
                      [d["line"] for d in self.db.run_failures(ids).values()])

        self.assertNotIn("hunter2-long-value", "".join(said))
        files = [p for p in self.data.rglob("*") if p.is_file()]
        self.assertGreaterEqual(len(files), 6)
        for path in files:
            with self.subTest(file=path.name):
                self.assertNotIn(b"hunter2-long-value", path.read_bytes())

    def test_a_missing_secret_is_refused(self):
        sid = self.script()
        credentials.set_secret(self.db, self.store, sid, "TOKEN", self.VALUE)
        self.store.held.clear()
        code, out, err = self.ryos("run", "deploy")
        self.assertEqual((code, out), (cli.EXIT_REFUSED, ""))
        self.assertIn("Secret Missing: The secret TOKEN is not in Windows Credential "
                      "Manager. Set it again.", err)
        self.assertFalse(self.side.exists())
        self.assertEqual(self.db.list_runs(), [])

    def test_a_database_passed_in_gets_no_store(self):
        sid = self.script()
        self.db.set_script_secret(sid, "TOKEN", "key")
        self.store = None
        with unittest.mock.patch("ryos.credentials.real", side_effect=AssertionError):
            self.assertEqual(self.ryos("run", "deploy")[0], cli.EXIT_REFUSED)

    @unittest.skipUnless(sys.platform == "win32", "Credential Manager is Windows'")
    def test_a_real_run_reads_the_real_store_of_its_own_folder(self):
        folder = self.tmp / "RYOS"
        folder.mkdir()
        self.db = ScriptDB(folder / "scripts.db")
        self.db.create_group("A")
        store = credentials.real(folder)
        self.addCleanup(lambda: [store.delete(key) for key in store.keys()])
        credentials.set_secret(self.db, store, self.script(), "TOKEN", self.VALUE)
        env = {**os.environ, "APPDATA": str(self.tmp), "LOCALAPPDATA": str(self.tmp / "local"),
               "RYOS_NO_REGISTRY": "1", "RYOS_NO_TOASTS": "1", "PYTHONIOENCODING": "utf-8"}
        done = subprocess.run([sys.executable, "-m", "ryos", "run", "deploy"], cwd=ROOT,
                              env=env, capture_output=True, text=True, encoding="utf-8",
                              timeout=60)
        self.assertEqual(done.returncode, cli.EXIT_FAILED, done.stderr)
        self.assertEqual(self.side.read_text(), "hunter2-long-value")
        self.assertIn("FAILED with ***", done.stdout)
        self.assertNotIn("hunter2-long-value", done.stdout + done.stderr)


class TestSecretCommand(unittest.TestCase):
    VALUE = TestSecrets.VALUE
    script = TestSecrets.script
    log_everything = TestSecrets.log_everything

    def setUp(self):
        TestSecrets.setUp(self)
        self.log_everything()
        self.typed = None
        self.answers = []
        self.questions = []
        self.said = []
        self.sid = self.script()

    def ryos(self, *argv):
        out, err = io.StringIO(), io.StringIO()

        def ask(question):
            self.questions.append(question)
            answer = self.answers.pop(0) if self.answers else None
            if isinstance(answer, BaseException):
                raise answer
            return answer

        def ask_secret(question):
            self.questions.append(question)
            if isinstance(self.typed, BaseException):
                raise self.typed
            return self.typed
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv), db=self.db, settings={}, out=out, err=err,
                            notify_window=lambda: None, rebuild_window=lambda: None,
                            secrets=self.store, ask=ask, ask_secret=ask_secret)
        self.said.append(out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def nothing_holds(self, value):
        for handler in logging.getLogger("ryos").handlers:
            handler.flush()
        self.assertNotIn(value, "".join(self.said + self.questions))
        for path in self.data.rglob("*"):
            if path.is_file():
                self.assertNotIn(value.encode(), path.read_bytes(), path.name)

    def set_token(self, value=TestSecrets.VALUE):
        self.typed = value
        return self.ryos("secret", "set", "deploy", "TOKEN")

    def test_set_replace_list_and_remove(self):
        self.assertEqual(self.set_token(), (0, "Saved the secret TOKEN for A/deploy.\n", ""))
        self.assertEqual(self.questions, ["Value for TOKEN: "])
        ((_name, key),) = self.db.script_secrets(self.sid).items()
        self.assertEqual(self.store.held, {key: "hunter2-long-value"})
        self.assertEqual(self.set_token("second-long-value")[0], 0)
        self.assertEqual(self.store.held, {key: "second-long-value"})
        self.db.set_script_secret(self.sid, "OTHER_ONE", "gone")
        self.assertEqual(self.ryos("secret", "list", "deploy"),
                         (0, "OTHER_ONE  missing\nTOKEN      set\n", ""))
        _, out, _ = self.ryos("secret", "list", "deploy", "--json")
        self.assertEqual(json.loads(out), [{"name": "OTHER_ONE", "state": "missing"},
                                           {"name": "TOKEN", "state": "set"}])
        self.assertNotIn(key, "".join(self.said))
        self.assertEqual(
            self.ryos("secret", "remove", "deploy", "token", "--yes"),
            (0, "Removed the secret TOKEN from A/deploy. Its value is deleted.\n", ""))
        self.assertEqual(self.store.held, {})
        self.assertEqual(list(self.db.script_secrets(self.sid)), ["OTHER_ONE"])
        self.nothing_holds("hunter2-long-value")
        self.nothing_holds("second-long-value")

    def test_a_script_with_none(self):
        self.assertEqual(self.ryos("secret", "list", "deploy")[1], "A/deploy has no secrets.\n")
        code, _, err = self.ryos("secret", "remove", "deploy", "TOKEN", "--yes")
        self.assertEqual(code, 125)
        self.assertIn("has no secret of that name (it has: none)", err)

    def test_a_shared_one_is_named_first_and_stays_on_removal(self):
        self.set_token()
        self.db.create_group("B")
        twin = self.db.add("twin", "/t.py", "", "", "B")
        self.db.set_script_secret(twin, "TOKEN", self.db.script_secrets(self.sid)["TOKEN"])
        self.assertIn("Also used by 'twin'. It gets the new value too.\n", self.set_token()[1])
        self.assertEqual(self.ryos("secret", "remove", "deploy", "TOKEN")[0], 125)
        self.answers = [False]
        self.assertIn("Left as it was", self.ryos("secret", "remove", "deploy", "TOKEN")[2])
        self.assertEqual(list(self.db.script_secrets(self.sid)), ["TOKEN"])
        self.answers = [True]
        code, out, _ = self.ryos("secret", "remove", "deploy", "TOKEN")
        self.assertEqual((code, self.questions[-1]),
                         (0, "Remove the secret TOKEN from A/deploy? Its value stays, "
                             "because 'twin' uses it."))
        self.assertIn("Its value stays, because 'twin' uses it.", out)
        self.assertEqual(list(self.store.held.values()), ["hunter2-long-value"])

    def test_a_value_on_the_command_line_is_refused_without_repeating_it(self):
        self.typed = "never asked"
        for argv in (("set", "deploy", "TOKEN=hunter2-long-value"),
                     ("set", "deploy", "hunter2-long-value"),
                     ("set", "deploy", "TOKEN", "hunter2-long-value"),
                     ("set", "deploy", "TOKEN", "--value", "hunter2-long-value"),
                     ("set", "deploy", "TOKEN", "--value=hunter2-long-value"),
                     ("set", "deploy", "TOKEN", "-hunter2-long-value"),
                     ("TOKEN", "hunter2-long-value"), ("hunter2-long-value",),
                     ("remove", "deploy", "TOKEN", "--yes=hunter2-long-value")):
            with self.subTest(argv=argv):
                code, out, err = self.ryos("secret", *argv)
                self.assertEqual((code, out), (125, ""))
                self.assertNotIn("unter2", err)
                self.assertTrue(err.startswith("ryos: "))
        self.assertEqual((self.questions, self.store.held), ([], {}))
        self.assertEqual(self.db.script_secrets(self.sid), {})

    def test_help_still_shows(self):
        code, out, _ = self.ryos("secret", "set", "--help")
        self.assertEqual(code, 0)
        self.assertIn("SCRIPT NAME", out)

    def test_a_value_that_starts_like_help_is_refused_not_answered_with_help(self):
        for argv in (("set", "deploy", "TOKEN", "-hh"),
                     ("set", "deploy", "TOKEN", "-hunter2-long-value"),
                     ("set", "-hunter2-long-value", "TOKEN"),
                     ("-hunter2-long-value",),
                     ("remove", "deploy", "TOKEN", "--yes", "-hunter2-long-value"),
                     ("list", "deploy", "-hunter2-long-value")):
            with self.subTest(argv=argv):
                code, out, err = self.ryos("secret", *argv)
                self.assertEqual((code, out), (125, ""))
                self.assertTrue(err.startswith("ryos: "))
                self.assertNotIn("unter2", err)
        self.assertEqual((self.questions, self.store.held), ([], {}))

    def test_short_help_still_shows(self):
        for argv in (("-h",), ("set", "-h"), ("set", "deploy", "TOKEN", "-h")):
            with self.subTest(argv=argv):
                code, out, err = self.ryos("secret", *argv)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("usage: ryos secret", out)

    def test_refusals_and_ctrl_c_save_nothing(self):
        code, _, err = self.ryos("secret", "set", "deploy", "TOKEN")
        self.assertEqual(code, 125)
        self.assertIn("needs you at a terminal", err)
        self.typed = "abc"
        self.assertIn("too short", self.ryos("secret", "set", "deploy", "TOKEN")[2])
        self.assertEqual(self.ryos("secret", "set", "nobody", "TOKEN")[0], 125)
        self.assertEqual(self.ryos("secret", "set", "deploy", "PATH")[0], 125)
        self.typed = KeyboardInterrupt()
        code, out, err = self.ryos("secret", "set", "deploy", "TOKEN")
        self.assertEqual((code, out, err), (130, "", "\nryos: Left as it was.\n"))
        self.assertEqual((self.store.held, self.db.script_secrets(self.sid)), ({}, {}))

    def test_a_store_that_fails_is_said(self):
        self.typed = self.VALUE
        self.store = credentials.NoStore()
        code, _, err = self.ryos("secret", "set", "deploy", "TOKEN")
        self.assertEqual((code, err), (125, "ryos: Secrets need Windows Credential Manager.\n"))
        self.assertEqual(self.db.script_secrets(self.sid), {})
        self.store = MemoryStore()
        self.set_token()
        with unittest.mock.patch.object(
                self.store, "delete", side_effect=credentials.CredentialError("No.")):
            code, out, err = self.ryos("remove", "deploy", "--yes")
        self.assertEqual((code, out), (1, "Removed A/deploy.\n"))
        self.assertIn("The secret TOKEN could not be deleted", err)

    def test_remove_asks_about_the_secrets_nothing_else_uses(self):
        self.set_token()
        self.answers = [False]
        self.ryos("remove", "deploy")
        self.assertEqual(self.questions[1:], ["Remove A/deploy?"])
        self.answers = [True, False]
        code, out, _ = self.ryos("remove", "deploy")
        self.assertEqual(self.questions[-1],
                         "Also delete the secret TOKEN, which nothing else uses?")
        self.assertEqual((code, out), (0, "Removed A/deploy.\n"))
        self.assertEqual(list(self.store.held.values()), ["hunter2-long-value"])
        self.store.held.clear()
        for answers, extra in (([True, True], ()), ([], ("--yes",))):
            with self.subTest(extra=extra):
                self.sid = self.script()
                self.set_token()
                self.answers = answers
                self.assertEqual(self.ryos("remove", "deploy", *extra)[1],
                                 "Removed A/deploy. Deleted its secret TOKEN.\n")
                self.assertEqual(self.store.held, {})

    def test_ctrl_c_at_either_question_of_remove_changes_nothing(self):
        self.set_token()
        held = dict(self.store.held)
        for answers, question in (
                ([KeyboardInterrupt()], "Remove A/deploy?"),
                ([True, KeyboardInterrupt()],
                 "Also delete the secret TOKEN, which nothing else uses?")):
            with self.subTest(question=question):
                self.answers = answers
                self.assertEqual(self.ryos("remove", "deploy"),
                                 (130, "", "\nryos: Left as it was.\n"))
                self.assertEqual(self.questions[-1], question)
                self.assertIsNotNone(self.db.get(self.sid))
                self.assertEqual(list(self.db.script_secrets(self.sid)), ["TOKEN"])
                self.assertEqual(self.store.held, held)

    def test_remove_keeps_a_secret_another_script_uses(self):
        self.set_token()
        twin = self.db.add("twin", "/t.py", "", "", "A")
        self.db.set_script_secret(twin, "TOKEN", self.db.script_secrets(self.sid)["TOKEN"])
        self.assertEqual(self.ryos("remove", "deploy", "--yes")[1], "Removed A/deploy.\n")
        self.assertEqual(list(self.store.held.values()), ["hunter2-long-value"])


class TestHiddenPrompt(unittest.TestCase):
    def ask(self, *, tty=True, more=False, **getpass):
        stdin = unittest.mock.Mock()
        stdin.isatty.return_value = tty
        with unittest.mock.patch.object(sys, "stdin", stdin), \
                unittest.mock.patch("ryos.cli.getpass.getpass", **getpass) as asked, \
                unittest.mock.patch("ryos.cli._more_was_typed", return_value=more):
            self.asked = asked
            return cli._ask_hidden("Value: ")

    def test_no_terminal_is_never_asked(self):
        self.assertIsNone(self.ask(tty=False, return_value="a value"))
        self.asked.assert_not_called()

    def test_a_terminal_that_would_show_it_is_refused(self):
        import getpass
        import warnings

        def shows(_question):
            warnings.warn("echoed", getpass.GetPassWarning)
            return "a value"
        self.assertIsNone(self.ask(side_effect=shows))
        self.assertEqual(self.ask(return_value="a value"), "a value")

    def test_a_pasted_second_line_is_refused(self):
        with self.assertRaises(cli.manage.ManageError) as caught:
            self.ask(return_value="first line", more=True)
        self.assertIn("more than one line", str(caught.exception))
        self.assertNotIn("first line", str(caught.exception))

    @unittest.skipUnless(sys.platform == "win32", "msvcrt is Windows'")
    def test_what_is_left_is_thrown_away(self):
        import msvcrt
        left = list("rest\r")
        with unittest.mock.patch.object(msvcrt, "kbhit", lambda: bool(left)), \
                unittest.mock.patch.object(msvcrt, "getwch", lambda: left.pop(0)):
            self.assertTrue(cli._more_was_typed())
            self.assertEqual(left, [])
            self.assertFalse(cli._more_was_typed())


class TestTheRealEntryPoint(unittest.TestCase):
    def test_takes_no_lock_writes_no_startup_entry_and_imports_no_qt(self):
        data = Path(tempfile.mkdtemp())
        probe = (
            "import sys\n"
            "import ryos.__main__ as m\n"
            "def boom(*a, **k): raise AssertionError('not for the CLI')\n"
            "m.single_instance.acquire = boom\n"
            "m._sync_startup_command = boom\n"
            "sys.argv = ['ryos', 'list', '--json']\n"
            "code = m.main()\n"
            "print('QT' if 'PySide6' in sys.modules else 'NOQT', code)\n"
        )
        env = {**os.environ, "APPDATA": str(data), "LOCALAPPDATA": str(data / "local"),
               "RYOS_NO_REGISTRY": "1", "RYOS_NO_TOASTS": "1"}
        proc = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(json.loads(lines[0]), {"scripts": [], "pipelines": []})
        self.assertEqual(lines[-1], "NOQT 0")
        # Its own log: two processes must not both rotate the window's.
        logs = data / "RYOS" / "logs"
        self.assertTrue((logs / "ryos-cli.log").exists())
        self.assertFalse((logs / "ryos.log").exists())

    def test_apply_update_takes_no_lock_writes_no_startup_entry_and_imports_no_qt(self):
        data = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        probe = (
            "import sys\n"
            "import ryos.__main__ as m\n"
            "def boom(*a, **k): raise AssertionError('not for the CLI')\n"
            "m.single_instance.acquire = boom\n"
            "m._sync_startup_command = boom\n"
            f"sys.argv = ['ryos', 'apply-update', '--install', {str(data / 'RYOS')!r}, "
            "'--recover']\n"
            "code = m.main()\n"
            "print('QT' if 'PySide6' in sys.modules else 'NOQT', code)\n"
        )
        env = {**os.environ, "APPDATA": str(data), "LOCALAPPDATA": str(data / "local"),
               "RYOS_NO_REGISTRY": "1", "RYOS_NO_TOASTS": "1"}
        proc = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip().splitlines()[-1], f"NOQT {cli.EXIT_REFUSED}")
        self.assertIn("from source", proc.stderr)

    def test_update_takes_no_lock_writes_no_startup_entry_and_imports_no_qt(self):
        data = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        probe = (
            "import sys\n"
            "import ryos.__main__ as m\n"
            "def boom(*a, **k): raise AssertionError('not for the CLI')\n"
            "m.single_instance.acquire = boom\n"
            "m._sync_startup_command = boom\n"
            "sys.argv = ['ryos', 'update', '--yes']\n"
            "code = m.main()\n"
            "print('QT' if 'PySide6' in sys.modules else 'NOQT', code)\n"
        )
        env = {**os.environ, "APPDATA": str(data), "LOCALAPPDATA": str(data / "local"),
               "RYOS_NO_REGISTRY": "1", "RYOS_NO_TOASTS": "1"}
        proc = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip().splitlines()[-1], f"NOQT {cli.EXIT_REFUSED}")
        self.assertIn("from source does not update itself", proc.stderr)
        self.assertFalse((data / "RYOS" / "scripts.db").exists())


if __name__ == "__main__":
    unittest.main()
