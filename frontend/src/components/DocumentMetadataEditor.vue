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
import {
  AppBadge,
  AppDateInput,
  AppDetails,
  AppInput,
  AppMultiSelect,
  AppSelect,
  AppTextarea,
} from '@/components/app'
import type { SelectItem } from '@/components/app'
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
  }>(),
  // `panel` must be the DEFAULT, not merely the documented intent: the detail
  // view mounts the panel without naming a variant, so a bare optional prop
  // would leave it `undefined` and every `variant === 'panel'` gate — the
  // facet editor, the System block, the card chrome — would silently render
  // nothing.
  { variant: 'panel', facets: () => [], facetLabels: () => ({}), fields: () => [], excludeFields: () => [] },
)

const emit = defineEmits<{
  /** The server's fresh DocumentDetail after a per-field PATCH (parent binds `v-model:doc`). */
  (e: 'update:doc', doc: DocumentDetail): void
  /** The resulting label map after the embedded facet editor saves. Forwarded
   * rather than handled here: the parent owns the label state, because it also
   * feeds it from its own route-level fetch. */
  (e: 'facets-saved', labels: Record<string, string>): void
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
    // Keep the current list; the new recipient still shows via recipientItems.
  }
}

/** Reload the kind dropdown options (called after an inline add so a freshly
 * created kind appears in the list). Best-effort. */
async function loadKinds(): Promise<void> {
  try {
    kinds.value = await listKinds()
  } catch {
    // Keep the current list; the new kind still shows via kindItems.
  }
}

/** Sentinel select value that reveals the inline "add a new kind" input. Kind is
 * a controlled list (a dropdown over the seeded set), but new kinds can be added
 * inline — picking this option swaps the select for a text input + confirm. */
const KIND_ADD = '__add_kind__'

const kindItems = computed<SelectItem[]>(() => {
  const items: SelectItem[] = [
    { value: '', text: 'Not set' },
    ...kinds.value.map((kind) => ({ value: kind.slug, text: kind.name })),
  ]
  const current = props.doc.kind
  if (current && !kinds.value.some((kind) => kind.slug === current.slug)) {
    items.push({ value: current.slug, text: current.name })
  }
  items.push({ value: KIND_ADD, text: 'Add kind…' })
  return items
})

const languageItems: SelectItem[] = DOCUMENT_LANGUAGES.map((language) => ({
  value: language.value,
  text: language.text,
}))

/** Sentinel select value that reveals the inline "add a new recipient" input.
 * Recipient is a controlled list (a dropdown), but new names can be added
 * inline — picking this option swaps the select for a text input + confirm. */
const RECIPIENT_ADD = '__add_recipient__'

/** Recipient dropdown options: "Not set", every known recipient (by name, the
 * value the PATCH upserts), the current value if it isn't in the list yet, and
 * the inline "Add recipient…" affordance. Mirrors {@link kindItems}. */
const recipientItems = computed<SelectItem[]>(() => {
  const items: SelectItem[] = [
    { value: '', text: 'Not set' },
    ...recipients.value.map((recipient) => ({ value: recipient.name, text: recipient.name })),
  ]
  const current = props.doc.recipient
  if (current && !recipients.value.some((recipient) => recipient.name === current.name)) {
    items.push({ value: current.name, text: current.name })
  }
  items.push({ value: RECIPIENT_ADD, text: 'Add recipient…' })
  return items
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
    display: (d) =>
      d.amount_total === null ? null : [d.amount_total, d.currency].filter(Boolean).join(' '),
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

/** Focus the open editor's first control (an input, select or textarea). */
function focusEditor(): void {
  rootEl.value
    ?.querySelector<HTMLElement>('[data-editing] input, [data-editing] select, [data-editing] textarea')
    ?.focus()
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
  activeField.value = field
  await nextTick()
  focusEditor()
}

/** Close the open editor, optionally returning focus to its value. */
function closeEditor(refocus: boolean): void {
  const field = activeField.value
  activeField.value = null
  resetAddFlows()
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

/** Focus leaving the row leaves the field. Focus moving WITHIN the row (kind's
 * and recipient's "Add…" input and buttons, the chip × buttons, the date's
 * day/month/year) does not. A null `relatedTarget` (a click on something that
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
    editor: 'mt-2 min-w-0',
    after: '@md:col-start-2',
  },
  // Values in `type-body` (14px). An open editor spans both columns: a date's
  // day/month/year, or the amount beside its currency, needs more room than
  // the value column has.
  hero: {
    row: HERO_ROW,
    value: 'min-w-0 break-words text-sm text-ink',
    editor: 'col-span-2 mt-1 min-w-0',
    after: 'col-start-2',
  },
  // The summary under the title, in `type-lead` and `ink-secondary` (design
  // system: Card, "A document's Summary card holds its summary in type-lead").
  summary: {
    row: '',
    value: 'min-w-0 break-words type-lead text-ink-secondary',
    editor: 'min-w-0',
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
/** Draft currency for the amount field (its own input). */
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

/** Close kind's and recipient's inline "Add…" flows. */
function resetAddFlows(): void {
  recipientAdding.value = false
  recipientNewName.value = ''
  kindAdding.value = false
  kindNewName.value = ''
}

// Another document (prev/next and the review queue reuse the page, so only the
// prop changes): close the editor, forget the old document's errors and
// "Saved" flashes, and stop waiting on its saves (`saveField` discards their
// results). A refresh of the SAME document changes nothing here.
watch(
  () => props.doc.id,
  () => {
    activeField.value = null
    resetAddFlows()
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
    case 'document_date': return (dateDrafts.document_date ?? null) !== (d.document_date ?? null)
    case 'due_date': return (dateDrafts.due_date ?? null) !== (d.due_date ?? null)
    case 'expiry_date': return (dateDrafts.expiry_date ?? null) !== (d.expiry_date ?? null)
    case 'amount': {
      const amount = drafts.amount.trim().replace(',', '.') || null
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
      return { document_date: dateDrafts.document_date }
    case 'due_date':
      return { due_date: dateDrafts.due_date }
    case 'expiry_date':
      return { expiry_date: dateDrafts.expiry_date }
    case 'amount': {
      const amount = drafts.amount.trim().replace(',', '.')
      const currency = currencyDraft.value.trim()
      if (!amount) return { amount_total: null, currency: null }
      if (!/^\d+(\.\d+)?$/.test(amount)) {
        fieldError.amount = 'Enter the amount as a number, like 123.45'
        return null
      }
      if (currency && !/^[A-Za-z]{3}$/.test(currency)) {
        fieldError.amount = 'Enter a 3-letter currency code, like EUR'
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

/** Save a date field once, when focus leaves the whole day/month/year group —
 * not on each sub-field's `change`, which would persist intermediate dates. */
function onDateFocusOut(field: EditableField, event: FocusEvent): void {
  const group = event.currentTarget as HTMLElement | null
  const next = event.relatedTarget as Node | null
  // Focus moved between the day/month/year inputs — still inside the group.
  if (group && next && group.contains(next)) return
  void saveField(field)
}

// --- Recipient inline add -----------------------------------------------------
//
// Recipient is a controlled list shown as a dropdown, but a brand-new recipient
// can be created without leaving the page: picking "Add recipient…" reveals an
// inline text input + confirm (no blocking window.prompt). Confirming sets the
// draft to the typed name and runs the normal per-field autosave, which PATCHes
// `{ recipient: <name> }` — the backend upserts case-insensitively by name.

const recipientAdding = ref(false)
const recipientNewName = ref('')

/** Select-change handler for the recipient dropdown. The "Add recipient…"
 * sentinel reveals the inline input (and reverts the select to the current
 * value); any real option autosaves as usual. */
function onRecipientChange(): void {
  if (drafts.recipient === RECIPIENT_ADD) {
    drafts.recipient = props.doc.recipient?.name ?? ''
    recipientNewName.value = ''
    recipientAdding.value = true
    void nextTick(focusEditor)
    return
  }
  recipientAdding.value = false
  void leaveField('recipient', true)
}

/** Confirm an inline-added recipient: set the draft to the typed name, autosave
 * (the backend upserts), then refresh the dropdown so it lists the new name. */
async function confirmAddRecipient(): Promise<void> {
  const name = recipientNewName.value.trim()
  if (!name) return
  drafts.recipient = name
  recipientAdding.value = false
  recipientNewName.value = ''
  await saveField('recipient')
  if (activeField.value === 'recipient' && !fieldError.recipient) closeEditor(true)
  await loadRecipients()
  // Refresh the shared taxonomy cache so the list view's filter bar lists the
  // newly created recipient without a full page reload.
  await refreshTaxonomyOptions()
}

function cancelAddRecipient(): void {
  recipientAdding.value = false
  recipientNewName.value = ''
  void nextTick(focusEditor)
}

// Kind is a controlled list shown as a dropdown, but a brand-new kind can be
// created without leaving the page: picking "Add kind…" reveals an inline text
// input + confirm. Confirming POSTs /api/kinds (which slugifies, sentence-cases,
// dedupes, and rejects near-duplicates), then selects the returned slug and runs
// the normal per-field autosave (PATCH `{ kind_slug }`).

const kindAdding = ref(false)
const kindNewName = ref('')

/** Select-change handler for the kind dropdown. The "Add kind…" sentinel reveals
 * the inline input (and reverts the select to the current value); any real
 * option autosaves as usual. */
function onKindChange(): void {
  if (drafts.kind === KIND_ADD) {
    drafts.kind = props.doc.kind?.slug ?? ''
    kindNewName.value = ''
    fieldError.kind = null
    kindAdding.value = true
    void nextTick(focusEditor)
    return
  }
  kindAdding.value = false
  void leaveField('kind', true)
}

/** Confirm an inline-added kind: create it on the backend, add it to the local
 * options, select its slug, then autosave. A near-duplicate (409) or other error
 * keeps the input open with the surfaced message. */
async function confirmAddKind(): Promise<void> {
  const name = kindNewName.value.trim()
  if (!name) return
  fieldError.kind = null
  let created
  try {
    created = await createKind(name)
  } catch (err) {
    fieldError.kind =
      err instanceof ApiError ? err.detail : 'Could not add the kind — try again later'
    return
  }
  // Surface the new (or deduped existing) kind in the dropdown immediately, then
  // select it and run the normal autosave.
  if (!kinds.value.some((kind) => kind.slug === created.slug)) {
    kinds.value = [...kinds.value, { ...created, document_count: 0 }]
  }
  drafts.kind = created.slug
  kindAdding.value = false
  kindNewName.value = ''
  await saveField('kind')
  if (activeField.value === 'kind' && !fieldError.kind) closeEditor(true)
  await loadKinds()
  // Refresh the shared taxonomy cache so the list view's filter bar lists the
  // newly created kind without a full page reload.
  await refreshTaxonomyOptions()
}

function cancelAddKind(): void {
  kindAdding.value = false
  kindNewName.value = ''
  fieldError.kind = null
  void nextTick(focusEditor)
}

// --- Validation findings ------------------------------------------------------

/**
 * Map from storage field name to UI field name so findings can be shown beside
 * the right row. The backend uses `kind_id` and `sender_id`; the UI groups them
 * as `kind` and `sender`.
 */
const STORAGE_TO_UI_FIELD: Record<string, string> = {
  amount_total: 'amount',
  currency: 'amount',
  document_date: 'document_date',
  due_date: 'due_date',
  expiry_date: 'expiry_date',
  summary: 'summary',
  kind_id: 'kind',
  sender_id: 'sender',
  recipient_id: 'recipient',
}

/** Findings indexed by UI field name. */
const findingsByField = computed<Record<string, ValidationFinding[]>>(() => {
  const findings = props.doc.validation?.findings
  if (!findings?.length) return {}
  const result: Record<string, ValidationFinding[]> = {}
  for (const finding of findings) {
    if (finding.field === null || !(finding.field in STORAGE_TO_UI_FIELD)) continue
    const uiField = STORAGE_TO_UI_FIELD[finding.field] ?? finding.field
    ;(result[uiField] ??= []).push(finding)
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
            :class="surface.row"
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
            </dt>
            <!-- The open editor: the field's own control, autosaving on its
                 commit. Each editor owns its trigger: native `change` (blur for
                 text, selection for selects); Enter in a one-line input; a
                 fieldset-level `focusout` for the three-part dates, so a date
                 saves once when focus leaves the group rather than on every
                 sub-field commit. `data-editing` is how `focusEditor` finds
                 the control to focus when it opens. -->
            <dd v-if="activeField === field" :class="surface.editor" data-editing>
              <AppTextarea
                v-if="field === 'summary'"
                id="edit-summary"
                v-model="drafts.summary"
                label="Summary"
                hide-label
                :rows="4"
                :error-message="fieldError.summary ?? undefined"
                @change="saveField('summary')"
              />
              <template v-else-if="field === 'kind'">
                <!-- Kind is a controlled list (dropdown). "Add kind…"
                     reveals an inline input + confirm instead of a
                     blocking prompt; confirming POSTs /api/kinds (which
                     dedupes and rejects near-duplicates), then selects and
                     autosaves the new slug. -->
                <AppSelect
                  v-if="!kindAdding"
                  id="edit-kind"
                  v-model="drafts.kind"
                  label="Kind"
                  hide-label
                  :items="kindItems"
                  :error-message="fieldError.kind ?? undefined"
                  @change="onKindChange"
                />
                <div v-else>
                  <AppInput
                    id="kind-add-input"
                    v-model="kindNewName"
                    label="New kind"
                    hint="Type a kind name, then confirm to add it"
                    :error-message="fieldError.kind ?? undefined"
                    @keyup.enter="confirmAddKind"
                  />
                  <div class="mt-2 flex gap-2">
                    <button
                      type="button"
                      class="btn-sm border-control-border bg-panel text-ink hover:bg-tile"
                      data-testid="kind-add-confirm"
                      @click="confirmAddKind"
                    >
                      Add kind
                    </button>
                    <button
                      type="button"
                      class="btn-sm border-control-border bg-panel text-ink hover:bg-tile"
                      data-testid="kind-add-cancel"
                      @click="cancelAddKind"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              </template>
              <template v-else-if="field === 'sender'">
                <AppInput
                  id="edit-sender"
                  v-model="drafts.sender"
                  label="Sender"
                  hide-label
                  hint="Start typing to see known senders"
                  list="sender-options"
                  :error-message="fieldError.sender ?? undefined"
                  @change="saveField('sender')"
                  @keyup.enter="leaveField('sender', true)"
                />
                <datalist id="sender-options">
                  <option v-for="sender in senders" :key="sender.id" :value="sender.name" />
                </datalist>
              </template>
              <template v-else-if="field === 'recipient'">
                <!-- Recipient is a controlled list (dropdown). "Add
                     recipient…" reveals an inline input + confirm instead
                     of a blocking prompt; confirming autosaves the name,
                     which the backend upserts. -->
                <AppSelect
                  v-if="!recipientAdding"
                  id="edit-recipient"
                  v-model="drafts.recipient"
                  label="Recipient"
                  hide-label
                  :items="recipientItems"
                  :error-message="fieldError.recipient ?? undefined"
                  @change="onRecipientChange"
                />
                <div v-else>
                  <AppInput
                    id="recipient-add-input"
                    v-model="recipientNewName"
                    label="New recipient"
                    hint="Type a name, then confirm to add it"
                    :error-message="fieldError.recipient ?? undefined"
                    @keyup.enter="confirmAddRecipient"
                  />
                  <div class="mt-2 flex gap-2">
                    <button
                      type="button"
                      class="btn-sm border-control-border bg-panel text-ink hover:bg-tile"
                      data-testid="recipient-add-confirm"
                      @click="confirmAddRecipient"
                    >
                      Add recipient
                    </button>
                    <button
                      type="button"
                      class="btn-sm border-control-border bg-panel text-ink hover:bg-tile"
                      data-testid="recipient-add-cancel"
                      @click="cancelAddRecipient"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              </template>
              <AppSelect
                v-else-if="field === 'language'"
                id="edit-language"
                v-model="drafts.language"
                label="Language"
                hide-label
                :items="languageItems"
                :error-message="fieldError.language ?? undefined"
                @change="leaveField('language', true)"
              />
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
              <div
                v-else-if="field === 'amount'"
                class="flex flex-wrap gap-3"
                @change="saveField('amount')"
              >
                <AppInput
                  id="edit-amount"
                  v-model="drafts.amount"
                  label="Amount"
                  hide-label
                  inputmode="decimal"
                  width-class="w-40"
                  :error-message="fieldError.amount ?? undefined"
                  @keyup.enter="leaveField('amount', true)"
                />
                <AppInput
                  id="edit-currency"
                  v-model="currencyDraft"
                  label="Currency"
                  hide-label
                  placeholder="EUR"
                  width-class="w-24"
                  @keyup.enter="leaveField('amount', true)"
                />
              </div>
              <AppDateInput
                v-else-if="field === 'document_date'"
                id="edit-document-date"
                v-model="dateDrafts.document_date"
                :legend="rowByField[field].label"
                hide-legend
                :error-message="fieldError.document_date ?? undefined"
                @focusout="onDateFocusOut('document_date', $event)"
                @keyup.enter="leaveField('document_date', true)"
              />
              <AppDateInput
                v-else-if="field === 'due_date'"
                id="edit-due-date"
                v-model="dateDrafts.due_date"
                :legend="rowByField[field].label"
                hide-legend
                :error-message="fieldError.due_date ?? undefined"
                @focusout="onDateFocusOut('due_date', $event)"
                @keyup.enter="leaveField('due_date', true)"
              />
              <AppDateInput
                v-else-if="field === 'expiry_date'"
                id="edit-expiry-date"
                v-model="dateDrafts.expiry_date"
                :legend="rowByField[field].label"
                hide-legend
                :error-message="fieldError.expiry_date ?? undefined"
                @focusout="onDateFocusOut('expiry_date', $event)"
                @keyup.enter="leaveField('expiry_date', true)"
              />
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
              :class="surface.value"
              data-testid="row-value"
            >
              <button
                type="button"
                class="-mx-1.5 inline-block max-w-[calc(100%+0.75rem)] cursor-text rounded-sm px-1.5 text-left break-words transition-colors hover:bg-tile"
                :data-testid="`edit-field-${field}`"
                :aria-label="valueButtonLabel(field)"
                @click="openField(field)"
              >
                <template v-if="hasValue(field)">{{ rowByField[field].display(doc) }}</template>
                <span v-else class="text-ink-secondary">Not set</span>
              </button>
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
