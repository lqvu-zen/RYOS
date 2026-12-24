# AppHeader

The bar across the top of the window: the drawn bolt and RYOS, the File /
Options / Help menus, and the buttons that make things. `ryos/qtui/shell.py`
`_build_header`, styled as `QFrame#appHeader`.

## Anatomy

`bolt` icon (role `bolt`), the wordmark in `brand`, the menus, a stretch, then
the **+ Script** split button, filled with `accent` -- the header's one
primary action. Its main part adds a script; its arrow offers **+ Pipeline**
and **+ Group**.

## Rules

- Places to go are menus; things to make are buttons. Nothing else goes here.
- Words and menus use `header_fg`, never `fg_on_dark` directly: a few themes
  have a pale `header_bg`.
- Hover lifts the header toward its ink (14%); a focused half of the split
  button takes `accent2` and a `primary_fg` edge.
