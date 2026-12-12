<script setup lang="ts">
/**
 * Users tab: list every user, toggle admin/active, create and delete users.
 * Loads eagerly on mount (parent keeps every panel mounted via v-show).
 *
 * The create form says which household the new user joins: the one the
 * operator works in (the default, sending neither field), another existing
 * one (`household_id`), or a new one they will own (`new_household_name`).
 * The list of households is the operator's storage list; an erased household
 * (its name gone) can take no one and is left out.
 */
import { computed, onMounted, ref } from 'vue'
import { AppBadge, AppBanner, AppButton, AppInput } from '@/components/app'
import { ApiError } from '@/api/client'
import {
  createUser,
  deleteUser,
  listUsers,
  updateUser,
  type AdminUser,
  type CreateUserBody,
} from '@/api/admin'
import { getAdminStorage, MAX_HOUSEHOLD_NAME, roleLabel } from '@/api/households'
import { useAuthStore, type HouseholdRole } from '@/stores/auth'

const auth = useAuthStore()

const cardClass = 'card p-6'

const users = ref<AdminUser[]>([])
const usersLoading = ref(true)
const usersError = ref<string | null>(null)
// Per-row action error (e.g. the last-admin 409 guard), keyed by user id.
const rowError = ref<Record<number, string>>({})
// Ids with an action in flight, to disable their buttons.
const pendingIds = ref<Set<number>>(new Set())

const dateFormat = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium' })
function formatDate(iso: string): string {
  const parsed = new Date(iso)
  return Number.isNaN(parsed.getTime()) ? iso : dateFormat.format(parsed)
}

function isCurrentUser(user: AdminUser): boolean {
  return auth.user?.id === user.id
}

async function loadUsers(): Promise<void> {
  usersLoading.value = true
  usersError.value = null
  try {
    users.value = await listUsers()
  } catch {
    usersError.value = 'Could not load users. Try refreshing the page.'
  } finally {
    usersLoading.value = false
  }
}

/** Apply a flag change to one user, surfacing a 409 (or other) error in-row. */
async function patchUser(
  user: AdminUser,
  body: { is_admin?: boolean; is_active?: boolean },
): Promise<void> {
  const next = new Set(pendingIds.value)
  next.add(user.id)
  pendingIds.value = next
  const nextErrors = { ...rowError.value }
  delete nextErrors[user.id]
  rowError.value = nextErrors
  try {
    const updated = await updateUser(user.id, body)
    users.value = users.value.map((u) => (u.id === updated.id ? updated : u))
  } catch (error) {
    rowError.value = {
      ...rowError.value,
      [user.id]:
        error instanceof ApiError ? error.detail : 'Could not update the user. Try again.',
    }
  } finally {
    const after = new Set(pendingIds.value)
    after.delete(user.id)
    pendingIds.value = after
  }
}

function toggleAdmin(user: AdminUser): void {
  void patchUser(user, { is_admin: !user.is_admin })
}

function toggleActive(user: AdminUser): void {
  void patchUser(user, { is_active: !user.is_active })
}

// Inline two-step delete: the id of the user whose Delete button was armed (so
// a second click confirms), rather than a native blocking confirm() dialog.
const confirmingDeleteId = ref<number | null>(null)

function requestDeleteUser(user: AdminUser): void {
  confirmingDeleteId.value = user.id
}

function cancelDeleteUser(): void {
  confirmingDeleteId.value = null
}

/** Delete a user, surfacing a guard error (400 self / 409 last-admin) in-row. */
async function confirmDeleteUser(user: AdminUser): Promise<void> {
  const next = new Set(pendingIds.value)
  next.add(user.id)
  pendingIds.value = next
  const nextErrors = { ...rowError.value }
  delete nextErrors[user.id]
  rowError.value = nextErrors
  try {
    await deleteUser(user.id)
    users.value = users.value.filter((u) => u.id !== user.id)
    confirmingDeleteId.value = null
  } catch (error) {
    rowError.value = {
      ...rowError.value,
      [user.id]:
        error instanceof ApiError ? error.detail : 'Could not delete the user. Try again.',
    }
  } finally {
    const after = new Set(pendingIds.value)
    after.delete(user.id)
    pendingIds.value = after
  }
}

// --- Create-user form -------------------------------------------------------

const newUsername = ref('')
const newPassword = ref('')
const newDisplayName = ref('')
const newIsAdmin = ref(false)
const creating = ref(false)
const createError = ref<string | null>(null)
const createSuccess = ref<string | null>(null)

// Where the new user goes: 'current' (the operator's household), 'new', or
// an existing household's id as a string (a <select> value).
const newHousehold = ref<string>('current')
const newHouseholdName = ref('')
// '' leaves the role to the server: owner for an administrator, else member.
const newRole = ref<HouseholdRole | ''>('')

const ROLES: HouseholdRole[] = ['viewer', 'member', 'admin', 'owner']

const activeHousehold = computed(() => auth.user?.active_household ?? null)

/** Every household by name but the operator's own (offered first) and the erased ones. */
const otherHouseholds = ref<{ id: number; name: string }[]>([])

async function loadHouseholds(): Promise<void> {
  try {
    const storage = await getAdminStorage()
    otherHouseholds.value = storage.households
      .filter((h) => typeof h.name === 'string' && h.household_id !== activeHousehold.value?.id)
      .map((h) => ({ id: h.household_id, name: h.name as string }))
  } catch {
    // The form still offers this household and a new one.
    otherHouseholds.value = []
  }
  if (newHousehold.value === 'current') newHousehold.value = defaultChoice()
}

/**
 * The household the form starts on: the one the operator works in, or, for an
 * operator in none (the server then has no household to default to), the
 * first other one, else a new one.
 */
function defaultChoice(): string {
  if (activeHousehold.value) return 'current'
  const first = otherHouseholds.value[0]
  return first ? String(first.id) : 'new'
}

const isNewHousehold = computed(() => newHousehold.value === 'new')
const defaultRole = computed<HouseholdRole>(() => (newIsAdmin.value ? 'owner' : 'member'))

const canCreate = computed(
  () =>
    newUsername.value.trim() !== '' &&
    newPassword.value !== '' &&
    (!isNewHousehold.value || newHouseholdName.value.trim() !== '') &&
    !creating.value,
)

function householdNameFor(id: number | undefined): string | null {
  if (id === undefined) return null
  if (isNewHousehold.value) return newHouseholdName.value.trim()
  if (id === activeHousehold.value?.id) return activeHousehold.value.name
  return otherHouseholds.value.find((h) => h.id === id)?.name ?? null
}

function joinedMessage(username: string, id: number | undefined, role: HouseholdRole | undefined): string {
  const name = householdNameFor(id)
  if (!name || !role) return `Created ${username}.`
  const label = roleLabel(role).toLowerCase()
  const article = /^[aeiou]/.test(label) ? 'an' : 'a'
  return `Created ${username}, ${article} ${label} in ${name}.`
}

function createBody(): CreateUserBody {
  const base = {
    username: newUsername.value.trim(),
    password: newPassword.value,
    display_name: newDisplayName.value.trim() || undefined,
    is_admin: newIsAdmin.value,
  }
  if (isNewHousehold.value) return { ...base, new_household_name: newHouseholdName.value.trim() }
  const body: CreateUserBody = { ...base }
  if (newHousehold.value !== 'current') body.household_id = Number(newHousehold.value)
  if (newRole.value !== '') body.role = newRole.value
  return body
}

async function onCreateUser(): Promise<void> {
  if (!canCreate.value) return
  creating.value = true
  createError.value = null
  createSuccess.value = null
  try {
    const user = await createUser(createBody())
    createSuccess.value = joinedMessage(user.username, user.household_id, user.household_role)
    const founded = isNewHousehold.value
    newUsername.value = ''
    newPassword.value = ''
    newDisplayName.value = ''
    newIsAdmin.value = false
    newHousehold.value = defaultChoice()
    newHouseholdName.value = ''
    newRole.value = ''
    await Promise.all([loadUsers(), founded ? loadHouseholds() : Promise.resolve()])
  } catch (error) {
    createError.value =
      error instanceof ApiError ? error.detail : 'Could not create the user. Try again.'
  } finally {
    creating.value = false
  }
}

onMounted(() => {
  void loadUsers()
  void loadHouseholds()
})
</script>

<template>
  <p v-if="usersLoading" data-testid="users-loading" class="text-ink-secondary">
    Loading users…
  </p>
  <AppBanner v-else-if="usersError" variant="error" data-testid="users-error">
    {{ usersError }}
  </AppBanner>
  <div v-else class="space-y-6">
    <div class="card overflow-x-auto">
      <table class="w-full text-sm">
        <thead class="text-[13px] text-ink-secondary border-b border-line">
          <tr>
            <th class="text-left font-semibold px-4 py-3">Username</th>
            <th class="text-left font-semibold px-4 py-3">Display name</th>
            <th class="text-left font-semibold px-4 py-3">Role</th>
            <th class="text-left font-semibold px-4 py-3">Status</th>
            <th class="text-left font-semibold px-4 py-3">Created</th>
            <th class="text-left font-semibold px-4 py-3">Actions</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-line">
          <tr
            v-for="user in users"
            :key="user.id"
            :data-testid="`user-row-${user.id}`"
            class="hover:bg-tile"
          >
            <td class="px-4 py-3 text-ink font-medium">
              {{ user.username }}
            </td>
            <td class="px-4 py-3 text-ink-secondary">{{ user.display_name }}</td>
            <td class="px-4 py-3">
              <AppBadge>
                {{ user.is_admin ? 'Admin' : 'User' }}
              </AppBadge>
            </td>
            <td class="px-4 py-3">
              <AppBadge :colour="user.is_active ? 'green' : 'grey'">
                {{ user.is_active ? 'Active' : 'Inactive' }}
              </AppBadge>
            </td>
            <td class="px-4 py-3 text-ink-secondary whitespace-nowrap">
              {{ formatDate(user.created_at) }}
            </td>
            <td class="px-4 py-3">
              <div v-if="isCurrentUser(user)" class="text-xs text-ink-secondary">
                You
              </div>
              <div v-else class="flex flex-wrap gap-2">
                <button
                  type="button"
                  :data-testid="`user-toggle-admin-${user.id}`"
                  :disabled="pendingIds.has(user.id)"
                  class="rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer"
                  @click="toggleAdmin(user)"
                >
                  {{ user.is_admin ? 'Demote' : 'Promote' }}
                </button>
                <button
                  type="button"
                  :data-testid="`user-toggle-active-${user.id}`"
                  :disabled="pendingIds.has(user.id)"
                  class="rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer"
                  @click="toggleActive(user)"
                >
                  {{ user.is_active ? 'Deactivate' : 'Activate' }}
                </button>
                <template v-if="confirmingDeleteId === user.id">
                  <button
                    type="button"
                    :data-testid="`user-delete-confirm-${user.id}`"
                    :disabled="pendingIds.has(user.id)"
                    class="rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer"
                    @click="confirmDeleteUser(user)"
                  >
                    Confirm delete
                  </button>
                  <button
                    type="button"
                    :data-testid="`user-delete-cancel-${user.id}`"
                    :disabled="pendingIds.has(user.id)"
                    class="rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer"
                    @click="cancelDeleteUser"
                  >
                    Cancel
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  :data-testid="`user-delete-${user.id}`"
                  :disabled="pendingIds.has(user.id)"
                  class="rounded-sm border border-control-border bg-panel px-2.5 py-1 text-xs font-medium text-ink hover:bg-tile disabled:opacity-50 cursor-pointer"
                  @click="requestDeleteUser(user)"
                >
                  Delete
                </button>
              </div>
              <p
                v-if="rowError[user.id]"
                :data-testid="`user-error-${user.id}`"
                class="mt-1 text-xs text-error-ink"
              >
                {{ rowError[user.id] }}
              </p>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Create user -->
    <div :class="cardClass">
      <h2 class="text-base font-[650] text-ink mb-4">Create user</h2>
      <div
        v-if="createError"
        data-testid="create-user-error"
        role="alert"
        class="mb-4 bg-deficit-tint rounded-md px-4 py-3 text-sm text-error-ink"
      >
        {{ createError }}
      </div>
      <p
        v-if="createSuccess"
        data-testid="create-user-success"
        role="status"
        class="mb-4 text-sm text-ink-secondary"
      >
        {{ createSuccess }}
      </p>
      <form class="space-y-4" data-testid="create-user-form" @submit.prevent="onCreateUser">
        <AppInput id="new-username" v-model="newUsername" label="Username" autocomplete="off" />
        <AppInput
          id="new-password"
          v-model="newPassword"
          type="password"
          label="Password"
          autocomplete="new-password"
        />
        <AppInput
          id="new-display-name"
          v-model="newDisplayName"
          label="Display name (optional)"
          autocomplete="off"
        />
        <label class="flex items-center gap-2">
          <input
            v-model="newIsAdmin"
            type="checkbox"
            data-testid="new-is-admin"
            class="form-checkbox text-brand-fill"
          />
          <span class="text-sm font-medium text-ink">Administrator</span>
        </label>
        <div class="flex flex-wrap items-end gap-3">
          <div>
            <label for="new-user-household" class="filter-label">Household</label>
            <select
              id="new-user-household"
              v-model="newHousehold"
              class="form-select"
              data-testid="new-user-household"
            >
              <option v-if="activeHousehold" value="current">
                This household ({{ activeHousehold.name }})
              </option>
              <option v-for="h in otherHouseholds" :key="h.id" :value="String(h.id)">
                {{ h.name }}
              </option>
              <option value="new">A new household…</option>
            </select>
          </div>
          <div v-if="isNewHousehold">
            <label for="new-user-household-name" class="filter-label">New household name</label>
            <input
              id="new-user-household-name"
              v-model="newHouseholdName"
              type="text"
              autocomplete="off"
              :maxlength="MAX_HOUSEHOLD_NAME"
              class="form-input"
              data-testid="new-user-household-name"
            />
          </div>
          <div v-else>
            <label for="new-user-role" class="filter-label">Role</label>
            <select id="new-user-role" v-model="newRole" class="form-select" data-testid="new-user-role">
              <option value="">Default ({{ roleLabel(defaultRole) }})</option>
              <option v-for="r in ROLES" :key="r" :value="r">{{ roleLabel(r) }}</option>
            </select>
          </div>
        </div>
        <p v-if="isNewHousehold" class="text-xs text-ink-secondary">
          The user owns the new household.
        </p>
        <AppButton type="submit" data-testid="create-user-submit" :disabled="!canCreate" :busy="creating">
          {{ creating ? 'Creating…' : 'Create user' }}
        </AppButton>
      </form>
    </div>
  </div>
</template>
