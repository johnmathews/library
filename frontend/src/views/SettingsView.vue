<script setup lang="ts">
/**
 * Settings, organised into tabs:
 *   - Account (first, and open by default): the email address, change
 *     password, and delete the account (components/account/AccountPanel.vue,
 *     mockup 261203-account-pages option 3A).
 *   - Dashboard: which metadata fields show on the dashboard tiles
 *     (checkboxes + explicit save; PUT /api/settings).
 *   - Appearance: the page-canvas tone behind the tiles — swatches that apply
 *     live and auto-save per click (PUT /api/settings/appearance).
 *   - Notifications: Pushover push notifications + the email addresses a user
 *     forwards documents from (explicit save; PUT /api/settings/notifications).
 *   - Connected apps: MCP clients (claude.ai, ChatGPT, Claude Code) approved
 *     over OAuth, each with an inline-confirmed Disconnect (GET/DELETE
 *     /api/oauth/grants, loaded lazily on first show; 404 = OAuth is off).
 * A public-demo account (`auth.isDemo`) gets neither Notifications nor
 * Connected apps, and the Account tab without its password and delete cards.
 * All preferences live per-user on the server and in the auth store. Since
 * the households work these tabs are the person's own only: Email triage moved to the
 * household page and LLM backend to the operator's Admin page.
 */
import { computed, onMounted, ref, watch } from 'vue'
import { AppButton, AppBanner, AppCheckboxes, AppErrorSummary, AppInput, AppTextarea, PageHeader } from '@/components/app'
import { ApiError } from '@/api/client'
import {
  BACKGROUND_TONES,
  DEFAULT_BACKGROUND_TONE,
  DEFAULT_TILE_PREVIEW,
  DOCK_POSITIONS,
  NEUTRAL_KIND_COLOR,
  NOTIFICATION_EVENTS,
  PHONE_COLUMNS_OPTIONS,
  SUGGESTED_COLORS,
  TILE_PREVIEWS,
  ASK_PROFILE_MAX_CHARS,
  updateAppearance,
  updateAskProfile,
  updateKindColors,
  updateNotifications,
  updateSettings,
  type BackgroundTone,
  type DashboardField,
  type DockPosition,
  type TilePreview,
} from '@/api/settings'
import { listOAuthGrants, revokeOAuthGrant, type OAuthGrant } from '@/api/oauth'
import { listKinds, type KindOption } from '@/api/taxonomy'
import { formatDateTime } from '@/utils/documentFormat'
import { isHexColor, resolveKindColor } from '@/utils/kindColor'
import AccountPanel from '@/components/account/AccountPanel.vue'
import DashboardFieldsEditor from '@/components/DashboardFieldsEditor.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()

type Tab =
  | 'account'
  | 'dashboard'
  | 'appearance'
  | 'ask'
  | 'notifications'
  | 'connected-apps'
const tab = ref<Tab>('account')

// --- Dashboard fields --------------------------------------------------------

// Seed the editor model (ordered, enabled fields) from the store's preferences.
const selected = ref<DashboardField[]>([...auth.dashboardFields])

const saved = ref(false)
const errorMessage = ref<string | null>(null)
const saving = ref(false)

async function onSubmit(): Promise<void> {
  saving.value = true
  saved.value = false
  errorMessage.value = null
  try {
    const fields = selected.value as DashboardField[]
    const result = await updateSettings({ dashboard_fields: fields })
    auth.applyPreferences(result)
    // Reflect the server-cleaned set back into the form.
    selected.value = [...result.dashboard_fields]
    saved.value = true
  } catch {
    errorMessage.value = 'Sorry, your settings could not be saved. Try again.'
  } finally {
    saving.value = false
  }
}

// --- Appearance (page-canvas tone) ------------------------------------------

const selectedTone = ref<BackgroundTone>(auth.backgroundTone)
const toneError = ref<string | null>(null)

async function selectTone(tone: BackgroundTone): Promise<void> {
  if (tone === selectedTone.value) return
  const previous = selectedTone.value
  selectedTone.value = tone
  toneError.value = null
  // Optimistic: update the store now so App.vue's watcher repaints the canvas
  // instantly, before the round-trip resolves.
  if (auth.user) auth.applyPreferences({ ...auth.user.preferences, background_tone: tone })
  try {
    const result = await updateAppearance(
      tone,
      selectedTilePreview.value,
      auth.dockPosition,
      auth.phoneColumns,
      auth.hideSummaryMobile,
    )
    auth.applyPreferences(result)
    selectedTone.value = result.background_tone ?? DEFAULT_BACKGROUND_TONE
  } catch {
    selectedTone.value = previous
    if (auth.user) auth.applyPreferences({ ...auth.user.preferences, background_tone: previous })
    toneError.value = 'Sorry, your appearance preference could not be saved. Try again.'
  }
}

// --- Appearance (document tile preview) -------------------------------------

const selectedTilePreview = ref<TilePreview>(auth.tilePreview)

async function selectTilePreview(mode: TilePreview): Promise<void> {
  if (mode === selectedTilePreview.value) return
  const previous = selectedTilePreview.value
  selectedTilePreview.value = mode
  toneError.value = null
  // Optimistic: update the store now so the dashboard reflects it immediately.
  if (auth.user) auth.applyPreferences({ ...auth.user.preferences, tile_preview: mode })
  try {
    const result = await updateAppearance(
      selectedTone.value,
      mode,
      auth.dockPosition,
      auth.phoneColumns,
      auth.hideSummaryMobile,
    )
    auth.applyPreferences(result)
    selectedTilePreview.value = result.tile_preview ?? DEFAULT_TILE_PREVIEW
  } catch {
    selectedTilePreview.value = previous
    if (auth.user) auth.applyPreferences({ ...auth.user.preferences, tile_preview: previous })
    toneError.value = 'Sorry, your appearance preference could not be saved. Try again.'
  }
}

// --- Appearance (action dock position) --------------------------------------

/** Human-readable labels for the dock position buttons. */
const DOCK_POSITION_LABELS: Record<DockPosition, string> = {
  'top-left': 'Top left',
  'top-middle': 'Top middle',
  'top-right': 'Top right',
  'bottom-left': 'Bottom left',
  'bottom-right': 'Bottom right',
}

async function selectDockPosition(position: DockPosition): Promise<void> {
  if (position === auth.dockPosition) return
  const previous = auth.dockPosition
  toneError.value = null
  // Optimistic: update the store now so the floating dock moves immediately.
  if (auth.user) auth.applyPreferences({ ...auth.user.preferences, dock_position: position })
  try {
    const result = await updateAppearance(
      selectedTone.value,
      selectedTilePreview.value,
      position,
      auth.phoneColumns,
      auth.hideSummaryMobile,
    )
    auth.applyPreferences(result)
  } catch {
    if (auth.user) auth.applyPreferences({ ...auth.user.preferences, dock_position: previous })
    toneError.value = 'Sorry, your appearance preference could not be saved. Try again.'
  }
}

// --- Appearance (phone columns) ---------------------------------------------

async function selectPhoneColumns(count: number): Promise<void> {
  if (count === auth.phoneColumns) return
  const previous = auth.phoneColumns
  toneError.value = null
  // Optimistic: update the store now so the dashboard grid reflows immediately.
  if (auth.user) auth.applyPreferences({ ...auth.user.preferences, phone_columns: count })
  try {
    const result = await updateAppearance(
      selectedTone.value,
      selectedTilePreview.value,
      auth.dockPosition,
      count,
      auth.hideSummaryMobile,
    )
    auth.applyPreferences(result)
  } catch {
    if (auth.user) auth.applyPreferences({ ...auth.user.preferences, phone_columns: previous })
    toneError.value = 'Sorry, your appearance preference could not be saved. Try again.'
  }
}

// --- Appearance (hide tile description on mobile) ---------------------------

async function toggleHideSummaryMobile(next: boolean): Promise<void> {
  if (next === auth.hideSummaryMobile) return
  const previous = auth.hideSummaryMobile
  toneError.value = null
  // Optimistic: update the store now so the dashboard tiles reflow immediately.
  if (auth.user) auth.applyPreferences({ ...auth.user.preferences, hide_summary_mobile: next })
  try {
    const result = await updateAppearance(
      selectedTone.value,
      selectedTilePreview.value,
      auth.dockPosition,
      auth.phoneColumns,
      next,
    )
    auth.applyPreferences(result)
  } catch {
    if (auth.user) auth.applyPreferences({ ...auth.user.preferences, hide_summary_mobile: previous })
    toneError.value = 'Sorry, your appearance preference could not be saved. Try again.'
  }
}

// --- Appearance (per-kind tile border colours) ------------------------------

// All kinds, listed for the colour editor; ordered most-used first so the ones
// the user actually has sit at the top. Loaded once on mount.
const kinds = ref<KindOption[]>([])
const sortedKinds = computed<KindOption[]>(() =>
  [...kinds.value].sort(
    (a, b) => b.document_count - a.document_count || a.name.localeCompare(b.name),
  ),
)

onMounted(async () => {
  try {
    const loaded = await listKinds()
    if (Array.isArray(loaded)) kinds.value = loaded
  } catch {
    // Non-fatal: the colour editor simply shows no rows if kinds can't load.
  }
})

// Local, editable copy of the user's overrides; the source of truth for the
// pickers. Seeded from the store and reconciled with the server after each save.
const kindColorOverrides = ref<Record<string, string>>({ ...auth.kindColors })
const kindColorError = ref<string | null>(null)

const hasCustomColors = computed(() => Object.keys(kindColorOverrides.value).length > 0)
function isCustomised(slug: string): boolean {
  return slug in kindColorOverrides.value
}

// The colour shown in a kind's picker: its resolved colour (override → default)
// or a neutral grey stand-in for kinds with no colour (the native <input
// type="color"> always needs a concrete hex).
function pickerValue(slug: string): string {
  return resolveKindColor(slug, kindColorOverrides.value) ?? NEUTRAL_KIND_COLOR
}

/** Replace the whole override map, saving optimistically with rollback. */
async function persistKindColors(next: Record<string, string>): Promise<void> {
  const previous = { ...kindColorOverrides.value }
  kindColorOverrides.value = next
  kindColorError.value = null
  // Optimistic: repaint the dashboard tiles immediately via the store.
  if (auth.user) auth.applyPreferences({ ...auth.user.preferences, kind_colors: next })
  try {
    const result = await updateKindColors(next)
    auth.applyPreferences(result)
    kindColorOverrides.value = { ...(result.kind_colors ?? {}) }
  } catch {
    kindColorOverrides.value = previous
    if (auth.user) auth.applyPreferences({ ...auth.user.preferences, kind_colors: previous })
    kindColorError.value = 'Sorry, your document type colours could not be saved. Try again.'
  }
}

function setKindColor(slug: string, hex: string): void {
  if (!isHexColor(hex)) return
  void persistKindColors({ ...kindColorOverrides.value, [slug]: hex.toLowerCase() })
}

/** Native colour input commit (`change`, not `input`, so it fires once). */
function onPickKindColor(slug: string, event: Event): void {
  setKindColor(slug, (event.target as HTMLInputElement).value)
}

function resetKindColor(slug: string): void {
  if (!isCustomised(slug)) return
  const next = { ...kindColorOverrides.value }
  delete next[slug]
  void persistKindColors(next)
}

function resetAllKindColors(): void {
  if (hasCustomColors.value) void persistKindColors({})
}

// --- Notifications (Pushover + email forwarding) ----------------------------

const notificationEventItems = NOTIFICATION_EVENTS.map((event) => ({
  value: event.value,
  text: event.label,
}))

// Seed the form from the store's current notification preferences. Secrets are
// never returned, so the token/key inputs start blank: a blank value on submit
// keeps the stored secret unchanged when the corresponding *_set flag is true.
const notifEnabled = ref<boolean>(auth.notificationSettings.enabled)
const notifAppToken = ref<string>('')
const notifUserKey = ref<string>('')
const notifDevice = ref<string>(auth.notificationSettings.pushover_device ?? '')
const notifEvents = ref<string[]>([...auth.notificationSettings.events])
const notifIncludeImage = ref<boolean>(auth.notificationSettings.include_image)
const notifAddresses = ref<string>(auth.notificationSettings.email_forward_addresses.join('\n'))
const notifAppTokenSet = ref<boolean>(auth.notificationSettings.pushover_app_token_set)
const notifUserKeySet = ref<boolean>(auth.notificationSettings.pushover_user_key_set)

const notifSaved = ref(false)
const notifError = ref<string | null>(null)
const notifSaving = ref(false)

/** Split a textarea of comma/newline-separated addresses into a trimmed list. */
function parseAddresses(raw: string): string[] {
  return raw
    .split(/[\n,]/)
    .map((address) => address.trim())
    .filter((address) => address.length > 0)
}

/** Re-seed the form fields from a fresh notification read model. */
function seedNotifications(): void {
  const prefs = auth.notificationSettings
  notifEnabled.value = prefs.enabled
  notifDevice.value = prefs.pushover_device ?? ''
  notifEvents.value = [...prefs.events]
  notifIncludeImage.value = prefs.include_image
  notifAddresses.value = prefs.email_forward_addresses.join('\n')
  notifAppTokenSet.value = prefs.pushover_app_token_set
  notifUserKeySet.value = prefs.pushover_user_key_set
  // Secrets are never returned, so clear the entry fields after a save.
  notifAppToken.value = ''
  notifUserKey.value = ''
}

async function onNotificationsSubmit(): Promise<void> {
  notifSaving.value = true
  notifSaved.value = false
  notifError.value = null
  try {
    const result = await updateNotifications({
      enabled: notifEnabled.value,
      // Send the secret only when the user typed one; a blank value keeps the
      // stored secret unchanged on the server.
      pushover_app_token: notifAppToken.value.trim() || undefined,
      pushover_user_key: notifUserKey.value.trim() || undefined,
      pushover_device: notifDevice.value.trim() || null,
      events: notifEvents.value,
      include_image: notifIncludeImage.value,
      email_forward_addresses: parseAddresses(notifAddresses.value),
    })
    auth.applyPreferences(result)
    seedNotifications()
    notifSaved.value = true
  } catch (error) {
    notifError.value =
      error instanceof ApiError
        ? error.detail
        : 'Sorry, your notification settings could not be saved. Try again.'
  } finally {
    notifSaving.value = false
  }
}

// --- Ask (About you) ---------------------------------------------------------

// Free text, so an explicit Save rather than the appearance tab's save-per-click:
// nobody wants a network round-trip per keystroke, and a half-typed note must
// never reach the prompt. The draft is seeded from the store once; the store
// is only updated from the server's echo on a successful save.
const askProfile = ref(auth.askProfile)
const askProfileSaving = ref(false)
const askProfileSaved = ref(false)
const askProfileError = ref<string | null>(null)

async function onAskProfileSubmit(): Promise<void> {
  askProfileSaving.value = true
  askProfileSaved.value = false
  askProfileError.value = null
  try {
    const result = await updateAskProfile(askProfile.value)
    auth.applyPreferences(result)
    askProfile.value = result.ask_profile ?? ''
    askProfileSaved.value = true
  } catch (error) {
    askProfileError.value =
      error instanceof ApiError && error.status === 422
        ? `Keep the notes under ${ASK_PROFILE_MAX_CHARS} characters.`
        : 'Sorry, your notes could not be saved. Try again.'
  } finally {
    askProfileSaving.value = false
  }
}

// --- Connected apps (OAuth grants) --------------------------------------------
// Loaded lazily on the tab's first show. A 404 means OAuth is off on this
// server (LIBRARY_PUBLIC_BASE_URL unset), which the tab explains rather than
// reporting as an error.
type GrantsState = 'idle' | 'loading' | 'loaded' | 'off' | 'error'
const grants = ref<OAuthGrant[]>([])
const grantsState = ref<GrantsState>('idle')
/** The grant whose inline "Disconnect?" confirmation is showing. */
const confirmingGrant = ref<number | null>(null)
const revokingGrant = ref<number | null>(null)
const grantsError = ref<string | null>(null)
const revokedName = ref<string | null>(null)

/** A grant's display name; clients may register without one. */
function grantName(grant: OAuthGrant): string {
  return grant.client_name || 'Unnamed app'
}

async function loadGrants(): Promise<void> {
  grantsState.value = 'loading'
  grantsError.value = null
  try {
    grants.value = await listOAuthGrants()
    grantsState.value = 'loaded'
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      grantsState.value = 'off'
    } else {
      grantsState.value = 'error'
      grantsError.value = 'Sorry, your connected apps could not be loaded. Try again.'
    }
  }
}

function askRevoke(grantId: number): void {
  confirmingGrant.value = grantId
  grantsError.value = null
  revokedName.value = null
}

async function confirmRevoke(grant: OAuthGrant): Promise<void> {
  if (revokingGrant.value !== null) return
  revokingGrant.value = grant.id
  grantsError.value = null
  try {
    await revokeOAuthGrant(grant.id)
    grants.value = grants.value.filter((row) => row.id !== grant.id)
    revokedName.value = grantName(grant)
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      // Already disconnected (another tab, or a disabled account): drop the row.
      grants.value = grants.value.filter((row) => row.id !== grant.id)
      revokedName.value = grantName(grant)
    } else {
      grantsError.value = `Sorry, ${grantName(grant)} could not be disconnected. Try again.`
    }
  } finally {
    revokingGrant.value = null
    confirmingGrant.value = null
  }
}

watch(tab, (current) => {
  if (current === 'connected-apps' && grantsState.value === 'idle') void loadGrants()
})

/** Sentence-case label above a read-only triage value. */
const triageLabelClass = 'block text-[13px] font-medium text-ink-secondary'
const triageValueClass = 'text-sm text-ink'

const cardClass = 'card p-6'
// Six tabs are wider than a phone, so the tablist scrolls sideways
// (`overflow-x-auto`) and tabs never shrink or wrap. No `-mb-px` here, unlike
// AdminView: inside a scroll container the 1px overlap becomes a 1px vertical
// scroll, so the active underline sits on the hairline instead.
const tabClass = (active: boolean): string =>
  [
    'shrink-0 whitespace-nowrap px-4 py-2 text-sm font-medium border-b-2 transition cursor-pointer',
    active
      ? 'border-brand text-brand'
      : 'border-transparent text-ink-secondary hover:text-ink',
  ].join(' ')
</script>

<template>
  <div id="settings-page" class="w-full">
    <PageHeader title="Settings" />

    <div id="settings-tablist" role="tablist" class="flex gap-1 overflow-x-auto border-b border-line mb-6">
      <button
        id="settings-tab-account"
        role="tab"
        type="button"
        aria-controls="settings-panel-account"
        :aria-selected="tab === 'account'"
        :tabindex="tab === 'account' ? 0 : -1"
        :class="tabClass(tab === 'account')"
        data-testid="tab-account-btn"
        @click="tab = 'account'"
      >
        Account
      </button>
      <button
        id="settings-tab-dashboard"
        role="tab"
        type="button"
        :aria-selected="tab === 'dashboard'"
        :tabindex="tab === 'dashboard' ? 0 : -1"
        :class="tabClass(tab === 'dashboard')"
        data-testid="tab-dashboard-btn"
        @click="tab = 'dashboard'"
      >
        Dashboard
      </button>
      <button
        id="settings-tab-appearance"
        role="tab"
        type="button"
        :aria-selected="tab === 'appearance'"
        :tabindex="tab === 'appearance' ? 0 : -1"
        :class="tabClass(tab === 'appearance')"
        data-testid="tab-appearance-btn"
        @click="tab = 'appearance'"
      >
        Appearance
      </button>
      <button
        id="settings-tab-ask"
        role="tab"
        type="button"
        :aria-selected="tab === 'ask'"
        :tabindex="tab === 'ask' ? 0 : -1"
        :class="tabClass(tab === 'ask')"
        data-testid="tab-ask-btn"
        @click="tab = 'ask'"
      >
        Ask
      </button>
      <!-- Notifications and Connected apps are a person's own reach outside
           the app, which a demo account may not set up (the server refuses). -->
      <button
        v-if="!auth.isDemo"
        id="settings-tab-notifications"
        role="tab"
        type="button"
        :aria-selected="tab === 'notifications'"
        :tabindex="tab === 'notifications' ? 0 : -1"
        :class="tabClass(tab === 'notifications')"
        data-testid="tab-notifications-btn"
        @click="tab = 'notifications'"
      >
        Notifications
      </button>
      <button
        v-if="!auth.isDemo"
        id="settings-tab-connected-apps"
        role="tab"
        type="button"
        :aria-selected="tab === 'connected-apps'"
        :tabindex="tab === 'connected-apps' ? 0 : -1"
        :class="tabClass(tab === 'connected-apps')"
        data-testid="tab-connected-apps-btn"
        @click="tab = 'connected-apps'"
      >
        Connected apps
      </button>
    </div>

    <!-- Account tab -->
    <section
      id="settings-panel-account"
      v-show="tab === 'account'"
      role="tabpanel"
      aria-labelledby="settings-tab-account"
      data-testid="tab-account"
    >
      <AccountPanel />
    </section>

    <!-- Dashboard tab -->
    <section id="settings-panel-dashboard" v-show="tab === 'dashboard'" role="tabpanel" data-testid="tab-dashboard">
      <AppErrorSummary
        v-if="errorMessage"
        :errors="[{ text: errorMessage }]"
        data-testid="settings-error"
      />

      <div v-if="saved" class="mb-6">
        <AppBanner variant="success" data-testid="settings-saved">
          <p>Your settings have been saved.</p>
        </AppBanner>
      </div>

      <div id="settings-card-dashboard-fields" :class="cardClass">
        <form data-testid="dashboard-fields-form" @submit.prevent="onSubmit">
          <h2 class="text-base font-[650] text-ink">Dashboard tile fields</h2>
          <p class="mb-4 mt-1 text-sm text-ink-secondary">
            Choose which fields show on document cards and the order they appear
            in. Drag the handle or use the arrows to reorder. The document title
            and thumbnail are always shown.
          </p>
          <DashboardFieldsEditor v-model="selected" />
          <div class="mt-6">
            <AppButton type="submit" :busy="saving" busy-label="Saving…">Save changes</AppButton>
          </div>
        </form>
      </div>
    </section>

    <!-- Appearance tab -->
    <section id="settings-panel-appearance" v-show="tab === 'appearance'" role="tabpanel" data-testid="tab-appearance">
      <AppErrorSummary
        v-if="toneError"
        :errors="[{ text: toneError }]"
        data-testid="appearance-error"
      />

      <div id="settings-card-background" :class="cardClass">
        <fieldset>
          <legend class="text-base font-[650] text-ink">
            Page background
          </legend>
          <p class="text-sm text-ink-secondary mt-1">
            The canvas colour behind your document tiles. Applies in light mode and saves to your
            account automatically.
          </p>
          <div role="radiogroup" aria-label="Page background" class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6 gap-3 mt-5">
            <button
              v-for="tone in BACKGROUND_TONES"
              :key="tone.value"
              type="button"
              role="radio"
              :aria-checked="selectedTone === tone.value"
              :data-testid="`tone-${tone.value}`"
              :class="[
                'flex items-center gap-3 rounded-sm border bg-panel p-3 text-left transition-colors cursor-pointer',
                selectedTone === tone.value
                  ? 'border-brand ring-1 ring-brand'
                  : 'border-control-border hover:bg-tile',
              ]"
              @click="selectTone(tone.value)"
            >
              <span
                class="w-8 h-8 shrink-0 rounded-sm border border-control-border"
                :style="{ backgroundColor: tone.swatch }"
              ></span>
              <span class="text-sm font-medium text-ink">{{
                tone.text
              }}</span>
            </button>
          </div>
        </fieldset>
      </div>

      <div id="settings-card-tile-preview" :class="cardClass" class="mt-6">
        <fieldset>
          <legend class="text-base font-[650] text-ink">
            Document previews
          </legend>
          <p class="text-sm text-ink-secondary mt-1">
            How each dashboard tile shows the document's first page. Saves to your account
            automatically.
          </p>
          <div role="radiogroup" aria-label="Document previews" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 mt-5">
            <button
              v-for="mode in TILE_PREVIEWS"
              :key="mode.value"
              type="button"
              role="radio"
              :aria-checked="selectedTilePreview === mode.value"
              :data-testid="`tile-${mode.value}`"
              :class="[
                'flex flex-col gap-1 rounded-sm border bg-panel p-3 text-left transition-colors cursor-pointer',
                selectedTilePreview === mode.value
                  ? 'border-brand ring-1 ring-brand'
                  : 'border-control-border hover:bg-tile',
              ]"
              @click="selectTilePreview(mode.value)"
            >
              <span class="text-sm font-medium text-ink">{{ mode.text }}</span>
              <span class="text-xs text-ink-secondary">{{ mode.hint }}</span>
            </button>
          </div>
        </fieldset>
      </div>

      <div id="settings-card-dock-position" :class="cardClass" class="mt-6">
        <fieldset>
          <legend class="text-base font-[650] text-ink">
            Action dock position
          </legend>
          <p class="text-sm text-ink-secondary mt-1">
            Where the floating action dock sits on screen. Saves to your account automatically.
          </p>
          <div
            role="radiogroup"
            aria-label="Action dock position"
            data-testid="settings-dock-position"
            class="grid grid-cols-3 sm:grid-cols-5 gap-3 mt-5"
          >
            <button
              v-for="position in DOCK_POSITIONS"
              :key="position"
              type="button"
              role="radio"
              :aria-checked="auth.dockPosition === position"
              :data-testid="`dock-position-${position}`"
              :class="[
                'flex items-center justify-center rounded-sm border bg-panel p-3 text-sm font-medium transition-colors cursor-pointer',
                auth.dockPosition === position
                  ? 'border-brand ring-1 ring-brand text-brand'
                  : 'border-control-border text-ink hover:bg-tile',
              ]"
              @click="selectDockPosition(position)"
            >
              {{ DOCK_POSITION_LABELS[position] }}
            </button>
          </div>
        </fieldset>
      </div>

      <div id="settings-card-phone-columns" :class="cardClass" class="mt-6">
        <fieldset>
          <legend class="text-base font-[650] text-ink">
            Phone columns
          </legend>
          <p class="text-sm text-ink-secondary mt-1">
            How many dashboard tile columns to show on a phone-sized screen. Saves
            to your account automatically.
          </p>
          <div
            role="radiogroup"
            aria-label="Phone columns"
            data-testid="settings-phone-columns"
            class="grid grid-cols-3 gap-3 mt-5 max-w-xs"
          >
            <button
              v-for="count in PHONE_COLUMNS_OPTIONS"
              :key="count"
              type="button"
              role="radio"
              :aria-checked="auth.phoneColumns === count"
              :data-testid="`phone-columns-${count}`"
              :class="[
                'flex items-center justify-center rounded-sm border bg-panel p-3 text-sm font-medium transition-colors cursor-pointer',
                auth.phoneColumns === count
                  ? 'border-brand ring-1 ring-brand text-brand'
                  : 'border-control-border text-ink hover:bg-tile',
              ]"
              @click="selectPhoneColumns(count)"
            >
              {{ count }}
            </button>
          </div>
        </fieldset>
      </div>

      <div id="settings-card-hide-summary-mobile" :class="cardClass" class="mt-6">
        <fieldset>
          <legend class="text-base font-[650] text-ink">
            Tile description on mobile
          </legend>
          <p class="text-sm text-ink-secondary mt-1">
            On a phone-sized screen, dashboard tiles can get long and skinny.
            Hide the description at the bottom of each tile to keep them compact.
            Only affects phones; larger screens always show it. Saves to your
            account automatically.
          </p>
          <label class="flex items-center gap-2 py-1 mt-5">
            <input
              :checked="auth.hideSummaryMobile"
              id="hide-summary-mobile"
              type="checkbox"
              class="form-checkbox"
              data-testid="hide-summary-mobile"
              @change="toggleHideSummaryMobile(($event.target as HTMLInputElement).checked)"
            />
            <span class="text-sm font-medium text-ink"
              >Hide tile descriptions on phones</span
            >
          </label>
        </fieldset>
      </div>

      <div id="settings-card-kind-colors" :class="cardClass" class="mt-6">
        <fieldset>
          <legend class="text-base font-[650] text-ink">
            Document type colours
          </legend>
          <p class="text-sm text-ink-secondary mt-1">
            Give each document type a coloured border on the dashboard so you can
            spot it at a glance. Pick any colour or tap a suggestion; “Default”
            restores a type's built-in colour. Saves to your account automatically.
          </p>

          <AppErrorSummary
            v-if="kindColorError"
            :errors="[{ text: kindColorError }]"
            class="mt-4"
            data-testid="kind-colors-error"
          />

          <ul class="mt-5 space-y-2">
            <li
              v-for="kind in sortedKinds"
              :key="kind.slug"
              class="flex flex-wrap items-center gap-x-4 gap-y-2 py-1"
              :data-testid="`kind-color-row-${kind.slug}`"
            >
              <label class="flex items-center gap-2 min-w-[11rem] cursor-pointer">
                <input
                  type="color"
                  :value="pickerValue(kind.slug)"
                  :aria-label="`Border colour for ${kind.name}`"
                  :data-testid="`kind-color-input-${kind.slug}`"
                  class="h-8 w-8 shrink-0 cursor-pointer rounded-sm border border-control-border bg-transparent"
                  @change="onPickKindColor(kind.slug, $event)"
                />
                <span class="text-sm font-medium text-ink">{{ kind.name }}</span>
                <span class="text-xs text-ink-secondary">{{ kind.document_count }}</span>
              </label>

              <div
                class="flex items-center gap-1.5"
                role="group"
                :aria-label="`Suggested colours for ${kind.name}`"
              >
                <button
                  v-for="swatch in SUGGESTED_COLORS"
                  :key="swatch.hex"
                  type="button"
                  :title="swatch.name"
                  :aria-label="`${swatch.name} for ${kind.name}`"
                  class="h-5 w-5 rounded-full border border-control-border transition hover:scale-110 cursor-pointer"
                  :style="{ backgroundColor: swatch.hex }"
                  @click="setKindColor(kind.slug, swatch.hex)"
                ></button>
              </div>

              <button
                type="button"
                class="ml-auto text-xs font-medium text-brand hover:underline disabled:opacity-40 disabled:no-underline disabled:cursor-default cursor-pointer"
                :disabled="!isCustomised(kind.slug)"
                :data-testid="`kind-color-reset-${kind.slug}`"
                @click="resetKindColor(kind.slug)"
              >
                Default
              </button>
            </li>
          </ul>

          <div class="mt-5">
            <button
              type="button"
              class="text-sm font-medium text-brand hover:underline disabled:opacity-40 disabled:no-underline disabled:cursor-default cursor-pointer"
              :disabled="!hasCustomColors"
              data-testid="kind-colors-reset-all"
              @click="resetAllKindColors"
            >
              Reset all to defaults
            </button>
          </div>
        </fieldset>
      </div>
    </section>

    <!-- Ask tab -->
    <section id="settings-panel-ask" v-show="tab === 'ask'" role="tabpanel" data-testid="tab-ask">
      <AppErrorSummary
        v-if="askProfileError"
        :errors="[{ text: askProfileError }]"
        data-testid="ask-profile-error"
      />

      <div v-if="askProfileSaved" class="mb-6">
        <AppBanner variant="success" data-testid="ask-profile-saved">
          <p>Your notes have been saved. Ask uses them from your next question.</p>
        </AppBanner>
      </div>

      <div id="settings-card-ask-profile" :class="cardClass">
        <form data-testid="ask-profile-form" @submit.prevent="onAskProfileSubmit">
          <h2 class="text-base font-[650] text-ink">About you</h2>
          <p class="text-sm text-ink-secondary mt-1">
            Ask reads these notes with every question, as facts about you and your
            household that the documents themselves never state: who lives with
            you, your current address, which car is the family car, where you
            work, when you moved. Plain sentences are fine. Ask treats them as
            authoritative — if a document and your notes disagree, your notes win.
            Only you can see them.
          </p>
          <div class="mt-5">
            <AppTextarea
              id="ask-profile"
              label="Notes about you and your household"
              :rows="8"
              autocomplete="off"
              :hint="`Up to ${ASK_PROFILE_MAX_CHARS} characters.`"
              testid="ask-profile"
              v-model="askProfile"
            />
          </div>
          <div class="mt-6">
            <AppButton type="submit" :busy="askProfileSaving" busy-label="Saving…">Save changes</AppButton>
          </div>
        </form>
      </div>
    </section>

    <!-- Notifications tab -->
    <section
      v-if="!auth.isDemo"
      id="settings-panel-notifications"
      v-show="tab === 'notifications'"
      role="tabpanel"
      data-testid="tab-notifications"
    >
      <AppErrorSummary
        v-if="notifError"
        :errors="[{ text: notifError }]"
        data-testid="notifications-error"
      />

      <div v-if="notifSaved" class="mb-6">
        <AppBanner variant="success" data-testid="notifications-saved">
          <p>Your notification settings have been saved.</p>
        </AppBanner>
      </div>

      <div id="settings-card-notifications" :class="cardClass">
        <form @submit.prevent="onNotificationsSubmit">
          <label class="flex items-center gap-2 py-1">
            <input
              v-model="notifEnabled"
              id="notifications-enabled"
              type="checkbox"
              class="form-checkbox"
              data-testid="notifications-enabled"
            />
            <span class="text-sm font-medium text-ink"
              >Enable push notifications</span
            >
          </label>
          <p class="text-sm text-ink-secondary mb-5">
            Send push notifications to your devices via
            <a href="https://pushover.net" class="text-brand underline">Pushover</a>. Enabling
            this requires a valid app token and user key.
          </p>

          <div class="space-y-5">
            <AppInput
              id="pushover-app-token"
              revealable
              label="Pushover application token"
              autocomplete="off"
              :placeholder="notifAppTokenSet ? '••••••••••••••••' : ''"
              :hint="
                notifAppTokenSet
                  ? 'Saved — type a new token to replace it, or leave blank to keep it.'
                  : 'The API token from your Pushover application.'
              "
              v-model="notifAppToken"
            />
            <AppInput
              id="pushover-user-key"
              revealable
              label="Pushover user key"
              autocomplete="off"
              :placeholder="notifUserKeySet ? '••••••••••••••••' : ''"
              :hint="
                notifUserKeySet
                  ? 'Saved — type a new key to replace it, or leave blank to keep it.'
                  : 'Your Pushover user (or group) key.'
              "
              v-model="notifUserKey"
            />
            <AppInput
              id="pushover-device"
              label="Pushover device (optional)"
              autocomplete="off"
              hint="Limit notifications to a single device. Leave blank for all devices."
              v-model="notifDevice"
            />

            <AppCheckboxes
              id="notification-events"
              legend="Notify me about"
              legend-size="s"
              hint="Choose which document events trigger a notification."
              :items="notificationEventItems"
              v-model="notifEvents"
              small
            />

            <div>
              <label class="flex items-center gap-2 py-1">
                <input
                  v-model="notifIncludeImage"
                  id="notifications-include-image"
                  type="checkbox"
                  class="form-checkbox"
                  aria-describedby="notifications-include-image-hint"
                  data-testid="notifications-include-image"
                />
                <span>Include a picture of the first page</span>
              </label>
              <p id="notifications-include-image-hint" class="text-sm text-ink-secondary">
                The picture is uploaded to Pushover, which deletes it once your device has
                downloaded it. It may show on your lock screen.
              </p>
            </div>

            <AppTextarea
              id="email-forward-addresses"
              label="Email addresses you forward documents from"
              :rows="4"
              autocomplete="off"
              hint="One per line (or comma-separated). Documents arriving from these addresses are attributed to you."
              v-model="notifAddresses"
            />
          </div>

          <div class="mt-6">
            <AppButton type="submit" :busy="notifSaving" busy-label="Saving…">Save changes</AppButton>
          </div>
        </form>
      </div>
    </section>

    <!-- Connected apps tab: MCP clients approved over OAuth. -->
    <section
      v-if="!auth.isDemo"
      id="settings-panel-connected-apps"
      v-show="tab === 'connected-apps'"
      role="tabpanel"
      data-testid="tab-connected-apps"
    >
      <div v-if="grantsError" class="mb-6">
        <AppBanner variant="error" title="Something went wrong" data-testid="connected-apps-error">
          <p>{{ grantsError }}</p>
          <AppButton
            v-if="grantsState === 'error'"
            type="button"
            variant="secondary"
            size="sm"
            class="mt-3"
            data-testid="connected-apps-retry"
            @click="loadGrants"
          >
            Try again
          </AppButton>
        </AppBanner>
      </div>

      <div v-if="revokedName" class="mb-6">
        <AppBanner variant="success" data-testid="connected-apps-revoked">
          <p>{{ revokedName }} is disconnected. It can no longer reach the Library.</p>
        </AppBanner>
      </div>

      <div id="settings-card-connected-apps" :class="cardClass">
        <h2 class="text-base font-[650] text-ink">Connected apps</h2>
        <p class="mt-1 text-sm text-ink-secondary">
          Apps such as Claude and ChatGPT that you approved to use the Library as you. A
          disconnected app loses access at once; to use it again, connect it again from the app.
        </p>

        <p
          v-if="grantsState === 'loading'"
          class="mt-4 text-sm text-ink-secondary"
          data-testid="connected-apps-loading"
        >
          Loading your connected apps…
        </p>

        <p
          v-else-if="grantsState === 'off'"
          class="mt-4 text-sm text-ink-secondary"
          data-testid="connected-apps-off"
        >
          Connecting apps this way is turned off on this Library server. An administrator turns it
          on by setting the server's public address (<code>LIBRARY_PUBLIC_BASE_URL</code>).
        </p>

        <p
          v-else-if="grantsState === 'loaded' && grants.length === 0"
          class="mt-4 text-sm text-ink-secondary"
          data-testid="connected-apps-empty"
        >
          No apps are connected. To connect one, add the Library as a connector in the app; it
          sends you here to approve it.
        </p>

        <ul
          v-else-if="grantsState === 'loaded'"
          id="settings-connected-apps-list"
          class="mt-4 divide-y divide-line"
          data-testid="connected-apps-list"
        >
          <li
            v-for="grant in grants"
            :id="`settings-connected-app-${grant.id}`"
            :key="grant.id"
            class="py-4 first:pt-0 last:pb-0"
            :data-testid="`connected-app-${grant.id}`"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0">
                <p class="text-sm font-semibold text-ink break-words">
                  {{ grantName(grant) }}
                </p>
                <dl class="mt-2 grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
                  <div>
                    <dt :class="triageLabelClass">Connected</dt>
                    <dd :class="triageValueClass">{{ formatDateTime(grant.created_at) }}</dd>
                  </div>
                  <div>
                    <dt :class="triageLabelClass">Last used</dt>
                    <dd :class="triageValueClass">
                      {{ grant.last_used_at ? formatDateTime(grant.last_used_at) : 'Not used yet' }}
                    </dd>
                  </div>
                </dl>
              </div>
              <AppButton
                v-if="confirmingGrant !== grant.id"
                type="button"
                variant="secondary"
                size="sm"
                :data-testid="`connected-app-revoke-${grant.id}`"
                @click="askRevoke(grant.id)"
              >
                Disconnect
              </AppButton>
            </div>

            <div
              v-if="confirmingGrant === grant.id"
              class="mt-3 rounded-md bg-attention-tint px-4 py-3"
              role="group"
              :aria-label="`Disconnect ${grantName(grant)}`"
              :data-testid="`connected-app-confirm-${grant.id}`"
            >
              <p class="text-sm text-ink">
                Disconnect {{ grantName(grant) }}? It stops working at once and has to be approved
                again to reconnect.
              </p>
              <div class="mt-3 flex flex-wrap gap-3">
                <AppButton
                  type="button"
                  variant="primary"
                  size="sm"
                  :busy="revokingGrant === grant.id"
                  busy-label="Disconnecting…"
                  :data-testid="`connected-app-confirm-revoke-${grant.id}`"
                  @click="confirmRevoke(grant)"
                >
                  Disconnect {{ grantName(grant) }}
                </AppButton>
                <AppButton
                  type="button"
                  variant="secondary"
                  size="sm"
                  :disabled="revokingGrant === grant.id"
                  :data-testid="`connected-app-cancel-${grant.id}`"
                  @click="confirmingGrant = null"
                >
                  Cancel
                </AppButton>
              </div>
            </div>
          </li>
        </ul>
      </div>
    </section>

  </div>
</template>
