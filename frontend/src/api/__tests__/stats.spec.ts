import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchDocumentsOverTime, type DocumentsOverTime } from '../stats'

describe('stats API', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })

  afterEach(() => vi.unstubAllGlobals())

  const SERIES: DocumentsOverTime = {
    result_type: 'count_over_time',
    rows: [{ period: '2026-06', period_start: '2026-06-01', count: 1, by_source: { email: 1 } }],
    coverage: { matched: 1, included: 1, excluded: {}, needs_review: 0 },
    timeline: {
      date_field: 'added',
      interval: 'month',
      time_zone: 'Europe/Amsterdam',
      first_period: '2026-06',
      last_period: '2026-06',
      partial_last_period: false,
    },
  }

  function respondWith(body: unknown, status = 200): void {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }),
    )
  }

  function requestedUrl(): URL {
    return new URL(String(fetchMock.mock.calls[0]![0]), 'http://localhost')
  }

  it('asks for monthly counts of the added date, split by source, from date_from', async () => {
    respondWith(SERIES)
    const result = await fetchDocumentsOverTime({ dateFrom: '2026-01-01' })
    const url = requestedUrl()
    expect(url.pathname).toBe('/api/stats/documents-over-time')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      interval: 'month',
      date_field: 'added',
      split: 'source',
      date_from: '2026-01-01',
    })
    expect(result).toEqual(SERIES)
  })

  it('sends date_to when given, and leaves out a window it was not given', async () => {
    respondWith(SERIES)
    await fetchDocumentsOverTime({ dateTo: '2026-06-30' })
    const params = requestedUrl().searchParams
    expect(params.get('date_to')).toBe('2026-06-30')
    expect(params.has('date_from')).toBe(false)
  })
})
