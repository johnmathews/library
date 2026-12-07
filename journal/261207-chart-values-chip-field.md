# A chip field for a chart filter's values

The values pill from #299 read `Values : Software +1`. It named one value and hid the rest, and the user wanted every value listed, with no `Values:` prefix (#300).

## 1. The design came from a mockup

- Three options were drawn in the real editor, in both themes, at desktop and phone width (`brand/design-system/mockups/261207-chart-values-field/`):
  - A, a box of removable chips that opens the checklist;
  - B, every value as a toggle chip in the row;
  - C, the chip box with a filter field.
- The user picked A. B makes a row several lines tall on a long facet. C needs a keyboard combobox for lists short enough to scan.
- "No typing" is the deciding constraint. The facet vocabulary is closed and the API refuses a value it does not hold. `AppMultiSelect` was rejected earlier because it offers to create what was typed.

## 2. `AppChipPicker`

- It is a new component, not a mode of `FilterPill`. The document filter bar's pills keep their toolbar idiom of the first value plus `+N`, which suits a bar of many filters.
- The box is a `role="group"`, not a button, because a button cannot hold the chips' own × buttons. A pointer press on the box opens the list, and **+ Add** is the keyboard trigger. Removing a chip moves focus to **+ Add**, so focus does not fall to the page.
- A chosen value missing from the items becomes an amber chip and is listed ticked in the checklist. The editor used to append lost values to the items itself; the component now does it, so the editor passes only the live vocabulary.

## 3. The row's widths

- The facet select was `flex-1` and took the row's free width just to say "Category". Filter on is now `w-44`, Match `w-28`, and the values field is `flex-1`.
- The row aligns to the top rather than the bottom. A chip field that wraps to a second line now leaves the selects where they were.
- `e2e/spending-layout.spec.ts` now opens the field by its own hook and picks a real facet first, so the open list holds values. At 1280px it asserts the values field is more than twice the facet select's width.

## 4. Checks

- Every new unit test failed against the old editor. Three deliberate breaks of the component (focus, the lost-value flag, the box-click guard) each turned a test red.
- On the local stack the editor showed no horizontal overflow at 1280px or 375px, with the list closed or open. A member cannot delete a vocabulary value, so the lost-value chip was checked in the unit tests rather than locally.
