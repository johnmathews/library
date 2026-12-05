/**
 * The chart's x-axis periods, with the empty ones put back.
 *
 * The spending API buckets with `date_trunc(grain, …)` and `GROUP BY`, so a
 * period with no documents produces no cell and would vanish from a category
 * axis: July and September would sit side by side and the gap would read as
 * continuous spending. This fills every period at the chart's grain, so the
 * chart can draw an empty one as a stub (ChartStyle card in the design
 * system). Given the chart's window, it fills to the window's edges too, so a
 * year whose spending starts in March still starts its axis in January.
 */
import type { Grain } from '@/api/spending'

const MONTHS_PER_STEP: Record<Exclude<Grain, 'week'>, number> = { month: 1, quarter: 3, year: 12 }

function parse(period: string): Date {
  const [y, m, d] = period.split('-').map(Number)
  return new Date(Date.UTC(y!, m! - 1, d!))
}

function format(date: Date): string {
  return date.toISOString().slice(0, 10)
}

function next(date: Date, grain: Grain): Date {
  if (grain === 'week') return new Date(date.getTime() + 7 * 86_400_000)
  return new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + MONTHS_PER_STEP[grain], 1))
}

function isoOf(y: number, m: number, d: number): string {
  return `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`
}

/**
 * The start of the `date_trunc(grain, iso)` bucket `iso` falls in, as an ISO
 * date.
 *
 * Mirrors `_PERIOD_EXPR_TEMPLATE` in `charts/query.py`:
 * `CAST(date_trunc(:grain, CAST(day AS timestamp)) AS date)`. Done in plain
 * integer year/month/day arithmetic, with a `Date` used only for the week's
 * weekday lookup and only in UTC, so no local timezone can shift a date
 * across midnight.
 */
export function periodStart(iso: string, grain: Grain): string {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number) as [number, number, number]
  switch (grain) {
    case 'year':
      return isoOf(y, 1, 1)
    case 'quarter':
      return isoOf(y, Math.floor((m - 1) / 3) * 3 + 1, 1)
    case 'month':
      return isoOf(y, m, 1)
    case 'week': {
      // Postgres `date_trunc('week', ...)` truncates to the Monday of the
      // ISO week. `getUTCDay()` is 0 (Sun) .. 6 (Sat).
      const utcMs = Date.UTC(y, m - 1, d)
      const daysSinceMonday = (new Date(utcMs).getUTCDay() + 6) % 7
      return format(new Date(utcMs - daysSinceMonday * 86_400_000))
    }
  }
}

/**
 * The chart's window: the inclusive `since` and `until` the API echoes (either
 * may be null, meaning open), and today's date, which caps the right edge.
 */
export interface PeriodWindow {
  since: string | null
  until: string | null
  today: string
}

/**
 * Every period from the left edge to the right edge, one per grain step,
 * sorted. Periods are ISO dates at the grain's start (a week starts on
 * Monday). A period off the grain is kept rather than dropped.
 *
 * Without a window the edges are the first and last periods in `periods`.
 * With one:
 *
 * - `since` moves the left edge out to its own period. No `since` keeps the
 *   open start: the axis begins at the first period with money.
 * - When the window has any bound, the right edge moves out to the period of
 *   `until`, or of today if `until` is null or later. The current period is
 *   the last stub drawn: a period still to come has nothing in it yet, and a
 *   stub there would read as "nothing spent".
 * - A period the data carries is never dropped, even outside the edges.
 */
export function fillPeriods(periods: string[], grain: Grain, window?: PeriodWindow): string[] {
  const seen = new Set(periods)
  const sorted = [...seen].sort()
  let first = sorted[0]
  let last = sorted[sorted.length - 1]
  if (window && (window.since !== null || window.until !== null)) {
    const end = window.until !== null && window.until < window.today ? window.until : window.today
    const right = periodStart(end, grain)
    if (window.since !== null) {
      const left = periodStart(window.since, grain)
      if (first === undefined || left < first) first = left
      // A window that starts after today has no period to stub yet.
      if (left > right && last === undefined) return sorted
    }
    if (first !== undefined && (last === undefined || right > last)) last = right
  }
  if (first === undefined || last === undefined) return sorted
  for (let d = parse(first); format(d) <= last; d = next(d, grain)) seen.add(format(d))
  return [...seen].sort()
}
