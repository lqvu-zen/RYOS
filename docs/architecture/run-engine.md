# Run engine

How a script or pipeline run goes from a click, a schedule or `ryos-cli run` to a subprocess, and how its output and verdict come back. One engine serves the window and the command line; what differs between them is passed in. Read this before touching launching, stopping, pipeline sequencing, the output queue or how output reaches a tab.

## Flow

1. **A host owns the engine.** [`JobHost`](../../ryos/jobhost.py) holds the [`JobRegistry`](../../ryos/jobs.py), one `queue.Queue` and the [`JobController`](../../ryos/job_controller.py). The window wraps it in [`JobBridge`](../../ryos/qtui/jobs.py) (a `QTimer` for the pump and another for schedules, `QTimer.singleShot` as `call_later`); [`HeadlessRunner`](../../ryos/headless.py) drives it for the CLI.
2. **Planning.** [`JobHost.run_script`](../../ryos/jobhost.py) and [`JobHost.run_pipeline`](../../ryos/jobhost.py) ask the controller to plan (`plan_script`, `plan_pipeline`: the job cap, a missing file, the interpreter, the owning group). A refusal goes back through `on_refusal`; nothing is registered. After planning, the host reads the item's usual duration ([`estimate.for_item`](../../ryos/estimate.py), one `LIMIT 10` query per start) and passes it to `new_job`, so `Job.usual_seconds` is set before `on_started` fires. `Job.output_key` goes in the same way: the name the run's output is saved under, made at start because `runs` rows are written only at completion, and None when the option is off or the database has no `runs_dir`.
3. **Launching.** [`JobHost._launch`](../../ryos/jobhost.py) marks the run in the database, compiles the script's failure rules (none for a launcher), and starts a daemon thread on [`run_subprocess`](../../ryos/runner.py). A launcher (a script marked detached) is released after `launcher_release_seconds` through `call_later`.
4. **The worker** starts the process, reads its combined output line by line, feeds each line to the failure-pattern [`Watch`](../../ryos/failurepatterns.py), which marks lines its rules match as `error_line` (and, with the common set ticked, common warning lines as `warning_line`), and puts small tuples on the queue. The marking happens under the step's stream lock, before the line is queued or logged; the window only draws the tag. It never touches the controller's state or a widget.
5. **Draining.** The host calls [`JobHost.pump`](../../ryos/jobhost.py) every `PUMP_MS`; [`JobController.pump`](../../ryos/job_controller.py) decodes each item with [`decode_output_item`](../../ryos/runner.py) into an [`OutputAction`](../../ryos/runner.py) and calls the host's callbacks. The window passes `PUMP_BUDGET` and `coalesce=True`; headless hosts drain everything. Text goes through [`JobHost._output`](../../ryos/jobhost.py), which writes it to the run's [`RunOutput`](../../ryos/runoutput.py) and then calls the host's callback; the end of each pump flushes the files and closes those whose job can send no more.
6. **Completion.** [`JobController.handle_step_done`](../../ryos/job_controller.py) records the run, settles the step and decides what is next; for a pipeline it calls [`JobController.run_next_pipeline_step`](../../ryos/job_controller.py). When the job ends, [`JobHost._finish`](../../ryos/jobhost.py) unregisters it, closes its output file and tells the host.
7. **Schedules** use the same launch path: [`JobHost.run_due_schedules`](../../ryos/jobhost.py) calls `schedule_runner.run_due` with the host's capacity and running checks.

## Invariants

- **Only the pumping thread touches the controller.** The worker threads only `put` on the queue. A launcher release, a timer or anything else that needs the controller goes through `call_later`, which runs on the pumping thread. A widget touched from a worker crashes Qt; the controller touched from a timer thread races the pump.
- **A finished job is unregistered.** `_finish` removes it before telling the host. A job left registered still counts toward the cap and still looks running to a schedule, which then never fires again.
- **Only the pumping thread writes run files, and saving never breaks a run.** One writer per file is why there is no lock. [`RunOutput`](../../ryos/runoutput.py) never raises: its first failure is one warning, and that run saves nothing more.
- **Every history row of a run carries its `output_key`**: each step attempt, retries and parallel steps included, and the pipeline's own row. A row written without it lets [`ScriptDB._delete_runs`](../../ryos/db.py) remove a file the row still stands for. A key whose file is gone is legal.
- **Process handles live in `Job.processes`** (`step_token -> Popen`), because a pipeline can have several steps in flight. Stopping ([`JobHost.stop_job`](../../ryos/jobhost.py)) sets `stopped`, clears the pipeline queue and calls [`terminate_tree`](../../ryos/runner.py) on every `job.active_processes()`. The job stays registered until it really finishes, which is when STOPPED is recorded. `Job.current_process` is for the single-step path only.
- **`run_when` is evaluated at the head of the queue, not up front.** Evaluating the whole queue in advance drops an `on_failure` cleanup step before the failure it exists for.
- **Two flags, not one.** `pipeline_failed` (something failed) and `pipeline_stopping` (the run is winding down) are separate, so a cleanup step still runs after a failure.
- **The queue is settled before asking "is there more?".** Skipping every remaining step must still reach a terminal state, or the job hangs in Running.
- **A released launcher settles first, then is remembered.** [`JobController.release_launcher_step`](../../ryos/job_controller.py) settles the step through the normal completion path and then records its token in `job.released_steps`; a late real completion for a released token is ignored.
- **The queue protocol is fixed tuples keyed by their first element** (`stdout`, `error_line`, `warning_line`, `stderr`, `done`, `done_tag`). `error_line` and `warning_line` have `stdout`'s shape and differ only in the tag they decode to; a script with no rules and the common set off produces only `stdout`. The failure-pattern hit that decides the outcome still travels on the job (`job.rule_hits`), not on the queue.

## Recipe

**A new kind of output line or step event:** add the tuple in [`run_subprocess`](../../ryos/runner.py), its decoding in [`decode_output_item`](../../ryos/runner.py) and its field on [`OutputAction`](../../ryos/runner.py); handle it in [`JobController.pump`](../../ryos/job_controller.py) through an existing callback where one fits; test the decoding in `tests/test_ryos.py` and the path end to end in `tests/test_headless.py`.

**A new host callback:** add it to [`JobHost`](../../ryos/jobhost.py)'s constructor with the `_ignore` default, pass it into the controller, and wire it in [`JobBridge`](../../ryos/qtui/jobs.py) as a signal. Headless hosts keep the default unless they need it.

**A new pipeline step policy:** it lives in [`JobController.handle_step_done`](../../ryos/job_controller.py) and [`JobController.run_next_pipeline_step`](../../ryos/job_controller.py); a stored column needs a migration (`_MIGRATIONS` in `ryos/db.py`) and a pinned row width. Guard it with a case in `tests/test_ryos.py` and a pipeline row in `docs/BEHAVIOUR.md` §6.

## Gotchas

- **`run_subprocess`'s keyword arguments.** `log_output` comes before `step_token` positionally; passing the token positionally silently turns on run logging and loses the token. `_launch` passes both by keyword.
- **An unbudgeted drain freezes the window.** A step printing faster than a tab can draw held the event loop until it went quiet (issue #29a). The window's pump must keep its budget and coalescing; only headless hosts drain everything.
- **A launcher waited on stalls a pipeline** (issue #5), or leaves a lone launcher in Running for as long as what it opened stays up. That is why launchers are released on a timer.
- **`on_started` fires inside `new_job`.** Anything a started row draws (the Running row's estimate line, its height) must already be on the job at construction, so `usual_seconds` goes in through `new_job` and not afterwards.
- **A released launcher script writes after it finished.** `_finish` closes its file, but its entry stays while [`JobController.is_live`](../../ryos/job_controller.py) says output may come, and the next text reopens the file. A launcher step whose pipeline has ended is not live: its later output reaches neither the tab nor the file.
- **`_finish` must close the file itself.** The CLI may never pump again after the run it waited for, so leaving the close to the next pump would leave the file over its cap.
- **A scheduled refusal must not open a dialog.** Nobody clicked anything; `_launch_scheduled` sends refusals to the status line.

## Flagged / unverified

- The order inside `JobController.handle_step_done` (record, settle, then decide) is taken from `docs/ARCHITECTURE.md` and the function's role, not traced line by line.
