<script setup lang="ts">
/**
 * AI usage tab: this month's model spend against the household's cap, and the
 * spend by feature (docs/api.md §1.26.6). Members and above see it. Loads the
 * first time its tab shows.
 */
import { computed, ref, watch } from 'vue'
import { AppBanner } from '@/components/app'
import { getAiUsage, type AiUsage, type Household } from '@/api/households'
import { formatAiSpend } from '@/utils/aiSpend'

const props = defineProps<{ household: Household; active?: boolean }>()

/** The ledger's surfaces (docs/llm-backends.md §9.1), as the household knows them. */
const SURFACE_NAMES: Record<string, string> = {
  extraction: 'Reading new documents',
  extraction_repair: 'Filling gaps in document details',
  markdown: 'Reading page images',
  facet_label: 'Labelling facets',
  matter_classifier: 'Filing into matters',
  email_label: 'Sorting email attachments',
  chart_draft: 'Chart drafts',
  amount_backfill: 'Filling in amounts',
  ask: 'Ask',
  ask_title: 'Naming Ask conversations',
  eval: 'Evaluation commands',
}

function surfaceName(key: string): string {
  const known = SURFACE_NAMES[key]
  if (known) return known
  const words = key.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}


const monthFormat = new Intl.DateTimeFormat('en-GB', { month: 'long', timeZone: 'UTC' })
const dayMonthFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'long',
  timeZone: 'UTC',
})

/** "2026-12" as its year and 0-based month, read in UTC like the ledger. */
function parseMonth(month: string): { year: number; index: number } {
  const [year, number] = month.split('-').map(Number)
  return { year: year ?? 1970, index: (number ?? 1) - 1 }
}

const usage = ref<AiUsage | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
let requested = false

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    usage.value = await getAiUsage()
  } catch {
    error.value = 'Check the connection, then reload the page.'
  } finally {
    loading.value = false
  }
}

watch(
  () => props.active,
  (active) => {
    if (!active || requested) return
    requested = true
    void load()
  },
  { immediate: true },
)

const spent = computed(() => (usage.value ? usage.value.settled_usd + usage.value.reserved_usd : 0))

/** Share of the cap used, 0 to 100. A cap of 0 is used up from the start. */
const percent = computed(() => {
  const cap = usage.value?.cap_usd ?? 0
  if (cap <= 0) return 100
  return Math.min(100, Math.max(0, (spent.value / cap) * 100))
})

const monthName = computed(() => {
  if (!usage.value) return ''
  const { year, index } = parseMonth(usage.value.month)
  return monthFormat.format(new Date(Date.UTC(year, index, 1)))
})

/** "1 January": the first day of the month after this one. */
const restartsOn = computed(() => {
  if (!usage.value) return ''
  const { year, index } = parseMonth(usage.value.month)
  return dayMonthFormat.format(new Date(Date.UTC(year, index + 1, 1)))
})
</script>

<template>
  <p v-if="loading" data-testid="ai-usage-loading" class="text-ink-secondary">
    Loading AI usage…
  </p>
  <AppBanner
    v-else-if="error"
    variant="error"
    title="AI usage didn't load"
    data-testid="ai-usage-error"
  >
    {{ error }}
  </AppBanner>
  <div v-else-if="usage" class="grid grid-cols-1 gap-4 sm:grid-cols-2 items-start">
    <section class="card p-5 space-y-3" aria-labelledby="ai-usage-month">
      <h2 id="ai-usage-month" class="text-base font-[650] text-ink">{{ monthName }}</h2>
      <p>
        <span data-testid="ai-usage-spent" class="text-2xl font-[650] tabular-nums text-ink">{{
          formatAiSpend(spent)
        }}</span>
        {{ ' ' }}
        <span class="text-sm text-ink-secondary">of {{ formatAiSpend(usage.cap_usd) }} used</span>
      </p>
      <div
        data-testid="ai-usage-meter"
        role="meter"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-valuenow="Math.round(percent)"
        :aria-label="`${Math.round(percent)}% of this month's AI budget used`"
        class="h-2 rounded-full bg-tile overflow-hidden"
      >
        <span class="block h-full rounded-full bg-brand" :style="{ width: `${percent}%` }" />
      </div>
      <p data-testid="ai-usage-left" class="text-sm text-ink-secondary">
        {{ formatAiSpend(usage.remaining_usd) }} left.
        {{ usage.cap_is_default ? "The cap is the server's default." : 'The operator set this cap.' }}
        It starts again on {{ restartsOn }}.
        Ask and chart drafts stop when it runs out.
      </p>
    </section>

    <section class="card p-5 space-y-3" aria-labelledby="ai-usage-features">
      <h2 id="ai-usage-features" class="text-base font-[650] text-ink">By feature</h2>
      <p v-if="usage.by_surface.length === 0" data-testid="ai-usage-empty" class="text-sm text-ink-secondary">
        No AI calls yet this month.
      </p>
      <table v-else class="w-full text-sm">
        <thead class="text-[13px] text-ink-secondary border-b border-line">
          <tr>
            <th scope="col" class="text-left font-semibold pb-2">Feature</th>
            <th scope="col" class="text-right font-semibold pb-2 px-3">Calls</th>
            <th scope="col" class="text-right font-semibold pb-2">Spent</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-line">
          <tr
            v-for="row in usage.by_surface"
            :key="row.surface"
            :data-testid="`ai-surface-${row.surface}`"
          >
            <td class="py-2.5 text-ink">{{ surfaceName(row.surface) }}</td>
            <td class="py-2.5 px-3 text-right tabular-nums text-ink">{{ row.calls }}</td>
            <td class="py-2.5 text-right tabular-nums whitespace-nowrap text-ink">
              {{ formatAiSpend(row.settled_usd + row.reserved_usd) }}
            </td>
          </tr>
        </tbody>
      </table>
    </section>
  </div>
</template>
