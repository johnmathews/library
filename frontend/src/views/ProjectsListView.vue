<script setup lang="ts">
/**
 * Projects index (route `/projects`): lists every project with its document
 * count, links each to the project-filtered dashboard, and supports create
 * (any member), rename/description edit, archive toggle, and delete (a
 * household admin) via the projects REST API. A viewer gets a read-only list.
 */
import { computed, onMounted, ref } from 'vue'

import {
  createProject,
  deleteProject,
  listProjects,
  updateProject,
  type ProjectOption,
} from '@/api/projects'
import { refreshTaxonomyOptions } from '@/composables/taxonomyOptions'
import { useAuthStore } from '@/stores/auth'
import { ApiError } from '@/api/client'
import {
  AppButton,
  AppErrorSummary,
  AppInput,
  PageHeader,
  type ErrorSummaryItem,
} from '@/components/app'

const auth = useAuthStore()
// Creating is any member's; editing, archiving and deleting a household
// admin's (docs/admin.md §1.2.1).
const canWrite = computed(() => auth.canWrite)
const isHouseholdAdmin = computed(() => auth.isHouseholdAdmin)

const projects = ref<ProjectOption[]>([])
const loading = ref(true)
const loadError = ref(false)
const includeArchived = ref(false)

async function load(): Promise<void> {
  loading.value = true
  loadError.value = false
  try {
    projects.value = await listProjects(includeArchived.value)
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

// --- Create ------------------------------------------------------------------

const showCreate = ref(false)
const newName = ref('')
const newDescription = ref('')
const createError = ref<string | null>(null)
const creating = ref(false)

// A computed keeps this array's reference stable while createError is
// unchanged, so AppErrorSummary's watch(() => props.errors) only re-focuses
// the alert when the error message actually changes.
const createErrorItems = computed<ErrorSummaryItem[]>(() =>
  createError.value ? [{ text: createError.value }] : [],
)

function openCreate(): void {
  showCreate.value = true
  newName.value = ''
  newDescription.value = ''
  createError.value = null
}

async function submitCreate(): Promise<void> {
  if (!newName.value.trim() || creating.value) return
  creating.value = true
  createError.value = null
  try {
    await createProject(newName.value.trim(), newDescription.value.trim() || undefined)
    showCreate.value = false
    await Promise.all([load(), refreshTaxonomyOptions()])
  } catch (error) {
    createError.value = errorText(error)
  } finally {
    creating.value = false
  }
}

// --- Inline edit (rename + description) --------------------------------------

const editingSlug = ref<string | null>(null)
const editName = ref('')
const editDescription = ref('')
const rowError = ref<{ slug: string; message: string } | null>(null)
const busySlug = ref<string | null>(null)
// Which action is running on that row: only its button shows as working.
const busyAction = ref<'save' | 'archive' | 'delete' | null>(null)

function startEdit(project: ProjectOption): void {
  editingSlug.value = project.slug
  editName.value = project.name
  editDescription.value = project.description ?? ''
  rowError.value = null
}

function cancelEdit(): void {
  editingSlug.value = null
}

async function saveEdit(slug: string): Promise<void> {
  if (!editName.value.trim() || busySlug.value) return
  busySlug.value = slug
  busyAction.value = 'save'
  rowError.value = null
  try {
    await updateProject(slug, {
      name: editName.value.trim(),
      description: editDescription.value.trim() || null,
    })
    editingSlug.value = null
    await Promise.all([load(), refreshTaxonomyOptions()])
  } catch (error) {
    rowError.value = { slug, message: errorText(error) }
  } finally {
    busySlug.value = null
    busyAction.value = null
  }
}

async function toggleArchive(project: ProjectOption): Promise<void> {
  if (busySlug.value) return
  busySlug.value = project.slug
  busyAction.value = 'archive'
  rowError.value = null
  try {
    await updateProject(project.slug, { archived: !project.archived })
    await Promise.all([load(), refreshTaxonomyOptions()])
  } catch (error) {
    rowError.value = { slug: project.slug, message: errorText(error) }
  } finally {
    busySlug.value = null
    busyAction.value = null
  }
}

// --- Delete (two-step inline confirm, no blocking dialog) --------------------

const confirmingSlug = ref<string | null>(null)

function askDelete(slug: string): void {
  confirmingSlug.value = slug
  rowError.value = null
}

function cancelDelete(): void {
  confirmingSlug.value = null
}

async function confirmDelete(slug: string): Promise<void> {
  if (busySlug.value) return
  busySlug.value = slug
  busyAction.value = 'delete'
  rowError.value = null
  try {
    await deleteProject(slug)
    confirmingSlug.value = null
    await Promise.all([load(), refreshTaxonomyOptions()])
  } catch (error) {
    rowError.value = { slug, message: errorText(error) }
  } finally {
    busySlug.value = null
    busyAction.value = null
  }
}
</script>

<template>
  <div id="projects-view">
    <PageHeader
      title="Projects"
      description="A project is a collection you put documents into yourself — a house purchase, a tax year — so everything about one undertaking stays together."
    >
      <template #actions>
        <AppButton
          v-if="canWrite && !showCreate"
          variant="primary"
          type="button"
          data-testid="project-new-button"
          @click="openCreate"
        >
          + New project
        </AppButton>
      </template>
    </PageHeader>

    <!-- Create form (members and above). -->
    <form
      v-if="showCreate"
      data-testid="project-create-form"
      class="mb-6 card p-5 space-y-3"
      @submit.prevent="submitCreate"
    >
      <AppInput
        id="project-create-name"
        v-model="newName"
        testid="project-create-name"
        label="Name"
        autocomplete="off"
      />
      <AppInput
        id="project-create-description"
        v-model="newDescription"
        testid="project-create-description"
        label="Description (optional)"
        autocomplete="off"
      />
      <AppErrorSummary
        v-if="createError"
        data-testid="project-create-error"
        :errors="createErrorItems"
      />
      <div class="flex gap-3">
        <AppButton
          variant="primary"
          type="submit"
          data-testid="project-create-submit"
          :disabled="!newName.trim()"
          :busy="creating"
        >
          {{ creating ? 'Creating…' : 'Create project' }}
        </AppButton>
        <AppButton
          variant="secondary"
          size="sm"
          type="button"
          data-testid="project-create-cancel"
          @click="showCreate = false"
        >
          Cancel
        </AppButton>
      </div>
    </form>

    <label class="inline-flex items-center gap-2 text-sm text-ink-secondary mb-4">
      <input
        v-model="includeArchived"
        type="checkbox"
        class="form-checkbox"
        data-testid="project-archived-toggle"
        @change="load"
      />
      Show archived
    </label>

    <p v-if="loading" data-testid="projects-loading" class="text-ink-secondary">
      Loading…
    </p>
    <p
      v-else-if="loadError"
      data-testid="projects-error"
      class="text-error-ink"
    >
      Could not load projects. Try again later.
    </p>
    <p
      v-else-if="projects.length === 0"
      data-testid="projects-empty"
      class="text-ink-secondary"
    >
      No projects yet. Assign one to a document, or create one here.
    </p>

    <ul v-else class="space-y-2" data-testid="projects-list">
      <li
        v-for="project in projects"
        :key="project.slug"
        class="card p-4"
        :data-testid="`project-row-${project.slug}`"
      >
        <!-- Inline edit form. -->
        <div v-if="editingSlug === project.slug" class="space-y-2">
          <AppInput
            :id="`project-edit-name-${project.slug}`"
            v-model="editName"
            :testid="`project-edit-name-${project.slug}`"
            label="Name"
            hide-label
          />
          <AppInput
            :id="`project-edit-description-${project.slug}`"
            v-model="editDescription"
            :testid="`project-edit-description-${project.slug}`"
            label="Description"
            hide-label
            placeholder="Description (optional)"
          />
          <div class="flex gap-2">
            <AppButton
              variant="primary"
              size="sm"
              type="button"
              :data-testid="`project-edit-save-${project.slug}`"
              :disabled="!editName.trim() || busySlug === project.slug"
              :busy="busySlug === project.slug && busyAction === 'save'"
              busy-label="Saving…"
              @click="saveEdit(project.slug)"
            >
              Save
            </AppButton>
            <AppButton
              variant="secondary"
              size="sm"
              type="button"
              :data-testid="`project-edit-cancel-${project.slug}`"
              @click="cancelEdit"
            >
              Cancel
            </AppButton>
          </div>
        </div>

        <!-- Read row. -->
        <div v-else class="flex flex-wrap items-start justify-between gap-3">
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <RouterLink
                :to="`/?project=${project.slug}`"
                :data-testid="`project-link-${project.slug}`"
                class="font-medium text-brand hover:underline break-words"
              >
                {{ project.name }}
              </RouterLink>
              <span
                v-if="project.archived"
                :data-testid="`project-archived-badge-${project.slug}`"
                class="text-xs rounded-full bg-tile text-ink px-2 py-0.5"
              >
                Archived
              </span>
            </div>
            <p
              v-if="project.description"
              class="text-sm text-ink-secondary mt-0.5 break-words"
            >
              {{ project.description }}
            </p>
            <p
              class="text-xs text-ink-secondary mt-0.5"
              :data-testid="`project-count-${project.slug}`"
            >
              {{ project.document_count }}
              {{ project.document_count === 1 ? 'document' : 'documents' }}
            </p>
          </div>

          <div v-if="isHouseholdAdmin" class="flex flex-wrap items-center gap-2 shrink-0">
            <AppButton
              variant="secondary"
              size="sm"
              type="button"
              :data-testid="`project-edit-${project.slug}`"
              @click="startEdit(project)"
            >
              Edit
            </AppButton>
            <AppButton
              variant="secondary"
              size="sm"
              type="button"
              :data-testid="`project-archive-${project.slug}`"
              :disabled="busySlug === project.slug"
              :busy="busySlug === project.slug && busyAction === 'archive'"
              :busy-label="project.archived ? 'Unarchiving…' : 'Archiving…'"
              @click="toggleArchive(project)"
            >
              {{ project.archived ? 'Unarchive' : 'Archive' }}
            </AppButton>
            <template v-if="confirmingSlug === project.slug">
              <AppButton
                variant="primary"
                size="sm"
                type="button"
                :data-testid="`project-delete-confirm-${project.slug}`"
                :disabled="busySlug === project.slug"
                :busy="busySlug === project.slug && busyAction === 'delete'"
                busy-label="Deleting…"
                @click="confirmDelete(project.slug)"
              >
                Confirm delete
              </AppButton>
              <AppButton
                variant="secondary"
                size="sm"
                type="button"
                :data-testid="`project-delete-cancel-${project.slug}`"
                @click="cancelDelete"
              >
                Cancel
              </AppButton>
            </template>
            <!-- Two-step delete: this arms it; "Confirm delete" (same
                 destructive outline) does it. -->
            <AppButton
              v-else
              variant="warning"
              size="sm"
              type="button"
              :data-testid="`project-delete-${project.slug}`"
              @click="askDelete(project.slug)"
            >
              Delete
            </AppButton>
          </div>
        </div>

        <p
          v-if="rowError && rowError.slug === project.slug"
          :data-testid="`project-error-${project.slug}`"
          class="text-sm text-error-ink mt-2"
        >
          {{ rowError.message }}
        </p>
      </li>
    </ul>
  </div>
</template>
