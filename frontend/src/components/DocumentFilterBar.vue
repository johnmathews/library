<script setup lang="ts">
/**
 * Dashboard filter bar (route `/`): a debounced search input and an Options
 * button, always in sight; the filters themselves (a row of pills, the matters
 * row, the facet selects) in a panel under them; and removable active-filter
 * chips.
 *
 * The panel starts closed, so opening the app shows the documents and not
 * every way to narrow them. Focusing the search opens it, and Options opens or
 * closes it. Nothing else closes it: a panel that shut on a click elsewhere
 * would move the list under the reader's pointer. Whatever is narrowing the
 * list has a chip, facets included, and the chips stay in sight while the
 * panel is closed, so a short list always says why it is short.
 *
 * Controlled by the URL: the parent passes the parsed `applied` state in, and
 * this component emits the next query out — `apply(query, { replace })` for the
 * parent to push (discrete filter change) or replace (debounced typing), and
 * `clear()` to drop every filter. Changing any filter resets to page 1, so the
 * emitted query never carries a page. Taxonomy names come from the shared cache.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { MatterOption } from '@/api/matters'
import type { LocationQueryRaw } from 'vue-router'
import { AppCheckboxes, AppDateInput, FilterPill } from '@/components/app'
import type { ChoiceItem } from '@/components/app'
import {
  DOCUMENT_LANGUAGES,
  DOCUMENT_STATUSES,
  type DocumentLanguage,
  type DocumentStatus,
} from '@/api/documents'
import { fetchFacets, type FacetRef } from '@/api/facets'
import FacetFilterBar from '@/components/facets/FacetFilterBar.vue'
import { useTaxonomyOptions } from '@/composables/taxonomyOptions'
import { buildDocumentQuery, type AppliedFilters } from '@/utils/documentQuery'

const SEARCH_DEBOUNCE_MS = 300

const props = defineProps<{ applied: AppliedFilters }>()
const emit = defineEmits<{
  apply: [LocationQueryRaw, { replace?: boolean }?]
  clear: []
}>()

const { kinds, senders, recipients, tags, projects, matters, ensureLoaded } = useTaxonomyOptions()
void ensureLoaded()

// --- Facet filters (controlled vocabulary, docs/facets.md) ----------------
//
// Unlike the fetch above (which loads the *vocabulary*, not a selection), the
// active facet *selection* is carried in the URL exactly like every other
// filter here — `applied.facets` / `emitWith({ facets: ... })` — so it
// survives refresh, back/forward and "Save view" the same way tags/projects/
// matters do. `onFacetChange` is the FacetFilterBar → emitWith adapter.
const facets = ref<FacetRef[]>([])
onMounted(async () => {
  try {
    facets.value = await fetchFacets()
  } catch {
    // Best-effort: the facet bar just renders no selects when this fails.
  }
})

function onFacetChange(next: Record<string, string>): void {
  emitWith({ facets: next })
}

// The panel holding every filter: closed until it is asked for.
const panelOpen = ref(false)
function togglePanel(): void {
  panelOpen.value = !panelOpen.value
  // A popover left open would be there again when the panel comes back.
  if (!panelOpen.value) openPill.value = null
}

// Which pill popover is open (only one at a time); null = all closed.
const openPill = ref<string | null>(null)
function pillOpen(name: string): boolean {
  return openPill.value === name
}
function setPillOpen(name: string, open: boolean): void {
  openPill.value = open ? name : openPill.value === name ? null : openPill.value
}

// --- Search input (debounced) ---------------------------------------------

const searchText = ref(props.applied.q)
let debounceTimer: ReturnType<typeof setTimeout> | null = null

// Keep the field in sync if the query changes elsewhere (modal, chip removal).
watch(
  () => props.applied.q,
  (q) => {
    if (q !== searchText.value) searchText.value = q
  },
)

function emitWith(overrides: Partial<AppliedFilters>, replace = false): void {
  const next: AppliedFilters = { ...props.applied, ...overrides }
  emit('apply', buildDocumentQuery(next, 1), { replace })
}

function onSearchInput(): void {
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => emitWith({ q: searchText.value.trim() }, true), SEARCH_DEBOUNCE_MS)
}

function onSearchEnter(): void {
  if (debounceTimer) clearTimeout(debounceTimer)
  emitWith({ q: searchText.value.trim() })
}

function clearSearch(): void {
  searchText.value = ''
  if (debounceTimer) clearTimeout(debounceTimer)
  emitWith({ q: '' })
}

onBeforeUnmount(() => {
  if (debounceTimer) clearTimeout(debounceTimer)
})

// --- Discrete filter changes ----------------------------------------------

function selectKind(slug: string): void {
  emitWith({ kind: slug })
  openPill.value = null
}
// Predefined business-matter quick filters shown as a pill row: every matter
// that has documents, most numerous first (ties broken by name). Unlike the
// kind row there is no pinned catch-all bucket, so the sort is uniform.
const matterFilters = computed<MatterOption[]>(() =>
  matters.value
    .filter((m) => m.document_count > 0)
    .slice()
    .sort((a, b) => b.document_count - a.document_count || a.name.localeCompare(b.name)),
)
// A document can belong to several matters, so — unlike the single-select kind
// row — a matter pill toggles its slug in/out of the multi-select set (mirroring
// the project pill's OR-compose), leaving any other selected matters intact.
function toggleMatter(slug: string): void {
  const next = props.applied.matters.includes(slug)
    ? props.applied.matters.filter((s) => s !== slug)
    : [...props.applied.matters, slug]
  emitWith({ matters: next })
}
function selectSender(id: string): void {
  emitWith({ senderId: id })
  openPill.value = null
}
function selectRecipient(id: string): void {
  emitWith({ recipientId: id })
  openPill.value = null
}
// The "More" pill holds two independent choices (language + status), so —
// unlike the single-choice Kind/Sender pills — selecting one does NOT close
// the pill; the user can set both before dismissing it.
function selectLanguage(value: string): void {
  emitWith({ language: value as DocumentLanguage })
}
function selectStatus(value: string): void {
  emitWith({ status: value as DocumentStatus })
}

// Tag multi-select via AppCheckboxes. We keep a local ref so sequential
// checkbox changes accumulate correctly before the parent can update `applied`
// (important for tests and rapid interactions). Sync from parent when changed
// externally (e.g. chip removal).
const localTags = ref<string[]>([...props.applied.tags])
watch(
  () => props.applied.tags,
  (next) => {
    localTags.value = [...next]
  },
)
const tagModel = computed<string[]>({
  get: () => localTags.value,
  set: (next) => {
    localTags.value = next
    emitWith({ tags: next })
  },
})
const tagItems = computed<ChoiceItem[]>(() =>
  tags.value.map((t) => ({ value: t.slug, text: t.name })),
)

// Project multi-select via AppCheckboxes, mirroring the tag pill. Projects
// OR-compose (a document in any selected project matches) — see docs/api.md.
const localProjects = ref<string[]>([...props.applied.projects])
watch(
  () => props.applied.projects,
  (next) => {
    localProjects.value = [...next]
  },
)
const projectModel = computed<string[]>({
  get: () => localProjects.value,
  set: (next) => {
    localProjects.value = next
    emitWith({ projects: next })
  },
})
const projectItems = computed<ChoiceItem[]>(() =>
  projects.value.map((p) => ({ value: p.slug, text: p.name })),
)

// Matter multi-select via AppCheckboxes, mirroring the project pill. Matters
// OR-compose (a document in any selected matter matches) — see docs/api.md.
const localMatters = ref<string[]>([...props.applied.matters])
watch(
  () => props.applied.matters,
  (next) => {
    localMatters.value = [...next]
  },
)
const matterModel = computed<string[]>({
  get: () => localMatters.value,
  set: (next) => {
    localMatters.value = next
    emitWith({ matters: next })
  },
})
const matterItems = computed<ChoiceItem[]>(() =>
  matters.value.map((m) => ({ value: m.slug, text: m.name })),
)

// Date range via two AppDateInputs.
const dateFromModel = computed<string | null>({
  get: () => props.applied.dateFrom || null,
  set: (value) => emitWith({ dateFrom: value ?? '' }),
})
const dateToModel = computed<string | null>({
  get: () => props.applied.dateTo || null,
  set: (value) => emitWith({ dateTo: value ?? '' }),
})

// --- Pill value labels -----------------------------------------------------

const kindLabel = computed(
  () => kinds.value.find((k) => k.slug === props.applied.kind)?.name ?? props.applied.kind,
)
const senderLabel = computed(
  () =>
    senders.value.find((s) => String(s.id) === props.applied.senderId)?.name ??
    props.applied.senderId,
)
const recipientLabel = computed(
  () =>
    recipients.value.find((r) => String(r.id) === props.applied.recipientId)?.name ??
    props.applied.recipientId,
)
const tagPillLabel = computed(() => {
  const n = props.applied.tags.length
  if (!n) return ''
  const first = tags.value.find((t) => t.slug === props.applied.tags[0])?.name ?? props.applied.tags[0]
  return n > 1 ? `${first} +${n - 1}` : first
})
const projectPillLabel = computed(() => {
  const n = props.applied.projects.length
  if (!n) return ''
  const first =
    projects.value.find((p) => p.slug === props.applied.projects[0])?.name ??
    props.applied.projects[0]
  return n > 1 ? `${first} +${n - 1}` : first
})
const matterPillLabel = computed(() => {
  const n = props.applied.matters.length
  if (!n) return ''
  const first =
    matters.value.find((m) => m.slug === props.applied.matters[0])?.name ??
    props.applied.matters[0]
  return n > 1 ? `${first} +${n - 1}` : first
})
const dateActive = computed(() => Boolean(props.applied.dateFrom || props.applied.dateTo))
const moreActive = computed(() => Boolean(props.applied.language || props.applied.status))
const languageName = (value: string): string =>
  DOCUMENT_LANGUAGES.find((l) => l.value === value)?.text ?? value
const statusName = (value: string): string =>
  DOCUMENT_STATUSES.find((s) => s.value === value)?.text ?? value

// --- Active-filter chips ---------------------------------------------------

interface Chip {
  key: string
  label: string
  remove: () => void
}

const REVIEW_NAMES: Record<string, string> = {
  needs_review: 'Needs review',
  unreviewed: 'Not reviewed',
  verified: 'Verified',
}

const chips = computed<Chip[]>(() => {
  const a = props.applied
  const out: Chip[] = []
  if (a.q) out.push({ key: 'q', label: `"${a.q}"`, remove: () => clearSearch() })
  if (a.kind)
    out.push({ key: 'kind', label: `Kind: ${kindLabel.value}`, remove: () => emitWith({ kind: '' }) })
  if (a.senderId)
    out.push({
      key: 'sender',
      label: `Sender: ${senderLabel.value}`,
      remove: () => emitWith({ senderId: '' }),
    })
  if (a.recipientId)
    out.push({
      key: 'recipient',
      label: `Recipient: ${recipientLabel.value}`,
      remove: () => emitWith({ recipientId: '' }),
    })
  for (const slug of a.projects) {
    const name = projects.value.find((p) => p.slug === slug)?.name ?? slug
    out.push({
      key: `project-${slug}`,
      label: `Project: ${name}`,
      remove: () => emitWith({ projects: a.projects.filter((s) => s !== slug) }),
    })
  }
  for (const slug of a.matters) {
    const name = matters.value.find((m) => m.slug === slug)?.name ?? slug
    out.push({
      key: `matter-${slug}`,
      label: `Matter: ${name}`,
      remove: () => emitWith({ matters: a.matters.filter((s) => s !== slug) }),
    })
  }
  for (const slug of a.tags) {
    const name = tags.value.find((t) => t.slug === slug)?.name ?? slug
    out.push({
      key: `tag-${slug}`,
      label: `Tag: ${name}`,
      remove: () => emitWith({ tags: a.tags.filter((s) => s !== slug) }),
    })
  }
  for (const [facetKey, valueKey] of Object.entries(a.facets)) {
    const facet = facets.value.find((f) => f.key === facetKey)
    const value = facet?.values.find((v) => v.key === valueKey)
    const name = `${facet?.label ?? facetKey}: ${value?.label ?? valueKey}`
    const rest = Object.fromEntries(Object.entries(a.facets).filter(([key]) => key !== facetKey))
    out.push({
      key: `facet-${facetKey}`,
      label: name,
      remove: () => emitWith({ facets: rest }),
    })
  }
  if (a.language)
    out.push({
      key: 'language',
      label: `Language: ${languageName(a.language)}`,
      remove: () => emitWith({ language: '' as DocumentLanguage }),
    })
  if (a.status)
    out.push({
      key: 'status',
      label: `Status: ${statusName(a.status)}`,
      remove: () => emitWith({ status: '' as DocumentStatus }),
    })
  if (a.review)
    out.push({
      key: 'review',
      label: `Review: ${REVIEW_NAMES[a.review] ?? a.review}`,
      remove: () => emitWith({ review: '' }),
    })
  if (a.dateFrom)
    out.push({
      key: 'date-from',
      label: `From ${a.dateFrom}`,
      remove: () => emitWith({ dateFrom: '' }),
    })
  if (a.dateTo)
    out.push({ key: 'date-to', label: `To ${a.dateTo}`, remove: () => emitWith({ dateTo: '' }) })
  return out
})

const languageOptions = DOCUMENT_LANGUAGES
const statusOptions = DOCUMENT_STATUSES
</script>

<template>
  <div class="mb-5" data-testid="document-filter-bar">
    <!-- Search and Options: all there is until the filters are asked for. -->
    <div class="flex max-w-2xl items-center gap-2">
      <div class="relative min-w-0 flex-1">
        <svg
          class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-secondary"
          viewBox="0 0 16 16"
          fill="currentColor"
          aria-hidden="true"
        >
          <path
            d="M7 14c-3.86 0-7-3.14-7-7s3.14-7 7-7 7 3.14 7 7-3.14 7-7 7ZM7 2C4.243 2 2 4.243 2 7s2.243 5 5 5 5-2.243 5-5-2.243-5-5-5Z"
          />
          <path
            d="M15.707 14.293 13.314 11.9a8.019 8.019 0 0 1-1.414 1.414l2.393 2.393a.997.997 0 0 0 1.414 0 .999.999 0 0 0 0-1.414Z"
          />
        </svg>
        <input
          v-model="searchText"
          data-testid="filter-search"
          type="search"
          inputmode="search"
          :spellcheck="false"
          placeholder="Search documents…"
          aria-label="Search documents"
          class="form-input w-full pl-9 pr-9"
          @focus="panelOpen = true"
          @input="onSearchInput"
          @keydown.enter.prevent="onSearchEnter"
        />
        <button
          v-if="searchText"
          type="button"
          data-testid="filter-search-clear"
          class="absolute right-2 top-1/2 -translate-y-1/2 rounded-sm p-1 text-ink-secondary hover:text-ink"
          aria-label="Clear search"
          @click="clearSearch"
        >
          ✕
        </button>
      </div>
      <button
        type="button"
        data-testid="filter-options"
        aria-controls="filter-panel"
        :aria-expanded="panelOpen"
        class="btn shrink-0 border-control-border text-ink hover:bg-tile"
        :class="panelOpen ? 'bg-tile' : 'bg-panel'"
        @click="togglePanel"
      >
        <svg
          class="h-4 w-4"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          aria-hidden="true"
        >
          <path d="M4 7h9M19 7h1M4 17h1M11 17h9" />
          <circle cx="16" cy="7" r="2.5" />
          <circle cx="8" cy="17" r="2.5" />
        </svg>
        <span class="ml-1.5">Options</span>
        <svg
          class="ml-1.5 h-3 w-3 fill-current opacity-70 transition-transform motion-reduce:transition-none"
          :class="{ 'rotate-180': panelOpen }"
          viewBox="0 0 12 12"
          aria-hidden="true"
        >
          <path d="M5.9 11.4L.5 6l1.4-1.4 4 4 4-4L11.3 6z" />
        </svg>
      </button>
    </div>

    <div
      v-show="panelOpen"
      id="filter-panel"
      role="group"
      aria-label="Filters"
      class="card mt-3 grid grid-cols-1 gap-4 p-4 sm:px-5"
      data-testid="filter-panel"
    >
      <div class="min-w-0">
        <p class="mb-1.5 text-[13px] font-semibold text-ink-secondary">Filter by</p>
        <!-- Pills; wrap onto multiple rows on narrow screens -->
        <div
          id="filter-pills"
          data-testid="filter-pills"
          class="flex flex-wrap items-center gap-2"
        >
          <FilterPill
            data-testid="pill-kind"
            label="Kind"
            :active="Boolean(applied.kind)"
            :value-label="kindLabel"
            :open="pillOpen('kind')"
            @update:open="setPillOpen('kind', $event)"
          >
            <ul class="max-h-64 overflow-auto text-sm">
              <li>
                <button
                  type="button"
                  data-testid="kind-option-any"
                  class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                  @click="selectKind('')"
                >
                  All kinds
                </button>
              </li>
              <li v-for="k in kinds" :key="k.slug">
                <button
                  type="button"
                  :data-testid="`kind-option-${k.slug}`"
                  class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                  :class="{ 'font-semibold text-brand': applied.kind === k.slug }"
                  @click="selectKind(k.slug)"
                >
                  {{ k.name }}
                </button>
              </li>
            </ul>
          </FilterPill>

          <FilterPill
            data-testid="pill-sender"
            label="Sender"
            :active="Boolean(applied.senderId)"
            :value-label="senderLabel"
            :open="pillOpen('sender')"
            @update:open="setPillOpen('sender', $event)"
          >
            <ul class="max-h-64 overflow-auto text-sm">
              <li>
                <button
                  type="button"
                  data-testid="sender-option-any"
                  class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                  @click="selectSender('')"
                >
                  All senders
                </button>
              </li>
              <li v-for="s in senders" :key="s.id">
                <button
                  type="button"
                  :data-testid="`sender-option-${s.id}`"
                  class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                  :class="{ 'font-semibold text-brand': applied.senderId === String(s.id) }"
                  @click="selectSender(String(s.id))"
                >
                  {{ s.name }}
                </button>
              </li>
            </ul>
          </FilterPill>

          <FilterPill
            data-testid="pill-recipient"
            label="Recipient"
            :active="Boolean(applied.recipientId)"
            :value-label="recipientLabel"
            :open="pillOpen('recipient')"
            @update:open="setPillOpen('recipient', $event)"
          >
            <ul class="max-h-64 overflow-auto text-sm">
              <li>
                <button
                  type="button"
                  data-testid="recipient-option-any"
                  class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                  @click="selectRecipient('')"
                >
                  All recipients
                </button>
              </li>
              <li v-for="r in recipients" :key="r.id">
                <button
                  type="button"
                  :data-testid="`recipient-option-${r.id}`"
                  class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                  :class="{ 'font-semibold text-brand': applied.recipientId === String(r.id) }"
                  @click="selectRecipient(String(r.id))"
                >
                  {{ r.name }}
                </button>
              </li>
            </ul>
          </FilterPill>

          <FilterPill
            data-testid="pill-date"
            label="Date"
            :active="dateActive"
            :open="pillOpen('date')"
            @update:open="setPillOpen('date', $event)"
          >
            <div class="space-y-3">
              <AppDateInput id="filter-date-from" v-model="dateFromModel" legend="Dated from" />
              <AppDateInput id="filter-date-to" v-model="dateToModel" legend="Dated to" />
            </div>
          </FilterPill>

          <FilterPill
            data-testid="pill-tag"
            label="Tag"
            :active="Boolean(applied.tags.length)"
            :value-label="tagPillLabel"
            :open="pillOpen('tag')"
            @update:open="setPillOpen('tag', $event)"
          >
            <AppCheckboxes
              id="filter-tags"
              legend="Tags"
              legend-size="s"
              :items="tagItems"
              v-model="tagModel"
            />
          </FilterPill>

          <FilterPill
            data-testid="pill-project"
            label="Project"
            :active="Boolean(applied.projects.length)"
            :value-label="projectPillLabel"
            :open="pillOpen('project')"
            @update:open="setPillOpen('project', $event)"
          >
            <AppCheckboxes
              id="filter-projects"
              legend="Projects"
              legend-size="s"
              :items="projectItems"
              v-model="projectModel"
            />
          </FilterPill>

          <FilterPill
            data-testid="pill-matter"
            label="Matter"
            :active="Boolean(applied.matters.length)"
            :value-label="matterPillLabel"
            :open="pillOpen('matter')"
            @update:open="setPillOpen('matter', $event)"
          >
            <AppCheckboxes
              id="filter-matters"
              legend="Matters"
              legend-size="s"
              :items="matterItems"
              v-model="matterModel"
            />
          </FilterPill>

          <FilterPill
            data-testid="pill-more"
            label="More"
            :active="moreActive"
            :open="pillOpen('more')"
            @update:open="setPillOpen('more', $event)"
          >
            <div class="space-y-3 text-sm">
              <div>
                <p class="mb-1 font-semibold">Language</p>
                <ul>
                  <li>
                    <button
                      type="button"
                      data-testid="language-option-"
                      class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                      @click="selectLanguage('')"
                    >
                      Any language
                    </button>
                  </li>
                  <li v-for="l in languageOptions" :key="l.value">
                    <button
                      type="button"
                      :data-testid="`language-option-${l.value}`"
                      class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                      :class="{ 'font-semibold text-brand': applied.language === l.value }"
                      @click="selectLanguage(l.value)"
                    >
                      {{ l.text }}
                    </button>
                  </li>
                </ul>
              </div>
              <div>
                <p class="mb-1 font-semibold">Status</p>
                <ul>
                  <li>
                    <button
                      type="button"
                      data-testid="status-option-"
                      class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                      @click="selectStatus('')"
                    >
                      Any status
                    </button>
                  </li>
                  <li v-for="s in statusOptions" :key="s.value">
                    <button
                      type="button"
                      :data-testid="`status-option-${s.value}`"
                      class="block w-full rounded-sm px-2 py-1 text-left hover:bg-tile"
                      :class="{ 'font-semibold text-brand': applied.status === s.value }"
                      @click="selectStatus(s.value)"
                    >
                      {{ s.text }}
                    </button>
                  </li>
                </ul>
              </div>
            </div>
          </FilterPill>
        </div>
      </div>

      <!-- Business-matter quick filters: one pill per matter that has documents,
           ordered most-numerous first. Each toggles its matter in the multi-select
           set — a document can be in several matters, so clicking a second pill
           keeps the first active; clicking an active pill removes just that one. -->
      <div v-if="matterFilters.length" class="min-w-0">
        <p class="mb-1.5 text-[13px] font-semibold text-ink-secondary">Matters</p>
        <div
          data-testid="matter-filters"
          class="no-scrollbar flex items-center gap-2 overflow-x-auto whitespace-nowrap pb-1"
        >
          <button
            v-for="m in matterFilters"
            :key="m.slug"
            type="button"
            :data-testid="`matter-filter-${m.slug}`"
            :aria-pressed="applied.matters.includes(m.slug)"
            class="inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-[13px] font-semibold transition-colors"
            :class="
              applied.matters.includes(m.slug)
                ? 'border-brand bg-brand-tint text-brand-on-tint'
                : 'border-control-border bg-panel text-ink hover:bg-tile'
            "
            @click="toggleMatter(m.slug)"
          >
            {{ m.name }}
            <span class="text-xs font-normal tabular-nums">{{ m.document_count }}</span>
          </button>
        </div>
      </div>

      <!-- Facet filters (controlled vocabulary): one select per facet that has
           values, in the mosaic `items-end gap-3` field-row pattern (§5,
           docs/frontend-view-principles.md). URL-driven like every other filter
           here — see the `onFacetChange` comment above. -->
      <FacetFilterBar :model-value="applied.facets" :facets="facets" @update:modelValue="onFacetChange" />
    </div>

    <!-- Active-filter chips -->
    <div v-if="chips.length" class="mt-3 flex flex-wrap items-center gap-2" data-testid="filter-chips">
      <span
        v-for="chip in chips"
        :key="chip.key"
        :data-testid="`chip-${chip.key}`"
        class="inline-flex items-center gap-1.5 rounded-full border border-brand bg-brand-tint px-3 py-1 text-[13px] font-semibold text-brand-on-tint"
      >
        {{ chip.label }}
        <button
          type="button"
          :data-testid="`chip-remove-${chip.key}`"
          class="font-normal"
          :aria-label="`Remove filter ${chip.label}`"
          @click="chip.remove()"
        >
          ✕
        </button>
      </span>
      <button
        type="button"
        data-testid="filter-clear-all"
        class="text-[13px] font-semibold text-brand hover:underline"
        @click="emit('clear')"
      >
        Clear all
      </button>
    </div>
  </div>
</template>
