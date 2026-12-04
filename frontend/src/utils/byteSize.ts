/**
 * Byte sizes as the household reads them. Decimal units (1 GB is
 * 1,000,000,000 bytes), as the API documents its limits (docs/api.md §1.26.9).
 */

export const BYTES_PER_GB = 1_000_000_000

const UNITS = ['KB', 'MB', 'GB', 'TB']

/** "0 bytes", "1 byte", "250 KB", "1.8 GB", "5 GB": one decimal below 10, none above. */
export function formatBytes(bytes: number): string {
  if (bytes < 1000) return `${bytes} ${bytes === 1 ? 'byte' : 'bytes'}`
  let value = bytes / 1000
  let unit = 0
  while (value >= 1000 && unit < UNITS.length - 1) {
    value /= 1000
    unit += 1
  }
  const shown = value < 10 ? String(Number(value.toFixed(1))) : String(Math.round(value))
  return `${shown} ${UNITS[unit]}`
}

/** A byte limit in GB, for an input: "5", "1.5", at most three decimals. */
export function gbFromBytes(bytes: number): string {
  return String(Number((bytes / BYTES_PER_GB).toFixed(3)))
}
