<script setup lang="ts">
/**
 * Confirm an email address from a mail's link, `/verify-email#token=...`
 * (mockup 261203-account-pages, option 2B). The token is in the fragment,
 * which no server sees.
 *
 * Opening the link posts the token alone. An account made by signing up also
 * needs the password chosen at signup, so the link alone cannot confirm an
 * account someone else made with this address: the server answers 403 and
 * only then does the page ask for it. The link keeps working meanwhile. On
 * success the spent token leaves the address bar.
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { AppButton, AppErrorSummary, AppInput, type ErrorSummaryItem } from '@/components/app'
import AccountCard from '@/components/account/AccountCard.vue'
import ResendLinkForm from '@/components/account/ResendLinkForm.vue'
import { refusal } from '@/components/account/refusal'
import { verifyEmail } from '@/api/account'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { tokenFromHash } from '@/utils/inviteToken'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const token = tokenFromHash(route.hash)
const state = ref<'confirming' | 'retry' | 'password' | 'done' | 'broken'>(token ? 'confirming' : 'broken')
const brokenReason = ref('')
const password = ref('')
const passwordError = ref('')
const summary = ref<ErrorSummaryItem[]>([])
const summaryTitle = ref<string | undefined>()
const sending = ref(false)
const signedIn = computed(() => auth.user !== null)

async function confirm(withPassword?: string): Promise<void> {
  sending.value = true
  summary.value = []
  summaryTitle.value = undefined
  try {
    await verifyEmail(token, withPassword)
    state.value = 'done'
    if (auth.user) auth.user = { ...auth.user, email_verified: true }
    void router.replace({ hash: '' })
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 403) {
      if (withPassword !== undefined) passwordError.value = 'That is not the password chosen at signup.'
      state.value = 'password'
      await nextTick()
      document.getElementById('verify-password')?.focus()
    } else if (error instanceof ApiError && error.status === 400) {
      brokenReason.value = error.detail
      state.value = 'broken'
    } else {
      const { title, text } = refusal(error)
      summaryTitle.value = title
      summary.value = [{ text }]
      // Without a 403 there is no reason to ask for a password: offer the
      // link alone again.
      if (state.value === 'confirming') state.value = 'retry'
    }
  } finally {
    sending.value = false
  }
}

function onSubmit(): void {
  if (sending.value) return
  passwordError.value = password.value ? '' : 'Enter your password'
  if (passwordError.value) return
  void confirm(password.value)
}

onMounted(() => {
  if (token) void confirm()
})
</script>

<template>
  <AccountCard>
    <template v-if="state === 'done'">
      <h1 class="text-2xl font-[650] text-ink mb-2">Address confirmed</h1>
      <p class="text-ink-secondary mb-6">
        {{ signedIn ? 'Your email address is confirmed.' : 'Your account is ready. Sign in to start.' }}
      </p>
      <AppButton :to="signedIn ? '/' : '/login'" class="w-full" data-testid="verify-next">
        {{ signedIn ? 'Back to Library' : 'Sign in' }}
      </AppButton>
    </template>
    <template v-else-if="state === 'broken'">
      <h1 class="text-2xl font-[650] text-ink mb-2">This link does not work</h1>
      <p class="text-ink-secondary mb-6">
        {{ brokenReason || 'It is incomplete, used or too old.' }} Enter your email address for a new one.
      </p>
      <ResendLinkForm />
    </template>
    <template v-else>
      <h1 class="text-2xl font-[650] text-ink mb-2">Confirm your email address</h1>
      <p v-if="state === 'confirming'" class="text-ink-secondary" role="status">Confirming…</p>
      <template v-else-if="state === 'retry'">
        <AppErrorSummary :errors="summary" :title="summaryTitle" />
        <AppButton type="button" class="w-full" :disabled="sending" data-testid="verify-retry" @click="confirm()">
          Try again
        </AppButton>
      </template>
      <template v-else>
        <p class="text-ink-secondary mb-6">
          Enter the password you chose when you signed up. It proves the account is yours.
        </p>
        <AppErrorSummary v-if="summary.length" :errors="summary" :title="summaryTitle" />
        <form class="space-y-4" novalidate @submit.prevent="onSubmit">
          <AppInput
            id="verify-password"
            v-model="password"
            label="Password"
            type="password"
            autocomplete="current-password"
            revealable
            :error-message="passwordError || undefined"
          />
          <AppButton type="submit" class="w-full" :disabled="sending">Confirm address</AppButton>
        </form>
      </template>
    </template>
  </AccountCard>
</template>
