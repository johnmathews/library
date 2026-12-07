# Chart tooltips drawn over the page

On `/charts`, hovering a bar on a saved chart's card cut the tooltip off at
the bottom of the chart: the last rows and the **Total** line could not be
read (#294). This entry records the cause, the fix and why it took that shape.

## 1. Cause

- A card's chart is 112px tall (`SpendingCard.vue`, `h-28`).
- Chart.js draws its tooltip inside the canvas and clamps it there.
- The tooltip needs about 74px plus 21px a row. Two bands already filled the
  canvas and cut the padding under the total; a third row pushed the total
  out. Confirmed in a browser on the demo household before any change.
- `DocumentsAddedChart` (224px) had the same limit at about six rows.

## 2. What changed

- **`utils/chartTooltip.ts`:** `useChartTooltip()` gives a chart an
  `external` handler and a `view`. Chart.js still builds the model, so the
  order, filter and callbacks are unchanged; `tooltipView()` turns it into
  rows with swatch colours and a viewport anchor; `placeTooltip()` puts it
  beside the bar and 8px inside the viewport.
- **`components/charts/ChartTooltip.vue`:** teleported to `body`, `fixed`,
  `pointer-events: none`, styled as the design system's popover.
- Both charts set `enabled: false` and render `ChartTooltip`. The canvas
  tooltip's fonts left `chartFonts()`, which now holds the tick font only.
- **Tests:** unit specs for the module and the component, both charts'
  specs, and `e2e/chart-tooltip.spec.ts`, which mocks a six-band card and
  measures the tooltip, the last row and the total inside the viewport on
  all three projects, light and dark. It failed on the unfixed build.

## 3. Decisions

- **One HTML tooltip for every chart, not a compact-only variant.** A
  shortened card tooltip (total first, "N more") would have been a second
  tooltip to keep in step, and it would still hide rows. Drawing over the
  page removes the height limit for every chart, the workspace's included.
- **Popover tokens rather than Chart.js's dark default.** The old tooltip
  used Chart.js's built-in black at 80%, which no token names. The system
  already defines a popover (`panel`, `line` edge, `shadow-pop`), so the
  tooltip takes it and follows the theme.
- **Re-anchor on scroll rather than hide.** Chart.js calls `external` again
  only when the pointer reaches another bar, so hiding on scroll would leave
  the tooltip gone while the pointer still rests on its bar.

## 4. Testing note

- The e2e database has no documents with amounts, so the spec answers
  `GET /api/spending` and the card's data with `page.route`, writing
  nothing to the shared backend. It walks the pointer down the middle bar
  until the tooltip opens, since where a bar's top lands depends on the axis
  Chart.js picks.
