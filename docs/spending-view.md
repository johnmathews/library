# The spending view

**Status:** active. **Last updated:** 2026-12-07 (§2: a card's bar opens the chart with the panel on that bar; §6: Count once merges an invoice and a receipt counted twice, #296). Earlier the same day (§1: the tooltip is a popover over the page, so a short card chart no longer cuts it off, #294; earlier the same day, the fixed Documents added card above the saved charts). Before that, 2026-12-05 (§4: drafting also stops at a daily AI cap). Before that, 2026-12-05 (§1: what a viewer, a demo visitor included, no longer sees: no card menu or dragging, no proposals, no save, no Edit rule; earlier the same day, §4: empty periods fill to the range's edges; §5: negative money takes a true minus). Earlier entries are in this file's history.
**Last verified:** 2026-12-07 — method: partial, §2's card click and §6's two corrections read against `SpendingCard.vue`, `spending/drillQuery.ts`, `SpendingWorkspaceView.vue` and `DrillCellBody.vue`, and run by `e2e/chart-drill.spec.ts` on all three projects. Earlier the same day, the tooltip paragraph checked in a browser on the local stack (demo cards and the workspace chart at 1280, 656 and 375px, light and dark; a click under the tooltip opened the drill panel) and by `e2e/chart-tooltip.spec.ts` on all three projects. Earlier the same day, §1's card sentence read against `SpendingBoardView.vue` (the card precedes the grid and the empty state) and `DocumentsAddedChart.vue`; `SpendingChart.vue`'s move of its style helpers to `utils/chartStyle.ts` changes nothing this doc says, checked by its vitest spec. Before that, 2026-12-05 — method: partial, §4's cap wording read against `llm/metering.py`; before that, 2026-12-05: partial, §1's viewer paragraph read against `SpendingBoardView.vue`, `SpendingWorkspaceView.vue`, `QuestionDraft.vue`, `SpendingCard.vue` and `SpendingEmptyState.vue` (each gated on `auth.canWrite`) and `auth/route_policy.py` (`POST`, `PATCH` and `DELETE /api/spending` are member routes; `preview` and `draft` viewer ones), with their vitest specs passing. Earlier the same day, §4's empty-period paragraph against `fillPeriods` and `SpendingChart.vue`, §5's refund line against `formatMoney`. Other sections were not re-checked; earlier ones are in this file's history.
**Covers:** frontend/src/views/SpendingWorkspaceView.vue, frontend/src/views/SpendingBoardView.vue, frontend/src/components/spending/, frontend/src/spending/drillQuery.ts, src/library/api/spending.py

> **Note on examples.** This repository is public. Every sender, category and
> amount below is invented.

## 1. What it is

`/charts` answers one shape of question about your archive:

> *How much am I spending on X, per month, and where is that money going?*

You write the question once, it is saved, and it stays answerable as new
documents arrive. A saved question is called a **chart**. The board at
`/charts` is your collection of them; opening one gives you the **workspace**,
where you change how it is sliced and follow any number back to the documents
it came from. Above the saved charts the board always shows one fixed card,
**Documents added**: how many documents arrived each month for the last twelve
months, by how each arrived. It is not a saved chart and has no workspace
([frontend.md](frontend.md) describes it).

It is built on the money the archive already knows about — the amounts
extraction pulled out of your documents, the facet labels on them, and the
payment-identity rules that stop one payment documented twice from counting
twice. [`charts.md`](charts.md) documents that engine; this document is about
using it.

**A viewer reads the charts and does not change them.** Saving, renaming,
deleting, reordering and editing a chart's rule are a member's (the API
refuses a viewer them with `403`), so for a viewer of the household, a
visitor to the public demo included, the page leaves those controls out
rather than offering buttons that fail: a card has no overflow menu and does
not drag (§2), an empty board shows one sentence instead of proposals (§2),
the question box drafts and previews but says that only a member, an admin
or an owner can save a chart (§3), and the workspace has no **Edit rule**
(§4). Grain, range, split, currency and the legend still work, since they
change only what is shown.

## 2. The board (`/charts`)

One card per saved chart. Each card shows:

- **the chart's name**;
- **a headline figure** — the most recent **complete** period, named ("July"),
  with the change from the period before it. The current, partial period is
  drawn on the chart but is never the headline: a half-finished month compared
  against a full one is a comparison that is always wrong and never looks it;
- **a compact chart** of the last twelve periods. Clicking one of its bars
  opens the chart's page with the panel (§6) already on that bar: the card is
  too small to drill in place. The address carries the bar
  (`?drill=<period>&value=<split value>`, or `segment=none` / `segment=other`
  for the unlabelled bucket and "Other"), and the page drops it once the panel
  is open, so a reload does not open it again;
- **a legend** naming the split values in play;
- **a needs-attention line**, when the chart's own accounting has something
  unresolved (see §5).

The delta is deliberately **not coloured** red or green. Spending going up is
not good or bad without knowing what it was spent on, and colouring it would
assert a judgement the archive cannot make.

Cards are ordered by you, never by size. Reorder by dragging a card, or from
its overflow menu — **Move up** / **Move down**, which is the keyboard-reachable
path and does exactly the same thing. The menu also holds **Rename** and
**Delete** (delete asks for confirmation first). Changing *what a chart
matches* is not on this menu: open the chart and use the rule editor (§4.1).

If you have no charts yet, the board offers **proposals** instead: "All
spending" first, then the facet values with the most money behind them, each
with its document count and date span. Accepting one saves it as an ordinary
chart. Ignoring them costs nothing — they are proposals, not something the
system creates on your behalf.

## 3. Asking a question

The board's input takes plain language — *"how much do I spend on software"* —
and drafts a chart from it. Because the vocabulary of facets is a closed set,
there are **three** possible outcomes, and the view distinguishes them:

| outcome | what you see |
| --- | --- |
| **expressible** | the rule it derived, the split it proposes, and a live preview. Save it. |
| **partly expressible** | the same, **labelled an approximation**, plus what it could not use. Save it if the approximation is what you meant. |
| **not expressible** | what it could not use, and **no preview**. Save is disabled. |

There are two reasons something goes unused, and the message says which. Most
often a word is simply **not in the vocabulary**. Less obviously, a filter can
be dropped because it **cannot be combined** with one already there: a document
carries at most one value per facet, so *"software and services spending"* can
be filtered to one of them but not to both at once. Asking for both would match
nothing at all, and a chart of nothing looks exactly like having spent nothing
— so the draft keeps the first filter, tells you the second was left out, and
labels the result an approximation.

The third case matters more than it looks. If none of your question survived
translation, the rule left over would match *every* row in the archive — so
previewing it would answer a narrow question with your total spending, which
is the most confidently wrong answer this feature could give. It shows you
nothing instead, and tells you which words it did not recognise.

Drafting asks Claude, so it counts against the household's monthly AI budget,
and its daily one where set ([llm-backends.md §9.3](llm-backends.md)). When either is used up the draft
answers `429`, and the view shows an **AI budget used** banner with the
server's message (what was spent, and when it starts again) instead of a form
error. A member or above also gets a link to the household's AI usage tab.
A `429` for too many requests in the hour ([api.md §1.2.1](api.md)) carries
no budget code, so it shows as an ordinary form error with the server's
message.

## 4. The workspace (`/charts/:id`)

Opening a card gives you the chart at full size with a toolbar:

- **Grain** — week, month, quarter or year.
- **From / To** — the date range.
- **Split** — the chart's split axis, on or off. To change *which* facet it
  splits by — or to give a chart a split axis it never had — use the rule
  editor (§4.1).
- **Currency** — the display currency.
- **Edit rule** — opens the rule editor (§4.1). It sits beside the chart's
  title rather than in the toolbar, so it is there at every window width.

The range **filters the data** rather than clamping the axis, so the headline
figure and the drawing can never disagree with each other.

The chart is a **stacked bar** per period. The stack's height is the total,
and that total does not change when you turn the split on or off — that
invariance is the point: slicing the money differently must never change how
much of it there is. The y-axis always includes zero, because a refund can
push a bucket below the line. Its ticks are money in the chart's currency:
`EUR 200`, `−EUR 100`.

**A period with no documents** keeps its place on the axis and shows a 3px
stub at the zero line, so a gap reads as empty rather than vanishing. The API
sends no cell for such a period, so the chart fills every period at the
chart's grain (`spending/periods.ts`). With a range set, the axis runs to the
range's edges: a year whose money starts in March still starts its axis in
January. With no start date the axis begins at the first period with money.
The axis never runs past the current period, even when the range ends later,
since a stub for a period still to come would read as nothing spent. The stub
has no tooltip and opens nothing when clicked.

Bands are stacked **largest first from the baseline**, by their total over the
range, with Other on top. Hovering a bar lists every band with money in that
period, top segment first so the list reads like the bar, then the bar's
total. The chart's text follows the type scale: ticks at 12.5px, the smallest
text in the app, and the tooltip at 14px, both in the app's font.

The tooltip is a popover drawn over the page, not on the chart, so it can be
taller than the chart it belongs to. A card's chart is 112px tall, and a bar
with three or more bands used to lose its last rows and the total (#294). It
sits beside the bar and stays inside the window, on a phone too, where it
covers the bar instead. It ignores the pointer, so a click on a bar under it
still opens that bar's panel.

**The legend** names every split value with its total, largest first. Clicking one **isolates**
it; modifier-clicking **excludes** it. This is a display filter only — the
headline stays the number the archive reported, and a separate line tells you
what you are currently looking at. An isolate that quietly rewrote the headline
would break the one promise the chart makes.

### 4.1 Editing what a chart matches

**Edit rule** opens the chart's rule as a list of rows. Each row is a facet, an
**is** / **is not**, and one or more values — for example *Category is Software
or Services*. Add rows, remove them, change them. The values are a closed list
you pick from: a value that is not in the vocabulary cannot be saved, so there
is nothing to type and nothing to spell wrong. (If a value is genuinely missing,
add it in `/vocabulary` first — that is a change to the archive's vocabulary,
not to this chart.)

The same panel sets the **split axis**, including on a chart that was created
without one.

**Preview, then apply.** Preview answers the edited rule and shows you the
total and the bars it would produce. Nothing is written until you press Apply,
and Cancel leaves the saved chart exactly as it was. Unlike asking a question in
plain language (§3), previewing an edited rule involves no language model — it
is just the archive, answered again.

After you apply, the chart re-reads its numbers, so the rows you can see and the
figures underneath them are never describing different rules.

Three things it will tell you about rather than silently allow:

- **Removing the last row** leaves a chart that matches *all* spending in the
  archive. That is a legitimate chart — it is what "All spending" is — but it is
  rarely what you meant by deleting a filter, so it asks you to confirm.
- **Two "is" rows on the same facet** can never both be true: a document has one
  category, one cost type, and so on. Such a rule matches nothing at all, and
  the editor says so rather than letting you save a chart that reads "you spent
  nothing".
- **A value that has been deleted or merged** in the vocabulary since the chart
  was saved shows as a flagged row you can fix. It is never quietly dropped —
  quietly dropping it would change what the chart matches without telling you,
  and this editor is how you repair exactly that situation.

**The chart's question text is not rewritten.** The heading keeps the question
you originally asked; the rows are the authoritative statement of what the chart
matches. That is deliberate: only you can say whether a reworded rule still
answers the same question, and a heading the system rewrote for you would be
asserting something it cannot check. If the heading no longer reads right,
rename the chart (§2).

## 5. The footer: nothing is excluded silently

Under every chart is an accounting of everything the chart's rule touched but
its total did **not** count. This is the part worth reading.

```
EUR 1,155.18 across 15 payments from 18 documents
  including 1 refund netted off              −EUR 49.00

  excluded from the total
     2 coverage_limit                     EUR 20,000.00
     1 estimate                              EUR 450.00
  needs attention
     3 documents uncategorised                EUR 89.20
     1 document labelled differently          EUR 42.00
  could not be converted
     SEK · 1 document                        SEK 450.00
```

Three blocks, and the distinction between them is the whole idea:

- **A refund is netted, never excluded.** It *is* in the total and it lowers
  it. Listing it as excluded would read as money the chart ignored, which is
  the opposite of what happened.
- **Excluded from the total** is money correctly not counted as spending — a
  policy's coverage ceiling, a quote, an opening balance.
- **Needs attention** is money nothing has *decided* about yet: a document
  whose amount has no kind, one carrying no label the rule could match, one
  with no usable date, or a payment whose two documents (a bill and its
  receipt, say) carry different labels, so it counts under the other label
  and not this one. This is the archive's worst failure mode made visible —
  a document the extractor mislabelled would otherwise vanish from every chart
  with no way to notice.
- **Could not be converted** is money with no exchange rate for its date. It
  always shows a document count beside the amount, because an unconvertible
  payment and an equal unconvertible refund net to `0.00` across two
  documents — which without the count would read as "nothing missing".

Every count in the first two blocks is a button: click it to see exactly which
documents are behind it. Refund count and the unconvertible rows are plain
figures — there is no per-document list behind those (see §8).

One thing to know when reading it: **"documents" means three different things**
in that footer, and they are not additive. The header line counts documents
that reached the total; a needs-attention row counts documents in that
category; the unconvertible row is an upper bound. Each is correct on its own
terms. Do not add them together.

## 6. Following a number to its documents

Clicking a bar opens a panel listing the payments that make up it, each
expandable to the documents behind it. It is a panel, not a tooltip — it stays
open while you work.

From there you can fix what you find, in place:

- **edit a document's facet labels** — the usual editor, inline;
- **split a payment** — "Not the same payment" under a document, when two
  documents were wrongly treated as one payment;
- **merge two payments** — when an invoice and a receipt for the same amount
  sit next to each other as two payments, a line between them asks whether
  they are one, with a **Count once** button. Nothing is merged until you
  click it, and the chart and the panel then reload with the payment counted
  once. It is offered only for an invoice beside a receipt: two receipts of
  the same amount are as likely two real purchases. A viewer sees neither
  correction.

That is the point of the design: a correction is made where the problem is
noticed, not somewhere else afterwards.

The payments listed always add up to the bar you clicked. The **documents**
under a payment may not — a merged pair, a group member dated outside the
period, or an unconvertible member can all appear in the list without
contributing. The payment's own figure is the one that matches the bar.

The same panel opens from a footer count, listing that category's documents
instead. On a large category it pages, and says so — "100 of 340" — rather
than silently showing you the first hundred.

## 7. Colour

A split value keeps the same colour across a chart's whole lifetime, so a
category does not change colour when you change the range or the grain. The
palette has **five** slots, the design system's chart colours `category-1` to
`category-5` (the same set as Family Finances). The design system's gate checks
each against the chart background in both light and dark mode, and the values
come from its tokens at runtime, so a palette change is a change to
`tokens.json` ([brand.md](brand.md) §3).

Past five values, the smallest are folded into a single **Other (N)** band in
`category-other`.
The fold never changes the total — it is a grouping, not an omission — and
clicking it shows what went into it, with each value clickable in turn.

The stub for a period with no documents is `quiet`, the colour of nothing to
read; it is not a band and never takes a slot.

If you want a specific colour for a specific value, set it in the vocabulary
panel; a stored colour always wins.

## 8. What it does not do yet

Stated plainly, so you do not go looking:

- **A chart's question text is not rewritten when you edit its rule** (§4.1).
  The heading can end up describing a question the rule no longer answers;
  renaming it is manual and deliberate.
- **Unconvertible money has no drill-through.** It is a merge of two separately
  reported lists and does not carry document ids, so it shows as a figure with
  a count and no list. [`charts.md`](charts.md) §13 has the detail.
- **"Needs attention" is scoped to the chart's own window.** A document with an
  undecided amount outside every chart's date range is counted nowhere. There
  is no archive-wide backlog view.
- **There is no export.** No CSV or image download from this view.

## 9. Where the numbers come from

Briefly, because it explains several behaviours above:

- Amounts come from documents' extracted `amount_total`, with an
  `amount_kind` saying what the number *means* — a payment, a refund, a
  coverage ceiling, an estimate. The kind decides the sign and whether it
  counts at all.
- One real payment documented twice (an emailed invoice and a downloaded
  receipt, say) is collapsed to a single payment, so it is counted once.
- A document split across several categories contributes each part
  separately.
- Conversion to the display currency uses the rate for each document's own
  date, not today's.

The full model is in [`money-facts.md`](money-facts.md) (what an amount means,
and payment identity) and [`charts.md`](charts.md) (the query engine, the
footer's categories, and the API).
