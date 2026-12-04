import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterLink, type Router } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import ResetPasswordView from '../ResetPasswordView.vue'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}
const Stub = { template: '<div />' }

describe('ResetPasswordView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    setActivePinia(createPinia())
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/login', name: 'login', component: Stub },
        { path: '/forgot-password', name: 'forgot-password', component: Stub },
        { path: '/reset-password', name: 'reset-password', component: Stub },
      ],
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    vi.unstubAllGlobals()
  })

  async function open(hash = '#token=tok-1'): Promise<VueWrapper> {
    await router.push(`/reset-password${hash}`)
    wrapper = mount(ResetPasswordView, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  async function save(w: VueWrapper, password = 'four random words here'): Promise<void> {
    await w.find('#new-password').setValue(password)
    await w.find('form').trigger('submit')
    await flushPromises()
  }

  it('asks for a new password, saying what the server takes', async () => {
    const w = await open()
    expect(w.find('h1').text()).toBe('Choose a new password')
    expect(w.find('#new-password').attributes('autocomplete')).toBe('new-password')
    expect(w.text()).toContain('15 to 64 characters')
  })

  it('says the link does not work when it carries no token', async () => {
    const w = await open('')
    expect(w.find('h1').text()).toBe('This link does not work')
    expect(w.get('[data-testid="ask-new-link"]').attributes('href')).toBe('/forgot-password')
    expect(w.find('form').exists()).toBe(false)
  })

  it('saves the password with the link\'s token, then sends the person to sign in again', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    const w = await open()
    await save(w)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/auth/reset-password')
    expect(JSON.parse(String(init.body))).toEqual({ token: 'tok-1', password: 'four random words here' })
    expect(w.find('h1').text()).toBe('Password changed')
    expect(w.get('[data-testid="sign-in-again"]').attributes('href')).toBe('/login')
    // A plain link, not the router's: the reset revoked this browser's session
    // too, and only a fresh page forgets the user the store still holds.
    const signIn = w.get('[data-testid="sign-in-again"]')
    expect(signIn.element.tagName).toBe('A')
    expect(w.findAllComponents(RouterLink).some((link) => link.element === signIn.element)).toBe(false)
    // The spent token leaves the address bar.
    expect(router.currentRoute.value.hash).toBe('')
  })

  it('shows the policy\'s reason on the field, and the link keeps working', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'That password is too common. Choose another.' }, 422))
    const w = await open()
    await save(w, 'password1234567')
    expect(w.find('#new-password-error').text()).toContain('too common')
    expect(w.find('form').exists()).toBe(true)
  })

  it('reads a validation error\'s list as a sentence on the field, never as raw JSON', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ detail: [{ type: 'string_too_long', loc: ['body', 'password'], msg: 'String should have at most 1024 characters' }] }, 422),
    )
    const w = await open()
    await save(w)
    const error = w.find('#new-password-error').text()
    expect(error).toContain('Password: string should have at most 1024 characters.')
    expect(error).not.toContain('[')
    expect(w.find('form').exists()).toBe(true)
  })

  it('says a used or expired link no longer works, and offers a new one', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'This link does not work any more.' }, 400))
    const w = await open()
    await save(w)
    expect(w.find('h1').text()).toBe('This link does not work')
    expect(w.text()).toContain('This link does not work any more.')
    expect(w.find('[data-testid="ask-new-link"]').exists()).toBe(true)
  })

  it('asks for a password before sending anything', async () => {
    const w = await open()
    await save(w, '')
    expect(w.find('#new-password-error').text()).toContain('Enter a new password')
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
