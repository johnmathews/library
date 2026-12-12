<script setup lang="ts">
/**
 * Saved views management (route `/saved-views`): lists the caller's saved
 * views and supports apply (navigate to the homepage with the saved query),
 * inline rename, delete, pin/unpin (pinned views become sidebar dashboards),
 * and up/down reorder. All state lives in the saved-views store; each mutation
 * calls the store, which keeps the list in sync with the REST API.
 */
import { computed, onMounted, ref } from 'vue'

import { useSavedViewsStore } from '@/stores/savedViews'
import type { SavedView } from '@/api/savedViews'
import { ApiError } from '@/api/client'
import { AppButton, AppInput, PageHeader } from '@/components/app'

const store = useSavedViewsStore()
const views = computed<SavedView[]>(() => store.views)

const loading = ref(true)
const loadError = ref(false)

async function load(): Promise<void> {
  loading.value = true
  loadError.value = false
  try {
    await store.load(true)
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

onMounted(load)

function errorText(error: unknown): string {
  return error instanceof ApiError && error.status !== 0
    ? error.detail
    : 'Something went wrong — check your connection and try again.'
}

// A single busy id disables that row's controls while a request is in flight.
const busyId = ref<number | null>(null)
// Which action is running on that row: only its button shows as working.
const busyAction = ref<'save' | 'pin' | 'delete' | 'move' | null>(null)
const rowError = ref<{ id: number; message: string } | null>(null)

// --- Inline rename -----------------------------------------------------------

const editingId = ref<number | null>(null)
const editName = ref('')

function startEdit(view: SavedView): void {
  editingId.value = view.id
  editName.value = view.name
  rowError.value = null
}

function cancelEdit(): void {
  editingId.value = null
}

async function saveEdit(id: number): Promise<void> {
  if (!editName.value.trim() || busyId.value) return
  busyId.value = id
  busyAction.value = 'save'
  rowError.value = null
  try {
    await store.update(id, { name: editName.value.trim() })
    editingId.value = null
  } catch (error) {
    rowError.value = { id, message: errorText(error) }
  } finally {
    busyId.value = null
    busyAction.value = null
  }
}

// --- Pin toggle --------------------------------------------------------------

async function togglePin(view: SavedView): Promise<void> {
  if (busyId.value) return
  busyId.value = view.id
  busyAction.value = 'pin'
  rowError.value = null
  try {
    await store.update(view.id, { pinned: !view.pinned })
  } catch (error) {
    rowError.value = { id: view.id, message: errorText(error) }
  } finally {
    busyId.value = null
    busyAction.value = null
  }
}

// --- Delete (two-step inline confirm) ----------------------------------------

const confirmingId = ref<number | null>(null)

function askDelete(id: number): void {
  confirmingId.value = id
  rowError.value = null
}

function cancelDelete(): void {
  confirmingId.value = null
}

async function confirmDelete(id: number): Promise<void> {
  if (busyId.value) return
  busyId.value = id
  busyAction.value = 'delete'
  rowError.value = null
  try {
    await store.remove(id)
    confirmingId.value = null
  } catch (error) {
    rowError.value = { id, message: errorText(error) }
  } finally {
    busyId.value = null
    busyAction.value = null
  }
}

// --- Reorder (up/down) -------------------------------------------------------
// Send the full reordered id list; the server rejects any set that isn't
// exactly the caller's current ids, so we always derive from the live list.

async function move(index: number, delta: number): Promise<void> {
  const target = index + delta
  if (busyId.value || target < 0 || target >= views.value.length) return
  const ids = views.value.map((view) => view.id)
  const moved = ids[index]!
  ids.splice(index, 1)
  ids.splice(target, 0, moved)
  busyId.value = moved
  busyAction.value = 'move'
  rowError.value = null
  try {
    await store.reorder(ids)
  } catch (error) {
    rowError.value = { id: moved, message: errorText(error) }
  } finally {
    busyId.value = null
    busyAction.value = null
  }
}
</script>

<template>
  <div id="saved-views-view">
    <PageHeader title="Saved views" />

    <p v-if="loading" data-testid="saved-views-loading" class="text-ink-secondary">
      Loading…
    </p>
    <p
      v-else-if="loadError"
      data-testid="saved-views-error"
      class="text-error-ink"
    >
      Could not load saved views. Try again later.
    </p>
    <p
      v-else-if="views.length === 0"
      data-testid="saved-views-empty"
      class="text-ink-secondary"
    >
      No saved views yet. Set filters on the dashboard, then use “Save view” to keep them here.
    </p>

    <ul v-else class="space-y-2" data-testid="saved-views-list">
      <li
        v-for="(view, index) in views"
        :key="view.id"
        class="card p-4"
        data-testid="saved-view-row"
      >
        <!-- Inline rename form. -->
        <div v-if="editingId === view.id" class="space-y-2">
          <AppInput
            :id="`saved-view-edit-name-${view.id}`"
            v-model="editName"
            :testid="`rename-input-${view.id}`"
            label="Name"
            hide-label
          />
          <div class="flex gap-2">
            <AppButton
              variant="primary"
              size="sm"
              type="button"
              :data-testid="`rename-save-${view.id}`"
              :disabled="!editName.trim() || busyId === view.id"
              :busy="busyId === view.id && busyAction === 'save'"
              busy-label="Saving…"
              @click="saveEdit(view.id)"
            >
              Save
            </AppButton>
            <AppButton
              variant="secondary"
              size="sm"
              type="button"
              :data-testid="`rename-cancel-${view.id}`"
              @click="cancelEdit"
            >
              Cancel
            </AppButton>
          </div>
        </div>

        <!-- Read row. -->
        <div v-else class="flex flex-wrap items-start justify-between gap-3">
          <div class="min-w-0">
            <RouterLink
              :to="{ path: '/', query: view.filter_state }"
              :data-testid="`saved-view-name-${view.id}`"
              class="font-medium text-brand hover:underline break-words"
            >
              {{ view.name }}
            </RouterLink>
            <span
              v-if="view.pinned"
              :data-testid="`saved-view-pinned-badge-${view.id}`"
              class="ml-2 text-xs rounded-full bg-tile text-ink px-2 py-0.5"
            >
              Pinned
            </span>
          </div>

          <div class="flex flex-wrap items-center gap-2 shrink-0">
            <div class="flex items-center gap-1">
              <button
                type="button"
                class="btn-sm border-control-border bg-panel text-ink hover:bg-tile disabled:opacity-40"
                :data-testid="`view-up-${view.id}`"
                :disabled="index === 0 || busyId !== null"
                aria-label="Move up"
                @click="move(index, -1)"
              >
                ↑
              </button>
              <button
                type="button"
                class="btn-sm border-control-border bg-panel text-ink hover:bg-tile disabled:opacity-40"
                :data-testid="`view-down-${view.id}`"
                :disabled="index === views.length - 1 || busyId !== null"
                aria-label="Move down"
                @click="move(index, 1)"
              >
                ↓
              </button>
            </div>
            <AppButton
              variant="secondary"
              size="sm"
              type="button"
              :data-testid="`toggle-pin-${view.id}`"
              :disabled="busyId === view.id"
              :busy="busyId === view.id && busyAction === 'pin'"
              :busy-label="view.pinned ? 'Unpinning…' : 'Pinning…'"
              @click="togglePin(view)"
            >
              {{ view.pinned ? 'Unpin' : 'Pin to sidebar' }}
            </AppButton>
            <AppButton
              variant="secondary"
              size="sm"
              type="button"
              :data-testid="`rename-view-${view.id}`"
              @click="startEdit(view)"
            >
              Rename
            </AppButton>
            <template v-if="confirmingId === view.id">
              <AppButton
                variant="primary"
                size="sm"
                type="button"
                :data-testid="`delete-confirm-${view.id}`"
                :disabled="busyId === view.id"
                :busy="busyId === view.id && busyAction === 'delete'"
                busy-label="Deleting…"
                @click="confirmDelete(view.id)"
              >
                Confirm delete
              </AppButton>
              <AppButton
                variant="secondary"
                size="sm"
                type="button"
                :data-testid="`delete-cancel-${view.id}`"
                @click="cancelDelete"
              >
                Cancel
              </AppButton>
            </template>
            <AppButton
              v-else
              variant="warning"
              size="sm"
              type="button"
              :data-testid="`delete-view-${view.id}`"
              @click="askDelete(view.id)"
            >
              Delete
            </AppButton>
          </div>
        </div>

        <p
          v-if="rowError && rowError.id === view.id"
          :data-testid="`saved-view-error-${view.id}`"
          class="text-sm text-error-ink mt-2"
        >
          {{ rowError.message }}
        </p>
      </li>
    </ul>
  </div>
</template>
