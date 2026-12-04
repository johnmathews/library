<script setup lang="ts">
/**
 * The Email-in tab of the household page (mockup 261203-email-in, decided A),
 * for members and above: the household's own address to forward mail to,
 * and who may send mail in (docs/api.md §1.26).
 *
 * Any member sees the address, copies it, and reads the senders. An admin or
 * owner also gets a new address (asked first: the old one keeps delivering
 * for 7 days, and the card says until when) and adds or removes senders.
 * The server replaces the whole list on every save, so each add or remove
 * sends the list as the server last answered it, plus or minus the one
 * address, and one save runs at a time: everything that changes the list is
 * disabled while it saves, and a change that gets through anyway is dropped.
 *
 * While the server has mail-in off (`enabled: false`), the tab says so and
 * offers nothing to press. The data loads the first time the tab shows.
 */
import { computed, ref, watch } from 'vue'
import { AppBanner, AppButton, AppInput, ConfirmDialog } from '@/components/app'
import { ApiError } from '@/api/client'
import type { Household } from '@/api/households'
import { getHouseholdEmail, MAX_SENDERS, rotateHouseholdEmail, setHouseholdSenders, type MailIn } from '@/api/householdEmail'
import { useAuthStore } from '@/stores/auth'

const props = withDefaults(defineProps<{ household: Household; active?: boolean }>(), { active: false })

const auth = useAuthStore()
const canEdit = computed(() => auth.isHouseholdAdmin)

const mail = ref<MailIn | null>(null)
const loading = ref(false)
const loadError = ref(false)

async function load(): Promise<void> {
  loading.value = true
  loadError.value = false
  try {
    mail.value = await getHouseholdEmail()
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

watch(
  () => props.active,
  (active) => {
    if (active && !mail.value && !loading.value) void load()
  },
  { immediate: true },
)

// ---- The address ----

const addressInput = ref<HTMLInputElement | null>(null)
const copyStatus = ref('')

async function copyAddress(): Promise<void> {
  if (!mail.value?.address) return
  try {
    await navigator.clipboard.writeText(mail.value.address)
    copyStatus.value = 'Address copied.'
  } catch {
    addressInput.value?.focus()
    addressInput.value?.select()
    copyStatus.value = 'Select the address and copy it.'
  }
}

const untilFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

/** Until when the old address still delivers, while that is still ahead. */
const graceUntil = computed(() => {
  const iso = mail.value?.previous_address_until
  if (!iso) return ''
  const until = new Date(iso)
  return Number.isNaN(until.getTime()) || until.getTime() <= Date.now() ? '' : untilFormat.format(until)
})

const askRotate = ref(false)
const rotating = ref(false)
const rotateError = ref('')

async function rotate(): Promise<void> {
  askRotate.value = false
  if (rotating.value) return
  rotating.value = true
  rotateError.value = ''
  copyStatus.value = ''
  try {
    mail.value = await rotateHouseholdEmail()
  } catch (err: unknown) {
    if (err instanceof ApiError && err.status === 503) {
      // Mail-in was turned off on the server since the tab loaded.
      mail.value = { enabled: false, address: null, previous_address_until: null, senders: [] }
    } else {
      rotateError.value =
        err instanceof ApiError && err.status < 500 && err.detail ? err.detail : 'The address wasn’t changed. Try again.'
    }
  } finally {
    rotating.value = false
  }
}

// ---- Senders ----

const EMAIL_SHAPE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const FORMAT_HINT = 'Enter an email address in the correct format, like name@example.com'

const newSender = ref('')
const senderError = ref('')
const listError = ref('')
/** The save in flight; while set, nothing else may change the list. */
const saving = ref<{ kind: 'add' | 'remove'; email: string } | null>(null)

const senders = computed(() => mail.value?.senders ?? [])
const full = computed(() => senders.value.length >= MAX_SENDERS)

function validate(value: string): string {
  if (!value) return 'Enter an email address'
  if (!EMAIL_SHAPE.test(value) || value.length > 254) return FORMAT_HINT
  if (senders.value.includes(value.toLowerCase())) return `${value} is already on the list.`
  return ''
}

async function save(next: string[], change: { kind: 'add' | 'remove'; email: string }): Promise<boolean> {
  saving.value = change
  listError.value = ''
  try {
    mail.value = await setHouseholdSenders(next)
    return true
  } catch (err: unknown) {
    if (change.kind === 'add' && err instanceof ApiError && err.status === 422) {
      // A validation error's list is about the format: say it the page's way.
      senderError.value = typeof err.body?.detail === 'string' && err.detail ? err.detail : FORMAT_HINT
    } else {
      listError.value =
        err instanceof ApiError && err.status < 500 && err.status !== 422 && err.detail
          ? err.detail
          : `${change.email} wasn’t ${change.kind === 'add' ? 'added' : 'removed'}. Try again.`
    }
    return false
  } finally {
    saving.value = null
  }
}

async function addSender(): Promise<void> {
  if (saving.value || full.value) return
  const value = newSender.value.trim()
  senderError.value = validate(value)
  if (senderError.value) return
  if (await save([...senders.value, value], { kind: 'add', email: value })) newSender.value = ''
}

async function removeSender(email: string): Promise<void> {
  if (saving.value) return
  senderError.value = ''
  await save(
    senders.value.filter((s) => s !== email),
    { kind: 'remove', email },
  )
}
</script>

<template>
  <div class="space-y-4">
    <p v-if="loading" class="text-sm text-ink-secondary" data-testid="email-in-loading">Loading the address…</p>
    <div v-else-if="loadError" class="card p-5 text-sm" role="alert" data-testid="email-in-load-error">
      <span class="text-error-ink">The address didn’t load.</span>
      <button
        type="button"
        class="ml-2 cursor-pointer font-[650] text-brand hover:underline"
        data-testid="email-in-retry"
        @click="load"
      >
        Try again
      </button>
    </div>

    <section
      v-else-if="mail && !mail.enabled"
      class="card p-5"
      aria-labelledby="email-in-off-title"
      data-testid="email-in-off"
    >
      <h2 id="email-in-off-title" class="mb-1 text-base font-[650] text-ink">Mail-in is not set up on this server</h2>
      <p class="text-sm text-ink-secondary">
        Ask the person who runs this Library to set it up. Until then, upload documents instead.
      </p>
    </section>

    <template v-else-if="mail">
      <section class="card space-y-3 p-5" aria-labelledby="email-in-address-title" data-testid="email-in-address-card">
        <div>
          <h2 id="email-in-address-title" class="mb-1 text-base font-[650] text-ink">Your household’s address</h2>
          <p class="text-sm text-ink-secondary">
            Forward letters and bills here. They are read and filed in {{ household.name }}.
          </p>
        </div>
        <AppBanner v-if="graceUntil" :title="`The old address keeps working until ${graceUntil}.`" data-testid="email-in-grace">
          <p class="text-sm">After that, mail sent to it is refused. Change it anywhere mail is forwarded from.</p>
        </AppBanner>
        <!-- Mail-in is on, but no address can be shown: the stored one was made
             with another LIBRARY_SECRET_KEY (docs/deployment.md §1.7.6). -->
        <p v-if="!mail.address" class="text-sm text-ink" data-testid="email-in-no-address">
          <span class="font-medium">No address yet.</span>
          {{
            canEdit
              ? 'Get a new address to show one here and start taking mail at it.'
              : 'An admin or an owner of the household can get a new address.'
          }}
        </p>
        <div v-else class="space-y-1">
          <div class="flex flex-col gap-3 sm:flex-row sm:items-end">
            <div class="min-w-0 sm:flex-1">
              <label for="email-in-address" class="mb-1 block text-sm font-medium text-ink">Address</label>
              <input
                id="email-in-address"
                ref="addressInput"
                class="form-input w-full font-mono text-sm"
                type="text"
                readonly
                :value="mail.address ?? ''"
                aria-describedby="email-in-copy-status"
                data-testid="email-in-address"
                @focus="($event.target as HTMLInputElement).select()"
              />
            </div>
            <AppButton type="button" variant="secondary" class="shrink-0" data-testid="email-in-copy" @click="copyAddress">
              Copy address
            </AppButton>
          </div>
          <!-- Always present, so the status is announced; it takes no room until it has something to say. -->
          <p id="email-in-copy-status" class="text-sm text-ink-secondary" role="status" data-testid="email-in-copy-status">
            {{ copyStatus }}
          </p>
        </div>
        <template v-if="canEdit">
          <p v-if="mail.address" class="text-sm text-ink-secondary">
            If the address got out, get a new one. The old one keeps working for 7 days.
          </p>
          <div>
            <AppButton
              type="button"
              variant="secondary"
              :disabled="rotating"
              :aria-busy="rotating ? 'true' : undefined"
              data-testid="email-in-rotate"
              @click="mail.address ? (askRotate = true) : rotate()"
            >
              {{ rotating ? 'Getting a new address…' : 'Get a new address' }}
            </AppButton>
          </div>
          <p v-if="rotateError" class="text-sm text-error-ink" role="alert" data-testid="email-in-rotate-error">
            {{ rotateError }}
          </p>
        </template>
      </section>

      <section class="card p-5" aria-labelledby="email-in-senders-title" data-testid="email-in-senders-card">
        <h2 id="email-in-senders-title" class="mb-1 text-base font-[650] text-ink">Who may send mail in</h2>
        <p class="mb-3 text-sm text-ink-secondary">
          Mail from these senders comes in, and so does mail from the confirmed email address of anyone in the
          household who can add documents. Mail from anyone else waits under
          <RouterLink to="/held-emails" class="font-[650] text-brand hover:underline">Held emails</RouterLink>
          until someone lets it in.
        </p>
        <p v-if="listError" class="mb-2 text-sm text-error-ink" role="alert" data-testid="email-in-senders-error">
          {{ listError }}
        </p>
        <p v-if="senders.length === 0" class="border-t border-line py-3 text-sm text-ink-secondary" data-testid="email-in-senders-empty">
          No one is on the list yet, so only mail from the household’s own confirmed addresses comes in. The rest waits
          under Held emails.
        </p>
        <ul v-else class="divide-y divide-line border-y border-line">
          <li
            v-for="sender in senders"
            :key="sender"
            class="flex items-center justify-between gap-3 py-2.5 text-[15px] text-ink"
            :data-testid="`email-in-sender-row-${sender}`"
          >
            <span class="min-w-0 break-all">{{ sender }}</span>
            <button
              v-if="canEdit"
              type="button"
              class="shrink-0 cursor-pointer text-sm font-[650] text-brand hover:underline disabled:cursor-default disabled:opacity-50"
              :disabled="saving !== null"
              :aria-busy="saving?.kind === 'remove' && saving.email === sender ? 'true' : undefined"
              :data-testid="`email-in-remove-${sender}`"
              @click="removeSender(sender)"
            >
              Remove<span class="sr-only"> {{ sender }}</span>
            </button>
          </li>
        </ul>

        <template v-if="canEdit">
          <form
            class="mt-4 flex flex-col gap-3 sm:flex-row sm:items-start"
            novalidate
            data-testid="email-in-add-form"
            @submit.prevent="addSender"
          >
            <AppInput
              id="email-in-sender"
              v-model="newSender"
              class="min-w-0 sm:flex-1"
              label="Email"
              type="email"
              inputmode="email"
              autocomplete="off"
              :spellcheck="false"
              :error-message="senderError || undefined"
              testid="email-in-sender"
            />
            <AppButton
              type="submit"
              variant="secondary"
              class="shrink-0 sm:mt-6"
              :disabled="saving !== null || full"
              :aria-busy="saving?.kind === 'add' ? 'true' : undefined"
              data-testid="email-in-add"
            >
              {{ saving?.kind === 'add' ? 'Adding…' : 'Add sender' }}
            </AppButton>
          </form>
          <p v-if="full" class="mt-2 text-sm text-ink-secondary" data-testid="email-in-full">
            The list is full. Remove a sender to add another.
          </p>
          <p class="mt-2 text-sm text-ink-secondary" data-testid="email-in-count">
            {{ senders.length }} of {{ MAX_SENDERS }} senders
          </p>
        </template>
        <p v-else class="mt-3 text-sm text-ink-secondary">Only an admin or an owner can change these.</p>
      </section>

      <ConfirmDialog
        :open="askRotate"
        :title="`Get a new address for ${household.name}?`"
        message="The current address keeps working for 7 days, then mail sent to it is refused. Change it anywhere mail is forwarded from."
        confirm-label="Get a new address"
        data-testid="email-in-rotate-dialog"
        @confirm="rotate"
        @cancel="askRotate = false"
      />
    </template>
  </div>
</template>
