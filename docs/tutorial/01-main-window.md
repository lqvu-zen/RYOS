# The main window

Everything in RYOS happens in one window. Here it is with the **Samples** group open, from top to bottom.

![The RYOS window: a dark header with File, Options and Help and one + Script split button; a search box with Ctrl+K beside it; the All, Samples, Tools and + group pills; a Favorites strip; a Pipelines panel and a Scripts panel, each row with an outlined round Run button; the Output bar; and the status bar with the group's folder](images/01-main-window.png)

## The header

The dark bar at the top holds the menus and the button that makes new things:

| Control | What it does |
| --- | --- |
| **File** | New script, pipeline or group; import and export; exit. |
| **Options** | Settings, appearance, start with Windows, select mode, Delete All. |
| **Help** | Check for updates. |
| **+ Script** | Add a script. The blue button, and the one you'll use first. The arrow beside it offers **+ Pipeline** (several scripts run in order) and **+ Group** (to keep related scripts together). |

## Search and groups

Type in the search box to show only what matches; the count of matches appears beside the box. It reads **Search, or type to quick-run…** in a group with a base folder, where **Ctrl+K** (or the **Ctrl+K** button beside the box) opens [Quick Run](08-quick-run.md), and **Search scripts and pipelines…** otherwise.

Below it are your **groups**, drawn as pills. The dark pill is the group on screen; click another to switch. **All**, the first pill, shows every group at once, and the dashed **+** at the end makes a new group. See [Groups](04-groups.md).

At the right of the status bar, along the bottom of the window, is the group's **folder**; click it to change it.

## Favorites, pipelines and scripts

The rest of the window is the group's things to run, in three sections. Click a section's **▾** heading to fold it away.

- **FAVORITES** — a strip of small pills for the things you run most, each with its own play button.
- **PIPELINES** — scripts chained together, each with a purple tile showing linked steps.
- **SCRIPTS** — your scripts, each with a tile showing a file, coloured by its kind (Python, batch, PowerShell…).

Each row shows the name, the file (or a pipeline's steps) and, once it has run, how the last run went: **● OK** or **● Failed**. On the right is the round play button that runs it: an outlined circle that fills green under the pointer.

## A row's other buttons

A row shows only its play button (and a gold star if it's a favorite) until you point at it. Then its other buttons appear beside Run:

![Three script rows; the pointer is over Flaky, which shows a pencil, a run-with-parameters icon and an empty star beside its Run button, which is filled green. Say hello, a favorite, shows its gold star](images/01-rows-hover.png)

| Button | What it does |
| --- | --- |
| Pencil | Edit the script. |
| Play with a plus | Run with different parameters, just this once or saved. |
| Star | Add to or remove from Favorites (gold when it is one). |
| Play | Run it. It is an outlined circle that fills green under the pointer. After a failed run it turns red with a circular arrow: press it to try again. |

**Right-click** a row for everything else: edit, run with parameters, favorites, a highlight colour for the name, moving it up or down, schedule, run history, clone, copy to another group and delete.

![The right-click menu of a script: Edit…, Run with parameters…, Remove from favorites, Highlight, Move to top, Move up, Move down, Schedule…, Run history…, Clone, Copy (Ctrl+C), Copy to and Delete](images/01-row-menu.png)

## The Output bar

Just above the status bar is the **Output** bar. It stays folded until you want it, counting the runs and failures while folded; see [Running a script and reading its output](03-running-and-output.md).

---
[Contents](README.md) · [Next: Adding a script →](02-adding-a-script.md)
