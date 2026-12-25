# Schedules and run history

## Run on a schedule

Right-click a script or pipeline → **Schedule…** to have RYOS run it by itself.

![The schedule dialog: Enabled (ticked), "Every N minutes" with Every 30 minutes, what to do if RYOS was closed when a run was due (Run once), the next five run times, and Remove schedule, Save and Cancel](images/07-schedule.png)

- Choose **Every N minutes**, **Every day at** a time, or **On chosen days at** a time.
- **If RYOS was closed when a run was due** decides what happens to runs missed while RYOS was closed: **Run once**, **Skip them**, or **Run every missed one**.
- **Next runs** shows when it will run, so you can check before saving.
- **Enabled** turns the schedule off without deleting it; **Remove schedule** deletes it.

A scheduled row is marked **SCHEDULED**. Schedules only run while RYOS is open — on Windows, saving one offers to start RYOS when you sign in.

## Look back at runs

Right-click → **Run history…** lists every recorded run, newest first: when, how it ended, how long it took, the exit code, and — for a pipeline — which step.

![The run history of Say hello: a summary line, then columns WHEN, STATUS, TOOK, EXIT, BY and WHAT with two runs marked ✓ OK, one by a pipeline and one by you; Clear history… and Close](images/07-history.png)

Under the summary line, RYOS says how the script or pipeline has been doing:

- **Success rate:** passed runs out of those that passed or failed. Stopped runs are left out.
- **Usual time:** how long a successful run takes (the middle one of the last 10, shown from 3). With 6 or more successful runs it also says whether it has lately been **slower**, **faster** or **steady**.
- **Fails most:** for a pipeline, the step that has failed most often. Each failed retry counts.

The figures cover the last 200 runs. A script's runs as a pipeline step are listed but not counted in them, so the success rate can speak of fewer runs than the line above it. [Maximised](09-maximised-layout.md), the same figures are also in the item's Overview.

**Clear history…** deletes this script's or pipeline's history, after asking. Old history is trimmed by itself: **Options → Options… → Output → Keep run history for (days)**.

---
[← Pipelines](06-pipelines.md) · [Contents](README.md) · [Next: Quick Run →](08-quick-run.md)
