<script setup lang="ts">
/**
 * Document detail page (route `/documents/:id`).
 *
 * Two-column on desktop (metadata left, preview right), stacked on
 * mobile/iPad-portrait. Everything edits in place, as in a Linear issue: the
 * title is the heading's own field (`InlineTitle`), and each metadata value is
 * a button that opens that field's editor (`DocumentMetadataEditor`). Each save
 * PATCHes only that field and replaces local state with the server response —
 * no optimistic updates. The one page-wide control, Arrange, only rearranges.
 *
 * PDF preview uses DocumentPdfPreview (pdf.js canvas renderer) for
 * consistent cross-browser rendering on every viewport.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type ComponentPublicInstance } from 'vue'
import { createReusableTemplate } from '@vueuse/core'
import Sortable from 'sortablejs'
import { useRoute, useRouter } from 'vue-router'
import {
  AppBackLink,
  AppBanner,
  AppButton,
  AppErrorSummary,
  ConfirmDialog,
} from '@/components/app'
import type { ErrorSummaryItem } from '@/components/app'
import {
  fetchDocumentMarkdown,
  getDocument,
  originalUrl,
  permanentlyDeleteDocument,
  requestExtraction,
  restoreDocument,
  searchablePdfUrl,
  thumbnailUrl,
  reopenReview,
  resolveFinding,
  updateDocument,
  verifyDocument,
  type DocumentDetail,
  type DocumentMarkdownResponse,
} from '@/api/documents'
import { fetchDocumentLabels, fetchFacets, type FacetRef } from '@/api/facets'
import { ApiError } from '@/api/client'
import { useJobsStore } from '@/stores/jobs'
import { useAuthStore } from '@/stores/auth'
import { useFlashStore } from '@/stores/flash'
import { useReviewQueueStore } from '@/stores/reviewQueue'
import { resolveReviewReasons, uiFieldOf, type ReviewReason } from '@/utils/validationReason'
import { formatDate, markdownPageHtml } from '@/utils/documentFormat'
import DocumentPdfPreview from '@/components/DocumentPdfPreview.vue'
import DownloadLink from '@/components/DownloadLink.vue'
import DocumentHistoryTimeline from '@/components/DocumentHistoryTimeline.vue'
import NoteEditorPanel from '@/components/NoteEditorPanel.vue'
import DocumentMetadataEditor from '@/components/DocumentMetadataEditor.vue'
import InlineTitle from '@/components/InlineTitle.vue'
import DocumentStampLine from '@/components/DocumentStampLine.vue'
import DocumentActionsCard from '@/components/DocumentActionsCard.vue'
import PaymentGroup from '@/components/payments/PaymentGroup.vue'
import DocumentComments from '@/components/DocumentComments.vue'
import ActionDock from '@/components/ActionDock.vue'
import {
  useDocumentLayout,
  HERO_FIELD_LABELS,
  METADATA_CARD_ID,
} from '@/composables/useDocumentLayout'
import { useMetadataEditMode } from '@/composables/useMetadataEditMode'
import { useDocumentNeighbors } from '@/composables/useDocumentNeighbors'
import { parseDocumentQuery, hasActiveFilters } from '@/utils/documentQuery'

const props = withDefaults(
  defineProps<{
    /** Delay between re-extraction status polls; tests pass 0. */
    pollIntervalMs?: number
    /** Stop polling for re-extraction results after this long. */
    extractTimeoutMs?: number
  }>(),
  { pollIntervalMs: 2000, extractTimeoutMs: 60_000 },
)

const route = useRoute()
const router = useRouter()
const reviewQueue = useReviewQueueStore()

// --- Document loading --------------------------------------------------------

const doc = ref<DocumentDetail | null>(null)
const notFound = ref(false)
const loadError = ref(false)

let unmounted = false
onBeforeUnmount(() => {
  unmounted = true
})

// --- Facets (controlled vocabulary label editor, docs/facets.md) ------------
//
// The vocabulary itself (facet keys + their value sets) doesn't vary per
// document, so it's fetched once on mount, mirroring how DocumentFilterBar
// loads it (best-effort: FacetEditor just renders no facets if this fails).
// This document's current labels are per-document, so they're (re)loaded
// alongside the detail fetch in the route watcher below.

const facets = ref<FacetRef[]>([])
const facetLabels = ref<Record<string, string>>({})

onMounted(async () => {
  try {
    facets.value = await fetchFacets()
  } catch {
    // Best-effort: FacetEditor renders no facets when this fails.
  }
})

async function loadFacetLabels(id: number): Promise<void> {
  try {
    facetLabels.value = await fetchDocumentLabels(id)
  } catch {
    // Best-effort: FacetEditor falls back to an empty label map.
    facetLabels.value = {}
  }
}

// --- Trash banner (soft-deleted documents) -----------------------------------
//
// Reached from Recently Deleted, which links each title here; the fetch below
// opts into `includeDeleted`, so a soft-deleted document loads read-only with
// `deleted_at` set instead of 404ing (the bug this view used to hit). The
// banner offers the two exits: restore, or permanent (confirmed) deletion.

const flash = useFlashStore()
const isDeleted = computed(() => Boolean(doc.value?.deleted_at))

// Previous/next document buttons (in the top row, beside the back link and
// Arrange). Computed
// from the current route id against the user's remembered list order — see
// useDocumentNeighbors. Derives straight from the URL so it survives deep-links.
const currentDocId = computed<number | null>(() => {
  const n = Number(route.params.id)
  return Number.isInteger(n) && n > 0 ? n : null
})
/**
 * The list filter this document was opened from, carried on the detail route so
 * Previous/Next can walk the set the user was actually looking at (#140).
 *
 * `parseDocumentQuery` is the SAME parser the dashboard uses, so the two cannot
 * disagree about what a query string means. Absent params parse to empty
 * filters, which `hasActiveFilters` reads as "no filter" — so a cold deep-link
 * or a shared URL falls back to the whole-archive scan with no special case.
 *
 * `queue` and the router's own params are simply not filter keys, so they are
 * ignored by the parser rather than needing to be stripped.
 */
const neighbourFilters = computed(() => parseDocumentQuery(route.query))
const filterIsActive = computed(() => hasActiveFilters(neighbourFilters.value))

const {
  prevId: prevDocId,
  nextId: nextDocId,
  position: neighbourPosition,
  total: neighbourTotal,
  inSet: currentIsInFilterSet,
} = useDocumentNeighbors(currentDocId, neighbourFilters)

/** Carry the filter forward, so stepping through the set keeps following it. */
const neighbourQuery = computed(() => (filterIsActive.value ? { ...route.query } : {}))

/**
 * What to say about the filtered set, or `null` to say nothing.
 *
 * Two states are worth distinguishing, and conflating them would make the
 * failure silent — which is the thing #140 explicitly asks to avoid:
 *  - a stated position ("2 of 3"), so it is visible that navigation is scoped
 *    rather than global;
 *  - this document having dropped OUT of the set, which happens naturally when
 *    you relabel it from this very page. Navigation still walks the set, but
 *    saying "2 of 3" would be a lie, so it says the set changed instead.
 */
const neighbourScopeLabel = computed<string | null>(() => {
  if (!filterIsActive.value) return null
  if (currentIsInFilterSet.value === false) return 'No longer matches this filter'
  if (neighbourPosition.value !== null && neighbourTotal.value !== null) {
    return `${neighbourPosition.value} of ${neighbourTotal.value}`
  }
  return 'In your filtered results'
})
/** The design system's icon button: a 34px outline square, named by its
 * `aria-label` (design system: Button, Icon). */
const ICON_BUTTON =
  'inline-flex h-[34px] w-[34px] shrink-0 items-center justify-center rounded-sm border border-control-border bg-panel text-ink transition-colors hover:bg-tile'
/** An icon drawn the system's way: a 24px grid, 2px round strokes in
 * `currentColor`, shown at 16px and hidden from screen readers. */
const ICON = {
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  'stroke-width': 2,
  'stroke-linecap': 'round',
  'stroke-linejoin': 'round',
  'aria-hidden': 'true',
  class: 'h-4 w-4 shrink-0',
} as const

const restoringFromTrash = ref(false)
const pendingPurge = ref(false)
const purging = ref(false)

async function restoreFromTrash(): Promise<void> {
  if (!doc.value || restoringFromTrash.value) return
  restoringFromTrash.value = true
  try {
    // Returns the now-live detail (deleted_at cleared), so the banner vanishes.
    doc.value = await restoreDocument(doc.value.id)
  } catch {
    loadError.value = true
  } finally {
    restoringFromTrash.value = false
  }
}

async function confirmPurge(): Promise<void> {
  if (!doc.value || purging.value) return
  purging.value = true
  const title = doc.value.title ?? 'Document'
  try {
    await permanentlyDeleteDocument(doc.value.id)
    flash.set(`${title} permanently deleted`)
    pendingPurge.value = false
    void router.push({ name: 'documents-deleted' })
  } catch {
    pendingPurge.value = false
    loadError.value = true
  } finally {
    purging.value = false
  }
}

// --- Hero header (option E of the 2026-12-11 mockup) ---------------------------
//
// One card, two columns: on the left the title, the summary, Ask and the stamp
// line (when it was added and last edited); on the right the property list.
// Below a 640px container the list drops under the left column.
//
// The property list is customisable: Arrange lets the user show/hide and
// drag-reorder its fields. Order + visibility persist per-machine via
// `useDocumentLayout`; arranging itself is ephemeral (resets on reload).

const {
  heroFields,
  cardColumns,
  setHeroFieldVisible,
  moveHeroField,
  moveCard,
  resetLayout,
} = useDocumentLayout()

// ARRANGE: the page's one mode, and it only rearranges — the hero field
// chooser, the card drag handles and Reset layout. Fields no longer need a
// mode: each edits in place (2026-12-11; until then this was "Edit mode",
// which also opened every field's editor at once). The flag is the
// `useMetadataEditMode` singleton; the view resets it on unmount and on
// in-queue navigation. Dragging is scoped to `[data-card-drag-handle]` /
// `[data-hero-drag-handle]`, so it never competes with a field being edited.
const {
  editMode: sharedArranging,
  toggle: toggleArranging,
  setEditMode: setArranging,
} = useMetadataEditMode()

// Which writes this page offers (#267). A viewer may read and download but not
// change anything, so the server answers 403 to every write; the page hides
// those controls instead of showing buttons that can only fail. Everything else
// is gated on `canWrite` (member and up); "Delete permanently" is a household
// admin's (`route_policy.py`). Each child component reads the same store, so
// a component mounted elsewhere (FacetEditor in the spending drill) is gated
// too. A viewer gets no Arrange and no field editors (D3 in the 2026-12-05
// plan kept layout editing a writer's).
const auth = useAuthStore()
const canWrite = computed(() => auth.canWrite)
const isHouseholdAdmin = computed(() => auth.isHouseholdAdmin)
// Arranging: the shared flag, and only for someone who may write. Gating here
// as well as hiding the toggle keeps the layout controls (hero field chooser,
// drag handles, Reset layout) shut for a viewer even if the flag is left on.
const arranging = computed(() => sharedArranging.value && canWrite.value)
// A role can drop while the page is open (switching household reloads the
// user). Stop arranging then, so a viewer is never left with the controls.
watch(canWrite, (can) => {
  if (!can) setArranging(false)
})

// --- The title, edited in place ------------------------------------------------
//
// The heading's `InlineTitle` emits `save` with a trimmed, changed title; this
// sends the same per-field PATCH the metadata editor sends for every other
// field (`updateDocument`, one field) and replaces the page's `doc` with the
// answer, exactly as that editor's `v-model:doc` does.

const titleSaving = ref(false)
const titleError = ref<string | null>(null)
/** A title left while the last one was still saving: saved once that save
 * settles, so a slow connection cannot swallow the second edit. */
let queuedTitle: string | null = null

async function saveTitle(title: string): Promise<void> {
  const current = doc.value
  if (!current) return
  if (titleSaving.value) {
    queuedTitle = title
    return
  }
  const id = current.id
  titleError.value = null
  titleSaving.value = true
  try {
    const updated = await updateDocument(id, { title })
    // The page moved to another document (or away) meanwhile: drop the answer,
    // or the old document would come back onto the page.
    if (!unmounted && doc.value?.id === id) doc.value = updated
  } catch (error: unknown) {
    if (unmounted || doc.value?.id !== id) return
    titleError.value =
      error instanceof ApiError && error.status !== 0
        ? `Couldn't save the title: ${error.detail}`
        : error instanceof ApiError
          ? "Couldn't save the title: the server could not be reached. Check your connection and try again."
          : "Couldn't save the title: something in the page went wrong. Reload the page and try again."
  } finally {
    titleSaving.value = false
    const next = queuedTitle
    queuedTitle = null
    if (next !== null && !unmounted && doc.value?.id === id && next !== doc.value.title) void saveTitle(next)
  }
}

// The hero's display values used to be resolved here, duplicating the row
// definitions in DocumentMetadataEditor. The hero now embeds that component
// (variant="hero"), so it resolves and formats its own values — one definition
// of what "Amount" or "Date on document" reads as, not two that could drift.

/** Human label for a hero field key. */
function heroLabel(key: string): string {
  return HERO_FIELD_LABELS[key] ?? key
}

// --- The de-duplication rule -------------------------------------------------
//
// A field renders in exactly ONE surface. The hero owns `summary` (and `title`,
// as the page's <h1>) plus whatever the field picker currently makes visible;
// the metadata panel below renders everything else.
//
// The split is computed from the picker's `visible` flag and NOT from
// `readHeroFields`. That is deliberate and it is the subtle part: an
// is-it-populated predicate would be reactive on the DOCUMENT, so a field would
// jump from the panel into the hero the instant a save gave it a value —
// unmounting the very input the user was typing in, losing focus and possibly a
// keystroke that had not yet fired its `change`. Visibility only changes when
// the user toggles a checkbox, so the surfaces stay put while editing.

/** Every picker key the hero's embedded editor can draw — which is all of
 * them. The panel omits exactly these, so the two surfaces partition the
 * field set rather than overlapping. */
const HERO_EDITABLE_KEYS = [
  'kind',
  'sender',
  'recipient',
  'document_date',
  'amount',
  'language',
  'due_date',
  'expiry_date',
  // Not `created_at` / `updated_at`: since 2026-12-11 (D4) they are the stamp
  // line under the summary (`DocumentStampLine`), not property rows.
] as const

type HeroEditableKey = (typeof HERO_EDITABLE_KEYS)[number]

function isHeroEditableKey(key: string): key is HeroEditableKey {
  return (HERO_EDITABLE_KEYS as readonly string[]).includes(key)
}

/** The editable fields the hero is showing, in the user's saved order. */
const heroOwnedFields = computed<HeroEditableKey[]>(() =>
  heroFields.value.filter((f) => f.visible).map((f) => f.key).filter(isHeroEditableKey),
)

// The hero draws its fields with two instances of the metadata editor: the
// summary under the title (`variant="summary"`), and the visible picker fields
// as the property list (`variant="hero"`). Never `title`: the page's <h1> is
// the title, and its own editor (`InlineTitle`), so there is exactly one
// `#edit-title` on the page — the strict-mode Playwright locator several e2e
// specs use depends on that. The metadata editor has no title row at all.
// Keeping it out of the picker also avoids `reconcileHeroFields` appending a
// newly-added key LAST for every existing user (a picker `title` would land
// after `expiry_date`).

/** Everything the hero is showing, so the panel can omit it. `summary` is
 * always hero-owned. */
const panelExcludedFields = computed(() => ['summary' as const, ...heroOwnedFields.value])

/** Pre-filled text for the "Ask about this document" button. It just names the
 * current document so the existing Ask RAG retrieval surfaces it — there is no
 * backend change. Kind/sender/date are folded into a parenthetical, and any
 * missing part is omitted gracefully (no empty `()`). */
const askPrompt = computed<string>(() => {
  const d = doc.value
  if (!d) return ''
  const title = d.title?.trim() || d.original_filename?.trim() || ''
  // kind + sender read as one phrase ("Invoice from Eneco"); the date is a
  // separate comma-delimited part ("…, 15 May 2026").
  const descriptor: string[] = []
  if (d.kind?.name) descriptor.push(d.kind.name)
  if (d.sender?.name) descriptor.push(`from ${d.sender.name}`)
  const parenParts = [descriptor.join(' '), formatDate(d.document_date)].filter(
    (part): part is string => Boolean(part),
  )
  const parenthetical = parenParts.length ? ` (${parenParts.join(', ')})` : ''
  return title
    ? `Tell me about the document "${title}"${parenthetical}: `
    : `Tell me about this document${parenthetical}: `
})

/**
 * Where the "Ask about this document" action points: the Ask view,
 * pre-filled with `askPrompt`. Shared so both the hero button and
 * `ActionDock` (which appears once the hero has scrolled off screen, see
 * below) render as anchors pointing at the exact same URL rather than each
 * duplicating the resolve logic. Both render a real `<a href target
 * rel="noopener">` (via `AppButton`), so native new-tab affordances —
 * middle-click, cmd/ctrl-click, right-click "open in new tab" — keep
 * working, unlike a `window.open` call from a click handler.
 */
const askHref = computed(() => router.resolve({ name: 'ask', query: { q: askPrompt.value } }).href)

// --- ActionDock (Ask) -----------------------------------------------------------
//
// The hero's primary action, Ask, stays reachable once the hero itself has
// scrolled out of view: an
// IntersectionObserver on #document-hero flips `heroVisible`, which mounts
// `ActionDock`. `v-if` (not `v-show`) keeps it fully out of the DOM while the
// hero is visible, so it never interferes with mobile e2e specs that assert
// on visibility lower on the page.
//
// `ActionDock` is `position: sticky`, which only pins in a direction that has
// scrollable content beyond it. So a top-anchored dock must be mounted *early*
// in the flow (content below to pin `top-16` against) and a bottom-anchored
// one *late* (content above to pin `bottom-0` against) — hence the two mount
// slots below, selected by `dockAtTop`. A single slot can't serve both; a dock
// rendered only at the bottom leaves the three `top-*` positions stuck at the
// very bottom of the page (see the note in ActionDock.vue).
const dockAtTop = computed(() => auth.dockPosition.startsWith('top'))
const heroEl = ref<HTMLElement | null>(null)
const heroVisible = ref(true)
let heroObserver: IntersectionObserver | null = null

/** Function ref for `#document-hero`: (re)points the observer at the element
 * whenever it mounts (the hero only exists once `doc` has loaded, so this can
 * fire after `onMounted` as well as — in principle — before it). */
function setHeroEl(el: Element | ComponentPublicInstance | null): void {
  heroEl.value = (el as HTMLElement | null) ?? null
  if (!heroObserver) return
  heroObserver.disconnect()
  if (heroEl.value) heroObserver.observe(heroEl.value)
}

onMounted(() => {
  // jsdom under Node <22 and some older browsers lack IntersectionObserver;
  // degrade to "always visible" (ActionDock simply never appears) rather than
  // throwing.
  if (typeof IntersectionObserver === 'undefined') return
  heroObserver = new IntersectionObserver(([entry]) => {
    heroVisible.value = entry?.isIntersecting ?? true
  })
  if (heroEl.value) heroObserver.observe(heroEl.value)
})

// --- Page-level notifications -------------------------------------------------

/** The success / progress notification shown at the top of the page. */
const notice = ref<{ variant?: 'success'; text: string } | null>(null)
/** Failure of a page-level action (re-extraction / verify). */
const actionError = ref<string | null>(null)

const errorItems = computed<ErrorSummaryItem[]>(() => {
  const items: ErrorSummaryItem[] = []
  if (actionError.value) items.push({ text: actionError.value })
  return items
})

// --- Re-extraction ------------------------------------------------------------

const extracting = ref(false)

/**
 * Change marker for "extraction ran again": the provenance block plus the
 * number of extraction audit events (a skipped/failed run leaves the
 * provenance untouched but still appends an event).
 */
function extractionFingerprint(d: DocumentDetail): string {
  const eventCount = d.events.filter((event) => event.event.startsWith('extraction')).length
  return `${JSON.stringify(d.extraction)}|${eventCount}`
}

async function rerunExtraction(): Promise<void> {
  if (!doc.value || extracting.value) return
  const id = doc.value.id
  const before = extractionFingerprint(doc.value)
  actionError.value = null
  try {
    await requestExtraction(id)
  } catch {
    actionError.value = 'Could not queue the extraction — try again later'
    return
  }
  notice.value = { text: 'Extraction queued — this page will refresh when it finishes.' }
  extracting.value = true
  const deadline = Date.now() + props.extractTimeoutMs
  while (!unmounted && Date.now() <= deadline) {
    await sleep(props.pollIntervalMs)
    if (unmounted) return
    try {
      const fresh = await getDocument(id)
      if (extractionFingerprint(fresh) !== before) {
        doc.value = fresh
        notice.value = { variant: 'success', text: 'Extraction finished — metadata refreshed.' }
        break
      }
    } catch {
      // transient poll error: keep trying until the deadline
    }
  }
  extracting.value = false
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

// --- Live status (SSE) --------------------------------------------------------
//
// While this document is open and processing in the background, refetch it on
// each of its own pipeline events so the status badge (and any metadata the
// pipeline fills in) updates without a manual reload. Skip while a re-extraction
// poll is running — that loop already owns refreshes and a double-fetch would
// race it.
const jobsStore = useJobsStore()
watch(
  () => jobsStore.lastEvent,
  async (event) => {
    if (!event || extracting.value) return
    const current = doc.value
    if (!current || event.document_id !== current.id) return
    try {
      const fresh = await getDocument(current.id)
      if (!unmounted) doc.value = fresh
    } catch {
      // Transient — the next event or a reload recovers the latest state.
    }
  },
)

// --- Validation findings ------------------------------------------------------

// --- The review strip (mockup 261213-review-in-place) ------------------------
//
// Every reason this document needs review, in plain language, at the top of
// the page. Each reason opens its field; each has a Resolve (the value is
// right), and two or more get Resolve all. Only Resolve resolves: editing a
// flagged field never does (the owner's call, 2026-12-13). A reason stays on the strip
// once it leaves the open findings: "Resolved" when it was resolved, and "No
// longer flagged", in plain text, when it stopped firing without a Resolve (an
// edit changed the value, or an earlier run stored a finding validation no
// longer finds). When the last one is dealt with the
// document is verified and the strip becomes a green Verified line with Undo.
//
// The server drops a resolved finding from `validation.findings`, so the strip
// keeps its own list for the document on screen: it starts from the open
// findings and remembers the ones dealt with until another document opens.

/** The key a finding goes by on the strip: its rule and field together. */
function reasonKey(reason: { rule: string; field: string | null }): string {
  return `${reason.rule}:${reason.field ?? 'doc'}`
}

interface StripItem {
  key: string
  reason: ReviewReason
  /** How it was dealt with; null while it is still open. */
  done: 'Resolved' | 'No longer flagged' | null
}

const strip = ref<StripItem[]>([])
/** Keys resolved by a press of Resolve, so the strip says "Resolved" rather
 * than "Changed" when their findings leave `validation.findings`. */
const pressed = new Set<string>()
/** The document was verified from the strip this visit: show the Verified line. */
const verifiedHere = ref(false)
/** What is being resolved: a reason's key, `all`, or `field:<row>`. */
const resolving = ref<string | null>(null)

/** The open findings, as reasons; empty unless the document needs review. */
const openReasons = computed<ReviewReason[]>(() => {
  if (doc.value?.review_status !== 'needs_review') return []
  return resolveReviewReasons(doc.value.validation?.findings ?? [])
})

/** The reasons still open, as the strip lists them. Kept as `reviewReasons`
 * for the queue and the tests that read it. */
const reviewReasons = computed<ReviewReason[]>(() =>
  strip.value.filter((item) => item.done === null).map((item) => item.reason),
)

// Keep the strip in step with the document: another document starts it again;
// a new open finding joins it; one that left the open findings is marked done;
// one that came back (after Undo) is open again.
watch(
  [() => doc.value?.id, openReasons],
  ([id], [previousId]) => {
    if (id !== previousId) {
      pressed.clear()
      verifiedHere.value = false
      strip.value = openReasons.value.map((reason) => ({ key: reasonKey(reason), reason, done: null }))
      return
    }
    const open = new Map(openReasons.value.map((reason) => [reasonKey(reason), reason]))
    const next = strip.value.map((item) => {
      const reason = open.get(item.key)
      if (reason) return { ...item, reason, done: null }
      if (item.done) return item
      return { ...item, done: howItLeft(item) }
    })
    for (const [key, reason] of open) {
      if (!next.some((item) => item.key === key)) next.push({ key, reason, done: null })
    }
    strip.value = next
  },
  { immediate: true },
)

/** Why a reason left the open findings: a press of Resolve, or not. */
function howItLeft(item: StripItem): NonNullable<StripItem['done']> {
  return pressed.has(item.key) ? 'Resolved' : 'No longer flagged'
}

/** The strip shows while the document needs review; the Verified line once
 * the strip verified it. */
const showStrip = computed(
  () => doc.value?.review_status === 'needs_review' && strip.value.some((item) => item.done === null),
)
const showVerified = computed(() => verifiedHere.value && doc.value?.review_status === 'verified')

/** Editor rows whose findings were resolved: their ⚠ becomes a green tick.
 * The server's resolutions, plus this visit's Resolves, minus rows still
 * flagged. A finding that merely stopped firing gets no tick. */
const resolvedFields = computed<string[]>(() => {
  const fields = new Set<string>()
  for (const resolution of doc.value?.validation?.resolved ?? []) {
    const field = uiFieldOf(resolution.field)
    if (field) fields.add(field)
  }
  for (const item of strip.value) {
    const field = uiFieldOf(item.reason.field)
    if (item.done === 'Resolved' && field) fields.add(field)
  }
  for (const reason of openReasons.value) {
    const field = uiFieldOf(reason.field)
    if (field) fields.delete(field)
  }
  return [...fields]
})

/** The row whose tick button is saving, for its busy state. */
const resolvingField = computed(() =>
  resolving.value?.startsWith('field:') ? resolving.value.slice('field:'.length) : null,
)

/** Resolve findings one after another, keeping the last answer. A document
 * that leaves review on the way is verified, so the strip says so. */
async function resolveReasons(reasons: ReviewReason[], busy: string): Promise<void> {
  const current = doc.value
  if (!current || resolving.value || !reasons.length) return
  const id = current.id
  resolving.value = busy
  actionError.value = null
  try {
    let latest = current
    for (const reason of reasons) {
      latest = await resolveFinding(id, { rule: reason.rule, field: reason.field })
      // Counted only once the server took it: a refused Resolve stays open.
      pressed.add(reasonKey(reason))
    }
    if (doc.value?.id !== id) return
    doc.value = latest
    if (latest.review_status === 'verified') verifiedHere.value = true
  } catch (error: unknown) {
    if (doc.value?.id !== id) return
    // Some of a batch may have gone through: show the document as it is now.
    void reloadDocument()
    actionError.value =
      error instanceof ApiError && error.status !== 0
        ? `Couldn't resolve it: ${error.detail}`
        : "Couldn't resolve it: the server could not be reached. Check your connection and try again."
  } finally {
    resolving.value = null
  }
}

/** A reason's Resolve is busy while it, Resolve all, or its row's tick is
 * saving. A reason with no field never matches a row. */
function reasonBusy(item: StripItem): boolean {
  if (resolving.value === item.key || resolving.value === 'all') return true
  const field = uiFieldOf(item.reason.field)
  return field !== null && resolvingField.value === field
}

function resolveOne(item: StripItem): void {
  void resolveReasons([item.reason], item.key)
}

function resolveAll(): void {
  void resolveReasons(reviewReasons.value, 'all')
}

/** The open reasons on one editor row. */
function reasonsOnRow(field: string): ReviewReason[] {
  return reviewReasons.value.filter((reason) => uiFieldOf(reason.field) === field)
}

/** A flagged row's tick button: resolve every finding on that row. */
function resolveRow(field: string): void {
  void resolveReasons(reasonsOnRow(field), `field:${field}`)
}

/** Undo the Verified line: forget the resolutions and put the document back
 * in review with the findings that still fire. */
const reopening = ref(false)
async function undoVerified(): Promise<void> {
  const current = doc.value
  if (!current || reopening.value) return
  reopening.value = true
  actionError.value = null
  try {
    const reopened = await reopenReview(current.id)
    if (doc.value?.id !== current.id) return
    pressed.clear()
    verifiedHere.value = false
    doc.value = reopened
    strip.value = openReasons.value.map((reason) => ({ key: reasonKey(reason), reason, done: null }))
  } catch (error: unknown) {
    actionError.value =
      error instanceof ApiError && error.status !== 0
        ? `Couldn't undo it: ${error.detail}`
        : "Couldn't undo it: the server could not be reached. Check your connection and try again."
  } finally {
    reopening.value = false
  }
}

// The editors, so a reason can open its field in whichever one draws it.
type EditorHandle = { showFromOutside: (field: string) => Promise<boolean> }
const summaryEditor = ref<EditorHandle | null>(null)
const heroEditor = ref<EditorHandle | null>(null)
const panelEditor = ref<EditorHandle | null>(null)
function setPanelEditor(el: unknown): void {
  panelEditor.value = (el as EditorHandle | null) ?? null
}

/** A reason was clicked: bring its field into view and highlight it, with
 * focus on its value, leaving the value as it is to be read. A reason with no
 * field (the scan's quality, say) brings the document into view. */
async function jumpTo(reason: ReviewReason): Promise<void> {
  const field = uiFieldOf(reason.field)
  if (field) {
    for (const editor of [summaryEditor.value, heroEditor.value, panelEditor.value]) {
      if (editor && (await editor.showFromOutside(field))) return
    }
  }
  document.getElementById('document-hero')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
}

/** "Edit Amount": the field's own name, for the strip's call to action. */
function editLabel(reason: ReviewReason): string | null {
  if (!uiFieldOf(reason.field) || !canWrite.value) return null
  return `Edit ${reason.fieldLabel ?? 'field'}`
}

// --- Mark verified ------------------------------------------------------------

const verifying = ref(false)

async function markVerified(): Promise<void> {
  if (!doc.value || verifying.value) return
  verifying.value = true
  actionError.value = null
  try {
    doc.value = await verifyDocument(doc.value.id)
    notice.value = { variant: 'success', text: 'Document marked as verified.' }
  } catch (error: unknown) {
    actionError.value =
      error instanceof ApiError && error.status !== 0
        ? error.detail
        : 'Could not mark verified — check your connection and try again'
  } finally {
    verifying.value = false
  }
}

// --- Review queue (step-through mode) -----------------------------------------
//
// Entered from the dashboard's "Review these one by one" button, which loads the
// needs-review set into the reviewQueue store and opens the first doc with
// `?queue=1`. Editing is the page's normal per-field autosave (revalidated
// server-side), so a fixed document simply drops off `needs_review`; the queue
// controls then advance to the next id, exiting to the dashboard when done.

const inQueue = computed(() => route.query.queue === '1' && reviewQueue.isActive)

/** Navigate to the next queued document, or exit to the dashboard when the
 *  queue is empty. */
function goToQueueTarget(targetId: number | null): void {
  if (targetId === null) {
    reviewQueue.reset()
    void router.push('/')
    return
  }
  void router.push({ name: 'document-detail', params: { id: targetId }, query: { queue: '1' } })
}

/** "Next": advance past the current document. If its findings were resolved
 *  (autosave dropped it off needs_review) it leaves the queue; otherwise it
 *  stays for a later pass and we just step the cursor. */
function queueNext(): void {
  const resolved = doc.value?.review_status !== 'needs_review'
  goToQueueTarget(resolved ? reviewQueue.resolveCurrent() : reviewQueue.next())
}

/** "Verify & next": accept the document as-is, then advance. */
async function verifyAndNext(): Promise<void> {
  await markVerified()
  if (doc.value?.review_status === 'verified') {
    goToQueueTarget(reviewQueue.resolveCurrent())
  }
}

/** "Prev": step back to the previous queued document. */
function queuePrev(): void {
  if (reviewQueue.hasPrev) goToQueueTarget(reviewQueue.prev())
}

/** Leave the queue without finishing it. */
function exitQueue(): void {
  reviewQueue.reset()
  void router.push('/')
}

// --- Preview and OCR text -----------------------------------------------------

const preview = computed<'image' | 'pdf' | 'none'>(() => {
  if (!doc.value) return 'none'
  if (doc.value.mime_type.startsWith('image/')) return 'image'
  if (doc.value.mime_type === 'application/pdf' || doc.value.has_searchable_pdf) return 'pdf'
  return 'none'
})

/** Preview the searchable PDF when the pipeline produced one (it has a
 * text layer, so in-viewer text selection/search works), else the original.
 * Inline disposition so the browser renders rather than downloads. */
const pdfPreviewUrl = computed(() =>
  doc.value
    ? doc.value.has_searchable_pdf
      ? searchablePdfUrl(doc.value.id, { inline: true, includeDeleted: isDeleted.value })
      : originalUrl(doc.value.id, { inline: true, includeDeleted: isDeleted.value })
    : '',
)

/** Positive integer page number from `?page=N` in the route query, or null. */
const pageParam = computed<number | null>(() => {
  const value = route.query.page
  const n = Array.isArray(value) ? Number(value[0]) : Number(value)
  return Number.isInteger(n) && n > 0 ? n : null
})

/** Where the preview header's "Open" button points (open the inline preview in
 * a new tab): the PDF for PDFs, the original image for images. */
const previewOpenUrl = computed(() => {
  if (!doc.value) return ''
  if (preview.value === 'pdf') return pdfPreviewUrl.value
  if (preview.value === 'image')
    return originalUrl(doc.value.id, { inline: true, includeDeleted: isDeleted.value })
  return ''
})

/** Where the preview header's "Download" button points (attachment download):
 * the searchable PDF when present, otherwise the original file. */
const previewDownloadUrl = computed(() => {
  if (!doc.value) return ''
  return doc.value.has_searchable_pdf
    ? searchablePdfUrl(doc.value.id, { includeDeleted: isDeleted.value })
    : originalUrl(doc.value.id, { includeDeleted: isDeleted.value })
})

/** True when the stored original is a binary the reader cannot reproduce (e.g. a
 * Word .docx, ingested as its converted Markdown) and there is no image/pdf
 * preview — so the only way to obtain the original file is an explicit download
 * link. Text originals (markdown/plain) are shown verbatim in the reader and
 * need no such link. */
const hasDownloadableOriginal = computed(
  () => preview.value === 'none' && !(doc.value?.mime_type.startsWith('text/') ?? true),
)

/** Attachment-download URL for the stored original file. */
const originalDownloadUrl = computed(() =>
  doc.value ? originalUrl(doc.value.id, { includeDeleted: isDeleted.value }) : '',
)

// --- Document text reader (markdown, fetched eagerly on load) -----------------

const markdownData = ref<DocumentMarkdownResponse | null>(null)
const markdownLoading = ref(false)
const markdownError = ref(false)

// On small screens the document text sits above the metadata column (summary,
// amount, …), so a long document forces the reader to scroll past all of it to
// reach the metadata. Collapse the text by default below lg and offer a toggle;
// at lg+ the text and metadata are side by side, so it stays expanded (the
// toggle is hidden and the body is forced visible via `lg:!block`). Initialised
// at setup so the first render is already correct on mobile (no expand→collapse
// flash). matchMedia is absent in jsdom → defaults to expanded under test.
const textExpanded = ref(
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(min-width: 1024px)').matches
    : true,
)

/** Whether the document has readable extracted text to show in the reader. */
const hasReadableText = computed(() => (markdownData.value?.pages.length ?? 0) > 0)

/** Fetch the rendered markdown for a document. Called from the load watcher so
 * the reader is the primary content even for files with no PDF/image preview. */
async function loadMarkdown(id: number): Promise<void> {
  markdownLoading.value = true
  markdownError.value = false
  try {
    // A soft-deleted document's text is only served with the opt-in flag, so the
    // read-only trash view isn't blank (see the trash banner above).
    markdownData.value = await fetchDocumentMarkdown(id, {
      includeDeleted: Boolean(doc.value?.deleted_at),
    })
  } catch {
    markdownError.value = true
  } finally {
    markdownLoading.value = false
  }
}

// --- Notes: in-place editing + version history --------------------------------
//
// Note documents (source === 'note') are authored in-app and carry their body
// in the markdown reader. They get their own edit affordance (separate from the
// generic per-field metadata editor) plus a version-history panel with restore.

const isNote = computed(() => doc.value?.source === 'note')

/** The note's current markdown body, assembled from the reader's pages. */
const noteBody = computed(() =>
  (markdownData.value?.pages ?? []).map((page) => page.markdown).join('\n\n'),
)

// --- Comments ------------------------------------------------------------------
//
// Unlike the note/metadata editors, comment mutations don't return the full
// DocumentDetail (createComment/updateComment/deleteComment return just the
// comment or void), so there's no v-model:doc round-trip to piggyback on —
// the card instead emits `changed` and this re-fetches the document.

async function reloadDocument(): Promise<void> {
  if (!doc.value || extracting.value) return
  const id = doc.value.id
  try {
    const fresh = await getDocument(id)
    if (!unmounted) doc.value = fresh
  } catch {
    // Transient — the stale comments list is still correct apart from the one
    // in-flight change; the next reload or SSE-triggered refresh recovers it.
  }
}

// --- Section-card reorder (free-form cross-column drag) ---------------------
//
// The two-column grid renders its cards from the persisted `cardColumns`
// (`{ left, right }`). Both columns share one SortableJS `group`, so a card
// can be dragged into either column, not just reordered within its own
// (see `buildSortables` below). A column's rendered list filters its full,
// persisted id list down to cards that actually have content for the current
// document (notes exist only for note docs, for example) via `cardPresent`.

/** Whether a card id has content to render for the current document. */
function cardPresent(id: string): boolean {
  if (id === 'notes') return isNote.value
  // Present only when the preview card would actually render something: an
  // image/PDF viewer, a downloadable binary original, or — once the text has
  // loaded and turned out empty — the "no preview available" fallback. A text
  // document with a readable body (a note, a .md) has none of these, so treating
  // it as always-present would render an empty `.card` (a stray thin line) and,
  // while arranging, a drag handle attached to no panel. The `markdownData` guard
  // waits for the text fetch to resolve so a note never flashes the fallback
  // before its body arrives.
  if (id === 'preview') {
    return (
      preview.value !== 'none' ||
      hasDownloadableOriginal.value ||
      (markdownData.value !== null && !hasReadableText.value)
    )
  }
  // The metadata panel is always present: it carries System (read-only
  // provenance), which every document has, so it can never be empty. The
  // per-section presence rules this replaced existed so a value-less tile
  // (Financial on a letter) vanished in read mode and came back on edit —
  // that requirement now lives per-GROUP inside the panel, not per-card. So it
  // needs no rule of its own and falls through to the default below.
  return true
}

const previewCards = computed(() => cardColumns.value.right.filter(cardPresent))
const metadataCards = computed(() => cardColumns.value.left.filter(cardPresent))

// Both columns render their cards from ONE shared template (defined once via
// `<DefineCard>` in the template, reused per card via `<ReuseCard>`), so a card
// draws its body in whichever column currently holds it. Without this the two
// columns had disjoint `v-if cardId===…` chains, and dragging a card across
// columns silently dropped it (the destination had no branch for its id).
const [DefineCard, ReuseCard] = createReusableTemplate<{ cardId: string }>()

/**
 * Map a rendered/present-list index (SortableJS only sees rendered DOM nodes,
 * so `evt.newIndex` is relative to `fullList` filtered to `cardPresent` and
 * with `excludeId` removed) to the corresponding index in `fullList`. The
 * moved card lands immediately before whichever id currently sits at
 * `presentIndex` among those present, excluded-adjusted cards; an index at or
 * past the end of that list lands at the very end of `fullList`. Excluding
 * `excludeId` mirrors what `moveCard` itself does (it always removes the
 * dragged card from both columns before splicing it back in), so the index
 * this returns is valid input to `moveCard`'s `toIndex` even for a
 * same-column reorder.
 */
function presentIndexToFullIndex(
  fullList: readonly string[],
  presentIndex: number,
  excludeId: string,
): number {
  const withoutDragged = fullList.filter((id) => id !== excludeId)
  const present = withoutDragged.filter(cardPresent)
  if (presentIndex >= present.length) return withoutDragged.length
  const landingId = present[presentIndex]
  const fullIndex = landingId === undefined ? -1 : withoutDragged.indexOf(landingId)
  return fullIndex === -1 ? withoutDragged.length : fullIndex
}

/**
 * Shared `onEnd` for both section-card column Sortables (`group: 'doc-cards'`
 * lets a card cross from one to the other). SortableJS has already physically
 * moved the dragged DOM node into `evt.to` by the time this fires; that move
 * is reverted first so Vue's own re-render (from the mutated `cardColumns`
 * below) is the only thing that ever places the node — otherwise the node
 * would exist twice for one render (the DOM-moved copy plus Vue's newly
 * rendered one) until the next tick sorted it out.
 */
function onCardDragEnd(evt: Sortable.SortableEvent): void {
  const fromCol = (evt.from as HTMLElement).dataset.col as 'left' | 'right' | undefined
  const toCol = (evt.to as HTMLElement).dataset.col as 'left' | 'right' | undefined
  if (!fromCol || !toCol || evt.oldIndex == null || evt.newIndex == null) return
  // The rendered lists are filtered by cardPresent; map DOM index -> card id
  // via the present list for the source column so the id is correct even
  // with hidden cards (e.g. 'notes' on a non-note document).
  const sourceList = fromCol === 'left' ? metadataCards.value : previewCards.value
  const cardId = sourceList[evt.oldIndex]
  if (!cardId) return
  // Revert SortableJS's DOM mutation so Vue re-renders from the reactive
  // arrays (prevents a duplicate node when the card crosses into the other
  // column's DOM subtree).
  const from = evt.from as HTMLElement
  const ref = from.children[evt.oldIndex] ?? null
  from.insertBefore(evt.item, ref)
  // moveCard's toIndex is an index into the destination column's FULL list
  // (present + hidden); evt.newIndex is an index into that column's rendered
  // (present) list, so it needs converting.
  const toIndex = presentIndexToFullIndex(cardColumns.value[toCol], evt.newIndex, cardId)
  moveCard(cardId, toCol, toIndex)
}

// --- Drag wiring: sortablejs, live only while arranging -------------------------
//
// Sortable instances attach when arranging turns on and are destroyed when it
// turns off (or on unmount). Each `onEnd` translates the DOM move into a call to
// the composable's reorder helper — the reactive array is the source of truth,
// and Vue re-renders from it (we never treat the DOM move as authoritative).

const heroEditListEl = ref<HTMLElement | null>(null)
const previewColumnEl = ref<HTMLElement | null>(null)
const metadataColumnEl = ref<HTMLElement | null>(null)
let sortables: Sortable[] = []

function destroySortables(): void {
  for (const instance of sortables) instance.destroy()
  sortables = []
}

function buildSortables(): void {
  destroySortables()
  if (heroEditListEl.value) {
    sortables.push(
      Sortable.create(heroEditListEl.value, {
        handle: '[data-hero-drag-handle]',
        animation: 150,
        onEnd: (evt: Sortable.SortableEvent) => {
          if (evt.oldIndex == null || evt.newIndex == null) return
          moveHeroField(evt.oldIndex, evt.newIndex)
        },
      }),
    )
  }
  if (previewColumnEl.value) {
    sortables.push(
      Sortable.create(previewColumnEl.value, {
        group: 'doc-cards',
        handle: '[data-card-drag-handle]',
        animation: 150,
        onEnd: onCardDragEnd,
      }),
    )
  }
  if (metadataColumnEl.value) {
    sortables.push(
      Sortable.create(metadataColumnEl.value, {
        group: 'doc-cards',
        handle: '[data-card-drag-handle]',
        animation: 150,
        onEnd: onCardDragEnd,
      }),
    )
  }
}

watch(arranging, async (on) => {
  if (on) {
    await nextTick()
    buildSortables()
  } else {
    destroySortables()
  }
})

// Reset the (module-singleton) arranging flag on unmount so it never persists
// across SPA navigation. Without this, leaving the view while arranging and
// returning would render the drag handles with the flag still true but no
// Sortable instances attached (the watcher above only fires on a *change*), so
// dragging would be silently dead until the user toggled Done→Arrange again.
onBeforeUnmount(() => {
  destroySortables()
  setArranging(false)
  heroObserver?.disconnect()
  heroObserver = null
})

// --- Load on navigation (registered last: the handler runs immediately and
// --- touches the arranging/notice state declared above) -----------------------

watch(
  () => route.params.id,
  async (id) => {
    if (route.name !== 'document-detail') return
    doc.value = null
    notFound.value = false
    loadError.value = false
    notice.value = null
    actionError.value = null
    markdownData.value = null
    markdownLoading.value = false
    markdownError.value = false
    facetLabels.value = {}
    titleError.value = null
    // The arranging flag is a module singleton, and this view is reused across
    // Prev/Next navigation (the RouterView in App.vue is unkeyed, so no unmount
    // happens). Reset it here too, so arranging never carries over into the
    // next document. (Field editors reset themselves: `doc` goes null while
    // the next one loads, and each component also watches the document id.)
    setArranging(false)
    const numericId = Number(id)
    if (!Number.isInteger(numericId) || numericId < 1) {
      notFound.value = true
      return
    }
    try {
      // Opt into deleted docs so a title click from Recently Deleted opens the
      // document read-only (with the trash banner) instead of 404ing.
      doc.value = await getDocument(numericId, { includeDeleted: true })
    } catch (error: unknown) {
      if (error instanceof ApiError && error.status === 404) notFound.value = true
      else loadError.value = true
      return
    }
    // Fetch the rendered text eagerly so the reader is ready without a reveal.
    await loadMarkdown(numericId)
    await loadFacetLabels(numericId)
  },
  { immediate: true },
)
</script>

<template>
  <!-- The top row (mockup 261211-document-detail): the way back, Previous and
       Next, and Arrange, on one line. Until 2026-12-11 the back link and the
       previous/next links were two lines above the hero, and Arrange sat in
       the hero beside the title. It wraps rather than overflows on a phone,
       where a filter's scope label can make it too long for one line. -->
  <div data-testid="doc-toprow" class="mb-4 flex flex-wrap items-center gap-2">
    <AppBackLink to="/" text="Documents" class="mr-auto" />

    <template v-if="doc">
      <!-- Previous/next: walks the ACTIVE FILTER SET when the route carries
           one (#140), and the whole archive in id order otherwise — always in
           id order either way. The filter rides along on each link, so
           stepping keeps following it. Hidden while reviewing a queue (that
           bar owns navigation) and for trashed docs (excluded from the list,
           so they have no neighbours).

           The scope label is deliberately rendered even when both links are
           absent, so a single-result filter still says so rather than showing
           nothing at all. A missing neighbour keeps its place as a faded,
           inert arrow, so the other one does not jump. -->
      <nav
        v-if="!inQueue && !isDeleted && (prevDocId || nextDocId || neighbourScopeLabel)"
        data-testid="doc-neighbors"
        aria-label="Previous and next document"
        class="flex items-center gap-2"
      >
        <span
          v-if="neighbourScopeLabel"
          data-testid="doc-neighbors-scope"
          class="mr-1 text-[13px] text-ink-secondary"
        >
          {{ neighbourScopeLabel }}
        </span>
        <template v-if="prevDocId || nextDocId">
          <RouterLink
            v-if="prevDocId"
            :to="{ name: 'document-detail', params: { id: prevDocId }, query: neighbourQuery }"
            data-testid="doc-prev"
            aria-label="Previous document"
            :class="ICON_BUTTON"
          >
            <svg v-bind="ICON"><path d="M15 18l-6-6 6-6" /></svg>
          </RouterLink>
          <span v-else :class="[ICON_BUTTON, 'opacity-40']" aria-hidden="true">
            <svg v-bind="ICON"><path d="M15 18l-6-6 6-6" /></svg>
          </span>
          <RouterLink
            v-if="nextDocId"
            :to="{ name: 'document-detail', params: { id: nextDocId }, query: neighbourQuery }"
            data-testid="doc-next"
            aria-label="Next document"
            :class="ICON_BUTTON"
          >
            <svg v-bind="ICON"><path d="M9 18l6-6-6-6" /></svg>
          </RouterLink>
          <span v-else :class="[ICON_BUTTON, 'opacity-40']" aria-hidden="true">
            <svg v-bind="ICON"><path d="M9 18l6-6-6-6" /></svg>
          </span>
        </template>
      </nav>

      <!-- The page's one mode, and it only rearranges: the hero field
           chooser, the card drag handles and Reset layout. Fields edit in
           place, so this is no longer "Edit mode" (2026-12-11). A quiet
           outline button, as in the mockup. -->
      <button
        v-if="canWrite"
        type="button"
        class="btn h-[34px] py-0"
        :class="arranging ? 'bg-brand-tint text-brand-on-tint border-brand' : 'border-control-border bg-panel text-ink hover:bg-tile'"
        data-testid="arrange-toggle"
        :aria-pressed="arranging"
        @click="toggleArranging"
      >
        {{ arranging ? 'Done' : 'Arrange' }}
      </button>
    </template>
  </div>

  <template v-if="doc">
    <!-- Trash banner: shown when this document is soft-deleted (reached from
         Recently Deleted). Offers the two exits — restore, or permanent
         (confirmed) deletion. -->
    <div
      v-if="isDeleted"
      class="mb-6 flex flex-col gap-3 rounded-md bg-tile px-3.5 py-2.5 sm:flex-row sm:items-center"
      data-testid="trash-banner"
    >
      <p class="flex-1 text-sm font-semibold text-ink">
        This document is in the trash. It will be permanently removed when its retention window ends.
      </p>
      <div class="flex flex-wrap items-center gap-2">
        <AppButton
          v-if="canWrite"
          type="button"
          variant="secondary"
          size="sm"
          :busy="restoringFromTrash"
          data-testid="trash-restore"
          @click="restoreFromTrash"
        >
          {{ restoringFromTrash ? 'Restoring…' : 'Restore' }}
        </AppButton>
        <AppButton
          v-if="isHouseholdAdmin"
          type="button"
          variant="warning"
          size="sm"
          data-testid="trash-purge"
          @click="pendingPurge = true"
        >
          Delete permanently
        </AppButton>
      </div>
    </div>

    <!-- Top-anchored dock: mounted early in the flow so its `sticky top-16`
         has content below to pin against (see the ActionDock note above). The
         zero-height rail reserves no space, so mounting it here shifts nothing.
         Bottom-anchored positions render from the late slot near the end. -->
    <ActionDock v-if="!heroVisible && dockAtTop" :ask-href="askHref" />
    <div
      v-if="inQueue"
      class="mb-6 flex flex-col gap-3 rounded-md bg-attention-tint px-3.5 py-2.5 sm:flex-row sm:items-center"
      data-testid="review-queue-bar"
    >
      <p class="text-sm text-ink" data-testid="review-queue-position">
        <span class="mr-2 font-[650] text-attention">To do</span>
        Reviewing {{ reviewQueue.position }} of {{ reviewQueue.total }}
      </p>
      <div class="flex flex-1 flex-wrap items-center gap-2 sm:justify-end">
        <AppButton
          type="button"
          variant="secondary"
          :disabled="!reviewQueue.hasPrev"
          data-testid="queue-prev"
          @click="queuePrev"
        >
          ← Prev
        </AppButton>
        <AppButton
          v-if="canWrite && doc.review_status === 'needs_review'"
          type="button"
          variant="secondary"
          :busy="verifying"
          busy-label="Saving…"
          data-testid="queue-verify-next"
          @click="verifyAndNext"
        >
          Verify &amp; next
        </AppButton>
        <AppButton type="button" data-testid="queue-next" @click="queueNext"> Next → </AppButton>
        <button
          type="button"
          class="text-sm font-semibold text-brand hover:underline"
          data-testid="queue-exit"
          @click="exitQueue"
        >
          Exit
        </button>
      </div>
    </div>
    <AppBanner v-if="notice" :variant="notice.variant" data-testid="detail-banner" class="mb-6">
      {{ notice.text }}
    </AppBanner>
    <AppErrorSummary v-if="errorItems.length" :errors="errorItems" data-testid="error-summary" />
    <!-- The review strip (mockup 261213-review-in-place): each reason opens
         its field; Resolve says the value is right; Resolve all with two or
         more. A reason dealt with stays, marked, until the document is
         verified, when the strip becomes the Verified line with Undo. -->
    <section
      v-if="showStrip"
      data-testid="validation-findings"
      aria-label="Why this needs review"
      class="@container mb-6 grid gap-1.5 rounded-md bg-attention-tint px-3.5 py-2.5 text-sm text-ink"
    >
      <div class="flex min-h-[26px] items-center gap-3">
        <h2 class="flex-1 text-sm font-[650] text-attention">Why this needs review</h2>
        <AppButton
          v-if="canWrite && reviewReasons.length >= 2"
          type="button"
          variant="confirm-outline"
          size="sm"
          class="gap-1.5"
          :busy="resolving === 'all'"
          busy-label="Resolving…"
          data-testid="resolve-all"
          @click="resolveAll"
        >
          <svg class="h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7" /></svg>
          Resolve all
        </AppButton>
      </div>
      <ul class="grid gap-0.5">
        <li
          v-for="item in strip"
          :key="item.key"
          class="flex items-center gap-3"
          data-testid="review-reason"
          :data-done="item.done ? 'true' : undefined"
        >
          <button
            type="button"
            class="group -mx-1.5 flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-0.5 rounded-sm px-1.5 py-1.5 text-left hover:bg-attention/10"
            data-testid="reason-go"
            @click="jumpTo(item.reason)"
          >
            <span
              v-if="item.reason.fieldLabel"
              class="inline-block rounded-full bg-panel px-2 text-xs font-semibold leading-5 text-ink"
              data-testid="reason-field"
            >{{ item.reason.fieldLabel }}</span>
            <span
              class="font-[550]"
              :class="item.done === 'Resolved' ? 'line-through decoration-ink-secondary' : ''"
              data-testid="reason-title"
            >{{ item.reason.title }}</span>
            <span
              v-if="item.reason.detail"
              class="text-ink-secondary"
              :class="item.done === 'Resolved' ? 'line-through decoration-ink-secondary' : ''"
            >{{ item.reason.detail }}</span>
            <span
              v-if="!item.done && editLabel(item.reason)"
              class="hidden items-center gap-0.5 whitespace-nowrap text-[13px] font-semibold text-brand group-hover:underline @[32.5rem]:inline-flex"
              aria-hidden="true"
            >
              {{ editLabel(item.reason) }}
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18l6-6-6-6" /></svg>
            </span>
          </button>
          <!-- Green with a tick only for a Resolve; a reason that stopped firing
               without one is noted in plain secondary text. -->
          <span
            v-if="item.done"
            class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-[13px] font-semibold"
            :class="item.done === 'Resolved' ? 'text-confirm' : 'text-ink-secondary'"
            data-testid="reason-done"
          >
            <svg v-if="item.done === 'Resolved'" class="h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7" /></svg>
            {{ item.done }}
          </span>
          <AppButton
            v-else-if="canWrite"
            type="button"
            variant="confirm"
            size="sm"
            class="shrink-0 gap-1.5"
            :busy="reasonBusy(item)"
            busy-label="Resolving…"
            :aria-label="`Resolve ${item.reason.fieldLabel ?? item.reason.title}`"
            data-testid="resolve-reason"
            @click="resolveOne(item)"
          >
            <svg class="h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7" /></svg>
            Resolve
          </AppButton>
        </li>
      </ul>
    </section>
    <div
      v-else-if="showVerified"
      role="status"
      data-testid="review-verified"
      class="mb-6 flex flex-wrap items-center gap-x-2.5 gap-y-1 rounded-md bg-confirm-tint px-3.5 py-2.5 text-sm font-semibold text-confirm"
    >
      <svg class="h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7" /></svg>
      Verified
      <span class="font-normal text-ink">It has left the review queue.</span>
      <button
        type="button"
        class="ml-auto font-semibold text-brand hover:underline disabled:opacity-40"
        :disabled="reopening"
        data-testid="review-undo"
        @click="undoVerified"
      >
        {{ reopening ? 'Undoing…' : 'Undo' }}
      </button>
    </div>

    <!-- The hero: option E of the 2026-12-11 mockup. On the left the title,
         the summary, the page's one primary button and the stamp line; on the
         right the property list, label beside value. The two columns are a
         CONTAINER query on the card (40rem), not a viewport one: the page sits
         in a column that is viewport-minus-sidebar
         (docs/frontend-view-principles.md §5.1). Below it the list drops
         under the left column. -->
    <div
      id="document-hero"
      :ref="setHeroEl"
      class="card mb-6 p-5 sm:p-6"
    >
      <div class="@container">
        <div
          data-testid="hero-layout"
          class="grid items-start gap-x-8 gap-y-6"
          :class="heroOwnedFields.length ? '@min-[40rem]:grid-cols-[minmax(0,1fr)_18.75rem]' : ''"
        >
          <div data-testid="hero-main" class="grid min-w-0 gap-2.5">
            <!-- The page's heading IS the title's field: click it and type, as
                 in a Linear issue (`InlineTitle`, a contenteditable textbox
                 inside the <h1>, so the heading still reads as the title).
                 Exactly one `#edit-title` exists on the page — the metadata
                 editor has no title row — so the strict-mode e2e locator is
                 safe. A viewer gets plain text. Keyed by document: a draft
                 never survives into the next one. -->
            <div class="min-w-0">
              <!-- eslint-disable-next-line vuejs-accessibility/heading-has-content -- InlineTitle renders the title's text: a textbox for a writer, plain text for a viewer -->
              <h1
                id="document-title"
                class="type-title-1 break-words text-ink app-detail-title"
              >
                <InlineTitle
                  :key="doc.id"
                  :value="doc.title"
                  :editable="canWrite"
                  :error-id="titleError ? 'edit-title-error' : undefined"
                  @save="saveTitle"
                />
              </h1>
              <p
                v-if="titleError"
                id="edit-title-error"
                class="mt-1 text-sm text-error-ink"
                role="alert"
              >
                {{ titleError }}
              </p>
            </div>

            <!-- The summary, the document in a sentence or two: `type-lead` in
                 `ink-secondary`, and edited in place like every other value
                 (the same editor component, `variant="summary"`). -->
            <DocumentMetadataEditor
              ref="summaryEditor"
              variant="summary"
              v-model:doc="doc"
              :resolved-fields="resolvedFields"
              :resolving-field="resolvingField"
              @resolve="resolveRow"
            />

            <div class="pt-1">
              <AppButton
                :href="askHref"
                target="_blank"
                :variant="inQueue ? 'secondary' : 'primary'"
                class="gap-1.5"
                data-testid="ask-about-document"
              >
                <svg v-bind="ICON"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z" /></svg>
                Ask about this document
              </AppButton>
            </div>

            <!-- When it was added and last edited (D4): provenance, so one
                 quiet line rather than two rows of the property list. -->
            <DocumentStampLine :created-at="doc.created_at" :updated-at="doc.updated_at" />
          </div>

          <!-- The property list: the hero picker's visible fields, drawn by
               the SAME editor component the panel below uses
               (variant="hero"). Reusing it is what lets the hero be editable
               at all: a hand-rolled hero would have to re-implement the inline
               kind/recipient adders, the three-part date group, the
               amount+currency pair and the per-field validation badges, and
               would drift from the panel's copy the first time one of them
               changed.

               For a viewer it omits an empty field; for a writer an empty
               visible field shows as its "Not set" button, so it can still be
               filled in. That matters: the panel omits whatever the hero
               owns, so a hero field the hero also hid would be editable
               nowhere. -->
          <DocumentMetadataEditor
            v-if="heroOwnedFields.length"
            class="min-w-0 @min-[40rem]:border-l @min-[40rem]:border-line @min-[40rem]:pl-6"
            ref="heroEditor"
            variant="hero"
            :fields="[...heroOwnedFields]"
            v-model:doc="doc"
            :resolved-fields="resolvedFields"
            :resolving-field="resolvingField"
            @resolve="resolveRow"
          />
        </div>
      </div>

      <!-- Which fields the property list shows, and in what order. A CHOOSER,
           not a second rendering of the values: the editable copy is the list
           above, so these rows carry only a checkbox, a drag handle and a
           label. Reset layout lives here too, with the other arranging
           controls, rather than crowding the top row on a phone. -->
      <div v-if="arranging" class="mt-6 border-t border-line pt-4" data-testid="hero-fields-editor">
        <p class="mb-2 text-xs text-ink-secondary">
          Choose which fields appear here, and drag to reorder them. Cards below can be dragged to reorder them or move them between columns.
        </p>
        <ul ref="heroEditListEl" role="list" class="flex flex-wrap gap-x-4 gap-y-1">
          <li
            v-for="field in heroFields"
            :key="field.key"
            class="flex items-center gap-2 rounded-md px-2 py-1 hover:bg-tile"
            :data-testid="`hero-field-${field.key}`"
          >
            <button
              type="button"
              data-hero-drag-handle
              class="cursor-grab text-ink-secondary hover:text-brand active:cursor-grabbing"
              :aria-label="`Drag to reorder ${heroLabel(field.key)}`"
              tabindex="-1"
            >
              ⠿
            </button>
            <input
              type="checkbox"
              class="form-checkbox text-brand"
              :checked="field.visible"
              :aria-label="`Show ${heroLabel(field.key)} in the hero`"
              :data-testid="`hero-field-toggle-${field.key}`"
              @change="setHeroFieldVisible(field.key, ($event.target as HTMLInputElement).checked)"
            />
            <span class="text-[13px] font-semibold text-ink-secondary">
              {{ heroLabel(field.key) }}
            </span>
          </li>
        </ul>
        <button
          type="button"
          class="btn-sm mt-3 border-control-border bg-panel text-ink hover:bg-tile"
          data-testid="reset-layout"
          @click="resetLayout"
        >
          Reset layout
        </button>
      </div>
    </div>

    <!-- One shared card renderer: the drag handle + EVERY card body are defined
         here once (`DefineCard`), and each column reuses it per card
         (`ReuseCard`). Both columns can therefore render any card, so dragging a
         card between columns keeps it visible instead of dropping it. -->
    <DefineCard v-slot="{ cardId }">
        <button
          v-if="arranging"
          type="button"
          data-card-drag-handle
          :data-testid="`card-drag-handle-${cardId}`"
          class="absolute right-2 top-2 z-10 cursor-grab rounded bg-panel/90 px-2 py-1 text-ink-secondary shadow-sm hover:text-brand active:cursor-grabbing"
          aria-label="Drag to reorder this section"
        >
          ⠿
        </button>
        <div
          v-if="cardId === 'preview'"
          id="document-preview-card"
          class="card overflow-hidden"
        >
          <!-- Preview header: keeps the document window itself clean (the native
               PDF toolbar is hidden) while giving an unambiguous way to open the
               file full-size or download it. -->
          <div
            v-if="preview !== 'none'"
            class="flex items-center justify-between gap-3 border-b border-line px-4 py-2.5"
          >
            <span class="text-sm font-medium text-ink-secondary">Document</span>
            <div class="flex items-center gap-2">
              <a
                :href="previewOpenUrl"
                target="_blank"
                rel="noopener"
                class="btn-sm border-control-border bg-panel text-ink hover:bg-tile gap-1.5"
                data-testid="preview-open"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke-width="1.5"
                  stroke="currentColor"
                  class="w-4 h-4"
                  aria-hidden="true"
                >
                  <path
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    d="M13.5 6H5.25A2.25 2.25 0 0 0 3 8.25v10.5A2.25 2.25 0 0 0 5.25 21h10.5A2.25 2.25 0 0 0 18 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25"
                  />
                </svg>
                Open
              </a>
              <DownloadLink
                :href="previewDownloadUrl"
                class="btn-sm border-control-border bg-panel text-ink hover:bg-tile gap-1.5"
                data-testid="preview-download"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke-width="1.5"
                  stroke="currentColor"
                  class="w-4 h-4"
                  aria-hidden="true"
                >
                  <path
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    d="M3 16.5v2.25A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75V16.5M16.5 12 12 16.5m0 0L7.5 12m4.5 4.5V3"
                  />
                </svg>
                Download
              </DownloadLink>
            </div>
          </div>
          <!-- Inline disposition: Firefox refuses to render <img> responses
               served as attachment, and other browsers would download them. -->
          <img
            v-if="preview === 'image'"
            class="w-full object-contain bg-tile"
            :src="originalUrl(doc.id, { inline: true, includeDeleted: isDeleted })"
            :alt="`Preview of ${doc.title ?? 'this document'}`"
            data-testid="preview-image"
          />
          <DocumentPdfPreview
            v-else-if="preview === 'pdf'"
            :src="pdfPreviewUrl"
            :poster="doc.has_thumbnail ? thumbnailUrl(doc.id, { includeDeleted: isDeleted }) : undefined"
            :open-href="previewOpenUrl"
            :download-href="previewDownloadUrl"
            :initial-page="pageParam"
            data-testid="preview-pdf"
          />
          <div
            v-else-if="!hasReadableText"
            class="p-4 text-sm text-ink-secondary"
            data-testid="preview-fallback"
          >
            No preview is available for this file type.
            <DownloadLink
              class="font-medium text-brand underline underline-offset-3"
              :href="originalUrl(doc.id, { includeDeleted: isDeleted })"
              >Download the original file</DownloadLink
            >
            to view it.
          </div>
          <!-- Binary original with readable extracted text (e.g. a .docx shown as
               its converted Markdown in the reader): no inline preview, but the
               original file is preserved and downloadable. -->
          <div
            v-else-if="hasDownloadableOriginal"
            class="flex items-center justify-between gap-3 p-4"
            data-testid="preview-download-original"
          >
            <span class="text-sm text-ink-secondary">Original file preserved</span>
            <DownloadLink
              :href="originalDownloadUrl"
              class="btn-sm border-control-border bg-panel text-ink hover:bg-tile gap-1.5"
              data-testid="download-original"
            >
              <svg
                xmlns="http://www.w3.org/2000/svg"
                fill="none"
                viewBox="0 0 24 24"
                stroke-width="1.5"
                stroke="currentColor"
                class="w-4 h-4"
                aria-hidden="true"
              >
                <path
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  d="M3 16.5v2.25A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75V16.5M16.5 12 12 16.5m0 0L7.5 12m4.5 4.5V3"
                />
              </svg>
              Download original
            </DownloadLink>
          </div>
        </div>

        <!-- Document text: a first-class long-form reader. The extracted text is
             the primary content for files with no PDF/image preview, so at lg+
             it is rendered directly (beside the metadata column). On small
             screens it stacks above the metadata, so it collapses by default
             behind a Show/Hide toggle to keep the metadata reachable. -->
        <div
          v-else-if="cardId === 'markdown'"
          id="document-markdown-card"
          class="card p-5"
        >
          <div class="flex items-center justify-between gap-3 mb-3">
            <h2 class="text-base font-[650] text-ink">Document text</h2>
            <!-- Mobile-only collapse toggle: at lg+ the text sits beside the
                 metadata (no scroll problem) so the body is always shown. -->
            <button
              type="button"
              class="lg:hidden btn-sm border-control-border bg-panel text-ink hover:bg-tile"
              data-testid="markdown-toggle"
              :aria-expanded="textExpanded"
              aria-controls="document-markdown-body"
              @click="textExpanded = !textExpanded"
            >
              {{ textExpanded ? 'Hide' : 'Show' }}
            </button>
          </div>
          <!-- v-show keeps the body in the DOM (so deep-links/anchors resolve)
               but hides it on mobile when collapsed; `lg:!block` overrides the
               inline display:none at lg+ so it is always visible there. -->
          <div id="document-markdown-body" v-show="textExpanded" class="lg:!block">
            <div v-if="markdownLoading" class="text-sm text-ink-secondary" data-testid="markdown-loading">
              Loading…
            </div>
            <div v-else-if="markdownError" class="text-sm text-error-ink" data-testid="markdown-error">
              Could not load markdown — try again later.
            </div>
            <div v-else-if="markdownData && markdownData.page_count === 0" class="text-sm text-ink-secondary" data-testid="markdown-empty">
              No markdown content is available for this document yet.
            </div>
            <template v-else-if="markdownData">
              <div
                v-for="page in markdownData.pages"
                :key="page.page_number"
                class="mt-3 first:mt-0"
                data-testid="markdown-page"
              >
                <p
                  v-if="markdownData.page_count > 1"
                  class="text-[13px] font-semibold text-ink-secondary mb-1"
                >
                  Page {{ page.page_number }}
                </p>
                <!-- eslint-disable-next-line vue/no-v-html -- sanitized via DOMPurify in markdownPageHtml -->
                <div
                  class="doc-markdown text-ink"
                  data-testid="markdown-content"
                  v-html="markdownPageHtml(page.markdown)"
                />
                <!-- eslint-enable vue/no-v-html -->
              </div>
            </template>
          </div>
        </div>

        <!-- Note-only controls: in-place note editing + version history. Shown
             only for notes (source === 'note'); the generic metadata editor
             below stays available for notes too. -->
        <NoteEditorPanel
          v-else-if="cardId === 'notes'"
          v-model:doc="doc"
          :note-body="noteBody"
          @reload-markdown="loadMarkdown(doc.id)"
        />

        <!-- The one metadata panel: every field group, the facet editor and
             the read-only System provenance block in a single card. It was four
             separate tiles plus a Facets card from 2026-07-09 until 2026-09-06;
             see `collapseMetadataCards` for how a saved layout is migrated. -->
        <DocumentMetadataEditor
          v-else-if="cardId === METADATA_CARD_ID"
          :ref="setPanelEditor"
          v-model:doc="doc"
          :facets="facets"
          :facet-labels="facetLabels"
          :exclude-fields="[...panelExcludedFields]"
          :resolved-fields="resolvedFields"
          :resolving-field="resolvingField"
          @facets-saved="facetLabels = $event"
          @resolve="resolveRow"
        />

        <DocumentComments
          v-else-if="cardId === 'comments'"
          :document-id="doc.id"
          :comments="doc.comments"
          @changed="reloadDocument"
        />

        <!-- Actions (option B): files first, then Re-run extraction and
             Delete document apart, each with a line saying what it does. -->
        <DocumentActionsCard
          v-else-if="cardId === 'actions'"
          :doc="doc"
          :is-deleted="isDeleted"
          :extracting="extracting"
          @rerun="rerunExtraction"
        />

        <DocumentHistoryTimeline
          v-else-if="cardId === 'history'"
          :events="doc.events"
        />

    </DefineCard>

    <div id="document-detail-grid" class="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <!-- Preview column: right on desktop (lg:order-2), first on mobile.
           min-w-0 lets the column shrink below its content's intrinsic width so
           long tokens wrap instead of widening the page (iOS zoom). -->
      <div
        id="document-preview-column"
        ref="previewColumnEl"
        data-col="right"
        class="min-w-0 space-y-4 lg:order-2"
      >
        <!-- Each card is a reorderable wrapper (drag handle shown while arranging).
             `empty:hidden` drops a wrapper whose card rendered nothing. -->
        <div
          v-for="cardId in previewCards"
          :key="cardId"
          :data-testid="`section-card-${cardId}`"
          class="relative empty:hidden"
        >
          <ReuseCard :card-id="cardId" />
        </div>
      </div>

      <!-- Metadata column: left on desktop (lg:order-1). min-w-0 (as above)
           lets long metadata values wrap rather than widen the page. -->
      <div
        id="document-metadata-column"
        ref="metadataColumnEl"
        data-col="left"
        class="min-w-0 space-y-6 lg:order-1"
      >
        <div
          v-for="cardId in metadataCards"
          :key="cardId"
          :data-testid="`section-card-${cardId}`"
          class="relative empty:hidden"
        >
          <ReuseCard :card-id="cardId" />
        </div>

        <!-- Payment group (docs/money-facts.md): the one remaining
             non-draggable sibling in this column — a real DOM child of
             `#document-metadata-column`, the exact element `metadataColumnEl`
             binds a live Sortable instance to (see `buildSortables` above),
             carrying no `[data-card-drag-handle]` (Sortable's configured
             `handle`). SortableJS therefore never lets it be dragged, but does
             still count it as an ordinary sibling when computing `evt.newIndex`
             for a real card drag.

             IMPORTANT — SortableJS coupling: because it renders AFTER the
             `v-for`, the only index it can inflate is one already past the end
             of the `metadataCards` present-card list, which
             `presentIndexToFullIndex`'s out-of-range branch (`presentIndex >=
             present.length` → append at the end) absorbs. That is what keeps
             the arithmetic safe. If this markup ever moves to BEFORE the
             `v-for`, or another non-card sibling is added ahead of one, re-check
             the index math — see the "layout customisation" describe block in
             DocumentDetailView.spec.ts for a test pinning this degradation.
             (FacetEditor was a second such sibling until #139 made it an
             ordinary card; indices within the card list are now exact.)

             It often renders NOTHING at all (no root element) when this
             document isn't part of a collapsed payment, which only shrinks the
             sibling count SortableJS sees — the append behaviour above holds
             either way.

             `!isDeleted` because a trashed document opens read-only here (the
             detail fetch carries `include_deleted`), but
             `GET /api/documents/{id}/payment` deliberately 404s a deleted
             document — so mounting this on a trashed document put a red
             "Could not load this payment" alert on every Recently Deleted
             page. PaymentGroup is right to surface a load failure; it just
             must not be asked a question the API refuses to answer. -->
        <PaymentGroup v-if="!isDeleted" :document-id="doc.id" />
      </div>
    </div>

    <!-- The hero's primary actions, reachable once the hero itself has
         scrolled off screen (see the IntersectionObserver above). `v-if` (not
         `v-show`) keeps it out of the DOM entirely while the hero is visible,
         so it can't interfere with narrow-viewport e2e specs. This is the
         *late* mount slot: bottom-anchored positions pin `bottom-0` from here;
         top-anchored positions use the early slot near the top instead. -->
    <ActionDock v-if="!heroVisible && !dockAtTop" :ask-href="askHref" />

    <ConfirmDialog
      :open="pendingPurge"
      title="Delete permanently?"
      :message="`“${doc.title ?? 'This document'}” will be permanently deleted. This cannot be undone.`"
      confirm-label="Delete permanently"
      :busy="purging"
      @confirm="confirmPurge"
      @cancel="pendingPurge = false"
    />
  </template>

  <template v-else-if="notFound">
    <h1 class="text-2xl text-ink font-[650] mb-2">
      Document not found
    </h1>
    <p class="text-ink-secondary">It may have been deleted, or the link is wrong.</p>
  </template>
  <div
    v-else-if="loadError"
    class="card p-4 text-ink-secondary"
  >
    Sorry, the document could not be loaded. Try again later.
  </div>
</template>
