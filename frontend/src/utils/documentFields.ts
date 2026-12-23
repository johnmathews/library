/**
 * Formatting for a document's dashboard fields (the ones the Fields menu
 * chooses), shared by every dashboard layout: tiles, rows, table and list.
 *
 * One copy on purpose: each layout arranges the same fields differently, and a
 * field formatted in one place cannot drift between layouts.
 */
import {
  DOCUMENT_LANGUAGES,
  type DocumentLanguage,
  type DocumentListItem,
} from '@/api/documents'
import type { DashboardField } from '@/api/settings'

const dateFormatLong = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
})

// en-GB abbreviates September as "Sept", so each month token is clamped to 3
// letters for a uniform short form (Jan…Dec).
const dateFormatShort = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
})

/**
 * Format an ISO date (`YYYY-MM-DD`) as "17 September 2019", or "17 Sep 2019"
 * when `compact`. Empty for null; an unparseable value comes back as given.
 */
export function formatListDate(iso: string | null, compact: boolean): string {
  if (!iso) return ''
  const parsed = new Date(`${iso}T00:00:00Z`)
  if (Number.isNaN(parsed.getTime())) return iso
  if (!compact) return dateFormatLong.format(parsed)
  return dateFormatShort
    .formatToParts(parsed)
    .map((part) => (part.type === 'month' ? part.value.slice(0, 3) : part.value))
    .join('')
}

/** How long after a document was added its time shows beside the date. */
const TIME_SHOWN_FOR_MS = 48 * 60 * 60 * 1000

/**
 * The calendar date (`YYYY-MM-DD`) and time (`HH:MM`) of an ISO datetime where
 * the reader is. The date in the string itself is the UTC one: the day before,
 * for a document added just after midnight in Amsterdam.
 */
function localMoment(iso: string, timeZone?: string): { date: string; time: string } | null {
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return null
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-GB', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
      timeZone,
    })
      .formatToParts(parsed)
      .map((part) => [part.type, part.value]),
  ) as Partial<Record<Intl.DateTimeFormatPartTypes, string>>
  return {
    date: `${parts.year}-${parts.month}-${parts.day}`,
    time: `${parts.hour}:${parts.minute}`,
  }
}

export function languageName(language: DocumentLanguage): string {
  return DOCUMENT_LANGUAGES.find((item) => item.value === language)?.text ?? language
}

export function fileTypeLabel(item: DocumentListItem): string {
  if (item.mime_type === 'application/pdf') return 'PDF'
  if (item.mime_type.startsWith('image/')) return 'Image'
  if (item.mime_type.startsWith('text/')) return 'Text'
  return 'File'
}

/** The amount in the document's currency ("€ 12.50"), or null when there is none. */
export function formatAmount(item: DocumentListItem): string | null {
  if (item.amount_total === null) return null
  if (item.currency) {
    try {
      return new Intl.NumberFormat('en-GB', {
        style: 'currency',
        currency: item.currency,
        // amount_total is a decimal STRING (backend preserves precision).
        // Number() is safe for the bill/invoice magnitudes this app stores;
        // it would lose precision only beyond ~15 significant digits.
      }).format(Number(item.amount_total))
    } catch {
      return `${item.currency} ${item.amount_total}`
    }
  }
  return item.amount_total
}

/**
 * The configurable dates beyond the document's own date. Each carries a short
 * prefix so several dates side by side stay unambiguous. `created_at` and
 * `updated_at` are datetimes (`moment`), shown as the reader's own date; the
 * others are plain dates.
 */
export const EXTRA_DATE_FIELDS: Partial<
  Record<
    DashboardField,
    { label: string; value: (item: DocumentListItem) => string | null; moment?: boolean }
  >
> = {
  due_date: { label: 'Due', value: (i) => i.due_date },
  expiry_date: { label: 'Expires', value: (i) => i.expiry_date },
  added_date: { label: 'Added', value: (i) => i.created_at, moment: true },
  last_edited: { label: 'Edited', value: (i) => i.updated_at, moment: true },
}

/**
 * The text of one of those dates. A document added in the last 48 hours says
 * the time as well ("23 December 2026, 14:05"): with several arriving in a
 * day, the date alone does not tell them apart. `now` and `timeZone` are for
 * tests; the reader's own clock and zone otherwise.
 */
export function extraDate(
  field: DashboardField,
  item: DocumentListItem,
  compact: boolean,
  { now = Date.now(), timeZone }: { now?: number; timeZone?: string } = {},
): string | null {
  const spec = EXTRA_DATE_FIELDS[field]
  const iso = spec?.value(item) ?? null
  if (!iso) return null
  if (!spec?.moment) return formatListDate(iso, compact)
  const local = localMoment(iso, timeZone)
  if (!local) return iso
  const date = formatListDate(local.date, compact)
  const recentlyAdded =
    field === 'added_date' && now - new Date(iso).getTime() < TIME_SHOWN_FOR_MS
  return recentlyAdded ? `${date}, ${local.time}` : date
}

/** Column headings for the table layout: short, sentence case. */
export const FIELD_COLUMN_LABELS: Record<DashboardField, string> = {
  kind: 'Type',
  sender: 'From',
  tags: 'Tags',
  date: 'Date',
  due_date: 'Due',
  expiry_date: 'Expires',
  added_date: 'Added',
  last_edited: 'Edited',
  language: 'Language',
  status: 'Status',
  amount: 'Amount',
  file_type: 'File type',
}

/** How many tags a document shows before "+N". */
export const MAX_TAGS = 4
