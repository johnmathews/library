<script setup lang="ts">
/**
 * The document's metadata, edited in place: grouped rows whose values are
 * buttons. Clicking one opens THAT field's editor, focused (one field at a time
 * per instance, `activeField`); everything else stays read-only text. Each field
 * autosaves on its own commit via a per-field PATCH: native `change` on blur or
 * selection, Enter in a one-line input, a fieldset-level `focusout` for the
 * three-part dates. The editor closes after a successful commit and when focus
 * or a click leaves its row; Escape puts the stored value back and closes it
 * without a PATCH. A failed save keeps it open with the error. Chip fields
 * (tags, projects, matters) keep their badge links and open from a small Edit
 * button. A viewer gets plain values and no editors.
 *
 * The parent owns `doc` as the single source of truth and binds `v-model:doc`;
 * every save emits the server's fresh DocumentDetail back up so the hero and
 * preview never freeze on a pre-save snapshot. A field's draft is hydrated when
 * it OPENS — never on a prop change — so an SSE refresh mid-edit never clobbers
 * the typing; a change to ANOTHER document (prev/next reuse this component)
 * closes the editor and discards any save still in flight for the old one.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { AppBadge, AppButton, AppDetails, AppMultiSelect } from '@/components/app'
import InlineCombobox, { type ComboOption } from '@/components/InlineCombobox.vue'
import InlineDateField from '@/components/InlineDateField.vue'
import { parseAmount } from '@/utils/inplaceParse'
import { uiFieldOf } from '@/utils/validationReason'
import {
  DOCUMENT_LANGUAGES,
  updateDocument,
  type DocumentDetail,
  type DocumentLanguage,
  type DocumentUpdate,
  type ValidationFinding,
} from '@/api/documents'
import {
  listKinds,
  createKind,
  listSenders,
  listRecipients,
  type KindOption,
  type SenderOption,
  type RecipientOption,
} from '@/api/taxonomy'
import { refreshTaxonomyOptions, useTaxonomyOptions } from '@/composables/taxonomyOptions'
import { useAuthStore } from '@/stores/auth'
import { useDocumentLayout } from '@/composables/useDocumentLayout'
import { ApiError } from '@/api/client'
import type { FacetRef } from '@/api/facets'
import FacetEditor from '@/components/facets/FacetEditor.vue'
import { formatDate, formatDateTime } from '@/utils/documentFormat'

/** A field group's key. What used to be a single "Details" card, then four
 * independent tiles (2026-07-09 to 2026-09-06), is one panel again: this
 * component renders every group in sequence, plus the facet editor and the
 * read-only System provenance block, inside one card.
 *
 * Typed rather than left as `string` so a group's `data-testid` and a template
 * reference to it cannot drift apart silently. */
type MetadataGroupKey = 'classification' | 'parties' | 'dates' | 'hero'

/** Which surface an instance draws (see the `variant` prop). */
type Variant = 'panel' | 'hero' | 'summary'

const props = withDefaults(
  defineProps<{
  /** The document being edited (always non-null; the parent gates on `doc`). */
  doc: DocumentDetail
  /** Facet vocabulary, passed straight through to the embedded facet editor. */
  facets?: FacetRef[]
  /** This document's current facet labels, likewise passed through. */
  facetLabels?: Record<string, string>
  /**
   * Which surface this instance draws.
   *
   * `panel` (default) is the document's one metadata card: every group as a
   * titled section, plus the facet editor and the read-only System block.
   *
   * `hero` is the property list at the top right of the page (option E of
   * the 2026-12-11 mockup): label beside value, one row per field. Same
   * component on purpose — the per-field read/edit bodies (kind's inline add,
   * the three-part date group, amount+currency, the validation badges) are
   * intricate, and a hero that reimplemented them would be a second copy
   * drifting from this one. Instances editing DISJOINT field sets over a
   * shared `v-model:doc` is the arrangement the four split tiles already
   * proved.
   *
   * `summary` is the hero's lead: the summary alone, under the title, as a
   * paragraph in `type-lead` with its label kept for screen readers only. It
   * draws no other field, so it loads none of the option lists.
   */
  variant?: Variant
  /** `hero` only: exactly which fields to draw, in order. */
  fields?: EditableField[]
  /** `panel` only: fields the hero is already showing, so the panel omits
   * them. This is the de-duplication rule — a field renders in exactly one
   * surface — and it is why the panel must be told, rather than deciding. */
  excludeFields?: EditableField[]
  /** Fields whose review findings were resolved: their ⚠ shows as a green
   * tick instead (mockup 261213-review-in-place). UI field names. */
  resolvedFields?: string[]
  /** A Resolve for this field is being saved, so its tick button is busy. */
  resolvingField?: string | null
  }>(),
  // `panel` must be the DEFAULT, not merely the documented intent: the detail
  // view mounts the panel without naming a variant, so a bare optional prop
  // would leave it `undefined` and every `variant === 'panel'` gate — the
  // facet editor, the System block, the card chrome — would silently render
  // nothing.
  {
    variant: 'panel',
    facets: () => [],
    facetLabels: () => ({}),
    fields: () => [],
    excludeFields: () => [],
    resolvedFields: () => [],
    resolvingField: null,
  },
)

const emit = defineEmits<{
  /** The server's fresh DocumentDetail after a per-field PATCH (parent binds `v-model:doc`). */
  (e: 'update:doc', doc: DocumentDetail): void
  /** The resulting label map after the embedded facet editor saves. Forwarded
   * rather than handled here: the parent owns the label state, because it also
   * feeds it from its own route-level fetch. */
  (e: 'facets-saved', labels: Record<string, string>): void
  /** The flagged field's tick button: mark its findings resolved. */
  (e: 'resolve', field: EditableField): void
}>()

// --- Taxonomy options (kind select, sender autocomplete) ----------------------

const kinds = ref<KindOption[]>([])
const senders = ref<SenderOption[]>([])
const recipients = ref<RecipientOption[]>([])

// Existing projects & matters feed their respective multiselects (picking an
// existing name or typing a new one, which the backend upserts on save).
const {
  tags: tagOptions,
  projects: projectOptions,
  matters: matterOptions,
  ensureLoaded: ensureProjectsLoaded,
} = useTaxonomyOptions()
// Only the Content tile renders the tags/projects/matters multiselects; the
// composable caches its fetch, so this is at most one request across the whole
// page regardless.
void ensureProjectsLoaded()
// Tags are identified by slug (unlike projects/matters, keyed by name): the
// multiselect binds slugs, so its suggestion list is the existing tag slugs.
const tagOptionSlugs = computed(() => tagOptions.value.map((tag) => tag.slug))
const projectOptionNames = computed(() => projectOptions.value.map((project) => project.name))
const matterOptionNames = computed(() => matterOptions.value.map((matter) => matter.name))

onMounted(async () => {
  // The hero's summary draws no controlled list, so it asks for none.
  if (props.variant === 'summary') return
  // Only the tile that renders a given controlled-list editor fetches its
  // options: the page mounts one instance per section, so loading kinds in the
  // Content tile (which now carries kind + language) and senders/recipients in
  // the Sender-&-dates tile keeps this to one request each. Best-effort —
  // without options the kind/recipient selects still offer the current value and
  // "Not set", and the sender input just loses its suggestions.
  {
    const [kindResult] = await Promise.allSettled([listKinds()])
    if (kindResult.status === 'fulfilled') kinds.value = kindResult.value
  }
  {
    const [senderResult, recipientResult] = await Promise.allSettled([
      listSenders(),
      listRecipients(),
    ])
    if (senderResult.status === 'fulfilled') senders.value = senderResult.value
    if (recipientResult.status === 'fulfilled') recipients.value = recipientResult.value
  }
})

/** Reload the recipient dropdown options (called after an inline add so a freshly
 * created recipient appears in the list). Best-effort. */
async function loadRecipients(): Promise<void> {
  try {
    recipients.value = await listRecipients()
  } catch {
    // Keep the current list; the new recipient still shows via recipientOptions.
  }
}

/** Reload the kind dropdown options (called after an inline add so a freshly
 * created kind appears in the list). Best-effort. */
async function loadKinds(): Promise<void> {
  try {
    kinds.value = await listKinds()
  } catch {
    // Keep the current list; the new kind still shows via kindOptions.
  }
}

/** Kind's menu: "Not set", every known kind, and the current kind if the list
 * does not have it yet. "Add …" is the menu's own row for unmatched text. */
const kindOptions = computed<ComboOption[]>(() => {
  const items: ComboOption[] = [
    { value: '', text: 'Not set' },
    ...kinds.value.map((kind) => ({ value: kind.slug, text: kind.name })),
  ]
  const current = props.doc.kind
  if (current && !kinds.value.some((kind) => kind.slug === current.slug)) {
    items.push({ value: current.slug, text: current.name })
  }
  return items
})

const languageItems: ComboOption[] = DOCUMENT_LANGUAGES.map((language) => ({
  value: language.value,
  text: language.text,
}))

/** Recipient's menu, by name (the value the PATCH upserts). Mirrors
 * {@link kindOptions}. */
const recipientOptions = computed<ComboOption[]>(() => {
  const items: ComboOption[] = [
    { value: '', text: 'Not set' },
    ...recipients.value.map((recipient) => ({ value: recipient.name, text: recipient.name })),
  ]
  const current = props.doc.recipient
  if (current && !recipients.value.some((recipient) => recipient.name === current.name)) {
    items.push({ value: current.name, text: current.name })
  }
  return items
})

/** Sender's suggestions: the senders already known, by name. */
const senderOptions = computed<ComboOption[]>(() =>
  senders.value.map((sender) => ({ value: sender.name, text: sender.name })),
)

/** The currencies the amount's suffix offers, plus the document's own when it
 * is another one, and "—" when it has none. */
const COMMON_CURRENCIES = ['EUR', 'USD', 'GBP', 'CHF']
const currencyChoices = computed<string[]>(() => {
  const current = currencyDraft.value
  const choices = [...COMMON_CURRENCIES]
  if (current && !choices.includes(current)) choices.push(current)
  if (!current) choices.unshift('')
  return choices
})

// --- Summary rows -------------------------------------------------------------

// No `title`: the page's <h1> is the title's one editor (`InlineTitle`), so
// `#edit-title` exists exactly once on the page (strict-mode e2e locators).
type EditableField =
  | 'kind'
  | 'sender'
  | 'recipient'
  | 'document_date'
  | 'language'
  | 'tags'
  | 'projects'
  | 'matters'
  | 'amount'
  | 'due_date'
  | 'expiry_date'
  | 'summary'
// No `created_at` / `updated_at`: when a document was added and last edited
// is the page's stamp line (`DocumentStampLine`), not a row here (D4,
// 2026-12-11). They were read-only hero rows until then.

interface RowConfig {
  field: EditableField
  label: string
  display: (d: DocumentDetail) => string | null
}

const EMPTY = '—'

const rowConfigs: RowConfig[] = [
  { field: 'kind', label: 'Kind', display: (d) => d.kind?.name ?? null },
  { field: 'sender', label: 'Sender', display: (d) => d.sender?.name ?? null },
  { field: 'recipient', label: 'Recipient', display: (d) => d.recipient?.name ?? null },
  { field: 'document_date', label: 'Date on document', display: (d) => formatDate(d.document_date) },
  { field: 'language', label: 'Language', display: (d) => languageName(d.language) },
  {
    field: 'tags',
    label: 'Tags',
    display: (d) => (d.tags.length ? d.tags.map((tag) => tag.name).join(', ') : null),
  },
  {
    field: 'projects',
    label: 'Projects',
    display: (d) =>
      d.projects.length ? d.projects.map((project) => project.name).join(', ') : null,
  },
  {
    field: 'matters',
    label: 'Matters',
    display: (d) => (d.matters.length ? d.matters.map((matter) => matter.name).join(', ') : null),
  },
  {
    field: 'amount',
    label: 'Amount',
    // A currency with no amount is said, not hidden: it is what the
    // amount_currency_coupling finding asks a person to look at.
    display: (d) =>
      d.amount_total === null
        ? d.currency
          ? `No amount, ${d.currency}`
          : null
        : [d.amount_total, d.currency].filter(Boolean).join(' '),
  },
  { field: 'due_date', label: 'Due date', display: (d) => formatDate(d.due_date) },
  { field: 'expiry_date', label: 'Expiry date', display: (d) => formatDate(d.expiry_date) },
  { field: 'summary', label: 'Summary', display: (d) => d.summary },
]

/** Editable rows keyed by field, so the grouped layout can look each up. */
const rowByField = Object.fromEntries(rowConfigs.map((row) => [row.field, row])) as Record<
  EditableField,
  RowConfig
>

/**
 * Metadata is split into titled groups so different kinds of metadata read as
 * distinct sections rather than one undifferentiated list. Headings are
 * neutral (brand spec §3.2: colour is never decoration); hairlines separate
 * the sections and, in read mode, the label/value rows.
 */
interface FieldGroup {
  key: MetadataGroupKey
  label: string
  fields: EditableField[]
}

const fieldGroups: FieldGroup[] = [
  // What the document IS and what it is filed under. `summary`/`kind` are
  // normally hero-owned and subtracted out by `excludeFields`; they stay listed
  // so hiding one in the hero drops it here rather than off the page.
  //
  // Named "Classification", not "Content": the panel as a whole is Metadata,
  // and a subsection called Content read as the whole panel's title when it sat
  // at the top with nothing above it.
  {
    key: 'classification',
    label: 'Classification',
    fields: ['summary', 'kind', 'language', 'tags', 'projects', 'matters'],
  },
  // Who the document is between, and when it applies. One group until
  // 2026-09-06 ("Sender, recipient & dates"), which put two unrelated kinds of
  // fact under one heading and made the dates hard to find.
  {
    key: 'parties',
    label: 'Sender & recipient',
    fields: ['sender', 'recipient'],
  },
  {
    key: 'dates',
    label: 'Dates',
    fields: ['document_date', 'due_date', 'expiry_date'],
  },
]

/** Every field group, in order, rendered as consecutive sections of the one
 * panel. Kept as a computed (rather than using `fieldGroups` directly) so a
 * group can be dropped for a document that cannot have it without the template
 * growing a second condition. */
const activeGroups = computed<FieldGroup[]>(() => {
  // The hero's lead is the summary, alone.
  if (props.variant === 'summary') return [{ key: 'hero', label: '', fields: ['summary'] }]
  // The hero draws one unlabelled group: exactly the fields it was given.
  if (props.variant === 'hero') {
    // Its own key, NOT 'classification': the Topics block below is gated on
    // that group, and reusing its key would render topics in the hero as well
    // as the panel — the duplication this whole change removes.
    return [{ key: 'hero', label: '', fields: props.fields ?? [] }]
  }
  // The panel draws everything the hero is NOT showing. A group emptied by
  // that subtraction is dropped rather than left as a heading over nothing.
  const excluded = new Set(props.excludeFields ?? [])
  return fieldGroups
    .map((group) => ({ ...group, fields: group.fields.filter((f) => !excluded.has(f)) }))
    .filter((group) => group.fields.length > 0)
})

/** Whether a field has something to show for this document. */
function hasValue(field: EditableField): boolean {
  const shown = rowByField[field]?.display(props.doc)
  return shown !== null && shown !== undefined && shown !== ''
}

/** The hero omits an empty field for a VIEWER (the stat row is a summary, not
 * a form). For someone who may write, an empty field shows as its "Not set"
 * button. That is load-bearing: the panel omits whatever the hero is showing,
 * so a visible-but-empty hero field that the hero also hid would be editable
 * NOWHERE. (Until 2026-12-11 Edit mode revealed it; the four-tile layout
 * before that revealed an empty Financial tile.) */
function showRow(field: EditableField): boolean {
  return props.variant === 'panel' || hasValue(field) || canWrite.value
}

function languageName(language: DocumentLanguage): string {
  return DOCUMENT_LANGUAGES.find((item) => item.value === language)?.text ?? language
}

function sourceLabel(source: string): string {
  return source.charAt(0).toUpperCase() + source.slice(1)
}

// --- Editing in place (per-field autosave) -----------------------------------
//
// Until 2026-12-11 a page-wide Edit mode revealed every field's editor at once.
// Now a field's value is a button that opens that one field's editor, as in a
// Linear issue; the page-wide flag (`useMetadataEditMode`) only arranges the
// page and no longer opens anything here.

// The editors open only for someone who may write (#267): a viewer gets plain
// values, never an input the server would refuse.
const auth = useAuthStore()

/** The one field whose editor is open in this instance, or null. */
const activeField = ref<EditableField | null>(null)

/** Whether the signed-in user gets editors. Every field has one (the read-only
 * timestamps that once had none moved to the stamp line, D4); a viewer gets
 * plain values. */
const canWrite = computed(() => auth.canWrite)

/** Chip fields: their read value is a row of badge LINKS, so clicking a badge
 * must navigate — the editor opens from a separate Edit button instead. */
const CHIP_FIELDS = new Set<EditableField>(['tags', 'projects', 'matters'])

interface ChipLink {
  key: string
  name: string
  to: { path: string; query: Record<string, string> }
  testid: string
}

/** The badge links a chip field shows for this document. */
function chipLinks(field: EditableField): ChipLink[] {
  const d = props.doc
  if (field === 'tags')
    return d.tags.map((t) => ({ key: t.slug, name: t.name, to: { path: '/', query: { tag: t.slug } }, testid: 'tag-badge' }))
  if (field === 'projects')
    return d.projects.map((p) => ({ key: p.slug, name: p.name, to: { path: '/', query: { project: p.slug } }, testid: 'project-badge' }))
  if (field === 'matters')
    return d.matters.map((m) => ({ key: m.slug, name: m.name, to: { path: '/', query: { matter: m.slug } }, testid: 'matter-badge' }))
  return []
}

/** The value button's name: what it changes and what it holds now. */
function valueButtonLabel(field: EditableField): string {
  return `Change ${rowByField[field].label}, ${rowByField[field].display(props.doc) ?? 'not set'}`
}

/** The root element, so focus can be moved within THIS instance (the hero and
 * the panel are two instances on one page). */
const rootEl = ref<HTMLElement | null>(null)

function rowElement(field: EditableField): HTMLElement | null {
  return rootEl.value?.querySelector<HTMLElement>(`[data-testid="row-${field}"]`) ?? null
}

/** The row the review strip pointed at: highlighted until focus leaves its
 * value or the field opens. */
const highlightedField = ref<string | null>(null)

/** Show a field from outside (the review strip's reasons): unfold its section
 * if the panel has it folded, bring the row into view, highlight it and put
 * focus on its value, so the value can be read as it is and Enter opens it.
 * It does not open the editor. Returns false when this instance does not
 * draw the field. */
async function showFromOutside(field: string): Promise<boolean> {
  const group = activeGroups.value.find((g) => (g.fields as string[]).includes(field))
  if (!group) return false
  if (collapsed(group.key)) toggleSection(group.key)
  await nextTick()
  const row = rowElement(field as EditableField)
  if (!row) return false
  row.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  highlightedField.value = field
  rootEl.value
    ?.querySelector<HTMLElement>(`[data-testid="edit-field-${field}"]`)
    ?.focus({ preventScroll: true })
  return true
}

defineExpose({ showFromOutside })

/** Focus the open editor's first control (an input, select or textarea). */
function focusEditor(): void {
  const control = rootEl.value?.querySelector<HTMLElement>(
    '[data-editing] input, [data-editing] select, [data-editing] textarea',
  )
  control?.focus()
  // The value is selected, so typing replaces it (mockup 261213-review-in-place).
  if (control instanceof HTMLInputElement || control instanceof HTMLTextAreaElement) control.select()
}

/** Put focus back on a field's value button (after Enter, Escape or a select). */
function focusValue(field: EditableField): void {
  rootEl.value?.querySelector<HTMLElement>(`[data-testid="edit-field-${field}"]`)?.focus()
}

/** Open one field's editor, hydrated from the document, and focus it. Any
 * other open field in this instance is left (its draft saved, as a click
 * away would). */
async function openField(field: EditableField): Promise<void> {
  if (!canWrite.value) return
  const previous = activeField.value
  if (previous && previous !== field) void leaveField(previous)
  hydrateField(field, props.doc)
  fieldError[field] = null
  highlightedField.value = null
  if (isDateField(field)) dateInvalid[field] = false
  activeField.value = field
  await nextTick()
  focusEditor()
}

/** Close the open editor, optionally returning focus to its value. */
function closeEditor(refocus: boolean): void {
  const field = activeField.value
  activeField.value = null
  if (refocus && field) void nextTick(() => focusValue(field))
}

/** Leave a field: save its draft (a no-op when unchanged), then close it —
 * unless the save failed, which keeps it open with the error and the typing. */
async function leaveField(field: EditableField, refocus = false): Promise<void> {
  await saveField(field)
  if (activeField.value !== field || fieldError[field]) return
  closeEditor(refocus)
}

/** Escape: the stored value back, the editor closed, no PATCH. */
function cancelField(field: EditableField): void {
  hydrateField(field, props.doc)
  fieldError[field] = null
  closeEditor(true)
}

function onRowKeydown(field: EditableField, event: KeyboardEvent): void {
  if (event.key !== 'Escape' || activeField.value !== field) return
  event.preventDefault()
  event.stopPropagation()
  cancelField(field)
}

/** Focus leaving the row leaves the field. Focus moving WITHIN the row (a
 * menu's search box, the amount's currency, the chip × buttons) does not. A null `relatedTarget` (a click on something that
 * takes no focus — WebKit gives a clicked button none — or the window losing
 * focus) is left to the pointer listener below. */
function onRowFocusOut(field: EditableField, event: FocusEvent): void {
  if (activeField.value !== field) return
  const row = event.currentTarget as HTMLElement | null
  const next = event.relatedTarget as Node | null
  if (!next || row?.contains(next)) return
  void leaveField(field)
}

/** A pointer going down outside the open row leaves the field. */
function onDocumentPointerDown(event: Event): void {
  const field = activeField.value
  if (!field) return
  const row = rowElement(field)
  if (row && event.target instanceof Node && row.contains(event.target)) return
  void leaveField(field)
}

watch(activeField, (field) => {
  if (field) document.addEventListener('pointerdown', onDocumentPointerDown, true)
  else document.removeEventListener('pointerdown', onDocumentPointerDown, true)
})

let unmounted = false
onBeforeUnmount(() => {
  unmounted = true
  document.removeEventListener('pointerdown', onDocumentPointerDown, true)
})

const { isSectionCollapsed, toggleSection } = useDocumentLayout()

/**
 * One spacing rule for every subsection, so the panel has a single vertical
 * rhythm instead of each group setting its own margins. A separator plus equal
 * padding above and below; `first:` drops both on the leading section so it
 * sits flush under the panel title.
 *
 * This is what the panel lacked: sections were bare `min-w-0` divs, so a
 * heading butted straight onto the previous group's last field and the
 * structure was invisible.
 */
const SECTION_WRAPPER =
  'min-w-0 border-t border-line pt-5 mt-5 first:border-t-0 first:pt-0 first:mt-0'

/**
 * A read-mode panel row: label beside value once the panel is wide enough,
 * hairlines between rows (design system: SummaryList). Edit mode keeps the
 * two-column form grid, where each control needs the full cell width.
 */
const DETAIL_ROW =
  'border-t border-line py-2.5 first:border-t-0 first:pt-0 @md:grid @md:grid-cols-[10rem_minmax(0,1fr)] @md:gap-x-4 @md:[&>dd]:mt-0'

/**
 * A hero property-list row (option E of the 2026-12-11 mockup): label beside
 * value at every width, rows at least 32px tall, and no hairlines — the list
 * sits beside the summary, where rules would box it in. The label column is
 * 120px, not the mockup's 104px: the mockup's "Date" is "Date on document"
 * here, which would wrap at 104.
 */
const HERO_ROW = 'grid min-h-8 grid-cols-[7.5rem_minmax(0,1fr)] items-baseline gap-x-3 py-1'

/** Each surface's classes for a row and its parts, in one place so the three
 * surfaces cannot drift apart branch by branch in the template. */
const SURFACE: Record<
  Variant,
  { row: string; value: string; editor: string; after: string }
> = {
  // Values in `text-base`; an editor and the notes under it take the value
  // column once the panel is wide enough to put labels beside values.
  panel: {
    row: DETAIL_ROW,
    value: 'mt-2 min-w-0 break-words leading-snug text-base text-ink',
    editor: 'mt-2 min-w-0 leading-snug text-base text-ink',
    after: '@md:col-start-2',
  },
  // Values in `type-body` (14px). An open editor stays in the value column, the
  // size of the text (mockup 261213-review-in-place): menus and the calendar
  // float over the page instead of widening the row.
  hero: {
    row: HERO_ROW,
    value: 'min-w-0 break-words text-sm text-ink',
    editor: 'min-w-0 text-sm text-ink',
    after: 'col-start-2',
  },
  // The summary under the title, in `type-lead` and `ink-secondary` (design
  // system: Card, "A document's Summary card holds its summary in type-lead").
  summary: {
    row: '',
    value: 'min-w-0 break-words type-lead text-ink-secondary',
    editor: 'min-w-0 type-lead text-ink',
    after: '',
  },
}

const surface = computed(() => SURFACE[props.variant])

/** A row's label. The summary's is for screen readers only — the paragraph
 * under the title needs no "Summary" over it — unless a finding flags it, when
 * the label carries the ⚠ badge and must be seen. */
function labelClass(field: EditableField): string {
  if (props.variant === 'summary' && !findingsByField.value[field]?.length) return 'sr-only'
  return 'flex items-center gap-1.5 text-[13px] font-semibold text-ink-secondary'
}

const ROOT_ATTRS: Record<Variant, { id: string; class: string; testid: string }> = {
  panel: { id: 'document-details', class: 'card p-5 @container', testid: 'metadata-panel' },
  hero: { id: 'document-hero-fields', class: '@container', testid: 'hero-fields' },
  summary: { id: 'document-hero-summary', class: '', testid: 'hero-summary' },
}
const root = computed(() => ROOT_ATTRS[props.variant])

/** Collapsed state for one subsection (panel only — the hero never folds). */
function collapsed(key: string): boolean {
  return props.variant === 'panel' && isSectionCollapsed(key)
}

/** Accessibility + test hooks for a section's fold button, kept in one place
 * so the five call sites cannot drift apart. */
function sectionToggleAttrs(key: string): Record<string, string> {
  return {
    type: 'button',
    'aria-expanded': String(!collapsed(key)),
    'aria-controls': `document-details-${key}`,
    'data-testid': `section-toggle-${key}`,
  }
}

/** The fields whose draft is a plain string (text inputs + selects). */
type StringDraftField =
  | 'summary'
  | 'sender'
  | 'recipient'
  | 'kind'
  | 'language'
  | 'amount'

/** Draft string values for the text and select fields, keyed by field. */
const drafts = reactive<Record<StringDraftField, string>>({
  summary: '',
  sender: '',
  recipient: '',
  kind: '',
  language: '',
  amount: '',
})
/** Tags draft as a discrete slug list (not a comma-joined string): binds the
 * chip multiselect directly, mirroring {@link projectsDraft}. Tags are keyed by
 * slug, so this is the list of slugs the PATCH sends and the chips display. */
const tagsDraft = ref<string[]>([])
/** Projects draft as a discrete list (not a comma-joined string): project names
 * are free text and may contain commas, so the multiselect binds this array
 * directly — no encode/decode round-trip that a comma would corrupt. */
const projectsDraft = ref<string[]>([])
/** Matters draft as a discrete list (mirrors {@link projectsDraft}): matter
 * names are free text and may contain commas, so the multiselect binds this
 * array directly rather than a comma-joined string. */
const mattersDraft = ref<string[]>([])
/** Draft ISO date strings for the date fields. */
const dateDrafts = reactive<{
  document_date: string | null
  due_date: string | null
  expiry_date: string | null
}>({ document_date: null, due_date: null, expiry_date: null })
/** Whether a date field's typed text cannot be read as a date (the field stays
 * open with an error rather than saving its last good reading). */
const dateInvalid = reactive<Record<DateField, boolean>>({
  document_date: false,
  due_date: false,
  expiry_date: false,
})
type DateField = 'document_date' | 'due_date' | 'expiry_date'
function isDateField(field: EditableField): field is DateField {
  return field === 'document_date' || field === 'due_date' || field === 'expiry_date'
}
/** Each date editor's input id (e2e and focus rely on them). */
const DATE_INPUT_IDS: Record<DateField, string> = {
  document_date: 'edit-document-date',
  due_date: 'edit-due-date',
  expiry_date: 'edit-expiry-date',
}
/** Draft currency for the amount field (its suffix select). */
const currencyDraft = ref('')
/** Per-field in-flight guard, validation/save error, and transient "Saved" flag. */
const savingField = reactive<Record<string, boolean>>({})
const fieldError = reactive<Record<string, string | null>>({})
const savedField = reactive<Record<string, boolean>>({})

/** In-flight save per field: a second commit of the same field while one is
 * saving (Enter fires `change` and `keyup`) joins it instead of sending a
 * second PATCH. */
const inFlight: Partial<Record<EditableField, Promise<void>>> = {}

/** Load one field's draft from a document: from `props.doc` when the field
 * opens or Escape reverts it, and from the server response after a save, so a
 * canonicalised value (e.g. slugified tags) is reflected back in the editor.
 * Takes the document explicitly: after emitting `update:doc` the parent's prop
 * hasn't propagated back down yet, so reading `props.doc` there would be stale. */
function hydrateField(field: EditableField, d: DocumentDetail): void {
  switch (field) {
    case 'summary': drafts.summary = d.summary ?? ''; break
    case 'sender': drafts.sender = d.sender?.name ?? ''; break
    case 'recipient': drafts.recipient = d.recipient?.name ?? ''; break
    case 'tags': tagsDraft.value = d.tags.map((tag) => tag.slug); break
    case 'projects': projectsDraft.value = d.projects.map((project) => project.name); break
    case 'matters': mattersDraft.value = d.matters.map((matter) => matter.name); break
    case 'kind': drafts.kind = d.kind?.slug ?? ''; break
    case 'language': drafts.language = d.language; break
    case 'amount':
      drafts.amount = d.amount_total ?? ''
      currencyDraft.value = d.currency ?? ''
      break
    case 'document_date': dateDrafts.document_date = d.document_date; break
    case 'due_date': dateDrafts.due_date = d.due_date; break
    case 'expiry_date': dateDrafts.expiry_date = d.expiry_date; break
  }
}

// Another document (prev/next and the review queue reuse the page, so only the
// prop changes): close the editor, forget the old document's errors and
// "Saved" flashes, and stop waiting on its saves (`saveField` discards their
// results). A refresh of the SAME document changes nothing here.
watch(
  () => props.doc.id,
  () => {
    activeField.value = null
    for (const key of Object.keys(fieldError)) fieldError[key] = null
    for (const key of Object.keys(savedField)) savedField[key] = false
    for (const key of Object.keys(savingField)) savingField[key] = false
    for (const key of Object.keys(inFlight) as EditableField[]) delete inFlight[key]
  },
)

/** Whether a field's draft differs from the stored value — guards autosave so a
 * plain focus-through (no real edit) never fires a needless PATCH. */
function fieldDirty(field: EditableField): boolean {
  const d = props.doc
  switch (field) {
    case 'summary': return (drafts.summary.trim() || null) !== (d.summary ?? null)
    case 'sender': return (drafts.sender.trim() || null) !== (d.sender?.name ?? null)
    case 'recipient': return (drafts.recipient.trim() || null) !== (d.recipient?.name ?? null)
    case 'kind': return (drafts.kind || null) !== (d.kind?.slug ?? null)
    case 'language': return drafts.language !== d.language
    case 'tags': {
      // Tags are an unordered set, full-replaced by slug; compare sorted slugs
      // element-wise so a reorder-only edit (or the server returning a different
      // order) isn't seen as a change. Mirrors projects/matters.
      const next = [...tagsDraft.value].sort()
      const current = d.tags.map((t) => t.slug).sort()
      return next.length !== current.length || next.some((slug, i) => slug !== current[i])
    }
    case 'projects': {
      // Projects are an unordered set, full-replaced by name; compare sorted
      // names element-wise (not a joined string, which a comma in a name would
      // make ambiguous) so a reorder-only edit isn't seen as a change.
      const next = [...projectsDraft.value].sort()
      const current = d.projects.map((p) => p.name).sort()
      return next.length !== current.length || next.some((name, i) => name !== current[i])
    }
    case 'matters': {
      // Matters are an unordered set, full-replaced by name; compare sorted
      // names element-wise (mirrors projects) so a reorder-only edit isn't seen
      // as a change.
      const next = [...mattersDraft.value].sort()
      const current = d.matters.map((m) => m.name).sort()
      return next.length !== current.length || next.some((name, i) => name !== current[i])
    }
    // Unreadable text counts as a change, so leaving the field reports it
    // instead of quietly keeping the old date.
    case 'document_date': return dateInvalid.document_date || (dateDrafts.document_date ?? null) !== (d.document_date ?? null)
    case 'due_date': return dateInvalid.due_date || (dateDrafts.due_date ?? null) !== (d.due_date ?? null)
    case 'expiry_date': return dateInvalid.expiry_date || (dateDrafts.expiry_date ?? null) !== (d.expiry_date ?? null)
    case 'amount': {
      const typed = drafts.amount.trim()
      const amount = typed ? (parseAmount(typed) ?? typed) : null
      const currency = currencyDraft.value.trim() || null
      return amount !== (d.amount_total ?? null) || currency !== (d.currency ?? null)
    }
  }
  return false
}

/** The PATCH body for one field — exactly that field's column(s). Returns null
 * (and sets fieldError) when the field fails client-side validation. */
function buildPatch(field: EditableField): DocumentUpdate | null {
  switch (field) {
    case 'summary':
      return { summary: drafts.summary.trim() || null }
    case 'sender':
      return { sender: drafts.sender.trim() || null }
    case 'recipient':
      return { recipient: drafts.recipient.trim() || null }
    case 'kind':
      return { kind_slug: drafts.kind || null }
    case 'language':
      return { language: drafts.language as DocumentLanguage }
    case 'tags':
      return { tags: [...tagsDraft.value] }
    case 'projects':
      return { projects: [...projectsDraft.value] }
    case 'matters':
      return { matters: [...mattersDraft.value] }
    case 'document_date':
    case 'due_date':
    case 'expiry_date':
      if (dateInvalid[field]) {
        fieldError[field] = 'Write a date, like 5 dec, 5-12-2026 or 2026-12-05'
        return null
      }
      return { [field]: dateDrafts[field] }
    case 'amount': {
      const typed = drafts.amount.trim()
      const currency = currencyDraft.value.trim()
      if (!typed) return { amount_total: null, currency: currency || null }
      const amount = parseAmount(typed)
      if (amount === null) {
        fieldError.amount = 'Write the amount as a number, like 187,17 or 187.17'
        return null
      }
      return { amount_total: amount, currency: currency || null }
    }
  }
}

/** What a failed save says: which field, and why (the server's reason, or
 * that it could not be reached). */
function saveErrorMessage(field: EditableField, error: unknown): string {
  const what = rowByField[field].label.toLowerCase()
  if (error instanceof ApiError && error.status !== 0) return `Couldn't save the ${what}: ${error.detail}`
  if (error instanceof ApiError)
    return `Couldn't save the ${what}: the server could not be reached. Check your connection and try again.`
  return `Couldn't save the ${what}: something in the page went wrong. Reload the page and try again.`
}

/** Autosave one field: skip when unchanged or invalid, PATCH just that field,
 * replace the document with the response, and flash a brief "Saved". A commit
 * while the same field is saving waits for that save and then saves again,
 * which sends nothing unless the value changed meanwhile: a tag added during a
 * slow save is saved, not lost. */
function saveField(field: EditableField): Promise<void> {
  const pending = inFlight[field]
  if (pending) return pending.then(() => saveField(field))
  const run = runSave(field).finally(() => {
    if (inFlight[field] === run) delete inFlight[field]
  })
  inFlight[field] = run
  return run
}

async function runSave(field: EditableField): Promise<void> {
  fieldError[field] = null
  if (!fieldDirty(field)) return
  const patch = buildPatch(field)
  if (!patch) return
  // The document this save is for: if the page moves on to another one (or
  // away) before the response lands, the response is dropped — emitting it
  // would put the old document back on the page.
  const id = props.doc.id
  const sent = JSON.stringify(patch)
  savingField[field] = true
  try {
    const updated = await updateDocument(id, patch)
    if (unmounted || props.doc.id !== id) return
    emit('update:doc', updated)
    // Take the server's form of the value only if the draft is still what was
    // sent: newer typing stays, and the save that follows sends it.
    if (JSON.stringify(buildPatch(field)) === sent) hydrateField(field, updated)
    // A tags/projects/matters edit may have created a new entry inline; refresh
    // the shared taxonomy cache so it's offered in the multiselect and elsewhere.
    if (field === 'tags' || field === 'projects' || field === 'matters')
      void refreshTaxonomyOptions()
    savedField[field] = true
    window.setTimeout(() => {
      savedField[field] = false
    }, 2000)
  } catch (error: unknown) {
    if (unmounted || props.doc.id !== id) return
    fieldError[field] = saveErrorMessage(field, error)
  } finally {
    if (props.doc.id === id) savingField[field] = false
  }
}


// --- Picking from a menu, and adding a new name -------------------------------

/** A choice from Kind's, Recipient's or Language's menu: save it and close. */
function pickOption(field: 'kind' | 'recipient' | 'language', value: string): void {
  drafts[field] = value
  void leaveField(field, true)
}

/** "Add … as a recipient": save the typed name (the backend upserts it by name,
 * case-insensitively), then refresh the lists so it is offered next time. */
async function addRecipient(name: string): Promise<void> {
  const trimmed = name.trim()
  if (!trimmed) return
  drafts.recipient = trimmed
  await leaveField('recipient', true)
  await loadRecipients()
  await refreshTaxonomyOptions()
}

/** "Add … as a kind": create it (POST /api/kinds slugifies, sentence-cases,
 * dedupes and refuses a near-duplicate), select it and save. A refusal keeps the
 * menu open with the server's reason. */
async function addKind(name: string): Promise<void> {
  const trimmed = name.trim()
  if (!trimmed) return
  fieldError.kind = null
  let created
  try {
    created = await createKind(trimmed)
  } catch (err) {
    fieldError.kind =
      err instanceof ApiError ? err.detail : 'Could not add the kind. Try again later.'
    return
  }
  if (!kinds.value.some((kind) => kind.slug === created.slug)) {
    kinds.value = [...kinds.value, { ...created, document_count: 0 }]
  }
  drafts.kind = created.slug
  await leaveField('kind', true)
  await loadKinds()
  await refreshTaxonomyOptions()
}

/** Grows a text area to fit what it holds, so the summary never scrolls inside
 * a box while it is edited. */
function growToFit(el: HTMLTextAreaElement): void {
  el.style.height = 'auto'
  el.style.height = `${el.scrollHeight}px`
}
const vAutogrow = {
  mounted(el: HTMLTextAreaElement): void {
    growToFit(el)
    el.addEventListener('input', () => growToFit(el))
  },
  updated: growToFit,
}

// --- Validation findings ------------------------------------------------------

/** Findings indexed by UI field name. */
const findingsByField = computed<Record<string, ValidationFinding[]>>(() => {
  const findings = props.doc.validation?.findings
  if (!findings?.length) return {}
  const result: Record<string, ValidationFinding[]> = {}
  for (const finding of findings) {
    const uiField = uiFieldOf(finding.field)
    if (uiField !== null) (result[uiField] ??= []).push(finding)
  }
  return result
})

const latestExtractionEvent = computed(() => {
  return (
    props.doc.events.filter((event) => event.event.startsWith('extraction')).at(-1) ?? null
  )
})
</script>

<template>
  <!-- ONE metadata panel. Between 2026-07-09 and 2026-09-06 this was four
       independent tiles plus a separate Facets card, which put the same fields
       on screen twice (once here, once in the hero) and gave a single-field
       Financial group a card of its own. Now every group is a titled SECTION of
       one card: a heading and a hairline still separate them visually, but
       there is one card, one drag handle, one place a field lives.

       There is no Edit toggle: each value is a button that opens its own
       editor in place (see the script's "Editing in place").

       Sizing is a CONTAINER query, not a viewport one: this panel sits in a grid
       column that is viewport-minus-sidebar, so `sm:`/`lg:` would break at the
       wrong moment (see docs/frontend-view-principles.md §5.1). -->
  <div
    ref="rootEl"
    :id="root.id"
    :class="root.class"
    :data-testid="root.testid"
  >
    <!-- The panel's own title. Without it the first subsection's heading read as
         the whole panel's name, which is why "Content" looked like it labelled
         everything below it. -->
    <h2
      v-if="variant === 'panel'"
      class="mb-5 text-base font-[650] text-ink"
    >
      Metadata
    </h2>

    <div
      v-for="group in activeGroups"
      :key="group.key"
      :id="`document-details-${group.key}`"
      :class="variant === 'panel' ? SECTION_WRAPPER : 'min-w-0'"
      :data-testid="`metadata-section-${group.key}`"
    >
      <section>
        <component
          :is="variant === 'panel' ? 'button' : 'div'"
          v-if="group.label"
          v-bind="variant === 'panel' ? sectionToggleAttrs(group.key) : {}"
          :class="[
            'flex w-full items-center gap-2 text-left',
            collapsed(group.key) ? '' : 'mb-4',
          ]"
          @click="variant === 'panel' ? toggleSection(group.key) : undefined"
        >
          <h3 class="text-sm font-[650] text-ink">
            {{ group.label }}
          </h3>
          <svg
            v-if="variant === 'panel'"
            class="ml-auto h-4 w-4 shrink-0 text-ink-secondary transition-transform"
            :class="collapsed(group.key) ? '-rotate-90' : ''"
            xmlns="http://www.w3.org/2000/svg"
            fill="none"
            viewBox="0 0 24 24"
            stroke-width="2"
            stroke="currentColor"
            aria-hidden="true"
          >
            <path stroke-linecap="round" stroke-linejoin="round" d="m19.5 8.25-7.5 7.5-7.5-7.5" />
          </svg>
        </component>
        <div v-if="!collapsed(group.key)">
        <dl class="grid grid-cols-1">
          <template v-for="field in group.fields" :key="field">
          <div
            v-if="showRow(field)"
            :data-testid="`row-${field}`"
            :class="[surface.row, highlightedField === field ? 'row-highlight' : '']"
            :data-highlighted="highlightedField === field ? 'true' : undefined"
            @focusout="onRowFocusOut(field, $event)"
            @keydown="onRowKeydown(field, $event)"
          >
            <dt :class="labelClass(field)">
              {{ rowByField[field].label }}
              <template v-if="findingsByField[field]?.length">
                <AppBadge
                  v-for="finding in findingsByField[field]"
                  :key="finding.rule"
                  colour="yellow"
                  :title="finding.message"
                  data-testid="validation-badge"
                >⚠</AppBadge>
              </template>
              <span
                v-else-if="resolvedFields.includes(field)"
                class="inline-flex h-5 w-[22px] items-center justify-center rounded-full bg-confirm-tint text-confirm"
                title="Resolved"
                data-testid="resolved-badge"
              >
                <svg class="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7" /></svg>
                <span class="sr-only">Resolved</span>
              </span>
            </dt>
            <!-- The open editor: the field's own control, autosaving on its
                 commit. Each editor owns its trigger: native `change` (blur for
                 text, selection for selects); Enter in a one-line input; a
                 fieldset-level `focusout` for the three-part dates, so a date
                 saves once when focus leaves the group rather than on every
                 sub-field commit. `data-editing` is how `focusEditor` finds
                 the control to focus when it opens. -->
            <dd v-if="activeField === field" :class="surface.editor" data-editing>
              <!-- Summary: a text area in the summary's own type that grows as
                   it fills, with no box. Enter is a new line; Cmd/Ctrl+Enter or
                   leaving the field saves. -->
              <template v-if="field === 'summary'">
                <div class="inplace-field">
                  <textarea
                    id="edit-summary"
                    v-model="drafts.summary"
                    v-autogrow
                    class="inplace-input"
                    rows="1"
                    aria-label="Summary"
                    :aria-invalid="fieldError.summary ? 'true' : undefined"
                    :aria-describedby="fieldError.summary ? 'edit-summary-error' : undefined"
                    @change="saveField('summary')"
                    @keydown.enter.meta.prevent="leaveField('summary', true)"
                    @keydown.enter.ctrl.prevent="leaveField('summary', true)"
                  />
                </div>
                <p v-if="fieldError.summary" id="edit-summary-error" class="mt-1 text-sm text-error-ink" role="alert">
                  {{ fieldError.summary }}
                </p>
              </template>
              <!-- Kind, Recipient and Language: the value stays in place and a
                   small menu with a search box opens under it (mockup option H).
                   Kind and Recipient offer "Add …" for a name not in the list. -->
              <InlineCombobox
                v-else-if="field === 'kind'"
                id="edit-kind"
                label="Kind"
                :options="kindOptions"
                :current="drafts.kind"
                :current-text="doc.kind?.name ?? ''"
                add-noun="kind"
                :error-message="fieldError.kind ?? undefined"
                @pick="(value) => pickOption('kind', value)"
                @add="addKind"
              />
              <InlineCombobox
                v-else-if="field === 'recipient'"
                id="edit-recipient"
                label="Recipient"
                :options="recipientOptions"
                :current="drafts.recipient"
                :current-text="doc.recipient?.name ?? ''"
                add-noun="recipient"
                :error-message="fieldError.recipient ?? undefined"
                @pick="(value) => pickOption('recipient', value)"
                @add="addRecipient"
              />
              <InlineCombobox
                v-else-if="field === 'language'"
                id="edit-language"
                label="Language"
                :options="languageItems"
                :current="drafts.language"
                :current-text="languageName(doc.language)"
                :error-message="fieldError.language ?? undefined"
                @pick="(value) => pickOption('language', value)"
              />
              <!-- Sender: typed in place, the senders already known suggested
                   in the same menu as the person types. -->
              <div
                v-else-if="field === 'sender'"
                class="inplace-field"
                @change="saveField('sender')"
                @keydown.enter.prevent="leaveField('sender', true)"
              >
                <InlineCombobox
                  id="edit-sender"
                  v-model:text="drafts.sender"
                  label="Sender"
                  mode="suggest"
                  :options="senderOptions"
                  :error-message="fieldError.sender ?? undefined"
                  @pick="leaveField('sender', true)"
                />
              </div>
              <AppMultiSelect
                v-else-if="field === 'tags'"
                id="edit-tags"
                v-model="tagsDraft"
                label="Tags"
                :options="tagOptionSlugs"
                placeholder="Select or add a tag…"
                :error-message="fieldError.tags ?? undefined"
                @change="saveField('tags')"
              />
              <AppMultiSelect
                v-else-if="field === 'projects'"
                id="edit-projects"
                v-model="projectsDraft"
                label="Projects"
                :options="projectOptionNames"
                placeholder="Select or add a project…"
                :error-message="fieldError.projects ?? undefined"
                @change="saveField('projects')"
              />
              <template v-else-if="field === 'matters'">
                <AppMultiSelect
                  id="edit-matters"
                  v-model="mattersDraft"
                  label="Matters"
                  :options="matterOptionNames"
                  placeholder="Select or add a matter…"
                  :error-message="fieldError.matters ?? undefined"
                  @change="saveField('matters')"
                />
                <p class="mt-1 text-xs text-ink-secondary">
                  Editing here pins the matters for this document — auto-classification
                  no longer touches it.
                </p>
              </template>
              <!-- Amount: one field the size of the text — the number, with the
                   currency as a quiet suffix you pick from a list (mockup
                   question 1, option A). -->
              <template v-else-if="field === 'amount'">
                <div
                  class="inplace-field flex items-center gap-1.5"
                  @change="saveField('amount')"
                  @keydown.enter.prevent="leaveField('amount', true)"
                >
                  <input
                    id="edit-amount"
                    v-model="drafts.amount"
                    type="text"
                    class="inplace-input flex-1 tabular-nums"
                    inputmode="decimal"
                    autocomplete="off"
                    aria-label="Amount"
                    :aria-invalid="fieldError.amount ? 'true' : undefined"
                    :aria-describedby="fieldError.amount ? 'edit-amount-error' : undefined"
                  />
                  <select
                    id="edit-currency"
                    v-model="currencyDraft"
                    class="inplace-suffix"
                    aria-label="Currency"
                  >
                    <option v-for="code in currencyChoices" :key="code" :value="code">
                      {{ code || '—' }}
                    </option>
                  </select>
                </div>
                <p v-if="fieldError.amount" id="edit-amount-error" class="mt-1 text-sm text-error-ink" role="alert">
                  {{ fieldError.amount }}
                </p>
              </template>
              <!-- Dates: typed in place, read day before month, with a calendar
                   under the field (mockup question 3, option F). -->
              <div
                v-else-if="isDateField(field)"
                class="inplace-field"
                @keydown.enter.prevent="leaveField(field, true)"
              >
                <InlineDateField
                  :id="DATE_INPUT_IDS[field]"
                  v-model="dateDrafts[field]"
                  v-model:invalid="dateInvalid[field]"
                  :label="rowByField[field].label"
                  :error-message="fieldError[field] ?? undefined"
                  @commit="leaveField(field, true)"
                />
              </div>
            </dd>
            <!-- Chip fields with values: the badges stay LINKS to the
                 filtered dashboard, so the editor opens from its own small
                 Edit button beside them. -->
            <dd
              v-else-if="CHIP_FIELDS.has(field) && chipLinks(field).length"
              class="mt-2 flex flex-wrap items-center gap-2"
              data-testid="row-value"
            >
              <RouterLink
                v-for="chip in chipLinks(field)"
                :key="chip.key"
                :to="chip.to"
                :data-testid="chip.testid"
                class="rounded-full"
              >
                <AppBadge colour="grey">{{ chip.name }}</AppBadge>
              </RouterLink>
              <button
                v-if="canWrite"
                type="button"
                class="rounded-sm p-1 text-ink-secondary transition-colors hover:bg-tile hover:text-ink"
                :data-testid="`edit-field-${field}`"
                :aria-label="`Edit ${rowByField[field].label.toLowerCase()}`"
                @click="openField(field)"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke-width="1.5"
                  stroke="currentColor"
                  class="h-4 w-4"
                  aria-hidden="true"
                >
                  <path
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    d="m16.862 4.487 1.687-1.688a1.875 1.875 0 1 1 2.652 2.652L10.582 16.07a4.5 4.5 0 0 1-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 0 1 1.13-1.897l8.932-8.931Zm0 0L19.5 7.125"
                  />
                </svg>
              </button>
            </dd>
            <!-- An editable value: at rest it reads as plain text (no edge,
                 no fill); hover gives a `tile` fill, with a negative inline
                 margin matching the padding so the text does not shift
                 (mockup 261211-document-detail). An empty one says "Not set",
                 so it can still be clicked. -->
            <dd
              v-else-if="canWrite"
              :class="[surface.value, findingsByField[field]?.length ? 'flex flex-wrap items-center justify-between gap-x-2 gap-y-1' : '']"
              data-testid="row-value"
            >
              <button
                type="button"
                class="-mx-1.5 inline-block max-w-[calc(100%+0.75rem)] cursor-text rounded-sm px-1.5 text-left break-words transition-colors hover:bg-tile"
                :data-testid="`edit-field-${field}`"
                :aria-label="valueButtonLabel(field)"
                @click="openField(field)"
                @blur="highlightedField === field && (highlightedField = null)"
              >
                <template v-if="hasValue(field)">{{ rowByField[field].display(doc) }}</template>
                <span v-else class="text-ink-secondary">Not set</span>
              </button>
              <!-- The row wraps (flex-wrap above): where the value and the
                   button do not fit side by side, as in the hero's narrow
                   property column, the button drops below the value instead
                   of squeezing it onto two lines. -->
              <!-- A flagged field's Resolve, at the end of its row: the same
                   button as the strip's, so the person can finish where they
                   checked the value (mockup 261213-review-in-place, decision
                   8: a tick alone was easy to miss). Below 640px it is the
                   tick alone, so the value keeps its width on a phone. Named
                   for the field either way. -->
              <AppButton
                v-if="findingsByField[field]?.length"
                type="button"
                variant="confirm"
                size="sm"
                class="shrink-0 gap-1.5 max-sm:w-[30px] max-sm:!px-0"
                :busy="resolvingField === field"
                :aria-label="resolvingField === field ? 'Resolving…' : 'Resolve ' + rowByField[field].label"
                :title="`Resolve ${rowByField[field].label}`"
                :data-testid="`resolve-field-${field}`"
                @click="emit('resolve', field)"
              >
                <svg class="h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7" /></svg>
                <!-- The working label goes in the slot, not busy-label, which
                     would replace the tick and burst the phone's square. -->
                <span class="max-sm:hidden" data-testid="resolve-row-label">{{ resolvingField === field ? 'Resolving…' : 'Resolve' }}</span>
              </AppButton>
            </dd>
            <!-- Read-only: a viewer's values. -->
            <dd
              v-else
              :class="surface.value"
              data-testid="row-value"
              >{{ rowByField[field].display(doc) ?? EMPTY }}</dd
            >
            <!-- A save error whose editor has closed (another field was
                 opened before the save came back): said beside the value, so
                 it is never lost. An open editor shows its own. -->
            <p
              v-if="fieldError[field] && activeField !== field"
              class="mt-1 text-sm text-error-ink"
              :class="surface.after"
              :data-testid="`field-error-${field}`"
            >
              {{ fieldError[field] }}
            </p>
            <p
              v-if="savedField[field]"
              class="mt-1 flex items-center gap-1 text-xs font-medium text-ink-secondary"
              :class="surface.after"
              :data-testid="`saved-${field}`"
            >
              <svg
                xmlns="http://www.w3.org/2000/svg"
                viewBox="0 0 20 20"
                fill="currentColor"
                class="w-3.5 h-3.5"
                aria-hidden="true"
              >
                <path
                  fill-rule="evenodd"
                  d="M16.704 4.153a.75.75 0 0 1 .143 1.052l-8 10.5a.75.75 0 0 1-1.127.075l-4.5-4.5a.75.75 0 0 1 1.06-1.06l3.894 3.893 7.48-9.817a.75.75 0 0 1 1.05-.143Z"
                  clip-rule="evenodd"
                />
              </svg>
              Saved
            </p>
          </div>
          </template>
        </dl>
        <!-- Topics: auto-extracted subject phrases, read-only badge pills. They
             describe what the document is about, so they live in the Content
             tile; hidden entirely when the document has none. -->
        <dl
          v-if="variant === 'panel' && group.key === 'classification' && doc.topics.length"
          class="mt-5 grid grid-cols-1 border-t border-line pt-4"
        >
          <div data-testid="row-topics">
            <dt class="text-[13px] font-semibold text-ink-secondary">
              Topics
            </dt>
            <dd class="mt-2 flex flex-wrap gap-2" data-testid="row-value">
              <AppBadge
                v-for="topic in doc.topics"
                :key="topic"
                colour="grey"
                data-testid="topic-badge"
                >{{ topic }}</AppBadge
              >
            </dd>
          </div>
        </dl>
        </div>
      </section>
    </div>

    <!-- Facet labels (controlled vocabulary, docs/facets.md) as a section of
         this panel rather than a card of its own. `flat` drops FacetEditor's
         own card chrome and heading so it reads as one more group here; the
         spending drill-through still mounts it un-flat, with its card. -->
    <div
      v-if="variant === 'panel'"
      id="document-details-facets"
      :class="SECTION_WRAPPER"
      data-testid="metadata-section-facets"
    >
      <section>
        <button
          v-bind="sectionToggleAttrs('facets')"
          :class="['flex w-full items-center gap-2 text-left', collapsed('facets') ? '' : 'mb-4']"
          @click="toggleSection('facets')"
        >
          <h3 class="text-sm font-[650] text-ink">
            Facets
          </h3>
          <svg
            class="ml-auto h-4 w-4 shrink-0 text-ink-secondary transition-transform"
            :class="collapsed('facets') ? '-rotate-90' : ''"
            xmlns="http://www.w3.org/2000/svg"
            fill="none"
            viewBox="0 0 24 24"
            stroke-width="2"
            stroke="currentColor"
            aria-hidden="true"
          >
            <path stroke-linecap="round" stroke-linejoin="round" d="m19.5 8.25-7.5 7.5-7.5-7.5" />
          </svg>
        </button>
        <div v-if="!collapsed('facets')">
        <FacetEditor
          flat
          :document-id="doc.id"
          :facets="props.facets ?? []"
          :labels="props.facetLabels ?? {}"
          @saved="emit('facets-saved', $event)"
        />
        </div>
      </section>
    </div>

    <!-- System: read-only provenance (status, OCR, source, extraction) with a
         neutral heading. Always present — it is the one group that can never be
         empty, so it anchors the bottom of the panel. -->
    <div
      v-if="variant === 'panel'"
      id="document-details-system"
      :class="SECTION_WRAPPER"
      data-testid="metadata-section-system"
    >
      <section>
        <button
          v-bind="sectionToggleAttrs('system')"
          :class="['flex w-full items-center gap-2 text-left', collapsed('system') ? '' : 'mb-4']"
          @click="toggleSection('system')"
        >
          <h3 class="text-sm font-[650] text-ink">
            System
          </h3>
          <svg
            class="ml-auto h-4 w-4 shrink-0 text-ink-secondary transition-transform"
            :class="collapsed('system') ? '-rotate-90' : ''"
            xmlns="http://www.w3.org/2000/svg"
            fill="none"
            viewBox="0 0 24 24"
            stroke-width="2"
            stroke="currentColor"
            aria-hidden="true"
          >
            <path stroke-linecap="round" stroke-linejoin="round" d="m19.5 8.25-7.5 7.5-7.5-7.5" />
          </svg>
        </button>
        <div v-if="!collapsed('system')">
        <dl class="grid grid-cols-1">
          <div :class="DETAIL_ROW">
            <dt class="text-[13px] font-semibold text-ink-secondary">
              Status
            </dt>
            <dd
              class="mt-1 text-base capitalize text-ink"
              data-testid="status-value"
            >{{ doc.status }}</dd>
          </div>
          <div :class="DETAIL_ROW">
            <dt class="text-[13px] font-semibold text-ink-secondary">
              OCR confidence
            </dt>
            <!-- Null confidence has two provenances: a born-digital upload
                 (Library found a text layer and skipped OCR), or a Paperless
                 import (Library reused Paperless's own OCR text — so a scanned
                 letter is "imported", not "born-digital"). -->
            <dd
              v-if="doc.ocr_confidence === null && doc.source === 'import'"
              class="mt-1 text-base text-ink-secondary"
              data-testid="ocr-confidence"
            >
              Imported (Paperless)
              <span class="block text-xs text-ink-secondary">
                text layer reused from Paperless — no OCR re-run
              </span>
            </dd>
            <dd
              v-else-if="doc.ocr_confidence === null"
              class="mt-1 text-base text-ink-secondary"
              data-testid="ocr-confidence"
            >
              Not applicable
              <span class="block text-xs text-ink-secondary">
                born-digital text — no OCR run
              </span>
            </dd>
            <dd
              v-else
              class="mt-1 text-base text-ink"
              data-testid="ocr-confidence"
            >
              {{ Math.round(doc.ocr_confidence) }}%
            </dd>
          </div>
          <div :class="DETAIL_ROW">
            <dt class="text-[13px] font-semibold text-ink-secondary">
              Source
            </dt>
            <dd class="mt-1 text-base text-ink">
              {{ sourceLabel(doc.source) }}
            </dd>
          </div>
        </dl>

        <AppDetails
          v-if="doc.extraction"
          id="document-extraction-details"
          summary="Extraction details"
          data-testid="extraction-details"
          class="mt-4"
        >
          <dl class="space-y-2">
            <div class="flex justify-between gap-4">
              <dt class="text-[13px] font-semibold text-ink-secondary">Model</dt>
              <dd class="text-sm text-ink">
                {{ doc.extraction.model ?? EMPTY }}
              </dd>
            </div>
            <div class="flex justify-between gap-4">
              <dt class="text-[13px] font-semibold text-ink-secondary">Confidence</dt>
              <dd class="text-sm text-ink">
                {{ doc.extraction.confidence ?? EMPTY }}
              </dd>
            </div>
            <div v-if="latestExtractionEvent" class="flex justify-between gap-4">
              <dt class="text-[13px] font-semibold text-ink-secondary">When</dt>
              <dd class="text-sm text-ink">
                {{ formatDateTime(latestExtractionEvent.created_at) }}
              </dd>
            </div>
          </dl>
        </AppDetails>
        </div>
      </section>
    </div>
  </div>
</template>
