import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'

// The widget is a custom element that does real proof of work; the tests
// stand in for it by firing its `statechange` event.
vi.mock('altcha', () => ({}))
import SignupView from '../SignupView.vue'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}
const Stub = { template: '<div />' }
const CONFIG = {
  terms_version: '2026-12-01',
  // The server names its API routes (docs/api.md §1.9); the form links to the
  // app's own pages, which render them.
  terms_url: '/api/legal/terms',
  privacy_url: '/api/legal/privacy',
  password_min_length: 15,
  password_max_length: 64,
}
/** The operator set up no terms (the owner's decision of 2026-12-05): all three null. */
const NO_TERMS_CONFIG = { ...CONFIG, terms_version: null, terms_url: null, privacy_url: null }

describe('SignupView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let wrapper: VueWrapper | undefined
  let signupAnswer: () => Response
  let config: typeof CONFIG | typeof NO_TERMS_CONFIG

  beforeEach(async () => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    signupAnswer = () => new Response(null, { status: 202 })
    config = CONFIG
    fetchMock.mockImplementation((url: string) => {
      if (url === '/api/auth/signup/config') return Promise.resolve(jsonResponse(config))
      if (url === '/api/auth/signup') return Promise.resolve(signupAnswer())
      if (url === '/api/auth/verify-email/resend') return Promise.resolve(new Response(null, { status: 202 }))
      return Promise.resolve(jsonResponse({ detail: 'unexpected' }, 500))
    })
    setActivePinia(createPinia())
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/login', name: 'login', component: Stub },
        { path: '/signup', name: 'signup', component: Stub },
        { path: '/terms', name: 'terms', component: Stub },
        { path: '/privacy', name: 'privacy', component: Stub },
      ],
    })
    await router.push('/signup')
  })

  afterEach(() => {
    wrapper?.unmount()
    vi.unstubAllGlobals()
  })

  async function open(): Promise<VueWrapper> {
    wrapper = mount(SignupView, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  async function fill(w: VueWrapper, { terms = true, checked = true } = {}): Promise<void> {
    await w.get('#email').setValue('robin@example.com')
    await w.get('#display-name').setValue('Robin Example')
    await w.get('#password').setValue('four random words here')
    if (terms) await w.get('#accept-terms').setValue(true)
    if (checked) {
      w.get('altcha-widget').element.dispatchEvent(
        new CustomEvent('statechange', { detail: { state: 'verified', payload: 'cHJvb2Y=' } }),
      )
      await flushPromises()
    }
  }

  async function submit(w: VueWrapper): Promise<void> {
    await w.get('[data-testid="signup-form"]').trigger('submit')
    await flushPromises()
  }

  function signupBodies(): unknown[] {
    return fetchMock.mock.calls
      .filter(([url]) => url === '/api/auth/signup')
      .map(([, init]) => JSON.parse(String((init as RequestInit).body)))
  }

  it('shows the form, the terms and the visible check, in that order', async () => {
    const w = await open()
    expect(w.find('h1').text()).toBe('Create an account')
    const ids = w.findAll('input, altcha-widget, button[type="submit"]').map((e) => e.attributes('id') ?? e.element.tagName.toLowerCase())
    expect(ids.filter((i) => ['email', 'display-name', 'password', 'accept-terms', 'altcha', 'button'].includes(i)))
      .toEqual(['email', 'display-name', 'password', 'accept-terms', 'altcha', 'button'])
    expect(w.get('altcha-widget').attributes('challengeurl')).toBe('/api/auth/signup/challenge')
    expect(w.get('[data-testid="signup-terms-link"]').attributes('href')).toBe('/terms')
    expect(w.get('[data-testid="signup-privacy-link"]').attributes('href')).toBe('/privacy')
    expect(w.get('#password').attributes('autocomplete')).toBe('new-password')
  })

  it('says new accounts are not open while signup is off', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(jsonResponse({ detail: 'Not Found' }, 404)))
    const w = await open()
    expect(w.find('h1').text()).toBe('New accounts are not open')
    expect(w.find('form').exists()).toBe(false)
    expect(w.find('altcha-widget').exists()).toBe(false)
  })

  it('sends the form with the terms version and the check\'s proof, then says to check the mail', async () => {
    const w = await open()
    await fill(w)
    await submit(w)

    expect(signupBodies()).toEqual([
      {
        email: 'robin@example.com',
        password: 'four random words here',
        display_name: 'Robin Example',
        accept_terms: true,
        terms_version: '2026-12-01',
        altcha: 'cHJvb2Y=',
      },
    ])
    expect(w.find('h1').text()).toBe('Check your email')
    expect(w.text()).toContain('robin@example.com')
  })

  it('asks for every field, the terms and the check before sending anything', async () => {
    const w = await open()
    await submit(w)
    const summary = w.get('[role="alert"]').text()
    for (const line of [
      'Enter your email address',
      'Enter your name',
      'Enter a password',
      'Agree to the terms and the privacy notice to create an account',
      'Tick “I’m not a robot” first',
    ]) {
      expect(summary).toContain(line)
    }
    expect(signupBodies()).toEqual([])
  })

  describe('with no terms set up', () => {
    beforeEach(() => {
      config = NO_TERMS_CONFIG
    })

    it('shows no terms box and no terms links', async () => {
      const w = await open()
      expect(w.find('[data-testid="signup-terms"]').exists()).toBe(false)
      expect(w.find('#accept-terms').exists()).toBe(false)
      expect(w.find('[data-testid="signup-terms-link"]').exists()).toBe(false)
      expect(w.find('[data-testid="signup-privacy-link"]').exists()).toBe(false)
      expect(w.find('altcha-widget').exists()).toBe(true)
    })

    it('does not ask for the terms, and sends no terms fields', async () => {
      const w = await open()
      await submit(w)
      expect(w.get('[role="alert"]').text()).not.toContain('Agree to the terms')

      await fill(w, { terms: false })
      await submit(w)

      expect(signupBodies()).toEqual([
        {
          email: 'robin@example.com',
          password: 'four random words here',
          display_name: 'Robin Example',
          altcha: 'cHJvb2Y=',
        },
      ])
      expect(w.find('h1').text()).toBe('Check your email')
    })
  })

  it('needs the check to be done, not just started', async () => {
    const w = await open()
    await fill(w, { checked: false })
    w.get('altcha-widget').element.dispatchEvent(new CustomEvent('statechange', { detail: { state: 'verifying', payload: null } }))
    await submit(w)
    expect(w.get('[role="alert"]').text()).toContain('Tick “I’m not a robot” first')
    expect(signupBodies()).toEqual([])
  })

  it.each([
    [422, 'That password is too common. Choose another.', '#password-error'],
    [422, 'That does not look like an email address.', '#email-error'],
  ])('puts the server\'s %i on the field it is about', async (status, detail, where) => {
    signupAnswer = () => jsonResponse({ detail }, status)
    const w = await open()
    await fill(w)
    await submit(w)
    expect(w.get(where).text()).toContain(detail)
  })

  it('places a validation list by the field it names, never by its words', async () => {
    signupAnswer = () =>
      jsonResponse(
        { detail: [{ type: 'string_too_long', loc: ['body', 'display_name'], msg: 'String should have at most 100 characters' }] },
        422,
      )
    const w = await open()
    await fill(w)
    await submit(w)
    expect(w.get('#display-name-error').text()).toContain('String should have at most 100 characters.')
    expect(w.find('#password-error').exists()).toBe(false)
  })

  it('puts a password reason on the password field even when it mentions an email address or a name', async () => {
    const detail = 'The password must not contain your email address or your name.'
    signupAnswer = () => jsonResponse({ detail }, 422)
    const w = await open()
    await fill(w)
    await submit(w)
    expect(w.get('#password-error').text()).toContain(detail)
    expect(w.find('#email-error').exists()).toBe(false)
    expect(w.find('#display-name-error').exists()).toBe(false)
  })

  it('puts the terms refusal on the terms box', async () => {
    signupAnswer = () => jsonResponse({ detail: 'Accept the terms and the privacy notice to create an account.' }, 422)
    const w = await open()
    await fill(w)
    await submit(w)
    expect(w.get('#accept-terms-error').text()).toContain('Accept the terms')
  })

  it('says the terms changed, for the form as a whole, and fetches the new version', async () => {
    signupAnswer = () => jsonResponse({ detail: 'The terms have changed. Reload the page to read the new ones.' }, 422)
    const w = await open()
    await fill(w)
    await submit(w)
    expect(w.get('[role="alert"]').text()).toContain('The terms have changed')
    expect(w.find('#password-error').exists()).toBe(false)
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/auth/signup/config')).toHaveLength(2)
  })

  it.each([
    ['the server\'s words', () => jsonResponse({ detail: 'Too many requests. Try again in 10 minutes.' }, 429)],
    ['Retry-After alone', () => new Response('slow down', { status: 429, headers: { 'Retry-After': '600' } })],
  ])('says how long to wait when the check is refused for too many tries (%s)', async (_, answer) => {
    const w = await open()
    fetchMock.mockImplementationOnce(() => Promise.resolve(answer()))
    // The widget fetches its challenge through the page's function.
    const el = w.get('altcha-widget').element as HTMLElement & {
      customfetch?: (url: string, init?: RequestInit) => Promise<Response>
    }
    expect(typeof el.customfetch).toBe('function')
    const response = await el.customfetch!('/api/auth/signup/challenge', {})
    expect(response.status).toBe(429)
    el.dispatchEvent(new CustomEvent('statechange', { detail: { state: 'error', payload: null } }))
    await flushPromises()
    expect(w.get('#altcha-error').text()).toContain('Try again in 10 minutes')

    // A later challenge that works clears it.
    fetchMock.mockImplementationOnce(() => Promise.resolve(jsonResponse({ challenge: 'x' })))
    await el.customfetch!('/api/auth/signup/challenge', {})
    el.dispatchEvent(new CustomEvent('statechange', { detail: { state: 'verified', payload: 'cHJvb2Y=' } }))
    await flushPromises()
    expect(w.find('#altcha-error').exists()).toBe(false)
  })

  it('asks for the check again after a refusal, since its proof is spent', async () => {
    signupAnswer = () => jsonResponse({ detail: 'The check expired. Tick it again.' }, 400)
    const w = await open()
    await fill(w)
    await submit(w)
    expect(w.get('[role="alert"]').text()).toContain('The check expired. Tick it again.')

    signupAnswer = () => new Response(null, { status: 202 })
    await submit(w)
    expect(signupBodies()).toHaveLength(1)
    expect(w.get('[role="alert"]').text()).toContain('Tick “I’m not a robot” first')
  })

  it('shows the server\'s wait after too many signups', async () => {
    signupAnswer = () => jsonResponse({ detail: 'Too many signups today. Try again tomorrow.' }, 429)
    const w = await open()
    await fill(w)
    await submit(w)
    const summary = w.get('[role="alert"]').text()
    expect(summary).toContain('Too many tries')
    expect(summary).toContain('Try again tomorrow')
  })

  it('sends a new confirmation link from the page, for someone whose mail never came', async () => {
    const w = await open()
    await w.get('[data-testid="signup-resend-toggle"]').trigger('click')
    await w.get('#resend-email').setValue('robin@example.com')
    await w.get('[data-testid="resend-form"]').trigger('submit')
    await flushPromises()

    const resend = fetchMock.mock.calls.find(([url]) => url === '/api/auth/verify-email/resend')!
    expect(JSON.parse(String((resend[1] as RequestInit).body))).toEqual({ email: 'robin@example.com' })
    expect(w.get('[data-testid="resend-status"]').text()).toContain('If robin@example.com is waiting to be confirmed')
  })
})
