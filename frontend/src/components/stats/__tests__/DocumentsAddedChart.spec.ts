import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

vi.mock('vue-chartjs', () => ({
  Bar: { name: 'Bar', props: ['data', 'options', 'plugins', 'ariaLabel'], template: '<canvas />' },
}))

const fetchDocumentsOverTime = vi.fn()
vi.mock('@/api/stats', () => ({
  fetchDocumentsOverTime: (...args: unknown[]) => fetchDocumentsOverTime(...args),
}))

import DocumentsAddedChart from '../DocumentsAddedChart.vue'
import { ApiError } from '@/api/client'
import type { DocumentsOverTime, PeriodCount } from '@/api/stats'

// jsdom does not load tokens.css, so the roles the chart reads are declared
// here with fake values that differ per role and per theme: a chart that read
// the wrong slot, or the light value in dark mode, cannot pass by coincidence
// (the real category hues are the same in both themes).
const THEME_CSS = `
[data-theme="light"] {
  --category-1: #100001; --category-2: #100002; --category-3: #100003; --category-4: #100004;
  --category-5: #100005; --category-other: #10000f;
  --panel: #1000a0; --chart-grid: #1000d0; --control-border: #1000e0; --ink-secondary: #1000f0; --quiet: #100099;
}
:root { --font-sans: TestSans; }
.dark {
  --category-1: #200001; --category-2: #200002; --category-3: #200003; --category-4: #200004;
  --category-5: #200005; --category-other: #20000f;
  --panel: #2000a0; --chart-grid: #2000d0; --control-border: #2000e0; --ink-secondary: #2000f0; --quiet: #200099;
}`
let themeStyle: HTMLStyleElement
beforeEach(() => {
  themeStyle = document.createElement('style')
  themeStyle.textContent = THEME_CSS
  document.head.appendChild(themeStyle)
  fetchDocumentsOverTime.mockReset()
})
afterEach(() => {
  themeStyle.remove()
  localStorage.clear()
  document.documentElement.classList.remove('dark')
})

// --- Fixtures ----------------------------------------------------------
//
// Three months, the middle one empty, the last one still running. Import is
// the largest source and email one of the smallest, so a colour assigned by
// rank would give import `category-1`; by identity it must be `category-4`.
// api and mcp each appear once and fold into one Other band.
const TODAY = '2026-12-07'

const ROWS: PeriodCount[] = [
  { period: '2026-10', period_start: '2026-10-01', count: 7, by_source: { import: 5, email: 1, api: 1 } },
  { period: '2026-11', period_start: '2026-11-01', count: 0, by_source: {} },
  {
    period: '2026-12',
    period_start: '2026-12-01',
    count: 5,
    by_source: { upload: 2, consume: 1, note: 1, mcp: 1 },
  },
]

function series(rows: PeriodCount[] = ROWS, partial = true): DocumentsOverTime {
  const total = rows.reduce((n, r) => n + r.count, 0)
  return {
    result_type: 'count_over_time',
    rows,
    coverage: { matched: total, included: total, excluded: {}, needs_review: 0 },
    timeline: {
      date_field: 'added',
      interval: 'month',
      time_zone: 'Europe/Amsterdam',
      first_period: rows[0]?.period ?? '2026-01',
      last_period: rows[rows.length - 1]?.period ?? '2026-12',
      partial_last_period: partial,
    },
  }
}

async function mountLoaded(data: DocumentsOverTime = series()): Promise<VueWrapper> {
  fetchDocumentsOverTime.mockResolvedValue(data)
  const wrapper = mount(DocumentsAddedChart, { props: { today: TODAY } })
  await flushPromises()
  return wrapper
}

interface BarDataset {
  label: string
  data: number[]
  backgroundColor: string
  borderColor: string
}
interface TooltipCallbacks {
  title: (items: { dataIndex: number }[]) => string
  label: (ctx: { datasetIndex: number; dataIndex: number }) => string
  footer: (items: { dataIndex: number }[]) => string
}
interface BarProps {
  plugins: { id: string; afterDatasetsDraw: (chart: StubChart) => void }[]
  ariaLabel?: string
  data: { labels: string[]; datasets: BarDataset[] }
  options: {
    scales: {
      x: { stacked: boolean; ticks: { color: string; font: { size: number } } }
      y: {
        stacked: boolean
        beginAtZero: boolean
        ticks: { precision: number; color: string; font: { size: number }; callback: (v: number | string) => string }
      }
    }
    plugins: { tooltip: { callbacks: TooltipCallbacks; filter: (item: { dataIndex: number; raw: unknown }) => boolean } }
  }
}
function barProps(wrapper: VueWrapper): BarProps {
  return wrapper.findComponent({ name: 'Bar' }).props() as unknown as BarProps
}

interface StubChart {
  ctx: {
    fillStyle: string
    beginPath: () => void
    roundRect: (...a: number[]) => void
    fill: () => void
    save: () => void
    restore: () => void
  }
  scales: { x: { width: number; getPixelForValue: (i: number) => number }; y: { getPixelForValue: (v: number) => number } }
  data: { labels: string[] }
}
function drawStubs(wrapper: VueWrapper): { rects: number[][]; fill: string } {
  const plugin = barProps(wrapper).plugins.find((p) => p.id === 'emptyPeriodStub')!
  const rects: number[][] = []
  let fill = ''
  plugin.afterDatasetsDraw({
    ctx: {
      set fillStyle(v: string) {
        fill = v
      },
      get fillStyle() {
        return fill
      },
      beginPath: () => {},
      roundRect: (...a: number[]) => rects.push([...a]),
      fill: () => {},
      save: () => {},
      restore: () => {},
    },
    scales: { x: { width: 300, getPixelForValue: (i) => 50 + i * 100 }, y: { getPixelForValue: () => 150 } },
    data: { labels: barProps(wrapper).data.labels },
  })
  return { rects, fill }
}

describe('DocumentsAddedChart: the request', () => {
  it('asks for the last 12 months: from the first day of the month 11 months back', async () => {
    await mountLoaded()
    expect(fetchDocumentsOverTime).toHaveBeenCalledWith({ dateFrom: '2026-01-01' })
  })

  it('crosses a year boundary when counting back', async () => {
    fetchDocumentsOverTime.mockResolvedValue(series())
    mount(DocumentsAddedChart, { props: { today: '2026-03-15' } })
    await flushPromises()
    expect(fetchDocumentsOverTime).toHaveBeenCalledWith({ dateFrom: '2025-04-01' })
  })

  it('counts back from today in Amsterdam, not in UTC or the browser zone', async () => {
    // 23:30 UTC on 30 November is already 00:30 on 1 December in Amsterdam,
    // the zone the server counts in, so the window ends with December.
    vi.useFakeTimers({ now: new Date('2026-11-30T23:30:00Z'), toFake: ['Date'] })
    try {
      fetchDocumentsOverTime.mockResolvedValue(series())
      mount(DocumentsAddedChart)
      await flushPromises()
      expect(fetchDocumentsOverTime).toHaveBeenCalledWith({ dateFrom: '2026-01-01' })
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('DocumentsAddedChart: the bars', () => {
  it('draws one bar per row, in the order the rows came', async () => {
    const { labels } = barProps(await mountLoaded()).data
    expect(labels).toHaveLength(3)
    expect(labels.slice(0, 2)).toEqual(['Oct 2026', 'Nov 2026'])
  })

  it('stacks the bars on a y axis that starts at zero', async () => {
    const { scales } = barProps(await mountLoaded()).options
    expect(scales.x.stacked).toBe(true)
    expect(scales.y.stacked).toBe(true)
    expect(scales.y.beginAtZero).toBe(true)
  })

  it('colours each source by its identity, never its rank; api and mcp fold into Other', async () => {
    const { datasets } = barProps(await mountLoaded()).data
    // Largest band on the baseline, Other on top; colours fixed per source.
    expect(datasets.map((d) => d.label)).toEqual(['Import', 'Upload', 'Email', 'Scan folder', 'Note', 'Other'])
    expect(datasets.map((d) => d.backgroundColor)).toEqual([
      '#100004', // import  -> category-4
      '#100002', // upload  -> category-2
      '#100001', // email   -> category-1
      '#100003', // consume -> category-3
      '#100005', // note    -> category-5
      '#10000f', // api+mcp -> category-other
    ])
  })

  it('keeps a source on its slot when it is the only one', async () => {
    const onlyNotes = series([{ period: '2026-12', period_start: '2026-12-01', count: 2, by_source: { note: 2 } }])
    const { datasets } = barProps(await mountLoaded(onlyNotes)).data
    expect(datasets.map((d) => [d.label, d.backgroundColor])).toEqual([['Note', '#100005']])
  })

  it('puts each band\'s count in each month, with Other summing api and mcp', async () => {
    const { datasets } = barProps(await mountLoaded()).data
    const byLabel = Object.fromEntries(datasets.map((d) => [d.label, d.data]))
    expect(byLabel).toEqual({
      Import: [5, 0, 0],
      Upload: [0, 0, 2],
      Email: [1, 0, 0],
      'Scan folder': [0, 0, 1],
      Note: [0, 0, 1],
      Other: [1, 0, 1],
    })
  })

  it('paints the dark values when the dark theme is on', async () => {
    localStorage.setItem('vueuse-color-scheme', 'dark')
    const { datasets } = barProps(await mountLoaded()).data
    expect(datasets[0]!.backgroundColor).toBe('#200004')
    expect(datasets.every((d) => d.borderColor === '#2000a0')).toBe(true)
  })

  it('writes whole-number counts on the y axis, in ink-secondary at type-small', async () => {
    const { y, x } = barProps(await mountLoaded()).options.scales
    expect(y.ticks.precision).toBe(0)
    expect(y.ticks.callback(3)).toBe('3')
    expect(y.ticks.callback(1200)).toBe('1,200')
    expect(y.ticks.color).toBe('#1000f0')
    expect(y.ticks.font.size).toBe(12.5)
    expect(x.ticks.font.size).toBe(12.5)
  })

  it('names the canvas for a screen reader and points it at the table', async () => {
    expect(barProps(await mountLoaded()).ariaLabel).toMatch(/table/i)
  })
})

describe('DocumentsAddedChart: the tooltip', () => {
  it('lists each source with its count, then the month\'s total', async () => {
    const { callbacks } = barProps(await mountLoaded()).options.plugins.tooltip
    expect(callbacks.label({ datasetIndex: 0, dataIndex: 0 })).toBe('Import: 5')
    expect(callbacks.footer([{ dataIndex: 0 }])).toBe('Total: 7')
    expect(callbacks.title([{ dataIndex: 2 }])).toBe('Dec 2026 (so far)')
  })

  it('shows nothing for an empty month or a source with nothing in it', async () => {
    const { filter } = barProps(await mountLoaded()).options.plugins.tooltip
    expect(filter({ dataIndex: 1, raw: 0 })).toBe(false)
    expect(filter({ dataIndex: 0, raw: 0 })).toBe(false)
    expect(filter({ dataIndex: 0, raw: 5 })).toBe(true)
  })

  // The same HTML tooltip as the spending charts (#294): drawn over the page,
  // so it is never clipped by the chart's own height.
  it('draws no tooltip on the canvas; the HTML tooltip shows the rows and the total', async () => {
    const wrapper = await mountLoaded()
    const tooltip = barProps(wrapper).options.plugins.tooltip as unknown as {
      enabled: boolean
      external: (ctx: { chart: { canvas: HTMLCanvasElement }; tooltip: object }) => void
    }
    expect(tooltip.enabled).toBe(false)
    tooltip.external({
      chart: { canvas: document.createElement('canvas') },
      tooltip: {
        opacity: 1,
        title: ['Oct 2026'],
        body: [{ lines: ['Email: 2'] }, { lines: ['Import: 5'] }],
        footer: ['Total: 7'],
        labelColors: [{ backgroundColor: '#100002' }, { backgroundColor: '#100001' }],
        caretX: 10,
        caretY: 10,
      },
    })
    await wrapper.vm.$nextTick()
    const tip = document.querySelector('[data-testid="chart-tooltip"]')!
    expect(tip.querySelectorAll('[data-testid="chart-tooltip-row"]')).toHaveLength(2)
    expect(tip.querySelector('[data-testid="chart-tooltip-footer"]')!.textContent!.trim()).toBe('Total: 7')
    wrapper.unmount()
  })
})

describe('DocumentsAddedChart: an empty month', () => {
  it('keeps its place on the axis and draws one quiet stub at the zero line', async () => {
    const { rects, fill } = drawStubs(await mountLoaded())
    // Only the middle month (index 1) is empty. 300px / 3 months * 0.63 =
    // 63px, minus the 2px segment gap on each side: 59px wide, 3px tall.
    expect(rects).toEqual([[150 - 29.5, 150 - 3, 59, 3, 1.5]])
    expect(fill).toBe('#100099')
  })

  it('draws no stub when every month has documents', async () => {
    const full = series(ROWS.filter((r) => r.count > 0))
    expect(drawStubs(await mountLoaded(full)).rects).toEqual([])
  })
})

describe('DocumentsAddedChart: the month still running', () => {
  it('labels the last month "so far" and says why', async () => {
    const wrapper = await mountLoaded()
    expect(barProps(wrapper).data.labels[2]).toBe('Dec 2026 (so far)')
    expect(wrapper.get('[data-testid="documents-added-partial"]').text()).toBe(
      'December 2026 is not over yet. Its bar counts the documents added so far.',
    )
  })

  it('labels a finished last month plainly', async () => {
    const wrapper = await mountLoaded(series(ROWS, false))
    expect(barProps(wrapper).data.labels[2]).toBe('Dec 2026')
    expect(wrapper.find('[data-testid="documents-added-partial"]').exists()).toBe(false)
  })
})

describe('DocumentsAddedChart: the legend and headline', () => {
  it('names every band with its total over the range, each swatch beside its label', async () => {
    const wrapper = await mountLoaded()
    const rows = wrapper.findAll('[data-testid="documents-added-legend-row"]')
    expect(rows.map((r) => r.get('[data-testid="documents-added-legend-label"]').text())).toEqual([
      'Import',
      'Upload',
      'Email',
      'Scan folder',
      'Note',
      'Other',
    ])
    expect(rows.map((r) => r.get('[data-testid="documents-added-legend-count"]').text())).toEqual([
      '5',
      '2',
      '1',
      '1',
      '1',
      '2',
    ])
    // A swatch never stands alone: each row holds a swatch AND its label.
    for (const row of rows) expect(row.find('[data-testid="documents-added-legend-swatch"]').exists()).toBe(true)
    // The DOM swatch paints the role itself, so it follows the theme.
    expect(rows[0]!.get('[data-testid="documents-added-legend-swatch"]').attributes('style')).toContain(
      'var(--category-4)',
    )
  })

  it('says what Other holds', async () => {
    const wrapper = await mountLoaded()
    expect(wrapper.get('[data-testid="documents-added-legend-other-members"]').text()).toBe('API and MCP')
  })

  it('heads the card with the range\'s total, counted exactly', async () => {
    const wrapper = await mountLoaded()
    expect(wrapper.get('[data-testid="documents-added-total"]').text()).toBe('12 documents')
    const one = await mountLoaded(series([{ period: '2026-12', period_start: '2026-12-01', count: 1, by_source: { email: 1 } }]))
    expect(one.get('[data-testid="documents-added-total"]').text()).toBe('1 document')
  })
})

describe('DocumentsAddedChart: the table', () => {
  it('lists the same numbers as the chart: month, total, then each source', async () => {
    const wrapper = await mountLoaded()
    const table = wrapper.get('[data-testid="documents-added-table"]')
    // Hidden by a wrapper, never by the table itself: WebKit ignores width on
    // a display:table box, so an sr-only table overflowed a phone's page.
    expect(table.element.parentElement?.classList.contains('sr-only')).toBe(true)
    expect(table.classes()).not.toContain('sr-only')
    expect(table.findAll('thead th').map((th) => th.text())).toEqual([
      'Month',
      'Total',
      'Import',
      'Upload',
      'Email',
      'Scan folder',
      'Note',
      'Other',
    ])
    const body = table.findAll('tbody tr').map((tr) => tr.findAll('th, td').map((c) => c.text()))
    expect(body).toEqual([
      ['Oct 2026', '7', '5', '0', '1', '0', '0', '1'],
      ['Nov 2026', '0', '0', '0', '0', '0', '0', '0'],
      ['Dec 2026 (so far)', '5', '0', '2', '0', '1', '1', '1'],
    ])
  })
})

describe('DocumentsAddedChart: states', () => {
  it('says it is loading until the counts arrive', () => {
    fetchDocumentsOverTime.mockReturnValue(new Promise(() => {}))
    const wrapper = mount(DocumentsAddedChart, { props: { today: TODAY } })
    expect(wrapper.find('[data-testid="documents-added-loading"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="documents-added-card"]').attributes('data-state')).toBe('loading')
    expect(wrapper.findComponent({ name: 'Bar' }).exists()).toBe(false)
  })

  it('says what failed and offers to try again, which asks again', async () => {
    fetchDocumentsOverTime.mockRejectedValueOnce(new ApiError(500, 'Internal Server Error'))
    const wrapper = mount(DocumentsAddedChart, { props: { today: TODAY } })
    await flushPromises()
    expect(wrapper.get('[data-testid="documents-added-error"]').text()).toContain(
      'Document counts didn\'t load. Check the connection, then try again.',
    )
    expect(wrapper.findComponent({ name: 'Bar' }).exists()).toBe(false)
    expect(wrapper.find('[data-testid="documents-added-table"]').exists()).toBe(false)

    fetchDocumentsOverTime.mockResolvedValueOnce(series())
    await wrapper.get('[data-testid="documents-added-retry"]').trigger('click')
    await flushPromises()
    expect(fetchDocumentsOverTime).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="documents-added-error"]').exists()).toBe(false)
    expect(wrapper.findComponent({ name: 'Bar' }).exists()).toBe(true)
  })

  it('says so when no documents were added in the range, with no chart or table', async () => {
    const empty = series(ROWS.map((r) => ({ ...r, count: 0, by_source: {} })), false)
    const wrapper = await mountLoaded(empty)
    expect(wrapper.get('[data-testid="documents-added-empty"]').text()).toBe(
      'No documents were added in the last 12 months.',
    )
    expect(wrapper.get('[data-testid="documents-added-card"]').attributes('data-state')).toBe('empty')
    expect(wrapper.findComponent({ name: 'Bar' }).exists()).toBe(false)
    expect(wrapper.find('[data-testid="documents-added-table"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="documents-added-legend"]').exists()).toBe(false)
  })

  it('marks the card ready and gives each part a stable id', async () => {
    const wrapper = await mountLoaded()
    const card = wrapper.get('[data-testid="documents-added-card"]')
    expect(card.attributes('id')).toBe('documents-added')
    expect(card.attributes('data-state')).toBe('ready')
    expect(wrapper.get('[data-testid="documents-added-chart"]').attributes('id')).toBe('documents-added-chart')
    expect(wrapper.get('[data-testid="documents-added-legend"]').attributes('id')).toBe('documents-added-legend')
    expect(wrapper.get('[data-testid="documents-added-table"]').attributes('id')).toBe('documents-added-table')
  })
})
