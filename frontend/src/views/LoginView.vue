<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { AppButton, AppErrorSummary, AppInput } from '@/components/app'
import AppLogo from '@/components/layout/AppLogo.vue'
import type { ErrorSummaryItem } from '@/components/app'
import { getSignupConfig } from '@/api/account'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { hardNavigate, safeRedirect } from '@/utils/hardNavigate'

const route = useRoute()
const auth = useAuthStore()

const username = ref('')
const password = ref('')
const submitting = ref(false)

const fieldErrors = reactive<{ username?: string; password?: string }>({})
const summaryErrors = ref<ErrorSummaryItem[]>([])
/** The summary's heading; the component's own default when undefined. */
const summaryTitle = ref<string | undefined>()
/** Whether "Create an account" shows: only while the server has signup on. */
const signupOn = ref(false)

onMounted(async () => {
  try {
    signupOn.value = (await getSignupConfig()) !== null
  } catch {
    signupOn.value = false
  }
})

/** The summary for a refused sign-in. Sign-in takes a verified email or a username. */
function refusal(error: unknown): { title?: string; errors: ErrorSummaryItem[] } {
  if (error instanceof ApiError && error.status === 401) {
    return { errors: [{ text: 'Enter a correct email or username and password', href: '#username' }] }
  }
  // The server's sentence names the wait and what else to try.
  if (error instanceof ApiError && error.status === 429) {
    return { title: 'Too many tries', errors: [{ text: error.detail || 'Wait a few minutes, then try again.' }] }
  }
  // 403: an account from signup whose address is not confirmed yet.
  if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.detail) {
    return { errors: [{ text: error.detail }] }
  }
  return { errors: [{ text: 'The service did not answer. Try again.' }] }
}

async function onSubmit(): Promise<void> {
  if (submitting.value) return

  delete fieldErrors.username
  delete fieldErrors.password
  const errors: ErrorSummaryItem[] = []

  summaryTitle.value = undefined
  if (!username.value.trim()) {
    fieldErrors.username = 'Enter your email or username'
    errors.push({ text: 'Enter your email or username', href: '#username' })
  }
  if (!password.value) {
    fieldErrors.password = 'Enter your password'
    errors.push({ text: 'Enter your password', href: '#password' })
  }
  if (errors.length) {
    summaryErrors.value = errors
    return
  }

  submitting.value = true
  try {
    await auth.login(username.value.trim(), password.value)
    summaryErrors.value = []
    // A fresh page load, not a router push (D13): this page may have run as
    // someone else before, and their data may still sit in a store.
    hardNavigate(safeRedirect(route.query.redirect))
  } catch (error: unknown) {
    const { title, errors: refused } = refusal(error)
    summaryTitle.value = title
    summaryErrors.value = refused
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div id="login-page" class="min-h-[100dvh] flex items-center justify-center bg-canvas px-4">
    <div id="login-card" class="card w-full max-w-md p-8">
      <div class="login-logo mb-6" data-testid="login-logo">
        <AppLogo />
      </div>
      <h1 class="text-2xl font-[650] text-ink mb-6">Sign in</h1>

      <AppErrorSummary v-if="summaryErrors.length" :errors="summaryErrors" :title="summaryTitle" />

      <form id="login-form" class="space-y-4" novalidate @submit.prevent="onSubmit">
        <AppInput
          id="username"
          v-model="username"
          label="Email or username"
          autocomplete="username"
          :spellcheck="false"
          :error-message="fieldErrors.username"
        />
        <AppInput
          id="password"
          v-model="password"
          label="Password"
          type="password"
          autocomplete="current-password"
          :error-message="fieldErrors.password"
        />
        <p class="-mt-2 text-right text-sm">
          <RouterLink to="/forgot-password" class="font-medium text-brand hover:underline" data-testid="login-forgot">
            Forgot your password?
          </RouterLink>
        </p>
        <AppButton type="submit" class="w-full" :disabled="submitting">Sign in</AppButton>
      </form>
      <p v-if="signupOn" class="mt-5 text-center text-sm text-ink-secondary">
        New here?
        <RouterLink to="/signup" class="font-medium text-brand hover:underline" data-testid="login-signup">
          Create an account
        </RouterLink>
      </p>
    </div>
  </div>
</template>

<style scoped>
/* AppLogo hides its name at lg+ unless the desktop sidebar is expanded. The
   sign-in page has no sidebar, so the name always shows here. */
.login-logo :deep(.app-logo__name) {
  opacity: 1;
}
</style>
