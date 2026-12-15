# RYOS UI refresh: quieter rows, one primary action, simpler dialogs

_Drafted 2026-12-11 in a claude.ai session with Vũ, from the before/after canvas "RYOS redesign — before / after" (https://claude.ai/artifact/6EA6TLprwvPUtbANpNL69W). U2 was built in that session and merged as PR #37 (`57ed4b7`) before this plan was handed to the project's agents; the remaining steps are for the devflow coding sessions. **Not yet approved.** The version it ships in is Vũ's call; the draft assumes it lands after 2.4.0 is promoted, so the 2.4 candidate under test does not change. The secretary adds it to `docs/STATUS.md` once Vũ approves._

## Goals

1. A row says one thing loudly: what it is (a kind icon), what it is called, how it last went, and one way to run it. (U2, done in PR #37.)
2. One filled thing per area holds across the list, not only per row: ten filled green circles in a column read as noise. (U2.)
3. The header has one primary action. (U3.)
4. The list starts higher on the screen: the base-folder banner and the separate Quick Run link stop costing a row. (U4.)
5. A hidden output panel still says whether anything failed. (U5.)
6. Dialogs show the fields most scripts need and fold the rest away. (U6.)
7. The look is drawn on Qt's Fusion style, so the stylesheet no longer fights the native Windows style. (U1.)

## Decisions

| # | Question | Draft decision | Why |
|---|---|---|---|
| R1 | Run on a row | Quiet when idle: an outlined circle (`run_ring`) in the muted ink. Filled green under the pointer and on the keyboard-focused row. Retry and Stop stay filled | **Done (U2).** A failed row is the one that needs a press |
| R2 | The rail and the capital kind tag on a full row | A 28 px rounded tile with the kind's icon | **Done (U2).** Same meaning, one mark instead of two |
| R3 | The outcome word | Ends the first line in a fixed-width slot | **Done (U2).** Outcomes line up; the second line keeps its width |
| R4 | Favourite chips | Keep their filled Run | A chip exists to be pressed. **Vũ to confirm** |
| R5 | A name's own highlight colour (`label_color`) | Unchanged | The user's choice, not an outcome |
| R6 | Radius | Panels 6 px (done in U2). U1 makes text fields, drop-downs, spin boxes and dialog buttons 6 px too; quiet hover boxes stay 4 px; pills unchanged | One softer value for structure. **Vũ to confirm** |
| R7 | The header | `+ Script` becomes a split button: the main part adds a script, the arrow opens a menu with + Pipeline and + Group. The two outlined header buttons go; the File menu entries stay | One primary action (design system: one filled thing per area) |
| R8 | Group pills | All first, then the groups, then the + pill last | All is the widest scope; + belongs at the end of what it adds to |
| R9 | The base-folder banner above each group's list (GR-11) | Moves to the status bar's right end: folder icon and path, elided in the middle, the same tooltip, a click opens the same base-folder dialog; "Set a base folder…" when the group has none; nothing on Ungrouped and All | It is context, not a control, and cost a row |
| R10 | Quick Run's entry point | The bolt link beside the banner moves into the search box's right end as a quiet bolt button, tooltip "Quick Run (Ctrl+K)"; Ctrl+K opens the group's Quick Run bar. The bar itself (QR-01 to QR-11) is unchanged. Merging search and Quick Run into one box is **not** in this plan | Keeps every Quick Run behaviour; only the button moves |
| R11 | Output panel when hidden | Its header reads: Output · "N runs · M failed" (the failed part in the error ink, only when M > 0; "No runs yet" when none) · Show output. Clear and Close all show only while the panel is open | Says whether to look without opening it |
| R12 | Script dialog | Labels above fields, one column, in two groups. Main: Name, Script file (+ Browse, the base folder as a hint under it), Parameters with presets as chips under it (+ Save current), Group, Ask for a temporary parameter each run. **Advanced**, folded by default with a one-line summary: Interpreter, Working folder, Environment, Launcher, Available to agents (where offered), Fail on and the common patterns. It opens by itself when any of its fields is not at its default, or when Save is refused for one of them | Most scripts need four fields; nothing set is hidden from someone who set it |
| R13 | Pipeline editor, Options and Appearance | Out of scope; U1's radius and Fusion reach them, nothing else | Keep the plan small |

## Who does what

| Step | Who | How |
|---|---|---|
| U1 Fusion and the radius | coding session (Opus: app start-up and the smoke's teardown, step 37's crash) | `/devflow:add-feature` |
| U2 Rows | done | merged in PR #37 (`57ed4b7`) |
| U3 Header split button and pill order | coding session | `/devflow:add-feature` |
| U4 Base folder and Quick Run into the status bar and search box | coding session | `/devflow:add-feature` |
| U5 Output summary | coding session | `/devflow:add-feature` |
| U6 Script dialog | coding session (Opus: `session_smoke` and `real_data_smoke` drive this dialog by field) | `/devflow:add-feature` |
| U7 Docs, screenshots, design system | coding session | `/devflow:add-feature` (docs only); the tutorial through `ryos-tutorial-generator` |
| U8 Vũ looks on Windows | Vũ | Light, Dark and one gallery theme at 100% and 150%; normal, compact and maximised |

Every session is Sonnet 5.5 Medium unless marked. Every step runs the profile's **Verify** commands, takes the `run-ryos/driver.py` screenshots its **Done when** names, before and after, and attaches them to its report. Every step takes colour from the palette and `drawn_colors()` (no literals in `ryos/qtui/*`; a new drawn colour gets a `DRAWN_PAIRS` entry and a `DRAWN_USAGE` note in `design-system/build.py`), adds no code comments, and updates the behaviour-map rows it touches.

## Order

U2 (merged) → U1 → U3, U4, U5, U6 → U7 → U8. U3, U4 and U5 touch different parts of `shell.py` and can run in parallel tabs after U1 if each claims its step; U6 is independent of them.

## Steps

### U1 — Fusion and the radius
`ryos/qtui/main.py:91` creates the `QApplication` and never sets a style, so the stylesheet draws over the native Windows style, which still draws some controls itself (combo arrows, check boxes, scroll bars) and differs between Windows 10 and 11. Set Fusion once, before the stylesheet is applied, in one helper that `main.build`, `tests/qt_smoke.py`, `tests/session_smoke.py`, `tests/real_data_smoke.py` and `.claude/skills/run-ryos/driver.py` all call, so the tests see what users see. Then R6: text fields, drop-downs, spin boxes and dialog buttons to 6 px in `ryos/qtui/stylesheet.py`.
**Touches:** every surface; the stylesheet's arrows and ticks (`icons/chevron-*.svg`, `check-*.svg`), `check_pill_corners`, `check_stylesheet_reaches_real_widgets`, `check_disabled_button_differs`; OP-17 (minimum width).
**Done when:**
- the app, every smoke and the driver run on Fusion (a `qt_smoke` check asserts `app.style().name()`);
- `driver.py all` and `themes` before and after show no lost arrow, tick, focus ring or disabled state, in every theme;
- `qt_smoke` still deletes every widget it made (step 37's `close_down`) and passes 10 of 10 on CI;
- `radius-control` is 6 px in `design-system/build.py` and `docs/DESIGN.md`, and `build.py --check` passes.

**Needs:** —

### U2 — Rows (done)
Merged in PR #37 (`57ed4b7`): kind tile, outcome slot, quiet Run, 6 px panels, RC-37 and `qt_smoke::check_quiet_run_and_kind_tile`.

### U3 — Header split button and pill order
R7 and R8. `_build_header` in `ryos/qtui/shell.py` (around line 595) builds + Pipeline, + Group and + Script as three buttons. Make + Script a split button (a `QToolButton` with `MenuButtonPopup`, or + Script plus an attached arrow button, whichever keeps the filled look and a 24 px target) whose menu holds + Pipeline and + Group with the same handlers and labels (`pipelinesteps.ADD_PIPELINE_LABEL`). Keyboard: Tab reaches it once; the arrow opens with Alt+Down and from the menu key. The stylesheet rule that puts All last behind a gap for the + pill (`QTabBar#groupTabBar::tab:last … margin-left: 34px`) goes; All becomes the first tab and the + pill sits after the last group. Everything keyed to All's index (the tab bar, drag-and-drop onto pills, the group picker in the maximised rail, remembered tab) follows.
**Touches:** PL-01 (+ Pipeline), RC-32 (Tab order), GR-12 (All), GR-14 (drag onto a pill), FV-10, TW-21 (the rail's group picker), the header's minimum width (OP-17); surfaces W A D.
**Done when:**
- a `qt_smoke` check presses the split button's main part and each menu entry and gets the same dialogs as the File menu;
- All is tab 0 in the normal and maximised layouts; dragging a row onto each pill still lands in the right group; the + pill is after the last group and makes a group;
- PL-01, GR-12, GR-14 and TW-21 still pass, and a new row records R7 and R8;
- `driver.py main` and `workspace` screenshots before and after.

**Needs:** U1.

### U4 — Base folder and Quick Run into the status bar and search box
R9 and R10. The banner (GR-11; `qt_smoke::check_badges_banner_previews`) and the bolt toggle (`shell.py` around line 1314) leave the page. The status bar gains a right-hand label with the folder icon and the group's base folder (middle-elided, tooltip with the full path, a click opens the same dialog as the banner did); "Set a base folder…" when there is none; hidden on Ungrouped and All. The search box gains a quiet bolt button at its right end, shown only when the group can Quick Run (QR-01's condition), tooltip "Quick Run (Ctrl+K)"; Ctrl+K and the button open the group's Quick Run bar exactly as the bolt did. The status bar's message keeps its place on the left and is never covered.
**Touches:** GR-11, QR-01 to QR-08, TW-21 (the rail's Search), OP-17; surfaces W D (the maximised layout has its own pane and rail: find where the base folder shows there and keep it).
**Done when:**
- GR-11 is reworded for the status bar and its check clicks the new label;
- `check_quick_run` opens the bar from the button and from Ctrl+K, on a group with a base folder and not on one without;
- a long path elides in the middle at the window's minimum width and the status message still shows;
- `driver.py main`, `quick-run` and `workspace` before and after.

**Needs:** U1.

### U5 — Output summary
R11. `set_output_expanded` (`shell.py:775`) sets the toggle's text; the folded header also shows Clear and Close all. Folded, show "N runs · M failed" from the window's job registry (runs since start, or since Clear / Close all; the designer reuses a count that already exists rather than adding one), in `muted_fg` with the failed part in the error ink; hide Clear and Close all while folded. The words live in `ryos/outputpanel.py` beside `SHOW_OUTPUT`, unit-tested without Qt.
**Touches:** OP-07, OP-12, OP-14, OP-16 (the maximised pane has no folded panel: nothing changes there), OP-17; surfaces W.
**Done when:**
- a unit test covers the words (none, some, some failed, after Clear);
- a `qt_smoke` check runs a passing and a failing script with the panel folded and reads "2 runs · 1 failed", then Clear resets it;
- OP-07 and OP-12 still pass; a new OP row records R11;
- `driver.py output` before and after, folded and open.

**Needs:** U1.

### U6 — Script dialog
R12. `ScriptDialog` (`ryos/qtui/scriptdialog.py`) is one `QFormLayout` of about fifteen rows (lines 61–153), with an always-visible presets list and Use / Edit / Remove buttons. Rebuild the layout only: the same fields, object names, `form()` / `check()` / `save()`, and hooks (`_ask_text`, `_ask_file`, `_ask_dir`, `run_dialog`), so `session_smoke`, `real_data_smoke` and every `check_script_dialog` case keep driving it. Labels above fields; presets become chips under Parameters (a click uses one, its menu edits and removes, + Save current adds); Advanced is a fold with a one-line summary ("Interpreter auto · base folder · inherits environment · agents off") built by a pure function in `ryos/scriptform.py`. Advanced opens by itself when any of its fields differs from the default, and when `check()` refuses a field inside it (`_go_to_bad_pattern` opens it first). The windows build hides Available to agents as today.
**Touches:** the script dialog's rows in `docs/BEHAVIOUR.md` (add and edit, presets RC-33 and RC-34 as seen from the dialog, failure patterns from 2.4 step 17, environment and working folder, Available to agents, launcher); surfaces W · Sc; variants windows and windows-ai.
**Done when:**
- a unit test covers the summary text and "opens by itself" for each Advanced field;
- `check_script_dialog`, `session_smoke` and `real_data_smoke --db` on a copy pass unchanged, or change only where a field moved;
- adding, using, editing and removing a preset works from the chips, with a `qt_smoke` check;
- a bad failure pattern opens Advanced and focuses the field;
- `driver.py dialogs` before and after, for a new script, an existing one with everything set, and the windows variant.

**Needs:** U1 (the 6 px fields).

### U7 — Docs, screenshots, design system
`docs/DESIGN.md` (header, pills, status bar, output summary, dialog), `design-system/project/README.md` and `build.py` (any new drawn colour or size; `--check`), the tutorial pages and images through `ryos-tutorial-generator` (the pages showing the header, the banner, Quick Run, the output panel and the script dialog), the README's main image, and `docs/ARCHITECTURE.md` where a pure module gained a function.
**Done when:** `build.py --check` passes; every tutorial image that shows a changed surface is regenerated; the README's image is the new main window.

**Needs:** U3, U4, U5, U6.

### U8 — Vũ looks on Windows
The sessions render off screen on Linux, without Segoe UI and at one scale. Vũ runs the branch on his PC (throwaway data, second screen) in Light, Dark and one gallery theme at 100% and 150%, normal, compact and maximised, and notes anything that only shows there (font weight, 1 px rings, corners at 150%).
**Done when:** Vũ's notes are new steps, or "none".

**Needs:** U7.

## Status

| Step | State | Commit |
|---|---|---|
| U1 | not started | |
| U2 | done (PR #37) | `57ed4b7` |
| U3 | not started | |
| U4 | not started | |
| U5 | not started | |
| U6 | not started | |
| U7 | not started | |
| U8 | not started | |
