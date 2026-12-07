/**
 * The URL that opens a chart's page with its drill panel on one segment.
 *
 * A board card's chart is too small to drill in place, so a click on one of
 * its bars goes to the chart's own page (`/charts/{id}`) with the segment in
 * the query; the workspace opens the panel on it once its data has loaded,
 * then drops the query so a reload or Back does not open it again.
 *
 * `drill` is the period (an ISO date at the grain's boundary). The segment is
 * `value=<split value>`, or `segment=none` for the unlabelled bucket (a null
 * split value, which a query string cannot spell), or `segment=other` for the
 * folded "Other (N)" band.
 */
import type { LocationQuery } from 'vue-router'
import { OTHER_VALUE } from '@/spending/palette'

export type Segment = string | null | typeof OTHER_VALUE

export interface DrillTarget {
  period: string
  value: Segment
}

/** Every key `drillQuery` writes, so the workspace can drop them once read. */
export const DRILL_QUERY_KEYS = ['drill', 'segment', 'value'] as const

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/

export function drillQuery(period: string, value: Segment): Record<string, string> {
  if (value === OTHER_VALUE) return { drill: period, segment: 'other' }
  if (value === null) return { drill: period, segment: 'none' }
  return { drill: period, value }
}

function single(raw: LocationQuery[string] | undefined): string | null {
  const first = Array.isArray(raw) ? raw[0] : raw
  return typeof first === 'string' ? first : null
}

/** The segment a query names, or null when it names none or a malformed one. */
export function parseDrillQuery(query: LocationQuery): DrillTarget | null {
  const period = single(query.drill)
  if (!period || !ISO_DATE.test(period)) return null
  const segment = single(query.segment)
  if (segment === 'other') return { period, value: OTHER_VALUE }
  if (segment === 'none') return { period, value: null }
  const value = single(query.value)
  return value === null || value === '' ? null : { period, value }
}
