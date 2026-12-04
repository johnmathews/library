<script setup lang="ts">
/**
 * The Members tab of the household page (mockup 261203-household-settings).
 *
 * A table of the household's members: name, role, the day they joined, and
 * Remove. The role is a select only where your role may change that member
 * (docs/api.md §1.26.2): an owner changes anyone, an admin changes members
 * and viewers and may grant admin, member or viewer. Nobody changes their own
 * row here. A change is sent at once; a refusal puts the role back and shows
 * the server's reason. Members and viewers see the table read-only.
 *
 * One markup serves both widths: below 640px each row is a grid (a list, as
 * the mockup's phone screen), so every control exists once and keeps its id.
 *
 * The data loads the first time the tab shows (`active`), not on mount.
 */
import { computed, ref, watch } from 'vue'
import { AppSelect, ConfirmDialog, type SelectItem } from '@/components/app'
import { ApiError } from '@/api/client'
import { changeMemberRole, listMembers, removeMember, roleLabel, type Household, type Member } from '@/api/households'
import { useAuthStore, type HouseholdRole } from '@/stores/auth'
import LeaveHouseholdCard from './LeaveHouseholdCard.vue'

const props = withDefaults(defineProps<{ household: Household; active?: boolean }>(), { active: false })

const auth = useAuthStore()

const members = ref<Member[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadError = ref(false)
/** The last refused change or removal, in the server's words. */
const error = ref('')
/** Members with a change or removal on its way. */
const pending = ref(new Set<number>())
const removing = ref<Member | null>(null)

const dateFormat = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })

function formatDate(iso: string): string {
  const parsed = new Date(iso)
  return Number.isNaN(parsed.getTime()) ? iso : dateFormat.format(parsed)
}

function isMe(member: Member): boolean {
  return member.user_id === auth.user?.id
}

/** §1.26.2: owner → anyone; admin → members and viewers; nobody → themselves. */
function canManage(member: Member): boolean {
  if (isMe(member)) return false
  if (props.household.role === 'owner') return true
  if (props.household.role === 'admin') return member.role === 'member' || member.role === 'viewer'
  return false
}

const GRANTABLE: Record<HouseholdRole, HouseholdRole[]> = {
  owner: ['owner', 'admin', 'member', 'viewer'],
  admin: ['admin', 'member', 'viewer'],
  member: [],
  viewer: [],
}

const roleItems = computed<SelectItem[]>(() =>
  GRANTABLE[props.household.role].map((role) => ({ value: role, text: roleLabel(role) })),
)

const onlyOwner = computed(
  () =>
    loaded.value &&
    props.household.role === 'owner' &&
    members.value.filter((m) => m.role === 'owner' && !isMe(m)).length === 0,
)

async function load(): Promise<void> {
  loading.value = true
  loadError.value = false
  try {
    members.value = await listMembers()
    loaded.value = true
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

watch(
  () => props.active,
  (active) => {
    if (active && !loaded.value && !loading.value) void load()
  },
  { immediate: true },
)

function refusal(err: unknown, fallback: string): string {
  return err instanceof ApiError && err.status < 500 && err.detail ? err.detail : fallback
}

function setPending(id: number, on: boolean): void {
  const next = new Set(pending.value)
  if (on) next.add(id)
  else next.delete(id)
  pending.value = next
}

async function changeRole(member: Member, value: string): Promise<void> {
  const role = value as HouseholdRole
  if (role === member.role || pending.value.has(member.user_id)) return
  const previous = member.role
  error.value = ''
  member.role = role
  setPending(member.user_id, true)
  try {
    Object.assign(member, await changeMemberRole(member.user_id, role))
  } catch (err: unknown) {
    member.role = previous
    error.value = refusal(err, `${member.display_name}’s role didn’t change. Try again.`)
  } finally {
    setPending(member.user_id, false)
  }
}

function askRemove(member: Member): void {
  error.value = ''
  removing.value = member
}

async function confirmRemove(): Promise<void> {
  const member = removing.value
  removing.value = null
  if (!member || pending.value.has(member.user_id)) return
  setPending(member.user_id, true)
  try {
    await removeMember(member.user_id)
    members.value = members.value.filter((m) => m.user_id !== member.user_id)
  } catch (err: unknown) {
    error.value = refusal(err, `${member.display_name} wasn’t removed. Try again.`)
  } finally {
    setPending(member.user_id, false)
  }
}
</script>

<template>
  <div class="space-y-4">
    <section class="card px-5 py-2" aria-label="Members" data-testid="members-panel">
      <p v-if="loading" class="py-3 text-sm text-ink-secondary" data-testid="members-loading">Loading members…</p>
      <div v-else-if="loadError" class="py-3 text-sm" role="alert" data-testid="members-load-error">
        <span class="text-error-ink">Members didn’t load.</span>
        <button
          type="button"
          class="ml-2 cursor-pointer font-[650] text-brand hover:underline"
          data-testid="members-retry"
          @click="load"
        >
          Try again
        </button>
      </div>
      <template v-else-if="loaded">
        <p v-if="error" class="mt-3 text-sm text-error-ink" role="alert" data-testid="members-error">{{ error }}</p>
        <table class="block w-full text-sm sm:table">
          <thead class="hidden border-b border-line text-[13px] text-ink-secondary sm:table-header-group">
            <tr>
              <th scope="col" class="py-3 pr-4 text-left font-semibold">Name</th>
              <th scope="col" class="py-3 pr-4 text-left font-semibold">Role</th>
              <th scope="col" class="py-3 pr-4 text-left font-semibold">Joined</th>
              <th scope="col" class="py-3 text-right font-semibold"><span class="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody class="block divide-y divide-line sm:table-row-group">
            <tr
              v-for="member in members"
              :key="member.user_id"
              class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2 py-4 sm:table-row sm:py-0 sm:hover:bg-tile"
              :data-testid="`member-row-${member.user_id}`"
            >
              <td class="min-w-0 sm:py-3 sm:pr-4">
                <div class="text-[15px] text-ink">{{ member.display_name }}</div>
                <div class="text-[13px] text-ink-secondary">
                  {{ member.username }}<template v-if="isMe(member)"> · you</template><span class="sm:hidden">
                    · joined {{ formatDate(member.joined_at) }}</span>
                </div>
              </td>
              <td class="justify-self-end sm:py-3 sm:pr-4">
                <AppSelect
                  v-if="canManage(member)"
                  :id="`member-role-${member.user_id}`"
                  :model-value="member.role"
                  :label="`Role of ${member.display_name}`"
                  hide-label
                  :items="roleItems"
                  :testid="`member-role-${member.user_id}`"
                  class="sm:w-52"
                  @update:model-value="changeRole(member, $event)"
                />
                <span v-else class="text-[13px] text-ink-secondary sm:text-[15px] sm:text-ink">
                  {{ roleLabel(member.role) }}
                </span>
              </td>
              <td class="hidden whitespace-nowrap py-3 pr-4 text-[15px] text-ink sm:table-cell">
                {{ formatDate(member.joined_at) }}
              </td>
              <td class="col-span-2 max-sm:empty:hidden sm:py-3 sm:text-right">
                <button
                  v-if="canManage(member)"
                  type="button"
                  class="cursor-pointer text-sm font-[650] text-brand hover:underline disabled:cursor-default disabled:opacity-50"
                  :disabled="pending.has(member.user_id)"
                  :data-testid="`member-remove-${member.user_id}`"
                  @click="askRemove(member)"
                >
                  Remove<span class="sr-only"> {{ member.display_name }}</span>
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </template>
    </section>

    <LeaveHouseholdCard :household="props.household" :only-owner="onlyOwner" />

    <ConfirmDialog
      :open="removing !== null"
      :title="`Remove ${removing?.display_name ?? ''} from ${props.household.name}?`"
      :message="`${removing?.display_name ?? ''} loses access to ${props.household.name}. Their API tokens and app connections for this household are revoked.`"
      confirm-label="Remove member"
      data-testid="remove-member-dialog"
      @confirm="confirmRemove"
      @cancel="removing = null"
    />
  </div>
</template>
