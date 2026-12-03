<script setup lang="ts">
/**
 * `/invite#token=...` (W35; docs/api.md §1.26.3): someone opened an invite
 * link. The token is in the fragment, which no server sees; the guard keeps
 * it through sign-in in this tab's sessionStorage, never in the URL
 * (utils/inviteToken), and this page forgets it once it is used or dead. The preview shows only the household's name and the
 * role. Joining adds the person, then switches to the household with a fresh
 * page (D13): joining does not switch on its own.
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { AppButton } from '@/components/app'
import AppLogo from '@/components/layout/AppLogo.vue'
import { ApiError } from '@/api/client'
import { acceptInvite, previewInvite, roleLabel, type InvitePreview } from '@/api/households'
import { forgetInviteToken, inviteToken } from '@/utils/inviteToken'
import { useAuthStore } from '@/stores/auth'

type State = 'loading' | 'ready' | 'gone' | 'unknown' | 'load-error'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const state = ref<State>('loading')
const preview = ref<InvitePreview | null>(null)
const joining = ref(false)
const joinError = ref('')

/** The link's `#token=`, else the one kept through sign-in. Read once. */
const token = inviteToken(route.hash)
/** The household already joined, when the switch to it failed: a retry only switches. */
const joinedId = ref<number | null>(null)

const expires = computed(() =>
  preview.value
    ? new Date(preview.value.expires_at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
    : '',
)
const roleWords = computed(() => (preview.value ? roleLabel(preview.value.role).toLowerCase() : ''))
const article = computed(() => (roleWords.value === 'admin' ? 'an' : 'a'))

async function load(): Promise<void> {
  if (!token) {
    state.value = 'unknown'
    return
  }
  state.value = 'loading'
  try {
    preview.value = await previewInvite(token)
    state.value = 'ready'
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 410) state.value = 'gone'
    else if (error instanceof ApiError && error.status === 404) state.value = 'unknown'
    else state.value = 'load-error'
    if (state.value !== 'load-error') forgetInviteToken()
  }
}

async function join(): Promise<void> {
  if (joining.value) return
  joining.value = true
  joinError.value = ''
  try {
    joinedId.value ??= (await acceptInvite(token)).id
    forgetInviteToken()
    await auth.switchHousehold(joinedId.value)
  } catch (error: unknown) {
    joining.value = false
    if (error instanceof ApiError && error.status === 410) {
      state.value = 'gone'
      forgetInviteToken()
    } else if (error instanceof ApiError && error.detail && [404, 409].includes(error.status)) {
      joinError.value = error.detail
      if (error.status === 404) forgetInviteToken()
    } else {
      joinError.value = 'The service did not answer. Try again.'
    }
  }
}

onMounted(load)
</script>

<template>
  <div id="invite-page" class="min-h-[100dvh] flex items-start sm:items-center justify-center bg-canvas px-4 py-8 sm:py-12">
    <main class="card w-full max-w-lg p-6 sm:p-8" aria-labelledby="invite-title" data-testid="invite">
      <div class="page-logo mb-6">
        <AppLogo />
      </div>

      <p v-if="state === 'loading'" class="text-sm text-ink-secondary" role="status">Opening the invite…</p>

      <template v-else-if="state === 'ready' && preview">
        <h1 id="invite-title" class="text-2xl font-[650] text-ink">Join {{ preview.household_name }}?</h1>
        <p class="mt-2 text-sm text-ink-secondary">
          You are invited to {{ preview.household_name }} as {{ article }} {{ roleWords }}. You can switch between
          your households from the menu under your name.
        </p>
        <dl class="mt-6 grid gap-4 text-sm">
          <div>
            <dt class="text-[13px] font-semibold text-ink-secondary">Signed in as</dt>
            <dd class="mt-1 text-ink" data-testid="invite-signed-in-as">
              {{ auth.user?.display_name }} ({{ auth.user?.username }})
            </dd>
          </div>
          <div>
            <dt class="text-[13px] font-semibold text-ink-secondary">The invite works until</dt>
            <dd class="mt-1 text-ink">{{ expires }}</dd>
          </div>
        </dl>
        <p v-if="joinError" class="mt-4 text-sm text-error-ink" role="alert" data-testid="invite-error">{{ joinError }}</p>
        <div class="mt-8 grid grid-cols-2 gap-3">
          <AppButton type="button" variant="secondary" class="justify-center" data-testid="invite-not-now" @click="router.push({ name: 'documents' })">
            Not now
          </AppButton>
          <AppButton type="button" class="justify-center" :aria-busy="joining ? 'true' : undefined" data-testid="invite-join" @click="join">
            {{ joining ? 'Joining…' : `Join ${preview.household_name}` }}
          </AppButton>
        </div>
      </template>

      <template v-else-if="state === 'gone'">
        <h1 id="invite-title" class="text-2xl font-[650] text-ink">This invite link no longer works</h1>
        <p class="mt-2 text-sm text-ink-secondary">
          It was used, withdrawn, or it expired. Ask the person who invited you for a new link.
        </p>
      </template>

      <template v-else-if="state === 'unknown'">
        <h1 id="invite-title" class="text-2xl font-[650] text-ink">This invite link is not right</h1>
        <p class="mt-2 text-sm text-ink-secondary">
          Check you copied the whole link. If it still does not work, ask the person who invited you for a new one.
        </p>
      </template>

      <template v-else>
        <h1 id="invite-title" class="text-2xl font-[650] text-ink">The invite could not be opened</h1>
        <p class="mt-2 text-sm text-ink-secondary">The service did not answer. Try again.</p>
        <AppButton type="button" variant="secondary" class="mt-4" data-testid="invite-retry" @click="load">Try again</AppButton>
      </template>
    </main>
  </div>
</template>

<style scoped>
.page-logo :deep(.app-logo__name) {
  opacity: 1;
}
</style>
