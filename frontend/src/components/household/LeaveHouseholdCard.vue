<script setup lang="ts">
/**
 * "Leave {household}" (mockup 261203-household-settings, Members tab).
 *
 * The only owner cannot leave (docs/api.md §1.26.2): the button is disabled
 * and the hint says what to do first. Anyone else confirms, then leaves
 * (POST /api/household/leave), and the page loads again from the server on
 * the dashboard, so nothing of the household stays in memory (D13,
 * docs/frontend.md §1.3.1).
 */
import { ref } from 'vue'
import { AppButton, ConfirmDialog } from '@/components/app'
import { ApiError } from '@/api/client'
import { leaveHousehold, type Household } from '@/api/households'
import { hardNavigate } from '@/utils/hardNavigate'

const props = withDefaults(
  defineProps<{
    household: Household
    active?: boolean
    /** You are its only owner: the household would be left with none. */
    onlyOwner?: boolean
  }>(),
  { active: false, onlyOwner: false },
)

const confirming = ref(false)
const leaving = ref(false)
const error = ref('')

function ask(): void {
  if (props.onlyOwner || leaving.value) return
  error.value = ''
  confirming.value = true
}

async function leave(): Promise<void> {
  confirming.value = false
  if (leaving.value) return
  leaving.value = true
  try {
    await leaveHousehold(props.household.id)
    // Reloads the page; this component is gone after it.
    hardNavigate('/')
  } catch (err: unknown) {
    leaving.value = false
    error.value =
      err instanceof ApiError && err.status < 500 && err.detail
        ? err.detail
        : `Leaving ${props.household.name} didn’t work. Try again.`
  }
}
</script>

<template>
  <section class="card p-5" aria-labelledby="leave-household-title" data-testid="leave-household-card">
    <h2 id="leave-household-title" class="mb-1 text-base font-[650] text-ink">Leave {{ props.household.name }}</h2>
    <p class="mb-4 text-sm text-ink-secondary" data-testid="leave-household-hint">
      <template v-if="props.onlyOwner">
        A household always keeps an owner. Make someone else an owner before you leave.
      </template>
      <template v-else>You lose access to its documents. To come back, you need a new invite.</template>
    </p>
    <p v-if="error" class="mb-4 text-sm text-error-ink" role="alert" data-testid="leave-error">{{ error }}</p>
    <AppButton
      type="button"
      variant="secondary"
      :disabled="props.onlyOwner || leaving"
      :aria-busy="leaving ? 'true' : undefined"
      data-testid="leave-household"
      @click="ask"
    >
      {{ leaving ? 'Leaving…' : 'Leave household' }}
    </AppButton>
    <ConfirmDialog
      :open="confirming"
      :title="`Leave ${props.household.name}?`"
      :message="`You lose access to ${props.household.name} and its documents. To come back, you need a new invite.`"
      confirm-label="Leave household"
      data-testid="leave-dialog"
      @confirm="leave"
      @cancel="confirming = false"
    />
  </section>
</template>
