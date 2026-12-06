/**
 * The bar charts' shared drawing rules (design system, ChartStyle card), used
 * by `SpendingChart.vue` and `DocumentsAddedChart.vue` so the two read as one
 * system and cannot drift apart: bar width, the segment gap, the fonts, and
 * the `quiet` stub an empty period draws at the zero line.
 *
 * Colours are not decided here. Each chart resolves its roles with
 * `chartColour()` (`@/utils/splitPalette`) and hands this module a `paint`
 * function, because only the chart knows the current theme.
 */

// Bar width: about two thirds of each period's slot, so bars stay thick when
// a wide card holds few periods and shrink to fit when it holds many; capped
// so a chart of two or three periods does not draw slabs. Chart.js sizes a
// bar as slot x categoryPercentage x barPercentage; the empty-period stub
// uses the same arithmetic.
export const CATEGORY_SHARE = 0.7
export const BAR_PERCENT = 0.9
export const MAX_BAR = 120
// The surface-coloured gap between stacked segments, drawn as each bar's
// border. Chart.js paints a border inside the bar, so a bar's colour is
// `barWidth - 2 * SEGMENT_GAP` wide; the empty-period stub matches that.
export const SEGMENT_GAP = 2

export function barWidth(slot: number): number {
  return Math.min(MAX_BAR, slot * CATEGORY_SHARE * BAR_PERCENT)
}

// A canvas does not inherit the page's font, so the chart names it: the
// brand's `--font-sans`, read from the tokens when a chart is set up (not at
// import, which can run before the stylesheet is in the page). Ticks are
// `type-small` (12.5px), the smallest text in the app; the tooltip is
// `type-body` (14px), its period and total at 600 like a label.
const FALLBACK_FONT = 'system-ui, sans-serif'

export interface ChartFonts {
  tick: { family: string; size: number }
  tooltip: { family: string; size: number; lineHeight: number }
  tooltipStrong: { family: string; size: number; lineHeight: number; weight: number }
}

export function chartFonts(): ChartFonts {
  const family =
    (typeof document === 'undefined'
      ? ''
      : getComputedStyle(document.documentElement).getPropertyValue('--font-sans').trim()) || FALLBACK_FONT
  const tooltip = { family, size: 14, lineHeight: 1.5 }
  return { tick: { family, size: 12.5 }, tooltip, tooltipStrong: { ...tooltip, weight: 600 } }
}

// The stub for an empty period: 3px of `quiet` at the zero line, as wide as a
// bar's colour, rounded like one. Drawn by a plugin rather than as a dataset,
// so it has no value, no tooltip, no click target and no band, and it stays
// when a legend hides every band (the period is empty either way).
const STUB_HEIGHT = 3

export interface StubChart {
  ctx: CanvasRenderingContext2D
  scales: Record<string, { width: number; getPixelForValue: (value: number) => number }>
  data: { labels?: unknown[] }
}

export interface EmptyPeriodStub {
  id: 'emptyPeriodStub'
  afterDatasetsDraw(chart: StubChart): void
}

/**
 * The Chart.js plugin that draws a `quiet` stub on every period
 * `isEmptyPeriod` names. `paint` turns a role reference (`var(--quiet)`) into
 * the colour for the current theme; it is called at draw time, so a theme
 * switch repaints the stub with the bars.
 */
export function emptyPeriodStub(
  isEmptyPeriod: (index: number) => boolean,
  paint: (colour: string) => string,
): EmptyPeriodStub {
  return {
    id: 'emptyPeriodStub',
    afterDatasetsDraw(chart: StubChart): void {
      const labels = chart.data.labels ?? []
      const x = chart.scales.x
      const y = chart.scales.y
      if (!x || !y || labels.length === 0) return
      const width = barWidth(x.width / labels.length) - 2 * SEGMENT_GAP
      const zero = y.getPixelForValue(0)
      const { ctx } = chart
      ctx.save()
      ctx.fillStyle = paint('var(--quiet)')
      labels.forEach((_label, index) => {
        if (!isEmptyPeriod(index)) return
        ctx.beginPath()
        ctx.roundRect(x.getPixelForValue(index) - width / 2, zero - STUB_HEIGHT, width, STUB_HEIGHT, STUB_HEIGHT / 2)
        ctx.fill()
      })
      ctx.restore()
    },
  }
}
