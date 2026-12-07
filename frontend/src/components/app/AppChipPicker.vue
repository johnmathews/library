<script setup lang="ts">
/**
 * AppChipPicker — pick several values from a closed list, and see every one.
 *
 * A box the height and edge of the other inputs shows each chosen value as a
 * chip with an × that removes it. A press on the box, or on its trailing
 * **+ Add** chip, opens the list as a checklist (`AppCheckboxes`) in an
 * `AppPopover` under the box. There is no text input: the list is closed, and
 * a field that accepts typing ends up offering to create a value the API
 * refuses. That is why `AppMultiSelect` is not used where the list is closed.
 *
 * A chosen value that is not among `items` (the list lost it after it was
 * saved) is never dropped. It shows as an amber chip, flagged and still
 * removable, and it appears ticked at the end of the checklist with
 * `missingHint`, so it can be unticked there too. Dropping it would hide
 * exactly the value the person came to fix.
 *
 * The box is a group, not a button, because a button cannot hold the chips'
 * own × buttons. A pointer press anywhere on the box outside a button opens the
 * list; from the keyboard, **+ Add** is the trigger, and Escape returns focus
 * to it. Removing a chip moves focus to **+ Add**, so focus is never lost to
 * the page when the chip it was on disappears.
 *
 * Design system: ChipPicker (`brand/design-system/project/components/ChipPicker`).
 */
import { computed, nextTick, ref } from 'vue'
import AppCheckboxes from './AppCheckboxes.vue'
import AppPopover from './AppPopover.vue'
import type { ChoiceItem } from './types'

const props = withDefaults(
  defineProps<{
    id: string
    label: string
    /** The values that can be picked. */
    items: ChoiceItem[]
    /** The hint on a chosen value that is not among `items`. */
    missingHint?: string
    /** Shown in the open panel when there is nothing to pick. */
    emptyText?: string
  }>(),
  { missingHint: 'No longer in the vocabulary', emptyText: 'Nothing to choose from.' },
)

const model = defineModel<string[]>({ default: () => [] })
const open = defineModel<boolean>('open', { default: false })

const addButton = ref<HTMLButtonElement | null>(null)

interface Chip {
  value: string
  text: string
  missing: boolean
}

const chips = computed<Chip[]>(() =>
  model.value.map((value) => {
    const item = props.items.find((candidate) => candidate.value === value)
    return { value, text: item?.text ?? value, missing: item === undefined }
  }),
)

/** The checklist: every item, then each chosen value the items have lost. */
const checklist = computed<ChoiceItem[]>(() => [
  ...props.items,
  ...chips.value
    .filter((chip) => chip.missing)
    .map((chip) => ({ value: chip.value, text: chip.text, hint: props.missingHint })),
])

function remove(value: string): void {
  model.value = model.value.filter((candidate) => candidate !== value)
  void nextTick(() => addButton.value?.focus())
}

/** A pointer press on the box itself, or on a chip's name, opens the list.
    Presses on a button are that button's own: × removes, + Add toggles. */
function onBoxClick(event: MouseEvent): void {
  if (event.target instanceof Element && event.target.closest('button')) return
  open.value = !open.value
}

function bindTrigger(triggerRef: (el: unknown) => void, el: unknown): void {
  addButton.value = el as HTMLButtonElement | null
  triggerRef(el)
}
</script>

<template>
  <div>
    <span :id="`${props.id}-label`" class="block text-sm font-medium mb-1 text-ink">{{
      props.label
    }}</span>
    <AppPopover
      v-model:open="open"
      class="w-full"
      align="left"
      :panel-attrs="{ 'data-testid': 'chip-picker-panel' }"
      panel-class="absolute top-full mt-1 w-max min-w-56 max-w-full p-3"
    >
      <template #trigger="{ toggle, triggerRef }">
        <div
          role="group"
          :aria-labelledby="`${props.id}-label`"
          data-testid="chip-picker"
          class="flex min-h-[38px] w-full min-w-0 cursor-pointer flex-wrap items-center gap-1.5 rounded-sm border border-control-border bg-panel px-2 py-[7px]"
          @click="onBoxClick"
        >
          <span
            v-for="chip in chips"
            :key="chip.value"
            class="inline-flex max-w-full min-w-0 items-center gap-1 rounded-full py-[3px] pl-2.5 pr-1 text-[12.5px] font-semibold leading-4"
            :class="chip.missing ? 'bg-attention-tint text-attention' : 'bg-tile text-ink'"
            :title="chip.missing ? props.missingHint : undefined"
            :data-missing="chip.missing ? 'true' : undefined"
            data-testid="chip-picker-chip"
          >
            <svg
              v-if="chip.missing"
              class="h-3.5 w-3.5 shrink-0"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="8.5" />
              <path d="M12 7.5v5.5M12 16.5v.01" />
            </svg>
            <span class="truncate" data-testid="chip-picker-chip-text">{{ chip.text }}</span>
            <span v-if="chip.missing" class="sr-only">({{ props.missingHint }})</span>
            <button
              type="button"
              class="inline-grid shrink-0 place-items-center rounded-full p-0.5 hover:bg-panel"
              :aria-label="`Remove ${chip.text}`"
              data-testid="chip-picker-remove"
              @click="remove(chip.value)"
            >
              <svg
                class="h-3.5 w-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                aria-hidden="true"
              >
                <path d="M7 7l10 10M17 7L7 17" />
              </svg>
            </button>
          </span>
          <button
            :ref="(el) => bindTrigger(triggerRef, el)"
            type="button"
            class="inline-flex items-center rounded-full border border-dashed border-control-border px-2.5 py-[2px] text-[12.5px] font-semibold leading-4 text-ink-secondary hover:text-ink"
            :aria-expanded="open"
            :aria-label="`Add ${props.label.toLowerCase()}`"
            data-testid="chip-picker-add"
            @click="toggle"
          >
            + Add
          </button>
        </div>
      </template>

      <AppCheckboxes
        v-if="checklist.length"
        :id="`${props.id}-list`"
        v-model="model"
        :legend="props.label"
        legend-size="s"
        small
        :items="checklist"
      />
      <p v-else class="text-sm text-ink-secondary">{{ props.emptyText }}</p>
    </AppPopover>
  </div>
</template>
