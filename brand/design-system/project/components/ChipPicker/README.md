A chip picker: several values picked from a closed list, every chosen one shown by name in a box the size of a field.

## Use

- The box has the field's height (38px), `control-border` edge on `panel`, and `radius-sm`. It grows a line at a time as chips wrap.
- **Each chosen value** is a TagChip in its editing form: `tile` fill, `ink` name, and an × button named "Remove Software".
- **+ Add**, a dashed chip in `ink-secondary`, ends the box. It and a press anywhere on the box open the list under it, in a FilterPopover holding a Choice checklist with the chosen values ticked.
- **No typing.** The list is closed: a field that accepts text ends up offering to create a value the server refuses. Use a text field with suggestions only where a new value is allowed.
- **A value the list has lost** stays: an `attention` chip on `attention-tint` with a warning mark and the hint "No longer in the vocabulary", still removable, and listed ticked at the end of the checklist.
- Removing a chip moves focus to **+ Add**; Escape closes the list and returns focus there.
- In a row of fields it takes the spare width; the narrow fields beside it keep theirs. In a narrow column the row stacks.

## You provide

The field's label, the values that can be picked, and the chosen values. Today: `components/app/AppChipPicker.vue` in `components/spending/ChartRuleEditor.vue`, for a chart filter's values.
