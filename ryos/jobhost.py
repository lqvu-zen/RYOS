"""Running jobs without a toolkit: the registry, the output queue, the
controller, and how a run is launched.

The window (``qtui/jobs.py``) and the headless runner (``headless.py``) both
host jobs through this, so there is one launch path, one launcher-release
rule and one schedule sweep for both. Only the window sweeps file triggers.
What differs between them comes in as arguments:

* ``call_later(seconds, fn)`` runs ``fn`` later **on the thread that pumps**
  -- the controller is not thread-safe, so a launcher release must not reach
  it from a timer thread. The window passes ``QTimer.singleShot``.
* the controller's callbacks (output, status, notify, started, finished,
  renamed, step), which the window turns into signals.

Whoever hosts this calls ``pump()`` every ``PUMP_MS``; the worker threads only
ever feed the queue.
"""

from __future__ import annotations

import queue
import sqlite3
import threading
from datetime import datetime
from typing import Callable

from . import estimate, failurepatterns, schedule_runner, stepvalues
from .credentials import NoStore, Store
from .db import SOURCE_MANUAL, SOURCE_SCHEDULE, SOURCE_TRIGGER, ScriptDB
from .job_controller import JobController
from .jobs import Job, JobRegistry
from .logger import get_logger
from .runner import run_subprocess, terminate_tree
from .runoutput import RunOutput, new_key, path_for
from .settings import _SETTINGS_DEFAULTS
from .trigger_runner import TriggerRunner
from .triggers import FILE_VARIABLE

#: How often the host drains the queue: output appears at this rate.
PUMP_MS = 80
#: How long one of the window's drains may draw before it hands the event
#: loop back (seconds). A step can print far faster than a tab can draw, and
#: an unbounded drain then froze the window until the step went quiet
#: (issue #29a). Headless hosts pass no budget and drain everything.
PUMP_BUDGET = 0.05


_log = get_logger("jobhost")


def _ignore(*_args) -> None:
    return None


class JobHost:
    """Owns the registry, the queue and the controller, and starts runs."""

    def __init__(self, db: ScriptDB, settings: dict | None = None, *,
                 call_later: Callable[[float, Callable[[], object]], None],
                 on_output: Callable[..., None] = _ignore,
                 on_status: Callable[[str], None] = _ignore,
                 on_notify: Callable[[str, str], None] = _ignore,
                 on_started: Callable[[Job], None] = _ignore,
                 on_finished: Callable[[Job], None] = _ignore,
                 on_renamed: Callable[[Job], None] = _ignore,
                 on_step: Callable[..., None] = _ignore,
                 base_notes: bool = False,
                 secrets: Store = NoStore(),
                 triggers: TriggerRunner | None = None) -> None:
        self.db = db
        self._triggers = triggers or TriggerRunner(db)
        #: Live settings: the window updates this dict in place when the
        #: Options dialog saves, so a new cap applies to the next run.
        self.settings = dict(settings or {})
        self.registry = JobRegistry()
        self.queue: "queue.Queue" = queue.Queue()
        self._call_later = call_later
        self._on_status = on_status
        self._on_output = on_output
        self._on_finished = on_finished
        self._outputs: dict[str, tuple[int, RunOutput]] = {}
        self.controller = JobController(
            self.registry, self.queue, self.db,
            on_output=self._output, on_status=on_status, on_notify=on_notify,
            on_started=on_started, on_finish=self._finish, on_rename=on_renamed,
            launch=self._launch, on_step=on_step,
            base_notes=base_notes, secrets=secrets,
        )

    # -- lifecycle ---------------------------------------------------------
    def pump(self, budget: float | None = None, *, coalesce: bool = False) -> bool:
        """Drain the output queue. Call it on one thread, every PUMP_MS.

        True when ``budget`` ran out with items left (see JobController.pump).
        """
        try:
            return self.controller.pump(budget, coalesce=coalesce)
        finally:
            self._settle_outputs()

    def stop_all(self) -> None:
        """Terminate everything still running.

        For the host going away: a job left running past it would keep a
        worker thread and a subprocess alive with nowhere to report.
        """
        for job in self.registry.all():
            self.stop_job(job)
        for _job_id, output in self._outputs.values():
            output.close()

    def stop_job(self, job: Job) -> None:
        """Stop one job. It stays registered until it actually finishes, which
        is when its verdict (STOPPED) is recorded."""
        job.stopped = True
        job.pipeline_queue.clear()
        for proc in job.active_processes():
            terminate_tree(proc)

    def _finish(self, job: Job) -> None:
        """Unregister a finished job, then tell the host.

        A job left registered still counts toward the cap and still looks
        "running" to a schedule, which would then never fire again.
        """
        self.registry.remove(job.job_id)
        kept = self._outputs.get(job.tab_key)
        if kept is not None:
            kept[1].close()
            if not self.controller.is_live(job.job_id):
                del self._outputs[job.tab_key]
        self._on_finished(job)

    def _new_output_key(self) -> str | None:
        if self.db.runs_dir is None or not self.settings.get(
                "keep_run_output", _SETTINGS_DEFAULTS["keep_run_output"]):
            return None
        return new_key(datetime.now())

    def _keep_output(self, job: Job) -> None:
        if job.output_key is not None and self.db.runs_dir is not None:
            self._outputs[job.tab_key] = (
                job.job_id, RunOutput(path_for(self.db.runs_dir, job.output_key)))

    def _output(self, tab_key: str, text: str, *rest) -> None:
        kept = self._outputs.get(tab_key)
        if kept is not None:
            kept[1].write(text)
        self._on_output(tab_key, text, *rest)

    def _settle_outputs(self) -> None:
        for tab_key, (job_id, output) in list(self._outputs.items()):
            if self.controller.is_live(job_id):
                output.flush()
            else:
                output.close()
                del self._outputs[tab_key]

    def _max_jobs(self) -> int:
        return self.settings.get("max_parallel_jobs",
                                 _SETTINGS_DEFAULTS["max_parallel_jobs"])

    # -- launching ---------------------------------------------------------
    def _launch(self, job: Job, spec, name: str, script_id: int,
                step_token=None) -> None:
        self.db.mark_run(script_id)
        launcher = self.db.is_detached(script_id)
        rules = () if launcher else failurepatterns.compile_rules(
            *self.db.failure_rules(script_id))
        # step_token and log_output are keyword-only in effect: run_subprocess
        # takes log_output first positionally, so passing the token positionally
        # would silently enable run logging and lose the token.
        threading.Thread(
            target=run_subprocess,
            args=(self.queue, job, spec, name, script_id),
            kwargs={
                "log_output": bool(self.settings.get("log_runs_output", False)),
                "step_token": step_token,
                # A launcher's output keeps reaching its tab after release.
                "follow_leftovers": launcher,
                "fail_on": rules or None,
            },
            daemon=True,
        ).start()
        # A launcher opens something and keeps running, so waiting for it
        # would stall the pipeline (issue #5) -- or, run on its own, leave it
        # in Running for as long as what it opened is up.
        if launcher:
            secs = max(0, int(self.settings.get(
                "launcher_release_seconds",
                _SETTINGS_DEFAULTS["launcher_release_seconds"])))
            if step_token is not None:
                self._call_later(secs, lambda: self.controller.release_launcher_step(
                    job, step_token, script_id))
            elif job.kind == "script":
                self._call_later(secs, lambda: self.controller.release_launcher_script(
                    job, script_id))

    # -- starting work -----------------------------------------------------
    def _usual(self, kind: str, item_id: int) -> float | None:
        try:
            return estimate.for_item(self.db, kind, item_id)
        except sqlite3.Error:
            _log.warning("Could not read the usual duration", exc_info=True)
            return None

    def run_script(self, script_id: int, name: str, path: str, params: str,
                   interpreter: str, *, trigger: str = SOURCE_MANUAL,
                   active_group: str | None = None,
                   trigger_file: str | None = None,
                   on_refusal: Callable[[object], None] | None = None) -> Job | None:
        """Start a script, or report why not. The job when it started.
        ``trigger_file`` is the file that fired its trigger."""
        plan = self.controller.plan_script(
            script_id, path, params, interpreter,
            max_jobs=self._max_jobs(), active_group=active_group,
            trigger=trigger, trigger_file=trigger_file)
        if not plan.ok:
            if on_refusal is not None:
                on_refusal(plan.refusal)
            return None
        job = self.controller.new_job("script", script_id=script_id,
                                      pipeline_id=None, name=name,
                                      group=plan.group, trigger=trigger,
                                      usual_seconds=self._usual("script", script_id),
                                      output_key=self._new_output_key())
        self._keep_output(job)
        job.start_time = datetime.now()
        if plan.note:
            self._output(job.tab_key, plan.note, "info")
        self._launch(job, plan.spec, name, script_id)
        return job

    def run_pipeline(self, pipeline_id: int, name: str, *,
                     trigger: str = SOURCE_MANUAL,
                     active_group: str | None = None,
                     candidate_groups=(), params: dict | None = None,
                     trigger_file: str | None = None,
                     on_refusal: Callable[[object], None] | None = None) -> Job | None:
        """Start a pipeline, or report why not. The job when it started.
        ``params`` are this run's values; a name left out has its default."""
        plan = self.controller.plan_pipeline(
            pipeline_id, max_jobs=self._max_jobs(),
            active_group=active_group, candidate_groups=candidate_groups,
            params=params)
        if not plan.ok:
            if on_refusal is not None:
                on_refusal(plan.refusal)
            return None
        steps = list(plan.steps or [])
        values = plan.param_values or {}
        if trigger_file is not None:
            values = stepvalues.with_value(values, FILE_VARIABLE, trigger_file)
        job = self.controller.new_job(
            "pipeline", script_id=None, pipeline_id=pipeline_id,
            # No emoji bolt: the window's output tab draws one.
            name=name, group=plan.group, pipeline_name=name,
            pipeline_queue=steps, pipeline_total=len(steps),
            trigger=trigger,
            usual_seconds=self._usual("pipeline", pipeline_id),
            output_key=self._new_output_key(),
            param_values=values)
        self._keep_output(job)
        job.start_time = datetime.now()
        self.controller.run_next_pipeline_step(job)
        return job

    # -- schedules ---------------------------------------------------------
    def run_due_schedules(self, now: datetime | None = None) -> int:
        """One sweep of the shared schedule policy. Returns runs started."""
        max_jobs = self._max_jobs()
        return schedule_runner.run_due(
            self.db, now or datetime.now(),
            at_capacity=lambda: self.controller.at_capacity(max_jobs),
            running=lambda row: schedule_runner.is_running(
                row, self.registry.all()),
            launch=lambda row: self._launch_item(row, SOURCE_SCHEDULE, "Scheduled"))

    def sweep_triggers(self) -> int:
        """One sweep of the file triggers. Returns runs started."""
        max_jobs = self._max_jobs()
        return self._triggers.sweep(
            at_capacity=lambda: self.controller.at_capacity(max_jobs),
            running=lambda row: schedule_runner.is_running(
                row, self.registry.all()),
            launch=lambda row, file: self._launch_item(
                row, SOURCE_TRIGGER, "Triggered", file))

    def _launch_item(self, row, source: str, words: str,
                     trigger_file: str | None = None) -> bool:
        """Start a schedule's or a trigger's run. False only when its target is gone.

        A refusal goes to the status line rather than a dialog: nobody clicked
        anything, and a modal box from a timer would sit over whatever the
        user is doing.
        """
        def refused(refusal) -> None:
            self._on_status(f"{words} run refused: {refusal.title}")

        script_id, pipeline_id = row[2], row[3]
        if pipeline_id is not None:
            name = schedule_runner.pipeline_name(self.db, pipeline_id)
            if name is None:
                return False
            # Every group is a candidate, so the pipeline's own group owns it.
            self.run_pipeline(pipeline_id, name, trigger=source, trigger_file=trigger_file,
                              candidate_groups=list(self.db.list_groups()) + [""],
                              on_refusal=refused)
            return True
        rec = self.db.get(script_id)
        if not rec:
            return False
        _, name, path, params, interp = rec[:5]
        self.run_script(script_id, name, path, params or "", interp or "",
                        trigger=source, active_group=rec[5] or "",
                        trigger_file=trigger_file, on_refusal=refused)
        return True
