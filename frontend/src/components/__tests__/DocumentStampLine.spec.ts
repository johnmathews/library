import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import DocumentStampLine from '../DocumentStampLine.vue'

/** Mounted in one fixed zone, so the times below do not depend on the machine
 * the suite runs on. The page itself formats in the browser's own zone. */
function stamp(createdAt: string, updatedAt: string) {
  return mount(DocumentStampLine, {
    props: { createdAt, updatedAt, timeZone: 'Europe/Amsterdam' },
  })
}

describe('DocumentStampLine', () => {
  it('says when the document was added and last edited, giving the year once', () => {
    const w = stamp('2026-12-11T20:25:00Z', '2026-12-11T20:26:00Z')
    expect(w.text()).toBe('Added 11 Dec 2026, 21:25 · Edited 11 Dec, 21:26')
  })

  it('keeps the year on Edited when it is not the year the document was added', () => {
    const w = stamp('2025-12-31T10:00:00Z', '2026-01-02T10:05:00Z')
    expect(w.text()).toBe('Added 31 Dec 2025, 11:00 · Edited 2 Jan 2026, 11:05')
  })

  it('says only Added when nothing changed after the minute it arrived', () => {
    const w = stamp('2026-06-10T12:00:00Z', '2026-06-10T12:00:40Z')
    expect(w.text()).toBe('Added 10 Jun 2026, 14:00')
  })

  it('writes every month in three letters, September included', () => {
    // en-GB abbreviates September as "Sept"; the system's short date is "Sep".
    const w = stamp('2026-09-14T07:12:00Z', '2026-09-15T07:12:00Z')
    expect(w.text()).toBe('Added 14 Sep 2026, 09:12 · Edited 15 Sep, 09:12')
  })

  it('marks both moments up as machine-readable times', () => {
    const w = stamp('2026-12-11T20:25:00Z', '2026-12-11T20:26:00Z')
    const times = w.findAll('time')
    expect(times.map((t) => t.attributes('datetime'))).toEqual([
      '2026-12-11T20:25:00Z',
      '2026-12-11T20:26:00Z',
    ])
  })
})
