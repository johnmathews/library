<script setup lang="ts">
/**
 * `/households/new` (W35): a signed-in person in no household. The guard
 * sends them here; there is nothing to show until they create one or accept
 * an invite. Creating makes them its owner, then loads its dashboard fresh
 * (D13). A card on the canvas, like the choose page.
 */
import { ref } from 'vue'
import { AppButton, AppInput } from '@/components/app'
import AppLogo from '@/components/layout/AppLogo.vue'
import { ApiError } from '@/api/client'
import { createHousehold, MAX_HOUSEHOLD_NAME } from '@/api/households'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const name = ref('')
const nameError = ref('')
const formError = ref('')
const submitting = ref(false)
/** The household already made, when the switch to it failed: a retry only switches. */
const createdId = ref<number | null>(null)

function validate(value: string): string {
  if (!value) return 'Enter a name for the household'
  if (value.length > MAX_HOUSEHOLD_NAME) return `Enter a name of ${MAX_HOUSEHOLD_NAME} characters or fewer`
  return ''
}

async function submit(): Promise<void> {
  if (submitting.value) return
  const value = name.value.trim()
  nameError.value = validate(value)
  formError.value = ''
  if (nameError.value) return
  submitting.value = true
  try {
    createdId.value ??= (await createHousehold(value)).id
    await auth.switchHousehold(createdId.value)
  } catch (error: unknown) {
    submitting.value = false
    if (error instanceof ApiError && error.status === 422 && error.detail) formError.value = error.detail
    else formError.value = 'The service did not answer. Try again.'
  }
}
</script>

<template>
  <div
    id="new-household-page"
    class="min-h-[100dvh] flex items-start sm:items-center justify-center bg-canvas px-4 py-8 sm:py-12"
  >
    <main class="card w-full max-w-lg p-6 sm:p-8" aria-labelledby="new-household-title" data-testid="new-household">
      <div class="page-logo mb-6">
        <AppLogo />
      </div>
      <h1 id="new-household-title" class="text-2xl font-[650] text-ink">Create your household</h1>
      <p class="mt-2 text-sm text-ink-secondary">
        You are not in a household yet. A household is where your documents live. Create one, or
        ask someone to send you an invite link.
      </p>
      <form class="mt-6" novalidate @submit.prevent="submit">
        <AppInput
          id="new-household-name"
          v-model="name"
          label="Name"
          hint="You will be its owner. You can rename it later."
          autocomplete="off"
          :error-message="nameError || undefined"
          testid="new-household-name"
        />
        <p v-if="formError" class="mt-3 text-sm text-error-ink" role="alert" data-testid="new-household-error">
          {{ formError }}
        </p>
        <AppButton
          type="submit"
          class="mt-6 w-full justify-center"
          :aria-busy="submitting ? 'true' : undefined"
          data-testid="new-household-submit"
        >
          {{ submitting ? 'Creating…' : 'Create household' }}
        </AppButton>
      </form>
      <p class="mt-6 text-sm text-ink-secondary">
        Signed in as {{ auth.user?.display_name }} ({{ auth.user?.username }}).
        <button
          type="button"
          class="font-medium text-brand hover:underline cursor-pointer"
          data-testid="new-household-sign-out"
          @click="auth.logout()"
        >
          Sign out
        </button>
      </p>
    </main>
  </div>
</template>

<style scoped>
/* No sidebar on this page, so the logo's name always shows (as on the choose page). */
.page-logo :deep(.app-logo__name) {
  opacity: 1;
}
</style>
