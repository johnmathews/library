<script setup lang="ts">
/**
 * The "Documents added" card at the top of the `/charts` board: how many
 * documents entered the archive each month of the last 12, stacked by how
 * they arrived (`GET /api/stats/documents-over-time`, docs/frontend.md).
 *
 * The card fetches its own data. It belongs to no saved chart, so it has
 * nothing to share with the board's per-chart loading, and one failure here
 * never hides the saved charts below it (or the other way round).
 *
 * Drawing follows the design system's ChartStyle card, through the same
 * shared rules as `SpendingChart` (`@/utils/chartStyle`):
 * - **Colours by identity** (the design system's chart rule: by identity, never rank): email, upload, scan folder (consume),
 *   import and note hold `category-1` to `category-5` whatever their counts,
 *   and api and mcp fold into Other in `category-other`. The order is by the
 *   range's total (largest on the baseline, Other on top), but a source's
 *   colour never moves with it. Every colour is a role, painted on the canvas
 *   through `chartColour()` and in the DOM legend as `var(--role)`.
 * - **Empty months** are rows with `count: 0`. The server zero-fills, so the
 *   axis already has every month; an empty one draws the `quiet` stub.
 * - **The running month** is labelled "(so far)" when the server says
 *   `partial_last_period`, with a line saying its bar is not a full month, so
 *   a half month never reads as a drop.
 * - **A canvas is not readable** by a screen reader or by axe, so a visually
 *   hidden table carries the same numbers: month, total, each source.
 */
import { computed, onMounted, ref } from 'vue'
import { Bar } from 'vue-chartjs'
import { BarElement, CategoryScale, Chart as ChartJS, LinearScale, Tooltip } from 'chart.js'
import { useDark } from '@vueuse/core'
import { fetchDocumentsOverTime, type DocumentsOverTime, type PeriodCount } from '@/api/stats'
import { chartColour, OTHER_COLOUR, SPLIT_PALETTE } from '@/utils/splitPalette'
import {
  BAR_PERCENT,
  CATEGORY_SHARE,
  chartFonts,
  emptyPeriodStub,
  MAX_BAR,
  SEGMENT_GAP,
} from '@/utils/chartStyle'
import { useChartTooltip } from '@/utils/chartTooltip'
import ChartTooltip from '@/components/charts/ChartTooltip.vue'

// Registration is global and additive (SpendingChart registers the same set).
ChartJS.register(CategoryScale, LinearScale, BarElement, Tooltip)

const props = withDefaults(
  defineProps<{
    /** Today as an ISO date: the range is the 12 months ending in today's
     * month. A prop so a test can pin it. */
    today?: string
  }>(),
  {
    // Today in Amsterdam, the zone the server counts in, whatever the
    // browser's own: near midnight on the 1st another zone is still in the
    // previous month, or already in the next. en-CA formats as YYYY-MM-DD.
    // Inline because withDefaults is hoisted out of setup and cannot call a
    // function declared in it.
    today: () =>
      new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Europe/Amsterdam',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
      }).format(new Date()),
  },
)

const MONTHS_SHOWN = 12

// --- Sources and their bands -------------------------------------------------

type BandKey = 'email' | 'upload' | 'consume' | 'import' | 'note' | 'other'

interface BandSpec {
  key: BandKey
  label: string
  /** A role reference: `var(--category-n)` or `var(--category-other)`. */
  colour: string
}

/**
 * Fixed slot per source (the design system's chart rule: by identity, never rank), in slot order. The slot follows the
 * source's identity, never its count, so a source keeps its colour from one
 * month, one household and one refetch to the next.
 */
const BAND_SPECS: readonly BandSpec[] = [
  { key: 'email', label: 'Email', colour: SPLIT_PALETTE[0]!.colour },
  { key: 'upload', label: 'Upload', colour: SPLIT_PALETTE[1]!.colour },
  { key: 'consume', label: 'Scan folder', colour: SPLIT_PALETTE[2]!.colour },
  { key: 'import', label: 'Import', colour: SPLIT_PALETTE[3]!.colour },
  { key: 'note', label: 'Note', colour: SPLIT_PALETTE[4]!.colour },
  { key: 'other', label: 'Other', colour: OTHER_COLOUR },
]

/** What the Other band holds, named for the legend. */
const OTHER_MEMBERS = 'API and MCP'

/** The band a source counts in. api, mcp and any source added later fold
 * into Other, so no document drops out of the bars or the table. */
function bandOf(source: string): BandKey {
  return BAND_SPECS.some((b) => b.key === source && b.key !== 'other') ? (source as BandKey) : 'other'
}

function countsByBand(row: PeriodCount): Record<BandKey, number> {
  const counts: Record<BandKey, number> = { email: 0, upload: 0, consume: 0, import: 0, note: 0, other: 0 }
  for (const [source, n] of Object.entries(row.by_source ?? {})) counts[bandOf(source)] += n ?? 0
  return counts
}

interface Band extends BandSpec {
  /** One count per row, in row order. */
  counts: number[]
  total: number
}

// --- Data ---------------------------------------------------------------------

type State = 'loading' | 'error' | 'empty' | 'ready'

const series = ref<DocumentsOverTime | null>(null)
const failed = ref(false)

/** The first day of the month 11 months before today's: 12 months in all. */
function rangeStart(today: string): string {
  const [y, m] = today.split('-').map(Number) as [number, number]
  const index = y * 12 + (m - 1) - (MONTHS_SHOWN - 1)
  const year = Math.floor(index / 12)
  const month = (index % 12) + 1
  return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-01`
}

async function load(): Promise<void> {
  failed.value = false
  series.value = null
  try {
    series.value = await fetchDocumentsOverTime({ dateFrom: rangeStart(props.today) })
  } catch {
    failed.value = true
  }
}

onMounted(load)

const rows = computed<PeriodCount[]>(() => series.value?.rows ?? [])
const total = computed(() => rows.value.reduce((n, r) => n + r.count, 0))

const state = computed<State>(() => {
  if (failed.value) return 'error'
  if (series.value === null) return 'loading'
  return total.value === 0 ? 'empty' : 'ready'
})

/** Bands with any document in the range, largest first, ties in slot order,
 * Other last: the stack from the baseline up, the legend and the table. */
const bands = computed<Band[]>(() => {
  const perRow = rows.value.map(countsByBand)
  return BAND_SPECS.map((spec) => {
    const counts = perRow.map((c) => c[spec.key])
    return { ...spec, counts, total: counts.reduce((n, c) => n + c, 0) }
  })
    .filter((b) => b.total > 0)
    .sort((a, b) => {
      if (a.key === 'other') return b.key === 'other' ? 0 : 1
      if (b.key === 'other') return -1
      return b.total - a.total
    })
})

// --- Words --------------------------------------------------------------------

const SHORT_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const LONG_MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
]

function monthParts(period: string): { year: string; month: number } {
  const [year, month] = period.split('-')
  return { year: year ?? '', month: Number(month) - 1 }
}

const partialLast = computed(() => series.value?.timeline.partial_last_period ?? false)

/** "Oct 2026", and "Dec 2026 (so far)" for a month still running. */
const monthLabels = computed<string[]>(() =>
  rows.value.map((row, index) => {
    const { year, month } = monthParts(row.period)
    const label = `${SHORT_MONTHS[month] ?? row.period} ${year}`
    return partialLast.value && index === rows.value.length - 1 ? `${label} (so far)` : label
  }),
)

const partialNote = computed<string | null>(() => {
  const last = rows.value[rows.value.length - 1]
  if (!partialLast.value || !last) return null
  const { year, month } = monthParts(last.period)
  return `${LONG_MONTHS[month] ?? last.period} ${year} is not over yet. Its bar counts the documents added so far.`
})

const numberFormat = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 0 })
const formatCount = (n: number): string => numberFormat.format(n)

const totalText = computed(() => `${formatCount(total.value)} ${total.value === 1 ? 'document' : 'documents'}`)

// --- Chart ----------------------------------------------------------------------

// Same call as SpendingChart and ThemeToggle: a computed over it re-renders
// the chart when the theme flips.
const isDark = useDark({ selector: 'html' })
const paint = (colour: string): string => chartColour(colour, isDark.value)

/** The segment gap matches the card's own surface, so it reads as a gap. */
const surfaceColour = computed(() => paint('var(--panel)'))

function isEmptyMonth(index: number): boolean {
  return (rows.value[index]?.count ?? 0) === 0
}

// Rounded corners on the top segment of each bar only, square at the baseline.
const SQUARE = { topLeft: 0, topRight: 0, bottomLeft: 0, bottomRight: 0 }
const TOP_ROUNDED = { ...SQUARE, topLeft: 4, topRight: 4 }
function borderRadiusAt(bandIndex: number, rowIndex: number): typeof SQUARE {
  let top = -1
  bands.value.forEach((b, i) => {
    if ((b.counts[rowIndex] ?? 0) > 0) top = i
  })
  return bandIndex === top ? TOP_ROUNDED : SQUARE
}

const chartData = computed(() => ({
  labels: monthLabels.value,
  datasets: bands.value.map((band, bandIndex) => ({
    label: band.label,
    data: band.counts,
    backgroundColor: paint(band.colour),
    borderWidth: SEGMENT_GAP,
    borderColor: surfaceColour.value,
    categoryPercentage: CATEGORY_SHARE,
    barPercentage: BAR_PERCENT,
    maxBarThickness: MAX_BAR,
    borderRadius: (ctx: { dataIndex: number }) => borderRadiusAt(bandIndex, ctx.dataIndex),
  })),
}))

const chartPlugins = [emptyPeriodStub(isEmptyMonth, paint)]
const fonts = chartFonts()
const { view: tooltipView, external: tooltipExternal } = useChartTooltip()
const tickStyle = computed(() => ({ color: paint('var(--ink-secondary)'), font: fonts.tick }))

const chartOptions = computed(() => ({
  responsive: true,
  maintainAspectRatio: false,
  plugins: {
    // The legend is the list under the chart, read from the same bands.
    legend: { display: false },
    // Hovering a bar lists every source in it, top segment first so the
    // tooltip reads like the bar, then the month's total.
    // Drawn in HTML over the page (`ChartTooltip`), like the spending charts.
    tooltip: {
      enabled: false,
      external: tooltipExternal,
      mode: 'index' as const,
      intersect: true,
      itemSort: (a: { datasetIndex: number }, b: { datasetIndex: number }) => b.datasetIndex - a.datasetIndex,
      filter: (item: { dataIndex: number; raw: unknown }) => !isEmptyMonth(item.dataIndex) && item.raw !== 0,
      callbacks: {
        title: (items: { dataIndex: number }[]) => monthLabels.value[items[0]?.dataIndex ?? -1] ?? '',
        label: (ctx: { datasetIndex: number; dataIndex: number }) => {
          const band = bands.value[ctx.datasetIndex]
          return band ? `${band.label}: ${formatCount(band.counts[ctx.dataIndex] ?? 0)}` : ''
        },
        footer: (items: { dataIndex: number }[]) => {
          const row = rows.value[items[0]?.dataIndex ?? -1]
          return row ? `Total: ${formatCount(row.count)}` : ''
        },
      },
    },
  },
  scales: {
    x: {
      type: 'category' as const,
      stacked: true,
      grid: { display: false },
      ticks: tickStyle.value,
    },
    y: {
      stacked: true,
      beginAtZero: true,
      border: { display: false },
      grid: {
        color: (ctx: { tick?: { value: number } }) =>
          paint(ctx.tick?.value === 0 ? 'var(--control-border)' : 'var(--chart-grid)'),
      },
      // Counts are whole documents: no 0.5 tick, and no currency.
      ticks: {
        ...tickStyle.value,
        precision: 0,
        callback: (value: number | string) => formatCount(Number(value)),
      },
    },
  },
}))
</script>

<template>
  <section
    id="documents-added"
    class="card flex flex-col gap-3 p-5"
    data-testid="documents-added-card"
    :data-state="state"
    aria-labelledby="documents-added-title"
  >
    <div>
      <h3 id="documents-added-title" class="text-base font-[650] text-ink">Documents added</h3>
      <p class="text-sm text-ink-secondary">The last 12 months, by how each document arrived.</p>
    </div>

    <div
      v-if="state === 'loading'"
      class="flex h-56 items-center"
      data-testid="documents-added-loading"
    >
      <p class="text-sm text-ink-secondary">Loading…</p>
    </div>

    <div v-else-if="state === 'error'" class="flex flex-col items-start gap-1">
      <p class="text-sm text-error-ink" data-testid="documents-added-error">
        Document counts didn't load. Check the connection, then try again.
      </p>
      <button
        type="button"
        class="text-sm font-medium text-brand hover:underline"
        data-testid="documents-added-retry"
        @click="load"
      >
        Try again
      </button>
    </div>

    <p v-else-if="state === 'empty'" class="text-sm text-ink-secondary" data-testid="documents-added-empty">
      No documents were added in the last 12 months.
    </p>

    <template v-else>
      <div>
        <p class="filter-label">Last 12 months</p>
        <p class="text-[22px] leading-7 font-[650] tabular-nums text-ink" data-testid="documents-added-total">
          {{ totalText }}
        </p>
      </div>

      <div id="documents-added-chart" class="h-56 w-full" data-testid="documents-added-chart">
        <Bar
          :data="chartData"
          :options="chartOptions"
          :plugins="chartPlugins"
          aria-label="Bar chart of the documents added each month, by source. The table that follows lists the same numbers."
        />
        <ChartTooltip :view="tooltipView" />
      </div>

      <ul
        id="documents-added-legend"
        class="flex flex-wrap gap-x-5 gap-y-1 text-sm"
        aria-label="Sources"
        data-testid="documents-added-legend"
      >
        <li
          v-for="band in bands"
          :key="band.key"
          class="flex items-center gap-2"
          data-testid="documents-added-legend-row"
        >
          <span
            class="h-2.5 w-2.5 shrink-0 rounded-full"
            :style="{ backgroundColor: band.colour }"
            aria-hidden="true"
            data-testid="documents-added-legend-swatch"
          />
          <span class="text-ink" data-testid="documents-added-legend-label">{{ band.label }}</span>
          <span v-if="band.key === 'other'" class="text-xs text-ink-secondary">
            (<span data-testid="documents-added-legend-other-members">{{ OTHER_MEMBERS }}</span>)
          </span>
          <span class="font-medium tabular-nums text-ink" data-testid="documents-added-legend-count">
            {{ formatCount(band.total) }}
          </span>
        </li>
      </ul>

      <p v-if="partialNote" class="text-xs text-ink-secondary" data-testid="documents-added-partial">
        {{ partialNote }}
      </p>

      <!-- sr-only on a wrapper, not the table: WebKit ignores width on a
           display:table box, and the full-width table overflowed the page. -->
      <div class="sr-only">
        <table id="documents-added-table" data-testid="documents-added-table">
          <caption>Documents added each month, by source</caption>
          <thead>
            <tr>
              <th scope="col">Month</th>
              <th scope="col">Total</th>
              <th v-for="band in bands" :key="band.key" scope="col">{{ band.label }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, index) in rows" :key="row.period">
              <th scope="row">{{ monthLabels[index] }}</th>
              <td>{{ formatCount(row.count) }}</td>
              <td v-for="band in bands" :key="band.key">{{ formatCount(band.counts[index] ?? 0) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>
