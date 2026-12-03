/**
 * Leaving the single-page app for a fresh page load (D13).
 *
 * The setup stores keep private closure state (caches, in-flight promises,
 * event streams) that no store reset reaches. Whenever the household or the
 * person changes (switching, signing out, signing in, a `?household=` link,
 * another tab's switch), the page is loaded again from the server, so nothing
 * of the previous household or person can stay in memory or on screen.
 * docs/frontend.md describes the rule.
 */

/** Load `url` as a fresh page. Everything in memory is dropped. */
export function hardNavigate(url: string): void {
  window.location.assign(url)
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
