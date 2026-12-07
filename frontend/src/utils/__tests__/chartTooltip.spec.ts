import { describe, it, expect } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import { mount } from '@vue/test-utils'

import { placeTooltip, tooltipView, useChartTooltip, type TooltipModelLike } from '../chartTooltip'

/** A Chart.js tooltip model as `external` receives it, reduced to what is read. */
function model(overrides: Partial<TooltipModelLike> = {}): TooltipModelLike {
  return {
    opacity: 1,
    title: ['2026-10-01'],
    body: [{ lines: ['Energy: EUR 20.00'] }, { lines: ['Rent: EUR 10.00'] }],
    footer: ['Total: EUR 30.00'],
    labelColors: [{ backgroundColor: '#aa0000' }, { backgroundColor: '#00aa00' }],
    caretX: 40,
    caretY: 30,
    ...overrides,
  }
}

describe('tooltipView', () => {
  it('keeps every row, in the order Chart.js sorted them, with its swatch colour', () => {
    const view = tooltipView(model(), { left: 0, top: 0 })
    expect(view?.title).toBe('2026-10-01')
    expect(view?.rows).toEqual([
      { text: 'Energy: EUR 20.00', colour: '#aa0000' },
      { text: 'Rent: EUR 10.00', colour: '#00aa00' },
    ])
    expect(view?.footer).toBe('Total: EUR 30.00')
  })

  it('anchors on the caret in page coordinates: the canvas offset plus the caret', () => {
    expect(tooltipView(model(), { left: 300, top: 450 })?.anchor).toEqual({ x: 340, y: 480 })
  })

  it('is nothing when Chart.js hides the tooltip or every row was filtered out', () => {
    expect(tooltipView(model({ opacity: 0 }), { left: 0, top: 0 })).toBeNull()
    expect(tooltipView(model({ body: [], labelColors: [] }), { left: 0, top: 0 })).toBeNull()
  })
})

describe('placeTooltip', () => {
  const viewport = { width: 375, height: 700 }
  const size = { width: 200, height: 180 }

  it('sits to the right of the caret, centred on it, when there is room', () => {
    expect(placeTooltip({ x: 50, y: 300 }, size, viewport)).toEqual({ left: 62, top: 210 })
  })

  it('flips to the left of the caret when the right side would leave the viewport', () => {
    expect(placeTooltip({ x: 300, y: 300 }, size, viewport)).toEqual({ left: 88, top: 210 })
  })

  it('stays 8px inside the viewport when neither side fits, as on a phone', () => {
    // Right: 192 + 12 + 200 > 367; left: 192 - 12 - 200 < 8.
    expect(placeTooltip({ x: 192, y: 300 }, size, viewport).left).toBe(8)
  })

  it('moves up rather than run off the bottom, and down rather than off the top', () => {
    // A bar near the bottom of a short card: the case the canvas tooltip cut off (#294).
    expect(placeTooltip({ x: 50, y: 690 }, size, viewport).top).toBe(700 - 8 - 180)
    expect(placeTooltip({ x: 50, y: 10 }, size, viewport).top).toBe(8)
  })
})

describe('useChartTooltip', () => {
  function harness() {
    let api!: ReturnType<typeof useChartTooltip>
    const wrapper = mount(
      defineComponent({
        setup() {
          api = useChartTooltip()
          return () => h('div')
        },
      }),
      { attachTo: document.body },
    )
    return { api, wrapper }
  }

  function canvasAt(rect: { left: number; top: number }): HTMLCanvasElement {
    const canvas = document.createElement('canvas')
    canvas.getBoundingClientRect = () => ({ ...rect, x: rect.left, y: rect.top }) as DOMRect
    return canvas
  }

  it('shows what Chart.js hands `external`, and hides when it hides', () => {
    const { api, wrapper } = harness()
    const canvas = canvasAt({ left: 100, top: 200 })
    const tooltip = model()
    api.external({ chart: { canvas }, tooltip })
    expect(api.view.value?.anchor).toEqual({ x: 140, y: 230 })
    api.external({ chart: { canvas }, tooltip: model({ opacity: 0 }) })
    expect(api.view.value).toBeNull()
    wrapper.unmount()
  })

  it('follows its bar when the page scrolls under a pointer that has not moved', async () => {
    const { api, wrapper } = harness()
    let top = 200
    const canvas = document.createElement('canvas')
    canvas.getBoundingClientRect = () => ({ left: 100, top, x: 100, y: top }) as DOMRect
    api.external({ chart: { canvas }, tooltip: model() })
    top = 120
    window.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(api.view.value?.anchor).toEqual({ x: 140, y: 150 })
    wrapper.unmount()
  })
})
