<script setup lang="ts">
/**
 * Export and delete tab (owners): start an export of the household and
 * download it when ready (docs/api.md §1.26.4), or erase the household for
 * good (§1.26.5). Loads the first time its tab shows. While an export is
 * pending or running it is polled every 3 seconds, only while the tab shows.
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { AppBanner, AppButton, AppInput } from '@/components/app'
import { ApiError } from '@/api/client'
import {
  eraseHousehold,
  exportDownloadUrl,
  getExport,
  listExports,
  startExport,
  type Household,
  type HouseholdExport,
} from '@/api/households'
import { hardNavigate } from '@/utils/hardNavigate'

const props = defineProps<{ household: Household; active?: boolean }>()

const POLL_MS = 3000

const startedFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
const shortDateFormat = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' })

function formatStarted(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : startedFormat.format(date)
}

/** "412 MB", "3.1 GB": decimal units, one decimal below 10. */
function formatSize(bytes: number | null): string {
  if (bytes === null) return ''
  if (bytes < 1000) return `${bytes} ${bytes === 1 ? 'byte' : 'bytes'}`
  const units = ['KB', 'MB', 'GB', 'TB']
  let value = bytes / 1000
  let unit = 0
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000
    unit += 1
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`
}

function isExpired(row: HouseholdExport): boolean {
  return row.expires_at !== null && new Date(row.expires_at).getTime() <= Date.now()
}

function canDownload(row: HouseholdExport): boolean {
  return row.status === 'ready' && !isExpired(row)
}

function statusText(row: HouseholdExport): string {
  switch (row.status) {
    case 'pending':
      return 'Waiting to start'
    case 'running':
      return 'Preparing'
    case 'failed':
      return 'Failed'
    case 'ready':
      if (isExpired(row)) return 'Expired'
      return row.expires_at ? `Ready, until ${shortDateFormat.format(new Date(row.expires_at))}` : 'Ready'
  }
  return row.status
}

// ---- Exports ----

const exports = ref<HouseholdExport[]>([])
const loading = ref(false)
const loadError = ref<string | null>(null)
const starting = ref(false)
const startError = ref<string | null>(null)
/** A refusal while polling (a 4xx other than 404): asking again cannot help, so polling stops. */
const pollError = ref<string | null>(null)
let requested = false
let unmounted = false
let timer: ReturnType<typeof setTimeout> | null = null

const unsettled = computed(() =>
  exports.value.filter((row) => row.status === 'pending' || row.status === 'running'),
)

function stopPolling(): void {
  if (timer !== null) clearTimeout(timer)
  timer = null
}

function schedulePoll(): void {
  stopPolling()
  if (unmounted || !props.active || pollError.value || unsettled.value.length === 0) return
  timer = setTimeout(() => void poll(), POLL_MS)
}

function replaceRow(updated: HouseholdExport): void {
  exports.value = exports.value.map((row) => (row.id === updated.id ? updated : row))
}

async function poll(): Promise<void> {
  timer = null
  const ids = unsettled.value.map((row) => row.id)
  const answers = await Promise.allSettled(ids.map((id) => getExport(id)))
  if (unmounted) return
  answers.forEach((answer, i) => {
    if (answer.status === 'fulfilled') {
      replaceRow(answer.value)
    } else if (answer.reason instanceof ApiError && answer.reason.status === 404) {
      // Gone (expired and cleaned up): nothing left to show.
      exports.value = exports.value.filter((row) => row.id !== ids[i])
    } else if (answer.reason instanceof ApiError && answer.reason.status >= 400 && answer.reason.status < 500) {
      pollError.value = answer.reason.detail || "The export's progress didn't load. Reload the page."
    }
    // Any other failure (network, 5xx): try again on the next tick.
  })
  schedulePoll()
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = null
  try {
    exports.value = await listExports()
  } catch {
    loadError.value = 'Check the connection, then reload the page.'
  } finally {
    loading.value = false
  }
  schedulePoll()
}

async function onStart(): Promise<void> {
  if (starting.value) return
  starting.value = true
  startError.value = null
  try {
    const created = await startExport()
    exports.value = [created, ...exports.value.filter((row) => row.id !== created.id)]
    schedulePoll()
  } catch (error) {
    startError.value =
      error instanceof ApiError && error.status < 500 && error.detail
        ? error.detail
        : "The export didn't start. Try again."
  } finally {
    starting.value = false
  }
}

watch(
  () => props.active,
  (active) => {
    if (!active) {
      stopPolling()
      return
    }
    if (!requested) {
      requested = true
      void load()
      return
    }
    schedulePoll()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  unmounted = true
  stopPolling()
})

// ---- Erase ----

const eraseName = ref('')
const erasing = ref(false)
const eraseError = ref<string | null>(null)

async function onErase(): Promise<void> {
  if (erasing.value) return
  eraseError.value = null
  if (eraseName.value !== props.household.name) {
    eraseError.value = `Type the household's name exactly as shown: ${props.household.name}`
    return
  }
  erasing.value = true
  try {
    await eraseHousehold(eraseName.value)
    // The household is gone: load a fresh page, which lands in another (D13).
    hardNavigate('/')
  } catch (error) {
    eraseError.value =
      error instanceof ApiError && error.status < 500 && error.detail
        ? error.detail
        : "The household wasn't deleted. Try again."
    erasing.value = false
  }
}
</script>

<template>
  <div class="space-y-4">
    <section class="card p-5 space-y-3" aria-labelledby="export-title">
      <h2 id="export-title" class="text-base font-[650] text-ink">Export {{ household.name }}</h2>
      <p class="text-sm text-ink-secondary">
        A zip of every document, file and setting in {{ household.name }}, for you to keep or move
        elsewhere. It is ready in a few minutes and kept for 7 days.
      </p>
      <div>
        <AppButton
          type="button"
          data-testid="export-start"
          :disabled="loading"
          :busy="starting"
          busy-label="Starting the export…"
          @click="onStart"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 20 20"
            fill="currentColor"
            class="h-4 w-4 mr-1.5"
            aria-hidden="true"
          >
            <path
              d="M10.75 2.75a.75.75 0 0 0-1.5 0v8.614L6.295 8.235a.75.75 0 1 0-1.09 1.03l4.25 4.5a.75.75 0 0 0 1.09 0l4.25-4.5a.75.75 0 0 0-1.09-1.03l-2.955 3.129V2.75Z"
            />
            <path
              d="M3.5 12.75a.75.75 0 0 0-1.5 0v2.5A2.75 2.75 0 0 0 4.75 18h10.5A2.75 2.75 0 0 0 18 15.25v-2.5a.75.75 0 0 0-1.5 0v2.5c0 .69-.56 1.25-1.25 1.25H4.75c-.69 0-1.25-.56-1.25-1.25v-2.5Z"
            />
          </svg>
          Start an export
        </AppButton>
      </div>
      <p v-if="startError" data-testid="export-error" role="alert" class="text-sm text-error-ink">
        {{ startError }}
      </p>

      <p v-if="pollError" data-testid="export-poll-error" role="alert" class="text-sm text-error-ink">{{ pollError }}</p>

      <p v-if="loading" data-testid="export-loading" class="text-sm text-ink-secondary">
        Loading exports…
      </p>
      <AppBanner
        v-else-if="loadError"
        variant="error"
        title="Exports didn't load"
        data-testid="export-load-error"
      >
        {{ loadError }}
      </AppBanner>
      <div v-else-if="exports.length > 0" class="overflow-x-auto">
        <table class="w-full text-sm">
          <thead class="text-[13px] text-ink-secondary border-b border-line">
            <tr>
              <th scope="col" class="text-left font-semibold pb-2 pr-3">Started</th>
              <th scope="col" class="text-left font-semibold pb-2 px-3">Status</th>
              <th scope="col" class="text-right font-semibold pb-2 px-3">Size</th>
              <th scope="col" class="pb-2 pl-3"><span class="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-for="row in exports" :key="row.id" :data-testid="`export-row-${row.id}`">
              <td class="py-2.5 pr-3 text-ink-secondary tabular-nums whitespace-nowrap">
                {{ formatStarted(row.created_at) }}
              </td>
              <td class="py-2.5 px-3 text-ink">
                {{ statusText(row) }}
                <span v-if="row.status === 'failed' && row.error" class="block text-[13px] text-ink-secondary">
                  {{ row.error }}
                </span>
              </td>
              <td class="py-2.5 px-3 text-right tabular-nums whitespace-nowrap text-ink">
                {{ formatSize(row.size_bytes) }}
              </td>
              <td class="py-2.5 pl-3 text-right">
                <a
                  v-if="canDownload(row)"
                  :href="exportDownloadUrl(row.id)"
                  download
                  :data-testid="`export-download-${row.id}`"
                  :aria-label="`Download the export started ${formatStarted(row.created_at)}`"
                  class="btn-sm bg-panel border-control-border text-ink hover:bg-tile"
                >Download</a>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="card p-5 space-y-3" aria-labelledby="erase-title">
      <h2 id="erase-title" class="text-base font-[650] text-error-ink">Delete {{ household.name }}</h2>
      <p class="text-sm text-ink-secondary">
        Deletes every document, file and member of {{ household.name }} for good. It cannot be
        undone. Export it first if you may want it back.
      </p>
      <form class="flex flex-wrap items-end gap-3" novalidate @submit.prevent="onErase">
        <AppInput
          id="erase-name"
          v-model="eraseName"
          class="flex-[1_1_220px]"
          :label="`Type ${household.name} to confirm`"
          testid="erase-name"
          autocomplete="off"
          :spellcheck="false"
        />
        <button
          type="submit"
          data-testid="erase-submit"
          :disabled="erasing"
          class="btn bg-panel border-error-ink text-error-ink hover:bg-tile disabled:opacity-60"
        >
          Delete household
        </button>
      </form>
      <p v-if="eraseError" data-testid="erase-error" role="alert" class="text-sm text-error-ink">
        {{ eraseError }}
      </p>
    </section>
  </div>
</template>
