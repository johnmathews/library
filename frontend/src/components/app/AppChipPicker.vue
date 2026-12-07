<script setup lang="ts">
/**
 * AppChipPicker — pick several values from a closed list, and see every one.
 *
 * A box the height and edge of the other inputs shows each chosen value as a
 * chip with an × that removes it. A press on the box, or on its trailing
 * **+ Add** chip, opens a dialog: a search field that narrows the list, the
 * list as a checklist that scrolls inside the dialog, a count of what is
 * chosen, then Cancel and Done. Ticks go to a draft; Done applies the draft,
 * Cancel and Escape drop it. A dialog rather than a popover because a long list
 * (forty categories) needs a search field and its own scroll, and on a phone a
 * drawer from the bottom has the room a popover under the field does not.
 *
 * The search only filters: it never offers to create what was typed. The list
 * is closed, and a field that creates ends up sending a value the API refuses.
 * That is why `AppMultiSelect` is not used where the list is closed.
 *
 * A chosen value that is not among `items` (the list lost it after it was
 * saved) is never dropped. It shows as an amber chip, flagged and still
 * removable, and it is listed ticked at the end of the checklist with
 * `missingHint`, so it can be unticked there too. Dropping it would hide
 * exactly the value the person came to fix.
 *
 * The box is a group, not a button, because a button cannot hold the chips' own
 * × buttons. A pointer press anywhere on the box outside a button opens the
 * dialog; from the keyboard, **+ Add** opens it. Focus starts in the search
 * field (on a touch screen, on the title, so the keyboard does not cover the
 * list unasked) and returns to **+ Add** when the dialog closes, and moves to **+ Add**
 * when a chip is removed, so focus is never lost to the page.
 *
 * A native `<dialog>` with `showModal()`, like `CreateHouseholdDialog`: focus
 * stays inside and Escape closes it. Centred on a wide screen and a drawer from
 * the bottom on a phone (`.app-form-dialog`), as the Dialog card asks for a
 * dialog with a form. On a wide screen it widens and the list flows into two,
 * then three, columns, so a long facet fits without much scrolling. Its scrim
 * is lighter than the other dialogs': a chooser is not a warning, and the
 * owner found the usual one too heavy.
 *
 * Design system: ChipPicker (`brand/design-system/project/components/ChipPicker`).
 */
import { computed, nextTick, ref } from 'vue'
import AppButton from './AppButton.vue'
import type { ChoiceItem } from './types'

const props = withDefaults(
  defineProps<{
    id: string
    label: string
    /** The values that can be picked. */
    items: ChoiceItem[]
    /** The dialog's title. Defaults to "Choose <label, lower case>". */
    dialogTitle?: string
    /** The hint on a chosen value that is not among `items`. */
    missingHint?: string
    /** Shown in the dialog when there is nothing to pick. */
    emptyText?: string
  }>(),
  {
    dialogTitle: undefined,
    missingHint: 'No longer in the vocabulary',
    emptyText: 'Nothing to choose from.',
  },
)

const model = defineModel<string[]>({ default: () => [] })

const dialog = ref<HTMLDialogElement | null>(null)
const addButton = ref<HTMLButtonElement | null>(null)
const searchInput = ref<HTMLInputElement | null>(null)
const dialogHeading = ref<HTMLHeadingElement | null>(null)
const isOpen = ref(false)
const draft = ref<string[]>([])
const query = ref('')

const title = computed(() => props.dialogTitle ?? `Choose ${props.label.toLowerCase()}`)

interface Chip {
  value: string
  text: string
  missing: boolean
}

function chipsFor(values: string[]): Chip[] {
  return values.map((value) => {
    const item = props.items.find((candidate) => candidate.value === value)
    return { value, text: item?.text ?? value, missing: item === undefined }
  })
}

const chips = computed<Chip[]>(() => chipsFor(model.value))

/** The dialog's list: every item, then each chosen value the items have lost
    (from the saved values, so unticking one in the draft keeps it listed). */
const checklist = computed<ChoiceItem[]>(() => [
  ...props.items,
  ...chips.value
    .filter((chip) => chip.missing)
    .map((chip) => ({ value: chip.value, text: chip.text, hint: props.missingHint })),
])

const shown = computed<ChoiceItem[]>(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return checklist.value
  return checklist.value.filter((item) => item.text.toLowerCase().includes(q))
})

const chosenCount = computed(() => draft.value.length)

async function openDialog(): Promise<void> {
  if (isOpen.value) return
  draft.value = [...model.value]
  query.value = ''
  isOpen.value = true
  await nextTick()
  const el = dialog.value
  if (el && !el.open) el.showModal()
  // On a touch screen, focusing the search would raise the keyboard over half
  // the list before anyone asked to type; focus the title there instead.
  if (window.matchMedia?.('(pointer: coarse)').matches) dialogHeading.value?.focus()
  else searchInput.value?.focus()
}

function closeDialog(): void {
  isOpen.value = false
  const el = dialog.value
  if (el?.open) el.close()
  void nextTick(() => addButton.value?.focus())
}

function done(): void {
  model.value = [...draft.value]
  closeDialog()
}

/** Escape fires `cancel`: close through our own path so focus returns. */
function onNativeCancel(event: Event): void {
  event.preventDefault()
  closeDialog()
}

/** A press on the dialog element itself (not its content) is a backdrop press. */
function onDialogClick(event: MouseEvent): void {
  if (event.target === dialog.value) closeDialog()
}

function toggle(value: string, checked: boolean): void {
  draft.value = checked
    ? [...draft.value, value]
    : draft.value.filter((candidate) => candidate !== value)
}

function remove(value: string): void {
  model.value = model.value.filter((candidate) => candidate !== value)
  void nextTick(() => addButton.value?.focus())
}

/** A pointer press on the box itself, or on a chip's name, opens the dialog.
    Presses on a button are that button's own: × removes, + Add opens. */
function onBoxClick(event: MouseEvent): void {
  if (event.target instanceof Element && event.target.closest('button')) return
  void openDialog()
}

function optionId(index: number): string {
  return `${props.id}-option-${index}`
}
</script>

<template>
  <div>
    <span :id="`${props.id}-label`" class="block text-sm font-medium mb-1 text-ink">{{
      props.label
    }}</span>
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
        ref="addButton"
        type="button"
        class="inline-flex items-center rounded-full border border-dashed border-control-border px-2.5 py-[2px] text-[12.5px] font-semibold leading-4 text-ink-secondary hover:text-ink"
        aria-haspopup="dialog"
        :aria-expanded="isOpen"
        :aria-label="`Add ${props.label.toLowerCase()}`"
        data-testid="chip-picker-add"
        @click="openDialog"
      >
        + Add
      </button>
    </div>

    <dialog
      ref="dialog"
      class="app-form-dialog border border-line bg-panel p-0 text-ink shadow-lg backdrop:bg-ink/15 dark:backdrop:bg-canvas/50"
      :aria-labelledby="`${props.id}-dialog-title`"
      data-testid="chip-picker-dialog"
      @cancel="onNativeCancel"
      @click="onDialogClick"
    >
      <div
        v-if="isOpen"
        class="flex max-h-[min(40rem,85dvh)] w-full flex-col gap-3 p-5 sm:w-[36rem] sm:p-6 lg:w-[52rem]"
      >
        <h2
          :id="`${props.id}-dialog-title`"
          ref="dialogHeading"
          tabindex="-1"
          class="text-lg font-[650] text-ink focus:outline-none"
        >
          {{ title }}
        </h2>
        <div>
          <label :for="`${props.id}-search`" class="sr-only">Search {{ props.label.toLowerCase() }}</label>
          <div class="relative">
            <svg
              class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-secondary"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="6.5" />
              <path d="M16 16l4 4" />
            </svg>
            <input
              :id="`${props.id}-search`"
              ref="searchInput"
              v-model="query"
              type="search"
              class="form-input w-full pl-9"
              :placeholder="`Search ${props.label.toLowerCase()}`"
              autocomplete="off"
              data-testid="chip-picker-search"
            />
          </div>
        </div>

        <!-- The scroll box is a div: a fieldset does not shrink as a flex item,
             so the list would push past the footer instead of scrolling. -->
        <div class="min-h-0 flex-1 overflow-y-auto overscroll-contain" data-testid="chip-picker-scroll">
        <fieldset data-testid="chip-picker-list">
          <legend class="sr-only">{{ props.label }}</legend>
          <!-- Columns, not a grid: an alphabetical list reads down, then across.
               One on a phone, two from sm, three from lg (the dialog sits in the
               top layer, so viewport breakpoints are the right ones here). -->
          <div class="gap-x-6 sm:columns-2 lg:columns-3" data-testid="chip-picker-columns">
          <p v-if="!checklist.length" class="py-2 text-sm text-ink-secondary">
            {{ props.emptyText }}
          </p>
          <p
            v-else-if="!shown.length"
            class="py-2 text-sm text-ink-secondary"
            data-testid="chip-picker-no-match"
          >
            No value matches “{{ query.trim() }}”.
          </p>
          <div
            v-for="(item, index) in shown"
            :key="item.value"
            class="break-inside-avoid"
          >
            <label class="flex items-center gap-2 py-1.5">
              <input
                :id="optionId(index)"
                class="form-checkbox"
                type="checkbox"
                :value="item.value"
                :checked="draft.includes(item.value)"
                :aria-describedby="item.hint ? `${optionId(index)}-hint` : undefined"
                @change="toggle(item.value, ($event.target as HTMLInputElement).checked)"
              />
              <span>{{ item.text }}</span>
            </label>
            <p
              v-if="item.hint"
              :id="`${optionId(index)}-hint`"
              class="pl-6 text-sm text-attention"
            >
              {{ item.hint }}
            </p>
          </div>
          </div>
        </fieldset>
        </div>

        <div class="flex flex-wrap items-center justify-end gap-3 border-t border-line pt-3">
          <p class="mr-auto text-sm text-ink-secondary" aria-live="polite" data-testid="chip-picker-count">
            {{ chosenCount }} chosen
          </p>
          <AppButton type="button" variant="secondary" data-testid="chip-picker-cancel" @click="closeDialog">
            Cancel
          </AppButton>
          <AppButton type="button" data-testid="chip-picker-done" @click="done">Done</AppButton>
        </div>
      </div>
    </dialog>
  </div>
</template>
