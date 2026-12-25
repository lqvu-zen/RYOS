# Window layout

The main window has two layouts: the single list (normal rows or compact rows, group pills, the output panel underneath), and, when maximised or full screen, the list beside the detail pane with the rail and the Activity bar. Widgets are lent from one layout to the other rather than duplicated. Read this before changing anything that is shown in both layouts, that moves when the window is maximised, or that pops up over the window.

## Flow

1. **When the layout switches.** [`MainWindow.changeEvent`](../../ryos/qtui/shell.py) defers [`MainWindow.sync_layout`](../../ryos/qtui/shell.py) to the next turn on any window-state change that is not a minimise. `sync_layout` asks the pure rule [`use_workspace`](../../ryos/detail.py) (maximised or full screen, and the `workspace_when_maximized` setting) and calls [`MainWindow.set_workspace`](../../ryos/qtui/shell.py).
2. **What moves.** `set_workspace` shows the [`Rail`](../../ryos/qtui/rail.py), the Activity bar and the group picker, and hides the group pills. It lends the output panel to the detail pane's Output tab ([`DetailPane.attach_output`](../../ryos/qtui/detail.py)) and the running list to the Activity bar ([`ActivityPanel.host_running`](../../ryos/qtui/activity.py) / `release_running`). Switching back returns both to the main column and restores whether the output panel was expanded.
3. **Rows are rebuilt.** Beside the pane the list's rows are compact, so `set_workspace` reloads the list after every switch.
4. **What the pane says** comes from the pure module `detail`: [`RAIL`](../../ryos/detail.py), [`TABS`](../../ryos/detail.py), [`tab_when_run_starts`](../../ryos/detail.py), [`step_cards`](../../ryos/detail.py), [`last_run_lines`](../../ryos/detail.py), the facts and the Run/Retry label. The statistics facts come from [`facts`](../../ryos/stats.py) through the window's `stats_facts` ([`MainWindow._stats_facts_of`](../../ryos/qtui/shell.py)). The Activity bar's contents come from [`up_next`](../../ryos/activity.py) and [`recent`](../../ryos/activity.py); [`running_line`](../../ryos/detail.py) words the pane's live line and [`summary`](../../ryos/activity.py)`(left=)` the status bar's time left. Command-line runs ([`MainWindow._all_runs`](../../ryos/qtui/shell.py)) count in the status line and take the pane's line when the window has no run of the item itself; there, and on their row, [`note`](../../ryos/liveruns.py) adds "CLI" and how long the run has been quiet. In the Activity bar only a command-line run's row rearranges itself ([`RunningRow`](../../ryos/qtui/running.py)): the name across the row, the time under it. The estimate ticks from `RunningSection.ticked`, the one 1 s clock (it also drives the status line, the pane line and the tray tooltip), and moves with the Running list lent to the Activity bar.
5. **Sections** (Favorites, Pipelines, Scripts) and their collapse state come from [`split`](../../ryos/sections.py) and [`CollapseState`](../../ryos/sections.py), in both layouts.
6. **Tray and restore.** [`MainWindow.hide_to_tray`](../../ryos/qtui/shell.py) remembers whether the window was maximised; [`restore_maximized`](../../ryos/traypolicy.py) decides whether it comes back maximised, including on a second launch.

## Invariants

- **One widget, lent, never two copies.** The output panel and the running list exist once. The detail pane's buttons press the chosen row's own buttons, so the two layouts cannot drift.
- **Only the window state switches the layout.** A window dragged wide keeps the single list, so resizing never swaps the layout under the pointer.
- **A switch always rebuilds the rows.** Compact rows left in place kept their hover previews beside the pane (2.4 step 41, defect A).
- **Nothing pops up over a modal.** [`HoverPreview._show`](../../ryos/qtui/widgets.py) does nothing while a modal dialog or a popup is up.
- **A run of something else never moves the pane.** `tab_when_run_starts` opens Output only for the chosen item's run, so a schedule firing in the background does not pull the view away.
- **A rule lives in the pure modules** (`detail`, `sections`, `activity`, `traypolicy`), tested in `tests/test_ryos.py`; the `qtui` side only draws it.

## Recipe

**Something new that shows in both layouts:** put its rule and wording in the pure module (`ryos/detail.py`, `ryos/sections.py` or `ryos/activity.py`) with a test in `tests/test_ryos.py`; draw it in `ryos/qtui/`; if it must move between layouts, lend it in [`MainWindow.set_workspace`](../../ryos/qtui/shell.py) in both branches. Check it on every surface `docs/BEHAVIOUR.md` lists (normal and compact rows, favourite chips, the All tab, the detail pane, select mode), and add or extend a `qt_smoke` check such as `check_maximised_layout`.

**A new place on the rail:** add it to [`RAIL`](../../ryos/detail.py) and handle its key in [`MainWindow.go_to`](../../ryos/qtui/shell.py).

## Gotchas

- **Switching from inside the state change fights the window manager.** `changeEvent` defers both `sync_layout` and the tray hide with `QTimer.singleShot(0, ...)`.
- **A hidden widget can still take clicks.** `HoverPreview` is a `QObject`, not a `QWidget`: as a widget it was an invisible child in the card's corner that ate a favourite chip's Run button and every compact row's star.
- **The maximised hang (#33, #35) was never reproduced.** `set_workspace`, `run_dialog`, popups and card drags log at INFO; a new report starts from those log lines.

## Flagged / unverified

- Nothing flagged.
