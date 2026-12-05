# Frontend polish: the chart axis, the minus sign, dark shadows, named colours

The polish lane of the 2026-12-05 run: four small fixes, each with a test that
fails on the defect it fixes. #241, #238, #239 and #242. #240 (the Cover card
overflowing at phone width) was closed as intended: the design system lets
only the cover overflow, by design.

## What changed

- **The spending axis fills to the window's edges (#241).** `fillPeriods`
  takes the chart's window. `since` moves the left edge to its own period, so
  a year whose money starts in March starts its axis in January. The right
  edge runs to the period of `until`, capped at today's period. No `since`
  keeps the open start. `periodStart` moved from `SpendingCard.vue` into
  `spending/periods.ts` so the card and the chart share one copy.
  `SpendingChart` takes a `today` prop so tests can pin it.
- **Negative money uses a true minus (#238).** `formatMoney` writes U+2212, as
  `formatTick` and `voice.md` already did. `fromCents` keeps the ASCII hyphen
  because it is the wire format `toCents` parses.
- **Dark shadows stop voiding rings (#239).** `shadow-card` was `none` in
  dark. Tailwind paints a shadow utility and a ring in one `box-shadow` list,
  and `none` makes the whole list invalid, ring included. The dark value is
  now `0 0 #0000`, Tailwind's own empty shadow. `tokens-shadow.spec.ts` fails
  on any `none` shadow token and pins the list form that makes it harmful.
- **The raw-colour guard catches named colours (#242).** A named colour counts
  only right after a colour property and `:` or `=`, so copy ("black and white
  scans") and variables (`color: band.colour`) pass.

## Decisions

1. **A window with a start and no end runs to today's period.** The plan only
   said `until` is capped at today. A range "from September" reads as
   "September to now", so a null `until` takes today. A window with only an
   end keeps the open start.
2. **No cap on how many empty periods are filled.** At the week grain a
   multi-year window draws one stub per week. The UI's default windows are
   short, so this was left as is.
3. **`today` stays the UTC date**, as `SpendingCard` already had it. For an
   hour or two after midnight in Amsterdam the current period can lag by one.
4. **The week-grain chart test got its own four-week window** rather than a
   looser assertion. With the fill, the inherited June-to-August window would
   have drawn fourteen weeks.
5. **The named-colour list is the full CSS Color 4 set** (148 names, checked
   against Chromium's `CSS.supports`), matched only after a property. A bare
   word list would flag copy, and an "any identifier" rule would flag
   variables. The camelCase style-object keys `backgroundColor`,
   `borderColor` and `outlineColor` are covered too.

## Found on the way

- **The footer's refund figure is not guaranteed positive.** `amount_total`
  and spend-line amounts are described as magnitudes, but no write path or
  database check enforces it. A negative refund would render as two minus
  signs in the footer. Production has no negative amounts today. Proposed as
  a follow-up rather than fixed here.
- **`docs/frontend.md` covers `frontend/src/spending/`** and is re-stamped
  on the integration branch, since another lane owns it.
