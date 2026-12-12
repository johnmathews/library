<script setup lang="ts">
/**
 * LLM backend: which model backend each AI feature uses, for the whole
 * server, on the operator's Admin page. It reads the instance's view from
 * `GET /api/admin/llm-backends` (docs/api.md §1.10.8): the household's read
 * answers a household's backend and leaves the host's credential status out
 * for everyone but the operator. `PUT`/`DELETE /api/settings/llm-backends/{surface}`
 * change it and answer with the same instance view. Loaded the first time the
 * tab shows (`active`).
 */
import { computed, ref, watch } from 'vue'
import { AppBadge, AppBanner, AppButton, AppErrorSummary } from '@/components/app'
import { ApiError } from '@/api/client'
import {
  getAdminLLMBackends,
  resetLLMBackend,
  updateLLMBackend,
  type LLMBackend,
  type LLMBackends,
} from '@/api/settings'

const props = defineProps<{ active?: boolean }>()

// --- LLM backend (instance-wide; only an admin may change it) ---------------
// Loaded lazily like the triage tab: instance config nobody looks at most
// visits, and the payload includes a credential check.
const llm = ref<LLMBackends | null>(null)
const llmLoading = ref(false)
const llmError = ref<string | null>(null)
const llmSaved = ref(false)
// Which surface is mid-save, so only its own controls disable. A single
// boolean would freeze every row while one is saving.
const llmSaving = ref<string | null>(null)
// The surface whose reset is running, so its Reset button shows as working.
const llmResetting = ref<string | null>(null)

async function loadLLMBackends(): Promise<void> {
  llmLoading.value = true
  llmError.value = null
  try {
    llm.value = await getAdminLLMBackends()
  } catch {
    llmError.value = 'The LLM backend settings didn\'t load. Try again.'
  } finally {
    llmLoading.value = false
  }
}

async function onLLMBackendChange(surface: string, backend: LLMBackend): Promise<void> {
  llmSaving.value = surface
  llmError.value = null
  llmSaved.value = false
  try {
    llm.value = await updateLLMBackend(surface, backend)
    llmSaved.value = true
  } catch (error) {
    // The server's message is the useful one here: a 409 explains exactly what
    // is missing (e.g. run `claude auth login` on the host). Surfacing a
    // generic string instead would strip the one actionable detail.
    const detail =
      error instanceof ApiError
        ? error.detail
        : 'That change wasn\'t saved. Try again.'
    // Re-read so the controls show what is actually stored, not the rejected
    // selection the user just clicked — then set the error, because the reload
    // clears it and the message would otherwise never reach the screen.
    await loadLLMBackends()
    llmError.value = detail
  } finally {
    llmSaving.value = null
  }
}

async function onLLMBackendReset(surface: string): Promise<void> {
  llmSaving.value = surface
  llmResetting.value = surface
  llmError.value = null
  llmSaved.value = false
  try {
    llm.value = await resetLLMBackend(surface)
    llmSaved.value = true
  } catch (error) {
    llmError.value =
      error instanceof ApiError
        ? error.detail
        : 'That change wasn\'t saved. Try again.'
  } finally {
    llmSaving.value = null
    llmResetting.value = null
  }
}

// Badge tone for the credential line (brand spec §3.2): healthy is the
// finished chip (green = neutral + check), degraded needs the owner (yellow),
// unhealthy is a failure (red: the refresh token was rejected). AppBadge takes `colour` (the GOV.UK-derived palette), NOT `variant` — passing
// `variant` is silently ignored and every badge falls back to grey, which is
// exactly what shipped and made "healthy" indistinguishable from a problem.
const llmCredentialColour = computed<'green' | 'yellow' | 'red'>(() => {
  const status = llm.value?.credentials_status
  if (status === 'healthy') return 'green'
  if (status === 'degraded') return 'yellow'
  return 'red'
})

/** Sentence-case a raw status for display ("healthy" -> "Healthy"). */
function titleCase(value: string | null): string {
  if (!value) return ''
  return value.charAt(0).toUpperCase() + value.slice(1)
}

/** The human label for a backend id, shared by the select and the reset button. */
function backendLabel(backend: LLMBackend): string {
  return backend === 'subscription' ? 'Claude subscription' : 'Metered API'
}


const cardClass = 'card p-6'
/** Sentence-case label above a read-only value. */
const triageLabelClass = 'block text-[13px] font-medium text-ink-secondary'

watch(
  () => props.active,
  (active) => {
    if (active && !llm.value && !llmLoading.value) void loadLLMBackends()
  },
  { immediate: true },
)
</script>

<template>
  <div data-testid="llm-backend-panel">
    <AppErrorSummary
      v-if="llmError"
      :errors="[{ text: llmError }]"
      data-testid="llm-backend-error"
    />

    <div v-if="llmSaved && !llmError" class="mb-6">
      <AppBanner variant="success" data-testid="llm-backend-saved">
        <p>Saved. The change applies to the next request — no restart needed.</p>
      </AppBanner>
    </div>

    <div v-if="llmLoading" :class="cardClass" data-testid="llm-backend-loading">
      <p class="text-sm text-ink-secondary">Loading the LLM backend settings…</p>
    </div>

    <template v-else-if="llm">
      <div id="settings-card-llm-credentials" :class="cardClass" data-testid="llm-credentials">
        <h2 class="text-base font-[650] text-ink">How Claude is reached</h2>
        <p class="mt-1 text-sm text-ink-secondary">
          These settings are instance-wide, not per-user. The metered API bills per token
          against an Anthropic API key; the Claude subscription bills nothing but spends
          subscription quota, and carries a large fixed overhead on every call.
        </p>

        <div class="mt-4 flex flex-wrap items-center gap-3">
          <span :class="triageLabelClass">Anthropic API key</span>
          <AppBadge :colour="llm.api_key_configured ? 'green' : 'yellow'" data-testid="llm-api-key-status">
            {{ llm.api_key_configured ? 'Configured' : 'Not configured' }}
          </AppBadge>
        </div>

        <!-- Absent when the answer has none (never on the operator's route
             today, but the type allows it): nothing, rather than a red badge. -->
        <template v-if="llm.credentials_status">
          <div class="mt-4 flex flex-wrap items-center gap-3">
            <span :class="triageLabelClass">Subscription credentials</span>
            <AppBadge :colour="llmCredentialColour" data-testid="llm-credentials-status">
              {{ titleCase(llm.credentials_status) }}
            </AppBadge>
          </div>
          <p class="mt-1 text-sm text-ink-secondary" data-testid="llm-credentials-detail">
            {{ llm.credentials_detail }}
          </p>
        </template>
      </div>

      <div id="settings-card-llm-surfaces" :class="cardClass" data-testid="llm-surfaces">
        <h2 class="text-base font-[650] text-ink">Per-feature backend</h2>
        <p v-if="!llm.editable" class="mt-1 text-sm text-ink-secondary" data-testid="llm-readonly-note">
          Read-only — only an admin can change these.
        </p>

        <div
          v-for="surface in llm.surfaces"
          :key="surface.surface"
          class="mt-6 border-t border-line pt-6 first:mt-4 first:border-0 first:pt-0"
          :data-testid="`llm-surface-${surface.surface}`"
        >
          <div class="flex flex-wrap items-center gap-3">
            <h3 class="text-sm font-semibold text-ink">{{ surface.label }}</h3>
            <AppBadge
              v-if="surface.overridden"
              :data-testid="`llm-overridden-${surface.surface}`"
            >
              Changed here
            </AppBadge>
          </div>
          <p class="mt-1 text-sm text-ink-secondary">{{ surface.description }}</p>

          <div class="mt-3 flex flex-wrap items-end gap-3">
            <label class="flex flex-col gap-1">
              <span :class="triageLabelClass">Backend</span>
              <select
                class="form-select"
                :value="surface.backend"
                :disabled="!llm.editable || llmSaving === surface.surface"
                :data-testid="`llm-backend-select-${surface.surface}`"
                @change="
                  onLLMBackendChange(
                    surface.surface,
                    ($event.target as HTMLSelectElement).value as LLMBackend,
                  )
                "
              >
                <option value="api">Metered API (per-token billing)</option>
                <option value="subscription">Claude subscription (quota)</option>
              </select>
            </label>

            <AppButton
              v-if="llm.editable && surface.overridden"
              variant="secondary"
              :disabled="llmSaving === surface.surface"
              :busy="llmResetting === surface.surface"
              busy-label="Resetting…"
              :data-testid="`llm-reset-${surface.surface}`"
              @click="onLLMBackendReset(surface.surface)"
            >
              Reset to {{ backendLabel(surface.default) }}
            </AppButton>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
