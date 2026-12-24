---
version: alpha
name: RYOS
description: A dense, quiet Windows desktop tool for running your own scripts; neutral surfaces, a muted blue accent, a Run button that fills green when you reach for it
colors:
  primary: "#4a6fa5"
  secondary: "#3d5d8a"
  surface: "#ffffff"
  background: "#f0f2f5"
  on-surface: "#1a1a2e"
  muted: "#626975"
  border: "#dde2ea"
  header: "#1e2a3a"
  run: "#2ecc71"
  on-run: "#000000"
  stop-active: "#8b0000"
  error: "#c0392b"
  on-error: "#ffffff"
  favourite: "#FFD23F"
typography:
  body:
    fontFamily: Segoe UI
    fontSize: 10pt
    fontWeight: 400
  card-name:
    fontFamily: Segoe UI
    fontSize: 11pt
    fontWeight: 700
  card-path:
    fontFamily: Segoe UI
    fontSize: 9pt
    fontWeight: 400
  output:
    fontFamily: Consolas
    fontSize: 9pt
    fontWeight: 400
rounded:
  md: 6px
  pill: 16px
spacing:
  sm: 4px
  md: 8px
  lg: 12px
components:
  button-run:
    backgroundColor: "{colors.run}"
    textColor: "{colors.on-run}"
    rounded: "{rounded.pill}"
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
  button-primary-hover:
    backgroundColor: "{colors.secondary}"
  card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.md}"
omitted:
  - section: Elevation & Depth
    reason: Cards are flat, separated by a 1 px border (inferred, please check)
---

# Design system: RYOS

Format: Google's DESIGN.md (`google-labs-code/design.md`, spec `alpha`). The front matter holds the tokens; the sections say how to use them. Values above are the Light theme's reference palette in `ryos/themes.py` (`_REFERENCE_FALLBACK["light"]`) and the sizes in `ryos/qtui/stylesheet.py`. Dark and the gallery themes derive from seeds (`build_palette`), so the live colours are whatever the chosen theme gives; the tokens here name the roles.

Token tiers: reference tokens hold raw values; semantic tokens say what a value is for; component tokens bind semantic tokens to a part. Components reference semantic tokens, never raw values.

## Overview

A tool people leave open all day to run their own scripts. Dense rows, muted neutrals, one accent for actions that change things. A row's Run is an outlined circle until the pointer or the keyboard is on the row, then it fills green; after a failure it is a filled red Retry, so the row that needs a press is the one that stands out. Every colour comes from the active theme's palette, never a literal in a widget (inferred, please check).

## Colors

`primary` and `secondary` (hover) mark edit, create and modify actions. `run` is only for running; `stop-active` only for a running stop. `error` is for failed runs and is paired with text. `favourite` is the star. Themes must keep text readable on each surface: `ryos/themes.py` has `contrast_ratio` (WCAG) for this.

## Typography

Segoe UI 10 pt for the interface; card names 11 pt bold (10 pt semi-bold on compact rows); paths and captions 9 pt. Output, logs and code use Consolas 9 pt.

## Layout

Rows are lists inside group tabs. A full row leads with a 28 px tile showing its kind (a file icon in the script tag's colour, a workflow icon in the pipeline colour) and ends its first line with the outcome in a fixed slot, so outcomes line up (RC-37). Normal and compact rows keep the same cells at the same x positions (RC-04). The maximised layout puts a rail of places at the far left, then the list, the detail pane, and the Activity bar down the right. Compact controls have a 24 px minimum height.

## Elevation & Depth

None: cards are flat with a 1 px `border`; hover changes the background.

## Shapes

`md` (6 px) on every structure corner: buttons, fields, lists, a section's panel, the Activity and step boxes, a row's kind tile and the quiet buttons' hover box; a panel's first and last rows round their outer corners 5 px, inside its hairline. `pill` (16 px, half the height of the tallest pill) on Run, tab pills, chips and preset cards. A corner never exceeds half its control's height: Qt then draws it square (#11).

## Components

Run button, row (normal, compact, favourite chip), header split button, group pills, output panel, Quick Run bar, Activity bar, dialogs, tray menu. The `docs/BEHAVIOUR.md` § Rows and cards lists what each row shows and where.

- **Header split button:** the header's one primary action, filled as `button-primary`. **+ Script** adds a script; its arrow offers **+ Pipeline** and **+ Group**.
- **Group pills:** **All** first, then the groups, then a dashed **+** for a new group. The chosen pill is filled.
- **Quick Run:** reached from the search box, in a group with a base folder. The placeholder says so, and Ctrl+K (or the Ctrl+K button beside the box) opens the bar in the search box's place with the typed text.
- **Base folder:** at the right of the status bar; clicking it changes it.
- **Output bar, folded:** "Output", how many runs and how many failed, then **Show output**. "failed" is left out at zero.
- **Script dialog:** one column with labels above the fields, presets as chips, and an **Advanced** fold. Closed, the fold summarises in one line what is set; it is open when something in it is set or in error.

## Do's and Don'ts

- Do take every colour from the theme palette so all gallery themes keep working.
- Do check a UI change on normal and compact rows, favourites, the All tab, the detail pane and select mode.
- Do pair colour with text or an icon for status.
- Don't hardcode a hex value in `ryos/qtui/*`.
- Don't move the Run button when hover controls appear (RC-03).
- Don't draw an empty outcome slot as an empty box (RC-05).
- Don't fill a row's idle Run: it fills under the pointer and on the keyboard's row; Retry, Stop and a favourite chip's Run stay filled (RC-37).

## Platforms

| Platform | Ships | Unit | Notes |
|---|---|---|---|
| web | no | | |
| desktop | yes | pt for text, px for geometry | Windows 11; Qt widgets via PySide6 on Qt's Fusion style, with the stylesheet drawn over it; multi-monitor |
| mobile | no | | |
| game | no | | |

High-DPI and mixed-DPI monitors are handled (TW-09). The interface is English only.

## States

Rows and buttons cover default, hover, focus, disabled, running, succeeded, failed, selected (select mode), and dragging (reordering). Error is shown as a failed outcome with text, never as an empty row.

## Inputs

Mouse and keyboard, plus file drops. Targets at least 24 px high on compact rows. Keyboard focus must stay visible; `.claude/skills/run-ryos/scripts/audit.py` checks tab order and names.

## Motion

Almost none: hover and state changes are immediate. Output scrolls as lines arrive, drained every 80 ms. Nothing animates in a way that needs a reduced-motion switch (inferred, please check).
