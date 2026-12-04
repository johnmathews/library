<script setup lang="ts">
/**
 * Create an account (mockup 261203-account-pages, option 1A). Shown only while
 * the server has signup on (`GET /api/auth/signup/config`; a 404 means off).
 *
 * The form: email, name, password, the terms, then a visible "I'm not a
 * robot" check (the ALTCHA widget: a few seconds of proof of work in this
 * browser, nothing sent elsewhere), then Create account. The answer is the
 * same whether or not the address has an account (docs/api.md §1.9), so the page
 * then only says to check the mail. A proof is good for one try: after any
 * refusal the check is asked for again.
 *
 * Someone who signed up but never got the mail cannot sign in yet, so the page
 * also sends a new confirmation link (the sign-in refusal points here).
 */
import 'altcha'
import { onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { AppButton, AppErrorSummary, AppInput, type ErrorSummaryItem } from '@/components/app'
import AccountCard from '@/components/account/AccountCard.vue'
import ResendLinkForm from '@/components/account/ResendLinkForm.vue'
import { refusal } from '@/components/account/refusal'
import { getSignupConfig, LEGAL_PAGES, PASSWORD_HINT, SIGNUP_CHALLENGE_URL, signUp, type SignupConfig } from '@/api/account'
import { ApiError } from '@/api/client'

/** The widget's own words, in the brand's voice. */
const ALTCHA_STRINGS = JSON.stringify({
  label: 'I’m not a robot',
  verifying: 'Checking…',
  verified: 'Checked: you are a person',
  error: 'The check failed. Tick it again.',
  expired: 'The check expired. Tick it again.',
  waitAlert: 'Checking. This takes a few seconds.',
  verificationRequired: 'Tick “I’m not a robot” first',
})
const CHECK_FIRST = 'Tick “I’m not a robot” first'

type Field = 'email' | 'display-name' | 'password' | 'accept-terms' | 'altcha'

const config = ref<SignupConfig | null>(null)
const state = ref<'loading' | 'off' | 'form' | 'sent'>('loading')

const email = ref('')
const displayName = ref('')
const password = ref('')
const acceptTerms = ref(false)
/** The widget's proof once its check is done; spent by one signup try. */
const proof = ref<string | null>(null)
const widget = ref<(HTMLElement & { reset?: () => void }) | null>(null)

const errors = ref<Partial<Record<Field, string>>>({})
const summary = ref<ErrorSummaryItem[]>([])
const summaryTitle = ref<string | undefined>()
const sending = ref(false)
const sentTo = ref('')
const showResend = ref(false)

async function loadConfig(): Promise<void> {
  try {
    config.value = await getSignupConfig()
    state.value = config.value ? 'form' : 'off'
  } catch {
    state.value = 'off'
  }
}

onMounted(loadConfig)

function onCheck(event: Event): void {
  const detail = (event as CustomEvent<{ state?: string; payload?: string | null }>).detail
  proof.value = detail?.state === 'verified' && detail.payload ? detail.payload : null
  if (proof.value && errors.value.altcha) {
    errors.value = { ...errors.value, altcha: undefined }
  }
}

function spendProof(): void {
  proof.value = null
  widget.value?.reset?.()
}

function show(fieldErrors: Partial<Record<Field, string>>): void {
  errors.value = fieldErrors
  summaryTitle.value = undefined
  summary.value = (Object.entries(fieldErrors) as [Field, string | undefined][])
    .filter((entry): entry is [Field, string] => Boolean(entry[1]))
    .map(([field, text]) => ({ text, href: `#${field}` }))
}

/** Which field a string `detail` of a 422 is about (the server names no field). */
function fieldFor(detail: string): Field | null {
  if (/email/i.test(detail)) return 'email'
  if (/\bname\b/i.test(detail)) return 'display-name'
  if (/terms/i.test(detail)) return null
  return 'password'
}

async function onSubmit(): Promise<void> {
  if (sending.value || !config.value) return
  const value = { email: email.value.trim(), name: displayName.value.trim() }
  const missing: Partial<Record<Field, string>> = {}
  if (!value.email) missing.email = 'Enter your email address'
  if (!value.name) missing['display-name'] = 'Enter your name'
  if (!password.value) missing.password = 'Enter a password'
  if (!acceptTerms.value) missing['accept-terms'] = 'Agree to the terms and the privacy notice to create an account'
  if (!proof.value) missing.altcha = CHECK_FIRST
  if (Object.keys(missing).length) {
    show(missing)
    return
  }
  show({})
  sending.value = true
  try {
    await signUp({
      email: value.email,
      password: password.value,
      display_name: value.name,
      accept_terms: true,
      terms_version: config.value.terms_version,
      altcha: proof.value!,
    })
    sentTo.value = value.email
    state.value = 'sent'
  } catch (error: unknown) {
    spendProof()
    const detail = error instanceof ApiError && typeof error.body?.detail === 'string' ? error.detail : ''
    const field = error instanceof ApiError && error.status === 422 && detail ? fieldFor(detail) : null
    if (field) {
      show({ [field]: detail })
    } else if (error instanceof ApiError && error.status === 404) {
      state.value = 'off'
    } else {
      // The terms changed: fetch the current version for the next try.
      if (/terms/i.test(detail)) void loadConfig()
      const { title, text } = error instanceof ApiError && error.status === 422 && !detail
        ? { title: undefined, text: 'Check the form and try again.' }
        : refusal(error)
      summaryTitle.value = title
      summary.value = [{ text }]
    }
  } finally {
    sending.value = false
  }
}
</script>

<template>
  <AccountCard>
    <p v-if="state === 'loading'" class="text-ink-secondary" role="status">Loading…</p>

    <template v-else-if="state === 'off'">
      <h1 class="text-2xl font-[650] text-ink mb-2">New accounts are not open</h1>
      <p class="text-ink-secondary">Ask the person who runs this Library to make you an account.</p>
    </template>

    <template v-else-if="state === 'sent'">
      <h1 class="text-2xl font-[650] text-ink mb-2">Check your email</h1>
      <p class="text-ink-secondary mb-6">
        A link to confirm {{ sentTo }} is on its way. Open it to finish. No mail? It can take a few minutes, and may be
        in spam.
      </p>
      <ResendLinkForm />
    </template>

    <template v-else>
      <h1 class="text-2xl font-[650] text-ink mb-2">Create an account</h1>
      <p class="text-ink-secondary mb-6">An account comes with a household of its own for your documents.</p>
      <AppErrorSummary v-if="summary.length" :errors="summary" :title="summaryTitle" />
      <form class="space-y-4" novalidate data-testid="signup-form" @submit.prevent="onSubmit">
        <AppInput
          id="email"
          v-model="email"
          label="Email"
          type="email"
          inputmode="email"
          autocomplete="email"
          :spellcheck="false"
          :error-message="errors.email"
        />
        <AppInput
          id="display-name"
          v-model="displayName"
          label="Your name"
          autocomplete="name"
          hint="Shown to the people you share a household with."
          :error-message="errors['display-name']"
        />
        <AppInput
          id="password"
          v-model="password"
          label="Password"
          type="password"
          autocomplete="new-password"
          :hint="PASSWORD_HINT"
          revealable
          :error-message="errors.password"
        />
        <div>
          <p v-if="errors['accept-terms']" id="accept-terms-error" class="mb-1 text-sm font-medium text-error-ink">
            {{ errors['accept-terms'] }}
          </p>
          <label class="flex items-start gap-3 text-[15px] text-ink">
            <input
              id="accept-terms"
              v-model="acceptTerms"
              type="checkbox"
              class="form-checkbox mt-0.5 text-brand-fill"
              :aria-describedby="errors['accept-terms'] ? 'accept-terms-error' : undefined"
            />
            <span>
              I agree to the
              <RouterLink :to="LEGAL_PAGES.terms" target="_blank" class="font-medium text-brand hover:underline" data-testid="signup-terms-link">terms</RouterLink>
              and the
              <RouterLink :to="LEGAL_PAGES.privacy" target="_blank" class="font-medium text-brand hover:underline" data-testid="signup-privacy-link">privacy notice</RouterLink>
            </span>
          </label>
        </div>
        <div>
          <p v-if="errors.altcha" id="altcha-error" class="mb-1 text-sm font-medium text-error-ink">{{ errors.altcha }}</p>
          <!-- hidelogo: the widget's logo is a link inside an aria-hidden
               wrapper, which a keyboard reaches and a screen reader cannot
               (axe aria-hidden-focus; e2e/a11y.spec.ts). -->
          <altcha-widget
            id="altcha"
            ref="widget"
            class="signup-check"
            :challengeurl="SIGNUP_CHALLENGE_URL"
            :strings="ALTCHA_STRINGS"
            hidefooter
            hidelogo
            @statechange="onCheck"
          />
        </div>
        <AppButton type="submit" class="w-full" :disabled="sending">Create account</AppButton>
      </form>
      <p class="mt-5 text-center text-sm text-ink-secondary">
        Already have an account?
        <RouterLink to="/login" class="font-medium text-brand hover:underline">Sign in</RouterLink>
      </p>
      <div class="mt-3 text-center text-sm">
        <button
          v-if="!showResend"
          type="button"
          class="cursor-pointer font-medium text-brand hover:underline"
          data-testid="signup-resend-toggle"
          @click="showResend = true"
        >
          Signed up, but no mail came?
        </button>
        <div v-else class="text-left">
          <h2 class="mb-2 text-base font-[650] text-ink">Send a new confirmation link</h2>
          <ResendLinkForm />
        </div>
      </div>
    </template>
  </AccountCard>
</template>

<style scoped>
/* The widget draws with its own variables; give it the brand's roles. */
.signup-check {
  --altcha-max-width: 100%;
  --altcha-border-radius: var(--radius-md);
  --altcha-color-base: var(--panel);
  --altcha-color-text: var(--ink);
  --altcha-color-border: var(--control-border);
  --altcha-color-border-focus: var(--focus);
  --altcha-color-active: var(--brand-fill);
  --altcha-color-error-text: var(--error-ink);
  --altcha-color-footer-bg: var(--tile);
}
/* The app's forms base style draws every checkbox and fills a ticked one with
   currentColor (Tailwind's blue by default). Brand the widget's box as the
   terms box is (text-brand-fill). */
.signup-check :deep(.altcha-checkbox input) {
  color: var(--brand-fill);
}
</style>
