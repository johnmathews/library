import { describe, expect, it } from 'vitest'
import { BYTES_PER_GB, formatBytes, gbFromBytes } from '../byteSize'

describe('formatBytes', () => {
  it.each([
    [0, '0 bytes'],
    [1, '1 byte'],
    [999, '999 bytes'],
    [1000, '1 KB'],
    [1500, '1.5 KB'],
    [250_000, '250 KB'],
    [1_830_000_000, '1.8 GB'],
    [5_000_000_000, '5 GB'],
    [20_000_000_000, '20 GB'],
    [12_345_678_901_234, '12 TB'],
  ])('shows %d bytes as %s, in decimal units like the API', (bytes, text) => {
    expect(formatBytes(bytes)).toBe(text)
  })
})

describe('gbFromBytes', () => {
  it('gives a byte limit in GB, short enough to edit', () => {
    expect(BYTES_PER_GB).toBe(1_000_000_000)
    expect(gbFromBytes(5_000_000_000)).toBe('5')
    expect(gbFromBytes(1_500_000_000)).toBe('1.5')
    expect(gbFromBytes(1_234_567_890)).toBe('1.235')
    expect(gbFromBytes(0)).toBe('0')
  })
})
