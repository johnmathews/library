/**
 * An invite link's token (`/invite#token=...`, docs/api.md §1.26.3) lives in
 * the URL fragment, which no server sees. Signing in must not move it into
 * the `?redirect=` query, where access logs, proxies and Referer headers
 * would. So a signed-out visit keeps it in this tab's sessionStorage and
 * signs in with `redirect=/invite`; the invite page reads it back and forgets
 * it once it is used or found dead.
 */
const KEY = 'library:invite-token'

/** The token in a `#token=...` fragment, or ''. */
export function tokenFromHash(hash: string): string {
  return new URLSearchParams(hash.replace(/^#/, '')).get('token') ?? ''
}

export function keepInviteToken(token: string): void {
  try {
    sessionStorage.setItem(KEY, token)
  } catch {
    // Storage refused (private mode): the person opens the link again after signing in.
  }
}

/** The link's own token first, else the one kept through sign-in. */
export function inviteToken(hash: string): string {
  const fromLink = tokenFromHash(hash)
  if (fromLink) return fromLink
  try {
    return sessionStorage.getItem(KEY) ?? ''
  } catch {
    return ''
  }
}

export function forgetInviteToken(): void {
  try {
    sessionStorage.removeItem(KEY)
  } catch {
    // nothing kept
  }
}
