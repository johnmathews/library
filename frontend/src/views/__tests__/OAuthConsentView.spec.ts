import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import OAuthConsentView from '../OAuthConsentView.vue'
import { useAuthStore } from '@/stores/auth'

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

const REQUEST = {
  client_id: 'client-1',
  client_name: 'Claude',
  redirect_uri: 'https://claude.ai/api/mcp/auth_callback',
  redirect_host: 'claude.ai',
  scopes: ['library'],
  expires_at: '2026-11-04T19:10:00Z',
  expired: false,
  households: [{ id: 1, name: 'Home' }],
}

const NOT_FOUND_DETAIL =
  'unknown or already answered authorization request, or one started in another browser; ' +
  'start connecting again from the app that sent you here'

const APPROVED = 'https://claude.ai/api/mcp/auth_callback?code=abc&state=s&iss=x'
const DENIED = 'https://claude.ai/api/mcp/auth_callback?error=access_denied&state=s&iss=x'

describe('OAuthConsentView', () => {
  const fetchMock = vi.fn()
  let assign: ReturnType<typeof vi.fn>
  let router: Router
  let pinia: Pinia
  let wrapper: VueWrapper | undefined

  /** Route each call by method + path; unknown calls fail loudly. */
  function stubApi(handlers: Record<string, () => Promise<Response> | Response>): void {
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      const key = `${init?.method ?? 'GET'} ${String(input)}`
      const handler = handlers[key]
      if (!handler) return Promise.reject(new Error(`unexpected fetch: ${key}`))
      return Promise.resolve(handler())
    })
  }

  function calls(key: string): number {
    return fetchMock.mock.calls.filter(
      ([input, init]) => `${(init as RequestInit | undefined)?.method ?? 'GET'} ${String(input)}` === key,
    ).length
  }

  async function mountAt(path = '/oauth/consent?request=req-1'): Promise<VueWrapper> {
    await router.push(path)
    wrapper = mount(OAuthConsentView, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  const approveBtn = (w: VueWrapper) => w.find('[data-testid="consent-approve"]')
  const denyBtn = (w: VueWrapper) => w.find('[data-testid="consent-deny"]')

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    assign = vi.fn()
    vi.spyOn(window, 'location', 'get').mockReturnValue({ ...window.location, assign } as Location)
    document.cookie = 'library_csrftoken=csrf-1'
    pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 7,
      username: 'anna',
      display_name: 'Anna de Vries',
      is_admin: false,
      preferences: { dashboard_fields: [] },
    }
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'documents', component: Stub },
        { path: '/login', name: 'login', component: Stub, meta: { public: true } },
        { path: '/oauth/consent', name: 'oauth-consent', component: Stub },
      ],
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    document.cookie = 'library_csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
  })

  it('shows the app, where the answer goes, who connects, and what it may do', async () => {
    stubApi({ 'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST) })
    const w = await mountAt()

    expect(w.find('h1').text()).toBe('Connect Claude to the Library?')
    expect(w.find('[data-testid="consent-redirect-host"]').text()).toBe('claude.ai')
    const account = w.find('[data-testid="consent-account"]').text()
    expect(account).toContain('Anna de Vries')
    expect(account).toContain('anna')
    const access = w.find('[data-testid="consent-access"]').text()
    expect(access).toMatch(/search and read/i)
    expect(access).toMatch(/add new documents/i)
    expect(access).toMatch(/change document details and add comments/i)
    expect(access).toMatch(/everything it adds or changes is recorded as anna de vries/i)
    expect(approveBtn(w).attributes('aria-disabled')).toBeUndefined()
    expect(denyBtn(w).attributes('aria-disabled')).toBeUndefined()
  })

  it('names the app by its redirect host when it registered no name', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse({ ...REQUEST, client_name: null }),
    })
    const w = await mountAt()
    expect(w.find('h1').text()).toBe('Connect claude.ai to the Library?')
  })

  it('approve calls the API with the CSRF header and sends the browser to redirect_to', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST),
      'POST /api/oauth/requests/req-1/approve': () => jsonResponse({ redirect_to: APPROVED }),
    })
    const w = await mountAt()

    await approveBtn(w).trigger('click')
    await flushPromises()

    const [, init] = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/approve'))!
    expect((init.headers as Headers).get('X-CSRF-Token')).toBe('csrf-1')
    expect(assign).toHaveBeenCalledExactlyOnceWith(APPROVED)
    // The page is navigating away: the buttons stay off rather than invite a second answer.
    expect(approveBtn(w).attributes('aria-busy')).toBe('true')
    expect(denyBtn(w).attributes('aria-disabled')).toBe('true')
  })

  it('deny calls the API and sends the browser to the access_denied redirect', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST),
      'POST /api/oauth/requests/req-1/deny': () => jsonResponse({ redirect_to: DENIED }),
    })
    const w = await mountAt()

    await denyBtn(w).trigger('click')
    await flushPromises()

    expect(calls('POST /api/oauth/requests/req-1/deny')).toBe(1)
    expect(calls('POST /api/oauth/requests/req-1/approve')).toBe(0)
    expect(assign).toHaveBeenCalledExactlyOnceWith(DENIED)
  })

  it('disables both buttons while an answer is in flight and ignores a second click', async () => {
    let release!: (response: Response) => void
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST),
      'POST /api/oauth/requests/req-1/approve': () =>
        new Promise<Response>((resolve) => {
          release = resolve
        }),
    })
    const w = await mountAt()

    await approveBtn(w).trigger('click')
    await approveBtn(w).trigger('click')
    await denyBtn(w).trigger('click')

    expect(approveBtn(w).attributes('aria-busy')).toBe('true')
    expect(denyBtn(w).attributes('aria-disabled')).toBe('true')
    expect(calls('POST /api/oauth/requests/req-1/approve')).toBe(1)
    expect(calls('POST /api/oauth/requests/req-1/deny')).toBe(0)

    release(jsonResponse({ redirect_to: APPROVED }))
    await flushPromises()
    expect(assign).toHaveBeenCalledExactlyOnceWith(APPROVED)
  })

  it('a 404 (unknown, answered, or another browser) says to start again from the app', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse({ detail: NOT_FOUND_DETAIL }, 404),
    })
    const w = await mountAt()

    const state = w.find('[data-testid="consent-not-found"]')
    expect(state.exists()).toBe(true)
    expect(state.text()).toMatch(/start connecting again from the app/i)
    expect(state.text()).toContain('another browser')
    expect(approveBtn(w).exists()).toBe(false)
    expect(denyBtn(w).exists()).toBe(false)
  })

  it('a link without a request id shows the start-again state without calling the API', async () => {
    stubApi({})
    const w = await mountAt('/oauth/consent')
    expect(w.find('[data-testid="consent-not-found"]').exists()).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('an expired request explains itself and offers only to tell the app (deny)', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse({ ...REQUEST, expired: true }),
      'POST /api/oauth/requests/req-1/deny': () => jsonResponse({ redirect_to: DENIED }),
    })
    const w = await mountAt()

    const state = w.find('[data-testid="consent-expired"]')
    expect(state.exists()).toBe(true)
    expect(state.text()).toMatch(/expired/i)
    expect(approveBtn(w).exists()).toBe(false)

    await w.find('[data-testid="consent-expired-return"]').trigger('click')
    await flushPromises()
    expect(calls('POST /api/oauth/requests/req-1/deny')).toBe(1)
    expect(assign).toHaveBeenCalledExactlyOnceWith(DENIED)
  })

  it('a 410 on approve switches to the expired state', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST),
      'POST /api/oauth/requests/req-1/approve': () =>
        jsonResponse({ detail: 'this authorization request expired' }, 410),
    })
    const w = await mountAt()

    await approveBtn(w).trigger('click')
    await flushPromises()

    expect(w.find('[data-testid="consent-expired"]').exists()).toBe(true)
    expect(assign).not.toHaveBeenCalled()
  })

  it('a 404 on approve switches to the start-again state', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST),
      'POST /api/oauth/requests/req-1/approve': () =>
        jsonResponse({ detail: NOT_FOUND_DETAIL }, 404),
    })
    const w = await mountAt()

    await approveBtn(w).trigger('click')
    await flushPromises()

    expect(w.find('[data-testid="consent-not-found"]').exists()).toBe(true)
    expect(assign).not.toHaveBeenCalled()
  })

  it('any other failure on approve shows an error and lets the user try again', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST),
      'POST /api/oauth/requests/req-1/approve': () => jsonResponse({ detail: 'boom' }, 500),
    })
    const w = await mountAt()

    await approveBtn(w).trigger('click')
    await flushPromises()

    expect(w.find('[data-testid="consent-submit-error"]').exists()).toBe(true)
    expect(assign).not.toHaveBeenCalled()
    expect(approveBtn(w).attributes('aria-disabled')).toBeUndefined()
    expect(denyBtn(w).attributes('aria-disabled')).toBeUndefined()
  })

  it('a failed load shows an error state with a retry', async () => {
    let fail = true
    stubApi({
      'GET /api/oauth/requests/req-1': () =>
        fail ? jsonResponse({ detail: 'boom' }, 500) : jsonResponse(REQUEST),
    })
    const w = await mountAt()

    expect(w.find('[data-testid="consent-load-error"]').exists()).toBe(true)
    expect(approveBtn(w).exists()).toBe(false)

    fail = false
    await w.find('[data-testid="consent-retry"]').trigger('click')
    await flushPromises()
    expect(approveBtn(w).exists()).toBe(true)
  })

  describe('households', () => {
    const SEVERAL = {
      ...REQUEST,
      households: [
        { id: 1, name: 'Home' },
        { id: 2, name: 'Parents' },
      ],
    }
    const approveBody = (): unknown => {
      const [, init] = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/approve'))!
      return init.body === undefined ? undefined : JSON.parse(init.body as string)
    }

    it('names the only household, reads only it, and approves without a choice', async () => {
      stubApi({
        'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST),
        'POST /api/oauth/requests/req-1/approve': () => jsonResponse({ redirect_to: APPROVED }),
      })
      const w = await mountAt()

      expect(w.find('[data-testid="consent-household"]').text()).toBe('Home')
      expect(w.find('[data-testid="consent-household-choice"]').exists()).toBe(false)
      expect(w.find('[data-testid="consent-access"]').text()).toMatch(/every document in Home/)

      await approveBtn(w).trigger('click')
      await flushPromises()
      expect(approveBody()).toBeUndefined()
      expect(assign).toHaveBeenCalledExactlyOnceWith(APPROVED)
    })

    it('with several, nothing is preselected and Approve asks for a choice first', async () => {
      stubApi({ 'GET /api/oauth/requests/req-1': () => jsonResponse(SEVERAL) })
      const w = await mountAt()

      const radios = w.findAll<HTMLInputElement>('[data-testid="consent-household-choice"] input[type="radio"]')
      expect(radios.map((radio) => radio.element.checked)).toEqual([false, false])
      expect(w.find('[data-testid="consent-household-choice"]').text()).toContain('Parents')

      await approveBtn(w).trigger('click')
      await flushPromises()

      expect(calls('POST /api/oauth/requests/req-1/approve')).toBe(0)
      expect(w.find('[data-testid="consent-household-choice"]').text()).toContain(
        'Choose the household to connect it to.',
      )
      expect(assign).not.toHaveBeenCalled()
    })

    it('with several, lists them as the user menu does: by name, each with its role', async () => {
      stubApi({
        'GET /api/oauth/requests/req-1': () =>
          jsonResponse({ ...SEVERAL, households: [{ id: 1, name: 'Home' }, { id: 2, name: 'Garden club' }] }),
        'GET /api/households': () =>
          jsonResponse([
            { id: 2, name: 'Garden club', role: 'admin', active: false },
            { id: 1, name: 'Home', role: 'owner', active: true },
          ]),
      })
      const w = await mountAt()

      const labels = w.findAll('[data-testid="consent-household-choice"] label')
      expect(labels.map((label) => label.text())).toEqual(['Garden club', 'Home'])
      const choice = w.get('[data-testid="consent-household-choice"]').text()
      expect(choice).toMatch(/Garden club\s*Admin\s*Home\s*Owner/)
    })

    it('with several and no roles to be had, still lists them by name', async () => {
      stubApi({
        'GET /api/oauth/requests/req-1': () =>
          jsonResponse({ ...SEVERAL, households: [{ id: 1, name: 'Home' }, { id: 2, name: 'Garden club' }] }),
        'GET /api/households': () => jsonResponse({ detail: 'boom' }, 500),
      })
      const w = await mountAt()

      const labels = w.findAll('[data-testid="consent-household-choice"] label')
      expect(labels.map((label) => label.text())).toEqual(['Garden club', 'Home'])
    })

    it('with several, approving sends the household chosen', async () => {
      stubApi({
        'GET /api/oauth/requests/req-1': () => jsonResponse(SEVERAL),
        'POST /api/oauth/requests/req-1/approve': () => jsonResponse({ redirect_to: APPROVED }),
      })
      const w = await mountAt()

      await w.findAll('[data-testid="consent-household-choice"] input[type="radio"]')[1]!.setValue(true)
      await approveBtn(w).trigger('click')
      await flushPromises()

      expect(approveBody()).toEqual({ household_id: 2 })
      expect(assign).toHaveBeenCalledExactlyOnceWith(APPROVED)
    })

    it('shows why the API refused the household and keeps the request answerable', async () => {
      const refusal =
        "You can't connect this app to that household: your account is not a member of it. " +
        'Choose one of your own households and approve again.'
      stubApi({
        'GET /api/oauth/requests/req-1': () => jsonResponse(SEVERAL),
        'POST /api/oauth/requests/req-1/approve': () => jsonResponse({ detail: refusal }, 403),
      })
      const w = await mountAt()

      await w.findAll('[data-testid="consent-household-choice"] input[type="radio"]')[0]!.setValue(true)
      await approveBtn(w).trigger('click')
      await flushPromises()

      expect(w.find('[data-testid="consent-submit-error"]').text()).toContain(refusal)
      expect(approveBtn(w).attributes('aria-disabled')).toBeUndefined()
      expect(assign).not.toHaveBeenCalled()
    })

    it('with no household, says why and offers only Deny', async () => {
      stubApi({
        'GET /api/oauth/requests/req-1': () => jsonResponse({ ...REQUEST, households: [] }),
      })
      const w = await mountAt()

      expect(w.find('[data-testid="consent-no-household"]').text()).toMatch(
        /not a member of any household/,
      )
      expect(approveBtn(w).exists()).toBe(false)
      expect(denyBtn(w).exists()).toBe(true)
      expect(w.find('[data-testid="consent-access"]').exists()).toBe(false)
    })
  })

  it('"Not you?" signs out and loads the sign-in page fresh, with the consent URL as the redirect', async () => {
    stubApi({
      'GET /api/oauth/requests/req-1': () => jsonResponse(REQUEST),
      'POST /api/auth/logout': () => new Response(null, { status: 204 }),
    })
    const w = await mountAt()

    await w.find('[data-testid="consent-switch-account"]').trigger('click')
    await flushPromises()

    expect(calls('POST /api/auth/logout')).toBe(1)
    expect(hardNavigateMock).toHaveBeenCalledTimes(1)
    const landing = router.resolve(hardNavigateMock.mock.calls[0]![0] as string)
    expect(landing.name).toBe('login')
    expect(landing.query.redirect).toBe('/oauth/consent?request=req-1')
  })
})
