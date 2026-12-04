<script setup lang="ts">
/**
 * The "Create a household" dialog (mockup 261203-household-switcher).
 *
 * Creates the household (POST /api/households; the person becomes its owner),
 * then switches to it, which reloads the page on the dashboard (D13). The API
 * does not switch for you; a person who just made a household means to work
 * in it.
 *
 * A native `<dialog>` with `showModal()`, like ConfirmDialog: focus stays in
 * it and Escape closes it. Centred on a wide screen; on a phone it is a drawer
 * from the bottom (`.app-form-dialog`, utility-patterns.css), as the Dialog
 * card asks for a dialog with a form.
 */
import { nextTick, ref, watch } from 'vue'
import { AppButton, AppInput } from '@/components/app'
import { ApiError } from '@/api/client'
import { createHousehold, MAX_HOUSEHOLD_NAME } from '@/api/households'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const auth = useAuthStore()
const dialog = ref<HTMLDialogElement | null>(null)
const name = ref('')
const nameError = ref('')
const formError = ref('')
const submitting = ref(false)
/** The household this dialog already made, when the switch to it failed: a retry only switches. */
const createdId = ref<number | null>(null)

watch(
  () => props.open,
  async (open) => {
    const el = dialog.value
    if (!el) return
    if (open) {
      name.value = ''
      createdId.value = null
      nameError.value = ''
      formError.value = ''
      if (!el.open) el.showModal()
      await nextTick()
      el.querySelector<HTMLInputElement>('#household-name')?.focus()
    } else if (el.open) {
      el.close()
    }
  },
)

function close(): void {
  if (submitting.value) return
  emit('close')
}

/** Escape fires `cancel`: close through the parent, never while working. */
function onNativeCancel(event: Event): void {
  event.preventDefault()
  close()
}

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
    // Reloads the page; this component is gone after it.
    await auth.switchHousehold(createdId.value)
  } catch (error: unknown) {
    submitting.value = false
    if (error instanceof ApiError && error.status === 422 && error.detail) formError.value = error.detail
    else formError.value = 'Sorry, there is a problem with the service. Try again.'
  }
}
</script>

<template>
  <dialog
    ref="dialog"
    class="app-form-dialog bg-panel p-0 shadow-lg backdrop:bg-ink/40"
    aria-labelledby="household-create-title"
    data-testid="household-create-dialog"
    @cancel="onNativeCancel"
  >
    <form class="w-full p-5 sm:w-[420px] sm:p-6" novalidate @submit.prevent="submit">
      <h2 id="household-create-title" class="mb-4 text-lg font-[650] text-ink">Create a household</h2>
      <AppInput
        id="household-name"
        v-model="name"
        label="Name"
        hint="You will be its owner. You can rename it later."
        autocomplete="off"
        :error-message="nameError || undefined"
        testid="household-create-name"
      />
      <p v-if="formError" class="mt-3 text-sm text-error-ink" role="alert" data-testid="household-create-error">
        {{ formError }}
      </p>
      <div class="mt-6 flex flex-wrap items-center justify-end gap-3">
        <AppButton type="button" variant="secondary" data-testid="household-create-cancel" @click="close">
          Cancel
        </AppButton>
        <AppButton
          type="submit"
          :aria-busy="submitting ? 'true' : undefined"
          data-testid="household-create-submit"
        >
          {{ submitting ? 'Creating…' : 'Create household' }}
        </AppButton>
      </div>
    </form>
  </dialog>
</template>
