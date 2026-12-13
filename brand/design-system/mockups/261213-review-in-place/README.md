# Reviewing a document: jump to the field, edit it in place, resolve it there

**Question:** how a document that needs review is fixed from the review strip: a reason opens the field it names, every value in the hero (the summary, the property list) is edited in place, and a green Resolve button sits on the strip and beside the flagged field. The rest of the document page stays as it is (option E of [261211](../261211-document-detail/README.md)).

**Status:** decided

**Link:** https://claude.ai/artifact/NE6afJNAcXncfaLKPkvJk5

## Options

Shown in every option: each reason on the strip is a button that scrolls to its field and highlights the row, with focus on its value (the build first opened the editor; see decision 7); "Edit Amount" in `brand` at the row's end; the detail names the value, not the storage column; only Resolve resolves a finding (the build first counted a saved edit as checking it; see decision 7); once nothing is left the strip turns green ("Verified", with Undo) and Mark verified leaves the Actions card.

1. How the amount is edited
   - **A.** One field the size of the text: the number, selected, with the currency as a grey suffix select behind a hairline. Accepts a Dutch comma. (Recommended: the currency can't be mistyped.)
   - **B.** One plain-text field holding "214.60 EUR", parsed on save ("€187,17", "187.17 EUR"), with a "Saves as …" line under it and an error line when it can't read it.
2. The green Resolve button. A solid button, white on `--candidate-confirm-fill` `#15803d` (dark: `#0b1a10` on `#3fbf6f`, since `#15803d` is 2.9:1 on the dark strip), so it reads as an action; the pale pair `--candidate-confirm` `#166534` on `--candidate-confirm-tint` `#dcfce7` (dark `#5ee08f` on `#1d3326`) is kept for the result (Resolved, the field's tick). Resolve all is the outline version. `income` is reserved for money in.
   - **C.** "Resolve" on the strip, a tick alone beside the field. (Recommended: words where there's room, compact in the narrow property list.)
   - **D.** "Resolve" in both places.
   - **E.** A tick in both places.
3. How a date is edited (round 5)
   - **F.** A field in the row, the text selected, with a calendar menu under it. Typed dates are read day before month, Dutch or English month names; without a year, the nearest one. A "Saves as" line says how it read it. (Recommended.)
   - **G.** The browser's own date field, in the row. Its day/month order follows the computer's language.
4. How a value is picked from a list (round 5)
   - **H.** The value stays put and a menu opens under it: a search box, the list with the current one ticked, "Add …" for a new one; arrow keys and Enter. Sender's suggestions use the same menu. (Recommended.)
   - **I.** The browser's own dropdown, the size of the text; the browser's own suggestions for Sender.

The title, Sender and the summary have one treatment: a field the size of their text; the summary grows as you type (Enter is a new line, Cmd+Enter or clicking away saves). The hint lines under the fields go.

A button per field needs the server to record which findings were checked: today `POST /documents/{id}/verify` verifies the whole document. With one finding the two are the same.

## Decision

- **1. The amount editor:** 2026-12-13, the owner picked **A** ("this is good. lets do option A"). One field the size of the text, the number selected, the currency as a suffix select.
- **2. The Resolve button:** 2026-12-13, label **Resolve** ("follow the pattern of established products. we use Resolve") and placement **C** ("do option C"): words on the strip, a tick button alone in the field's row.
- **3. Dates:** 2026-12-13, **F** ("F: type or calendar").
- **4. Lists (Kind, Recipient, Sender's suggestions):** 2026-12-13, **H** ("H: small menu with search").

## Rounds

- **1, 2026-12-13:** the first options. Before publishing: "Date on document" wrapped and the date was cut short, so the property column went from 300 to 360px; the title lost its ellipsis on a phone; "Edit Amount" and the detail hide below 520px.
- **2, 2026-12-13:** owner's comment on the button: "a better phrase than looks right … it should look like an action the user can initiate, and NOT like a status badge." The label became "Confirm" (Confirm all, Confirmed), and the button went from a pale tint pill to a solid green button; the tint now marks only the confirmed state.
- **3, 2026-12-13:** question 1 decided (A); option B taken off the page and question 2 moved to the top.
- **4, 2026-12-13:** owner asked whether "Fixed?" was better and what the established pattern is. Answer: Resolve, as on GitHub and Figma review comments and Sentry issues; it covers both outcomes, while an edit already resolves its reason ("Changed"). Owner: "follow the pattern of established products. we use Resolve". Labels: Resolve, Resolve all, Resolved.
- **5, 2026-12-13:** owner asked whether the other fields edit in place too. They didn't (only the title did), and the owner chose to mock them all up and ship once. Added questions 3 (dates) and 4 (lists) and the treatment for the title, Sender and summary; question 2 marked decided (C), options D and E taken off the page. Before publishing: the search box lost its border to a broader input rule, and the summary sat 6px off inside option sections.
- **6, 2026-12-13:** questions 3 (F) and 4 (H) decided; options G and I taken off the page. Every question is decided.
- **7, 2026-12-13:** owner tried the build on the local stack. A reason must bring its field into view and highlight it without opening it, so the value under review stays readable; and saving an edit must never resolve a finding: "it should only be resolved when the user clicks the resolve button". A finding that stops firing without a Resolve reads "No longer flagged" in plain text.
- **8, 2026-12-13:** owner found the row's tick-only button easy to miss. The row now carries the same green Resolve button as the strip, word and tick, so the task finishes without scrolling back up; below 640px it reverts to the tick alone. This replaces option C's tick-only row.
