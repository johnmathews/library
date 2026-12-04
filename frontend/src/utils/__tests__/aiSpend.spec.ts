import { describe, expect, it } from 'vitest'
import { formatAiSpend } from '../aiSpend'

describe('formatAiSpend', () => {
  it.each([
    [0, '$0.00'],
    [0.004, 'under $0.01'],
    [0.005, '$0.01'],
    [5.02, '$5.02'],
    [1234.5, '$1,234.50'],
  ])('shows %s as %s', (amount, shown) => {
    expect(formatAiSpend(amount)).toBe(shown)
  })
})
