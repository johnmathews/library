<script setup lang="ts" generic="T extends TaxonomyRow">
/**
 * Shared CRUD card for a taxonomy entity (senders / recipients / kinds),
 * driven by a {@link TaxonomyDescriptor}. Owns list load, per-row pending/error
 * state, create, rename (branching on `descriptor.hasMerge`) and delete-with-
 * reassign. A descriptor with `hint` (kinds) also gets a hint field in the add
 * and edit forms and shows each row's hint under its name. Loads lazily: the parent flips `active` true when the Metadata tab
 * opens and this panel fetches on the first false→true transition.
 */
import { ref, watch, type Ref } from 'vue'
import { AppBadge, AppButton, AppInput, AppSelect, AppTextarea } from '@/components/app'
import type { SelectItem } from '@/components/app'
import { ApiError, isHouseholdChanged } from '@/api/client'
import { refreshTaxonomyOptions } from '@/composables/taxonomyOptions'
import type {
  TaxonomyDescriptor,
  TaxonomyKey,
  TaxonomyMergeTarget,
  TaxonomyRow,
} from './taxonomyCrud'

const props = defineProps<{
  descriptor: TaxonomyDescriptor<T>
  active: boolean
}>()

const cardClass = 'card p-6'

const items = ref<T[]>([]) as Ref<T[]>
const loading = ref(false)
const loaded = ref(false)
const error = ref<string | null>(null)
// Per-row action state, keyed by the row key (id or slug).
const pendingKeys = ref<Set<TaxonomyKey>>(new Set())
const rowError = ref<Record<string, string>>({})
// Inline rename state: at most one row in edit mode at a time.
const renameKey = ref<TaxonomyKey | null>(null)
const renameValue = ref('')
// The hint beside the name while editing (descriptors with `hint` only).
const renameHint = ref('')
// When a rename hits a 409 (id-entities), the proposed merge target.
const mergeTarget = ref<TaxonomyMergeTarget | null>(null)
// Inline delete state: at most one row in confirm mode at a time.
const deleteKey = ref<TaxonomyKey | null>(null)
// Selected reassign target: '' means "None (clear)", otherwise a target key.
const reassignValue = ref('')
// Create control (above the list).
const createValue = ref('')
const createHint = ref('')
const creating = ref(false)
const createError = ref<string | null>(null)

const keyOf = (row: T): TaxonomyKey => props.descriptor.keyOf(row)

/** What `create` resolved to is a row of this panel (it carries a name). */
function isRow(value: unknown): value is T {
  return typeof value === 'object' && value !== null && 'name' in value
}

type RowAction = 'rename' | 'merge' | 'delete'
// Which action is running on a pending row: only its button shows as working.
const pendingActions = ref<Map<TaxonomyKey, RowAction>>(new Map())

function setPending(key: TaxonomyKey, action: RowAction | null): void {
  const next = new Set(pendingKeys.value)
  const actions = new Map(pendingActions.value)
  if (action) {
    next.add(key)
    actions.set(key, action)
  } else {
    next.delete(key)
    actions.delete(key)
  }
  pendingKeys.value = next
  pendingActions.value = actions
}

function setError(key: TaxonomyKey, message: string | null): void {
  const next = { ...rowError.value }
  if (message) next[key] = message
  else delete next[key]
  rowError.value = next
}

/** Reassign options for a row: every other row, plus "None (clear)". */
function reassignItems(row: T): SelectItem[] {
  const rowKey = keyOf(row)
  const others = items.value
    .filter((other) => keyOf(other) !== rowKey)
    .map((other) => ({
      value: String(keyOf(other)),
      text: `${other.name} (${other.document_count})`,
    }))
  return [{ value: '', text: props.descriptor.clearText }, ...others]
}

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    items.value = await props.descriptor.list()
    loaded.value = true
  } catch {
    error.value = `Could not load ${props.descriptor.testid}s. Try refreshing the page.`
  } finally {
    loading.value = false
  }
}

/** After any successful mutation: reload the list and refresh the shared
 * taxonomy cache so document dropdowns/filters elsewhere reflect the change. */
async function afterMutation(): Promise<void> {
  await load()
  void refreshTaxonomyOptions()
}

function startRename(row: T): void {
  cancelDelete()
  renameKey.value = keyOf(row)
  renameValue.value = row.name
  renameHint.value = row.hint ?? ''
  mergeTarget.value = null
  setError(keyOf(row), null)
}

function cancelRename(): void {
  renameKey.value = null
  renameValue.value = ''
  renameHint.value = ''
  mergeTarget.value = null
}

/** Save a rename. For id-entities a 409 collision (without `merge`) reveals the
 * merge prompt instead of erroring; for kinds (no merge) it is a row error. */
async function saveRename(row: T, merge = false): Promise<void> {
  const key = keyOf(row)
  const name = renameValue.value.trim()
  if (!name) {
    setError(key, 'Enter a name.')
    return
  }
  setPending(key, merge ? 'merge' : 'rename')
  setError(key, null)
  try {
    if (props.descriptor.hint) {
      // An emptied field clears the hint.
      await props.descriptor.rename(key, name, merge, renameHint.value.trim() || null)
    } else {
      await props.descriptor.rename(key, name, merge)
    }
    cancelRename()
    await afterMutation()
  } catch (err) {
    if (
      props.descriptor.hasMerge &&
      props.descriptor.readMergeBody &&
      err instanceof ApiError &&
      err.status === 409 &&
      err.body &&
      !isHouseholdChanged(err.status, err.body) &&
      !merge
    ) {
      mergeTarget.value = props.descriptor.readMergeBody(err.body)
    } else {
      setError(
        key,
        err instanceof ApiError
          ? err.detail
          : `Could not rename the ${props.descriptor.noun}. Try again.`,
      )
    }
  } finally {
    setPending(key, null)
  }
}

function startDelete(row: T): void {
  cancelRename()
  deleteKey.value = keyOf(row)
  reassignValue.value = ''
  setError(keyOf(row), null)
}

function cancelDelete(): void {
  deleteKey.value = null
  reassignValue.value = ''
}

/** Confirm a delete. In-use rows reassign (to the chosen key, or null to
 * clear); zero-document rows delete outright. */
async function confirmDelete(row: T): Promise<void> {
  const key = keyOf(row)
  setPending(key, 'delete')
  setError(key, null)
  try {
    if (row.document_count > 0) {
      const chosen = props.descriptor.parseReassign(reassignValue.value)
      await props.descriptor.remove(key, chosen)
    } else {
      await props.descriptor.remove(key)
    }
    cancelDelete()
    await afterMutation()
  } catch (err) {
    setError(
      key,
      err instanceof ApiError
        ? err.detail
        : `Could not delete the ${props.descriptor.noun}. Try again.`,
    )
  } finally {
    setPending(key, null)
  }
}

async function onCreate(): Promise<void> {
  const name = createValue.value.trim()
  if (!name || creating.value) return
  creating.value = true
  createError.value = null
  try {
    if (props.descriptor.hint) {
      const hint = createHint.value.trim() || undefined
      const known = new Set(items.value.map(keyOf))
      const created = await props.descriptor.create(name, hint)
      // Adding a name that exists returns the row there is and keeps its hint.
      // Say so and keep what was typed, or the hint is lost without a word.
      if (hint !== undefined && isRow(created) && known.has(keyOf(created))) {
        await afterMutation()
        createError.value =
          `A ${props.descriptor.noun} named “${created.name}” already exists, so the hint ` +
          'was not saved. Use Edit on its row to change the hint.'
        return
      }
    } else {
      await props.descriptor.create(name)
    }
    createValue.value = ''
    createHint.value = ''
    await afterMutation()
  } catch (err) {
    createError.value =
      err instanceof ApiError
        ? err.detail
        : `Could not create the ${props.descriptor.noun}. Try again.`
  } finally {
    creating.value = false
  }
}

// Load lazily on the first false→true `active` transition (first Metadata open).
watch(
  () => props.active,
  (isActive) => {
    if (!isActive) return
    if (!loaded.value && !loading.value) void load()
  },
  // Immediate: the panel may mount already active (Metadata is the only tab a
  // household admin sees, so it opens selected).
  { immediate: true },
)
</script>

<template>
  <div :class="cardClass">
    <h2 class="text-base font-[650] text-ink mb-4">
      {{ descriptor.heading }}
    </h2>

    <!-- Create -->
    <div class="mb-4">
      <label
        :for="`${descriptor.testid}-create-input`"
        class="block text-sm font-medium mb-1 text-ink"
      >
        {{ descriptor.addLabel }}
      </label>
      <!-- With a hint field the form stacks: name, hint, then the button. -->
      <div :class="descriptor.hint ? 'space-y-3' : 'flex items-end gap-2'">
        <input
          :id="`${descriptor.testid}-create-input`"
          v-model="createValue"
          type="text"
          autocomplete="off"
          class="form-input"
          :class="descriptor.hint ? 'w-full' : 'flex-1'"
          :data-testid="`${descriptor.testid}-create-input`"
          @keyup.enter="onCreate()"
        />
        <AppTextarea
          v-if="descriptor.hint"
          :id="`${descriptor.testid}-create-hint`"
          v-model="createHint"
          :label="descriptor.hint.label"
          :hint="descriptor.hint.caption"
          :rows="3"
          :maxlength="descriptor.hint.maxLength"
          autocomplete="off"
          :testid="`${descriptor.testid}-create-hint`"
        />
        <AppButton
          type="button"
          :data-testid="`${descriptor.testid}-create-button`"
          :busy="creating"
          @click="onCreate()"
        >
          {{ creating ? 'Adding…' : 'Add' }}
        </AppButton>
      </div>
      <p
        v-if="createError"
        :data-testid="`${descriptor.testid}-create-error`"
        class="mt-1 text-xs text-error-ink"
      >
        {{ createError }}
      </p>
    </div>

    <p
      v-if="loading"
      :data-testid="`${descriptor.testid}s-loading`"
      class="text-sm text-ink-secondary"
    >
      Loading {{ descriptor.testid }}s…
    </p>
    <div
      v-else-if="error"
      :data-testid="`${descriptor.testid}s-error`"
      role="alert"
      class="bg-deficit-tint rounded-md px-3 py-2 text-sm text-error-ink"
    >
      {{ error }}
    </div>
    <p
      v-else-if="items.length === 0"
      :data-testid="`${descriptor.testid}s-empty`"
      class="text-sm text-ink-secondary"
    >
      No {{ descriptor.testid }}s yet.
    </p>
    <ul
      v-else
      class="divide-y divide-line"
      :data-testid="`${descriptor.testid}-list`"
    >
      <li
        v-for="row in items"
        :key="keyOf(row)"
        :data-testid="`${descriptor.testid}-row-${keyOf(row)}`"
        class="py-3"
      >
        <!-- Display row -->
        <div v-if="renameKey !== keyOf(row)" class="flex items-center justify-between gap-3">
          <span class="min-w-0 truncate font-medium text-ink">
            {{ row.name }}
          </span>
          <div class="flex shrink-0 items-center gap-2">
            <AppBadge colour="grey">{{ row.document_count }} docs</AppBadge>
            <button
              type="button"
              :data-testid="`${descriptor.testid}-rename`"
              :disabled="pendingKeys.has(keyOf(row))"
              class="rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer"
              @click="startRename(row)"
            >
              {{ descriptor.hint ? 'Edit' : 'Rename' }}
            </button>
            <button
              type="button"
              :data-testid="`${descriptor.testid}-delete`"
              :disabled="pendingKeys.has(keyOf(row))"
              class="rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer"
              @click="startDelete(row)"
            >
              Delete
            </button>
          </div>
        </div>
        <!-- The row's hint, under its name: at most two lines. -->
        <p
          v-if="descriptor.hint && row.hint && renameKey !== keyOf(row)"
          :data-testid="`${descriptor.testid}-hint-${keyOf(row)}`"
          class="mt-0.5 line-clamp-2 max-w-[68ch] text-[13px] leading-[18px] text-ink-secondary"
        >
          {{ row.hint }}
        </p>

        <!-- Rename editor (name and hint, stacked, when the rows carry a hint) -->
        <div v-if="renameKey === keyOf(row)" class="space-y-2">
          <div :class="descriptor.hint ? 'space-y-3' : 'flex items-end gap-2'">
            <div :class="descriptor.hint ? '' : 'flex-1'">
              <AppInput
                :id="`${descriptor.testid}-rename-input-${keyOf(row)}`"
                v-model="renameValue"
                :label="descriptor.renameLabel"
                autocomplete="off"
                :data-testid="`${descriptor.testid}-rename-input`"
                @keyup.enter="saveRename(row)"
              />
            </div>
            <AppTextarea
              v-if="descriptor.hint"
              :id="`${descriptor.testid}-rename-hint-${keyOf(row)}`"
              v-model="renameHint"
              :label="descriptor.hint.label"
              :hint="descriptor.hint.caption"
              :rows="3"
              :maxlength="descriptor.hint.maxLength"
              autocomplete="off"
              :testid="`${descriptor.testid}-rename-hint`"
            />
            <!-- Beside the name field without a hint; a row of their own with one. -->
            <div :class="descriptor.hint ? 'flex gap-2' : 'contents'">
              <AppButton
                type="button"
                :data-testid="`${descriptor.testid}-rename-save`"
                :disabled="pendingKeys.has(keyOf(row))"
                :busy="pendingActions.get(keyOf(row)) === 'rename'"
                busy-label="Saving…"
                @click="saveRename(row)"
              >
                Save
              </AppButton>
              <AppButton
                type="button"
                variant="secondary"
                :data-testid="`${descriptor.testid}-rename-cancel`"
                @click="cancelRename()"
              >
                Cancel
              </AppButton>
            </div>
          </div>

          <!-- Merge prompt (id-entities only; kinds have hasMerge=false) -->
          <div
            v-if="descriptor.hasMerge && mergeTarget"
            :data-testid="`${descriptor.testid}-merge-warning`"
            role="alert"
            class="bg-attention-tint rounded-md px-3 py-2 text-sm text-ink"
          >
            <p>
              '{{ row.name }}' will be merged into '{{ mergeTarget.target_name }}'
              ({{ mergeTarget.target_document_count }} documents) and removed.
            </p>
            <AppButton
              type="button"
              class="mt-2"
              :data-testid="`${descriptor.testid}-merge-confirm`"
              :disabled="pendingKeys.has(keyOf(row))"
              :busy="pendingActions.get(keyOf(row)) === 'merge'"
              busy-label="Merging…"
              @click="saveRename(row, true)"
            >
              Merge and remove
            </AppButton>
          </div>
        </div>

        <!-- Delete confirm / reassign -->
        <div
          v-if="deleteKey === keyOf(row)"
          :data-testid="`${descriptor.testid}-delete-confirm-box`"
          class="mt-2 bg-deficit-tint rounded-md px-3 py-2 text-sm text-ink"
        >
          <template v-if="row.document_count > 0">
            <p class="mb-2">
              '{{ row.name }}' still has {{ row.document_count }} documents. Choose where to move
              them (or clear the {{ descriptor.noun }}) before deleting.
            </p>
            <AppSelect
              :id="`${descriptor.testid}-reassign-${keyOf(row)}`"
              v-model="reassignValue"
              label="Reassign documents to"
              :items="reassignItems(row)"
              :data-testid="`${descriptor.testid}-reassign-select`"
            />
          </template>
          <p v-else class="mb-2">Delete '{{ row.name }}'? This cannot be undone.</p>
          <div class="mt-2 flex gap-2">
            <AppButton
              type="button"
              :data-testid="`${descriptor.testid}-delete-confirm`"
              :disabled="pendingKeys.has(keyOf(row))"
              :busy="pendingActions.get(keyOf(row)) === 'delete'"
              busy-label="Deleting…"
              @click="confirmDelete(row)"
            >
              Delete
            </AppButton>
            <AppButton
              type="button"
              variant="secondary"
              :data-testid="`${descriptor.testid}-delete-cancel`"
              @click="cancelDelete()"
            >
              Cancel
            </AppButton>
          </div>
        </div>

        <p
          v-if="rowError[keyOf(row)]"
          :data-testid="`${descriptor.testid}-error-${keyOf(row)}`"
          class="mt-1 text-xs text-error-ink"
        >
          {{ rowError[keyOf(row)] }}
        </p>
      </li>
    </ul>
  </div>
</template>
