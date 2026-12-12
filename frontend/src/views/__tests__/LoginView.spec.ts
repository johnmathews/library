import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import LoginView from '../LoginView.vue'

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

const CONFIG = {
  terms_version: '2026-12-01',
  terms_url: '/api/legal/terms',
  privacy_url: '/api/legal/privacy',
  password_min_length: 15,
  password_max_length: 64,
}

describe('LoginView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let pinia: Pinia
  let wrapper: VueWrapper | undefined
  /** What the signup settings and the sign-in answer; signup is off unless a test turns it on. */
  let signup: Response
  let login: Response
  /** What the demo settings and the demo's start answer; the demo is off unless a test turns it on. */
  let demoConfig: Response
  let demoStart: Response
  const loginCalls = (): unknown[][] => fetchMock.mock.calls.filter(([url]) => url === '/api/auth/login')
  const demoStarts = (): unknown[][] =>
    fetchMock.mock.calls.filter(([url, init]) => url === '/api/auth/demo' && (init as RequestInit | undefined)?.method === 'POST')

  beforeEach(async () => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    signup = jsonResponse({ detail: 'Not Found' }, 404)
    login = jsonResponse({}, 500)
    demoConfig = jsonResponse({ detail: 'Not Found' }, 404)
    demoStart = jsonResponse({}, 500)
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === '/api/auth/signup/config') return signup.clone()
      if (url === '/api/auth/demo') return (init?.method === 'POST' ? demoStart : demoConfig).clone()
      return login.clone()
    })
    hardNavigateMock.mockReset()
    pinia = createPinia()
    setActivePinia(pinia)
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'documents', component: Stub },
        { path: '/signup', name: 'signup', component: Stub, meta: { public: true } },
        { path: '/forgot-password', name: 'forgot-password', component: Stub, meta: { public: true } },
        { path: '/login', name: 'login', component: Stub, meta: { public: true } },
      ],
    })
    await router.push('/login')
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  function mountView(): VueWrapper {
    wrapper = mount(LoginView, { global: { plugins: [pinia, router] }, attachTo: document.body })
    return wrapper
  }

  it('renders a sign-in form', () => {
    const w = mountView()
    expect(w.find('h1').text()).toBe('Sign in')
    expect(w.find('input#username').exists()).toBe(true)
    expect(w.find('input#password').attributes('type')).toBe('password')
    expect(w.find('button[type="submit"]').text()).toBe('Sign in')
    expect(w.find('[role="alert"]').exists()).toBe(false)
  })

  it('takes an email or a username in the field that keeps id="username"', () => {
    const w = mountView()
    expect(w.find('label[for="username"]').text()).toBe('Email or username')
  })

  async function submit(w: VueWrapper): Promise<void> {
    await w.find('#username').setValue('robin@example.com')
    await w.find('#password').setValue('a long passphrase')
    await w.find('form').trigger('submit')
    await flushPromises()
  }

  it('says how long to wait after too many tries, in the server\'s words', async () => {
    login = jsonResponse({ detail: 'Too many sign-in attempts. Wait 15 minutes, then try again.' }, 429)
    const w = mountView()
    await submit(w)
    const summary = w.get('[role="alert"]')
    expect(summary.text()).toContain('Too many tries')
    expect(summary.text()).toContain('Wait 15 minutes, then try again.')
  })

  it('passes on why an account that is not confirmed yet cannot sign in', async () => {
    login = jsonResponse({ detail: 'Confirm your email address first: open the link in the mail Library sent.' }, 403)
    const w = mountView()
    await submit(w)
    expect(w.get('[role="alert"]').text()).toContain('Confirm your email address first')
  })

  it('says the service did not answer, never "Sorry", when it fails', async () => {
    login = jsonResponse({ detail: 'Internal Server Error' }, 500)
    const w = mountView()
    await submit(w)
    const text = w.get('[role="alert"]').text()
    expect(text).toContain('The service did not answer. Try again.')
    expect(text).not.toContain('Sorry')
    expect(text).not.toContain('Internal Server Error')
  })

  it('links to a password reset', () => {
    const w = mountView()
    expect(w.get('[data-testid="login-forgot"]').attributes('href')).toBe('/forgot-password')
  })

  it('offers signup only while the server has it on', async () => {
    const off = mountView()
    await flushPromises()
    expect(off.find('[data-testid="login-signup"]').exists()).toBe(false)
    off.unmount()

    signup = jsonResponse(CONFIG)
    const on = mountView()
    await flushPromises()
    expect(on.get('[data-testid="login-signup"]').attributes('href')).toBe('/signup')
  })

  it('shows a focused error summary linking to fields when inputs are empty', async () => {
    const w = mountView()

    await w.find('form').trigger('submit')
    await flushPromises()

    const summary = w.find('[role="alert"]')
    expect(summary.exists()).toBe(true)
    expect(document.activeElement).toBe(summary.element)

    const links = summary.findAll('a')
    expect(links.map((l) => l.attributes('href'))).toEqual(['#username', '#password'])
    expect(w.find('#username-error').text()).toContain('Enter your email or username')
    expect(loginCalls()).toHaveLength(0)
  })

  it('shows the generic error summary after a 401 from the API', async () => {
    login = jsonResponse({ detail: 'invalid credentials' }, 401)
    const w = mountView()

    await w.find('#username').setValue('anna')
    await w.find('#password').setValue('wrong')
    await w.find('form').trigger('submit')
    await flushPromises()

    const summary = w.find('[role="alert"]')
    expect(summary.text()).toContain('Enter a correct email or username and password')
    expect(summary.find('a').attributes('href')).toBe('#username')
    expect(document.activeElement).toBe(summary.element)
  })

  it('redirects to the original target after a successful login', async () => {
    await router.push('/login?redirect=/?page=3')
    login = jsonResponse({ id: 1, username: 'anna', display_name: 'Anna', preferences: { dashboard_fields: [] } })
    const w = mountView()

    await w.find('#username').setValue('anna')
    await w.find('#password').setValue('hunter2')
    await w.find('form').trigger('submit')
    await flushPromises()

    // A fresh page load (D13): nothing a previous person left in memory survives.
    expect(hardNavigateMock).toHaveBeenCalledWith('/?page=3')
  })

  it('never follows a redirect off the site after signing in', async () => {
    await router.push('/login?redirect=https://example.com/')
    login = jsonResponse({ id: 1, username: 'anna', display_name: 'Anna', preferences: { dashboard_fields: [] } })
    const w = mountView()

    await w.find('#username').setValue('anna')
    await w.find('#password').setValue('hunter2')
    await w.find('form').trigger('submit')
    await flushPromises()

    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  describe('Try the demo', () => {
    const DEMO_USER = {
      id: 9,
      username: 'demo-abc',
      display_name: 'Demo visitor',
      is_admin: false,
      is_demo: true,
      active_household: { id: 42, name: 'Demo library', role: 'viewer' },
      preferences: { dashboard_fields: [] },
    }

    it('offers no demo while the server has it off (404)', async () => {
      const w = mountView()
      await flushPromises()
      expect(w.find('#try-demo').exists()).toBe(false)
      expect(w.text()).not.toContain('No account needed')
    })

    it('offers the demo under the form, with what it opens, while the server has it on', async () => {
      demoConfig = jsonResponse({ enabled: true })
      const w = mountView()
      await flushPromises()
      const button = w.get('#try-demo')
      expect(button.text()).toBe('Try the demo')
      expect(button.attributes('type')).toBe('button')
      expect(w.get('[data-testid="login-demo-or"]').text()).toBe('or')
      expect(w.get('[data-testid="login-demo-hint"]').text()).toBe('A library of made-up documents. No account needed.')
      // Below the sign-in form, not inside it: Enter in a field still signs in.
      expect(w.get('#login-form').find('#try-demo').exists()).toBe(false)
    })

    it('starts a demo, holds the demo account, and loads the dashboard fresh', async () => {
      demoConfig = jsonResponse({ enabled: true })
      demoStart = jsonResponse(DEMO_USER)
      const w = mountView()
      await flushPromises()

      await w.get('#try-demo').trigger('click')
      await flushPromises()

      expect(demoStarts()).toHaveLength(1)
      expect(loginCalls()).toHaveLength(0)
      expect(hardNavigateMock).toHaveBeenCalledWith('/')
    })

    it('says the demo is full in the server\'s words, and offers it again', async () => {
      demoConfig = jsonResponse({ enabled: true })
      demoStart = jsonResponse({ detail: 'The demo is full. Try again tomorrow.' }, 503)
      const w = mountView()
      await flushPromises()

      await w.get('#try-demo').trigger('click')
      await flushPromises()

      expect(w.get('[role="alert"]').text()).toContain('The demo is full. Try again tomorrow.')
      expect(hardNavigateMock).not.toHaveBeenCalled()
      expect(w.get('#try-demo').attributes('aria-disabled')).toBeUndefined()
    })

    it('says how long to wait after too many demo sessions, in the server\'s words', async () => {
      demoConfig = jsonResponse({ enabled: true })
      const detail = 'Too many demo sessions were started from your network in the last hour. Try again in 12 minutes.'
      demoStart = jsonResponse({ detail }, 429)
      const w = mountView()
      await flushPromises()

      await w.get('#try-demo').trigger('click')
      await flushPromises()

      expect(w.get('[role="alert"]').text()).toContain(detail)
      expect(hardNavigateMock).not.toHaveBeenCalled()
    })

    it('says the service did not answer when the demo fails another way, never "Sorry"', async () => {
      demoConfig = jsonResponse({ enabled: true })
      demoStart = jsonResponse({ detail: 'Internal Server Error' }, 500)
      const w = mountView()
      await flushPromises()

      await w.get('#try-demo').trigger('click')
      await flushPromises()

      const text = w.get('[role="alert"]').text()
      expect(text).toContain('The service did not answer. Try again.')
      expect(text).not.toContain('Internal Server Error')
    })

    it('disables the button while the demo starts, so a second press starts nothing', async () => {
      demoConfig = jsonResponse({ enabled: true })
      let answer: (r: Response) => void = () => {}
      fetchMock.mockImplementation((url: string, init?: RequestInit) => {
        if (url === '/api/auth/demo' && init?.method === 'POST') return new Promise<Response>((r) => { answer = r })
        if (url === '/api/auth/demo') return Promise.resolve(demoConfig.clone())
        return Promise.resolve(signup.clone())
      })
      const w = mountView()
      await flushPromises()

      await w.get('#try-demo').trigger('click')
      expect(w.get('#try-demo').attributes('aria-busy')).toBe('true')
      await w.get('#try-demo').trigger('click')
      expect(demoStarts()).toHaveLength(1)

      answer(jsonResponse(DEMO_USER))
      await flushPromises()
      expect(hardNavigateMock).toHaveBeenCalledWith('/')
    })
  })
})
