import { describe, it, expect, afterEach } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import ChartTooltip from '../ChartTooltip.vue'
import type { TooltipView } from '@/utils/chartTooltip'

const VIEW: TooltipView = {
  title: '2026-10-01',
  rows: [
    { text: 'Energy: EUR 20.00', colour: 'rgb(170, 0, 0)' },
    { text: 'Rent: EUR 10.00', colour: 'rgb(0, 170, 0)' },
  ],
  footer: 'Total: EUR 30.00',
  anchor: { x: 40, y: 30 },
}

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

function mountTip(view: TooltipView | null): VueWrapper {
  // A host that stands in for the chart's own box: the tooltip must not be in it.
  const host = document.createElement('div')
  host.id = 'chart-host'
  document.body.appendChild(host)
  wrapper = mount(ChartTooltip, { props: { view }, attachTo: host })
  return wrapper
}

const tip = () => document.querySelector<HTMLElement>('[data-testid="chart-tooltip"]')

describe('ChartTooltip', () => {
  it('draws over the page, outside the chart, so a short chart cannot clip it (#294)', () => {
    mountTip(VIEW)
    expect(tip()).not.toBeNull()
    expect(document.getElementById('chart-host')!.contains(tip())).toBe(false)
    expect(tip()!.parentElement).toBe(document.body)
  })

  it('shows the period, every row with its swatch, and the total last', () => {
    mountTip(VIEW)
    const el = tip()!
    expect(el.querySelector('[data-testid="chart-tooltip-title"]')!.textContent).toBe('2026-10-01')
    const rows = [...el.querySelectorAll('[data-testid="chart-tooltip-row"]')]
    expect(rows.map((r) => r.textContent!.trim())).toEqual(['Energy: EUR 20.00', 'Rent: EUR 10.00'])
    const swatches = rows.map((r) => (r.querySelector('[data-testid="chart-tooltip-swatch"]') as HTMLElement).style.backgroundColor)
    expect(swatches).toEqual(['rgb(170, 0, 0)', 'rgb(0, 170, 0)'])
    const footer = el.querySelector('[data-testid="chart-tooltip-footer"]')!
    expect(footer.textContent!.trim()).toBe('Total: EUR 30.00')
    expect(el.lastElementChild).toBe(footer)
  })

  it('leaves the pointer to the chart, so a click under it still drills', () => {
    mountTip(VIEW)
    expect(tip()!.classList.contains('pointer-events-none')).toBe(true)
  })

  it('has no total line when there is no footer, and is gone when there is no view', async () => {
    const w = mountTip({ ...VIEW, footer: '' })
    expect(tip()!.querySelector('[data-testid="chart-tooltip-footer"]')).toBeNull()
    await w.setProps({ view: null })
    expect(tip()).toBeNull()
  })

  it('takes its fill, edge and text from the design system popover roles', () => {
    mountTip(VIEW)
    for (const cls of ['bg-panel', 'border-line', 'text-ink', 'shadow-pop', 'rounded-lg']) {
      expect(tip()!.classList.contains(cls), cls).toBe(true)
    }
  })
})
