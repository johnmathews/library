<script setup lang="ts">
/**
 * A date edited in place (mockup 261213-review-in-place, option F): the date
 * becomes a field the size of its text, with the text selected, and a small
 * calendar opens under it, over the page.
 *
 * Typing is read by `parseTypedDate` (day before month; Dutch or English month
 * names; a year left out means the nearest one) and a line under the field says
 * how it was read — "Saves as 5 December 2026" — or that it could not be. The
 * calendar follows what is typed; clicking a day chooses it and emits `commit`.
 *
 * The model is the ISO date the field currently reads (null when empty). While
 * the text cannot be read the model keeps its last good value and `invalid` is
 * true, so the parent can refuse to save rather than save a stale date.
 */
import { computed, onMounted, ref, watch } from 'vue'
import { formatDate } from '@/utils/documentFormat'
import { parseTypedDate } from '@/utils/inplaceParse'

const props = withDefaults(
  defineProps<{
    id: string
    /** What the date is, for the input's accessible name ("Due date"). */
    label: string
    errorMessage?: string
    /** Today, injectable for tests. */
    today?: Date
  }>(),
  { errorMessage: '', today: () => new Date() },
)

const model = defineModel<string | null>({ default: null })
const invalid = defineModel<boolean>('invalid', { default: false })

const emit = defineEmits<{ commit: [iso: string | null] }>()

const initial = model.value
const text = ref(formatDate(model.value) ?? '')
const touched = ref(false)

/** What the typed text means: an ISO date, null for an empty field, or
 * `undefined` when it cannot be read. */
const reading = computed<string | null | undefined>(() => {
  if (!touched.value) return initial
  const t = text.value.trim()
  if (!t) return null
  return parseTypedDate(t, props.today) ?? undefined
})

watch(reading, (value) => {
  invalid.value = value === undefined
  if (value !== undefined) model.value = value
})

const hint = computed(() => {
  if (!touched.value) return ''
  const value = reading.value
  if (value === undefined) return 'Write a date, like 5 dec, 5-12-2026 or 2026-12-05'
  if (value === null) return 'Saves with no date'
  return `Saves as ${formatDate(value)}`
})

// --- The calendar -------------------------------------------------------------

function monthOf(iso: string | null | undefined): { year: number; month: number } {
  const base = iso ? new Date(`${iso}T00:00:00Z`) : props.today
  return iso
    ? { year: base.getUTCFullYear(), month: base.getUTCMonth() }
    : { year: base.getFullYear(), month: base.getMonth() }
}

const shown = ref(monthOf(model.value))
watch(reading, (value) => {
  if (value) shown.value = monthOf(value)
})

const monthLabel = computed(() =>
  new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(
    new Date(Date.UTC(shown.value.year, shown.value.month, 1)),
  ),
)

function isoOf(year: number, month: number, day: number): string {
  return `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`
}

const todayIso = computed(() =>
  isoOf(props.today.getFullYear(), props.today.getMonth(), props.today.getDate()),
)

interface Cell {
  key: string
  day: number | null
  iso: string | null
}

/** The month as weeks starting on Monday, with blanks before the 1st. */
const cells = computed<Cell[]>(() => {
  const { year, month } = shown.value
  const lead = (new Date(Date.UTC(year, month, 1)).getUTCDay() + 6) % 7
  const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate()
  const result: Cell[] = []
  for (let i = 0; i < lead; i++) result.push({ key: `b${i}`, day: null, iso: null })
  for (let d = 1; d <= days; d++) result.push({ key: `d${d}`, day: d, iso: isoOf(year, month, d) })
  return result
})

function step(delta: number): void {
  const m = shown.value.month + delta
  shown.value = { year: shown.value.year + Math.floor(m / 12), month: ((m % 12) + 12) % 12 }
}

function pick(iso: string): void {
  touched.value = true
  text.value = formatDate(iso) ?? iso
  model.value = iso
  invalid.value = false
  emit('commit', iso)
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter') return
  // An unreadable date stays open; the parent's Enter would otherwise close it.
  if (reading.value === undefined) {
    event.preventDefault()
    event.stopPropagation()
  }
}

const hintId = computed(() => `${props.id}-hint`)

/** The calendar opens leftward when the date sits too near the window's right
 * edge for its 16rem to fit (the hero's property list does). */
const root = ref<HTMLElement | null>(null)
const alignRight = ref(false)
onMounted(() => {
  const left = root.value?.getBoundingClientRect().left ?? 0
  alignRight.value = left + 256 + 16 > window.innerWidth
})
</script>

<template>
  <div ref="root" class="relative min-w-0">
    <input
      :id="id"
      v-model="text"
      type="text"
      class="inplace-input"
      autocomplete="off"
      :aria-label="label"
      :aria-describedby="[hint ? hintId : '', errorMessage ? `${id}-error` : ''].join(' ').trim() || undefined"
      :aria-invalid="invalid || errorMessage ? 'true' : undefined"
      @input="touched = true"
      @keydown="onKeydown"
    />
    <p
      v-if="hint"
      :id="hintId"
      class="text-xs leading-4 pb-0.5"
      :class="reading === undefined ? 'text-error-ink' : 'text-ink-secondary'"
      aria-live="polite"
      data-testid="date-reading"
    >{{ hint }}</p>
    <p v-if="errorMessage" :id="`${id}-error`" class="mt-1 text-sm text-error-ink" role="alert">
      {{ errorMessage }}
    </p>
    <div
      :class="alignRight ? 'right-0' : 'left-0'"
      class="absolute top-full z-popover mt-1.5 w-64 rounded-lg border border-line bg-panel p-2.5 text-ink shadow-pop"
      data-testid="date-calendar"
      @mousedown.prevent
    >
      <div class="mb-1.5 flex items-center justify-between text-sm font-semibold">
        <button
          type="button"
          tabindex="-1"
          class="inline-flex h-7 w-7 items-center justify-center rounded-sm hover:bg-tile"
          aria-label="Previous month"
          @click="step(-1)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 18l-6-6 6-6" /></svg>
        </button>
        <span data-testid="date-calendar-month">{{ monthLabel }}</span>
        <button
          type="button"
          tabindex="-1"
          class="inline-flex h-7 w-7 items-center justify-center rounded-sm hover:bg-tile"
          aria-label="Next month"
          @click="step(1)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18l6-6-6-6" /></svg>
        </button>
      </div>
      <div class="grid grid-cols-7 gap-0.5 text-center">
        <span
          v-for="dow in ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su']"
          :key="dow"
          class="text-[11.5px] leading-6 text-ink-secondary"
          aria-hidden="true"
        >{{ dow }}</span>
        <template v-for="cell in cells" :key="cell.key">
          <span v-if="cell.day === null" />
          <button
            v-else
            type="button"
            tabindex="-1"
            class="h-[30px] rounded-sm text-[13px] tabular-nums"
            :class="
              cell.iso === model
                ? 'bg-brand-fill font-semibold text-on-brand'
                : cell.iso === todayIso
                  ? 'font-semibold underline underline-offset-2 hover:bg-tile'
                  : 'hover:bg-tile'
            "
            :aria-label="formatDate(cell.iso) ?? undefined"
            :aria-pressed="cell.iso === model"
            data-testid="date-calendar-day"
            @click="pick(cell.iso!)"
          >{{ cell.day }}</button>
        </template>
      </div>
    </div>
  </div>
</template>
