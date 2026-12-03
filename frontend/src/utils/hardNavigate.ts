/**
 * Leaving the single-page app for a fresh page load (D13).
 *
 * The setup stores keep private closure state (caches, in-flight promises,
 * event streams) that no store reset reaches. Whenever this tab switches
 * household, signs out or signs in, follows a `?household=` link, or learns
 * from an answer's `X-Library-Household` header that another tab switched, the
 * page is loaded again from the server, so nothing of the previous household
 * or person stays in memory or on screen. The header names only the
 * household: another tab signing in as a different member of the same
 * household is not detected. docs/frontend.md §1.3.1 describes the rule.
 */

let leaving = false

/**
 * Load `url` as a fresh page. Everything in memory is dropped. From this call
 * on the page is leaving: `apiFetch` lets no answer settle (isLeaving).
 */
export function hardNavigate(url: string): void {
  leaving = true
  window.location.assign(url)
}

/** True once a fresh page load has started: nothing more should render. */
export function isLeaving(): boolean {
  return leaving
}

/**
 * The in-app path a `?redirect=` parameter names, or `/` when it names
 * anything else. A hard navigation would follow an absolute URL off the site,
 * so the value is resolved by the browser's own URL parser and kept only when
 * it stays on this origin, and only when its path, read again, still does.
 * Prefix checks alone are not enough: browsers drop tabs and newlines, so
 * `/<tab>/example.com` is `//example.com`, another host.
 */
export function safeRedirect(value: unknown): string {
  if (typeof value !== 'string' || !value.startsWith('/')) return '/'
  try {
    const url = new URL(value, window.location.origin)
    if (url.origin !== window.location.origin) return '/'
    const path = `${url.pathname}${url.search}${url.hash}`
    // Dot segments can leave a path of `//host` (`/.//example.com`), which,
    // read again as a relative URL, names another host.
    if (path.startsWith('//') || path.startsWith('/\\')) return '/'
    return path
  } catch {
    return '/'
  }
}
