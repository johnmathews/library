<script setup lang="ts">
/**
 * The "Rename household" dialog on the household page (admin and above,
 * PATCH /api/household). Built like CreateHouseholdDialog: a native
 * `<dialog>`, centred on a wide screen and a drawer from the bottom on a phone
 * (`.app-form-dialog`). Emits the renamed household.
 */
import { nextTick, ref, watch } from 'vue'
import { AppButton, AppInput } from '@/components/app'
import { ApiError } from '@/api/client'
import { MAX_HOUSEHOLD_NAME, renameHousehold, type Household } from '@/api/households'

const props = defineProps<{ open: boolean; currentName: string }>()
const emit = defineEmits<{ close: []; renamed: [household: Household] }>()

const dialog = ref<HTMLDialogElement | null>(null)
const name = ref('')
const nameError = ref('')
const formError = ref('')
const submitting = ref(false)

watch(
  () => props.open,
  async (open) => {
    const el = dialog.value
    if (!el) return
    if (open) {
      name.value = props.currentName
      nameError.value = ''
      formError.value = ''
      if (!el.open) el.showModal()
      await nextTick()
      el.querySelector<HTMLInputElement>('#household-rename-name')?.select()
    } else if (el.open) {
      el.close()
    }
  },
)

function close(): void {
  if (submitting.value) return
  emit('close')
}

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
    emit('renamed', await renameHousehold(value))
  } catch (error: unknown) {
    if (error instanceof ApiError && (error.status === 422 || error.status === 403) && error.detail) {
      formError.value = error.detail
    } else {
      formError.value = 'The service did not answer. Try again.'
    }
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <dialog
    ref="dialog"
    class="app-form-dialog bg-panel p-0 shadow-lg backdrop:bg-ink/40"
    aria-labelledby="household-rename-title"
    data-testid="household-rename-dialog"
    @cancel="onNativeCancel"
  >
    <form class="w-full p-5 sm:w-[420px] sm:p-6" novalidate @submit.prevent="submit">
      <h2 id="household-rename-title" class="mb-4 text-lg font-[650] text-ink">Rename household</h2>
      <AppInput
        id="household-rename-name"
        v-model="name"
        label="Name"
        hint="Everyone in the household sees the new name."
        autocomplete="off"
        :error-message="nameError || undefined"
        testid="household-rename-name"
      />
      <p v-if="formError" class="mt-3 text-sm text-error-ink" role="alert" data-testid="household-rename-error">
        {{ formError }}
      </p>
      <div class="mt-6 flex flex-wrap items-center justify-end gap-3">
        <AppButton type="button" variant="secondary" data-testid="household-rename-cancel" @click="close">
          Cancel
        </AppButton>
        <AppButton type="submit" :aria-busy="submitting ? 'true' : undefined" data-testid="household-rename-submit">
          {{ submitting ? 'Saving…' : 'Save name' }}
        </AppButton>
      </div>
    </form>
  </dialog>
</template>
