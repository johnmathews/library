/**
 * A person's own account, signed out and signed in: signup, confirming an
 * address, a forgotten password, changing the password, deleting the
 * account, the terms and privacy pages, and the public demo's throwaway
 * sign-in (docs/api.md §1.9).
 *
 * Every call to those routes lives here, so a change to the contract
 * touches this one file. Errors are `ApiError` with the server's sentence
 * in `detail`; a `429`'s `detail` names the wait.
 */
import { ApiError, apiFetch } from './client'
import type { User } from '@/stores/auth'

/**
 * What the signup form needs to know; null while signup is turned off.
 *
 * The three terms fields are all null when the operator has set up no terms
 * (the owner's decision of 2026-12-05, docs/accounts.md §1.8): the form then
 * asks for no acceptance. See `termsApply`.
 */
export interface SignupConfig {
  terms_version: string | null
  /** The API route of the text (`/api/legal/terms`), not a page: link to `LEGAL_PAGES`. */
  terms_url: string | null
  privacy_url: string | null
  password_min_length: number
  password_max_length: number
}

export interface SignupForm {
  email: string
  password: string
  display_name: string
  /** Both sent only when terms apply (`termsApply`); the server ignores them otherwise. */
  accept_terms?: boolean
  terms_version?: string
  /** The ALTCHA widget's base64 payload. */
  altcha: string
}

export interface LegalText {
  version: string
  markdown: string
}

/** What the server takes as a password (docs/api.md §1.9), for form hints. */
export const PASSWORD_HINT = '15 to 64 characters. A few unrelated words work well.'

/** Whether a signup must accept terms: the operator has set them up. */
export function termsApply(config: SignupConfig): boolean {
  return config.terms_version !== null
}

/** The app's own pages that show the terms and the privacy notice (LegalView). */
export const LEGAL_PAGES = { terms: '/terms', privacy: '/privacy' } as const

/** A field of the signup form, by its input's id. */
export type SignupField = 'email' | 'display-name' | 'password' | 'accept-terms' | 'altcha'

/** A validation list's `loc` field name on `POST /api/auth/signup`, and its form field. */
export const SIGNUP_FIELDS: Readonly<Record<string, SignupField>> = {
  email: 'email',
  display_name: 'display-name',
  password: 'password',
  accept_terms: 'accept-terms',
  altcha: 'altcha',
}

/** The signup route's answer when the terms changed while the form was open. */
export const SIGNUP_TERMS_CHANGED = 'The terms have changed. Reload the page to read the new ones.'

/**
 * The signup route's fixed 422 sentences (`create_signup` in
 * src/library/api/auth.py) and the field each is about; null for the form as a
 * whole. A sentence names no field, so the page matches it exactly. Any other
 * string 422 is the password policy's reason, the route's only other one.
 * `account.spec.ts` reads auth.py and fails when its wording drifts from this.
 */
export const SIGNUP_REFUSALS: Readonly<Record<string, SignupField | null>> = {
  'That does not look like an email address.': 'email',
  'Enter a name.': 'display-name',
  'Accept the terms and the privacy notice to create an account.': 'accept-terms',
  [SIGNUP_TERMS_CHANGED]: null,
}

/** The proof-of-work challenge, given as is to the ALTCHA widget's `challengeurl`. */
export const SIGNUP_CHALLENGE_URL = '/api/auth/signup/challenge'

/** Signup's settings, or null when signup is off (`404`: no signup link anywhere). */
export async function getSignupConfig(): Promise<SignupConfig | null> {
  try {
    return await apiFetch<SignupConfig>('/api/auth/signup/config')
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 404) return null
    throw error
  }
}

/** `GET /api/auth/demo` while the demo is on (docs/api.md §1.9.10). */
export interface DemoConfig {
  enabled: boolean
}

/** The demo's settings, or null when it is off (`404`: no "Try the demo" anywhere). */
export async function getDemoConfig(): Promise<DemoConfig | null> {
  try {
    return await apiFetch<DemoConfig>('/api/auth/demo')
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 404) return null
    throw error
  }
}

/**
 * Start a demo session: the server makes a throwaway viewer of the demo
 * household, sets the session cookies as sign-in does, and answers the user
 * (`is_demo: true`, the demo household active). `429` and `503` carry a
 * sentence for the visitor in `detail`; `404` means the demo is off.
 */
export function startDemo(): Promise<User> {
  return apiFetch<User>('/api/auth/demo', { method: 'POST' })
}

/** `202` whether or not the address has an account: the mail says which. */
export function signUp(form: SignupForm): Promise<void> {
  return apiFetch<void>('/api/auth/signup', { method: 'POST', body: { ...form } })
}

/**
 * Confirm an address from a mail's link. An account made by signing up also
 * needs the password chosen then: without it the answer is `403` and the
 * link keeps working.
 */
export function verifyEmail(token: string, password?: string): Promise<void> {
  const body = password === undefined ? { token } : { token, password }
  return apiFetch<void>('/api/auth/verify-email', { method: 'POST', body })
}

export function resendVerification(email: string): Promise<void> {
  return apiFetch<void>('/api/auth/verify-email/resend', { method: 'POST', body: { email } })
}

export function forgotPassword(email: string): Promise<void> {
  return apiFetch<void>('/api/auth/forgot-password', { method: 'POST', body: { email } })
}

/** Every session is signed out: sign in again afterwards. */
export function resetPassword(token: string, password: string): Promise<void> {
  return apiFetch<void>('/api/auth/reset-password', { method: 'POST', body: { token, password } })
}

/** This session stays signed in; every other one is signed out. */
export function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  return apiFetch<void>('/api/auth/password', {
    method: 'POST',
    body: { current_password: currentPassword, new_password: newPassword },
  })
}

/** Deletes the signed-in person's account for good (docs/api.md §1.9.7). */
export function deleteAccount(password: string): Promise<void> {
  return apiFetch<void>('/api/auth/me', { method: 'DELETE', body: { password } })
}

/**
 * The operator's text and its version. `404` until the operator has
 * published it. `markdown` is shown with raw HTML off.
 */
export function getLegal(kind: 'terms' | 'privacy'): Promise<LegalText> {
  return apiFetch<LegalText>(`/api/legal/${kind}`)
}
