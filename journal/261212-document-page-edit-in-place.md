# The document page edits in place

The document page had one Edit mode that turned every value into a form, a
hero that weighed the date added as much as the amount, and a Delete link in
the same grey as Re-run extraction. This entry records the redesign, built
from a mockup in the design system (`brand/design-system/mockups/261211-document-detail/`,
options E and B chosen), and what the wrap-up found. The Tax kind that shipped
in the same PR has its own entry, [A built-in Tax kind](261211-tax-kind.md).

## 1. Decisions

- **Edit in place, no Edit mode.** The title is the heading's own field
  (`InlineTitle`, a plain-text `contenteditable`): Enter or a click away saves,
  Escape puts the old title back, an emptied title is not saved. Every other
  value is a button that opens its own editor and saves on its own. The old
  page-wide toggle is now **Arrange**, which only lays the page out.
- **Hero E.** Title, summary, Ask and a stamp line on the left; a property list
  on the right that drops under it below a 40rem *container* width. Added and
  Edited left the property list for the stamp line: they are provenance, not
  properties.
- **Buttons B.** Two new `AppButton` variants on new design-system roles:
  `danger` (red tint, Delete document) and `caution` (orange tint, Re-run
  extraction), each with a one-line caption. The design system's old rule of
  "no red button" became D3: one tinted danger button per screen, and its
  confirming step stays the primary.
- **Delete copy.** The confirmation page said a delete "cannot be undone from
  the web app". It can: the API soft-deletes, and Recently deleted restores. The
  copy now says so.

## 2. What the wrap-up found

The review found three defects in the new editing code, each confirmed by a
test that failed first:

1. A second title saved while the first was still on its way was dropped; it
   is now queued and sent after the first settles.
2. A different value committed while the same field was saving joined the
   first save and was lost, and the first answer overwrote the newer typing on
   screen. A commit during a save now waits and saves again (a no-op when the
   value is unchanged), and an answer only replaces the draft if the draft is
   still what was sent.
3. In WebKit, the Enter that ends an input-method word arrives with
   `isComposing` false and `keyCode` 229, and saved a half-typed title. That
   Enter is now ignored.

Two smaller review notes (a "Saved" timer and a late save after moving to the
next document) were checked and are not defects: the page clears its document
on every route change, so the editors remount and the old instance's timer or
save touches nothing on screen. Confirmed by reading `DocumentDetailView.vue`'s
route watcher and the `v-if="doc"` around both editors.

Checks on the final tree: backend suite 4,206 passed plus the route-policy test
(it fails locally only while `frontend/dist` exists, as before); vitest 2,389
passed; Playwright 280 passed across the five projects against a local stack,
after one spec's failure was traced to a document edited by hand in the local
data and restored.

## 3. What is deliberately not done

- Existing documents keep their kind. Reclassifying the archive's tax letters
  is a separate step after deploy, done from a list the owner approves.
- Kinds a household adds itself still never reach extraction (#307).
- Two design-system mismatches found on the way are filed, not fixed: the
  `focus` token's usage text (#308) and `AppButton`'s `disabled` against the
  Button card's `aria-disabled` (#309).
- The back link keeps `AppBackLink`'s filled arrow rather than the mockup's
  stroke chevron, to stay out of a shared component.
