/**
 * Turn a validation finding into plain language for humans.
 *
 * The backend `message` on each finding is terse and storage-flavoured
 * ("document_date is in the future"). The UI wants a short, friendly *title*
 * for scanning (dashboard rows, panel headings) plus the fuller message as
 * detail. This is the single source of that wording, shared by the detail
 * page's "Why this needs review" panel, the dashboard row reasons and the
 * review queue.
 */
import type { ValidationFindingSummary } from '@/api/documents'

export interface ReviewReason {
  rule: string
  field: string | null
  /** Short, human title for scanning, e.g. "Unlikely date". */
  title: string
  /**
   * Friendly name of the metadata attribute the finding is about, e.g.
   * "Document date" for the storage field `document_date`. `null` for
   * document-level findings (`field: null`, e.g. low OCR quality) that don't
   * point at one attribute. Lets the "Why this needs review" panel say
   * explicitly *what* to check, not just why.
   */
  fieldLabel: string | null
  /** The fuller explanation (the backend message), e.g. why it fired. */
  detail: string
}

/**
 * Storage field name → friendly attribute label.
 *
 * A `Map`, not an object literal, and that is load-bearing rather than taste:
 * an object literal inherits `Object.prototype`, so `LABELS['constructor']`
 * returns a *function* and `LABELS['__proto__']` the prototype — neither is
 * nullish, so a `?? fallback` never fires and the caller renders
 * `function Object() { [native code] }`. The keys here come from API JSON, and
 * `Record<string, string>` hides that from the type checker. A `Map` has no
 * inherited keys, so `.get()` is `undefined` for anything not put in it. Findings carry the raw column
 * name (`document_date`, `amount_total`); the panel shows the label so a reader
 * knows which field to look at. Mirrors the labels in DocumentMetadataEditor's
 * rowConfigs. Unknown/unmapped fields fall through to `null` (no attribute
 * chip) rather than leaking a storage name.
 */
const FIELD_LABELS = new Map<string, string>(Object.entries({
  title: 'Title',
  // Findings target either the FK id (`sender_id`) or the resolved name field
  // (`sender`), depending on the rule — see extraction/validation.py.
  sender: 'Sender',
  sender_id: 'Sender',
  recipient: 'Recipient',
  recipient_id: 'Recipient',
  document_date: 'Date on document',
  due_date: 'Due date',
  expiry_date: 'Expiry date',
  amount_total: 'Amount',
  currency: 'Currency',
  // Reached via `fieldLabel()` rather than a finding: no validation rule
  // targets `amount_kind`, but re-extraction can report withholding it.
  amount_kind: 'Amount kind',
}))

/**
 * Storage field name → friendly label, or the raw name when unmapped.
 *
 * Exported for surfaces that name a field OUTSIDE a validation finding — the
 * document timeline reports which fields an extraction withheld. A second copy
 * of this map is the thing to avoid: the labels have to agree wherever a field
 * is named, or the same column reads as two different attributes.
 *
 * Unlike `resolveReviewReason`, this falls back to the raw name instead of
 * `null`. A finding can simply omit an attribute chip; a list of withheld
 * fields cannot omit its members, and a storage name a reader can look up
 * beats silence about a write that did not happen.
 */
export function fieldLabel(field: string): string {
  return FIELD_LABELS.get(field) ?? field
}

/**
 * Storage field name → the metadata editor's row that edits it, or null when no
 * row does. Findings name the column (`amount_total`, `kind_id`, and either
 * `sender_id` or `sender`); the editor's rows are named for what a person edits
 * (`amount` holds the total and its currency). The review strip uses it to open
 * the right row, and the editor to put a finding's ⚠ on it. A `Map` for the same
 * reason as {@link FIELD_LABELS}.
 */
const UI_FIELDS = new Map<string, string>(Object.entries({
  amount_total: 'amount',
  currency: 'amount',
  document_date: 'document_date',
  due_date: 'due_date',
  expiry_date: 'expiry_date',
  summary: 'summary',
  kind_id: 'kind',
  sender: 'sender',
  sender_id: 'sender',
  recipient: 'recipient',
  recipient_id: 'recipient',
}))

/** The editor row a finding's field is edited in, or null (a document-level
 * finding, or a field with no row such as the title). */
export function uiFieldOf(field: string | null): string | null {
  return field === null ? null : (UI_FIELDS.get(field) ?? null)
}

/** Short title per validation rule code. Unknown rules get a safe generic. */
const RULE_TITLES: Record<string, string> = {
  date_plausibility: 'Unlikely date',
  amount_grounding: 'Amount not found in the text',
  amount_currency_coupling: 'Amount and currency mismatch',
  ocr_confidence_gate: 'Hard-to-read text (low OCR quality)',
  empty_extraction: 'Little information found',
  self_reported_low: 'Extraction was unsure',
  missing_sender: 'Sender not identified',
  email_attachments_dropped: 'Some email attachments could not be added',
  email_item_ambiguous: 'Might not be a real document',
  no_text_extracted: 'No text could be read',
  // decoration_image has existed in validation.py since the thin-OCR work but
  // was never given a title here, so it rendered as the generic fallback.
  decoration_image: 'Looks like a logo, not a document',
}

const GENERIC_TITLE = 'Needs a quick check'

/** One finding → its human-facing title + detail. */
export function resolveReviewReason(finding: ValidationFindingSummary): ReviewReason {
  return {
    rule: finding.rule,
    field: finding.field,
    title: RULE_TITLES[finding.rule] ?? GENERIC_TITLE,
    fieldLabel: finding.field ? (FIELD_LABELS.get(finding.field) ?? null) : null,
    detail: finding.message,
  }
}

/** Map a list of findings to reasons, preserving order. */
export function resolveReviewReasons(findings: ValidationFindingSummary[]): ReviewReason[] {
  return findings.map(resolveReviewReason)
}

/**
 * A compact one-line summary of why a document needs review, for tight spaces
 * like dashboard rows: the first `max` titles, with "+N more" when truncated.
 * Empty string when there are no findings.
 */
export function summarizeReviewReasons(
  findings: ValidationFindingSummary[],
  max = 2,
): string {
  if (!findings.length) return ''
  const titles = resolveReviewReasons(findings).map((reason) => reason.title)
  const shown = titles.slice(0, max)
  const extra = titles.length - shown.length
  return extra > 0 ? `${shown.join(', ')} +${extra} more` : shown.join(', ')
}
