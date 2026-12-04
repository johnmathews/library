import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import VerifyEmailView from '../VerifyEmailView.vue'
import { useAuthStore } from '@/stores/auth'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}
const Stub = { template: '<div />' }
const ASK = 'Enter the password chosen at signup to confirm this address.'

describe('VerifyEmailView', () => {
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
        { path: '/', name: 'documents', component: Stub },
        { path: '/login', name: 'login', component: Stub },
        { path: '/verify-email', name: 'verify-email', component: Stub },
      ],
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    vi.unstubAllGlobals()
  })

  async function open(hash = '#token=tok-1'): Promise<VueWrapper> {
    await router.push(`/verify-email${hash}`)
    wrapper = mount(VerifyEmailView, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  function bodies(): unknown[] {
    return fetchMock.mock.calls.map(([, init]) => JSON.parse(String((init as RequestInit).body)))
  }

  it('confirms the address from the link alone, with no field to fill', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    const w = await open()

    expect(fetchMock.mock.calls[0]![0]).toBe('/api/auth/verify-email')
    expect(bodies()).toEqual([{ token: 'tok-1' }])
    expect(w.find('h1').text()).toBe('Address confirmed')
    expect(w.find('input[type="password"]').exists()).toBe(false)
    expect(w.get('[data-testid="verify-next"]').attributes('href')).toBe('/login')
    expect(router.currentRoute.value.hash).toBe('')
  })

  it('asks for the signup password only once the server asks, then confirms with it', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: ASK }, 403))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    const w = await open()

    expect(w.find('h1').text()).toBe('Confirm your email address')
    expect(w.text()).toContain('Enter the password you chose when you signed up.')
    const field = w.get('#verify-password')
    expect(field.attributes('autocomplete')).toBe('current-password')
    expect(document.activeElement).toBe(field.element)

    await field.setValue('my words here and there')
    await w.get('form').trigger('submit')
    await flushPromises()

    expect(bodies()).toEqual([{ token: 'tok-1' }, { token: 'tok-1', password: 'my words here and there' }])
    expect(w.find('h1').text()).toBe('Address confirmed')
  })

  it('puts a wrong password on the field, and the link keeps working', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: ASK }, 403))
      .mockResolvedValueOnce(jsonResponse({ detail: ASK }, 403))
    const w = await open()
    await w.get('#verify-password').setValue('wrong')
    await w.get('form').trigger('submit')
    await flushPromises()

    expect(w.get('#verify-password-error').text()).toContain('That is not the password chosen at signup.')
    expect(w.find('form').exists()).toBe(true)
  })

  it('asks for the password before sending it empty', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: ASK }, 403))
    const w = await open()
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(w.get('#verify-password-error').text()).toContain('Enter your password')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['carries no token', '', null],
    ['is used or too old', '#token=tok-1', 'This link does not work any more.'],
  ])('says the link does not work when it %s, and offers a new one', async (_, hash, detail) => {
    if (detail) fetchMock.mockResolvedValueOnce(jsonResponse({ detail }, 400))
    const w = await open(hash)
    expect(w.find('h1').text()).toBe('This link does not work')
    if (detail) expect(w.text()).toContain(detail)
    else expect(fetchMock).not.toHaveBeenCalled()
    expect(w.find('[data-testid="resend-form"]').exists()).toBe(true)
  })

  it('the resend form reads a validation error\'s list as a sentence, never as raw JSON', async () => {
    const w = await open('')
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ detail: [{ type: 'string_too_long', loc: ['body', 'email'], msg: 'String should have at most 254 characters' }] }, 422),
    )
    await w.get('#resend-email').setValue('robin@example.com')
    await w.get('[data-testid="resend-form"]').trigger('submit')
    await flushPromises()
    const error = w.get('#resend-email-error').text()
    expect(error).toContain('Email: string should have at most 254 characters.')
    expect(error).not.toContain('[')
  })

  it('says how long to wait after too many tries', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'Too many tries. Wait 15 minutes.' }, 429))
    const w = await open()
    const summary = w.get('[role="alert"]')
    expect(summary.text()).toContain('Too many tries')
    expect(summary.text()).toContain('Wait 15 minutes')
    // No 403, so no password field: the link alone is tried again.
    expect(w.find('input[type="password"]').exists()).toBe(false)

    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    await w.get('[data-testid="verify-retry"]').trigger('click')
    await flushPromises()
    expect(bodies().at(-1)).toEqual({ token: 'tok-1' })
    expect(w.find('h1').text()).toBe('Address confirmed')
  })

  function signedInAs(emailVerified: boolean): ReturnType<typeof useAuthStore> {
    const auth = useAuthStore()
    auth.user = {
      id: 1, username: 'robin', display_name: 'Robin Example', is_admin: false,
      preferences: { dashboard_fields: ['kind'] }, email: 'robin@example.com', email_verified: emailVerified,
    }
    return auth
  }

  /** The verify answer, then what the server says of the signed-in person afterwards. */
  function answers(meVerified: boolean | 'fails'): void {
    fetchMock.mockImplementation((url: string) => {
      if (url === '/api/auth/verify-email') return Promise.resolve(new Response(null, { status: 204 }))
      if (url === '/api/auth/me') {
        if (meVerified === 'fails') return Promise.resolve(jsonResponse({ detail: 'boom' }, 500))
        return Promise.resolve(jsonResponse({ ...useAuthStore().user, email_verified: meVerified }))
      }
      return Promise.resolve(jsonResponse({ detail: 'unexpected' }, 500))
    })
  }

  it('takes a signed-in person back to Library, now confirmed', async () => {
    const auth = signedInAs(false)
    answers(true)
    const w = await open()
    expect(w.get('[data-testid="verify-next"]').attributes('href')).toBe('/')
    expect(w.text()).toContain('Your email address is confirmed.')
    expect(auth.user!.email_verified).toBe(true)
  })

  it('leaves the signed-in person unconfirmed when the link was for another account', async () => {
    const auth = signedInAs(false)
    answers(false)
    const w = await open()
    expect(w.find('h1').text()).toBe('Address confirmed')
    expect(w.text()).not.toContain('Your email address is confirmed.')
    expect(w.text()).toContain('The address on this link is confirmed.')
    expect(auth.user!.email_verified).toBe(false)
  })

  it('claims nothing about the signed-in person when it cannot ask the server', async () => {
    const auth = signedInAs(false)
    answers('fails')
    const w = await open()
    expect(w.find('h1').text()).toBe('Address confirmed')
    expect(w.text()).toContain('The address on this link is confirmed.')
    expect(auth.user!.email_verified).toBe(false)
  })
})
