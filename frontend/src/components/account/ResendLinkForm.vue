<script setup lang="ts">
/**
 * "Send a new confirmation link": an email address, then
 * POST /api/auth/verify-email/resend. The answer is the same whether or not
 * the address is waiting to be confirmed (docs/api.md §1.9), so the page never
 * says which. Used where someone cannot sign in yet: the signup page and a
 * confirmation link that no longer works.
 */
import { ref } from 'vue'
import { AppButton, AppInput } from '@/components/app'
import { refusal } from '@/components/account/refusal'
import { resendVerification } from '@/api/account'
import { ApiError } from '@/api/client'

const email = ref('')
const emailError = ref('')
const status = ref('')
const sending = ref(false)

async function onSubmit(): Promise<void> {
  if (sending.value) return
  const value = email.value.trim()
  status.value = ''
  emailError.value = value ? '' : 'Enter your email address'
  if (emailError.value) return
  sending.value = true
  try {
    await resendVerification(value)
    status.value = `If ${value} is waiting to be confirmed, a new link is on its way.`
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 422 && error.detail) emailError.value = error.detail
    else status.value = refusal(error).text
  } finally {
    sending.value = false
  }
}
</script>

<template>
  <form class="space-y-3" novalidate data-testid="resend-form" @submit.prevent="onSubmit">
    <AppInput
      id="resend-email"
      v-model="email"
      label="Email"
      type="email"
      inputmode="email"
      autocomplete="email"
      :spellcheck="false"
      :error-message="emailError || undefined"
    />
    <AppButton type="submit" variant="secondary" class="w-full" :busy="sending" busy-label="Sending…">Send a new link</AppButton>
    <p class="min-h-5 text-sm text-ink-secondary" role="status" data-testid="resend-status">{{ status }}</p>
  </form>
</template>
