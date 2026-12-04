<script setup lang="ts">
/**
 * Storage tab: the space the household's original files take and the
 * documents it holds, the trash included, each against its limit
 * (docs/api.md §1.26.9). Members and above see it, and nobody here changes
 * it: the operator sets the limits on Admin → Storage. A limit of 0 is none.
 * Loads the first time its tab shows.
 */
import { computed, ref, watch } from 'vue'
import { AppBanner } from '@/components/app'
import { getHouseholdStorage, type Household, type HouseholdStorage } from '@/api/households'
import { formatBytes } from '@/utils/byteSize'

const props = defineProps<{ household: Household; active?: boolean }>()

const storage = ref<HouseholdStorage | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
let requested = false

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    storage.value = await getHouseholdStorage()
  } catch {
    error.value = 'Check the connection, then reload the page.'
  } finally {
    loading.value = false
  }
}

watch(
  () => props.active,
  (active) => {
    if (!active || requested) return
    requested = true
    void load()
  },
  { immediate: true },
)

const count = new Intl.NumberFormat('en-GB')

/** One limit as the cards show it. */
interface Gauge {
  key: 'bytes' | 'documents'
  title: string
  description: string
  summary: string
  /** Share of the limit used, 0 to 100; null when there is no limit. */
  percent: number | null
  meterLabel: string
  /** What is left, or that the limit is reached; empty when there is no limit. */
  left: string
  limit: string
}

const REACHED = 'The limit is reached, so new documents are refused.'

function limitNote(max: number, isDefault: boolean): string {
  if (max > 0) return isDefault ? "The limit is the server's default." : 'The operator set this limit.'
  return isDefault ? "No limit. This is the server's default." : 'No limit. The operator set this.'
}

function share(used: number, max: number): number | null {
  if (max <= 0) return null
  return Math.min(100, Math.max(0, (used / max) * 100))
}

function documentsWord(n: number): string {
  return n === 1 ? 'document' : 'documents'
}

const gauges = computed<Gauge[]>(() => {
  const s = storage.value
  if (!s) return []
  const bytesLeft = s.max_bytes - s.used_bytes
  const documentsLeft = s.max_documents - s.documents
  return [
    {
      key: 'bytes',
      title: 'Space',
      description: 'The original files, the trash included.',
      summary:
        s.max_bytes > 0
          ? `${formatBytes(s.used_bytes)} of ${formatBytes(s.max_bytes)} used`
          : `${formatBytes(s.used_bytes)} used`,
      percent: share(s.used_bytes, s.max_bytes),
      meterLabel: 'of the space used',
      left: s.max_bytes > 0 ? (bytesLeft > 0 ? `${formatBytes(bytesLeft)} left.` : REACHED) : '',
      limit: limitNote(s.max_bytes, s.bytes_is_default),
    },
    {
      key: 'documents',
      title: 'Documents',
      description: 'Every document, the trash included.',
      summary:
        s.max_documents > 0
          ? `${count.format(s.documents)} of ${count.format(s.max_documents)} ${documentsWord(s.max_documents)}`
          : `${count.format(s.documents)} ${documentsWord(s.documents)}`,
      percent: share(s.documents, s.max_documents),
      meterLabel: 'of the document limit used',
      left: s.max_documents > 0 ? (documentsLeft > 0 ? `${count.format(documentsLeft)} left.` : REACHED) : '',
      limit: limitNote(s.max_documents, s.documents_is_default),
    },
  ]
})
</script>

<template>
  <p v-if="loading" data-testid="storage-loading" class="text-ink-secondary">Loading storage…</p>
  <AppBanner v-else-if="error" variant="error" title="Storage didn't load" data-testid="storage-error">
    {{ error }}
  </AppBanner>
  <div v-else-if="storage" class="space-y-4">
    <div class="grid grid-cols-1 items-start gap-4 sm:grid-cols-2">
      <section
        v-for="g in gauges"
        :key="g.key"
        class="card space-y-3 p-5"
        :aria-labelledby="`storage-${g.key}-title`"
        :data-testid="`storage-${g.key}-card`"
      >
        <div>
          <h2 :id="`storage-${g.key}-title`" class="text-base font-[650] text-ink">{{ g.title }}</h2>
          <p class="text-sm text-ink-secondary">{{ g.description }}</p>
        </div>
        <p :data-testid="`storage-${g.key}-summary`" class="text-xl font-[650] tabular-nums text-ink">{{ g.summary }}</p>
        <div
          v-if="g.percent !== null"
          :data-testid="`storage-${g.key}-meter`"
          role="meter"
          aria-valuemin="0"
          aria-valuemax="100"
          :aria-valuenow="Math.round(g.percent)"
          :aria-label="`${Math.round(g.percent)}% ${g.meterLabel}`"
          class="h-2 overflow-hidden rounded-full bg-tile"
        >
          <span class="block h-full rounded-full bg-brand" :style="{ width: `${g.percent}%` }" />
        </div>
        <div class="space-y-1 text-sm text-ink-secondary">
          <p v-if="g.left" :data-testid="`storage-${g.key}-left`">{{ g.left }}</p>
          <p :data-testid="`storage-${g.key}-limit`">{{ g.limit }}</p>
        </div>
      </section>
    </div>
    <p data-testid="storage-who-sets" class="text-sm text-ink-secondary">
      Only the person who runs this Library can change the limits.
    </p>
  </div>
</template>
