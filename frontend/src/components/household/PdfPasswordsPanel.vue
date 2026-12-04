<script setup lang="ts">
/**
 * PDF passwords tab (household admins and owners; docs/api.md §1.26.7): the
 * passwords ingest tries, in order, on an encrypted PDF the household uploads
 * or mails in (docs/ingestion.md, "PDF unlock").
 *
 * A password is never read back, so the tab shows only how many there are.
 * Saving sends the whole list and replaces every stored password: the form
 * says so when the household already has some, and Clear asks first. Blank
 * fields are left out; every other password is sent exactly as typed, since
 * a space can be part of one. The fields empty once a save succeeds, so no
 * password stays on the page. A 503 means the server has no
 * LIBRARY_SECRET_KEY to store passwords with. Loads the first time its tab
 * shows.
 */
import { computed, ref, watch } from 'vue'
import { AppBanner, AppButton, ConfirmDialog } from '@/components/app'
import { ApiError } from '@/api/client'
import {
  getPdfPasswordCount,
  MAX_PDF_PASSWORD_LENGTH,
  MAX_PDF_PASSWORDS,
  setPdfPasswords,
  type Household,
} from '@/api/households'

const props = defineProps<{ household: Household; active?: boolean }>()

const count = ref<number | null>(null)
const loading = ref(false)
const loadError = ref(false)
let requested = false

async function load(): Promise<void> {
  loading.value = true
  loadError.value = false
  try {
    count.value = await getPdfPasswordCount()
  } catch {
    loadError.value = true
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

function passwordsText(n: number): string {
  if (n === 0) return 'No passwords saved.'
  return `${n} ${n === 1 ? 'password' : 'passwords'} saved.`
}

// ---- The fields ----

interface Row {
  id: number
  value: string
}

let nextId = 0
const newRow = (): Row => ({ id: nextId++, value: '' })

const rows = ref<Row[]>([newRow()])
const full = computed(() => rows.value.length >= MAX_PDF_PASSWORDS)

function addRow(): void {
  if (full.value) return
  rows.value = [...rows.value, newRow()]
}

function removeRow(id: number): void {
  rows.value = rows.value.filter((r) => r.id !== id)
  if (rows.value.length === 0) rows.value = [newRow()]
}

// ---- Saving and clearing ----

const NO_KEY = "Passwords can't be stored on this server. Ask the person who runs this Library to set it up."

const saving = ref(false)
const error = ref('')
const status = ref('')
const askClear = ref(false)

function reason(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.status === 503) return NO_KEY
  // A 422's detail lists what was wrong, never the passwords themselves.
  if (err instanceof ApiError && err.status < 500 && err.detail) return err.detail
  return fallback
}

async function send(passwords: string[], fallback: string): Promise<boolean> {
  saving.value = true
  error.value = ''
  status.value = ''
  try {
    count.value = await setPdfPasswords(passwords)
    return true
  } catch (err: unknown) {
    error.value = reason(err, fallback)
    return false
  } finally {
    saving.value = false
  }
}

async function save(): Promise<void> {
  if (saving.value) return
  const passwords = rows.value.map((r) => r.value).filter((v) => v.trim() !== '')
  if (passwords.length === 0) {
    status.value = ''
    error.value = 'Enter a password.'
    return
  }
  if (passwords.some((p) => p.length > MAX_PDF_PASSWORD_LENGTH)) {
    status.value = ''
    error.value = `A password can be ${MAX_PDF_PASSWORD_LENGTH} characters at most.`
    return
  }
  if (await send(passwords, "The passwords weren't saved. Try again.")) {
    rows.value = [newRow()]
    status.value = passwordsText(count.value ?? 0)
  }
}

async function clear(): Promise<void> {
  askClear.value = false
  if (saving.value) return
  if (await send([], "The list wasn't cleared. Try again.")) status.value = 'The list is cleared.'
}
</script>

<template>
  <div class="space-y-4">
    <p v-if="loading" class="text-ink-secondary" data-testid="pdf-passwords-loading">Loading PDF passwords…</p>
    <AppBanner
      v-else-if="loadError"
      variant="error"
      title="PDF passwords didn't load"
      data-testid="pdf-passwords-load-error"
    >
      Check the connection, then reload the page.
    </AppBanner>

    <template v-else-if="count !== null">
      <section class="card space-y-3 p-5" aria-labelledby="pdf-passwords-title" data-testid="pdf-passwords-card">
        <div>
          <h2 id="pdf-passwords-title" class="mb-1 text-base font-[650] text-ink">PDF passwords</h2>
          <p class="text-sm text-ink-secondary">
            An encrypted PDF that comes into {{ household.name }}, by upload or by mail, is opened with these
            passwords, tried in order. A saved password is never shown again.
          </p>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-3">
          <p class="text-[15px] font-medium text-ink" data-testid="pdf-passwords-count">{{ passwordsText(count) }}</p>
          <AppButton
            v-if="count > 0"
            type="button"
            variant="secondary"
            :disabled="saving"
            data-testid="pdf-passwords-clear"
            @click="askClear = true"
          >
            Clear the list
          </AppButton>
        </div>
      </section>

      <section class="card p-5" aria-labelledby="pdf-passwords-form-title">
        <h2 id="pdf-passwords-form-title" class="mb-1 text-base font-[650] text-ink">
          {{ count > 0 ? 'Replace the list' : 'Add passwords' }}
        </h2>
        <p class="mb-3 text-sm text-ink-secondary">
          Enter the passwords in the order to try them. Empty fields are left out.
        </p>

        <form class="space-y-3" novalidate data-testid="pdf-passwords-form" @submit.prevent="save">
          <ol class="space-y-3">
            <li v-for="(row, index) in rows" :key="row.id" class="flex items-end gap-2">
              <div class="min-w-0 flex-1">
                <label :for="`pdf-password-${row.id}`" class="mb-1 block text-sm font-medium text-ink">Password {{ index + 1 }}</label>
                <input
                  :id="`pdf-password-${row.id}`"
                  v-model="row.value"
                  class="form-input w-full"
                  type="password"
                  autocomplete="off"
                  autocapitalize="off"
                  :spellcheck="false"
                  :maxlength="MAX_PDF_PASSWORD_LENGTH"
                  :data-testid="`pdf-password-input-${index}`"
                />
              </div>
              <button
                v-if="rows.length > 1"
                type="button"
                class="shrink-0 cursor-pointer py-2 text-sm font-[650] text-brand hover:underline disabled:cursor-default disabled:opacity-50"
                :disabled="saving"
                :data-testid="`pdf-password-remove-${index}`"
                @click="removeRow(row.id)"
              >
                Remove<span class="sr-only"> password {{ index + 1 }}</span>
              </button>
            </li>
          </ol>

          <div>
            <AppButton
              type="button"
              variant="secondary"
              :disabled="saving || full"
              data-testid="pdf-passwords-add-row"
              @click="addRow"
            >
              Add another password
            </AppButton>
            <p v-if="full" class="mt-2 text-sm text-ink-secondary" data-testid="pdf-passwords-full">
              A household keeps {{ MAX_PDF_PASSWORDS }} passwords at most.
            </p>
          </div>

          <p v-if="count > 0" class="text-sm text-ink" data-testid="pdf-passwords-replace-warning">
            Saving replaces all {{ count }} saved {{ count === 1 ? 'password' : 'passwords' }} with the ones entered
            here.
          </p>
          <p v-if="error" class="text-sm text-error-ink" role="alert" data-testid="pdf-passwords-error">{{ error }}</p>

          <AppButton
            type="submit"
            :disabled="saving"
            :aria-busy="saving ? 'true' : undefined"
            data-testid="pdf-passwords-save"
          >
            {{ saving ? 'Saving…' : count > 0 ? 'Replace passwords' : 'Save passwords' }}
          </AppButton>
        </form>
        <!-- Always present, so a save is announced; it takes no room until it has something to say. -->
        <p class="mt-2 text-sm text-ink-secondary" role="status" data-testid="pdf-passwords-status">{{ status }}</p>
      </section>

      <ConfirmDialog
        :open="askClear"
        :title="`Clear all ${count} PDF ${count === 1 ? 'password' : 'passwords'}?`"
        message="An encrypted PDF that comes in after this is filed still locked, and its text can't be read."
        confirm-label="Clear the list"
        data-testid="pdf-passwords-clear-dialog"
        @confirm="clear"
        @cancel="askClear = false"
      />
    </template>
  </div>
</template>
