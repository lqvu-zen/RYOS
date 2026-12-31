"""The headless runner: runs with no window, through the same JobHost.

These start real (tiny) Python scripts, as the window would. Each test has
its own throwaway database and folder.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sqlite3
import sys
import tempfile
import time
import unittest
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ryos import credentials  # noqa: E402
from ryos.db import (FAIL_CONTINUE, RUN_PIPELINE, RUN_SCRIPT, RUN_STEP,  # noqa: E402
                     SOURCE_AGENT,
                     SOURCE_CLI, SOURCE_SCHEDULE, TRIGGER_WITH, ScriptDB)
from ryos.headless import (MAX_LINES, PIPELINE, SCRIPT, TIMEOUT,  # noqa: E402
                           HeadlessError, HeadlessRunner, Run, Target, resolve)
from ryos.jobs import STOPPED  # noqa: E402
from ryos.liveruns import LiveRuns  # noqa: E402

#: How long a leftover process holds the pipe: far longer than _PROMPT, so a
#: pass cannot be the leftover ending on its own.
_LINGER = 20
#: How long a step may take to be reported done after its script exits.
_PROMPT = 8
_ERROR_LINE = "error: 1 received when making data"


def _leaves_a_process_running(pidfile, then_sleep=0):
    """A Python step that starts a process inheriting its stdout, then exits 1.

    Popen with stdout=None hands the child this process's stdout -- the RYOS
    pipe -- on Windows and Linux alike.
    """
    return (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep({_LINGER})'])\n"
        f"open({str(pidfile)!r}, 'a').write(str(p.pid) + '\\n')\n"
        f"print({_ERROR_LINE!r}, flush=True)\n"
        f"time.sleep({then_sleep})\n"
        "sys.exit(1)\n"
    )


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = ScriptDB(self.tmp / "t.db")
        for g in ("A", "B"):
            self.db.create_group(g)
        self.runner = HeadlessRunner(self.db, {"launcher_release_seconds": 0})
        self.addCleanup(self.runner.stop_all)

    def script(self, name: str, body: str, group: str = "A", params: str = "",
               detached: int = 0) -> int:
        path = self.tmp / f"{name.replace(' ', '_')}_{group}.py"
        path.write_text(body, encoding="utf-8")
        return self.db.add(name, str(path), params, sys.executable, group, 0, detached)

    def target(self, kind, item_id):
        return resolve(self.db, kind, f"#{item_id}")

    def seed_runs(self, sid, statuses_and_seconds):
        start = datetime(2026, 1, 1, 10, 0, 0)
        for status, secs in statuses_and_seconds:
            self.db.record_run(RUN_SCRIPT, name="x", script_id=sid, started_at=start,
                               finished_at=start + timedelta(seconds=secs),
                               status=status, exit_code=0)


class TestResolve(_Base):
    def setUp(self):
        super().setUp()
        self.a = self.script("build", "")
        self.b = self.script("build", "", group="B")
        self.only = self.script("lint", "")
        self.pipe = self.db.create_pipeline("ship", "A")

    def test_a_unique_name_group_name_or_id(self):
        self.assertEqual(resolve(self.db, SCRIPT, "lint").item_id, self.only)
        self.assertEqual(resolve(self.db, SCRIPT, "B/build").item_id, self.b)
        self.assertEqual(resolve(self.db, SCRIPT, f"#{self.a}").item_id, self.a)
        self.assertEqual(resolve(self.db, PIPELINE, "ship"),
                         Target(PIPELINE, self.pipe, "ship", "A"))

    def test_a_name_in_two_groups_is_refused_with_both(self):
        with self.assertRaises(HeadlessError) as cm:
            resolve(self.db, SCRIPT, "build")
        self.assertIn("'A/build'", str(cm.exception))
        self.assertIn("'B/build'", str(cm.exception))

    def test_not_found(self):
        for kind, ref in ((SCRIPT, "nope"), (SCRIPT, "#999"), (PIPELINE, "lint")):
            with self.subTest(ref), self.assertRaises(HeadlessError):
                resolve(self.db, kind, ref)


class TestRunningAScript(_Base):
    def test_output_and_a_pass(self):
        sid = self.script("hello", "print('one')\nprint('two')\n")
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual((run.status, run.exit_code), ("ok", 0))
        # What the window shows: the script's lines, then the exit footer.
        self.assertEqual(list(run.lines)[:2], ["one", "two"])
        self.assertIn("exit code 0", run.tail(1)[0])
        self.assertIsNotNone(run.finished_at)

    def test_a_run_carries_the_usual_duration_from_history(self):
        sid = self.script("hello", "print('x')\n")
        self.seed_runs(sid, [("ok", 10), ("ok", 20), ("ok", 60)])
        run = self.runner.start_script(self.target(SCRIPT, sid))
        self.assertEqual(run.usual_seconds, 20)
        self.runner.wait(run, 30)

    def test_no_usual_duration_without_three_successful_runs(self):
        sid = self.script("hello", "print('x')\n")
        self.seed_runs(sid, [("ok", 10), ("ok", 20), ("error", 5), ("error", 5),
                             ("error", 5)])
        run = self.runner.start_script(self.target(SCRIPT, sid))
        self.assertIsNone(run.usual_seconds)
        self.runner.wait(run, 30)

    def test_a_script_outside_its_base_folder_gets_no_note(self):
        # The note is for a person at the window; a program reads this output.
        base = self.tmp / "base"
        base.mkdir()
        self.db.set_group_base_dir("A", str(base))
        sid = self.script("away", "print('one')\n")
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual(run.status, "ok")
        self.assertFalse([ln for ln in run.lines if "Note:" in ln])
        self.assertEqual(list(run.lines)[0], "one")

    def test_a_failure_keeps_its_exit_code(self):
        sid = self.script("boom", "import sys\nprint('bad', file=sys.stderr)\nsys.exit(3)\n")
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual((run.status, run.exit_code), ("error", 3))
        self.assertIn("bad", run.lines)

    def test_parameters_and_presets(self):
        sid = self.script("args", "import sys\nprint(' '.join(sys.argv[1:]))\n",
                          params="--own")
        self.db.replace_param_presets(sid, [("quick", "--quick 1")])
        t = self.target(SCRIPT, sid)
        for kwargs, want in (({}, "--own"), ({"params": "--x y"}, "--x y"),
                             ({"preset": "quick"}, "--quick 1")):
            with self.subTest(**kwargs):
                run = self.runner.wait(self.runner.start_script(t, **kwargs), 30)
                self.assertEqual(run.lines[0], want)
        with self.assertRaisesRegex(HeadlessError, "no preset 'slow'.*'quick'"):
            self.runner.start_script(t, preset="slow")
        with self.assertRaisesRegex(HeadlessError, "not both"):
            self.runner.start_script(t, params="-a", preset="quick")

    def test_a_timeout_stops_it(self):
        sid = self.script("slow", "import time\nprint('started', flush=True)\ntime.sleep(60)\n")
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 1.0)
        self.assertEqual(run.status, TIMEOUT)
        # History says what happened to the process: it was stopped.
        self.assertEqual(self.db.list_runs(script_id=sid)[0][7], STOPPED)

    def test_stop(self):
        sid = self.script("slow", "import time\ntime.sleep(60)\n")
        run = self.runner.start_script(self.target(SCRIPT, sid))
        self.runner.stop(run)
        self.assertEqual(self.runner.wait(run, 30).status, STOPPED)

    def test_the_same_script_twice_is_refused(self):
        sid = self.script("slow", "import time\ntime.sleep(60)\n")
        t = self.target(SCRIPT, sid)
        self.runner.start_script(t)
        with self.assertRaisesRegex(HeadlessError, "already running"):
            self.runner.start_script(t)

    def test_a_missing_file_is_refused(self):
        sid = self.db.add("ghost", str(self.tmp / "nope.py"), "", sys.executable, "A")
        with self.assertRaisesRegex(HeadlessError, "File Not Found"):
            self.runner.start_script(self.target(SCRIPT, sid))

    def test_a_launcher_is_released(self):
        sid = self.script("server", "import time\nprint('up', flush=True)\ntime.sleep(60)\n",
                          detached=1)
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual((run.status, run.exit_code), ("ok", None))

    def test_history_says_who_started_it(self):
        sid = self.script("hello", "print('hi')\n")
        self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        agent = HeadlessRunner(self.db, trigger=SOURCE_AGENT)
        agent.wait(agent.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual([r[10] for r in self.db.list_runs(script_id=sid)],
                         [SOURCE_AGENT, SOURCE_CLI])

    def test_a_pattern_fails_a_zero_exit(self):
        sid = self.script("gcc", "print('compiling')\nprint('gcc: error: x')\n")
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual((run.status, run.exit_code, run.failed_by), ("ok", 0, None))
        self.db.set_failure_rules(sid, [], True)
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual((run.status, run.exit_code), ("error", 0))
        self.assertEqual(run.failed_by, {"rule": "error:", "common": True,
                                         "line": "gcc: error: x", "line_no": 2})
        self.assertTrue(any('matched "error:"' in ln for ln in run.lines))
        rows = self.db.list_runs(script_id=sid)
        self.assertEqual([r[7] for r in rows], ["error", "ok"])
        self.assertEqual(self.db.run_failures([r[0] for r in rows]),
                         {rows[0][0]: run.failed_by})

    def test_matched_lines_reach_the_output_unchanged(self):
        seen = []
        runner = HeadlessRunner(self.db, on_output=lambda run, text, tag: seen.append(text))
        self.addCleanup(runner.stop_all)
        sid = self.script("gcc", "print('ok')\nprint('warning: w')\nprint('gcc: error: x')\n")
        self.db.set_failure_rules(sid, [], True)
        run = runner.wait(runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual(run.status, "error")
        self.assertEqual(list(run.lines)[:3], ["ok", "warning: w", "gcc: error: x"])
        self.assertTrue("".join(seen).startswith("ok\nwarning: w\ngcc: error: x\n"))

    def test_output_streams_to_the_caller(self):
        seen = []
        runner = HeadlessRunner(self.db, on_output=lambda run, text, tag: seen.append(text))
        sid = self.script("hello", "print('hi')\n")
        runner.wait(runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertIn("hi", "".join(seen))


class TestRunningAPipeline(_Base):
    def pipeline(self, *script_ids):
        pid = self.db.create_pipeline("ship", "A")
        steps = [self.db.add_pipeline_step(pid, sid) for sid in script_ids]
        return pid, steps

    def test_steps_run_in_order(self):
        one = self.script("one", "print('first')\n")
        two = self.script("two", "print('second')\n")
        pid, _ = self.pipeline(one, two)
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual(run.status, "ok")
        out = list(run.lines)
        self.assertLess(out.index("first"), out.index("second"))

    def test_a_failed_step_stops_it_unless_told_to_continue(self):
        bad = self.script("bad", "import sys\nsys.exit(1)\n")
        after = self.script("after", "print('after ran')\n")
        pid, steps = self.pipeline(bad, after)
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual(run.status, "error")
        self.assertNotIn("after ran", run.lines)

        self.db.set_step_policy(steps[0], on_failure=FAIL_CONTINUE)
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual(run.status, "ok")
        self.assertIn("after ran", run.lines)

    def test_a_pattern_failure_follows_the_step_policy(self):
        bad = self.script("bad", "print('step 1 FAILED')\n")
        after = self.script("after", "print('after ran')\n")
        self.db.set_failure_rules(bad, [r"FAIL\w+"], False)
        pid, steps = self.pipeline(bad, after)
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual(run.status, "error")
        self.assertNotIn("after ran", run.lines)
        self.assertEqual(run.failed_by, {"rule": r"FAIL\w+", "common": False,
                                         "line": "step 1 FAILED", "line_no": 1, "step": 1})

        self.db.set_step_policy(steps[0], on_failure=FAIL_CONTINUE)
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual((run.status, run.failed_by), ("ok", None))
        self.assertIn("after ran", run.lines)

    def test_a_retry(self):
        marker = self.tmp / "tried"
        flaky = self.script("flaky", (
            "import pathlib, sys\n"
            f"m = pathlib.Path({str(marker)!r})\n"
            "if not m.exists():\n    m.write_text('x')\n    sys.exit(1)\n"
            "print('second try')\n"))
        pid, steps = self.pipeline(flaky)
        self.db.set_step_policy(steps[0], retries=1)
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual(run.status, "ok")
        self.assertIn("second try", run.lines)

    def test_its_parameters_reach_every_step(self):
        show = "import os\nprint('{}', os.environ['TARGET'], ascii(os.environ['NOTE']))\n"
        pid, _ = self.pipeline(self.script("one", show.format("one")),
                               self.script("two", show.format("two")))
        self.db.set_pipeline_params(pid, [("TARGET", "staging"), ("NOTE", "")])
        target = self.target(PIPELINE, pid)
        run = self.runner.wait(self.runner.start_pipeline(target), 30)
        self.assertEqual(run.status, "ok")
        self.assertIn("one staging ''", run.lines)
        self.assertIn("two staging ''", run.lines)

        run = self.runner.wait(self.runner.start_pipeline(
            target, params={"target": "live", "NOTE": "\u00e9 x"}), 30)
        self.assertIn(r"one live '\xe9 x'", run.lines)
        self.assertIn(r"two live '\xe9 x'", run.lines)

        with self.assertRaisesRegex(HeadlessError, "NOPE.*TARGET, NOTE"):
            self.runner.start_pipeline(target, params={"NOPE": "1"})
        self.assertEqual(len(self.db.list_runs(pipeline_id=pid, kinds=(RUN_PIPELINE,))), 2)

    def test_a_value_passes_from_step_one_to_step_three(self):
        folder = self.tmp / "a folder"
        folder.mkdir()
        made = str(folder / "out.txt")
        quiet = self.tmp / "quiet"
        one = self.script("one", "import pathlib\n"
                          f"if not pathlib.Path({str(quiet)!r}).exists():\n"
                          f"    print('::ryos set OUT=' + {made!r})\n")
        two = self.script("two", "print('middle')\n")
        three = self.script("three", "import os\nprint('got=' + os.environ['OUT'])\n")
        pid, _ = self.pipeline(one, two, three)
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual(run.status, "ok")
        self.assertIn("::ryos set OUT=" + made, run.lines)
        self.assertIn("got=" + made, run.lines)

        quiet.write_text("x", encoding="utf-8")
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual(run.status, "ok")
        self.assertIn("got=", run.lines)

    def test_a_scheduled_run_uses_the_defaults(self):
        marker = self.tmp / "got.txt"
        sid = self.script("write", "import os, pathlib\n"
                          f"pathlib.Path({str(marker)!r}).write_text(os.environ['TARGET'])\n")
        pid, _ = self.pipeline(sid)
        self.db.set_pipeline_params(pid, [("TARGET", "staging")])
        now = datetime.now()
        self.db.add_schedule("pipeline", pipeline_id=pid, spec_type="interval",
                             spec='{"minutes": 5}', enabled=True,
                             next_run_at=now - timedelta(seconds=1))
        self.assertEqual(self.runner.host.run_due_schedules(now), 1)
        end = time.monotonic() + 30
        while len(self.runner.host.registry) and time.monotonic() < end:
            self.runner.step()
            time.sleep(0.02)
        self.assertEqual(marker.read_text(), "staging")

    def test_stop(self):
        slow = self.script("slow", "import time\ntime.sleep(60)\n")
        never = self.script("never", "print('never')\n")
        pid, _ = self.pipeline(slow, never)
        run = self.runner.start_pipeline(self.target(PIPELINE, pid))
        self.runner.stop(run)
        run = self.runner.wait(run, 30)
        self.assertEqual(run.status, STOPPED)
        self.assertNotIn("never", run.lines)

    # -- issue #26: a step that leaves a process holding its output pipe ----
    def _leftovers(self, expect):
        """A pidfile the leftover processes append to, killed after the test.

        RYOS leaves them alone (one may be a build server), so the test cleans
        up after itself -- waiting a moment for a pid a batch file's leftover
        writes itself.
        """
        pidfile = self.tmp / f"leftover{id(self)}_{expect}.pid"

        def kill():
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try:
                    if len(pidfile.read_text().split()) >= expect:
                        break
                except OSError:
                    pass
                time.sleep(0.05)
            try:
                pids = pidfile.read_text().split()
            except OSError:
                return
            for pid in pids:
                try:
                    os.kill(int(pid), signal.SIGTERM)
                except (OSError, ValueError):
                    pass
        self.addCleanup(kill)
        return pidfile

    def _check_policies(self, bake):
        """The failed step ends the run, or the next step runs -- promptly."""
        after = self.script("after", "print('after ran')\n")
        pid, steps = self.pipeline(bake, after)

        def run_it():
            started = time.monotonic()
            run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)),
                                   _PROMPT * 4)
            return run, time.monotonic() - started

        run, took = run_it()
        self.assertFalse(run.timed_out, f"stuck for {took:.1f}s on a finished step")
        self.assertLess(took, _PROMPT)
        self.assertEqual(run.status, "error")
        self.assertIn(_ERROR_LINE, run.lines)
        self.assertNotIn("after ran", run.lines)
        # Run history: the step failed with its own exit code, and so did the run.
        step_row = self.db.list_runs(script_id=bake, kinds=(RUN_STEP,))[0]
        self.assertEqual((step_row[7], step_row[8]), ("error", 1))
        self.assertEqual(self.db.list_runs(pipeline_id=pid, kinds=(RUN_PIPELINE,))[0][7], "error")

        self.db.set_step_policy(steps[0], on_failure=FAIL_CONTINUE)
        run, took = run_it()
        self.assertFalse(run.timed_out, f"stuck for {took:.1f}s on a finished step")
        self.assertLess(took, _PROMPT)
        self.assertEqual(run.status, "ok")
        self.assertIn("after ran", run.lines)
        self.assertEqual(self.db.list_runs(pipeline_id=pid, kinds=(RUN_PIPELINE,))[0][7], "ok")

    def test_a_python_step(self):
        self._check_policies(self.script(
            "bake", _leaves_a_process_running(self._leftovers(expect=2))))

    @unittest.skipUnless(sys.platform == "win32", "the reported case is a batch file")
    def test_the_batch_file_from_the_issue(self):
        pidfile = self._leftovers(expect=2)
        leftover = (f"import os, time; open(r'{pidfile}', 'a').write(str(os.getpid()) + chr(10)); "
                    f"time.sleep({_LINGER})")
        # start /b is what leaves the process behind, holding the pipe.
        path = self.tmp / "bakeDataWin.bat"
        path.write_text("\n".join([
            "@echo off",
            f'start /b "" "{sys.executable}" -c "{leftover}"',
            f"echo {_ERROR_LINE}",
            "pause",
            "exit /B 1",
            "",
        ]), encoding="utf-8")
        self._check_policies(self.db.add("bakeDataWin", str(path), "", "", "A"))

    def test_stop_ends_a_step_whose_children_hold_the_pipe(self):
        # The script is still running, so Stop has a process to kill; what it
        # started must not keep the run alive after it (on Linux terminate()
        # reaches only the script itself).
        slow = self.script("slow", _leaves_a_process_running(
            self._leftovers(expect=1), then_sleep=60))
        never = self.script("never", "print('never')\n")
        pid, _ = self.pipeline(slow, never)
        run = self.runner.start_pipeline(self.target(PIPELINE, pid))
        deadline = time.monotonic() + _PROMPT
        while _ERROR_LINE not in run.lines and time.monotonic() < deadline:
            self.runner.step()
            time.sleep(0.05)
        started = time.monotonic()
        self.runner.stop(run)
        run = self.runner.wait(run, _PROMPT * 4)
        self.assertLess(time.monotonic() - started, _PROMPT)
        self.assertEqual(run.status, STOPPED)
        self.assertNotIn("never", run.lines)

    def test_an_empty_pipeline_is_refused(self):
        pid = self.db.create_pipeline("empty", "A")
        with self.assertRaisesRegex(HeadlessError, "Empty Pipeline"):
            self.runner.start_pipeline(self.target(PIPELINE, pid))


class TestLiveRecord(_Base):
    """The record a run keeps while it goes, as the window reads it."""

    def setUp(self):
        super().setUp()
        self.db.runs_dir = self.tmp / "runs"
        self.live = LiveRuns(self.tmp / "live")

    def runner_with(self, **settings):
        runner = HeadlessRunner(self.db, settings, live_dir=self.tmp / "live")
        self.addCleanup(runner.stop_all)
        return runner

    def gated(self, name):
        gate = self.tmp / f"{name}.go"
        body = ("import pathlib, time\n"
                f"print({name!r}, flush=True)\n"
                "end = time.monotonic() + 30\n"
                f"while not pathlib.Path({str(gate)!r}).exists() and time.monotonic() < end:\n"
                "    time.sleep(0.02)\n")
        return gate, self.script(name, body)

    def step_until(self, runner, predicate, timeout=20):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            runner.step()
            self.live.poll()
            if predicate():
                return True
            time.sleep(0.02)
        return False

    def names(self):
        return [r.name for r in self.live.all()]

    def left(self):
        return list((self.tmp / "live").iterdir())

    def test_a_pipeline_moves_through_its_steps_and_goes(self):
        first, a = self.gated("build")
        second, b = self.gated("test")
        pid = self.db.create_pipeline("ship", "A")
        for sid in (a, b):
            self.db.add_pipeline_step(pid, sid)
        runner = self.runner_with()
        run = runner.start_pipeline(self.target(PIPELINE, pid))
        self.live.poll()
        self.assertEqual(self.names(), ["ship  \u2014  Step 1/2: build"])
        (seen,) = self.live.all()
        self.assertEqual((seen.kind, seen.pipeline_id, seen.trigger, seen.step_rows),
                         ("pipeline", pid, SOURCE_CLI, {1: (None, a)}))
        self.assertTrue(self.step_until(
            runner, lambda: seen.last_output_at > seen.start_time))
        first.write_text("", encoding="utf-8")
        self.assertTrue(self.step_until(
            runner, lambda: self.names() == ["ship  \u2014  Step 2/2: test"]), self.names())
        saved = self.tmp / "runs" / f"{seen.output_key}.txt"
        self.assertIn("build", saved.read_text(encoding="utf-8"))
        second.write_text("", encoding="utf-8")
        self.assertEqual(runner.wait(run, 30).status, "ok")
        self.assertEqual(self.left(), [])

    def test_a_stopped_run_goes(self):
        _gate, sid = self.gated("build")
        runner = self.runner_with()
        run = runner.start_script(self.target(SCRIPT, sid))
        self.live.poll()
        self.assertEqual(self.names(), ["build"])
        runner.stop(run)
        self.assertEqual(runner.wait(run, 30).status, STOPPED)
        self.assertEqual(self.left(), [])

    def test_leaving_without_waiting_takes_the_record_away(self):
        _gate, sid = self.gated("build")
        runner = self.runner_with()
        runner.start_script(self.target(SCRIPT, sid))
        self.assertEqual(len(self.left()), 1)
        runner.stop_all()
        self.assertEqual(self.left(), [])

    def test_with_saving_off_there_is_no_output_to_open(self):
        _gate, sid = self.gated("build")
        runner = self.runner_with(keep_run_output=False)
        runner.start_script(self.target(SCRIPT, sid))
        self.live.poll()
        self.assertEqual([r.output_key for r in self.live.all()], [None])

    def test_without_a_folder_nothing_is_recorded(self):
        sid = self.script("quick", "print('x')\n")
        self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertFalse((self.tmp / "live").exists())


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


class TestSecrets(_Base):
    VALUE = "hunter2-long-value"

    def setUp(self):
        super().setUp()
        self.store = MemoryStore()
        self.runner = HeadlessRunner(self.db, {"launcher_release_seconds": 0},
                                     secrets=self.store)
        self.addCleanup(self.runner.stop_all)

    def run_steps(self, *script_ids):
        pid = self.db.create_pipeline("ship", "A")
        for sid in script_ids:
            self.db.add_pipeline_step(pid, sid)
        return self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)

    def test_a_later_step_printing_the_value_is_masked(self):
        side = self.tmp / "side.txt"
        one = self.script("one", "import os, pathlib\n"
                          f"pathlib.Path({str(side)!r}).write_text(os.environ['TOKEN'])\n")
        two = self.script("two", "import os, pathlib\n"
                          f"print('two has', pathlib.Path({str(side)!r}).read_text(),"
                          " os.environ.get('TOKEN'))\n")
        credentials.set_secret(self.db, self.store, one, "TOKEN", self.VALUE)
        run = self.run_steps(one, two)
        self.assertEqual(run.status, "ok")
        self.assertEqual(side.read_text(), "hunter2-long-value")
        self.assertIn("two has *** None", run.lines)
        self.assertNotIn("hunter2-long-value", "\n".join(run.lines))

    def test_a_secret_is_not_passed_on(self):
        one = self.script("one", "import os\nprint('::ryos set OUT=' + os.environ['TOKEN'])\n"
                                 "print('::ryos set PLAIN=yes')\n")
        two = self.script("two", "import os\nprint('got', repr(os.environ['OUT']),"
                                 " os.environ['PLAIN'])\n")
        credentials.set_secret(self.db, self.store, one, "TOKEN", self.VALUE)
        run = self.run_steps(one, two)
        self.assertEqual(run.status, "ok")
        self.assertIn("::ryos set OUT=***", run.lines)
        self.assertIn("  \u21b3 value not passed on: it holds a secret. Give the later "
                      "script that secret instead.", run.lines)
        self.assertIn("got '' yes", run.lines)


class TestKeptOutput(_Base):
    """Every run's output on disk, under the one key all its rows carry."""

    def setUp(self):
        super().setUp()
        self.runs = self.tmp / "runs"
        self.db.runs_dir = self.runs

    def keys(self):
        with contextlib.closing(sqlite3.connect(self.tmp / "t.db")) as conn:
            return [r[0] for r in conn.execute("SELECT output_key FROM runs ORDER BY id")]

    def text(self):
        files = list(self.runs.iterdir())
        self.assertEqual(len(files), 1, files)
        return files[0].read_bytes().decode("utf-8")

    def test_a_script_leaves_its_output(self):
        sid = self.script("hello", "print('one')\nprint('two')\n")
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual(run.status, "ok")
        text = self.text()
        self.assertTrue(text.startswith("one\ntwo\n"), text)
        self.assertRegex(text, r"\n  exit code 0  ·  \d\d:\d\d:\d\d\n$")
        self.assertEqual([f"{k}.txt" for k in self.keys()],
                         [p.name for p in self.runs.iterdir()])

    def test_output_is_on_disk_while_the_run_goes(self):
        sid = self.script("slow", "import time\nprint('started', flush=True)\n"
                                  "time.sleep(60)\n")
        run = self.runner.start_script(self.target(SCRIPT, sid))
        deadline = time.monotonic() + 20
        while "started" not in run.lines and time.monotonic() < deadline:
            self.runner.step()
            time.sleep(0.02)
        self.assertEqual(self.text(), "started\n")
        self.runner.stop(run)
        self.runner.wait(run, 30)

    def test_a_pipeline_leaves_one_file_for_all_its_rows(self):
        marker = self.tmp / "tried"
        flaky = self.script("flaky", (
            "import pathlib, sys\n"
            f"m = pathlib.Path({str(marker)!r})\n"
            "if not m.exists():\n"
            "    m.write_text('x')\n    print('first try')\n    sys.exit(1)\n"
            "print('second try')\n"))
        left = self.script("left", "print('from left')\n")
        right = self.script("right", "print('from right')\n")
        pid = self.db.create_pipeline("ship", "A")
        steps = [self.db.add_pipeline_step(pid, sid) for sid in (flaky, left, right)]
        self.db.set_step_policy(steps[0], retries=1)
        self.db.set_step_trigger_mode(steps[2], TRIGGER_WITH)
        run = self.runner.wait(self.runner.start_pipeline(self.target(PIPELINE, pid)), 30)
        self.assertEqual(run.status, "ok")
        keys = self.keys()
        self.assertEqual((len(keys), len(set(keys))), (5, 1))
        text = self.text()
        self.assertEqual(f"{keys[0]}.txt", next(self.runs.iterdir()).name)
        said = ["Step 1/3:  flaky", "first try", "retry 1/1: flaky", "second try",
                "Steps 2-3/3 (concurrent):  left, right", "Pipeline complete"]
        self.assertEqual(sorted(said, key=text.find), said)
        for wanted in (*said, "[left] from left\n", "[right] from right\n"):
            self.assertIn(wanted, text)

    def test_a_failed_or_stopped_pipeline_row_names_the_file_too(self):
        bad = self.script("bad", "import sys\nsys.exit(1)\n")
        slow = self.script("slow", "import time\ntime.sleep(60)\n")
        for sid, stop, status in ((bad, False, "error"), (slow, True, STOPPED)):
            with self.subTest(status=status):
                pid = self.db.create_pipeline(status, "A")
                self.db.add_pipeline_step(pid, sid)
                run = self.runner.start_pipeline(self.target(PIPELINE, pid))
                if stop:
                    self.runner.stop(run)
                self.assertEqual(self.runner.wait(run, 30).status, status)
                rows = [r[0] for r in self.db.list_runs(pipeline_id=pid)]
                keys = self.db.run_outputs(rows)
                self.assertEqual((len(rows), len(keys), len(set(keys.values()))), (2, 2, 1))
                self.assertTrue((self.runs / f"{keys[rows[0]]}.txt").is_file())

    def test_a_released_launchers_file_is_within_the_cap_as_it_is_released(self):
        clock = [0.0]
        runner = HeadlessRunner(self.db, {"launcher_release_seconds": 1},
                                clock=lambda: clock[0])
        self.addCleanup(runner.stop_all)
        sid = self.script("server", "import time\nfor i in range(15000):\n"
                                    "    print('x' * 99)\n"
                                    "print('up', flush=True)\ntime.sleep(60)\n",
                          detached=1)
        run = runner.start_script(self.target(SCRIPT, sid))
        deadline = time.monotonic() + 30
        while "up" not in run.lines and time.monotonic() < deadline:
            runner.step()
            time.sleep(0.02)
        saved, = self.runs.iterdir()
        self.assertGreater(saved.stat().st_size, 1_500_000)
        clock[0] = 2.0
        runner.step()
        self.assertEqual(run.status, "ok")
        self.assertLessEqual(saved.stat().st_size, 1_048_576)
        self.assertTrue(saved.read_bytes().endswith(b"x\nup\n"))

    def test_a_scheduled_run_leaves_its_output(self):
        sid = self.script("nightly", "print('good night')\n")
        now = datetime.now()
        self.db.add_schedule("script", script_id=sid, spec_type="interval",
                             spec='{"minutes": 60}',
                             enabled=True, next_run_at=now - timedelta(seconds=5))
        self.assertEqual(self.runner.host.run_due_schedules(now), 1)
        deadline = time.monotonic() + 30
        while self.runner.host.registry and time.monotonic() < deadline:
            self.runner.step()
            time.sleep(0.02)
        self.assertEqual(self.db.list_runs(script_id=sid)[0][10], SOURCE_SCHEDULE)
        self.assertTrue(self.text().startswith("good night\n"))

    def test_a_released_launcher_keeps_adding_to_its_file(self):
        go = self.tmp / "go"
        sid = self.script("server", (
            "import pathlib, time\n"
            "print('up', flush=True)\n"
            f"while not pathlib.Path({str(go)!r}).exists():\n    time.sleep(0.05)\n"
            "print('later', flush=True)\n"), detached=1)
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual((run.status, run.exit_code), ("ok", None))
        go.write_text("", encoding="utf-8")
        deadline = time.monotonic() + 30
        while self.runner.host._outputs and time.monotonic() < deadline:
            self.runner.step()
            time.sleep(0.02)
        self.assertEqual(self.runner.host._outputs, {})
        self.assertTrue(self.text().startswith("up\nlater\n"), self.text())

    def test_off_saves_nothing_from_the_next_run_on(self):
        sid = self.script("hello", "print('one')\n")
        self.runner.host.settings["keep_run_output"] = False
        run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual(run.status, "ok")
        self.assertFalse(self.runs.exists())
        self.assertEqual(self.keys(), [None])

    def test_a_folder_that_cannot_be_made_does_not_break_the_run(self):
        self.runs.write_text("in the way", encoding="utf-8")
        sid = self.script("hello", "print('one')\n")
        with self.assertLogs("ryos.runoutput", "WARNING") as logs:
            run = self.runner.wait(self.runner.start_script(self.target(SCRIPT, sid)), 30)
        self.assertEqual((run.status, run.exit_code, run.lines[0]), ("ok", 0, "one"))
        self.assertEqual(len(logs.records), 1)
        self.assertEqual([r[7] for r in self.db.list_runs(script_id=sid)], ["ok"])


class TestRunOutput(unittest.TestCase):
    """The bounded buffer: lines kept, lines dropped, paging past drops."""

    def make(self, keep=3):
        run = Run(1, Target(SCRIPT, 1, "x", "A"), started_at=None)  # type: ignore[arg-type]
        run.lines = deque(maxlen=keep)
        return run

    def test_lines_split_across_chunks(self):
        run = self.make(10)
        run._add("a\r\nb")
        run._add("c\nd")
        run._close()
        self.assertEqual(list(run.lines), ["a", "bc", "d"])

    def test_old_lines_are_dropped_and_paging_skips_them(self):
        run = self.make(3)
        run._add("".join(f"{i}\n" for i in range(5)))
        self.assertEqual((run.total, run.dropped), (5, 2))
        self.assertEqual(run.page(0, 2), (["2", "3"], 4))
        self.assertEqual(run.page(4, 10), (["4"], 5))
        self.assertEqual(run.page(5, 10), ([], 5))

    def test_the_default_cap(self):
        self.assertGreaterEqual(MAX_LINES, 1000)


if __name__ == "__main__":
    os.environ.setdefault("RYOS_NO_TOASTS", "1")
    unittest.main()
