# Where a kind's hint for the AI goes

**Question:** a kind can carry a short hint that the AI reads when it picks a kind for a new document. Where does the hint show, and where is it written, in the Kinds card of Household settings? The Senders and Recipients cards stay as they are.

**Status:** decided

**Link:** https://claude.ai/artifact/KZBUiMAKT3Cj9KQjWC7kGG

## Options

- **A.** The hint sits under the kind's name, at most two lines, in `ink-secondary` at 13px. Adding a kind asks for a name and an optional hint. "Rename" becomes "Edit" and opens both fields. (Recommended: every hint is visible without a click, so a wrong one gets noticed.)
- **B.** The list and the add line stay as they are. A kind with a hint gets a "Hint" marker. "Edit" opens the name and the hint.
- **C.** The list as in A. The add line keeps one field, with an "Add a hint for the AI" link that opens the hint field.

## Decision

2026-12-12: the owner picked **A** ("A: under the name"). Recorded in [docs/brand.md](../../../../docs/brand.md) §4. Built in `frontend/src/views/admin/TaxonomyCrudPanel.vue` for the Kinds card only.

## Rounds

- **1, 2026-12-12:** the first options, for issue 307.
