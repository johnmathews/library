import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { ApiError, apiFetch, holdHouseholdChecks, setExpectedHousehold } from '@/api/client'
import { chooseActiveHousehold, listHouseholds, type Membership } from '@/api/households'
import { startDemo as postDemo } from '@/api/account'
import { hardNavigate, safeRedirect } from '@/utils/hardNavigate'
import { forgetInviteToken } from '@/utils/inviteToken'
import {
  DEFAULT_ASK_PROFILE,
  DEFAULT_BACKGROUND_TONE,
  DEFAULT_DOCK_POSITION,
  DEFAULT_HIDE_SUMMARY_MOBILE,
  DEFAULT_PHONE_COLUMNS,
  DEFAULT_TILE_PREVIEW,
  type BackgroundTone,
  type DashboardField,
  type DockPosition,
  type NotificationPreferences,
  type TilePreview,
  type UserPreferences,
} from '@/api/settings'

/** Empty notification preferences for users/payloads without the block. */
const DEFAULT_NOTIFICATION_PREFERENCES: NotificationPreferences = {
  enabled: false,
  pushover_app_token_set: false,
  pushover_user_key_set: false,
  pushover_device: null,
  events: [],
  include_image: false,
  email_forward_addresses: [],
}

/** A user's role in a household, lowest first. */
export type HouseholdRole = 'viewer' | 'member' | 'admin' | 'owner'

const ROLE_ORDER: HouseholdRole[] = ['viewer', 'member', 'admin', 'owner']

/** The household the user's requests work in, and their role there. */
export interface ActiveHousehold {
  id: number
  name: string
  role: HouseholdRole
}

export interface User {
  id: number
  username: string
  display_name: string
  /** Whether the user runs the instance (docs/admin.md §1.1.1). */
  is_operator?: boolean
  /** Deprecated: the same value as `is_operator`, kept for one release. */
  is_admin: boolean
  /** Null when there is no household to work in. */
  active_household?: ActiveHousehold | null
  /** The account's address, null without one (docs/api.md §1.9; optional for an older server). */
  email?: string | null
  /** Whether the address is confirmed; false without one. */
  email_verified?: boolean
  /** A throwaway account of the public demo (docs/api.md §1.9.10; optional for an older server). */
  is_demo?: boolean
  preferences: UserPreferences
}

/** Whether `role` is `minimum` or above (viewer < member < admin < owner). */
export function atLeast(role: HouseholdRole | null, minimum: HouseholdRole): boolean {
  return role !== null && ROLE_ORDER.indexOf(role) >= ROLE_ORDER.indexOf(minimum)
}

export const useAuthStore = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const isAuthenticated = computed(() => user.value !== null)

  // The two authorities, kept apart (docs/admin.md §1.1). All default to false
  // when the user is absent (login page). The server enforces both; these only
  // decide which controls to show.
  //
  // The operator runs the instance: users, system pages, LLM backends, FX
  // seeding. Read from `is_operator`, falling back to the deprecated
  // `is_admin` for a server that predates it.
  const isOperator = computed(() => user.value?.is_operator ?? user.value?.is_admin ?? false)
  // The user's role in the household their requests work in, or null.
  const householdRole = computed<HouseholdRole | null>(
    () => user.value?.active_household?.role ?? null,
  )
  // An admin or owner of that household: curates its shared vocabulary.
  const isHouseholdAdmin = computed(() => atLeast(householdRole.value, 'admin'))
  // A member or above: may change the household's documents (not a viewer).
  const canWrite = computed(() => atLeast(householdRole.value, 'member'))
  // A throwaway account of the public demo: always a viewer of the demo
  // household, with the account's own settings (password, notifications,
  // connected apps, households) refused by the server too.
  const isDemo = computed(() => user.value?.is_demo === true)

  const dashboardFields = computed<DashboardField[]>(
    () => user.value?.preferences?.dashboard_fields ?? [],
  )

  // The page-canvas tone, defaulting when the user is absent (e.g. login page)
  // or a payload predates the preference. Drives <html data-canvas> via App.vue.
  const backgroundTone = computed<BackgroundTone>(
    () => user.value?.preferences?.background_tone ?? DEFAULT_BACKGROUND_TONE,
  )

  // How dashboard tiles render the first-page thumbnail. Defaults when the
  // user is absent or a payload predates the preference.
  const tilePreview = computed<TilePreview>(
    () => user.value?.preferences?.tile_preview ?? DEFAULT_TILE_PREVIEW,
  )

  // The floating action dock's screen position, defaulting when the user is
  // absent or a payload predates the preference.
  const dockPosition = computed<DockPosition>(
    () => user.value?.preferences?.dock_position ?? DEFAULT_DOCK_POSITION,
  )

  // Dashboard columns on phones (< 641px). Server-synced; defaults when the
  // user is absent or a payload predates the preference.
  const phoneColumns = computed<number>(
    () => user.value?.preferences?.phone_columns ?? DEFAULT_PHONE_COLUMNS,
  )

  // Whether to hide each dashboard tile's description on phones (< 641px).
  // Server-synced; defaults (show it) when the user is absent or a payload
  // predates the preference.
  const askProfile = computed<string>(
    () => user.value?.preferences?.ask_profile ?? DEFAULT_ASK_PROFILE,
  )
  const hideSummaryMobile = computed<boolean>(
    () => user.value?.preferences?.hide_summary_mobile ?? DEFAULT_HIDE_SUMMARY_MOBILE,
  )

  // The Pushover/forwarding notification settings, defaulting to an empty,
  // disabled block when the user is absent or a payload predates the feature.
  const notificationSettings = computed<NotificationPreferences>(
    () => user.value?.preferences?.notifications ?? { ...DEFAULT_NOTIFICATION_PREFERENCES },
  )

  // Per-kind tile-border colour overrides (slug → '#rrggbb'). Empty when unset
  // or the user is absent; resolveKindColor falls back to the default palette.
  const kindColors = computed<Record<string, string>>(
    () => user.value?.preferences?.kind_colors ?? {},
  )

  function applyPreferences(preferences: UserPreferences): void {
    if (user.value) user.value.preferences = preferences
  }

  let mePromise: Promise<User | null> | null = null

  let membershipsPromise: Promise<Membership[]> | null = null

  /**
   * The user's households, asked for once per page load (the guard's check
   * for a person who has not chosen one). A failure answers `[]` and asks
   * again next time. The user menu asks afresh each time it opens.
   */
  function membershipsOnce(): Promise<Membership[]> {
    membershipsPromise ??= listHouseholds().catch(() => {
      membershipsPromise = null
      return []
    })
    return membershipsPromise
  }

  /** Hold the user, and tell the API client which household the page works in. */
  function setUser(next: User | null): void {
    user.value = next
    setExpectedHousehold(next?.active_household?.id ?? null)
  }

  /**
   * Resolve the current user, calling GET /api/auth/me at most once
   * (subsequent calls reuse the cached result until login/logout).
   */
  function ensureLoaded(): Promise<User | null> {
    mePromise ??= apiFetch<User>('/api/auth/me')
      .then((me) => {
        setUser(me)
        return me
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 401) {
          setUser(null)
          return null
        }
        mePromise = null // network or server error: retry next navigation
        throw error
      })
    return mePromise
  }

  async function login(username: string, password: string): Promise<User> {
    const me = await apiFetch<User>('/api/auth/login', {
      method: 'POST',
      body: { username, password },
    })
    setUser(me)
    mePromise = Promise.resolve(me)
    return me
  }

  /**
   * Start a public-demo session: the server makes a throwaway viewer and signs
   * this browser in as it. Held like a sign-in; the caller then loads a fresh
   * page (D13). Rejects with the server's error (429, 503, 404) and stays
   * signed out.
   */
  async function startDemo(): Promise<User> {
    const me = await postDemo()
    setUser(me)
    mePromise = Promise.resolve(me)
    return me
  }

  /**
   * Sign out, then load `to` as a fresh page (D13): the stores' closures still
   * hold this person's data, and only a page load drops it. `to` must be a
   * path on this site; anything else lands on `/` (`safeRedirect`).
   */
  async function logout(to = '/login'): Promise<void> {
    // An invite token kept through sign-in is this person's: the next person
    // to sign in in this tab must not join with it (utils/inviteToken).
    forgetInviteToken()
    await apiFetch<void>('/api/auth/logout', { method: 'POST' })
    setUser(null)
    mePromise = Promise.resolve(null)
    hardNavigate(safeRedirect(to))
  }

  /**
   * Work in another household, then load `to` as a fresh page (D13), so
   * nothing of the previous household stays in memory or on screen. Rejects
   * with the API's error (403: not a member) and stays on the page. `to` must
   * be a path on this site; anything else lands on `/`.
   */
  async function switchHousehold(householdId: number, to = '/'): Promise<void> {
    // Answers from the new household may arrive before this one does; they
    // must neither show nor start a reload of their own.
    // After a success the page is leaving, which holds every answer anyway.
    const release = holdHouseholdChecks()
    try {
      await chooseActiveHousehold(householdId)
      hardNavigate(safeRedirect(to))
    } finally {
      release()
    }
  }

  return {
    user,
    isAuthenticated,
    isOperator,
    householdRole,
    isHouseholdAdmin,
    canWrite,
    isDemo,
    dashboardFields,
    backgroundTone,
    tilePreview,
    dockPosition,
    phoneColumns,
    hideSummaryMobile,
    askProfile,
    notificationSettings,
    kindColors,
    applyPreferences,
    ensureLoaded,
    login,
    startDemo,
    logout,
    switchHousehold,
    membershipsOnce,
  }
})
