# The document page: what leads the eye, and how its actions look

**Question:** how the top of a document's page orders what matters once every field is edited in place, and how Re-run extraction and Delete look once they get a colour. The two-column cards, the preview and the document text stay as they are.

**Status:** decided

**Link:** https://claude.ai/artifact/JXfFeb1rhqEvznZPSjMrz2

## Options

Shown in every option: no Edit mode button. The title and every value are edited in place (hover gives a `tile` fill, editing the focus ring; Enter or blur saves, Escape reverts). Arranging cards moves to a quiet "Arrange" button.

1. The top of the page
   - **D.** Title at 26px, the summary, the amount as the one large figure with its due date, then the other properties with `ink-secondary` labels. Added/edited drop to one `type-small` line. (Recommended: keeps today's field grid and the owner's saved field choices, and lifts the money out of the row of eight.)
   - **E.** Title and summary on the left, a narrow label-left/value-right property list on the right, stacked below 640px.
2. Re-run extraction and Delete, each in its own row of the Actions card with a line saying what it does
   - **A.** Solid fills, white labels: Delete `#c52727` (dark `#d63a3a`), Re-run `#c2410c`. (Recommended: what the owner asked for; every pair clears 4.5:1 for text and 3:1 for the fill.)
   - **B.** Tinted: Delete `error-ink` on `deficit-tint`, Re-run `#9a3412` on `#ffedd5` (dark `#ffa465` on `#3a2a1e`).
   - **C.** Outline with a coloured edge and label: `error-ink`, and `#c2410c` (dark `#ff9a52`).

## Decision

2026-12-11: the owner picked **E** for the top of the page ("E. Property list right") and **B** for the buttons ("B. Tinted"). Recorded in [docs/brand.md](../../../../docs/brand.md) §4 and §6.2. B adds two colour roles, `caution` on `caution-tint`, and gives red a second meaning: an action that destroys something.

## Rounds

- **1, 2026-12-11:** the first options. Before publishing: the dark solid red was 2.9:1 on the card and moved one step brighter; the Actions rows lost a heading that repeated the button's label.
