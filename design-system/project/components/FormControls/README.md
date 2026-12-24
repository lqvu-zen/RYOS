# FormControls

Fields in dialogs: text, drop-downs, spin boxes, check boxes.
`ryos/qtui/stylesheet.py`; the dialogs in `scriptdialog.py`, `dialogs.py`,
`smalldialogs.py`.

## Anatomy

`card_bg`, a 1px `border` (`accent` when focused), `radius-control`, 4px 6px
padding. Drop-downs and spin boxes carry a thin drawn chevron, not Qt's boxed
arrows. A check box is a 16px rounded square, `accent` with the drawn tick
when on.

## Rules

- Every field has a label linked to it (`setBuddy` or a form row).
- The script dialog is one column with labels above the fields. What few
  scripts need folds into **Advanced**: closed, one line says what is set;
  it is open when something in it is set or in error.
- The schedule, new group and pipeline editor dialogs put labels beside
  their fields.
- A dialog's buttons sit bottom-right with the default rightmost.
- A dialog that refuses a value (a missing file, a schedule with no days)
  says what to fix.
