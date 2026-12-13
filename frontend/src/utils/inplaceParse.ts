/**
 * Reading what someone types into a field edited in place (mockup
 * 261213-review-in-place): an amount with a Dutch or English decimal mark, and a
 * date typed the way people write it rather than as three boxes.
 *
 * Both return the stored form (an amount as "1250.00"-style digits with a point,
 * a date as ISO "YYYY-MM-DD") or `null` when the text cannot be read, so the
 * editor can say so and stay open instead of saving a guess.
 */

/**
 * An amount, from "187,17", "187.17", "1.250,00", "1,250.00", "€ 99" or "99".
 *
 * The LAST separator is the decimal mark when one or two digits follow it;
 * every other separator groups thousands. So "1.250" is one thousand two
 * hundred and fifty (three digits follow), while "1.25" and "1,25" are one and
 * a quarter. A currency symbol or code around the number is ignored: the
 * currency has its own control.
 */
export function parseAmount(text: string): string | null {
  const cleaned = text
    .trim()
    .replace(/^[€$£]\s*/, '')
    .replace(/\s*[A-Za-z]{3}$/, '')
    .replace(/\s/g, '')
  if (!/^\d[\d.,]*$/.test(cleaned)) return null
  const lastSep = Math.max(cleaned.lastIndexOf(','), cleaned.lastIndexOf('.'))
  let digits: string
  if (lastSep >= 0 && cleaned.length - lastSep - 1 <= 2 && cleaned.length - lastSep - 1 > 0) {
    digits = `${cleaned.slice(0, lastSep).replace(/[.,]/g, '')}.${cleaned.slice(lastSep + 1)}`
  } else {
    digits = cleaned.replace(/[.,]/g, '')
  }
  return /^\d+(\.\d{1,2})?$/.test(digits) ? digits : null
}

/** Month names and abbreviations, Dutch and English, by their first three letters. */
const MONTHS: Record<string, number> = {
  jan: 1, feb: 2, mar: 3, mrt: 3, apr: 4, may: 5, mei: 5, jun: 6,
  jul: 7, aug: 8, sep: 9, oct: 10, okt: 10, nov: 11, dec: 12,
}

function iso(year: number, month: number, day: number): string | null {
  const date = new Date(Date.UTC(year, month - 1, day))
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) {
    return null
  }
  return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`
}

/** A year left out means the nearest such date to `today`: on 13 December,
 * "5 jan" is next January and "20 nov" is last month. */
function nearest(month: number, day: number, today: Date): string | null {
  const year = today.getFullYear()
  const base = Date.UTC(year, today.getMonth(), today.getDate())
  const candidates = [year - 1, year, year + 1]
    .map((y) => iso(y, month, day))
    .filter((value): value is string => value !== null)
  candidates.sort(
    (a, b) => Math.abs(Date.parse(`${a}T00:00:00Z`) - base) - Math.abs(Date.parse(`${b}T00:00:00Z`) - base),
  )
  return candidates[0] ?? null
}

function fullYear(text: string): number {
  return text.length === 2 ? 2000 + Number(text) : Number(text)
}

/**
 * A date, from "5 dec", "5 december 2026", "5 mei", "5-12-2026", "5/12/26",
 * "5.12" or "2026-12-05". Day before month, always: "5-12" is 5 December, as
 * people in the Netherlands write it. Returns ISO, or null when it can't read
 * the text or the date does not exist (31 February).
 */
export function parseTypedDate(text: string, today: Date = new Date()): string | null {
  const t = text.trim().toLowerCase()
  let m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(t)
  if (m) return iso(Number(m[1]), Number(m[2]), Number(m[3]))
  m = /^(\d{1,2})[-/. ](\d{1,2})(?:[-/. ](\d{2}|\d{4}))?$/.exec(t)
  if (m) {
    const day = Number(m[1])
    const month = Number(m[2])
    return m[3] ? iso(fullYear(m[3]), month, day) : nearest(month, day, today)
  }
  m = /^(\d{1,2})\s*([a-z]{3,})\.?(?:\s+(\d{2}|\d{4}))?$/.exec(t)
  if (m) {
    const month = MONTHS[m[2]!.slice(0, 3)]
    if (month === undefined) return null
    const day = Number(m[1])
    return m[3] ? iso(fullYear(m[3]), month, day) : nearest(month, day, today)
  }
  return null
}
