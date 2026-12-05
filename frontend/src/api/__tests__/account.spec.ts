import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  SIGNUP_CHALLENGE_URL,
  SIGNUP_FIELDS,
  SIGNUP_REFUSALS,
  changePassword,
  deleteAccount,
  forgotPassword,
  getLegal,
  getSignupConfig,
  resendVerification,
  resetPassword,
  signUp,
  termsApply,
  verifyEmail,
} from '../account'
import { ApiError } from '../client'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('account API (docs/api.md §1.9)', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    document.cookie = 'library_csrftoken=csrf-xyz'
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    document.cookie = 'library_csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
  })

  function call(i = 0): { url: string; method: string; body: unknown } {
    const [url, init] = fetchMock.mock.calls[i] as [string, RequestInit]
    return { url, method: init.method ?? 'GET', body: init.body ? JSON.parse(String(init.body)) : undefined }
  }

  it('reads the signup settings', async () => {
    const config = {
      terms_version: '2026-12-01',
      terms_url: '/api/legal/terms',
      privacy_url: '/api/legal/privacy',
      password_min_length: 15,
      password_max_length: 64,
    }
    fetchMock.mockResolvedValue(json(config))
    await expect(getSignupConfig()).resolves.toEqual(config)
    expect(call().url).toBe('/api/auth/signup/config')
  })

  it('reads signup settings with no terms set up, and says terms do not apply', async () => {
    const config = {
      terms_version: null,
      terms_url: null,
      privacy_url: null,
      password_min_length: 15,
      password_max_length: 64,
    }
    fetchMock.mockResolvedValue(json(config))
    const read = await getSignupConfig()
    expect(read).toEqual(config)
    expect(termsApply(read!)).toBe(false)
    expect(termsApply({ ...config, terms_version: '2026-12-01' })).toBe(true)
  })

  it('signs up without terms fields when none apply', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 202 }))
    await signUp({ email: 'robin@example.com', password: 'a long enough passphrase', display_name: 'Robin Example', altcha: 'payload' })
    expect(call().body).toEqual({
      email: 'robin@example.com',
      password: 'a long enough passphrase',
      display_name: 'Robin Example',
      altcha: 'payload',
    })
  })

  it('reads a 404 from the signup settings as signup being off', async () => {
    fetchMock.mockResolvedValue(json({ detail: 'Not Found' }, 404))
    await expect(getSignupConfig()).resolves.toBeNull()
  })

  it('passes any other failure of the signup settings on', async () => {
    fetchMock.mockResolvedValue(json({ detail: 'boom' }, 500))
    await expect(getSignupConfig()).rejects.toBeInstanceOf(ApiError)
  })

  it('names the proof-of-work challenge route for the widget', () => {
    expect(SIGNUP_CHALLENGE_URL).toBe('/api/auth/signup/challenge')
  })

  it('signs up with exactly the fields the server takes', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 202 }))
    await signUp({
      email: 'robin@example.com',
      password: 'a long enough passphrase',
      display_name: 'Robin Example',
      accept_terms: true,
      terms_version: '2026-12-01',
      altcha: 'payload',
    })
    expect(call()).toEqual({
      url: '/api/auth/signup',
      method: 'POST',
      body: {
        email: 'robin@example.com',
        password: 'a long enough passphrase',
        display_name: 'Robin Example',
        accept_terms: true,
        terms_version: '2026-12-01',
        altcha: 'payload',
      },
    })
  })

  it('confirms an address with the link alone, or with the signup password', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await verifyEmail('tok')
    await verifyEmail('tok', 'pw')
    expect(call(0)).toEqual({ url: '/api/auth/verify-email', method: 'POST', body: { token: 'tok' } })
    expect(call(1).body).toEqual({ token: 'tok', password: 'pw' })
  })

  it.each([
    ['resendVerification', () => resendVerification('a@example.com'), '/api/auth/verify-email/resend'],
    ['forgotPassword', () => forgotPassword('a@example.com'), '/api/auth/forgot-password'],
  ])('%s posts the email and resolves on 202', async (_name, run, url) => {
    fetchMock.mockResolvedValue(new Response(null, { status: 202 }))
    await expect(run()).resolves.toBeUndefined()
    expect(call()).toEqual({ url, method: 'POST', body: { email: 'a@example.com' } })
  })

  it('resets a password from a link', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await resetPassword('tok', 'new passphrase here')
    expect(call()).toEqual({
      url: '/api/auth/reset-password',
      method: 'POST',
      body: { token: 'tok', password: 'new passphrase here' },
    })
  })

  it('changes the password with the current one', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await changePassword('old', 'new')
    expect(call()).toEqual({
      url: '/api/auth/password',
      method: 'POST',
      body: { current_password: 'old', new_password: 'new' },
    })
  })

  it('deletes the account with the password', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await deleteAccount('pw')
    expect(call()).toEqual({ url: '/api/auth/me', method: 'DELETE', body: { password: 'pw' } })
  })

  it.each(['terms', 'privacy'] as const)('reads the %s page', async (kind) => {
    fetchMock.mockResolvedValue(json({ version: '2026-12-01', markdown: '# Terms' }))
    await expect(getLegal(kind)).resolves.toEqual({ version: '2026-12-01', markdown: '# Terms' })
    expect(call().url).toBe(`/api/legal/${kind}`)
  })
})

// The signup page places a string 422 by matching the server's sentence
// exactly (SIGNUP_REFUSALS). Read the server's source, so a change of wording
// there goes red here rather than landing a refusal on the wrong field.
describe('the signup page\'s copy of the server\'s contract', () => {
  const authPy = readFileSync(join(process.cwd(), '..', 'src', 'library', 'api', 'auth.py'), 'utf8') // vitest's root is frontend/
  const signupIn = authPy.slice(authPy.indexOf('class SignupIn('), authPy.indexOf('def _unprocessable('))

  it.each(Object.keys(SIGNUP_REFUSALS))('auth.py still answers "%s" word for word', (sentence) => {
    expect(authPy).toContain(`"${sentence}"`)
  })

  it.each(Object.keys(SIGNUP_FIELDS))('the signup body still has a field named %s', (name) => {
    expect(signupIn).toMatch(new RegExp(`\\n    ${name}: `))
  })
})
