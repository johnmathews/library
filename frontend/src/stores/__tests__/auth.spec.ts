import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAuthStore, type HouseholdRole, type User } from '../auth'
import { apiFetch, setExpectedHousehold } from '@/api/client'

// hardNavigate is faked, but keeps the real module's "leaving" bookkeeping:
// once a page load starts, the page is on its way out.
const nav = vi.hoisted(() => ({ leaving: false, hardNavigate: vi.fn() }))
const hardNavigateMock = nav.hardNavigate
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: (url: string) => {
    nav.leaving = true
    nav.hardNavigate(url)
  },
  isLeaving: () => nav.leaving,
}))

const me: User = {
  id: 1,
  username: 'anna',
  display_name: 'Anna',
  is_admin: false,
  preferences: { dashboard_fields: [] },
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('useAuthStore', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    nav.leaving = false
    sessionStorage.clear()
    setExpectedHousehold(null)
    document.cookie = 'library_csrftoken=csrf-abc'
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    document.cookie = 'library_csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
  })

  it('login POSTs credentials with the CSRF header and stores the user', async () => {
    fetchMock.mockResolvedValue(jsonResponse(me))
    const auth = useAuthStore()

    const result = await auth.login('anna', 'hunter2')

    expect(result).toEqual(me)
    expect(auth.user).toEqual(me)
    expect(auth.isAuthenticated).toBe(true)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/auth/login')
    expect(init.method).toBe('POST')
    expect((init.headers as Headers).get('X-CSRF-Token')).toBe('csrf-abc')
    expect(init.body).toBe(JSON.stringify({ username: 'anna', password: 'hunter2' }))
  })

  it('login failure leaves the store unauthenticated', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'invalid credentials' }, 401))
    const auth = useAuthStore()

    await expect(auth.login('anna', 'wrong')).rejects.toMatchObject({ status: 401 })
    expect(auth.user).toBeNull()
  })

  it('ensureLoaded calls /api/auth/me once and caches the result', async () => {
    fetchMock.mockResolvedValue(jsonResponse(me))
    const auth = useAuthStore()

    const [first, second] = await Promise.all([auth.ensureLoaded(), auth.ensureLoaded()])
    await auth.ensureLoaded()

    expect(first).toEqual(me)
    expect(second).toEqual(me)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/auth/me')
  })

  it('ensureLoaded resolves null on 401 without throwing', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'not authenticated' }, 401))
    const auth = useAuthStore()

    await expect(auth.ensureLoaded()).resolves.toBeNull()
    expect(auth.isAuthenticated).toBe(false)
  })

  it('logout POSTs with CSRF and clears the user', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(me))
    const auth = useAuthStore()
    await auth.login('anna', 'hunter2')

    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    await auth.logout()

    expect(auth.user).toBeNull()
    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(url).toBe('/api/auth/logout')
    expect((init.headers as Headers).get('X-CSRF-Token')).toBe('csrf-abc')
    // and the cached "me" now resolves null without another request
    await expect(auth.ensureLoaded()).resolves.toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('logout forgets an invite token kept through sign-in, so the next person in this tab cannot use it', async () => {
    sessionStorage.setItem('library:invite-token', 'tok-of-the-last-person')
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))

    await useAuthStore().logout()

    expect(sessionStorage.getItem('library:invite-token')).toBeNull()
  })

  it('logout ends in a fresh page load of the sign-in page (D13)', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(me))
    const auth = useAuthStore()
    await auth.login('anna', 'hunter2')

    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    await auth.logout()

    expect(hardNavigateMock).toHaveBeenCalledWith('/login')
  })

  it('logout can land somewhere else, such as the sign-in page with a way back', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    const auth = useAuthStore()

    await auth.logout('/login?redirect=%2Foauth%2Fconsent')

    expect(hardNavigateMock).toHaveBeenCalledWith('/login?redirect=%2Foauth%2Fconsent')
  })

  it('a failed logout keeps the user and does not leave the page', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(me))
    const auth = useAuthStore()
    await auth.login('anna', 'hunter2')

    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500))
    await expect(auth.logout()).rejects.toMatchObject({ status: 500 })

    expect(auth.user).toEqual(me)
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })

  it('switchHousehold records the choice, then loads the dashboard fresh', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ ...me, active_household: { id: 2, name: 'Cabin', role: 'member' } }),
    )
    const auth = useAuthStore()

    await auth.switchHousehold(2)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/auth/active-household')
    expect(init.method).toBe('POST')
    expect(init.body).toBe(JSON.stringify({ household_id: 2 }))
    expect((init.headers as Headers).get('X-CSRF-Token')).toBe('csrf-abc')
    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('switchHousehold can land on a given page', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(me))
    const auth = useAuthStore()

    await auth.switchHousehold(2, '/documents/7')

    expect(hardNavigateMock).toHaveBeenCalledWith('/documents/7')
  })

  it('never sends a switch or a sign-out off the site', async () => {
    fetchMock.mockResolvedValue(jsonResponse(me))
    const auth = useAuthStore()

    await auth.switchHousehold(2, '//example.com/')
    nav.leaving = false // as on the freshly loaded page
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    await auth.logout('https://example.com/')

    expect(hardNavigateMock.mock.calls).toEqual([['/'], ['/']])
  })

  it('an answer from the new household that arrives mid-switch does not replace the switch\'s destination', async () => {
    setExpectedHousehold(1)
    let commit!: (response: Response) => void
    fetchMock
      .mockReturnValueOnce(new Promise<Response>((resolve) => (commit = resolve)))
      .mockResolvedValueOnce(
        new Response(JSON.stringify([]), {
          headers: { 'Content-Type': 'application/json', 'X-Library-Household': '2' },
        }),
      )
    const auth = useAuthStore()

    const switching = auth.switchHousehold(2, '/documents/7')
    // The sidebar refetches while the POST is in flight; the server already
    // works in household 2.
    void apiFetch('/api/saved-views')
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(hardNavigateMock).not.toHaveBeenCalled()
    commit(jsonResponse({ ...me, active_household: { id: 2, name: 'Cabin', role: 'member' } }))
    await switching
    await new Promise((resolve) => setTimeout(resolve, 0))

    expect(hardNavigateMock.mock.calls).toEqual([['/documents/7']])
  })

  it('a refused switch stays on the page and says why', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'You are not a member of that household.' }, 403))
    const auth = useAuthStore()

    await expect(auth.switchHousehold(9)).rejects.toMatchObject({ status: 403 })
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })

  it('remembers the household it loaded, so an answer from another household reloads the page', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ ...me, active_household: { id: 1, name: 'Home', role: 'owner' } }),
    )
    const auth = useAuthStore()
    await auth.ensureLoaded()

    const headers = new Headers({ 'Content-Type': 'application/json', 'X-Library-Household': '2' })
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 200, headers }))
    void apiFetch('/api/documents')
    await vi.waitFor(() => expect(hardNavigateMock).toHaveBeenCalledWith('/'))
  })

  it('exposes dashboardFields from the loaded user', async () => {
    const meWithFields: User = {
      id: 1,
      username: 'anna',
      display_name: 'Anna',
      is_admin: false,
      preferences: { dashboard_fields: ['kind', 'tags'] },
    }
    fetchMock.mockResolvedValue(jsonResponse(meWithFields))
    const store = useAuthStore()

    await store.ensureLoaded()

    expect(store.dashboardFields).toEqual(['kind', 'tags'])
  })

  it('grants nothing when no user is loaded', () => {
    const store = useAuthStore()
    expect(store.isOperator).toBe(false)
    expect(store.householdRole).toBeNull()
    expect(store.isHouseholdAdmin).toBe(false)
    expect(store.canWrite).toBe(false)
  })

  function withRole(role: HouseholdRole | null, operator = false): User {
    return {
      id: 2,
      username: 'root',
      display_name: 'Root',
      is_operator: operator,
      is_admin: operator,
      active_household: role === null ? null : { id: 1, name: 'Home', role },
      preferences: { dashboard_fields: [] },
    }
  }

  it.each([
    ['viewer', false, false],
    ['member', true, false],
    ['admin', true, true],
    ['owner', true, true],
  ] as const)(
    'a %s may write: %s, is a household admin: %s',
    async (role, canWrite, isHouseholdAdmin) => {
      fetchMock.mockResolvedValue(jsonResponse(withRole(role)))
      const store = useAuthStore()

      await store.ensureLoaded()

      expect(store.householdRole).toBe(role)
      expect(store.canWrite).toBe(canWrite)
      expect(store.isHouseholdAdmin).toBe(isHouseholdAdmin)
      expect(store.isOperator).toBe(false)
    },
  )

  it('knows a demo account from is_demo, and anyone else as not one', async () => {
    const store = useAuthStore()
    expect(store.isDemo).toBe(false)

    fetchMock.mockResolvedValue(jsonResponse({ ...withRole('viewer'), is_demo: true }))
    await store.ensureLoaded()
    expect(store.isDemo).toBe(true)
  })

  it('reads a server that predates is_demo as no demo account', async () => {
    fetchMock.mockResolvedValue(jsonResponse(withRole('viewer')))
    const store = useAuthStore()
    await store.ensureLoaded()
    expect(store.isDemo).toBe(false)
  })

  it('startDemo signs in as the new demo account and remembers its household', async () => {
    const demo: User = {
      ...withRole('viewer'),
      is_demo: true,
      active_household: { id: 42, name: 'Demo library', role: 'viewer' },
    }
    fetchMock.mockResolvedValue(jsonResponse(demo))
    const store = useAuthStore()

    await expect(store.startDemo()).resolves.toEqual(demo)

    expect(store.user).toEqual(demo)
    expect(store.isDemo).toBe(true)
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/auth/demo')
    expect(init.method).toBe('POST')
    // The cached /me answer is the demo account's: no second request.
    await expect(store.ensureLoaded()).resolves.toEqual(demo)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    // The page's household is the demo's: its own answers pass, another's reloads.
    const answer = (household: string) =>
      new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json', 'X-Library-Household': household } })
    fetchMock.mockResolvedValueOnce(answer('42'))
    await apiFetch('/api/documents')
    expect(hardNavigateMock).not.toHaveBeenCalled()
    fetchMock.mockResolvedValueOnce(answer('7'))
    void apiFetch('/api/documents')
    await vi.waitFor(() => expect(hardNavigateMock).toHaveBeenCalledWith('/'))
  })

  it('a refused startDemo leaves the store signed out', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'The demo is full. Try again tomorrow.' }, 503))
    const store = useAuthStore()
    await expect(store.startDemo()).rejects.toMatchObject({ status: 503 })
    expect(store.user).toBeNull()
  })

  it('the operator administers without a household role', async () => {
    fetchMock.mockResolvedValue(jsonResponse(withRole(null, true)))
    const store = useAuthStore()

    await store.ensureLoaded()

    expect(store.isOperator).toBe(true)
    expect(store.isHouseholdAdmin).toBe(false)
    expect(store.canWrite).toBe(false)
  })

  it('reads the operator from is_admin when is_operator is absent', async () => {
    const older: User = {
      id: 2,
      username: 'root',
      display_name: 'Root',
      is_admin: true,
      preferences: { dashboard_fields: [] },
    }
    fetchMock.mockResolvedValue(jsonResponse(older))
    const store = useAuthStore()

    await store.ensureLoaded()

    expect(store.isOperator).toBe(true)
  })

  it('applyPreferences updates the field set', async () => {
    fetchMock.mockResolvedValue(jsonResponse(me))
    const store = useAuthStore()
    await store.ensureLoaded()

    store.applyPreferences({ dashboard_fields: ['amount'] })

    expect(store.dashboardFields).toEqual(['amount'])
  })

  it('exposes dockPosition from preferences, defaulting to top-right', async () => {
    fetchMock.mockResolvedValue(jsonResponse(me))
    const store = useAuthStore()
    await store.ensureLoaded()

    expect(store.dockPosition).toBe('top-right')

    store.applyPreferences({ ...me.preferences, dock_position: 'bottom-left' })

    expect(store.dockPosition).toBe('bottom-left')
  })

  it('phoneColumns defaults to 2 when the preference is absent', () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'u',
      display_name: 'U',
      is_admin: false,
      preferences: { dashboard_fields: [] },
    }
    expect(auth.phoneColumns).toBe(2)
  })

  it('phoneColumns reflects the stored preference', () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'u',
      display_name: 'U',
      is_admin: false,
      preferences: { dashboard_fields: [], phone_columns: 3 },
    }
    expect(auth.phoneColumns).toBe(3)
  })

  it('hideSummaryMobile defaults to false when the preference is absent', () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'u',
      display_name: 'U',
      is_admin: false,
      preferences: { dashboard_fields: [] },
    }
    expect(auth.hideSummaryMobile).toBe(false)
  })

  it('hideSummaryMobile reflects the stored preference', () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'u',
      display_name: 'U',
      is_admin: false,
      preferences: { dashboard_fields: [], hide_summary_mobile: true },
    }
    expect(auth.hideSummaryMobile).toBe(true)
  })

  it('askProfile defaults to an empty string when the preference is absent', () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'u',
      display_name: 'U',
      is_admin: false,
      preferences: { dashboard_fields: [] },
    }
    expect(auth.askProfile).toBe('')
  })

  it('askProfile reflects the stored preference', () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'u',
      display_name: 'U',
      is_admin: false,
      preferences: { dashboard_fields: [], ask_profile: 'The Volvo is the family car.' },
    }
    expect(auth.askProfile).toBe('The Volvo is the family car.')
  })
})
