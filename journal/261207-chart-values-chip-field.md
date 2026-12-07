# A chip field for a chart filter's values

The values pill from #299 read `Values : Software +1`. It named one value and hid the rest, and the user wanted every value listed, with no `Values:` prefix (#300).

## 1. The design came from a mockup, then a look at the real app

- Three options were drawn in the real editor, in both themes, at desktop and phone width (`brand/design-system/mockups/261207-chart-values-field/`):
  - A, a box of removable chips that opens a checklist;
  - B, every value as a toggle chip in the row;
  - C, the chip box with a filter field.
- The user picked A. B makes a row several lines tall on a long facet. C needs a keyboard combobox inside the field.
- On the local stack the user asked what happens with many values. The answer was that the popover under the field had no height cap and no search, so a long facet ran down the page. The checklist moved into a dialog with a search field. The chips in the field stayed as A drew them.
- "No typing into the field" still holds. The facet vocabulary is closed and the API refuses a value it does not hold. The dialog's search only narrows the list and never offers to create a word. `AppMultiSelect` was rejected earlier because it does offer that.

## 2. `AppChipPicker`

- It is a new component, not a mode of `FilterPill`. The document filter bar's pills keep their toolbar idiom of the first value plus `+N`, which suits a bar of many filters.
- The box is a `role="group"`, not a button, because a button cannot hold the chips' own × buttons. A pointer press on the box opens the dialog, and **+ Add** is the keyboard trigger.
- The dialog is a native `<dialog>` in `.app-form-dialog`: centred on a wide screen, a drawer from the bottom on a phone. It holds a search field, a checklist that scrolls inside it, "3 chosen", then Cancel and Done. Ticks go to a draft: Done applies them, and Cancel or Escape drops them.
- Two traps came up while looking at it:
  - A `fieldset` will not shrink as a flex item, so the list pushed past the footer instead of scrolling. A `div` is now the scroll box.
  - A native `<dialog>` sets its own text colour, so the names were black on the dark panel until the dialog took `text-ink`.
- After a second look the user asked for a wider dialog with the values in more than one column, and a subtler backdrop. The dialog is now `36rem` from tablet width and `52rem` on a desktop, and the list flows into two and then three CSS columns, so an alphabetical list still reads down before across. The scrim had been `ink` at 40%, which in dark mode is a near-white wash over the page. It is now `ink` at 15% in light and `canvas` at 50% in dark: dimmer, not greyer.
- Focus starts in the search field, except on a touch screen, where focusing it would raise the keyboard over half the list unasked; the title takes focus there. Focus returns to **+ Add** on close and after a chip is removed.
- A chosen value missing from the items becomes an amber chip and is listed ticked at the end of the checklist. The editor used to append lost values to the items itself; the component now does it, so the editor passes only the live vocabulary.

## 3. The row's widths

- The facet select was `flex-1` and took the row's free width just to say "Category". Filter on is now `w-44`, Match `w-28`, and the values field is `flex-1`.
- The row aligns to the top rather than the bottom. A chip field that wraps to a second line now leaves the selects where they were.
- `e2e/spending-layout.spec.ts` picks a real facet, opens the dialog, and checks that nothing overflows and that the dialog stays inside the viewport. It also counts the list's columns: one at 375px, two at 656px, three at 1280px. Without the three-column class the 1280 check failed with 2 columns, so it guards the layout. At 1280px it also asserts the values field is more than twice the facet select's width.

## 4. Checks

- Every new editor test failed against the old editor. Deliberate breaks of the component each turned a test red: focus, the lost-value flag, the box-click guard, the draft and the search filter.
- The width assertion failed when the old widths were put back.
- On the local stack the editor and the dialog showed no horizontal overflow at 1280px or 375px. A list of 37 categories scrolled inside the dialog. A member cannot delete a vocabulary value, so the lost-value chip was checked in the unit tests rather than locally.
