import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import ForgotPasswordView from '../ForgotPasswordView.vue'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}
const Stub = { template: '<div />' }

describe('ForgotPasswordView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let wrapper: VueWrapper | undefined

  beforeEach(async () => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    setActivePinia(createPinia())
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/login', name: 'login', component: Stub },
        { path: '/forgot-password', name: 'forgot-password', component: Stub },
      ],
    })
    await router.push('/forgot-password')
  })

  afterEach(() => {
    wrapper?.unmount()
    vi.unstubAllGlobals()
  })

  function mountView(): VueWrapper {
    wrapper = mount(ForgotPasswordView, { global: { plugins: [router] }, attachTo: document.body })
    return wrapper
  }

  async function send(w: VueWrapper, email = 'robin@example.com'): Promise<void> {
    await w.find('#email').setValue(email)
    await w.find('form').trigger('submit')
    await flushPromises()
  }

  it('asks for the account\'s email address', () => {
    const w = mountView()
    expect(w.find('h1').text()).toBe('Reset your password')
    expect(w.find('input#email').attributes('type')).toBe('email')
    expect(w.find('button[type="submit"]').text()).toBe('Send the link')
  })

  it('asks for an address before sending anything', async () => {
    const w = mountView()
    await send(w, '  ')
    expect(w.find('#email-error').text()).toContain('Enter your email address')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('sends the link and says to check the mail, without saying whether the address has an account', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 202 }))
    const w = mountView()
    await send(w)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/auth/forgot-password')
    expect(JSON.parse(String(init.body))).toEqual({ email: 'robin@example.com' })
    expect(w.find('h1').text()).toBe('Check your email')
    expect(w.text()).toContain('robin@example.com')
    expect(w.find('form').exists()).toBe(false)
  })

  it('shows the server\'s words on a malformed address', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'That does not look like an email address.' }, 422))
    const w = mountView()
    await send(w, 'robin@')
    expect(w.find('#email-error').text()).toContain('That does not look like an email address.')
  })

  it('reads a validation error\'s list as a sentence, never as raw JSON', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ detail: [{ type: 'string_too_long', loc: ['body', 'email'], msg: 'String should have at most 254 characters' }] }, 422),
    )
    const w = mountView()
    await send(w)
    const error = w.find('#email-error').text()
    expect(error).toContain('Email: string should have at most 254 characters.')
    expect(error).not.toContain('[')
    expect(error).not.toContain('loc')
  })

  it('says how long to wait after too many requests', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'Too many requests. Wait an hour, then try again.' }, 429))
    const w = mountView()
    await send(w)
    const summary = w.get('[role="alert"]')
    expect(summary.text()).toContain('Too many tries')
    expect(summary.text()).toContain('Wait an hour')
  })

  it('says the service did not answer when it fails', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'boom' }, 500))
    const w = mountView()
    await send(w)
    expect(w.get('[role="alert"]').text()).toContain('The service did not answer. Try again.')
  })

  it('links back to sign in', () => {
    const w = mountView()
    expect(w.get('[data-testid="back-to-login"]').attributes('href')).toBe('/login')
  })
})
