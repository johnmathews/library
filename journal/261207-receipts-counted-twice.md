# Receipts counted beside their invoices

A chart showed one month's spending with a sender at about twice what was
paid, and Ask gave a lower figure for the same month (#296). This entry
records the cause, the three fixes and why each took its shape. Amounts,
senders and reference numbers stay out of it: the repository is public.

## 1. Cause

- `reference` is what pairs an invoice with its receipt. Two documents whose
  references differ are never one payment: the `payment_edges` VETO runs
  before the same-day rule (R1) and the complementary-kind rule (R3).
- A receipt that prints both the invoice number it pays and its own receipt
  number was extracted with the receipt number. From about September every
  such receipt in production carried its own number, so the VETO kept it
  apart from its invoice and both were counted. Earlier receipts carried the
  invoice number and merged through R2.
- A scan of production for receipts whose text quotes a different invoice's
  reference found six pairs across two senders.

## 2. What changed

- **Production, by hand:** six `MERGE` overrides through `add_override`,
  after checking both documents of each pair existed and neither was a
  refund. The affected months then reported each payment once.
- **Extraction:** the `reference` field description (`schema.py`) and the
  amount backfill prompt (`backfill.py`) now say that on a receipt it is the
  settled invoice's number. `PROMPT_VERSION` is `2026-12-07.1`.
- **Repair:** `library repair-receipt-references` (`money/receipt_reference.py`)
  gives a receipt the reference of the one same-sender, same-amount invoice
  whose number its text quotes. Dry run by default; `--apply` writes and
  records a `reference_repaired` event with the old value.
- **Drill panel:** between an invoice and a receipt listed as two payments of
  the same amount, a line offers **Count once**, which records a `MERGE` and
  reloads the panel and the chart.
- **Board:** a click on a card's bar opens the chart's page with the panel on
  that bar (`spending/drillQuery.ts`). Before, the click did nothing.
- **Also:** a document title in the drill panel had no colour of its own and
  was near-black on the dark tile in dark mode. It now takes `ink`.

## 3. Why this shape

- **A deterministic repair, not a re-extraction.** Re-extracting would also
  overwrite fields people corrected by hand, cost a model call per receipt,
  and could still return the wrong number. The repair needs only what the
  receipt already says, and it changes one field.
- **Only when the receipt quotes exactly one invoice.** A subscription sends
  the same amount from the same sender every month; matching on amount alone
  would pair a receipt with the wrong month. The quoted number decides, and a
  receipt quoting two candidates is left alone.
- **Count once is a suggestion, not a rule.** The panel cannot tell a doubled
  payment from two real ones of the same amount. It offers the merge only
  for an invoice beside a receipt, where a double count is the likely
  reading, and does nothing until clicked. Two receipts of the same amount
  get no suggestion.
- **The card navigates instead of drilling in place.** The card is 112px
  tall; the panel belongs to the workspace, which also has the toolbar the
  panel's arguments come from. The query is dropped once read, so reload and
  Back do not reopen it.

## 4. Checks

- `tests/test_receipt_reference.py` against Postgres: a repaired pair merges
  through R2, the subscription case picks the quoted month, and no repair for
  another amount, another sender, a deleted invoice, two candidates, no
  reference or a short one; a second run finds nothing; a reference changed
  between scan and write is kept; the CLI lists by default and writes only
  with `--apply`. Dropping the "text quotes the number" condition turns the
  subscription test red.
- Unit specs for the suggestion (offered, not offered, merge then reload,
  refused merge, viewer), the query round trip, the card click and the
  workspace opening the panel from the query.
- `e2e/chart-drill.spec.ts` on chromium, mobile-webkit and tablet-webkit:
  a card's bar click opens the chart with the panel on February's bar, and
  Count once leaves one payment. It fails with the card's old no-op click.

## 5. After deploy

Run `library repair-receipt-references` in production as a dry run. The six
known pairs already merge through their overrides, so it should list those
six (their references still differ) and nothing unexpected; `--apply` only
after reading the list.
