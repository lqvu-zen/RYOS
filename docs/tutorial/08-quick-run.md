# Quick Run

Quick Run runs any file in the group's folder by typing its name — no need to add it first. It's there for groups with a **base folder** (see [Groups](04-groups.md)).

## Use it

Press **Ctrl+K**, or click the **Ctrl+K** button beside the search box. The Quick Run box takes the search box's place, keeping what you had typed there; type a file name.

![Quick Run open in place of the search box: "hel" typed in it, Run and a close button beside it, and hello.py suggested below](images/08-quick-run.png)

- Matching files from the folder and its subfolders are suggested as you type. **↑ / ↓** move through them.
- **Tab** fills in the one picked and leaves room to add parameters: `hello.py --loud`.
- **Enter** (or **Run**) runs it. **Esc** closes the suggestions first, then the box; the cross closes the box. Either way the search box comes back.

A file you Quick Run is added to the group as a script, so next time it's a row you can run with one click.

## What it searches

RYOS keeps a small index of the folder so suggestions come fast. **Options → Options… → Quick Run** sets which file types it indexes, how many files at most, how many suggestions to show, and whether to suggest as you type at all.

---
[← Schedules and run history](07-schedules-and-history.md) · [Contents](README.md) · [Next: The maximised layout →](09-maximised-layout.md)
