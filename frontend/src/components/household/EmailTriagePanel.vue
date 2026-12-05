<script setup lang="ts">
/**
 * Email triage: a read-only view of the email-in triage pipeline
 * (GET /api/settings/email-triage) and the mail it skipped lately for this
 * household (GET /api/settings/email-triage/recent-skips). The settings are
 * the server's, set in its environment, so nothing here is editable. Moved
 * from Settings to the household page with the households work. Loaded the first time the tab
 * shows (`active`).
 */
import { computed, ref, watch } from 'vue'
import { AppBadge, AppErrorSummary } from '@/components/app'
import { formatDateTime } from '@/utils/documentFormat'
import {
  getEmailTriage,
  getEmailTriageRecentSkips,
  type EmailTriageConfig,
  type EmailTriageRecentSkip,
} from '@/api/settings'

const props = defineProps<{ active?: boolean }>()

// --- Email triage (read-only pipeline view) ----------------------------------

// Loaded lazily on the tab's first show: the config is instance-wide and
// read-only, so there is nothing to fetch until the user actually looks.
const triage = ref<EmailTriageConfig | null>(null)
const triageLoading = ref(false)
const triageError = ref<string | null>(null)
// The recent skips ride along with the config load. `null` = not loaded /
// failed (its card shows an unavailable note instead of a false "no skips").
const recentSkips = ref<EmailTriageRecentSkip[] | null>(null)

async function loadTriage(): Promise<void> {
  triageLoading.value = true
  triageError.value = null
  try {
    triage.value = await getEmailTriage()
  } catch {
    triageError.value = 'The email triage settings didn\'t load. Try again.'
    triageLoading.value = false
    return
  }
  try {
    // Best-effort decoration: a failure here must not blank the config view.
    recentSkips.value = (await getEmailTriageRecentSkips()).recent_skips ?? []
  } catch {
    recentSkips.value = null
  } finally {
    triageLoading.value = false
  }
}

/** The LLM label pass status line — distinguishes WHY it is inactive. */
const triageLabelState = computed<string>(() => {
  const label = triage.value?.label
  if (!label) return ''
  if (label.active) return 'Active'
  if (label.enabled) return 'Inactive — no API key is configured'
  return 'Inactive — disabled by configuration'
})

/** Sentence-case label above a read-only triage value. */
const triageLabelClass = 'block text-[13px] font-medium text-ink-secondary'
const triageValueClass = 'text-sm text-ink'
const triageStepTitleClass = 'text-sm font-semibold text-ink'
const triageStepTextClass = 'text-sm text-ink-secondary mt-1'

const cardClass = 'card p-6'

watch(
  () => props.active,
  (active) => {
    if (active && !triage.value && !triageLoading.value) void loadTriage()
  },
  { immediate: true },
)
</script>

<template>
  <div data-testid="email-triage-panel">
    <AppErrorSummary
      v-if="triageError"
      :errors="[{ text: triageError }]"
      data-testid="email-triage-error"
    />

    <div v-if="triageLoading" :class="cardClass" data-testid="email-triage-loading">
      <p class="text-sm text-ink-secondary">Loading the email triage configuration…</p>
    </div>

    <template v-else-if="triage">
      <div
        v-if="!triage.email_in_configured"
        id="settings-card-email-triage"
        :class="cardClass"
        data-testid="email-triage-unconfigured"
      >
        <h2 class="text-base font-[650] text-ink">Email triage</h2>
        <p class="mt-1 text-sm text-ink-secondary">
          Email-in is not configured on this server.
        </p>
      </div>

      <div v-else id="settings-card-email-triage" :class="cardClass" data-testid="email-triage-config">
        <div class="flex flex-wrap items-center gap-3">
          <h2 class="text-base font-[650] text-ink">
            How inbound email is triaged
          </h2>
          <AppBadge
            :colour="triage.hold.enabled ? 'green' : 'grey'"
            data-testid="email-triage-hold-master"
          >
            Hold pipeline {{ triage.hold.enabled ? 'on' : 'off' }}
          </AppBadge>
        </div>
        <p class="mt-1 text-sm text-ink-secondary">
          Emails sent to the library are evaluated before being added. Anything judged
          not library-worthy is held for review — never silently lost.
          <RouterLink
            to="/held-emails"
            class="text-brand underline"
            data-testid="view-held-emails"
          >View held emails</RouterLink>.
        </p>

        <dl class="mt-5 grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-4">
          <div>
            <dt :class="triageLabelClass">Poll interval</dt>
            <dd :class="triageValueClass" data-testid="triage-poll-minutes">
              Every {{ triage.poll_minutes }} min
            </dd>
          </div>
          <div>
            <dt :class="triageLabelClass">Held folder</dt>
            <dd :class="triageValueClass" data-testid="triage-held-folder">{{ triage.held_folder }}</dd>
          </div>
          <div>
            <dt :class="triageLabelClass">Processed folder</dt>
            <dd :class="triageValueClass" data-testid="triage-processed-folder">
              {{ triage.processed_folder }}
            </dd>
          </div>
          <div>
            <dt :class="triageLabelClass">IMAP timeout</dt>
            <dd :class="triageValueClass" data-testid="triage-imap-timeout">
              {{ triage.imap_timeout_seconds }} s
            </dd>
          </div>
        </dl>

        <h3 :class="triageLabelClass" class="mt-8">Decision flow, per email</h3>
        <ol class="mt-3 space-y-5 list-decimal pl-5 marker:text-ink-secondary marker:text-sm">
          <li data-testid="triage-step-allowlist">
            <div class="flex flex-wrap items-center gap-2">
              <span :class="triageStepTitleClass">Sender allowlist</span>
              <AppBadge
                :colour="triage.hold.unknown_senders ? 'green' : 'grey'"
                data-testid="triage-allowlist-hold-badge"
              >
                Unknown-sender hold {{ triage.hold.unknown_senders ? 'on' : 'off' }}
              </AppBadge>
            </div>
            <p :class="triageStepTextClass" data-testid="triage-allowlist-mode">
              <template v-if="triage.allowlist.configured">
                {{ triage.allowlist.count }} allowed
                {{ triage.allowlist.count === 1 ? 'sender' : 'senders' }} — mail from anyone
                else is held as <em>sender unknown</em>.
              </template>
              <template v-else>Accept all senders — no allowlist is configured.</template>
            </p>
          </li>

          <li data-testid="triage-step-noise">
            <div class="flex flex-wrap items-center gap-2">
              <span :class="triageStepTitleClass">Noise gate</span>
              <AppBadge
                :colour="triage.noise_filter.enabled ? 'green' : 'grey'"
                data-testid="triage-noise-badge"
              >
                {{ triage.noise_filter.enabled ? 'On' : 'Off' }}
              </AppBadge>
            </div>
            <p :class="triageStepTextClass" data-testid="triage-noise-thresholds">
              Deterministic filter for inline signature images, calendar invites, and vCards.
              Tiny images are dropped when smaller than
              {{ triage.noise_filter.tiny_image_max_bytes }} bytes or with a longest edge of
              {{ triage.noise_filter.tiny_image_max_edge_px }} px or less.
            </p>
            <p :class="triageStepTextClass" data-testid="triage-decoration-thresholds">
              Decoration images (logos, banners, signature art) are dropped when at least two
              signals agree: a decoration-style filename, a payload of
              {{ triage.noise_filter.decoration_max_bytes }} bytes or less, or small/banner
              dimensions with a longest edge of
              {{ triage.noise_filter.decoration_max_edge_px }} px or less.
            </p>
          </li>

          <li data-testid="triage-step-label">
            <div class="flex flex-wrap items-center gap-2">
              <span :class="triageStepTitleClass">LLM verdict</span>
              <AppBadge
                :colour="triage.label.active ? 'green' : 'grey'"
                data-testid="triage-label-badge"
              >
                {{ triage.label.active ? 'Active' : 'Inactive' }}
              </AppBadge>
            </div>
            <p :class="triageStepTextClass" data-testid="triage-label-state">{{ triageLabelState }}</p>
            <dl class="mt-2 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3">
              <div>
                <dt :class="triageLabelClass">Model</dt>
                <dd :class="triageValueClass" data-testid="triage-label-model">{{ triage.label.model }}</dd>
              </div>
              <div>
                <dt :class="triageLabelClass">Daily budget</dt>
                <dd :class="triageValueClass" data-testid="triage-label-budget">
                  ${{ triage.label.daily_budget_usd }}
                </dd>
              </div>
              <div>
                <dt :class="triageLabelClass">Prompt version</dt>
                <dd :class="triageValueClass" data-testid="triage-label-prompt-version">
                  {{ triage.label.prompt_version }}
                </dd>
              </div>
            </dl>
            <p :class="triageStepTextClass" data-testid="triage-label-failopen">
              Fail-open — if the model can't be reached, everything files as before.
            </p>
          </li>

          <li data-testid="triage-step-substance">
            <div class="flex flex-wrap items-center gap-2">
              <span :class="triageStepTitleClass">Body substance gate</span>
              <AppBadge
                :colour="triage.hold.below_substance ? 'green' : 'grey'"
                data-testid="triage-substance-badge"
              >
                Below-substance hold {{ triage.hold.below_substance ? 'on' : 'off' }}
              </AppBadge>
            </div>
            <p :class="triageStepTextClass" data-testid="triage-substance-thresholds">
              A body-only email must reach {{ triage.body_substance.min_words }} words or
              {{ triage.body_substance.min_chars }} characters (quoted replies and signatures
              stripped) to be filed as a document.
            </p>
          </li>

          <li data-testid="triage-step-nothing">
            <span :class="triageStepTitleClass">Nothing-ingested hold</span>
            <p :class="triageStepTextClass">
              When every part of an email was dropped and nothing was filed, the whole email
              is held for review rather than silently marked processed.
            </p>
          </li>
        </ol>

        <p class="mt-8 text-xs text-ink-secondary" data-testid="email-triage-footnote">
          These settings are environment-only: change them in the server's
          <code>.env</code> and restart the worker — see
          <code>docs/runbooks/email-triage.md</code> for the how.
        </p>
      </div>

      <!-- Recent skips: the durable audit of quietly filtered/dropped items -->
      <div
        v-if="triage.email_in_configured"
        :class="cardClass"
        class="mt-6"
        data-testid="triage-recent-skips"
      >
        <h2 class="text-base font-[650] text-ink">
          Recently skipped items
        </h2>
        <p class="mt-1 text-sm text-ink-secondary">
          The last emails where the pipeline filtered or dropped an item — check here
          first when an attachment seems to have vanished.
        </p>
        <p
          v-if="recentSkips === null"
          :class="triageStepTextClass"
          data-testid="triage-recent-skips-error"
        >
          The recent skips could not be loaded.
        </p>
        <p
          v-else-if="recentSkips.length === 0"
          :class="triageStepTextClass"
          data-testid="triage-recent-skips-empty"
        >
          No skipped items have been recorded yet.
        </p>
        <ul
          v-else
          class="mt-4 divide-y divide-line"
          data-testid="triage-recent-skips-list"
        >
          <li
            v-for="row in recentSkips"
            :key="row.id"
            class="py-3 first:pt-0 last:pb-0"
            :data-testid="`triage-skip-row-${row.id}`"
          >
            <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <span class="text-sm font-medium text-ink">
                {{ row.subject || '(no subject)' }}
              </span>
              <span class="text-xs text-ink-secondary">
                {{ row.from_address || 'unknown sender' }}
              </span>
              <span class="text-xs text-ink-secondary">
                {{ formatDateTime(row.created_at) }}
              </span>
            </div>
            <ul class="mt-1 space-y-1">
              <li
                v-for="(decision, index) in row.decisions"
                :key="index"
                class="text-sm text-ink-secondary"
              >
                <span class="font-medium">{{ decision.filename || `(${decision.kind})` }}</span>
                <span> — {{ decision.reason }}</span>
                <span v-if="decision.detail" class="text-ink-secondary">
                  · {{ decision.detail }}</span>
              </li>
            </ul>
          </li>
        </ul>
      </div>
    </template>
  </div>
</template>
