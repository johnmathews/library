<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    id: string
    label: string
    name?: string
    rows?: number
    hint?: string
    errorMessage?: string
    autocomplete?: string
    /** The most characters the field takes (the native `maxlength`). */
    maxlength?: number
    /** Visually hide the label (kept for screen readers); see AppInput. */
    hideLabel?: boolean
    /** `data-testid` for the inner `<textarea>` itself (not the wrapper); see
        AppInput. Lets tests/Playwright target the editable element directly. */
    testid?: string
  }>(),
  { rows: 5 },
)

const model = defineModel<string>({ default: '' })

const describedBy = computed(() => {
  const ids: string[] = []
  if (props.hint) ids.push(`${props.id}-hint`)
  if (props.errorMessage) ids.push(`${props.id}-error`)
  return ids.length ? ids.join(' ') : undefined
})
</script>

<template>
  <div>
    <label
      :class="props.hideLabel ? 'sr-only' : 'block text-sm font-medium mb-1 text-ink'"
      :for="props.id"
    >{{ props.label }}</label>
    <p
      v-if="props.hint"
      :id="`${props.id}-hint`"
      class="text-sm text-ink-secondary mb-1"
    >{{ props.hint }}</p>
    <textarea
      v-model="model"
      class="form-textarea w-full"
      :class="{ 'border-error-ink': props.errorMessage }"
      :id="props.id"
      :name="props.name ?? props.id"
      :rows="props.rows"
      :autocomplete="props.autocomplete"
      :maxlength="props.maxlength"
      :data-testid="props.testid"
      :aria-describedby="describedBy"
      :aria-invalid="props.errorMessage ? 'true' : undefined"
    ></textarea>
    <p
      v-if="props.errorMessage"
      :id="`${props.id}-error`"
      class="text-sm text-error-ink mt-1"
    >{{ props.errorMessage }}</p>
  </div>
</template>
