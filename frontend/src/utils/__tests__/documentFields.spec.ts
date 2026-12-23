import { describe, expect, it } from 'vitest'
import type { DocumentListItem } from '@/api/documents'
import { extraDate } from '@/utils/documentFields'

const HOUR = 60 * 60 * 1000
const timeZone = 'Europe/Amsterdam'

function item(fields: Partial<DocumentListItem>): DocumentListItem {
  return { due_date: null, expiry_date: null, ...fields } as DocumentListItem
}

function added(created_at: string, hoursLater: number, compact = false): string | null {
  const now = new Date(created_at).getTime() + hoursLater * HOUR
  return extraDate('added_date', item({ created_at }), compact, { now, timeZone })
}

describe('extraDate: when a document was added', () => {
  it('says the time for 48 hours, then only the date', () => {
    const at = '2026-12-23T13:05:00Z'
    expect(added(at, 0)).toBe('23 December 2026, 14:05')
    expect(added(at, 47.9)).toBe('23 December 2026, 14:05')
    expect(added(at, 48)).toBe('23 December 2026')
    expect(added(at, 24 * 365)).toBe('23 December 2026')
  })

  it('keeps the time in the compact form', () => {
    expect(added('2026-09-23T07:05:00Z', 1, true)).toBe('23 Sep 2026, 09:05')
  })

  it("uses the reader's day, not the UTC one", () => {
    // 00:30 on the 24th in Amsterdam is still the 23rd in UTC.
    expect(added('2026-12-23T23:30:00Z', 1)).toBe('24 December 2026, 00:30')
    expect(added('2026-12-23T23:30:00Z', 72)).toBe('24 December 2026')
  })

  it('shows a value it cannot read as it came', () => {
    expect(extraDate('added_date', item({ created_at: 'soon' }), false)).toBe('soon')
  })
})

describe('extraDate: the other dates', () => {
  it('never carry a time, however recent', () => {
    const now = new Date('2026-12-23T13:05:00Z').getTime()
    const recent = item({ updated_at: '2026-12-23T23:30:00Z', due_date: '2026-12-23' })
    expect(extraDate('last_edited', recent, false, { now, timeZone })).toBe('24 December 2026')
    expect(extraDate('due_date', recent, false, { now, timeZone })).toBe('23 December 2026')
    expect(extraDate('expiry_date', recent, false, { now, timeZone })).toBeNull()
  })
})
