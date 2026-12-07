<script setup lang="ts">
/**
 * A bar chart's tooltip, in HTML over the page (`@/utils/chartTooltip`,
 * issue #294). Teleported to `body` and fixed, so no chart, card or
 * `overflow` clips it, and placed beside its bar inside the viewport.
 *
 * Design system: a popover, so `panel` with a `line` edge, `radius-lg` and
 * `shadow-pop`, text in `ink` at `type-body` (14px); the period and the total
 * at 600, the total under a `line` rule. Each row has its band's swatch, as
 * in the legend. It ignores the pointer, so a click under it reaches the
 * chart and still drills.
 */
import { ref, watch } from 'vue'
import { placeTooltip, type TooltipView } from '@/utils/chartTooltip'

const props = defineProps<{ view: TooltipView | null }>()

const el = ref<HTMLElement | null>(null)
// Null until the tooltip has been measured: the first frame is hidden rather
// than drawn in the wrong place.
const position = ref<{ left: number; top: number } | null>(null)

watch(
  () => props.view,
  (view) => {
    if (!view || !el.value) {
      position.value = null
      return
    }
    const root = document.documentElement
    position.value = placeTooltip(
      view.anchor,
      { width: el.value.offsetWidth, height: el.value.offsetHeight },
      { width: root.clientWidth, height: root.clientHeight },
    )
  },
  { flush: 'post' },
)
</script>

<template>
  <Teleport to="body">
    <div
      v-if="view"
      ref="el"
      role="tooltip"
      class="pointer-events-none fixed top-0 left-0 z-50 w-max max-w-[min(20rem,calc(100vw-16px))] rounded-lg border border-line bg-panel p-2.5 text-sm text-ink shadow-pop"
      :style="position ? { transform: `translate(${position.left}px, ${position.top}px)` } : { visibility: 'hidden' }"
      data-testid="chart-tooltip"
    >
      <p
        v-if="view.title"
        class="font-semibold"
        data-testid="chart-tooltip-title"
      >{{ view.title }}</p>
      <ul class="mt-1 space-y-0.5">
        <li
          v-for="(row, i) in view.rows"
          :key="i"
          class="flex items-center gap-2"
          data-testid="chart-tooltip-row"
        >
          <span
            class="h-2.5 w-2.5 shrink-0 rounded-full"
            :style="{ backgroundColor: row.colour }"
            aria-hidden="true"
            data-testid="chart-tooltip-swatch"
          />
          <span class="tabular-nums">{{ row.text }}</span>
        </li>
      </ul>
      <p
        v-if="view.footer"
        class="mt-1.5 border-t border-line pt-1.5 font-semibold tabular-nums"
        data-testid="chart-tooltip-footer"
      >{{ view.footer }}</p>
    </div>
  </Teleport>
</template>
