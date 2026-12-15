# RYOS UI refresh: quieter rows, one primary action, simpler dialogs

_Drafted 2026-12-11 in a claude.ai session with Vũ, from the before/after canvas "RYOS redesign — before / after" (https://claude.ai/artifact/6EA6TLprwvPUtbANpNL69W). Not yet approved. The version it ships in is Vũ's call; the draft assumes it lands after 2.4.0 is promoted, so the 2.4 candidate under test does not change under the tester._

_2026-12-15: Vũ put the UI refresh in 2.4, ahead of the rest (was `ui-refresh.md`). This file is now the brief for `release-2.4.0.md` steps 45–49; U2 landed in `57ed4b7` (PR #37). Progress is tracked in that plan's Status table, not below._

## Goals

1. A row says one thing loudly: what it is (a kind icon), what it is called, how it last went, and one way to run it. Today the rail, the capital kind tag, a filled green Run on every row and the outcome word all compete.
2. One filled thing per area holds across the list, not only per row: ten filled green circles in a column read as noise.
3. The header has one primary action.
4. Dialogs show the fields most scripts need and fold the rest away.
5. The look is drawn on Qt's Fusion style, so the stylesheet no longer fights the native Windows style.

## Decisions

| # | Question | Draft decision | Why |
|---|---|---|---|
| R1 | Run on a row | Quiet when idle: an outlined circle in the muted ink. Filled green under the pointer and on the keyboard-focused row. Retry (after a failure) and Stop (own run going) stay filled | A failed row is the one that needs a press; the design system's "failure is shown on the control that fixes it" still holds |
| R2 | The rail and the capital kind tag on a full row | Replaced by a 28 px rounded tile with the kind's icon: script tiles on `accent_wash` in the script tag's ink, pipeline tiles on `pipe_wash` in `pipe_accent`'s ink. The kind word moves to the tile's tooltip and accessible name | Same meaning, one mark instead of two; frees the first line for the name |
| R3 | The outcome word | In a right-aligned column of fixed width just before the buttons, on every full row, kept even when empty, as compact rows already do (#10) | Outcomes line up down the list |
| R4 | Compact rows and favourite chips | Compact rows follow R1. Chips keep their filled Run | A chip exists to be pressed |
| R5 | A name's own highlight colour (`label_color`) | Unchanged | It is the user's choice, not an outcome |
| R6 | Radius | `radius-card` and `radius-control` become 6 px; pills unchanged | The softer corner of the canvas; one value for structure |
| R7 | The header | `+ Script` becomes a split button: the main part adds a script, the arrow opens + Pipeline and + Group | One primary action (design system: one filled thing per area) |
| R8 | Group pills | All first, the groups, then + last | All is the widest scope; + belongs at the end of what it adds to |
| R9 | The base-folder line above the list | Moves into the status bar's right end | It is context, not a control, and cost a row |
| R10 | Quick Run | The search box offers it (placeholder "Search, or type to quick-run…", a `Ctrl K` hint); the separate link goes | One box to type in |
| R11 | Output panel when hidden | One line: Output, how many runs and how many failed, Show | Says whether to look without opening it |
| R12 | Script dialog | Labels above fields, one column: Name, Script file (+ Browse), Parameters with presets as chips under it, Group, Ask each run. Interpreter, working folder, environment and agent access fold into Advanced, which shows a one-line summary when closed | Most scripts need four fields |

Open questions for Vũ: R4 (chips), R6 (6 px), and which release. Answered: R1–R5 shipped as drafted in U2 (`57ed4b7`, merged by Vũ); R6–R12 approved as drafted 2026-12-15 14:53; release 2.4.

## Steps

### U1 — Fusion and the radius

- `ryos/qtui/main.py`: `QApplication.setStyle("Fusion")` before the stylesheet is applied; the window built by tests gets the same through the shared builder.
- `ryos/qtui/stylesheet.py`: 4 px and 3 px structure radii become 6 px.
- Docs: `docs/DESIGN.md` radius tokens; `design-system/project/README.md` and `build.py --check`.
- Verify: the profile's commands; `driver.py all` before and after, every theme.

### U2 — Rows (R1–R5)

- `ryos/cardstyle.py`: the idle Run spec gains a quiet variant (`btn_run_quiet`: transparent, `control_edge` ring, `muted_fg` icon) used when the row is neither hovered nor focused.
- `ryos/qtui/cards.py`: the kind tile on full rows (script and pipeline), the outcome column, Run restyled on hover and keyboard focus.
- `ryos/qtui/stylesheet.py`: the rail rules go; the tile's style.
- `ryos/qtui/icons.py`: `file-code` and `workflow` shapes.
- `docs/BEHAVIOUR.md`: the row entries that name the rail or a filled Run; tests that pin them.

### U3 — Header, pills, base folder, Quick Run (R7–R10)

- `ryos/qtui/shell.py`: the split button, pill order, status-bar folder, search placeholder and `Ctrl+K`.
- Tests: the header, `newGroupPill`, Quick Run entry points.

### U4 — Output summary (R11)

- `ryos/qtui/outputpanel` side of `shell.py`: the collapsed bar's summary from the jobs registry.

### U5 — Script dialog (R12)

- `ryos/qtui/scriptdialog.py`, `ryos/scriptform.py`: the layout, preset chips, the Advanced fold and its summary.
- `tests/session_smoke.py` drives the dialog by field: keep its hooks working.

### U6 — Docs and screenshots

- `docs/DESIGN.md`, the design system (`build.py`), tutorial screenshots through `ryos-tutorial-generator`, README image.

## Status

| Step | State | Commit |
|---|---|---|
| U1 | not started | |
| U2 | implemented on branch `ui-refresh`, verify green; waiting for Vũ's yes to commit | |
| U3 | not started | |
| U4 | not started | |
| U5 | not started | |
| U6 | not started | |
