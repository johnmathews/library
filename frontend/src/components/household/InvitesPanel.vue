<script setup lang="ts">
/**
 * The Invites tab of the household page (mockup 261203-household-settings),
 * for admins and owners.
 *
 * "Invite someone" makes an invite link (POST /api/household/invites). The
 * answer carries the link once (docs/api.md §1.26.3): it is shown here with a
 * Copy link button and never again. When mail is on, the server also mails the
 * link to the invite's address (docs/accounts.md §1.3). "Waiting to be
 * accepted" lists the pending invites, each with Withdraw.
 *
 * The data loads the first time the tab shows (`active`), not on mount.
 */
import { ref, watch } from 'vue'
import { AppBanner, AppButton, AppInput, AppSelect, ConfirmDialog, type SelectItem } from '@/components/app'
import { ApiError } from '@/api/client'
import { createInvite, listInvites, roleLabel, withdrawInvite, type Household, type Invite } from '@/api/households'
import type { HouseholdRole } from '@/stores/auth'

const props = withDefaults(defineProps<{ household: Household; active?: boolean }>(), { active: false })

/** Owner is not invitable (§1.26.3): make someone an owner once they joined. */
const ROLE_ITEMS: SelectItem[] = (['admin', 'member', 'viewer'] as HouseholdRole[]).map((role) => ({
  value: role,
  text: roleLabel(role),
}))

const invites = ref<Invite[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadError = ref(false)
/** The last refused withdrawal, in the server's words. */
const listError = ref('')

const email = ref('')
const role = ref<string>('member')
const emailError = ref('')
const formError = ref('')
const creating = ref(false)

/** The invite just made, with its one-time link. */
const created = ref<{ id: number; email: string; url: string; local: boolean } | null>(null)
const copyStatus = ref('')
const linkInput = ref<HTMLInputElement | null>(null)

const hostName = window.location.host

const withdrawing = ref<Invite | null>(null)
const pending = ref(new Set<number>())

const dateFormat = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })

function formatDate(iso: string): string {
  const parsed = new Date(iso)
  return Number.isNaN(parsed.getTime()) ? iso : dateFormat.format(parsed)
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = false
  try {
    invites.value = await listInvites()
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

const EMAIL_SHAPE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

function validate(value: string): string {
  if (!value) return 'Enter an email address'
  if (!EMAIL_SHAPE.test(value)) return 'Enter an email address in the correct format, like name@example.com'
  return ''
}

async function submit(): Promise<void> {
  if (creating.value) return
  const value = email.value.trim()
  emailError.value = validate(value)
  formError.value = ''
  if (emailError.value) return
  creating.value = true
  try {
    const invite = await createInvite(value, role.value as HouseholdRole)
    // The server sends a path when it has no public address set
    // (LIBRARY_PUBLIC_BASE_URL); the link passed on must be whole, and then
    // only works where this page does (say, on the home network).
    const link = invite.url ?? (invite.token ? `/invite#token=${invite.token}` : '')
    const local = !/^https?:\/\//.test(link)
    created.value = link
      ? { id: invite.id, email: invite.email, url: new URL(link, window.location.origin).href, local }
      : null
    if (!link) formError.value = 'The invite link wasn’t created. Withdraw this invite and try again.'
    // The list never holds the token or the link.
    const listed: Invite = {
      id: invite.id,
      email: invite.email,
      role: invite.role,
      created_at: invite.created_at,
      expires_at: invite.expires_at,
      invited_by_user_id: invite.invited_by_user_id,
    }
    copyStatus.value = ''
    invites.value = [listed, ...invites.value.filter((i) => i.id !== invite.id)]
    email.value = ''
  } catch (err: unknown) {
    if (err instanceof ApiError && err.status === 422 && err.detail) emailError.value = err.detail
    else if (err instanceof ApiError && err.status < 500 && err.detail) formError.value = err.detail
    else formError.value = 'The invite link wasn’t created. Try again.'
  } finally {
    creating.value = false
  }
}

async function copyLink(): Promise<void> {
  if (!created.value) return
  try {
    await navigator.clipboard.writeText(created.value.url)
    copyStatus.value = 'Link copied.'
  } catch {
    linkInput.value?.focus()
    linkInput.value?.select()
    copyStatus.value = 'Select the link and copy it.'
  }
}

function askWithdraw(invite: Invite): void {
  listError.value = ''
  withdrawing.value = invite
}

async function confirmWithdraw(): Promise<void> {
  const invite = withdrawing.value
  withdrawing.value = null
  if (!invite || pending.value.has(invite.id)) return
  pending.value = new Set(pending.value).add(invite.id)
  try {
    await withdrawInvite(invite.id)
    invites.value = invites.value.filter((i) => i.id !== invite.id)
    if (created.value?.id === invite.id) created.value = null
  } catch (err: unknown) {
    listError.value =
      err instanceof ApiError && err.status < 500 && err.detail
        ? err.detail
        : `The invite for ${invite.email} wasn’t withdrawn. Try again.`
  } finally {
    const next = new Set(pending.value)
    next.delete(invite.id)
    pending.value = next
  }
}
</script>

<template>
  <div class="space-y-4">
    <section class="card p-5" aria-labelledby="invite-someone-title" data-testid="invite-form-card">
      <h2 id="invite-someone-title" class="mb-3 text-base font-[650] text-ink">Invite someone</h2>
      <!-- Top-aligned, the button dropped by a label's height: an error under
           the email field then leaves the select and button where they were. -->
      <form class="flex flex-col gap-3 sm:flex-row sm:items-start" novalidate @submit.prevent="submit">
        <AppInput
          id="invite-email"
          v-model="email"
          class="min-w-0 sm:flex-1"
          label="Email"
          type="email"
          inputmode="email"
          autocomplete="off"
          :spellcheck="false"
          :error-message="emailError || undefined"
          testid="invite-email"
        />
        <AppSelect id="invite-role" v-model="role" class="sm:w-36" label="Role" :items="ROLE_ITEMS" testid="invite-role" />
        <AppButton
          type="submit"
          class="shrink-0 sm:mt-6"
          :aria-busy="creating ? 'true' : undefined"
          data-testid="invite-create"
        >
          {{ creating ? 'Creating…' : 'Create invite link' }}
        </AppButton>
      </form>
      <p v-if="formError" class="mt-3 text-sm text-error-ink" role="alert" data-testid="invite-error">
        {{ formError }}
      </p>

      <div v-if="created" class="mt-4 space-y-3">
        <AppBanner :key="created.id" variant="success" :title="`Invite link for ${created.email}`" data-testid="invite-created">
          <p class="text-sm">
            Copy it now. It is shown only this once. Library sends no email, so pass it on yourself. It works for 7
            days.
          </p>
        </AppBanner>
        <div class="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div class="min-w-0 sm:flex-1">
            <label for="invite-link" class="mb-1 block text-sm font-medium text-ink">Link</label>
            <input
              id="invite-link"
              ref="linkInput"
              class="form-input w-full font-mono text-sm"
              type="text"
              readonly
              :value="created.url"
              aria-describedby="invite-copy-status"
              data-testid="invite-link"
              @focus="($event.target as HTMLInputElement).select()"
            />
          </div>
          <AppButton type="button" variant="secondary" class="shrink-0" data-testid="invite-copy" @click="copyLink">
            <svg class="mr-1.5 h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="8" y="8" width="11" height="11" rx="2" />
              <path d="M5 15V6a1 1 0 0 1 1-1h9" />
            </svg>
            Copy link
          </AppButton>
        </div>
        <p v-if="created.local" class="text-sm text-ink-secondary" data-testid="invite-link-local">
          The link uses the address you opened Library with, {{ hostName }}. Someone who cannot reach that
          address cannot open it.
        </p>
        <p id="invite-copy-status" class="min-h-5 text-sm text-ink-secondary" role="status" data-testid="invite-copy-status">
          {{ copyStatus }}
        </p>
      </div>
    </section>

    <section class="card p-5" aria-labelledby="invites-pending-title" data-testid="invites-pending-card">
      <h2 id="invites-pending-title" class="mb-1 text-base font-[650] text-ink">Waiting to be accepted</h2>
      <p v-if="loading" class="py-2 text-sm text-ink-secondary" data-testid="invites-loading">Loading invites…</p>
      <div v-else-if="loadError" class="py-2 text-sm" role="alert" data-testid="invites-load-error">
        <span class="text-error-ink">Invites didn’t load.</span>
        <button
          type="button"
          class="ml-2 cursor-pointer font-[650] text-brand hover:underline"
          data-testid="invites-retry"
          @click="load"
        >
          Try again
        </button>
      </div>
      <template v-else-if="loaded">
        <p v-if="listError" class="my-2 text-sm text-error-ink" role="alert" data-testid="invites-error">
          {{ listError }}
        </p>
        <p v-if="invites.length === 0" class="py-2 text-sm text-ink-secondary" data-testid="invites-empty">
          No invites are waiting.
        </p>
        <div v-else class="overflow-x-auto">
          <table class="w-full text-sm">
            <thead class="border-b border-line text-[13px] text-ink-secondary">
              <tr>
                <th scope="col" class="py-3 pr-4 text-left font-semibold">Email</th>
                <th scope="col" class="py-3 pr-4 text-left font-semibold">Role</th>
                <th scope="col" class="py-3 pr-4 text-left font-semibold">Expires</th>
                <th scope="col" class="py-3 text-right font-semibold"><span class="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr
                v-for="invite in invites"
                :key="invite.id"
                class="text-[15px] text-ink hover:bg-tile"
                :data-testid="`invite-row-${invite.id}`"
              >
                <td class="break-all py-3 pr-4">{{ invite.email }}</td>
                <td class="py-3 pr-4">{{ roleLabel(invite.role) }}</td>
                <td class="whitespace-nowrap py-3 pr-4">{{ formatDate(invite.expires_at) }}</td>
                <td class="py-3 text-right">
                  <button
                    type="button"
                    class="cursor-pointer text-sm font-[650] text-brand hover:underline disabled:cursor-default disabled:opacity-50"
                    :disabled="pending.has(invite.id)"
                    :data-testid="`invite-withdraw-${invite.id}`"
                    @click="askWithdraw(invite)"
                  >
                    Withdraw<span class="sr-only"> the invite for {{ invite.email }}</span>
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </section>

    <ConfirmDialog
      :open="withdrawing !== null"
      :title="`Withdraw the invite for ${withdrawing?.email ?? ''}?`"
      message="The link stops working. You can create a new invite later."
      confirm-label="Withdraw invite"
      data-testid="invite-withdraw-dialog"
      @confirm="confirmWithdraw"
      @cancel="withdrawing = null"
    />
  </div>
</template>
