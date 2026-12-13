A summary list: label and value pairs for a document's details, with the label beside the value on desktop and above it on a phone.

## Use

- Inside a Card titled "Details", with no Edit link and no Edit mode: on the document page each value edits in place. Click a value to change it. Enter or leaving the field saves, and Escape puts it back.
- A value that can be edited takes a `tile` fill on hover, and its field the focus ring while it is open. Someone who can only view the document sees plain values.
- **Editing in place.** At rest a value is plain text. On hover it takes a `tile` fill. While editing, the field takes the focus ring and the value keeps its size and place: the row does not grow or jump. There are no hint lines under a field.
  - A **date** is typed, day before month, with Dutch or English month names (a year left out becomes the nearest one), and a calendar menu opens under it.
  - **Kind** and **Recipient** open a small menu under the value: a search box, the list with the current value ticked, and "Add …" for a new one. **Sender** opens the same menu as suggestions.
  - An **amount** is one field the size of the text, the number selected, with the currency as a suffix select.
  - The **summary** is a textarea that grows as it is typed in: Enter is a new line, Cmd+Enter or clicking away saves.
  - A field a review finding flags shows the green Resolve button at the end of its row (Button card), named "Resolve Amount"; below 640px it is the tick alone. Only the button resolves it: saving a changed value never does. Once resolved, the finding shows "Resolved" in `confirm`.
- Labels in `type-label` and `ink-secondary`, a 150px column, sentence case: "Kind", "Sender", "Recipient", "Date on document", "Amount", "Tags", "Matter", "File".
- Values in `type-body` and `ink`. A kind or a tag is a neutral TagChip, a file name is `type-code`, an amount is tabular.
- Rows separated by `line` hairlines, none above the first.
- A missing value says so in `ink-secondary` ("None yet"), never a dash alone.
- Below 640px each label sits over its value.

## You provide

The rows, each a label and a value, and whether a value edits in place. Today: `components/app/AppSummaryList.vue`, and the fields of `components/DocumentMetadataEditor.vue` on the document page.
