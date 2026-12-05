import { describe, expect, it } from 'vitest'

import { fillPeriods, periodStart, type PeriodWindow } from '../periods'

describe('fillPeriods', () => {
  it('adds the months with no documents between the first and the last', () => {
    expect(fillPeriods(['2026-07-01', '2026-09-01'], 'month')).toEqual(['2026-07-01', '2026-08-01', '2026-09-01'])
  })

  it('crosses a year boundary by month', () => {
    expect(fillPeriods(['2025-11-01', '2026-02-01'], 'month')).toEqual([
      '2025-11-01',
      '2025-12-01',
      '2026-01-01',
      '2026-02-01',
    ])
  })

  it('steps weeks from Monday to Monday, across a leap February', () => {
    // 2028-02-21 and 2028-03-06 are Mondays; 2028 is a leap year.
    expect(fillPeriods(['2028-02-21', '2028-03-06'], 'week')).toEqual(['2028-02-21', '2028-02-28', '2028-03-06'])
  })

  it('steps quarters and years', () => {
    expect(fillPeriods(['2025-10-01', '2026-04-01'], 'quarter')).toEqual(['2025-10-01', '2026-01-01', '2026-04-01'])
    expect(fillPeriods(['2023-01-01', '2026-01-01'], 'year')).toEqual([
      '2023-01-01',
      '2024-01-01',
      '2025-01-01',
      '2026-01-01',
    ])
  })

  it('sorts its input and drops duplicates', () => {
    expect(fillPeriods(['2026-09-01', '2026-07-01', '2026-09-01'], 'month')).toEqual([
      '2026-07-01',
      '2026-08-01',
      '2026-09-01',
    ])
  })

  it('returns a single period or none unchanged', () => {
    expect(fillPeriods(['2026-07-01'], 'month')).toEqual(['2026-07-01'])
    expect(fillPeriods([], 'month')).toEqual([])
  })

  it('keeps a period that is off the grain rather than losing it', () => {
    expect(fillPeriods(['2026-07-01', '2026-07-15', '2026-08-01'], 'month')).toEqual([
      '2026-07-01',
      '2026-07-15',
      '2026-08-01',
    ])
  })
})

// Every window case pins `today` to a date mid-way through a period, so a
// right edge taken from the wrong date (today's date instead of its period's
// start, or `until` past today) produces a visibly different axis.
const TODAY = '2026-12-05'
const months = (from: number, to: number, year = 2026): string[] =>
  Array.from({ length: to - from + 1 }, (_, i) => `${year}-${String(from + i).padStart(2, '0')}-01`)

describe('fillPeriods with a window', () => {
  const YEAR_2025: PeriodWindow = { since: '2025-01-01', until: '2025-12-31', today: TODAY }

  it('fills a window wider than the data out to both edges', () => {
    expect(fillPeriods(['2025-03-01', '2025-05-01'], 'month', YEAR_2025)).toEqual(months(1, 12, 2025))
  })

  it('keeps the open start when there is no since', () => {
    const window: PeriodWindow = { since: null, until: '2025-12-31', today: TODAY }
    expect(fillPeriods(['2025-03-01', '2025-05-01'], 'month', window)).toEqual(months(3, 12, 2025))
  })

  it('stops at the current period when until is in the future', () => {
    const window: PeriodWindow = { since: '2026-01-01', until: '2027-06-30', today: TODAY }
    expect(fillPeriods(['2026-03-01'], 'month', window)).toEqual(months(1, 12))
  })

  it('treats a null until as running to the current period', () => {
    const window: PeriodWindow = { since: '2026-09-01', until: null, today: TODAY }
    expect(fillPeriods(['2026-10-01'], 'month', window)).toEqual(months(9, 12))
  })

  it('cuts both edges to the grain at the week grain', () => {
    // 2026-06-03 is a Wednesday (week of Monday 2026-06-01); 2026-06-24 is a
    // Wednesday too (week of Monday 2026-06-22).
    const window: PeriodWindow = { since: '2026-06-03', until: '2026-06-24', today: TODAY }
    expect(fillPeriods(['2026-06-08'], 'week', window)).toEqual(['2026-06-01', '2026-06-08', '2026-06-15', '2026-06-22'])
  })

  it('cuts both edges to the grain at the quarter and year grains', () => {
    const window: PeriodWindow = { since: '2025-05-20', until: '2026-02-14', today: TODAY }
    expect(fillPeriods(['2025-10-01'], 'quarter', window)).toEqual(['2025-04-01', '2025-07-01', '2025-10-01', '2026-01-01'])
    expect(fillPeriods(['2025-01-01'], 'year', window)).toEqual(['2025-01-01', '2026-01-01'])
  })

  it('fills a window around a single cell', () => {
    const window: PeriodWindow = { since: '2026-07-01', until: '2026-09-30', today: TODAY }
    expect(fillPeriods(['2026-08-01'], 'month', window)).toEqual(months(7, 9))
  })

  it('draws the whole window as empty periods when there are no cells', () => {
    const window: PeriodWindow = { since: '2026-07-01', until: '2026-09-30', today: TODAY }
    expect(fillPeriods([], 'month', window)).toEqual(months(7, 9))
  })

  it('has nothing to fill with no cells and no since', () => {
    expect(fillPeriods([], 'month', { since: null, until: '2026-09-30', today: TODAY })).toEqual([])
  })

  it('draws nothing for a window that starts after today', () => {
    expect(fillPeriods([], 'month', { since: '2027-01-01', until: null, today: TODAY })).toEqual([])
  })

  it('behaves as with no window when the window has no bounds', () => {
    const open: PeriodWindow = { since: null, until: null, today: TODAY }
    expect(fillPeriods(['2025-03-01', '2025-05-01'], 'month', open)).toEqual(months(3, 5, 2025))
  })

  it('never drops a period the data carries, even past today', () => {
    const window: PeriodWindow = { since: '2026-11-01', until: null, today: TODAY }
    expect(fillPeriods(['2027-02-01'], 'month', window)).toEqual(['2026-11-01', '2026-12-01', '2027-01-01', '2027-02-01'])
  })
})

describe('periodStart', () => {
  it('truncates to the grain the way date_trunc does', () => {
    expect(periodStart('2026-08-19', 'year')).toBe('2026-01-01')
    expect(periodStart('2026-08-19', 'quarter')).toBe('2026-07-01')
    expect(periodStart('2026-08-19', 'month')).toBe('2026-08-01')
    // 2026-08-19 is a Wednesday; a Sunday belongs to the week before it.
    expect(periodStart('2026-08-19', 'week')).toBe('2026-08-17')
    expect(periodStart('2026-08-23', 'week')).toBe('2026-08-17')
    expect(periodStart('2026-08-24', 'week')).toBe('2026-08-24')
  })

  it('steps back across a month and a year boundary to the Monday', () => {
    // 2027-01-01 is a Friday; its week starts on Monday 2026-12-28.
    expect(periodStart('2027-01-01', 'week')).toBe('2026-12-28')
  })
})
