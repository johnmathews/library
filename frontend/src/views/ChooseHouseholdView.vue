<script setup lang="ts">
/**
 * Choose a household (`/households/choose?redirect=…`).
 *
 * A person in several households starts each new session with none chosen,
 * and every household route answers 409 until they choose (docs/api.md
 * §1.9.5). The guard sends them here. The rows are the user menu's
 * (HouseholdList; mockup 261203-household-switcher, option A). Choosing one
 * switches and loads the page they were going to, fresh (D13). Renders
 * without the app shell, like /login.
 */
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { AppBanner, AppButton } from '@/components/app'
import AppLogo from '@/components/layout/AppLogo.vue'
import CreateHouseholdDialog from '@/components/households/CreateHouseholdDialog.vue'
import HouseholdList from '@/components/households/HouseholdList.vue'
import { ApiError } from '@/api/client'
import { listHouseholds, type Membership } from '@/api/households'
import { useAuthStore } from '@/stores/auth'
import { safeRedirect } from '@/utils/hardNavigate'

const route = useRoute()
const auth = useAuthStore()

const households = ref<Membership[]>([])
const state = ref<'loading' | 'ready' | 'load-error'>('loading')
const switching = ref(false)
const switchError = ref('')
const createOpen = ref(false)

const SERVICE_PROBLEM = 'Sorry, there is a problem with the service. Try again.'

async function load(): Promise<void> {
  state.value = 'loading'
  try {
    households.value = await listHouseholds()
    state.value = 'ready'
  } catch {
    state.value = 'load-error'
  }
}

async function choose(id: number): Promise<void> {
  if (switching.value) return
  switching.value = true
  switchError.value = ''
  try {
    await auth.switchHousehold(id, safeRedirect(route.query.redirect))
  } catch (error: unknown) {
    switching.value = false
    switchError.value = error instanceof ApiError && error.status === 403 && error.detail ? error.detail : SERVICE_PROBLEM
  }
}

onMounted(load)
</script>

<template>
  <div
    id="choose-household-page"
    class="min-h-[100dvh] flex items-start sm:items-center justify-center bg-canvas px-4 py-8 sm:py-12"
  >
    <main class="card w-full max-w-lg p-6 sm:p-8" aria-labelledby="choose-household-title" data-testid="choose-household">
      <div class="choose-logo mb-6">
        <AppLogo />
      </div>
      <h1 id="choose-household-title" class="text-2xl font-[650] text-ink">Choose a household</h1>
      <p class="mt-2 text-sm text-ink-secondary">
        You belong to more than one household. Choose the one to work in. You can switch later from
        the menu under your name.
      </p>

      <p v-if="state === 'loading'" class="mt-5 text-sm text-ink-secondary" role="status">
        Loading your households…
      </p>

      <div v-else-if="state === 'load-error'" class="mt-5">
        <AppBanner variant="error" title="Your households could not be loaded">
          <p class="text-sm text-ink-secondary">{{ SERVICE_PROBLEM }}</p>
        </AppBanner>
        <AppButton type="button" variant="secondary" class="mt-4" data-testid="choose-household-retry" @click="load">
          Try again
        </AppButton>
      </div>

      <template v-else>
        <HouseholdList
          class="mt-5"
          :households="households"
          :can-create="!auth.isDemo"
          roomy
          :busy="switching"
          @choose="choose"
          @create="createOpen = true"
        />
        <p v-if="switchError" role="alert" class="mt-3 text-sm text-error-ink" data-testid="household-switch-error">
          {{ switchError }}
        </p>
      </template>
    </main>
    <CreateHouseholdDialog :open="createOpen" @close="createOpen = false" />
  </div>
</template>

<style scoped>
/* AppLogo hides its name at lg+ unless the desktop sidebar is expanded. This
   page has no sidebar, so the name always shows here (as on the consent page). */
.choose-logo :deep(.app-logo__name) {
  opacity: 1;
}
</style>
