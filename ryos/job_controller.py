"""UI-independent job lifecycle / pipeline sequencing for RYOS.

`JobController` owns the job allocation, step-completion, and pipeline-advance
logic that used to live on the old Tk window's god class. It knows nothing
about any toolkit: it reaches the UI only through callbacks injected at
construction, so the lifecycle rules can be unit-tested without a display.

See docs/adr/0001-decompose-job-lifecycle.md for the rationale and remaining
increment (running-row teardown).
"""

from __future__ import annotations

import os
import queue
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from . import basefolder, credentials, pipelineparams, stepvalues, triggers
from .db import (FAIL_CONTINUE, RUN_PIPELINE, RUN_SCRIPT, RUN_STEP,
                 SOURCE_MANUAL, SOURCE_PIPELINE, TRIGGER_WITH,
                 WHEN_ON_FAILURE, WHEN_ON_SUCCESS)
from .interpreter import RunSpec, build_command, build_run_spec, resolve_interpreter
from .jobs import STOPPED, Job
from .logger import get_logger
from .outputpanel import (STEP_FAILED, STEP_OK, STEP_RETRYING, STEP_RUNNING,
                          step_prefix)
from .runner import decode_output_item

if TYPE_CHECKING:
    from .db import ScriptDB
    from .jobs import JobRegistry

_log = get_logger("job_controller")


def _format_elapsed_secs(secs: float) -> str:
    """Human-readable elapsed label, matching the original app formatting."""
    return f"{int(secs // 60)} m {secs % 60:.0f} s" if secs >= 60 else f"{secs:.1f} s"


def _tag_lines(text: str, label: str) -> str:
    """Prefix each non-empty line with a short step label, for concurrent-group output."""
    tag = step_prefix(label)
    return "".join(tag + line if line.strip() else line for line in text.splitlines(keepends=True))


def step_on_failure(step) -> str:
    """A step row's failure policy, defaulting for rows that predate it."""
    return step[10] if len(step) > 10 else "stop"


def step_retries(step) -> int:
    """How many extra attempts a step row allows."""
    try:
        return max(0, int(step[11])) if len(step) > 11 else 0
    except (TypeError, ValueError):
        return 0


def step_run_when(step) -> str:
    """The condition under which a step row runs at all."""
    return step[12] if len(step) > 12 else "always"


def should_run_step(step, *, failed: bool, stopping: bool) -> bool:
    """Whether a queued step should run, given what has happened so far.

    `failed` is "anything has failed"; `stopping` is "a step whose policy is
    stop has failed". Once stopping, only on_failure steps survive -- that is
    what makes the default policy identical to the original behaviour, where a
    failure cleared the queue outright.
    """
    when = step_run_when(step)
    if stopping:
        return when == WHEN_ON_FAILURE
    if when == WHEN_ON_SUCCESS:
        return not failed
    if when == WHEN_ON_FAILURE:
        return failed
    return True


@dataclass(frozen=True)
class Refusal:
    """Why a launch will not happen, in the words the user should see.

    Kept as data rather than a messagebox call so the decision is testable and
    does not name a toolkit -- the Qt port shows the same strings through a
    different dialog (docs/archive/qt-migration.md).
    """

    title: str
    message: str
    # "info" for a limit the user simply needs to know about, "error" for
    # something genuinely wrong with what they asked for. The caller maps this
    # onto its own dialog; getting it wrong shows an error icon for an
    # ordinary "you have hit the job cap" notice.
    severity: str = "error"


@dataclass(frozen=True)
class LaunchPlan:
    """Everything needed to start a run, or the reason not to.

    ``ok`` is the only thing callers should branch on; the rest is only
    meaningful when it is True.
    """

    refusal: Refusal | None = None
    spec: object = None          # RunSpec, for a script
    steps: list | None = None    # step rows, for a pipeline
    group: str = ""
    cmd: list | None = None
    #: Top-of-output line when the script is outside its group's base folder.
    note: str = ""
    param_values: dict[str, str] | None = None

    @property
    def ok(self) -> bool:
        return self.refusal is None


def _too_many_jobs(max_jobs: int) -> Refusal:
    return Refusal("Too many jobs",
                   f"Maximum of {max_jobs} parallel jobs reached.\n"
                   "Stop a running job before launching another.",
                   severity="info")


def _run_spec(cmd: list[str], **overrides) -> RunSpec:
    """`build_run_spec` over RYOS's own environment, less a trigger's file from
    a run that RYOS itself was started by."""
    cleaned = triggers.without_inherited(os.environ)
    spec = build_run_spec(cmd, base_env=cleaned, **overrides)
    return spec if cleaned is None or spec.env is not None else replace(spec, env=cleaned)


class JobController:
    """Drives job allocation, pipeline stepping, and per-job completion.

    The UI injects callbacks; the controller decides *when* to start a job,
    advance a pipeline, finish a job, set the status line, emit output, or
    notify. Widget construction and teardown stay in the app, behind
    ``on_started`` / ``on_finish`` / ``on_rename``.
    """

    def __init__(
        self,
        registry: "JobRegistry",
        output_queue: "queue.Queue",
        db: "ScriptDB",
        *,
        # (tab_key, text, tag[, step]): step is (token, label) for a line from
        # a step running beside others.
        on_output: Callable[..., None],
        on_status: Callable[[str], None],
        on_notify: Callable[[str, str], None],
        on_started: Callable[[Job], None],
        on_finish: Callable[[Job], None],
        on_rename: Callable[[Job], None],
        launch: Callable[[Job, object, str, int, object], None],
        now: Callable[[], datetime] = datetime.now,
        on_step: Callable[[str, int, str, str], None] = lambda *a: None,
        base_notes: bool = False,
        # perf_counter, not monotonic: on Windows monotonic ticks every
        # 15.6 ms, too coarse for pump()'s budget.
        clock: Callable[[], float] = time.perf_counter,
        secrets: credentials.Store = credentials.NoStore(),
    ) -> None:
        self._secrets = secrets
        self._clock = clock
        self._registry = registry
        self._queue = output_queue
        self._db = db                    # persists per-step run status
        self._on_output = on_output      # (tab_key, text, tag[, step]) -> None
        self._on_status = on_status      # (text) -> None
        self._on_notify = on_notify      # (title, body) -> None; app gates on the setting
        self._on_started = on_started    # (job) -> None; app builds tab + elapsed ticker
        self._on_finish = on_finish      # (job) -> None; widget teardown stays in the app
        self._on_rename = on_rename      # (job) -> None; running-row label refresh
        self._launch = launch            # (job, run_spec, name, script_id, step_token=None) -> None
        # (tab_key, token, label, state) -> None: a step running beside others
        # started, retried or finished, for that step's chip in the output tab.
        self._on_step = on_step
        self._now = now
        # Say so when a run is outside its group's base folder. Only the window
        # asks: a CLI or agent run's output is read by a program.
        self._base_notes = base_notes
        # Launcher scripts released while their process still runs: id -> job.
        # Their output keeps reaching their tab; their eventual exit is not a
        # second verdict on a run already counted done.
        self._released: dict[int, Job] = {}

    def at_capacity(self, max_jobs: int) -> bool:
        """True when a positive cap is set and the registry is already that full."""
        return max_jobs > 0 and len(self._registry) >= max_jobs

    def is_live(self, job_id: int) -> bool:
        return job_id in self._released or self._registry.get(job_id) is not None

    def _notes_for(self, trigger: str) -> bool:
        return self._base_notes and basefolder.notes_for(trigger)

    def _secrets_of(self, script_id: int) -> tuple[dict[str, str], str | None]:
        """The script's secrets, or why it cannot start. A stand-in database
        that knows no secrets (tests) has none."""
        if not hasattr(self._db, "script_secrets"):
            return {}, None
        return credentials.resolve(self._db, self._secrets, script_id)

    def plan_script(self, script_id: int, path: str, params: str,
                    interpreter: str, *, max_jobs: int,
                    active_group: str | None,
                    trigger: str = SOURCE_MANUAL,
                    trigger_file: str | None = None) -> LaunchPlan:
        """Decide whether a script can run, and with what.

        Every refusal the UI can show for an ad-hoc run is decided here, in
        the order a user would expect: the cap first (cheapest, and the most
        common), then the file, then the parameters, then the secrets.
        """
        if self.at_capacity(max_jobs):
            return LaunchPlan(refusal=_too_many_jobs(max_jobs))
        if not Path(path).exists():
            return LaunchPlan(refusal=Refusal(
                "File Not Found", f"File does not exist:\n{path}"))
        final_interp = resolve_interpreter(path, interpreter)
        try:
            cmd = build_command(path, params, final_interp)
        except ValueError as e:
            return LaunchPlan(refusal=Refusal(
                "Parameter Error", f"Could not parse parameters:\n{e}"))
        secrets, problem = self._secrets_of(script_id)
        if problem is not None:
            return LaunchPlan(refusal=Refusal(credentials.REFUSED_TITLE, problem))
        rec = self._db.get(script_id)
        group = (rec[5] or "") if rec else (active_group or "")
        spec = _run_spec(cmd,
                         work_dir=(rec[8] if rec else "") or "",
                         env_vars=rec[7] if rec else None,
                         values=(None if trigger_file is None
                                 else {triggers.FILE_VARIABLE: trigger_file}),
                         secrets=secrets)
        note = ""
        if self._notes_for(trigger):
            base = self._db.get_group_base_dir(group)
            work_dir = (rec[8] if rec else "") or ""
            note = basefolder.run_note(
                basefolder.outside_parts(path, work_dir, base),
                path, work_dir, base)
        return LaunchPlan(spec=spec, group=group, cmd=cmd, note=note)

    def plan_pipeline(self, pipeline_id: int, *, max_jobs: int,
                      active_group: str | None,
                      candidate_groups=(), params=None) -> LaunchPlan:
        """Decide whether a pipeline can run, which group owns it, and the
        values its parameters have for this run: ``params`` over the defaults.

        ``candidate_groups`` are the groups with a visible running section; the
        pipeline's own group wins over whichever tab happens to be open, so a
        run started from the All view still lands in the right section.
        """
        if self.at_capacity(max_jobs):
            return LaunchPlan(refusal=_too_many_jobs(max_jobs))
        steps = self._db.list_pipeline_steps(pipeline_id)
        if not steps:
            return LaunchPlan(refusal=Refusal(
                "Empty Pipeline",
                "This pipeline has no steps.\nClick \u2699 to add scripts.",
                severity="info"))
        values, problem = pipelineparams.resolve(
            self._db.pipeline_params(pipeline_id), params)
        if problem is not None:
            return LaunchPlan(refusal=Refusal(pipelineparams.UNKNOWN_TITLE, problem))
        group = active_group or ""
        for gname in candidate_groups:
            if any(p_id == pipeline_id
                   for p_id, *_ in self._db.list_pipelines(gname)):
                group = gname
                break
        return LaunchPlan(steps=list(steps), group=group, param_values=values)

    def new_job(
        self,
        kind: str,
        script_id,
        pipeline_id,
        name: str,
        group: str,
        pipeline_name: str = "",
        pipeline_queue=None,
        pipeline_total: int = 0,
        trigger: str = SOURCE_MANUAL,
        usual_seconds: float | None = None,
        output_key: str | None = None,
        param_values: dict | None = None,
    ) -> Job:
        """Allocate, construct, and register a job; fire on_started; return it."""
        job_id = self._registry.new_id()
        tab_key = f"job:{job_id}"
        job = Job(
            job_id, kind, script_id, pipeline_id, name, tab_key, group,
            pipeline_name=pipeline_name,
            pipeline_queue=pipeline_queue if pipeline_queue is not None else [],
            pipeline_total=pipeline_total,
            trigger=trigger,
            usual_seconds=usual_seconds,
            output_key=output_key,
            param_values=param_values,
        )
        self._registry.add(job)
        self._on_started(job)
        return job

    def pump(self, budget: float | None = None, *, coalesce: bool = False) -> bool:
        """Drain pending output-queue items on the UI thread.

        For each item: append its text to the right tab, persist a finished
        step's run status, and dispatch completion. The caller owns the repeat
        scheduling; the worker never touches a widget -- it only feeds this
        queue.

        ``budget`` (seconds) stops the drain between items once it is spent,
        so a step printing faster than the window can draw does not hold the
        event loop until it goes quiet (issue #29a). At least one item is
        always handled. None drains everything, as the command line needs.
        ``coalesce`` hands consecutive whole lines bound for the same place
        over as one text. Returns True when it stopped on the budget.
        """
        deadline = None if budget is None else self._clock() + budget
        pending: list[str] = []
        pending_key: tuple | None = None

        def flush() -> None:
            nonlocal pending_key
            if pending_key is None:
                return
            tab_key, tag, step = pending_key
            text = "".join(pending)
            pending.clear()
            pending_key = None
            if step is None:
                self._on_output(tab_key, text, tag)
            else:
                self._on_output(tab_key, _tag_lines(text, step[1]), tag, step)

        def emit(tab_key: str, text: str, tag, step) -> None:
            nonlocal pending_key
            key = (tab_key, tag, step)
            # Only onto a finished line: "Press any key" must not swallow the
            # next line into itself.
            if pending_key != key or not pending[-1].endswith("\n"):
                flush()
                pending_key = key
            pending.append(text)
            if not coalesce:
                flush()

        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                flush()
                return False
            job = self._registry.get(item[1])
            act = decode_output_item(item)
            released = self._released.get(item[1])
            if released is not None:
                if act.text is not None and act.status is None:
                    emit(released.tab_key, act.text, act.tag, None)
                elif act.status is not None:
                    flush()
                    del self._released[item[1]]
            else:
                if act.status is not None:
                    flush()
                if act.text is not None and job:
                    # Gate on the group's fixed launch size (not the live
                    # count), so the prefix doesn't vanish mid-group as
                    # siblings finish one by one. The step rides along so
                    # the tab can colour its prefix and filter to it.
                    step = None
                    if job.group_size > 1 and act.token in job.group_labels:
                        step = (act.token, job.group_labels[act.token])
                    emit(job.tab_key, act.text, act.tag, step)
                    if act.status is None:
                        note = self._take_value(job, act.token, act.text)
                        if note is not None:
                            emit(job.tab_key, note, "info", step)
                if act.status is not None:
                    flush()
                    # A completion item always carries its script id (protocol).
                    assert act.sid is not None
                    status = act.status
                    # Stop kills the process, so it exits non-zero: the user's
                    # doing, not a failure. A run that finished OK before the
                    # kill landed still counts as OK.
                    if job is not None and job.stopped and status != "ok":
                        status = STOPPED
                    self._db.mark_run_status(act.sid, status)
                    if job:
                        self.handle_step_done(job, act.sid, status, act.token)
            if deadline is not None and self._clock() >= deadline:
                flush()
                return True

    def _take_value(self, job: Job, token, text: str) -> str | None:
        """Keep what a running step's marked line passes on. Returns the note to
        show for a line that passes nothing."""
        if token not in job.group_pending:
            return None
        parsed = stepvalues.parse_line(text)
        if parsed is None:
            return None
        name, value, problem = parsed
        if problem is None and job.masker.active and credentials.MASK in value:
            problem = "it holds a secret. Give the later script that secret instead."
        if problem is not None:
            start = "" if text.endswith("\n") else "\n"
            return f"{start}  ↳ value not passed on: {problem}\n"
        job.step_set[token] = stepvalues.with_value(job.step_set.get(token, {}), name, value)
        return None

    def run_next_pipeline_step(self, job: Job) -> None:
        """Pop and launch the next step, or the whole concurrent group it leads.

        Group detection: the first popped step (the leader) starts unconditionally
        — its own trigger_mode is never consulted, which is what makes a stray
        'with' accidentally left on a first step harmless at runtime — then
        subsequent queue items are absorbed into the same group while their
        trigger_mode is TRIGGER_WITH.
        """
        if job.stopped or not job.pipeline_queue:
            return

        # Skip any leading steps whose condition doesn't hold, so a step that
        # shouldn't run never becomes a group leader.
        self._skip_unrunnable_head(job)
        if not job.pipeline_queue:
            return

        batch = [job.pipeline_queue.pop(0)]
        while job.pipeline_queue and job.pipeline_queue[0][7] == TRIGGER_WITH:
            batch.append(job.pipeline_queue.pop(0))

        values = dict(job.param_values)
        for name, value in job.step_values.items():
            values = stepvalues.with_value(values, name, value)
        job.group_values = values
        job.group_blanks = tuple(job.unset_names)
        for step in batch:
            self._expect_values(job, step)

        # Reserve every token before launching any member, so no member can
        # report done into a group that does not yet know about its siblings.
        job.group_pending = set()
        job.group_failed = False
        job.group_failed_at = None
        job.group_labels = {}
        job.group_size = len(batch)
        prepared = []
        launched_at = self._now()
        for step in batch:
            job.pipeline_step_idx += 1
            token = job.pipeline_step_idx
            job.group_pending.add(token)
            job.group_labels[token] = step[2]
            # Stamped for the whole group at once: concurrent members really do
            # start together, so they share a start time.
            job.step_started[token] = launched_at
            # Kept so a retry can relaunch this exact step under this token.
            job.step_rows[token] = step
            job.step_retries[token] = step_retries(step)
            prepared.append((token, step))

        first, last = prepared[0][0], prepared[-1][0]
        total = job.pipeline_total
        if job.group_size == 1:
            # byte-identical to the pre-concurrent-group behavior
            name = prepared[0][1][2]
            header = f"{'─' * 40}\nStep {first}/{total}:  {name}\n{'─' * 40}\n"
            status_line = f"Pipeline step {first}/{total}: {name}"
            job.name = f"{job.pipeline_name}  —  Step {first}/{total}: {name}"
        else:
            names = ", ".join(job.group_labels[t] for t, _ in prepared)
            header = (f"{'─' * 40}\nSteps {first}-{last}/{total} (concurrent):  "
                      f"{names}\n{'─' * 40}\n")
            status_line = f"Pipeline steps {first}-{last}/{total}: {job.group_size} running"
            job.name = f"{job.pipeline_name}  —  Steps {first}-{last}/{total}"
        notes = self._step_notes(job, prepared)
        if job.group_size == 1:
            header += notes[0][1] if notes else ""
        self._on_output(job.tab_key, header, "info")
        if job.group_size > 1:
            for token, note in notes:
                label = job.group_labels[token]
                self._on_output(job.tab_key, _tag_lines(note, label), "info",
                                (token, label))
        self._on_status(status_line)
        self._on_rename(job)

        if job.group_size > 1:
            for token, _step in prepared:
                self._on_step(job.tab_key, token, job.group_labels[token], STEP_RUNNING)
        for token, step in prepared:
            self._launch_step(job, token, step)

    def _step_notes(self, job: Job, prepared) -> list[tuple[int, str]]:
        """(token, note) for each step of a group that is outside the base
        folder. Said once, as the group starts: a retry does not repeat it."""
        if not self._notes_for(job.trigger):
            return []
        base = self._db.get_group_base_dir(job.group)
        out = []
        for token, step in prepared:
            path = step[3]
            work_dir = step[9] if len(step) > 9 else ""
            note = basefolder.run_note(
                basefolder.outside_parts(path, work_dir or "", base),
                path, work_dir or "", base)
            if note:
                out.append((token, note))
        return out

    def _expect_values(self, job: Job, step) -> None:
        """Note the names this step's file sets: a later step reads each as empty
        if the run never sets it."""
        for name in stepvalues.names_set(stepvalues.file_text(step[3])):
            job.unset_names = stepvalues.with_value(job.unset_names, name, "")

    def _launch_step(self, job: Job, token, step) -> None:
        """Launch one step under `token`. Also the retry path, so an attempt is
        assembled exactly the same way every time.

        Failures here are reported on the queue rather than raised, and never
        `return` out of the caller's loop — siblings in a concurrent group must
        still launch.
        """
        step_id, sid, name, path, params, interp, override, _mode = step[:8]
        # A step inherits its script's environment and working directory.
        # Shorter tuples (tests, and anything predating these columns) have
        # neither, which yields the default spec.
        env_vars = step[8] if len(step) > 8 else None
        work_dir = step[9] if len(step) > 9 else ""
        if override is not None:
            params = override
        if not Path(path).exists():
            self._queue.put(("stderr", job.job_id, f"[ERROR] File not found: {path}\n", token))
            self._queue.put(("done", job.job_id, sid, "error", "", token))
            return
        try:
            cmd = build_command(path, params, resolve_interpreter(path, interp))
        except ValueError as e:
            self._queue.put(("stderr", job.job_id, f"[ERROR] Parameter error: {e}\n", token))
            self._queue.put(("done", job.job_id, sid, "error", "", token))
            return
        secrets, problem = self._secrets_of(sid)
        if problem is not None:
            self._queue.put(("stderr", job.job_id, f"[ERROR] {problem}\n", token))
            self._queue.put(("done", job.job_id, sid, "error", "", token))
            return
        spec = _run_spec(cmd, work_dir=work_dir or "", env_vars=env_vars,
                         values=job.group_values, blank=job.group_blanks,
                         secrets=secrets)
        self._launch(job, spec, name, sid, token)

    def _skip_unrunnable_head(self, job: Job) -> None:
        """Drop leading steps whose condition doesn't hold, announcing each.

        Only the head, and only when the pipeline is about to advance: a
        step's condition depends on what has happened *so far*, so filtering
        the whole queue up front would decide an on_failure step's fate before
        the failure it exists to react to had happened.

        Skipped steps are named in the output rather than silently vanishing —
        "nothing ran and I don't know why" is the worst outcome for a
        conditional step.
        """
        while job.pipeline_queue:
            step = job.pipeline_queue[0]
            if should_run_step(step, failed=job.pipeline_failed,
                               stopping=job.pipeline_stopping):
                return
            job.pipeline_queue.pop(0)
            job.pipeline_step_idx += 1
            self._expect_values(job, step)
            self._on_output(
                job.tab_key,
                f"  ↳ skipped step {job.pipeline_step_idx}/{job.pipeline_total}: "
                f"{step[2]} ({step_run_when(step)})\n",
                "info")

    def release_launcher_step(self, job: Job, token, sid: int) -> bool:
        """Settle a launcher step that is still running, and stop waiting on it.

        Ordering is the whole point. The step is settled *first*, through the
        normal completion path, and only then marked released -- mark it before
        and handle_step_done would ignore the very call that releases it. After
        this returns, the process's real completion arrives to a token already
        in released_steps and is dropped.

        False when there was nothing to release: it exited on its own, or the
        run was stopped.
        """
        if job.stopped or token not in job.group_pending:
            return False
        self._db.mark_run_status(sid, "ok")
        self.handle_step_done(job, sid, "ok", token)
        job.released_steps.add(token)
        return True

    def release_launcher_script(self, job: Job, sid: int) -> bool:
        """Count a launcher run on its own as done while what it opened runs on.

        A launcher -- a batch file that starts a server, say -- hands its
        output to what it started, so the run never reached end-of-file and
        sat in Running for as long as that was up, though the script itself
        was "don't keep in Running". Pipeline steps were already released
        this way (release_launcher_step); a run on its own was not.

        False when there was nothing to release: it already finished, or it
        was stopped.
        """
        if (job.stopped or job.job_id in self._released
                or self._registry.get(job.job_id) is not job):
            return False
        self._released[job.job_id] = job
        self._db.mark_run_status(sid, "ok")
        self.handle_step_done(job, sid, "ok")
        return True

    def _exit_code(self, job: Job, token) -> int | None:
        """The finished step's process exit code, or None if it never launched.

        Read off the Popen handle rather than carried on the queue: the done
        item's tuple length is what distinguishes a tagged item from an
        untagged one, so appending a field there would break that detection.
        By the time this runs the worker has already called proc.wait(), and
        the queue hand-off orders that write before this read.
        """
        proc = job.processes.get(token)
        return None if proc is None else proc.returncode

    def _record(self, kind: str, **fields) -> None:
        """Append a history row. Never lets a history failure break a run."""
        try:
            self._db.record_run(kind, **fields)
        except Exception:
            _log.warning("Could not record %s run history", kind, exc_info=True)

    def handle_step_done(self, job: Job, sid: int, status: str, token=None) -> None:
        """Dispatch a finished step: advance the pipeline, or finish the job."""
        finished_at = self._now()
        secs = (finished_at - job.start_time).total_seconds()
        elapsed = _format_elapsed_secs(secs)
        exit_code = self._exit_code(job, token)
        hit = job.rule_hits.pop(token, None)
        failed_by = hit.as_dict() if hit is not None and status == "error" else None

        if job.kind == "pipeline":
            if token in job.released_steps:
                # A launcher step already counted as done; this is its process
                # finally exiting. Dropping it here is what stops the untagged
                # fallback below from consuming an unrelated pending step.
                _log.info("Ignoring late completion for released launcher step %s",
                          token)
                return
            # Recorded before group settlement, so each member of a concurrent
            # group gets its own row with its own status -- settlement rewrites
            # `status` to the group's verdict below.
            self._record(
                RUN_STEP,
                name=job.group_labels.get(token) or job.name,
                script_id=sid, pipeline_id=job.pipeline_id,
                started_at=job.step_started.get(token, job.start_time),
                finished_at=finished_at, status=status, exit_code=exit_code,
                step_index=token if isinstance(token, int) else None,
                trigger_source=SOURCE_PIPELINE, failed_by=failed_by,
                output_key=job.output_key,
            )
            job.step_failed_by[token] = failed_by
            # Retry first: a step with attempts left is relaunched under the
            # same token and stays pending, so the group has not settled and
            # nothing downstream sees a failure yet. Each attempt has already
            # recorded its own history row above.
            job.retrying.pop(token, None)
            # Not after Stop: the failure being retried is usually the kill
            # itself, and relaunching it is what kept a stopped pipeline
            # running (issue #12).
            if (status != "ok" and not job.stopped
                    and job.step_retries.get(token, 0) > 0):
                row = job.step_rows.get(token)
                if row is not None:
                    job.step_retries[token] -= 1
                    budget = step_retries(row)
                    attempt = budget - job.step_retries[token]
                    self._on_output(
                        job.tab_key,
                        f"  ↻ retry {attempt}/{budget}: "
                        f"{job.group_labels.get(token, '')}\n",
                        "info")
                    job.step_started[token] = self._now()
                    job.retrying[token] = f"{attempt}/{budget}"
                    job.step_set.pop(token, None)
                    # Lets the window show the card as retrying (issue #13).
                    self._on_rename(job)
                    if job.group_size > 1:
                        self._on_step(job.tab_key, token,
                                      job.group_labels.get(token, ""), STEP_RETRYING)
                    self._launch_step(job, token, row)
                    return

            if job.group_pending:
                if token not in job.group_pending:
                    # Defensive: an untagged/unrecognized item still has to make
                    # forward progress, or group_pending never empties and the
                    # pipeline hangs forever with no diagnostics.
                    _log.warning(
                        "Untagged step-done for pipeline job %s; guessing at a pending step",
                        job.job_id,
                    )
                    token = job.group_pending.pop()
                else:
                    job.group_pending.discard(token)
                for name, value in job.step_set.pop(token, {}).items():
                    job.step_values = stepvalues.with_value(job.step_values, name, value)
                if job.group_size > 1:
                    self._on_step(job.tab_key, token, job.group_labels.get(token, ""),
                                  STEP_OK if status == "ok" else STEP_FAILED)
                if status != "ok":
                    # Any failure arms run_when; only a 'stop' member's failure
                    # poisons the group and, with it, the run.
                    job.pipeline_failed = True
                    row = job.step_rows.get(token)
                    tolerated = row is not None and step_on_failure(row) == FAIL_CONTINUE
                    if tolerated:
                        self._on_output(
                            job.tab_key,
                            f"  ↳ {job.group_labels.get(token, 'step')} failed "
                            f"(continuing)\n", "info")
                    elif not job.group_failed:
                        job.group_failed = True
                        job.group_failed_at = token
                if job.group_pending:
                    # A sibling is still running; wait for it regardless of whether
                    # this one failed — we don't kill in-flight siblings.
                    return
                status = "error" if job.group_failed else "ok"

            if status != "ok":
                # A stop-policy failure halts normal steps, but on_failure
                # steps are exactly the ones that should still run.
                job.pipeline_failed = True
                if not job.pipeline_stopping:
                    job.pipeline_stopping = True
                    job.pipeline_failed_at = job.group_failed_at or job.pipeline_step_idx
                self._skip_unrunnable_head(job)
                if job.pipeline_queue and not job.stopped:
                    self._on_output(
                        job.tab_key,
                        "\n[Step failed — running failure steps]\n", "stderr")
                    self.run_next_pipeline_step(job)
                    return
            else:
                # Resolve conditional steps before asking "is there more?" --
                # otherwise a queue holding only skippable steps looks non-empty
                # and the job never reaches a terminal state.
                self._skip_unrunnable_head(job)
                if job.pipeline_queue:
                    self.run_next_pipeline_step(job)
                    return

            # Stopped by the user: neither passed nor failed, and nothing
            # to notify about -- they know, they pressed it.
            if job.stopped:
                job.pipeline_queue.clear()
                self._on_output(job.tab_key, "\n[Pipeline stopped]\n", "info")
                self._on_status("Pipeline stopped.")
                self._record(
                    RUN_PIPELINE, name=job.pipeline_name or job.name,
                    pipeline_id=job.pipeline_id, started_at=job.start_time,
                    finished_at=finished_at, status=STOPPED,
                    step_index=job.pipeline_step_idx, trigger_source=job.trigger,
                    output_key=job.output_key,
                )
                job.outcome = STOPPED
                self._on_finish(job)
                return
            # Terminal. The verdict is the run's, not the last step's: a
            # cleanup step succeeding after a failure must not turn the
            # pipeline green.
            if not job.pipeline_stopping:
                self._on_output(
                    job.tab_key,
                    f"\n{'━' * 60}\n"
                    f"✓  Pipeline complete  ·  {self._now().strftime('%H:%M:%S')}\n"
                    f"{'━' * 60}\n",
                    "ok",
                )
                self._on_status("Pipeline complete.")
                total = job.pipeline_total
                self._record(
                    RUN_PIPELINE, name=job.pipeline_name or job.name,
                    pipeline_id=job.pipeline_id, started_at=job.start_time,
                    finished_at=finished_at, status="ok",
                    step_index=total, trigger_source=job.trigger,
                    output_key=job.output_key,
                )
                job.outcome = "ok"
                self._on_finish(job)
                self._on_notify(
                    "RYOS — Pipeline passed",
                    f"✓  {job.pipeline_name}  ·  {total} step{'s' if total != 1 else ''}  ·  {elapsed}",
                )
            else:
                job.pipeline_queue.clear()
                self._on_output(job.tab_key, "\n[Pipeline stopped — step failed]\n", "stderr")
                self._on_status("Pipeline stopped (step failed).")
                failed_at = (job.pipeline_failed_at or job.group_failed_at
                             or job.pipeline_step_idx)
                total = job.pipeline_total
                self._record(
                    RUN_PIPELINE, name=job.pipeline_name or job.name,
                    pipeline_id=job.pipeline_id, started_at=job.start_time,
                    finished_at=finished_at, status="error",
                    step_index=failed_at, trigger_source=job.trigger,
                    output_key=job.output_key,
                )
                step_hit = job.step_failed_by.get(failed_at)
                if step_hit:
                    job.failed_by = {**step_hit, "step": failed_at}
                job.outcome = "error"
                self._on_finish(job)
                self._on_notify(
                    "RYOS — Pipeline failed",
                    f"✗  {job.pipeline_name}  ·  failed at step {failed_at}/{total}  ·  {elapsed}",
                )
        else:
            self._record(
                RUN_SCRIPT, name=job.name, script_id=sid,
                started_at=job.start_time, finished_at=finished_at,
                status=status, exit_code=exit_code, trigger_source=job.trigger,
                failed_by=failed_by, output_key=job.output_key,
            )
            job.failed_by = failed_by
            if status == "ok":
                self._on_status("Done.")
                self._on_notify("RYOS — Script passed", f"✓  {job.name}  ·  {elapsed}")
            elif status == STOPPED:
                self._on_status("Stopped.")
            else:
                self._on_status("Failed.")
                self._on_notify("RYOS — Script failed", f"✗  {job.name}  ·  {elapsed}")
            job.outcome, job.exit_code = status, exit_code
            self._on_finish(job)
