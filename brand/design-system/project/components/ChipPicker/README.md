A chip picker: several values picked from a closed list in a dialog, every chosen one shown by name in a box the size of a field.

## Use

- The box has the field's height (38px), `control-border` edge on `panel`, and `radius-sm`. It grows a line at a time as chips wrap.
- **Each chosen value** is a TagChip in its editing form: `tile` fill, `ink` name, and an × button named "Remove Software".
- **+ Add**, a dashed chip in `ink-secondary`, ends the box. It and a press anywhere on the box open a Dialog titled for what is picked ("Choose values for Category"): a search field, the list as a Choice checklist that scrolls inside the dialog, "3 chosen" in `ink-secondary`, then Cancel and Done. On a phone the dialog is a drawer from the bottom with one column of values; from tablet width it widens and the values flow into two columns, three on a wide screen, reading down then across.
- **A light scrim.** A chooser is not a warning, so the page behind it dims less than behind a confirm dialog: `ink` at 15% in light, `canvas` at 50% in dark.
- **Ticks wait for Done.** Several values can be ticked at once; Cancel, Escape and a press on the scrim drop them.
- **The search only narrows the list.** A word that matches nothing says "No value matches “gardening”." The list is closed: a field that offers to create what was typed ends up sending a value the server refuses.
- **A value the list has lost** stays: an `attention` chip on `attention-tint` with a warning mark and the hint "No longer in the vocabulary", still removable, and listed ticked at the end of the checklist.
- Focus starts in the search field (on a touch screen on the title, so the keyboard does not cover the list unasked) and returns to **+ Add** when the dialog closes. Removing a chip also moves focus to **+ Add**.
- In a row of fields it takes the spare width; the narrow fields beside it keep theirs. In a narrow column the row stacks.

## You provide

The field's label, the values that can be picked, and the chosen values. Today: `components/app/AppChipPicker.vue` in `components/spending/ChartRuleEditor.vue`, for a chart filter's values.
