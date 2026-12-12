<script setup lang="ts">
/**
 * A new password from a mail's link, `/reset-password#token=...`. The token
 * is in the fragment, which no server sees. On success every session is
 * signed out (docs/api.md §1.9), so the page sends the person to sign in again,
 * and the spent token leaves the address bar.
 */
import { ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { AppButton, AppErrorSummary, AppInput, type ErrorSummaryItem } from '@/components/app'
import AccountCard from '@/components/account/AccountCard.vue'
import { refusal } from '@/components/account/refusal'
import { PASSWORD_HINT, resetPassword } from '@/api/account'
import { ApiError } from '@/api/client'
import { tokenFromHash } from '@/utils/inviteToken'

const route = useRoute()
const router = useRouter()

const token = tokenFromHash(route.hash)
const state = ref<'form' | 'done' | 'broken'>(token ? 'form' : 'broken')
/** Why the link does not work, in the server's words when it said. */
const brokenReason = ref('')
const password = ref('')
const passwordError = ref('')
const summary = ref<ErrorSummaryItem[]>([])
const summaryTitle = ref<string | undefined>()
const saving = ref(false)

async function onSubmit(): Promise<void> {
  if (saving.value) return
  passwordError.value = ''
  summary.value = []
  summaryTitle.value = undefined
  if (!password.value) {
    passwordError.value = 'Enter a new password'
    summary.value = [{ text: passwordError.value, href: '#new-password' }]
    return
  }
  saving.value = true
  try {
    await resetPassword(token, password.value)
    state.value = 'done'
    void router.replace({ hash: '' })
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 400) {
      brokenReason.value = error.detail
      state.value = 'broken'
    } else if (error instanceof ApiError && error.status === 422 && error.detail) {
      // The policy's reason; the link still works.
      passwordError.value = error.detail
      summary.value = [{ text: error.detail, href: '#new-password' }]
    } else {
      const { title, text } = refusal(error)
      summaryTitle.value = title
      summary.value = [{ text }]
    }
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <AccountCard>
    <template v-if="state === 'done'">
      <h1 class="text-2xl font-[650] text-ink mb-2">Password changed</h1>
      <p class="text-ink-secondary mb-6">Every device was signed out. Sign in with the new password.</p>
      <!-- A plain link, so a fresh page: the reset revoked every session, and a
           browser that was signed in still holds its user in the store, which
           a router push would carry past /login to pages that answer 401. -->
      <AppButton href="/login" class="w-full" data-testid="sign-in-again">Sign in</AppButton>
    </template>
    <template v-else-if="state === 'broken'">
      <h1 class="text-2xl font-[650] text-ink mb-2">This link does not work</h1>
      <p class="text-ink-secondary mb-6">
        {{ brokenReason || 'It is incomplete, used or too old.' }} Ask for a new one.
      </p>
      <AppButton to="/forgot-password" class="w-full" data-testid="ask-new-link">Ask for a new link</AppButton>
    </template>
    <template v-else>
      <h1 class="text-2xl font-[650] text-ink mb-6">Choose a new password</h1>
      <AppErrorSummary v-if="summary.length" :errors="summary" :title="summaryTitle" />
      <form class="space-y-4" novalidate @submit.prevent="onSubmit">
        <AppInput
          id="new-password"
          v-model="password"
          label="New password"
          type="password"
          autocomplete="new-password"
          :hint="PASSWORD_HINT"
          revealable
          :error-message="passwordError || undefined"
        />
        <AppButton type="submit" class="w-full" :busy="saving" busy-label="Saving…">Save the new password</AppButton>
        <p class="text-sm text-ink-secondary">Every device signed in to this account is signed out, so sign in again afterwards.</p>
      </form>
    </template>
    <p class="mt-5 text-center text-sm">
      <RouterLink to="/login" class="font-medium text-brand hover:underline">Back to sign in</RouterLink>
    </p>
  </AccountCard>
</template>
