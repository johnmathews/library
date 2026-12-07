/**
 * The bar charts' tooltip, drawn in HTML over the page instead of on the
 * canvas (issue #294). Used by `SpendingChart.vue` and
 * `DocumentsAddedChart.vue`, rendered by `ChartTooltip.vue`.
 *
 * Chart.js draws its own tooltip inside the canvas and clamps it there, so a
 * tooltip taller than the chart is cut off: on a `/charts` card (112px) a bar
 * with three bands lost its last rows and the Total. Each chart turns the
 * canvas tooltip off (`enabled: false`) and passes `external`: Chart.js still
 * builds the model (its `mode`, `itemSort`, `filter` and `callbacks` all
 * apply) and hands it here, and `ChartTooltip` draws it at a fixed position
 * over the page, kept inside the viewport.
 */
import { ref, type Ref } from 'vue'
import { useEventListener } from '@vueuse/core'

export interface Point {
  x: number
  y: number
}
export interface Size {
  width: number
  height: number
}

export interface TooltipRow {
  text: string
  /** The band's colour, as Chart.js resolved it for the hovered segment. */
  colour: string
}

/** What the tooltip shows, and where its bar is, in viewport coordinates. */
export interface TooltipView {
  title: string
  rows: TooltipRow[]
  footer: string
  anchor: Point
}

/** The parts of Chart.js's `TooltipModel` this reads. */
export interface TooltipModelLike {
  opacity: number
  title: string[]
  body: { lines: string[] }[]
  footer: string[]
  labelColors: { backgroundColor: unknown }[]
  caretX: number
  caretY: number
}

/** The argument Chart.js passes `plugins.tooltip.external`, reduced likewise. */
export interface ExternalContext {
  chart: { canvas: HTMLCanvasElement }
  tooltip: TooltipModelLike
}

/**
 * The view for a Chart.js tooltip model, or null when there is nothing to
 * show: Chart.js hid it (`opacity` 0), or the chart's `filter` left no rows,
 * as on an empty period's stub. The caret is in canvas pixels, so the
 * canvas's own offset turns it into a viewport point.
 */
export function tooltipView(model: TooltipModelLike, canvas: { left: number; top: number }): TooltipView | null {
  if (model.opacity === 0 || model.body.length === 0) return null
  return {
    title: model.title.join(' '),
    rows: model.body.map((item, i) => ({
      text: item.lines.join(' '),
      colour: String(model.labelColors[i]?.backgroundColor ?? 'transparent'),
    })),
    footer: model.footer.join(' '),
    anchor: { x: canvas.left + model.caretX, y: canvas.top + model.caretY },
  }
}

/** The gap between the bar and the tooltip, and the margin kept to the viewport's edges. */
const GAP = 12
const MARGIN = 8

/**
 * Where the tooltip's top-left corner goes: beside the bar, to its right, or
 * to its left when the right would leave the viewport; centred on the bar's
 * height. Then clamped 8px inside the viewport, so on a phone, where neither
 * side fits, it covers the bar rather than running off the screen.
 */
export function placeTooltip(anchor: Point, size: Size, viewport: Size): { left: number; top: number } {
  let left = anchor.x + GAP
  if (left + size.width > viewport.width - MARGIN) left = anchor.x - GAP - size.width
  left = Math.min(Math.max(left, MARGIN), Math.max(MARGIN, viewport.width - MARGIN - size.width))
  const top = Math.min(
    Math.max(anchor.y - size.height / 2, MARGIN),
    Math.max(MARGIN, viewport.height - MARGIN - size.height),
  )
  return { left, top }
}

/**
 * One chart's tooltip: `external` goes in the chart's tooltip options and
 * `view` to `ChartTooltip`. A scroll moves the bar under a pointer that has
 * not moved, and Chart.js only calls `external` again when the pointer
 * reaches another bar, so a scroll re-anchors the tooltip on its bar here.
 */
export function useChartTooltip(): { view: Ref<TooltipView | null>; external: (ctx: ExternalContext) => void } {
  const view = ref<TooltipView | null>(null)
  let last: ExternalContext | null = null

  function show(ctx: ExternalContext): void {
    view.value = tooltipView(ctx.tooltip, ctx.chart.canvas.getBoundingClientRect())
  }

  function external(ctx: ExternalContext): void {
    last = ctx
    show(ctx)
  }

  useEventListener(
    window,
    'scroll',
    () => {
      if (last && view.value) show(last)
    },
    { capture: true, passive: true },
  )

  return { view, external }
}
