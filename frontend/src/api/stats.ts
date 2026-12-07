/**
 * Typed API for the archive's statistics (docs/api.md, `/api/stats`).
 *
 * `GET /api/stats/documents-over-time` answers "how many documents were
 * added (or are dated) per month", the same series the Ask agent and the MCP
 * tool `documents_over_time` read. The server buckets in Europe/Amsterdam,
 * fills empty periods with `count: 0`, and says whether the last period is
 * still running, so the client neither fills gaps nor decides "partial" itself.
 */

import { apiFetch } from './client'
import type { DocumentSource } from './documents'

/** One period of the series. `by_source` is filled only when split by
 * source (absent or null otherwise), and leaves out a source with no
 * documents in that period. */
export interface PeriodCount {
  /** `YYYY-MM` for a month, `YYYY-Www` for a week, an ISO date for a day. */
  period: string
  /** The period's first day, as an ISO date. */
  period_start: string
  count: number
  by_source?: Partial<Record<DocumentSource, number>> | null
}

export interface SeriesCoverage {
  matched: number
  included: number
  /** Why matched documents were left out (`no_document_date`, `over_limit`, ...). */
  excluded: Record<string, number>
  needs_review: number
}

export interface Timeline {
  date_field: 'added' | 'document_date'
  interval: 'month' | 'week' | 'day'
  time_zone: string
  first_period: string | null
  last_period: string | null
  /** True while the last period is still running: its count is not final. */
  partial_last_period: boolean
}

export interface DocumentsOverTime {
  result_type: 'count_over_time'
  rows: PeriodCount[]
  coverage: SeriesCoverage
  timeline: Timeline
}

export interface DocumentsOverTimeArgs {
  /** ISO date: the first day counted, on the date the document was added. */
  dateFrom?: string
  /** ISO date: the last day counted. */
  dateTo?: string
}

/**
 * Monthly counts of documents by the date they were added, split by source.
 * The only shape the web app draws today, so interval, date field and split
 * are fixed here rather than offered as arguments nothing passes.
 */
export function fetchDocumentsOverTime(args: DocumentsOverTimeArgs = {}): Promise<DocumentsOverTime> {
  return apiFetch<DocumentsOverTime>('/api/stats/documents-over-time', {
    query: {
      interval: 'month',
      date_field: 'added',
      split: 'source',
      date_from: args.dateFrom,
      date_to: args.dateTo,
    },
  })
}
