<script setup lang="ts">
/**
 * A forgotten password: the account's email address, then a mail with a link
 * to /reset-password. The answer is the same whether or not the address has
 * an account (docs/api.md §1.9), so the page never says which.
 */
import { ref } from 'vue'
import { RouterLink } from 'vue-router'
import { AppButton, AppErrorSummary, AppInput, type ErrorSummaryItem } from '@/components/app'
import AccountCard from '@/components/account/AccountCard.vue'
import { refusal } from '@/components/account/refusal'
import { forgotPassword } from '@/api/account'
import { ApiError } from '@/api/client'

const email = ref('')
const emailError = ref('')
const summary = ref<ErrorSummaryItem[]>([])
const summaryTitle = ref<string | undefined>()
const sending = ref(false)
/** The address the link went to, once sent. */
const sentTo = ref('')

async function onSubmit(): Promise<void> {
  if (sending.value) return
  const value = email.value.trim()
  emailError.value = ''
  summary.value = []
  summaryTitle.value = undefined
  if (!value) {
    emailError.value = 'Enter your email address'
    summary.value = [{ text: emailError.value, href: '#email' }]
    return
  }
  sending.value = true
  try {
    await forgotPassword(value)
    sentTo.value = value
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 422 && error.detail) {
      emailError.value = error.detail
      summary.value = [{ text: error.detail, href: '#email' }]
    } else {
      const { title, text } = refusal(error)
      summaryTitle.value = title
      summary.value = [{ text }]
    }
  } finally {
    sending.value = false
  }
}
</script>

<template>
  <AccountCard>
    <template v-if="sentTo">
      <h1 class="text-2xl font-[650] text-ink mb-2">Check your email</h1>
      <p class="text-ink-secondary">
        If an account uses {{ sentTo }}, a link to choose a new password is on its way. Open it on any device.
      </p>
    </template>
    <template v-else>
      <h1 class="text-2xl font-[650] text-ink mb-2">Reset your password</h1>
      <p class="text-ink-secondary mb-6">
        Enter the email address of your account. A link to choose a new password is sent there.
      </p>
      <AppErrorSummary v-if="summary.length" :errors="summary" :title="summaryTitle" />
      <form class="space-y-4" novalidate @submit.prevent="onSubmit">
        <AppInput
          id="email"
          v-model="email"
          label="Email"
          type="email"
          inputmode="email"
          autocomplete="email"
          :spellcheck="false"
          :error-message="emailError || undefined"
        />
        <AppButton type="submit" class="w-full" :busy="sending" busy-label="Sending…">Send the link</AppButton>
      </form>
    </template>
    <p class="mt-5 text-center text-sm">
      <RouterLink to="/login" class="font-medium text-brand hover:underline" data-testid="back-to-login">
        Back to sign in
      </RouterLink>
    </p>
  </AccountCard>
</template>
