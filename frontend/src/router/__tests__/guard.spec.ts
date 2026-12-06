import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { authGuard, routes } from '../index'

const hardNavigateMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: hardNavigateMock,
}))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const Stub = { template: '<div />' }

function makeRouter(): Router {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'documents', component: Stub },
      { path: '/login', name: 'login', component: Stub, meta: { public: true } },
      { path: '/admin', name: 'admin', component: Stub, meta: { operatorOnly: true } },
      { path: '/upload', name: 'upload', component: Stub, meta: { writerOnly: true } },
      // The real route's meta, so the delete-page cases test what ships.
      {
        path: '/documents/:id/delete',
        name: 'document-delete',
        component: Stub,
        meta: routes.find((r) => r.name === 'document-delete')?.meta,
      },
    ],
  })
  router.beforeEach(authGuard)
  return router
}

describe('authGuard', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
  })

  it('redirects unauthenticated users to /login preserving the target', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'not authenticated' }, 401))
    const router = makeRouter()

    await router.push('/?page=2')

    expect(router.currentRoute.value.name).toBe('login')
    expect(router.currentRoute.value.query.redirect).toBe('/?page=2')
  })

  it('lets authenticated users through', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 1, username: 'anna', display_name: 'Anna', preferences: { dashboard_fields: [] } }))
    const router = makeRouter()

    await router.push('/')

    expect(router.currentRoute.value.name).toBe('documents')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('sends signed-in users away from the login page', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 1, username: 'anna', display_name: 'Anna', preferences: { dashboard_fields: [] } }))
    const router = makeRouter()

    await router.push('/login')

    expect(router.currentRoute.value.name).toBe('documents')
  })

  it('allows unauthenticated access to the login page', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'not authenticated' }, 401))
    const router = makeRouter()

    await router.push('/login')

    expect(router.currentRoute.value.name).toBe('login')
  })

  function me(operator: boolean, role: string | null): Response {
    return jsonResponse({
      id: 1,
      username: 'anna',
      display_name: 'Anna',
      is_operator: operator,
      is_admin: operator,
      active_household: role === null ? null : { id: 1, name: 'Home', role },
      preferences: { dashboard_fields: [] },
    })
  }

  it('redirects a member who is not the operator away from an admin-only route', async () => {
    fetchMock.mockResolvedValue(me(false, 'member'))
    const router = makeRouter()

    await router.push('/admin')

    expect(router.currentRoute.value.name).toBe('documents')
  })

  it('sends a household admin who is not the operator away from Admin: it runs the server, not a household', async () => {
    fetchMock.mockResolvedValue(me(false, 'owner'))
    const router = makeRouter()

    await router.push('/admin')

    expect(router.currentRoute.value.name).toBe('documents')
  })

  it('sends a viewer away from a page that only writes (Upload, New note)', async () => {
    fetchMock.mockResolvedValue(me(false, 'viewer'))
    const router = makeRouter()

    await router.push('/upload')

    expect(router.currentRoute.value.name).toBe('documents')
  })

  it('lets a member reach a page that only writes', async () => {
    fetchMock.mockResolvedValue(me(false, 'member'))
    const router = makeRouter()

    await router.push('/upload')

    expect(router.currentRoute.value.name).toBe('upload')
  })

  it('marks Delete, Upload and New note as pages that only write', () => {
    const writerOnly = routes.filter((r) => r.meta?.writerOnly).map((r) => r.name)
    expect(writerOnly).toEqual(['document-delete', 'upload', 'note-new'])
  })

  it('sends a viewer away from a document\'s delete page (#267)', async () => {
    fetchMock.mockResolvedValue(me(false, 'viewer'))
    const router = makeRouter()

    await router.push('/documents/12/delete')

    expect(router.currentRoute.value.name).toBe('documents')
  })

  it('lets a member reach a document\'s delete page', async () => {
    fetchMock.mockResolvedValue(me(false, 'member'))
    const router = makeRouter()

    await router.push('/documents/12/delete')

    expect(router.currentRoute.value.name).toBe('document-delete')
  })

  it('lets the operator reach an admin-only route', async () => {
    fetchMock.mockResolvedValue(me(true, null))
    const router = makeRouter()

    await router.push('/admin')

    expect(router.currentRoute.value.name).toBe('admin')
  })

  describe('pages a demo account may not use', () => {
    function makeAppRouter(): Router {
      // The app's real route table, so these pin the routes' own meta.
      const router = createRouter({ history: createMemoryHistory(), routes })
      router.beforeEach(authGuard)
      return router
    }

    function demo(isDemo: boolean): Response {
      return jsonResponse({
        id: 9,
        username: isDemo ? 'demo-abc' : 'vic',
        display_name: isDemo ? 'Demo visitor' : 'Vic',
        is_admin: false,
        is_demo: isDemo,
        active_household: { id: 42, name: 'Demo library', role: 'viewer' },
        preferences: { dashboard_fields: [] },
      })
    }

    it('marks creating a household, joining one and approving an app as not for a demo account', () => {
      const notForDemo = routes.filter((r) => r.meta?.notForDemo).map((r) => r.name)
      expect(notForDemo).toEqual(['oauth-consent', 'new-household', 'invite'])
    })

    it.each([
      ['/households/new'],
      ['/invite#token=tok-1'],
      ['/oauth/consent?request=req_1'],
    ])('sends a demo account away from %s to the dashboard', async (path) => {
      fetchMock.mockResolvedValue(demo(true))
      const router = makeAppRouter()

      await router.push(path)

      expect(router.currentRoute.value.name).toBe('documents')
    })

    it.each([
      ['/invite#token=tok-1', 'invite'],
      ['/oauth/consent?request=req_1', 'oauth-consent'],
    ])('lets a viewer who is not a demo account open %s', async (path, name) => {
      fetchMock.mockResolvedValue(demo(false))
      const router = makeAppRouter()

      await router.push(path)

      expect(router.currentRoute.value.name).toBe(name)
    })
  })

  describe('the OAuth consent route', () => {
    function makeAppRouter(): Router {
      // The app's real route table, so this pins the consent route's own meta.
      const router = createRouter({ history: createMemoryHistory(), routes })
      router.beforeEach(authGuard)
      return router
    }

    it('requires login and keeps the request id through the login redirect', async () => {
      fetchMock.mockResolvedValue(jsonResponse({ detail: 'not authenticated' }, 401))
      const router = makeAppRouter()

      await router.push('/oauth/consent?request=req_Ab-9')

      expect(router.currentRoute.value.name).toBe('login')
      const redirect = router.currentRoute.value.query.redirect
      expect(redirect).toBe('/oauth/consent?request=req_Ab-9')
      // LoginView pushes the redirect string after signing in; it must land
      // back on the consent page with the same request id.
      const back = router.resolve(redirect as string)
      expect(back.name).toBe('oauth-consent')
      expect(back.query.request).toBe('req_Ab-9')
    })

    it('lets a signed-in user through with the query intact', async () => {
      fetchMock.mockResolvedValue(
        jsonResponse({ id: 1, username: 'anna', display_name: 'Anna', is_admin: false, preferences: { dashboard_fields: [] } }),
      )
      const router = makeAppRouter()

      await router.push('/oauth/consent?request=req_Ab-9')

      expect(router.currentRoute.value.name).toBe('oauth-consent')
      expect(router.currentRoute.value.query.request).toBe('req_Ab-9')
    })
  })

  describe('households', () => {
    function makeAppRouter(): Router {
      const router = createRouter({ history: createMemoryHistory(), routes })
      router.beforeEach(authGuard)
      return router
    }

    function meIn(active: { id: number; name: string; role: string } | null): Response {
      return jsonResponse({
        id: 1,
        username: 'anna',
        display_name: 'Anna',
        is_operator: false,
        is_admin: false,
        active_household: active,
        preferences: { dashboard_fields: [] },
      })
    }

    /** Answer each request by "METHOD path"; anything else is a test failure. */
    function answer(table: Record<string, () => Response>): void {
      fetchMock.mockImplementation((url: string, init?: RequestInit) => {
        const key = `${init?.method ?? 'GET'} ${url}`
        const make = table[key]
        if (!make) throw new Error(`unexpected request ${key}`)
        return Promise.resolve(make())
      })
    }

    const HOME = { id: 1, name: 'Home', role: 'owner' }

    it('a link with ?household= for another household switches, then loads the page fresh without it', async () => {
      answer({
        'GET /api/auth/me': () => meIn(HOME),
        'POST /api/auth/active-household': () => meIn({ id: 2, name: 'Cabin', role: 'member' }),
      })
      const router = makeAppRouter()

      await router.push('/documents/7?household=2&tab=notes')

      const switchCall = fetchMock.mock.calls.find(([url]) => url === '/api/auth/active-household')
      expect(switchCall?.[1]?.body).toBe(JSON.stringify({ household_id: 2 }))
      expect(hardNavigateMock).toHaveBeenCalledWith('/documents/7?tab=notes')
    })

    it('a ?household= link whose path names another host lands on the dashboard, never off the site', async () => {
      answer({
        'GET /api/auth/me': () => meIn(HOME),
        'POST /api/auth/active-household': () => meIn({ id: 2, name: 'Cabin', role: 'member' }),
      })
      const router = makeAppRouter()

      await router.push('//example.com/?household=2')

      expect(hardNavigateMock).toHaveBeenCalledWith('/')
    })

    it('a link with ?household= for the household already in use only drops the parameter', async () => {
      answer({ 'GET /api/auth/me': () => meIn(HOME) })
      const router = makeAppRouter()

      await router.push('/deleted?household=1')

      expect(router.currentRoute.value.fullPath).toBe('/deleted')
      expect(hardNavigateMock).not.toHaveBeenCalled()
    })

    it('a link for a household the user is not in drops the parameter and stays in the current one', async () => {
      answer({
        'GET /api/auth/me': () => meIn(HOME),
        'POST /api/auth/active-household': () =>
          jsonResponse({ detail: 'You are not a member of that household.' }, 403),
      })
      const router = makeAppRouter()

      await router.push('/?household=9')

      expect(router.currentRoute.value.fullPath).toBe('/')
      expect(hardNavigateMock).not.toHaveBeenCalled()
    })

    it('a malformed ?household= is dropped without asking the server', async () => {
      answer({ 'GET /api/auth/me': () => meIn(HOME) })
      const router = makeAppRouter()

      await router.push('/?household=abc')

      expect(router.currentRoute.value.fullPath).toBe('/')
      expect(fetchMock).toHaveBeenCalledTimes(1)
    })

    it('keeps ?household= through the sign-in redirect', async () => {
      fetchMock.mockResolvedValue(jsonResponse({ detail: 'not authenticated' }, 401))
      const router = makeAppRouter()

      await router.push('/documents/7?household=2')

      expect(router.currentRoute.value.name).toBe('login')
      expect(router.currentRoute.value.query.redirect).toBe('/documents/7?household=2')
    })

    it('sends a user in several households who has not chosen one to the choose page', async () => {
      answer({
        'GET /api/auth/me': () => meIn(null),
        'GET /api/households': () =>
          jsonResponse([
            { id: 2, name: 'Cabin', role: 'member', active: false },
            { id: 1, name: 'Home', role: 'owner', active: false },
          ]),
      })
      const router = makeAppRouter()

      await router.push('/documents/7')

      expect(router.currentRoute.value.name).toBe('choose-household')
      expect(router.currentRoute.value.query.redirect).toBe('/documents/7')
    })

    it('asks for the household list once per page load, not on every navigation', async () => {
      answer({
        'GET /api/auth/me': () => meIn(null),
        'GET /api/households': () => jsonResponse([]),
      })
      const router = makeAppRouter()

      await router.push('/')
      await router.push('/deleted')

      const lists = fetchMock.mock.calls.filter(([url]) => url === '/api/households')
      expect(lists).toHaveLength(1)
    })

    it('sends a user in no household to create one', async () => {
      answer({
        'GET /api/auth/me': () => meIn(null),
        'GET /api/households': () => jsonResponse([]),
      })
      const router = makeAppRouter()

      await router.push('/')

      expect(router.currentRoute.value.name).toBe('new-household')
    })

    it('sends someone who already works in a household away from the create page', async () => {
      answer({ 'GET /api/auth/me': () => meIn(HOME) })
      const router = makeAppRouter()

      await router.push('/households/new')

      expect(router.currentRoute.value.name).toBe('documents')
    })

    it('lets a user in no household open an invite link: it is how they join one', async () => {
      answer({ 'GET /api/auth/me': () => meIn(null) })
      const router = makeAppRouter()

      await router.push('/invite#token=tok-1')

      expect(router.currentRoute.value.name).toBe('invite')
      expect(router.currentRoute.value.hash).toBe('#token=tok-1')
    })

    it('keeps an invite link\'s token out of the sign-in URL, in this tab\'s storage', async () => {
      fetchMock.mockResolvedValue(jsonResponse({ detail: 'not authenticated' }, 401))
      const router = makeAppRouter()

      await router.push('/invite#token=tok-1')

      expect(router.currentRoute.value.name).toBe('login')
      expect(router.currentRoute.value.query.redirect).toBe('/invite')
      // Nowhere in the URL a server, a proxy or a Referer header would see.
      expect(router.currentRoute.value.fullPath).not.toContain('tok-1')
      expect(sessionStorage.getItem('library:invite-token')).toBe('tok-1')
    })

    describe('the account pages', () => {
      it.each([
        ['/signup', 'signup'],
        ['/verify-email#token=tok-1', 'verify-email'],
        ['/forgot-password', 'forgot-password'],
        ['/reset-password#token=tok-1', 'reset-password'],
        ['/terms', 'terms'],
        ['/privacy', 'privacy'],
      ])('opens %s signed out, its token left in the fragment', async (path, name) => {
        fetchMock.mockResolvedValue(jsonResponse({ detail: 'not authenticated' }, 401))
        const router = makeAppRouter()

        await router.push(path)

        expect(router.currentRoute.value.name).toBe(name)
        expect(router.currentRoute.value.query).toEqual({})
        if (path.includes('#')) expect(router.currentRoute.value.hash).toBe('#token=tok-1')
      })

      it.each(['/signup', '/forgot-password'])('sends a signed-in person away from %s', async (path) => {
        answer({ 'GET /api/auth/me': () => meIn(HOME) })
        const router = makeAppRouter()

        await router.push(path)

        expect(router.currentRoute.value.name).toBe('documents')
      })

      it.each([
        ['/verify-email#token=tok-1', 'verify-email'],
        ['/reset-password#token=tok-1', 'reset-password'],
        ['/terms', 'terms'],
      ])('opens %s signed in too, wherever the mail was opened', async (path, name) => {
        answer({ 'GET /api/auth/me': () => meIn(HOME) })
        const router = makeAppRouter()

        await router.push(path)

        expect(router.currentRoute.value.name).toBe(name)
      })
    })

    it('lets the operator in no household reach Admin', async () => {
      answer({
        'GET /api/auth/me': () =>
          jsonResponse({
            id: 1,
            username: 'root',
            display_name: 'Root',
            is_operator: true,
            is_admin: true,
            active_household: null,
            preferences: { dashboard_fields: [] },
          }),
        'GET /api/households': () => jsonResponse([]),
      })
      const router = makeAppRouter()

      await router.push('/admin')

      expect(router.currentRoute.value.name).toBe('admin')
    })

    it('opens the household page for any member', async () => {
      answer({ 'GET /api/auth/me': () => meIn({ id: 1, name: 'Home', role: 'viewer' }) })
      const router = makeAppRouter()

      await router.push('/household')

      expect(router.currentRoute.value.name).toBe('household')
    })

    it('does not send the consent page to the choose page: it asks for a household itself', async () => {
      answer({ 'GET /api/auth/me': () => meIn(null) })
      const router = makeAppRouter()

      await router.push('/oauth/consent?request=req_1')

      expect(router.currentRoute.value.name).toBe('oauth-consent')
    })

    it('sends someone who already works in a household away from the choose page', async () => {
      answer({ 'GET /api/auth/me': () => meIn(HOME) })
      const router = makeAppRouter()

      await router.push('/households/choose?redirect=/deleted')

      expect(router.currentRoute.value.fullPath).toBe('/deleted')
    })
  })
})
