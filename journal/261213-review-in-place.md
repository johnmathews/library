# Reviewing a document in place

> Purpose: record why the document page's review flow changed shape, what was
> decided on the mockup, and how a per-finding Resolve is stored.

A review of a flagged document took four moves. The person read the reason in
a banner, found the field somewhere else on the page, swapped it into two
large boxes to edit it, and then hunted for one "Mark verified" button in the
Actions card. This change keeps all of it where the reason is. The mockup is
`brand/design-system/mockups/261213-review-in-place/`, decided in four rounds
of comments on 2026-12-13.

## 1. Decisions

- **Each reason opens its field.** The banner became the review strip. A
  reason is a button. It brings the field's row into view, flashes it, and
  opens the editor with the value selected. If the panel has that section
  folded, it unfolds it first.
- **Edit in place, at the value's size.** The open editor keeps the value's
  font and place, the way Linear edits an issue. Menus and the calendar float
  over the page instead of widening the row.
  - Amount: one field holds the number, with the currency as a quiet suffix
    (option A).
  - Dates: typed, read day before month, Dutch or English, with the nearest
    year when none is given. A calendar sits under the field (option F).
  - Kind and Recipient: a small menu with search, the current item ticked,
    and "Add …" for a new name (option H).
  - Sender: suggests known names as you type. Nothing is highlighted until an
    arrow key moves into the list, so Enter saves what was typed.
  - Summary: grows as it fills. Enter is a new line; Cmd/Ctrl+Enter saves.
- **"Resolve", as an action.** "Looks right" read as a status badge and
  "Fixed?" as a question, so the label follows GitHub, Figma and Sentry. The
  button is solid green, which makes it read as something to press. The pale
  green on its tint is the result (Resolved, a field's tick, the Verified
  line) and is never a button.
- **Resolve sits in two places.** The same green Resolve button sits on the
  strip beside each reason and at the end of the flagged field's row, so the
  person finishes where they checked the value. The mockup's option C had a
  tick alone on the row; John found it easy to miss on the local stack, so the
  row got the word too, except below 640px, where it is the tick alone. Two or more open reasons add
  **Resolve all**, in outline.
- **Only Resolve resolves.** Saving an edit to a flagged field never resolves
  its finding or verifies the document. The first build did both, counting an
  edit as having checked the field; John tried it on the local stack and ruled
  it out: a finding is resolved only when the person presses Resolve.
- **Mark verified left the Actions card.** The strip does its job now. The
  review queue's Verify & next stays: it accepts the document and moves on in
  one press.
- **A new colour role, `confirm`.** Green had meant money only (`income`).
  `confirm`, `confirm-tint`, `confirm-fill` and `on-confirm` mean "a finding
  is resolved" and never money. In dark, `confirm-fill` steps brighter: the
  light value reached only 2.9:1 on the dark strip. The Resolve button darkens
  on hover instead of brightening like the primary does, because brightening
  would drop white text to 4.3:1 in light.

## 2. How a resolution is stored

Verification was document-level. A per-finding Resolve needed a record, and
it needed one that every status rule and list respects without each learning
about it.

- **Where it lives.** A resolution is stored with the validation run, in
  `extra["validation"]["resolved"]` as `{rule, field, value, resolved_at,
  resolved_by}`. `value` is the field's value when it was resolved: money with
  two decimals, dates as ISO, and `sender_id`/`recipient_id` for those two.
- **It holds only while the value does.** `apply_resolutions` in
  `extraction/validation.py` keeps a resolution only while its finding still
  fires and the field still has that value. It removes resolved findings from
  `findings`. `revalidate_document` calls it, so the edit path, re-extraction,
  repair and `backfill-validation` all respect resolutions. Change the value
  and the resolution is deleted, not hidden. Change it back and the finding is
  flagged again.
- **Endpoints.**
  - `POST /api/documents/{id}/findings/resolve` takes `{rule, field}` with
    extra keys refused.
  - A finding that does not fire on the current values is a 404 ("finding not
    open").
  - When the last open finding is resolved, the document is verified.
  - `POST …/findings/reopen` is Undo. It clears every resolution and
    revalidates.
  - `POST …/verify` now records a resolution for each open finding. Before,
    a later edit to an unrelated field could flag a verified document again.
- **Repair spends nothing on an accepted gap.** Repair reads the same
  findings, so it skips a finding the person resolved.
- **The messages name the value, not the column.** The amount one reads
  "214.60 does not appear anywhere in the document's text". The coupling one
  reads "the amount and its currency must be set together". A finding stored
  before this keeps its old wording until its document is validated again.
- **A reason that stops firing without a Resolve says so.** An edit can
  clear a finding, and a finding stored by an earlier run can stop firing when
  validation re-runs (the OCR stage's `no_text_extracted` on a document that
  has text since). The strip marks it "No longer flagged" in plain text, with
  no green tick: nobody resolved it.

## 3. Checks

- A test was seen failing before its change for every new backend test
  (`tests/test_finding_resolutions.py`, and one in `tests/test_cli.py` for
  `backfill-validation`). The unknown-finding 404 passed vacuously at first,
  because a missing route is also a 404. It now asserts the detail text.
- The frontend's old tests asserted the old controls (selects, a datalist,
  three date boxes). They were rewritten for the new ones. The strip has its
  own tests: jump and focus with the value selected, Resolve to Verified to
  Undo, Resolve all, the row tick, and an edit counting as checked.
- **Left alone:** re-extraction can still move a verified document back to
  unreviewed. That is what it already did.
