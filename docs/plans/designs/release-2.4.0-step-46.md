# Plan: step 46 (UI refresh U3)

I built the risky mechanics on a scratch copy of the package (offscreen, real Segoe UI) at `C:\Users\Admin\AppData\Local\Temp\claude\s\166184224961\scratchpad\proto46`. That covered pill overflow, the split button, the status-bar folder width and the Ctrl+K shortcut. No tracked file was changed. The Quick Run swap in the search row is designed, not prototyped.

## Compact plan

- **Palette and type:** existing theme roles only. Body text is 10pt and captions 9pt.
- **Boldness:** the one filled thing in the header is `+ Script ▾`. Everything else stays quiet.
- **Pills:** All, groups, Ungrouped, then the dashed `+`.
- **One box to type in:** the search row. Ctrl+K, or a click on the `Ctrl+K` hint at its right end, swaps that row for the existing Quick Run bar in the same place, carrying the typed text over. Esc swaps back.
- **Quick Run bar:** `QuickRunBar` keeps its own entry, suggestions and key rules. All QR rows, the `quick_run_bars` test hooks and `.claude/skills/run-ryos/driver.py` keep working.

## Root causes the change targets

- **Pill order:** `_add_all_tab` appends All, and both the stylesheet's `tab:last` margin and `_place_trailing` assume All is last.
- **`+` covers the scroll arrows today:** at 480 px with 9 groups, `+` sits at x=424 over the arrows at 421–452. Putting `+` at the end of the bar and clamping it then covers a pill instead. The fix is to keep `+` outside the bar's own width.
- **All starts scrolled out of view:** the tab bar lays out before the window has its width, so with All first and many groups, All is scrolled off on the left at launch. The bar must re-scroll on resize.

## Files and functions

### `ryos/sections.py`
- `SEARCH_HINT = "Search scripts and pipelines…"` and `QUICK_RUN_HINT = "Search, or type to quick-run…"` (R10's approved wording).
- `search_placeholder(quick_run: bool) -> str` picks one of them.

### `ryos/qtui/dragdrop.py`, `GroupTabBar`
Prototyped as `pills3.py`.
- `set_trailing(widget)`: reparent the widget to the bar's `QTabWidget` (`self.parentWidget()`; `setTabBar` already runs first), install `self` as event filter on it, show, then place.
- New `eventFilter`: when the tab widget resizes, set the bar's maximum width to `event.size().width() - widget.width() - TRAILING_GAP`. Return `super().eventFilter(...)`.
- `_place_trailing`: `x = geometry().right() + 1 + TRAILING_GAP`; y is centred in `height() - TAB_BOTTOM_MARGIN`.
- `resizeEvent`: super, then re-scroll, then place. Re-scroll means: with the bar's signals blocked and `currentIndex() > 0`, `setCurrentIndex(0)` and then back to the current index.
- New `moveEvent` (super, then place), `showEvent` and `hideEvent`. The last two show and hide the `+` with the bar, because it is no longer the bar's child and must disappear when maximised.
- Delete the `sizeHint` and `tabLayoutChange` overrides.

### `ryos/qtui/quickrun.py`, `QuickRunBar`
- New `opened = Signal()`.
- `open(self, text: str = "")`: set the entry to `text`, show, focus, start the index as now, call `refresh()` if there is text, emit `opened`.
- `close_bar()`: hide suggestions, emit `closed`, then hide. Emitting first lets the window see whether the bar held focus.
- Contents margins become `0,0,0,0`, so its box lines up with the search box it replaces.

### `ryos/qtui/shell.py`

**Constants and state**
- Drop `SEARCH_PLACEHOLDER`.
- Replace `group_banners` with `group_base_dirs: dict[str, str]`, filled in `set_cards` for every group, Ungrouped included.

**`_build_header`**
- Remove `add_pipeline_button` and `add_group_button`.
- Add container `QWidget#addSplit` (vertical policy Fixed, HBox margins 0, spacing 1). It holds `add_script_button` (still `#primary`) and `add_more_button = IconButton("chevron-down", size=14)`, object name `addMore`, vertical policy Minimum so both halves have equal height.
- Tooltip and accessible name of the arrow: "Add a pipeline or a group".

**`_tint_add_more()`**
- `set_colors(primary_fg, primary_hover_fg)` from `drawn_colors`. Call it from `_build_header` and from `apply_palette`.

**`_show_add_menu()`**
- Build a `QMenu` as `_show_group_picker` does: `pipelinesteps.ADD_PIPELINE_LABEL` → `new_pipeline`, `"+ Group"` → `new_group`.
- Use the File menu's icons for them (`bolt`, `folder`, `menu` role).
- Show it through `self.popup`, right-aligned under the arrow.

**`_build_top`**
- Wrap the search row in a `QWidget`, `self.search_row` (layout margins 0).
- Add `quick_run_button = IconButton("bolt", "Ctrl+K", role="muted", hover_role="text", size=14, palette=…)`, object name `quiet`, hidden at first. Tooltip "Quick Run a file from this group's folder (Ctrl+K)", accessible name "Quick Run". A click calls `open_quick_run`.

**`__init__`**
- `QShortcut(QKeySequence("Ctrl+K"), self)` → `open_quick_run`.
- The `TabFocus` loop covers `add_script_button`, `add_more_button` and `select_all_button`.
- Between `activity_status` and `suggest_button`, add `base_folder_button = IconButton("folder", role="muted", hover_role="text", size=14, palette=…)`: object name `statusFolder`, `setMinimumWidth(24)`, hidden at first. A click calls `on_group_menu(self.current_group() or "", cardmenu.BASE_DIR)`.
- Connect `group_tabs.currentChanged` to `_sync_group_context` only after these widgets exist.

**`_let_bars_shrink`**
- Add `quick_run_button` to `loose`.

**`set_cards`**
- Remove the banner row and the toggle. Build the Quick Run bar when `base_dir` is set and the option is on.

**`_build_quick_run(group, base_dir)`**
- Returns nothing. It builds the bar as now and inserts it into `_top_col` at `indexOf(self.search_row) + 1`.
- Set tab order: search box → entry → Run → Close.
- Connect `opened` and `closed`. On opened, hide `search_row`. On closed, show it, and focus `search_box` only if the bar held focus.

**`open_quick_run()`**
- No bar for the current group: do nothing.
- Bar already open: focus its entry and select all.
- Otherwise take the search text, clear the search box (the rows come back unfiltered), and call `bar.open(text)`.

**`_close_quick_run(keep=None)`**
- Close every open bar except `keep`. Test with `not bar.isHidden()`, not `isVisible()`.

**`_sync_group_context()`**
- For the current group: close other groups' bars, set the placeholder, show or hide `quick_run_button`, and set or hide the folder button.
- The folder button shows only when `current_group()` is a non-empty name.

**`_fit_base_folder()`**
- `cap = self.width() * 2 // 5`.
- Button text is `literal(elidedText(banner_text(base), ElideMiddle, cap - icon - padding))`.
- Tooltip is the full text. Accessible name is `Base folder: <full text>`.
- Called from `_sync_group_context` and `resizeEvent`.

**`_add_all_tab`**
- `insertTab(0, …)`. Keep building it last: `_card_for` depends on `_cards` holding each group's own cards first.

**`load_from_db`**
- Call `_sync_group_context()` right after `show_group(current)`. `currentChanged` can fire before a tab has its key, or not fire at all.

**`_clear_groups`**
- First `_close_quick_run()` and `deleteLater()` each bar, since they no longer die with the page. Then clear the dicts. Without this the search row could stay hidden.

**`_on_tabs_reordered`**
- Expected order is `[None]` if present, then the named keys, then `[""]` if present. If `keys` differs, `_defer_reload()`.

**`go_to("search")`**
- `_close_quick_run()` first, because the search box may be hidden.

### `ryos/qtui/stylesheet.py`
- Delete the `tab:last`/`tab:only-one` margin rule and its comment.
- Delete the `groupBanner`, `groupBannerEmpty` and `quickRunToggle` rules, including the `:focus` selector.
- Reword the header comment, which names + Pipeline and + Group.
- Add `#addSplit`, `#addMore` and `#statusFolder`. Square the inner corners of `#primary` in the header.
- Keep `header_edge`: it still styles the generic header button rule, and `DRAWN_PAIRS` tests it.

### Not changed
`ryos/qtui/rail.py`.

No new `#` comment lines. The Python comments and docstrings above rewritten lines (`_build_header`, `_build_quick_run`, "Just after the last pill", "In the gap the stylesheet leaves…") are removed or corrected with them.

## Data or settings change

None. `quick_run_enabled` keeps its meaning and default. Off means no bars, the plain placeholder, no `Ctrl+K` hint, and Ctrl+K does nothing. Its label "Enable the Quick Run bar" stays true.

## How Quick Run behaves

| Action | Result |
|---|---|
| Group has a base folder, option on | Placeholder "Search, or type to quick-run…", with a quiet `⚡ Ctrl+K` button at the row's right |
| Typing in the search box | Filters rows exactly as today (TW-12, TW-13) |
| Ctrl+K anywhere in the window, or clicking the hint | The bar takes the row's place with the typed text; suggestions open, or "Indexing files…" until the index is ready |
| Ctrl+K again | Selects the entry's text |
| Enter, Tab, Up, Down | `QuickRunBar` rules unchanged (QR-02 to QR-05) |
| Esc | Closes the list, then the bar; the empty search box returns with focus |
| Submit | Closes the bar; the search is already empty, so a new row cannot be filtered out (QR-08) |
| Changing group, a reload, the rail's Search | Closes the bar; the search row returns |
| All, Ungrouped, or a group with no folder | Plain placeholder, no hint, Ctrl+K does nothing |

- **TW-11:** the window still opens with focus in the search box.
- **TW-14:** the search box's Esc and Down handling is untouched.
- **While work runs:** everything here works during runs. A reload closes an open Quick Run bar and drops its text, as it does today.

## Status bar

- **Order:** message, Activity summary (maximised only), base folder, Suggest, Bug. Suggest stays just left of Bug (TW-26).
- **All and Ungrouped:** the folder is hidden.
- **Normal and maximised:** the same widget, so nothing is lent between layouts.
- **Width:** at most two fifths of the window. The explicit 24 px minimum keeps it out of the window's own minimum. Measured with the folder and split button added: window minimum 155 px, and 1600 → 480 resizes cleanly. At 480 px the folder took 186 px and left about 200 px for the message.

## Concurrency touch points

- No new threads.
- The index still builds on its worker thread and returns through `MainThreadInvoker` to `_on_qr_index_ready`, which walks `quick_run_bars` on the UI thread. The dict is cleared in `_clear_groups` before the bars are deleted, so a late result cannot reach a dead bar.
- The reload after a submit stays deferred, because it runs inside the bar's own signal.

## Regression surface and tests

### Existing checks to edit in `tests/qt_smoke.py`

| Check | Change |
|---|---|
| `check_drag_and_drop` (~1899) | keys `[None, "G", "H", ""]`; first label "All", last "Ungrouped" |
| `check_group_management` (~3334) | Move `""` to index 0, then `None` to the last index, releasing after each. Expect `tab_keys() == [None, "C", "A", "B", "New", ""]` and the stored order unchanged |
| `check_all_tab` (~4673, 4684, print) | keys `[None, "A", "B", ""]`; `tabText(0) == "All"`; `tabRect(0)`; "all tab: first" |
| `check_run_with_params_and_new_pipeline` (~4986, 4990) | Capture `win.popup`, click `add_more_button`, trigger "+ Pipeline" |
| `check_badges_banner_previews` (~5610–5622) | On G the button's tooltip is the folder; on H the text is the unset hint and a click opens `GroupBaseDirDialog`; on Ungrouped and All it is hidden |
| `check_focus_starts_in_search` (~6048) | `TabFocus` on `add_script_button` and `add_more_button`; docstring wording |
| `check_maximised_layout` (~7043) | Picker entries start `["All", "G"]` |

- `tests/session_smoke.py:251`: use `type(win.add_script_button)`.
- Every other older test stays as it is. That includes `check_quick_run`, `check_quick_run_shows_new_row`, `check_quick_run_options`, `check_pill_corners`, `check_output_panel`, `check_search_hint_links` and `test_banner`.

### New checks

**1. `qt_smoke::check_header_and_pills`** (normal, compact, maximised; at 480 px where the layout allows)
- `+ Script` opens `ScriptDialog` by click and by Space.
- The arrow, by click and by Space, offers exactly "+ Pipeline" and "+ Group", and each starts its own flow.
- With 9 groups at 480 px: `minimumSizeHint().width() <= 480`, All's `tabRect(0).x() == 0` at launch, `+` does not intersect the bar's geometry and ends inside the tab widget, for the first, middle and last group.
- Maximised, `+` is hidden; restored, it is back.
- With a long base folder at 480 px, the folder button does not overlap Suggest, and Bug is still last.
- `Fails if:` `GroupTabBar.eventFilter` sets no maximum width (`dragdrop.py`), or `hideEvent` does not hide the `+`.

**2. `qt_smoke::check_quick_run_from_search`** (normal, compact, maximised)
- The placeholder and hint show on a group with a folder. They are absent on a group without one, on Ungrouped, on All, and with the option off, where Ctrl+K also opens nothing.
- Type "alp", press Ctrl+K: the bar is visible holding "alp", the search row is hidden, the rows are unfiltered. When the index arrives, the suggestions include `alpha_tool.py`.
- Esc twice: the search row is back and focused.
- Switching group, `reload()` and `go_to("search")` with the bar open each bring the search row back.
- Drive Ctrl+K with `QTest.keyClick` on a normally shown, activated window. It does not fire on a `WA_DontShowOnScreen` window.
- `Fails if:` `_clear_groups` does not close the open bar, or `open_quick_run` does not carry the text (`shell.py`).

**3. `test_ryos::TestFileDropAndCardDetails::test_the_search_box_offers_quick_run_only_when_it_can`**
- "quick-run" is in `search_placeholder(True)` and not in `search_placeholder(False)`; both contain "Search".
- `Fails if:` the branch in `search_placeholder` is swapped.

Also run `launch_smoke`, `session_smoke` and `real_data_smoke`.

## Surfaces and exact map edits (`docs/BEHAVIOUR.md`)

- **GR-01** → "Clicking a pill switches group; the pills read All, the groups, Ungrouped, then the dashed +, which stays clear of the pills and their scroll arrows; + makes a group and brings it to the front." Add `qt_smoke::check_header_and_pills`.
- **GR-07** → "Dragging a group's pill reorders the groups and the order is stored; All goes back to the front and Ungrouped to the end." (Today's "Ungrouped included" is wrong.)
- **GR-08**: text unchanged; `check_pill_corners` must pass as is.
- **GR-11** → "The status bar's right end shows the open group's base folder, shortened to fit, or a hint to set one; Ungrouped and All show none; clicking it, or Space on it, opens the base-folder dialog." Surfaces W N C D. Add `check_header_and_pills`.
- **QR-01** → "A group with a base folder offers Quick Run from the search box (when the option is on): the placeholder says so, and Ctrl+K or the Ctrl+K button opens the bar in the search box's place with the typed text; Esc brings the search box back." Surfaces W N C D. Add `check_quick_run_from_search`.
- **QR-04, QR-08**: text and checks unchanged.
- **TW-11**: text unchanged.
- **TW-14**: add "Ctrl+K is Quick Run's (QR-01)."
- **TW-20**: "restoring brings back the pills and their +"; add `check_header_and_pills`.
- **TW-21**: "The rail's Search puts the keyboard in the search box, closing an open Quick Run bar; the group picker offers All, the groups and New group"; add `check_quick_run_from_search`.
- **TW-18, TW-26**: text unchanged; the placement is covered by `check_header_and_pills`.
- **OP-17**: add `check_header_and_pills`.
- **PL-01**: "+ Pipeline (the + Script arrow, File menu)".
- **PR-07**: "+ Script, the header's main button, …"; add `check_header_and_pills`.

## Docs

- `sections.py` is routed to `window-layout.md`, but nothing it describes changes: no widget is lent between layouts, and the picker still replaces the pills. The file is also off the Files line. Commit line: `Docs-unaffected: window-layout.md - only the search placeholder's wording is added to sections.py; what moves between the layouts is unchanged`.
- README and the tutorial still describe + Group, + Pipeline and the Quick Run link. Step 49 owns those.

## UI

### Spec table

| Part | Padding | Gap | Radius | Notes |
|---|---|---|---|---|
| `+ Script` | existing header button padding | 1 px hairline to the arrow | `rounded.md` outer corners, 0 inner | fill `primary`, hover `secondary` |
| Arrow `#addMore` | same vertical padding as `+ Script`, 6 px sides | none | `rounded.md` outer, 0 inner | 32 × 29 px measured; same fill, hover and focus as `+ Script` |
| `+` pill | unchanged | `spacing.sm` past the pill's own margin | unchanged | unchanged look |
| `Ctrl+K` hint | existing `#quiet` rule | row default | `rounded.md` | 24 px minimum height |
| Base folder `#statusFolder` | 0 / `spacing.md` | icon default | `rounded.md` | 9pt caption, `status_fg`, 24 px minimum height |

### States

| Component | Default / hover / focus / pressed | Other states |
|---|---|---|
| `+ Script`, arrow | accent / `accent2` / `accent2` with a `primary_fg` edge / as hover | Expanded: the open menu. No disabled, loading or error |
| `Ctrl+K` hint | muted / `accent_wash` / `accent_wash` / as hover | Hidden when not offered, never disabled |
| Base folder | `status_fg` / `accent_wash` with `name_fg` / same as hover / as hover | Empty: "No base folder — click to set". Hidden on All and Ungrouped |
| Quick Run bar | existing | Loading: "Indexing files…". Empty: no list. Error: the existing message box, separate from empty. Selected: the current suggestion |
| Pills | existing | Selected and dragging unchanged |

### Everything else

- **Sizes:** 480 px minimum, 540 default, 1280 and wider maximised.
- **Inputs:** mouse and keyboard. Tab order is + Script, arrow, search box, Quick Run bar when open, `Ctrl+K` hint, the list. Space activates buttons, as elsewhere in the header; arrow keys and Enter work in the menu. File drops are unchanged.
- **Worst-case data:** long paths elide in the middle with the full path in the tooltip; `&` in a path shows (via `literal`); nine or more groups scroll without collisions; no groups shows "All" and `+`. A longer translated placeholder clips inside the box. No image can be missing. Right-to-left is not supported today and does not change.
- **Intake:** Windows 11 desktop, multi-monitor, mouse and keyboard. DESIGN.md does not state DPI, viewing distance or locale (question 5).
- **Motion:** none. The row swap is immediate, as DESIGN.md asks, so reduced motion needs nothing.
- **Accessibility:** existing contrast-tested pairs for text and fills. Status is never colour alone. Names are "Add a pipeline or a group", "Quick Run" and "Base folder: …". The base folder becomes reachable by keyboard; today it is mouse-only.
- **Do's and Don'ts:** no literal colours; Run buttons and outcome slots untouched. `build.md` asks for tokens, and two geometry values (the 1 px hairline and 6 px arrow sides) follow existing stylesheet practice rather than a named token.

### States to capture

1. Main window at 560 px, normal rows.
2. The same with compact rows.
3. 480 px with nine groups, first group selected.
4. 480 px with nine groups, last group selected.
5. Arrow menu open.
6. Arrow with keyboard focus.
7. Group with no base folder (status-bar hint).
8. Ungrouped open.
9. All open.
10. Quick Run open with suggestions (the driver's `quick-run` scenario).
11. Quick Run showing "Indexing files…".
12. Maximised with a base folder.
13. Maximised with Quick Run open.
14. A dark theme of state 1.
15. Base folder with keyboard focus.

## Open questions

1. **Is a clickable `Ctrl+K` hint in the search row acceptable, given "the old toggle is gone"?** Recommended: yes, because R10 asks for a Ctrl K hint, and without it Quick Run has no mouse route.
2. **Should Enter in the search box start Quick Run?** Recommended: no, because the step names only the placeholder and Ctrl+K, and Enter there does nothing today.
3. **Should Ctrl+K do anything where Quick Run is not offered?** Recommended: no, because the step ties it to a group with a base folder.
4. **Does the `+` covering the scroll arrows need an Escapes line?** The code has shipped since v2.0.0 (`24be351`). I measured the overlap on current code, not on old builds. Recommended: yes, one line: "the + pill (since v2.0.0): covered the pills' scroll arrows once the groups overflowed; should have been caught by a narrow-window check with many groups; added `qt_smoke::check_header_and_pills`."
5. **Should DESIGN.md state DPI, viewing distance and locale?** Recommended: leave it for step 49, because the file is off this step's Files line and nothing here depends on it.
6. **Long status messages now have about 200 px at 480 px wide instead of about 400. Is that acceptable?** Recommended: yes, because the usual outcomes ("Done", "Failed") are short and the cap scales with the window.

## Done when

- **Split button, mouse and keyboard:** `_build_header` and `_show_add_menu`; `check_header_and_pills`.
- **All, groups, +; dragging reorders only groups:** `insertTab(0)`, `GroupTabBar`, `_on_tabs_reordered`; `check_group_management`, `check_all_tab`. Ungrouped, when present, sits between the groups and `+`.
- **Base folder in the status bar, click, hint, gone on Ungrouped:** `base_folder_button`; `check_badges_banner_previews`.
- **Quick Run from the search box, toggle gone, QR-01/04/08 pass:** `open_quick_run`; `check_quick_run_from_search`, plus the unedited `check_quick_run` and `check_quick_run_shows_new_row`.
- **Normal, compact, maximised, minimum width:** both new checks run all three layouts; `check_output_panel` passes unedited.
- **`session_smoke` passes; rows name their checks:** the one-line edit at line 251 and the map edits above.
- **Needs a human:** nothing required. A look at the screenshots for taste is optional.


## Decisions (maintainer: decide without asking)
Design approved as written. Open questions 1-6 take their Recommended answers: (1) clickable Ctrl+K hint: yes; (2) Enter in search starts Quick Run: no; (3) Ctrl+K where not offered: nothing; (4) add the Escapes line for the + pill covering the scroll arrows: yes; (5) DESIGN.md DPI/locale: leave for step 49, do not edit; (6) ~200 px status message at 480 px: accepted.
