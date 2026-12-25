# The command line

Everything so far happens in the window. RYOS can also run your scripts and pipelines **without** it: from a terminal, from Windows Task Scheduler or a git hook. The window can stay open while you do; its rows update when something started elsewhere finishes or changes.

## Running scripts

**Where it is.** In the Windows download, `ryos-cli.exe` sits next to `RYOS.exe` (`RYOS.exe` opens the window and can't print to a terminal). Run from source, it's `uv run ryos` followed by a command. The examples below use `ryos-cli`; from source, type `uv run ryos` instead.

```text
ryos-cli list                         every script and pipeline, and how to name each
ryos-cli run Tools/backup             run a script and show its output as it goes
ryos-cli run Tools/backup --preset full
ryos-cli pipeline Release/ship        run a pipeline, every step
ryos-cli history                      what has run, and who started it
ryos-cli history Tools/backup --stats how often it passes and how long it takes
```

**Naming one.** Use the name the row shows, or `group/name` when the same name is in more than one group. RYOS refuses an ambiguous name and lists the ones you might mean. `ryos-cli list` shows each one's full name and its number (`#12`), which also works.

**Parameters.** A script runs with its own parameters, unless you give a saved preset (`--preset LABEL`) or your own: `--params="--fast --verbose"`. Put the `=` in when the parameters start with a dash.

**A few more options:**

| Option | What it does |
| --- | --- |
| `--timeout 300` | Stop the run if it takes longer than 300 seconds. |
| `--json` | Print one result at the end (how it went, exit code, times, the last lines of output) instead of streaming. Handy for scripts that call RYOS. |

**How it went.** The exit code is the script's own: 0 when it passed. RYOS uses a few codes of its own, so a script that calls RYOS can tell them apart:

| Exit code | Meaning |
| --- | --- |
| 1 | The run failed with no code of its own (a failed pipeline, a script that couldn't start). |
| 124 | It ran past `--timeout` and was stopped. |
| 125 | RYOS refused: no such script, an ambiguous name, no such preset, a missing file. |
| 130 | You pressed **Ctrl+C**; the run was stopped first. |

Runs from the command line are in **Run history** like any other; its **BY** column says who started each one (You, Schedule, CLI…).

**Statistics.** `--stats` prints the figures of one script, or of one pipeline with `--pipeline`, instead of its runs: the success rate, the usual time and, for a pipeline, the step that fails most ([what they mean](07-schedules-and-history.md#look-back-at-runs)). Add `--json` to get them as one object.

```text
ryos-cli history Release/ship --pipeline --stats
Success rate: 50%, 2 of 4 finished runs
Fails most: step 2 build, 3 times
```

## Managing scripts

You can also add and change scripts without the window, by the same rules as the script dialog:

```text
ryos-cli add C:\tools\backup.py --group Tools          add a script (its name is the file name)
ryos-cli edit Tools/backup --params="--fast"           change its parameters, name, group or folder
ryos-cli preset add Tools/backup full --params="--full"
ryos-cli preset remove Tools/backup full
ryos-cli remove Tools/backup                           asks first
```

`add` takes these options:

| Option | What it does |
| --- | --- |
| `--name N` | The name you will use. Defaults to the file name. Must be unique in its group. |
| `--group G` | The group it belongs to. Groups keep the list tidy and make names unique (`Tools/backup`). |
| `--workdir DIR` | The folder it runs in. Defaults to the script's own folder. |
| `--params="..."` | The parameters it always runs with. Put the `=` in when they start with a dash. |
| `--yes` | Add it even when RYOS would ask: the file isn't there yet, or is outside the group's base folder. Without it, RYOS refuses. |

RYOS works out how to run the file (Python, PowerShell, a batch file and so on) the same way the window does. `remove` asks at the terminal first; add `--yes` to skip the question.

**Failing a run on its output.** A script can also fail when a line it prints matches a pattern, even with exit code 0:

```text
ryos-cli edit Tools/backup --fail-on="ERROR \d+"        a run printing a matching line fails
ryos-cli edit Tools/backup --no-fail-on="ERROR \d+"     take that pattern away
ryos-cli edit Tools/backup --fail-on-common on          also: error:, FAILED, Traceback
```

**Trying it out without touching your scripts.** RYOS keeps its data in `%APPDATA%\RYOS`. To experiment on a throwaway copy, point `APPDATA` at an empty folder for that terminal only — and use the right syntax for your shell, because the wrong one fails silently and RYOS then uses your real data:

| Shell | Command |
| --- | --- |
| Command Prompt | `set APPDATA=C:\Temp\ryos-test` |
| PowerShell | `$env:APPDATA = "C:\Temp\ryos-test"` (in PowerShell, `set APPDATA=...` does **not** do this) |

Check with `ryos-cli list`: a throwaway folder lists nothing. Close the terminal to go back to your real data.

**Running on a timer without the window.** RYOS's own [schedules](07-schedules-and-history.md) need the window running (in the tray is enough). To run something when RYOS is closed, point Windows Task Scheduler at `ryos-cli.exe` with `run <group/name>` as the arguments.

## AI agents (MCP)

RYOS 2.4 removed MCP: `ryos-cli mcp` no longer connects an AI agent to your scripts. It exits with code 125 and says why, so remove RYOS from the agent's MCP settings. `ryos-cli expose` was removed with it.

If you used **RYOS-windows-ai.zip** or **RYOS-agent.zip**, download **RYOS-windows.zip** instead: close the agent first, then extract it into a new folder, not over the old one. Your scripts, presets and history stay where they are, in `%APPDATA%\RYOS`.

---
[← Tips](12-tips.md) · [Contents](README.md) · [Next: Updating and rolling back →](14-updating.md)
