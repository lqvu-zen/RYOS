# Running a script and reading its output

## Run it

Click the round play button on a row. While it runs, it appears in the **Running** list just above the Output bar, with the time it started, how long it has been going, and a **Stop** button.

![The window while "Count a minute" runs: a Running row at the bottom shows its name, start time, elapsed seconds and a Stop button](images/03-running.png)

Several scripts can run at once. **Stop** ends one early. While a script or pipeline is running, its own play button turns into a dark red **Stop** too — pressing it again stops that run rather than starting a second copy. (To run a second copy on purpose, use **Run with parameters…** from its right-click menu.) A script that is only running as one step of a pipeline keeps its play button: stopping it there would stop the pipeline.

## See how it went

When a run ends, the row says how it went: **● OK**, or **● Failed** with its Run button turned red and showing a circular arrow. Press it to run again.

![The window after three runs: Say hello shows ● OK, Always fails shows ● Failed and a red retry button, Count a minute shows ● Stopped, and the Output bar reads "Output · 3 runs · 1 failed"](images/03-outcomes.png)

## Read the output

Click **Show output** at the bottom to open the output panel. While it is folded, its bar counts the runs and how many failed, such as **Output · 3 runs · 1 failed** (a run you stopped isn't a failure).

![The output panel opened under the list: Find and Errors only, pill tabs for All, Always fails, Say hello and Count a minute, and the dark output with the programs' text and the exit codes](images/03-output.png)

- **A tab per run**, named after the script, and **All**, which shows every run together. The newest run's tab comes first, right after **All**, and the tab you are reading stays where it is. Click a tab's cross to close it; right-click a tab to **Copy** its text, **Save** it to a file, or **Close** it.
- **Colours**: what the script prints is light grey, its error output is red, and RYOS's own lines (a step starting, the exit code) are blue and green.
- **Find** highlights matches; press **Enter** for the next one and **Shift+Enter** for the previous. **Errors only** hides everything but the red lines.
- **Clear** empties the tab in front. **Close all** closes every finished tab.
- **Hide output** folds the panel away again.

The line at the very bottom of the window says what RYOS last did: *Ready*, *Done*, *Failed*, *Stopped*.

> In **Options → Options… → Output** you can have the panel open by itself when a run starts, clear the All tab between runs, and get a notification when a run finishes.

---
[← Adding a script](02-adding-a-script.md) · [Contents](README.md) · [Next: Groups →](04-groups.md)
