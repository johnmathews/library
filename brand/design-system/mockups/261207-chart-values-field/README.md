# How a chart filter shows its values

**Question:** how a filter row in the chart editor shows the values it matches. Today it is a pill reading "Values : Software +1". Name, Split by, the summary line and the buttons stay as they are.

**Status:** decided

**Link:** https://claude.ai/artifact/CwGAM9Zd79DPG9sEjvn1jU

## Options

- **A.** A box the height and edge of the other inputs, listing every chosen value as a TagChip with an ×. A press on the box or on a dashed **+ Add** chip opens the facet's checklist under it. A lost value is an `attention` chip on `attention-tint` with a warning mark, still removable. Filter on and Match become narrow fixed columns and the box takes the spare width. (Recommended: every value visible, only vocabulary values can be picked, and it reuses the existing checklist, chip and popover.)
- **B.** No popover: every value of the facet as a toggle chip in the row, the chosen ones `brand-tint`. Costs height on facets with many values, and the chosen ones scatter among the rest.
- **C.** Option A's box with a filter field at its end that narrows the list and never creates a value. Costs a keyboard combobox, for lists short enough to scan.

## Decision

2026-12-07: the owner picked **A** ("A. Chip box + checklist (Recommended)"). Tracked by issue #300; recorded in `docs/frontend.md` (the `ChartRuleEditor.vue` bullet).

2026-12-07, after seeing A on the local stack: the checklist moves from a popover into a dialog with a search field ("a modal would be better to select values - the modal could let more than a single value be selected at a time, and have search filter bar"). The popover had no height cap and no search, so a long facet ran down the page. The chips in the field stay as A drew them.

## Rounds

- **1, 2026-12-07:** the first options.
- **2, 2026-12-07:** the owner's change on the local stack: pick in a dialog with search. Built straight in the app from the Dialog card, not re-mocked.
- **3, 2026-12-07:** the owner on the local stack: a wider dialog with the values in more than one column, and a subtler backdrop. Columns (two from tablet, three from desktop) and a lighter scrim, built straight in the app.
