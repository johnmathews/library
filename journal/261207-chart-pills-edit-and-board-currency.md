# Named value pills, Edit on a chart's card, and the board's currency

Three things the user found on `/charts` in production, right after #298.

## 1. The values pill named nothing

- In the chart editor each filter row's values sat behind a pill reading
  `Values (1)`. What the row matched was hidden until it was opened.
- `FilterPill` already takes a `valueLabel`, which the document filter bar
  uses as `<first name> +N`. The editor now does the same:
  *Values: Software*, *Values: Software +1*. A value the vocabulary has lost
  is named by its key.

## 2. Edit on a card's menu

- The card's ⋯ menu had Move up, Move down, Rename and Delete. The editor was
  only reachable by opening the chart and pressing **Edit chart**.
- The menu now has **Edit** before Rename. It goes to `/charts/{id}?edit=1`.
  The workspace opens the editor for a member, then drops the key with
  `router.replace`, as it already does for the drill query.
- An earlier Edit item had been removed because it only navigated and edited
  nothing. That reasoning had kept the menu at four items; this Edit edits.

## 3. The board's currency changed nothing on screen

- The select beside the question box only set the currency new charts are
  created in. `loadCard` fetched `/data` with no arguments, so every card
  drew in its saved `display_currency`. Choosing GBP looked broken.
- `GET /api/spending/{id}/data` already converts into any `currency` it is
  given, at each document's date (`fx.py`: the latest rate on or before it).
  Production's `fx_rates` hold one rate a year for GBP and eight other codes,
  checked with a read-only query.
- `useChartsCurrency()` now owns the preference, on the same storage key so a
  choice already made survives. The board fetches every card in it and
  reloads them all when it changes. The chart's page opens in it, and writes a
  change back, so one chart never shows in two currencies. The control gained
  a visible **Currency** label.
- Testing caught one trap: `useStorage` keeps every instance on a key in
  step, so a board left mounted by an earlier test reloaded its cards when a
  later test changed the currency. Both view specs now `enableAutoUnmount`.

## 4. Tests

- `ChartRuleEditor.spec.ts`: the pill names one value, more than one, and a
  lost one.
- `SpendingCard.spec.ts`: the menu order, and Edit's route.
- `SpendingWorkspaceView.spec.ts`: `?edit=1` opens the editor for a member
  and not for a viewer; the page opens in the board currency and writes a
  change back.
- `SpendingBoardView.spec.ts`: cards load in the board currency and reload on
  a change; the control has its label.
- Each new test failed before its change, except the empty-pill and viewer
  guards, which pin behaviour that already held.
