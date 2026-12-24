# Adding a script

A *script* is any file you can run: Python (`.py`), batch (`.bat`, `.cmd`), PowerShell (`.ps1`), shell (`.sh`), JavaScript, and more. Add it once and it's a row you can run with one click.

## The quickest way: drop files in

Drag one or more script files from File Explorer onto the RYOS window. Each becomes a script in the group on screen, named after the file, with the right interpreter picked for you. If the group has a folder, files from outside it are skipped and RYOS says which.

## With the dialog

Click the **+ Script** part of the header button (or **File → New Script…**). Fill in the dialog and click **Save**.

![The script dialog filled in, one column with labels above the fields: Name "Backup notes", Script file "backup.py" with Browse… and the base folder beneath, Parameters "--full" with + Preset, Group "Samples", the option to ask for a temporary parameter, a closed Advanced part reading "Nothing set", and Save and Cancel](images/02-add-script-dialog.png)

| Field | What to enter |
| --- | --- |
| **Name** | What the row shows, e.g. *Backup notes*. |
| **Script file** | The script file. Type it or click **Browse…**. In a group with a base folder, the folder is shown beneath and the path is relative to it. |
| **Parameters** | *(optional)* Arguments to pass on every run. See [Parameters and presets](05-parameters-and-presets.md). |
| **+ Preset** and the chips | *(optional)* Saved sets of parameters to pick from, shown as chips under **Parameters**. |
| **Group** | Which group the script belongs to. |
| **Ask for a temporary parameter on each run** | RYOS asks for extra arguments every time you run it. |

The rest is under **Advanced**, which you open by clicking its name. Closed, it says in one line what is set, or **Nothing set**; it is already open for a script that has something set there.

| Under Advanced | What to enter |
| --- | --- |
| **Interpreter** | *(optional)* Leave blank and RYOS picks one from the file's extension. |
| **Working folder** | *(optional)* The folder it runs in. Blank means the script's own folder. |
| **Environment** | *(optional)* Extra variables, one `KEY=value` per line. |
| **Launcher** | For a script that opens an app or project and leaves it running: RYOS doesn't keep it in the Running list. |
| **Available to agents** | Lets an AI agent connected to RYOS run it. Off unless you tick it. Only in downloads with AI agents. See [The command line and AI agents](13-command-line-and-agents.md). |
| **Failure patterns** | *(optional)* One regular expression per line. A run whose output has a matching line fails, even with exit code 0. |
| **Also use the common patterns** | Also fail a run on `error:`, `FAILED` or `Traceback`. |

![The same dialog for a script with presets, with Advanced open: Interpreter, Working folder, Environment, Launcher, Available to agents, Failure patterns and the common patterns box](images/05-script-presets.png)

To change a script later, point at its row and click the pencil, or right-click it and choose **Edit…**. The same dialog has a **Delete** button at the bottom left.

---
[← The main window](01-main-window.md) · [Contents](README.md) · [Next: Running a script →](03-running-and-output.md)
