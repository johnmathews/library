<script setup lang="ts">
/**
 * A value edited in place by picking it from a list (mockup
 * 261213-review-in-place, option H): a small menu under the value, over the
 * page, never pushing the rows below it down.
 *
 * Two modes:
 *
 * - `pick` (Kind, Recipient, Language): the value keeps its place, shown with
 *   the open-row fill, and the menu holds a search box, the list with the
 *   current item ticked, and, when `addNoun` is given, "Add "…" as a kind" for
 *   text that matches nothing. Emits `pick` with an option's value, or `add`
 *   with the typed name.
 * - `suggest` (Sender): the value itself becomes the text field, the size of
 *   the text, and the menu suggests known names as the person types. The text
 *   is the model; `pick` fires when a suggestion is chosen.
 *
 * Arrow keys move through the list and Enter chooses. Enter with nothing to
 * choose is left to the parent (it saves the typed Sender). Escape is left to
 * the parent too: the row's handler puts the stored value back.
 *
 * Mounted only while its field is open, so its input is the open editor's
 * first input and the parent's `focusEditor` focuses it.
 */
import { computed, onMounted, ref, watch } from 'vue'

export interface ComboOption {
  value: string
  text: string
}

const props = withDefaults(
  defineProps<{
    /** The input's id (`edit-kind`, `edit-sender`, …). */
    id: string
    /** What the field is, for the input's accessible name ("Kind"). */
    label: string
    options: ComboOption[]
    mode?: 'pick' | 'suggest'
    /** `pick`: the current option's value, ticked in the list. */
    current?: string
    /** `pick`: the text shown in place while the menu is open. */
    currentText?: string
    /** `pick`: offer "Add …" for unmatched text, naming the thing ("kind"). */
    addNoun?: string
    errorMessage?: string
  }>(),
  { mode: 'pick', current: '', currentText: '', addNoun: '', errorMessage: '' },
)

/** `suggest` mode's text. */
const text = defineModel<string>('text', { default: '' })

const emit = defineEmits<{
  pick: [value: string]
  add: [name: string]
}>()

const query = ref('')
/** `suggest` mode: the menu appears once the person has typed, not on open. */
const typed = ref(false)
const active = ref(0)

const listId = computed(() => `${props.id}-options`)

/** The menu opens leftward when the value sits too near the window's right
 * edge for its 16rem to fit (the hero's property list does). */
const root = ref<HTMLElement | null>(null)
const alignRight = ref(false)
onMounted(() => {
  const left = root.value?.getBoundingClientRect().left ?? 0
  alignRight.value = left + 256 + 16 > window.innerWidth
})

const search = computed(() => (props.mode === 'pick' ? query.value : text.value).trim())

interface Row {
  key: string
  text: string
  /** `option` picks an existing value; `add` creates one from the typed text. */
  kind: 'option' | 'add'
  value: string
}

const rows = computed<Row[]>(() => {
  const q = search.value.toLowerCase()
  const shown = props.options.filter((option) => option.text.toLowerCase().includes(q))
  const result: Row[] = shown.map((option) => ({
    key: `o:${option.value}`,
    text: option.text,
    kind: 'option',
    value: option.value,
  }))
  const exact = props.options.some((option) => option.text.toLowerCase() === q)
  if (props.mode === 'pick' && props.addNoun && q && !exact) {
    result.push({ key: 'add', text: `Add "${search.value}" as a ${props.addNoun}`, kind: 'add', value: search.value })
  }
  return result
})

const menuOpen = computed(() => {
  if (props.mode === 'pick') return true
  // A suggestion identical to what is typed has nothing to offer.
  return typed.value && rows.value.length > 0 && !(rows.value.length === 1 && rows.value[0]!.text === text.value)
})

// pick: start on the current value, and after typing on the first match.
// suggest: nothing is highlighted until an arrow key moves into the list, so
// Enter saves what was typed rather than a suggestion the person never chose.
watch(
  search,
  (q) => {
    if (props.mode === 'suggest') {
      active.value = -1
      return
    }
    const at = q ? 0 : rows.value.findIndex((row) => row.kind === 'option' && row.value === props.current)
    active.value = Math.max(0, at)
  },
  { immediate: true },
)

function choose(row: Row): void {
  if (row.kind === 'add') emit('add', row.value)
  else {
    if (props.mode === 'suggest') text.value = row.text
    emit('pick', row.value)
  }
}

function onInput(): void {
  if (props.mode === 'suggest') typed.value = true
}

function onKeydown(event: KeyboardEvent): void {
  if (!menuOpen.value) return
  const count = rows.value.length
  if (event.key === 'ArrowDown' && count) {
    event.preventDefault()
    active.value = (active.value + 1) % count
  } else if (event.key === 'ArrowUp' && count) {
    event.preventDefault()
    active.value = active.value <= 0 ? count - 1 : active.value - 1
  } else if (event.key === 'Enter') {
    const row = rows.value[active.value]
    if (!row) return
    // The choice is the Enter's whole job: the parent's Enter must not also run.
    event.preventDefault()
    event.stopPropagation()
    choose(row)
  }
}

const activeId = computed(() =>
  menuOpen.value && rows.value[active.value] ? `${props.id}-opt-${active.value}` : undefined,
)
</script>

<template>
  <div ref="root" class="relative min-w-0">
    <!-- pick: the value stays where it was, with the open-row fill. -->
    <span
      v-if="mode === 'pick'"
      class="-mx-1.5 block truncate rounded-sm bg-tile px-1.5"
      data-testid="combo-current"
    >{{ currentText || 'Not set' }}</span>
    <input
      v-else
      :id="id"
      v-model="text"
      type="text"
      class="inplace-input"
      role="combobox"
      autocomplete="off"
      :aria-label="label"
      :aria-expanded="menuOpen"
      :aria-controls="listId"
      :aria-activedescendant="activeId"
      :aria-invalid="errorMessage ? 'true' : undefined"
      :aria-describedby="errorMessage ? `${id}-error` : undefined"
      @input="onInput"
      @keydown="onKeydown"
    />
    <div
      v-if="menuOpen"
      :class="alignRight ? 'right-0' : 'left-0'"
      class="absolute top-full z-popover mt-1.5 w-64 max-w-[calc(100vw-2rem)] rounded-lg border border-line bg-panel p-1.5 text-sm font-normal text-ink shadow-pop"
      data-testid="combo-menu"
    >
      <input
        v-if="mode === 'pick'"
        :id="id"
        v-model="query"
        type="text"
        class="mb-1 block h-8 w-full rounded-sm border border-control-border bg-canvas px-2 text-base text-ink sm:text-sm"
        role="combobox"
        autocomplete="off"
        :placeholder="`Search ${label.toLowerCase()}`"
        :aria-label="`Search ${label.toLowerCase()}`"
        :aria-expanded="true"
        :aria-controls="listId"
        :aria-activedescendant="activeId"
        @keydown="onKeydown"
      />
      <ul :id="listId" role="listbox" :aria-label="label" class="max-h-56 overflow-y-auto">
        <li
          v-for="(row, index) in rows"
          :id="`${id}-opt-${index}`"
          :key="row.key"
          role="option"
          tabindex="-1"
          :aria-selected="row.kind === 'option' && row.value === current"
          class="relative cursor-pointer rounded-sm py-1.5 pl-7 pr-2 leading-5"
          :class="[
            index === active ? 'bg-tile' : '',
            row.kind === 'add' ? 'font-semibold text-brand' : '',
          ]"
          :data-testid="row.kind === 'add' ? 'combo-add' : 'combo-option'"
          @mousedown.prevent
          @mousemove="active = index"
          @click="choose(row)"
        >
          <svg
            v-if="row.kind === 'option' && mode === 'pick' && row.value === current"
            class="absolute left-2 top-2 h-3.5 w-3.5"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2.4"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          ><path d="M5 12.5l4.5 4.5L19 7" /></svg>
          {{ row.text }}
        </li>
        <li v-if="!rows.length" class="px-2 py-1.5 text-ink-secondary">No match</li>
      </ul>
    </div>
    <p v-if="errorMessage" :id="`${id}-error`" class="mt-1 text-sm text-error-ink" role="alert">
      {{ errorMessage }}
    </p>
  </div>
</template>
