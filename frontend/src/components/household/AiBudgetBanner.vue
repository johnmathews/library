<script setup lang="ts">
/**
 * Shown where an AI feature answered 429 `household_ai_budget_exhausted`
 * (Ask, chart drafts; docs/api.md §1.26.6). The server's `detail` says what
 * was spent and when it starts again, so it is shown as written. A member
 * and above can open the household's AI usage; a viewer cannot, so gets no
 * link.
 */
import { AppBanner } from '@/components/app'
import { useAuthStore } from '@/stores/auth'

defineProps<{ message: string }>()

const auth = useAuthStore()
</script>

<template>
  <AppBanner title="AI budget used" data-testid="ai-budget-banner">
    <p class="text-sm text-ink">{{ message }}</p>
    <p v-if="auth.canWrite" class="mt-2 text-sm">
      <RouterLink
        :to="{ name: 'household', query: { tab: 'ai-usage' } }"
        class="font-medium text-brand underline underline-offset-3"
        data-testid="ai-budget-usage-link"
      >
        See this month's AI usage
      </RouterLink>
    </p>
  </AppBanner>
</template>
