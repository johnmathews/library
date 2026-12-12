<script setup lang="ts">
/**
 * Storage tab (the operator): every household's space and documents, the
 * trash included, against its limits, with a per-household change
 * (docs/api.md §1.26.9). The space limit is entered in GB and sent in bytes
 * (decimal, as the API documents it). `0` is no limit, and "Use the defaults"
 * sends `null` for both. A limit that is the default and is left as it was
 * stays on the default. Lowering a limit removes nothing: the household's
 * next new document is refused. Loads the first time its tab shows.
 */
import { ref, watch } from 'vue'
import { AppBanner, AppButton } from '@/components/app'
import { ApiError } from '@/api/client'
import {
  getAdminStorage,
  setHouseholdStorageQuota,
  type AdminStorage,
  type HouseholdStorage,
} from '@/api/households'
import { BYTES_PER_GB, formatBytes, gbFromBytes } from '@/utils/byteSize'

const props = defineProps<{ active?: boolean }>()

const storage = ref<AdminStorage | null>(null)
const loading = ref(false)
const loadError = ref<string | null>(null)
let requested = false

async function load(): Promise<void> {
  loading.value = true
  loadError.value = null
  try {
    storage.value = await getAdminStorage()
  } catch {
    loadError.value = 'Check the connection, then reload the page.'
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

function householdName(row: HouseholdStorage): string {
  return row.name ?? 'Deleted household'
}

function spaceText(row: HouseholdStorage): string {
  const used = formatBytes(row.used_bytes)
  return row.max_bytes > 0 ? `${used} of ${formatBytes(row.max_bytes)}` : `${used}, no limit`
}

function documentsText(row: HouseholdStorage): string {
  const used = count.format(row.documents)
  return row.max_documents > 0 ? `${used} of ${count.format(row.max_documents)}` : `${used}, no limit`
}

function defaultsText(s: AdminStorage): string {
  const space = s.default_max_bytes > 0 ? formatBytes(s.default_max_bytes) : 'no space limit'
  const documents =
    s.default_max_documents > 0
      ? `${count.format(s.default_max_documents)} ${s.default_max_documents === 1 ? 'document' : 'documents'}`
      : 'no document limit'
  return `Default limits: ${space} and ${documents} a household.`
}

// ---- Changing the limits: one household at a time ----

const editingId = ref<number | null>(null)
const draftGb = ref('')
const draftDocuments = ref('')
/** The drafts as the editor opened, to tell a default left alone from one set. */
let openedGb = ''
let openedDocuments = ''
const savingId = ref<number | null>(null)
// The save running is "Use the defaults", so that button shows as working.
const savingDefault = ref(false)
const rowError = ref<Record<number, string>>({})

function clearError(id: number): void {
  const next = { ...rowError.value }
  delete next[id]
  rowError.value = next
}

function setError(id: number, message: string): void {
  rowError.value = { ...rowError.value, [id]: message }
}

function startEdit(row: HouseholdStorage): void {
  if (editingId.value !== null) clearError(editingId.value)
  editingId.value = row.household_id
  openedGb = gbFromBytes(row.max_bytes)
  openedDocuments = String(row.max_documents)
  draftGb.value = openedGb
  draftDocuments.value = openedDocuments
  clearError(row.household_id)
}

function cancelEdit(): void {
  if (editingId.value !== null) clearError(editingId.value)
  editingId.value = null
}

async function save(
  row: HouseholdStorage,
  limits: { storage_quota_bytes: number | null; document_quota: number | null },
): Promise<void> {
  const id = row.household_id
  clearError(id)
  savingId.value = id
  try {
    const updated = await setHouseholdStorageQuota(id, limits)
    if (storage.value) {
      storage.value = {
        ...storage.value,
        households: storage.value.households.map((h) =>
          h.household_id === id ? { ...updated, name: updated.name === undefined ? h.name : updated.name } : h,
        ),
      }
    }
    if (editingId.value === id) editingId.value = null
  } catch (error) {
    setError(id, error instanceof ApiError ? error.detail : "The limits weren't saved. Try again.")
  } finally {
    savingId.value = null
    savingDefault.value = false
  }
}

function onSave(row: HouseholdStorage): void {
  const id = row.household_id
  // A number input gives '' (or the raw text) for anything it cannot read as a number.
  const gbText = String(draftGb.value).trim()
  const documentsText = String(draftDocuments.value).trim()
  const gb = Number(gbText)
  const documents = Number(documentsText)
  if (gbText === '' || !Number.isFinite(gb) || gb < 0) {
    setError(id, 'Enter the space limit in GB, 0 or more.')
    return
  }
  if (documentsText === '' || !Number.isInteger(documents) || documents < 0) {
    setError(id, 'Enter the document limit as a whole number, 0 or more.')
    return
  }
  void save(row, {
    storage_quota_bytes: row.bytes_is_default && gbText === openedGb ? null : Math.round(gb * BYTES_PER_GB),
    document_quota: row.documents_is_default && documentsText === openedDocuments ? null : documents,
  })
}

function onUseDefaults(row: HouseholdStorage): void {
  savingDefault.value = true
  void save(row, { storage_quota_bytes: null, document_quota: null })
}

const rowButton =
  'rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer'
</script>

<template>
  <p v-if="loading" data-testid="admin-storage-loading" class="text-ink-secondary">Loading storage…</p>
  <AppBanner v-else-if="loadError" variant="error" title="Storage didn't load" data-testid="admin-storage-load-error">
    {{ loadError }}
  </AppBanner>
  <section v-else-if="storage" class="card space-y-4 p-6" aria-labelledby="admin-storage-title">
    <div>
      <h2 id="admin-storage-title" class="text-base font-[650] text-ink">Storage</h2>
      <p class="text-sm text-ink-secondary">
        Each household's original files and documents, the trash included.
      </p>
      <p data-testid="admin-storage-defaults" class="text-sm text-ink-secondary">{{ defaultsText(storage) }}</p>
    </div>

    <div class="overflow-x-auto">
      <table class="w-full text-sm">
        <thead class="border-b border-line text-[13px] text-ink-secondary">
          <tr>
            <th scope="col" class="px-4 py-3 text-left font-semibold">Household</th>
            <th scope="col" class="px-4 py-3 text-right font-semibold">Space</th>
            <th scope="col" class="px-4 py-3 text-right font-semibold">Documents</th>
            <th scope="col" class="px-4 py-3"><span class="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody class="divide-y divide-line">
          <template v-for="row in storage.households" :key="row.household_id">
            <tr :data-testid="`admin-storage-row-${row.household_id}`" class="align-top">
              <td class="px-4 py-3" :class="row.name === null ? 'text-ink-secondary' : 'font-medium text-ink'">
                {{ householdName(row) }}
              </td>
              <td class="whitespace-nowrap px-4 py-3 text-right tabular-nums text-ink">
                {{ spaceText(row) }}
                <span v-if="row.bytes_is_default" class="block text-[13px] text-ink-secondary">default</span>
              </td>
              <td class="whitespace-nowrap px-4 py-3 text-right tabular-nums text-ink">
                {{ documentsText(row) }}
                <span v-if="row.documents_is_default" class="block text-[13px] text-ink-secondary">default</span>
              </td>
              <td class="px-4 py-3 text-right">
                <button
                  v-if="row.name !== null && editingId !== row.household_id"
                  type="button"
                  :data-testid="`admin-storage-edit-${row.household_id}`"
                  :aria-label="`Change the limits of ${row.name}`"
                  :class="rowButton"
                  @click="startEdit(row)"
                >
                  Change limits
                </button>
              </td>
            </tr>
            <tr v-if="editingId === row.household_id" :data-testid="`admin-storage-edit-row-${row.household_id}`">
              <td colspan="4" class="px-4 py-3">
                <form
                  class="space-y-3"
                  novalidate
                  :data-testid="`admin-storage-edit-form-${row.household_id}`"
                  @submit.prevent="onSave(row)"
                >
                  <div class="flex flex-wrap items-end gap-3">
                    <div>
                      <label
                        :for="`admin-storage-bytes-${row.household_id}`"
                        class="mb-1 block text-sm font-medium text-ink"
                      >
                        Space limit, in GB<span class="sr-only"> for {{ householdName(row) }}</span>
                      </label>
                      <input
                        :id="`admin-storage-bytes-${row.household_id}`"
                        v-model="draftGb"
                        type="number"
                        min="0"
                        step="any"
                        inputmode="decimal"
                        :data-testid="`admin-storage-bytes-input-${row.household_id}`"
                        :aria-describedby="`admin-storage-hint-${row.household_id}${rowError[row.household_id] ? ` admin-storage-error-${row.household_id}` : ''}`"
                        :aria-invalid="rowError[row.household_id] ? 'true' : undefined"
                        class="form-input w-32 text-right tabular-nums"
                      />
                    </div>
                    <div>
                      <label
                        :for="`admin-storage-documents-${row.household_id}`"
                        class="mb-1 block text-sm font-medium text-ink"
                      >
                        Document limit<span class="sr-only"> for {{ householdName(row) }}</span>
                      </label>
                      <input
                        :id="`admin-storage-documents-${row.household_id}`"
                        v-model="draftDocuments"
                        type="number"
                        min="0"
                        step="1"
                        inputmode="numeric"
                        :data-testid="`admin-storage-documents-input-${row.household_id}`"
                        :aria-describedby="`admin-storage-hint-${row.household_id}${rowError[row.household_id] ? ` admin-storage-error-${row.household_id}` : ''}`"
                        :aria-invalid="rowError[row.household_id] ? 'true' : undefined"
                        class="form-input w-32 text-right tabular-nums"
                      />
                    </div>
                  </div>
                  <p :id="`admin-storage-hint-${row.household_id}`" class="text-[13px] text-ink-secondary">
                    0 is no limit. Lowering a limit below what the household holds removes nothing. Its next new
                    document is refused.
                  </p>
                  <p
                    v-if="rowError[row.household_id]"
                    :id="`admin-storage-error-${row.household_id}`"
                    :data-testid="`admin-storage-error-${row.household_id}`"
                    role="alert"
                    class="text-xs text-error-ink"
                  >
                    {{ rowError[row.household_id] }}
                  </p>
                  <div class="flex flex-wrap gap-2">
                    <AppButton
                      type="submit"
                      size="sm"
                      :data-testid="`admin-storage-save-${row.household_id}`"
                      :disabled="savingId === row.household_id"
                      :busy="savingId === row.household_id && !savingDefault"
                      busy-label="Saving…"
                    >
                      Save limits
                    </AppButton>
                    <AppButton
                      type="button"
                      size="sm"
                      variant="secondary"
                      :data-testid="`admin-storage-default-${row.household_id}`"
                      :disabled="savingId === row.household_id"
                      :busy="savingId === row.household_id && savingDefault"
                      busy-label="Saving…"
                      @click="onUseDefaults(row)"
                    >
                      Use the defaults
                    </AppButton>
                    <AppButton
                      type="button"
                      size="sm"
                      variant="secondary"
                      :data-testid="`admin-storage-cancel-${row.household_id}`"
                      :disabled="savingId === row.household_id"
                      @click="cancelEdit"
                    >
                      Cancel
                    </AppButton>
                  </div>
                </form>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
  </section>
</template>
