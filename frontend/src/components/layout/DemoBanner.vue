<script setup lang="ts">
/**
 * Tells a public-demo visitor where they are (mockup 261205-demo-banner,
 * option B, decided 2026-12-05): the design system's information Banner, as
 * the first line of each page's content in DefaultLayout. It scrolls away
 * with the page.
 *
 * Shown only to a demo account (`auth.isDemo`). The Ask routes carry
 * `meta.fullHeight`: their layout fills the screen under the 4rem header, so
 * a line above it would push the composer off a phone's screen. They leave it
 * out instead.
 *
 * Not `AppBanner`: that one opens with a heading ("Important" by default),
 * which the Banner card forbids and which would sit above the page's own h1.
 * This is the card's information kind as it is drawn there: `tile` ground,
 * `ink` text, an info icon, 13.5px. `role="note"`: worth knowing, not news.
 * No time is named, because the reset runs on a UTC schedule that moves an
 * hour against Amsterdam at the clock change.
 */
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()

const shown = computed(() => auth.isDemo && route.meta.fullHeight !== true)
</script>

<template>
  <div
    v-if="shown"
    id="demo-banner"
    role="note"
    class="mb-6 flex items-center gap-x-2.5 gap-y-1 rounded-md bg-tile px-3.5 py-2.5 text-[13.5px] leading-5 text-ink"
    data-testid="demo-banner"
  >
    <svg
      class="h-4 w-4 shrink-0 fill-none stroke-current"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      viewBox="0 0 24 24"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 11v5.5M12 7.5v.01" />
    </svg>
    <span class="min-w-0 flex-1"><strong class="font-[650]">Demo library.</strong> The documents are made up, and everything resets every night.</span>
  </div>
</template>
