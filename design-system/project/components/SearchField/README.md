# SearchField

The box over the list that filters it as you type. `ryos/qtui/shell.py`;
matching in `ryos/search.py`.

## Anatomy

A `QLineEdit`: `card_bg`, a 1px `border` (`accent` when focused),
`radius-control`, the placeholder `Search scripts and pipelines…`. In a group
with a base folder it reads `Search, or type to quick-run…`, and a quiet
**Ctrl+K** button beside it opens the QuickRunBar in its place.

## Behaviour

- RYOS starts here, so typing filters at once.
- ↓ goes into the list on the first row showing; Esc clears the box.
- Nothing matches: the list says `Nothing here matches “zzz”.`
