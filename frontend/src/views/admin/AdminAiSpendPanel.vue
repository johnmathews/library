<script setup lang="ts">
/**
 * AI spend tab (the operator): this month's model spend of every household
 * against its cap, with a per-household cap change, and the evaluation
 * commands' spend (docs/api.md §1.26.6). Loads the first time its tab shows.
 */
import { computed, ref, watch } from 'vue'
import { AppBanner, AppButton } from '@/components/app'
import { ApiError } from '@/api/client'
import {
  getAdminAiUsage,
  setHouseholdAiCap,
  type AdminAiUsage,
  type HouseholdSpend,
} from '@/api/households'
import { formatAiSpend } from '@/utils/aiSpend'

const props = defineProps<{ active?: boolean }>()


const monthFormat = new Intl.DateTimeFormat('en-GB', { month: 'long', timeZone: 'UTC' })

const usage = ref<AdminAiUsage | null>(null)
const loading = ref(false)
const loadError = ref<string | null>(null)
let requested = false

async function load(): Promise<void> {
  loading.value = true
  loadError.value = null
  try {
    usage.value = await getAdminAiUsage()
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

/** "December" from "2026-12", read in UTC like the ledger. */
const monthName = computed(() => {
  if (!usage.value) return ''
  const [year, month] = usage.value.month.split('-').map(Number)
  return monthFormat.format(new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, 1)))
})

function householdName(row: HouseholdSpend): string {
  return row.name ?? 'Deleted household'
}

// ---- Changing a cap: one row at a time ----

const editingId = ref<number | null>(null)
const draft = ref('')
const savingId = ref<number | null>(null)
// The save running is "Use the default", so that button shows as working.
const savingDefault = ref(false)
const rowError = ref<Record<number, string>>({})

function clearError(id: number): void {
  const next = { ...rowError.value }
  delete next[id]
  rowError.value = next
}

function startEdit(row: HouseholdSpend): void {
  if (editingId.value !== null) clearError(editingId.value)
  editingId.value = row.household_id
  draft.value = String(row.cap_usd)
  clearError(row.household_id)
}

function cancelEdit(): void {
  if (editingId.value !== null) clearError(editingId.value)
  editingId.value = null
}

async function save(row: HouseholdSpend, cap: number | null): Promise<void> {
  const id = row.household_id
  clearError(id)
  savingId.value = id
  try {
    const updated = await setHouseholdAiCap(id, cap)
    if (usage.value) {
      usage.value = {
        ...usage.value,
        households: usage.value.households.map((h) => (h.household_id === id ? updated : h)),
      }
    }
    if (editingId.value === id) editingId.value = null
  } catch (error) {
    rowError.value = {
      ...rowError.value,
      [id]: error instanceof ApiError ? error.detail : "The cap wasn't saved. Try again.",
    }
  } finally {
    savingId.value = null
    savingDefault.value = false
  }
}

function onSave(row: HouseholdSpend): void {
  // A number input gives '' for anything it cannot read as a number.
  const text = String(draft.value).trim()
  const cap = Number(text)
  if (text === '' || !Number.isFinite(cap)) {
    rowError.value = { ...rowError.value, [row.household_id]: 'Enter the cap in US dollars, 0 or more.' }
    return
  }
  void save(row, cap)
}

function onUseDefault(row: HouseholdSpend): void {
  savingDefault.value = true
  void save(row, null)
}

const rowButton =
  'rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer'
</script>

<template>
  <p v-if="loading" data-testid="ai-spend-loading" class="text-ink-secondary">
    Loading AI spend…
  </p>
  <AppBanner
    v-else-if="loadError"
    variant="error"
    title="AI spend didn't load"
    data-testid="ai-spend-error"
  >
    {{ loadError }}
  </AppBanner>
  <section v-else-if="usage" class="card p-6 space-y-4" aria-labelledby="ai-spend-month">
    <div>
      <h2 id="ai-spend-month" class="text-base font-[650] text-ink">{{ monthName }}</h2>
      <p class="text-sm text-ink-secondary">
        Default cap {{ formatAiSpend(usage.default_cap_usd) }} a month.
      </p>
    </div>

    <div class="overflow-x-auto">
      <table class="w-full text-sm">
        <thead class="text-[13px] text-ink-secondary border-b border-line">
          <tr>
            <th scope="col" class="text-left font-semibold px-4 py-3">Household</th>
            <th scope="col" class="text-right font-semibold px-4 py-3">Spent</th>
            <th scope="col" class="text-right font-semibold px-4 py-3">Cap</th>
            <th scope="col" class="text-right font-semibold px-4 py-3">Left</th>
            <th scope="col" class="px-4 py-3"><span class="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody class="divide-y divide-line">
          <tr
            v-for="row in usage.households"
            :key="row.household_id"
            :data-testid="`ai-spend-row-${row.household_id}`"
            class="align-top"
          >
            <td class="px-4 py-3" :class="row.name === null ? 'text-ink-secondary' : 'text-ink font-medium'">
              {{ householdName(row) }}
            </td>
            <td class="px-4 py-3 text-right tabular-nums whitespace-nowrap text-ink">
              {{ formatAiSpend(row.settled_usd + row.reserved_usd) }}
            </td>
            <td class="px-4 py-3 text-right tabular-nums whitespace-nowrap text-ink">
              <form
                v-if="editingId === row.household_id"
                class="flex flex-col items-end gap-2"
                novalidate
                @submit.prevent="onSave(row)"
              >
                <label :for="`ai-cap-input-${row.household_id}`" class="sr-only">
                  Monthly cap of {{ householdName(row) }}, in US dollars
                </label>
                <input
                  :id="`ai-cap-input-${row.household_id}`"
                  v-model="draft"
                  type="number"
                  min="0"
                  step="0.5"
                  inputmode="decimal"
                  :data-testid="`ai-cap-input-${row.household_id}`"
                  :aria-describedby="rowError[row.household_id] ? `ai-cap-error-${row.household_id}` : undefined"
                  :aria-invalid="rowError[row.household_id] ? 'true' : undefined"
                  class="form-input w-28 text-right tabular-nums"
                />
                <div class="flex flex-wrap justify-end gap-2">
                  <AppButton
                    type="submit"
                    size="sm"
                    :data-testid="`ai-cap-save-${row.household_id}`"
                    :disabled="savingId === row.household_id"
                    :busy="savingId === row.household_id && !savingDefault"
                    busy-label="Saving…"
                  >
                    Save
                  </AppButton>
                  <AppButton
                    type="button"
                    size="sm"
                    variant="secondary"
                    :data-testid="`ai-cap-default-${row.household_id}`"
                    :disabled="savingId === row.household_id"
                    :busy="savingId === row.household_id && savingDefault"
                    busy-label="Saving…"
                    @click="onUseDefault(row)"
                  >
                    Use the default
                  </AppButton>
                  <AppButton
                    type="button"
                    size="sm"
                    variant="secondary"
                    :data-testid="`ai-cap-cancel-${row.household_id}`"
                    :disabled="savingId === row.household_id"
                    @click="cancelEdit"
                  >
                    Cancel
                  </AppButton>
                </div>
              </form>
              <template v-else>
                {{ formatAiSpend(row.cap_usd) }}
                <span v-if="row.cap_is_default" class="block text-[13px] text-ink-secondary">default</span>
              </template>
              <p
                v-if="rowError[row.household_id]"
                :id="`ai-cap-error-${row.household_id}`"
                :data-testid="`ai-cap-error-${row.household_id}`"
                role="alert"
                class="mt-1 text-xs text-error-ink whitespace-normal"
              >
                {{ rowError[row.household_id] }}
              </p>
            </td>
            <td class="px-4 py-3 text-right tabular-nums whitespace-nowrap text-ink">
              {{ formatAiSpend(row.remaining_usd) }}
            </td>
            <td class="px-4 py-3 text-right">
              <button
                v-if="row.name !== null && editingId !== row.household_id"
                type="button"
                :data-testid="`ai-cap-edit-${row.household_id}`"
                :aria-label="`Change the cap of ${row.name}`"
                :class="rowButton"
                @click="startEdit(row)"
              >
                Change cap
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <p data-testid="ai-spend-eval" class="text-sm text-ink-secondary">
      Evaluation commands: {{ formatAiSpend(usage.eval_usd) }} this month.
    </p>
  </section>
</template>
