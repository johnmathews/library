import { describe, expect, it } from 'vitest'
import { drillQuery, parseDrillQuery } from '../drillQuery'
import { OTHER_VALUE } from '../palette'

describe('drillQuery', () => {
  it('round-trips a split value, the unlabelled bucket and Other', () => {
    for (const value of ['hosting', null, OTHER_VALUE] as const) {
      expect(parseDrillQuery(drillQuery('2026-10-01', value))).toEqual({ period: '2026-10-01', value })
    }
  })

  it('keeps a split value that looks like a keyword, or holds spaces', () => {
    expect(parseDrillQuery(drillQuery('2026-10-01', 'other'))).toEqual({ period: '2026-10-01', value: 'other' })
    expect(parseDrillQuery(drillQuery('2026-10-01', 'Example Energy'))).toEqual({
      period: '2026-10-01',
      value: 'Example Energy',
    })
  })

  it('names nothing without a valid period or a segment', () => {
    expect(parseDrillQuery({})).toBeNull()
    expect(parseDrillQuery({ drill: 'October', value: 'hosting' })).toBeNull()
    expect(parseDrillQuery({ drill: '2026-10-01' })).toBeNull()
    expect(parseDrillQuery({ drill: '2026-10-01', value: '' })).toBeNull()
  })

  it('reads the first of a repeated parameter', () => {
    expect(parseDrillQuery({ drill: ['2026-10-01', '2026-11-01'], value: ['a', 'b'] })).toEqual({
      period: '2026-10-01',
      value: 'a',
    })
  })
})
