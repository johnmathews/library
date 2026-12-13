import { describe, expect, it } from 'vitest'
import { parseAmount, parseTypedDate } from '../inplaceParse'

describe('parseAmount', () => {
  it.each([
    ['187,17', '187.17'],
    ['187.17', '187.17'],
    ['1.250,00', '1250.00'],
    ['1,250.00', '1250.00'],
    ['1.250', '1250'],
    ['1,25', '1.25'],
    ['€ 99', '99'],
    ['€187,5', '187.5'],
    ['99 EUR', '99'],
    ['  42 ', '42'],
  ])('reads %s as %s', (text, expected) => {
    expect(parseAmount(text)).toBe(expected)
  })

  it.each(['', 'about 190', '12,3,4,5x', '-5', 'EUR'])('refuses %j', (text) => {
    expect(parseAmount(text)).toBeNull()
  })
})

describe('parseTypedDate', () => {
  // 13 December 2026, so a year left out has a nearest answer on both sides.
  const today = new Date(2026, 11, 13)

  it.each([
    ['2026-12-05', '2026-12-05'],
    ['5-12-2026', '2026-12-05'],
    ['5/12/26', '2026-12-05'],
    ['05.12.2026', '2026-12-05'],
    ['5 december 2026', '2026-12-05'],
    ['5 Dec 2026', '2026-12-05'],
    ['5 mei 2025', '2025-05-05'],
    ['5 okt. 2024', '2024-10-05'],
  ])('reads %s as %s', (text, expected) => {
    expect(parseTypedDate(text, today)).toBe(expected)
  })

  it('reads day before month, never month before day', () => {
    expect(parseTypedDate('5-12-2026', today)).toBe('2026-12-05')
    expect(parseTypedDate('12-5-2026', today)).toBe('2026-05-12')
  })

  it('takes the nearest year when the year is left out', () => {
    expect(parseTypedDate('5 jan', today)).toBe('2027-01-05')
    expect(parseTypedDate('20 nov', today)).toBe('2026-11-20')
    expect(parseTypedDate('28-12', today)).toBe('2026-12-28')
  })

  it.each(['', 'yesterday', '31-2-2026', '5 foo 2026', '2026-13-01', '32-1'])('refuses %j', (text) => {
    expect(parseTypedDate(text, today)).toBeNull()
  })
})
