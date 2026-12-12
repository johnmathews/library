<script setup lang="ts">
/**
 * Settings → Account (mockup 261203-account-pages, option 3A): three cards,
 * all in view.
 *
 *   - Email: the address and whether it is confirmed, with "Send the link
 *     again" while it is not (POST /api/auth/verify-email/resend).
 *   - Change password, in place (POST /api/auth/password). The server signs
 *     out every other session; this one stays.
 *   - Delete your account: what goes, the password, then one more question
 *     (DELETE /api/auth/me). On success the sign-in page loads afresh, so
 *     nothing of the account stays in memory (D13).
 *
 * A public-demo account (`auth.isDemo`) sees the Email card only: it has no
 * password, and the nightly reset deletes it.
 *
 * Every call goes through api/account.ts (docs/api.md §1.9).
 */
import { computed, ref } from 'vue'
import { AppButton, AppInput, ConfirmDialog } from '@/components/app'
import { changePassword, deleteAccount, PASSWORD_HINT, resendVerification } from '@/api/account'
import { ApiError } from '@/api/client'
import { refusal } from '@/components/account/refusal'
import { useAuthStore } from '@/stores/auth'
import { hardNavigate } from '@/utils/hardNavigate'

const auth = useAuthStore()
const email = computed(() => auth.user?.email ?? null)
const verified = computed(() => auth.user?.email_verified === true)

// --- Email --------------------------------------------------------------------

const resending = ref(false)
const resendStatus = ref('')

async function resend(): Promise<void> {
  if (resending.value || !email.value) return
  resending.value = true
  resendStatus.value = ''
  try {
    await resendVerification(email.value)
    resendStatus.value = `A new link is on its way to ${email.value}.`
  } catch (error: unknown) {
    resendStatus.value = refusal(error).text
  } finally {
    resending.value = false
  }
}

// --- Change password ------------------------------------------------------------

const currentPassword = ref('')
const newPassword = ref('')
const currentError = ref('')
const newError = ref('')
const passwordFormError = ref('')
const passwordDone = ref(false)
const changing = ref(false)

async function onChangePassword(): Promise<void> {
  if (changing.value) return
  currentError.value = currentPassword.value ? '' : 'Enter your current password'
  newError.value = newPassword.value ? '' : 'Enter a new password'
  passwordFormError.value = ''
  passwordDone.value = false
  if (currentError.value || newError.value) return
  changing.value = true
  try {
    await changePassword(currentPassword.value, newPassword.value)
    currentPassword.value = ''
    newPassword.value = ''
    passwordDone.value = true
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 403 && error.detail) currentError.value = error.detail
    else if (error instanceof ApiError && error.status === 422 && error.detail) newError.value = error.detail
    else passwordFormError.value = refusal(error).text
  } finally {
    changing.value = false
  }
}

// --- Delete -------------------------------------------------------------------

const deletePassword = ref('')
const deletePasswordError = ref('')
const deleteError = ref('')
const confirming = ref(false)
const deleting = ref(false)

function askToDelete(): void {
  deleteError.value = ''
  deletePasswordError.value = deletePassword.value ? '' : 'Enter your password'
  if (deletePasswordError.value) return
  confirming.value = true
}

async function confirmDelete(): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteAccount(deletePassword.value)
    // The account and its sessions are gone: a fresh page, signed out.
    hardNavigate('/login')
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 403 && error.detail) deletePasswordError.value = error.detail
    else if (error instanceof ApiError && error.status === 409 && error.detail) deleteError.value = error.detail
    else deleteError.value = `Your account was not deleted. ${refusal(error).text}`
    confirming.value = false
    deleting.value = false
  }
}
</script>

<template>
  <div class="space-y-4">
    <section class="card p-5 space-y-3" aria-labelledby="account-email-title" data-testid="account-email">
      <h2 id="account-email-title" class="text-base font-[650] text-ink">Email</h2>
      <template v-if="email">
        <div class="flex flex-wrap items-center gap-3">
          <span class="break-all text-[15px] text-ink">{{ email }}</span>
          <span
            class="rounded-full px-2.5 py-0.5 text-[13px] font-medium"
            :class="verified ? 'bg-brand-tint text-brand-on-tint' : 'bg-attention-tint text-attention'"
            data-testid="account-email-state"
          >{{ verified ? 'Confirmed' : 'Not confirmed yet' }}</span>
        </div>
        <template v-if="!verified">
          <p class="text-sm text-ink-secondary">
            Open the link in the mail Library sent. No mail? It can take a few minutes, and may be in spam.
          </p>
          <div>
            <AppButton
              type="button"
              variant="secondary"
              :busy="resending"
              busy-label="Sending…"
              data-testid="account-resend"
              @click="resend"
            >
              Send the link again
            </AppButton>
          </div>
          <p class="min-h-5 text-sm text-ink-secondary" role="status" data-testid="account-resend-status">
            {{ resendStatus }}
          </p>
        </template>
      </template>
      <p v-else class="text-sm text-ink-secondary">This account has no email address.</p>
    </section>

    <!-- A demo account has no password to change, and the nightly reset
         deletes it (docs/frontend.md "Demo accounts"). -->
    <section v-if="!auth.isDemo" class="card p-5 space-y-3" aria-labelledby="account-password-title">
      <h2 id="account-password-title" class="text-base font-[650] text-ink">Change password</h2>
      <form class="space-y-3" novalidate data-testid="account-password-form" @submit.prevent="onChangePassword">
        <!-- A hidden username lets a password manager file the new password
             under the right account. -->
        <input type="text" class="sr-only" autocomplete="username" :value="email ?? auth.user?.username" tabindex="-1" aria-hidden="true" readonly />
        <div class="grid gap-3 sm:grid-cols-2 sm:items-start">
          <AppInput
            id="current-password"
            v-model="currentPassword"
            label="Current password"
            type="password"
            autocomplete="current-password"
            revealable
            :error-message="currentError || undefined"
          />
          <AppInput
            id="account-new-password"
            v-model="newPassword"
            label="New password"
            type="password"
            autocomplete="new-password"
            revealable
            :error-message="newError || undefined"
          />
        </div>
        <p class="text-sm text-ink-secondary">
          {{ PASSWORD_HINT }} Every other device you are signed in on is signed out.
        </p>
        <AppButton type="submit" :busy="changing" busy-label="Changing password…">Change password</AppButton>
        <p v-if="passwordFormError" class="text-sm text-error-ink" role="alert">{{ passwordFormError }}</p>
        <p v-if="passwordDone" class="text-sm text-ink" role="status" data-testid="account-password-done">
          Password changed. Every other device was signed out.
        </p>
      </form>
    </section>

    <section v-if="!auth.isDemo" class="card p-5 space-y-3" aria-labelledby="account-delete-title" data-testid="account-delete">
      <h2 id="account-delete-title" class="text-base font-[650] text-error-ink">Delete your account</h2>
      <p class="text-sm text-ink-secondary">This deletes, for good:</p>
      <ul class="list-disc space-y-1 pl-5 text-sm text-ink">
        <li>Every household where you are the only member, with every document in it.</li>
        <li>Your Ask conversations, saved views, exports, sign-ins and connected apps, everywhere.</li>
        <li>In households you share, your documents, notes and comments stay, with no name on them.</li>
      </ul>
      <p class="text-sm text-ink-secondary">
        If you are the only owner of a household that has other members, make one of them an owner first.
      </p>
      <form class="flex flex-wrap items-start gap-3" novalidate data-testid="account-delete-form" @submit.prevent="askToDelete">
        <AppInput
          id="delete-password"
          v-model="deletePassword"
          class="flex-[1_1_220px]"
          label="Your password"
          type="password"
          autocomplete="current-password"
          :error-message="deletePasswordError || undefined"
        />
        <!-- No red button (design system: Button); the outline in error ink, as
             Household's delete. Dropped by a label's height to sit by the field. -->
        <button
          type="submit"
          :disabled="deleting"
          class="btn mt-6 bg-panel border-error-ink text-error-ink hover:bg-tile disabled:opacity-60"
          data-testid="account-delete-submit"
        >
          Delete my account
        </button>
      </form>
      <p v-if="deleteError" class="text-sm text-error-ink" role="alert" data-testid="account-delete-error">
        {{ deleteError }}
      </p>
    </section>

    <ConfirmDialog
      v-if="!auth.isDemo"
      :open="confirming"
      title="Delete your account for good?"
      message="Every household where you are the only member goes with it, with every document in it. It cannot be undone."
      confirm-label="Delete my account"
      :busy="deleting"
      data-testid="account-delete-dialog"
      @confirm="confirmDelete"
      @cancel="confirming = false"
    />
  </div>
</template>
