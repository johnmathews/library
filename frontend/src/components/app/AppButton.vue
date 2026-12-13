<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'

const props = withDefaults(
  defineProps<{
    variant?: 'primary' | 'secondary' | 'danger' | 'caution' | 'warning' | 'inverse' | 'confirm' | 'confirm-outline'
    /** Base sizing class: default `.btn`, `sm` → `.btn-sm`, `lg` → `.btn-lg`. */
    size?: 'sm' | 'lg'
    type?: 'submit' | 'button' | 'reset'
    to?: RouteLocationRaw
    href?: string
    /** Link target, e.g. `_blank` to open in a new tab. Applies only to the
     * `to` (RouterLink) and `href` (anchor) forms; ignored for the `<button>`.
     * `_blank` automatically gets `rel="noopener"`. */
    target?: string
    /** Unavailable: the action cannot be taken now. `aria-disabled` at 40%,
     * still in the Tab order, and a click does nothing. Never the native
     * `disabled` attribute, which drops the button from the Tab order. */
    disabled?: boolean
    /** Working: this button's own action is running. Full colour (never
     * faded), `aria-busy`, and a click does nothing. Give the label that says
     * what is happening, with `busyLabel` or in the slot. Wins over `disabled`. */
    busy?: boolean
    /** Shown in place of the slot while `busy`, e.g. "Saving…". */
    busyLabel?: string
    preventDoubleClick?: boolean
  }>(),
  { variant: 'primary', type: 'submit', disabled: false, busy: false, preventDoubleClick: false },
)

const emit = defineEmits<{ (e: 'click', event: MouseEvent): void }>()

type Variant = NonNullable<typeof props.variant>

// Design system: Button. Each variant's resting colours, and what hover
// changes. Hover is kept apart so a button that takes no click shows none.
const variantClasses: Record<Variant, string> = {
  // One primary per screen; everything else is outline.
  primary: 'bg-brand-fill text-on-brand',
  secondary: 'bg-panel border-control-border text-ink',
  // Danger: an action that destroys something ("Delete document"), one per
  // screen and never the main action. Red on its tint; hover strengthens the
  // edge to the label's colour, so the label's contrast never changes. The
  // confirming step is still ConfirmDialog's primary.
  danger: 'bg-deficit-tint border-deficit-tint text-error-ink',
  // Caution: an action that redoes work and can change the document's details
  // ("Re-run extraction"). Orange, never the to-do yellow.
  caution: 'bg-caution-tint border-caution-tint text-caution',
  // An older name that renders as the outline button, so its call sites keep
  // working. A new destructive action uses `danger`.
  warning: 'bg-panel border-control-border text-ink',
  inverse: 'bg-panel text-brand',
  // Confirm: mark a review finding resolved ("Resolve"). Solid green, so it
  // reads as an action; the pale green on its tint is the result, never a
  // button. Hover darkens to `confirm`, which keeps the label's contrast
  // (brightening would drop white text below 4.5:1 in light).
  confirm: 'bg-confirm-fill border-confirm-fill text-on-confirm',
  // "Resolve all": the outline version, one step quieter than Resolve.
  'confirm-outline': 'bg-panel border-confirm text-confirm',
}

const hoverClasses: Record<Variant, string> = {
  primary: 'hover:brightness-110',
  secondary: 'hover:bg-tile',
  danger: 'hover:border-error-ink',
  caution: 'hover:border-caution',
  warning: 'hover:bg-tile',
  inverse: 'hover:bg-tile',
  confirm: 'hover:bg-confirm hover:border-confirm',
  'confirm-outline': 'hover:bg-confirm-tint',
}

const sizeClass = computed(() =>
  props.size === 'sm' ? 'btn-sm' : props.size === 'lg' ? 'btn-lg' : 'btn',
)

/** Working wins: a button that is both working and unavailable is not faded. */
const unavailable = computed(() => props.disabled && !props.busy)
/** The button takes no click: it is unavailable or its action is running. */
const inert = computed(() => props.disabled || props.busy)

const classes = computed(() => [
  sizeClass.value,
  variantClasses[props.variant],
  inert.value ? null : hoverClasses[props.variant],
  // Design system: Button, States. Only an unavailable button fades.
  { 'opacity-40 cursor-not-allowed': unavailable.value, 'cursor-progress': props.busy },
])

// Opening a new tab without `rel="noopener"` lets the opened page reach back
// through `window.opener`; pair the two so callers can't forget.
const linkRel = computed(() => (props.target === '_blank' ? 'noopener' : undefined))

let lastClick = 0

/**
 * RouterLink navigates in its own click handler, which runs before ours. This
 * runs first (capture) and marks the click as handled, which RouterLink
 * respects, so a link that takes no click does not navigate.
 */
function blockWhenInert(event: MouseEvent): void {
  if (inert.value) event.preventDefault()
}

function onClick(event: MouseEvent): void {
  if (inert.value) {
    // The button stays focusable, so the click arrives: stop what it would
    // do (submit the form, follow the link) and tell nobody.
    event.preventDefault()
    return
  }
  if (props.preventDoubleClick) {
    const now = Date.now()
    if (now - lastClick < 1000) return
    lastClick = now
  }
  emit('click', event)
}
</script>

<template>
  <RouterLink
    v-if="props.to"
    :to="props.to"
    :target="props.target"
    :rel="linkRel"
    :class="classes"
    :aria-disabled="unavailable || undefined"
    :aria-busy="props.busy || undefined"
    v-bind="{ onClickCapture: blockWhenInert }"
    @click="onClick"
  >
    <template v-if="props.busy && props.busyLabel">{{ props.busyLabel }}</template>
    <slot v-else />
  </RouterLink>
  <a
    v-else-if="props.href"
    :href="props.href"
    role="button"
    :target="props.target"
    :rel="linkRel"
    :class="classes"
    :aria-disabled="unavailable || undefined"
    :aria-busy="props.busy || undefined"
    @click="onClick"
  >
    <template v-if="props.busy && props.busyLabel">{{ props.busyLabel }}</template>
    <slot v-else />
  </a>
  <button
    v-else
    :type="props.type"
    :class="classes"
    :aria-disabled="unavailable || undefined"
    :aria-busy="props.busy || undefined"
    @click="onClick"
  >
    <template v-if="props.busy && props.busyLabel">{{ props.busyLabel }}</template>
    <slot v-else />
  </button>
</template>
