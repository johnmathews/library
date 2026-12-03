/**
 * Helpers shared by the household specs (household-switch, household-settings,
 * invite): a signed-in API client for setup, and the phone and axe checks.
 */
import AxeBuilder from '@axe-core/playwright'
import { expect, request, type APIRequestContext, type Page } from '@playwright/test'

/** A signed-in API client: cookies kept, the CSRF cookie echoed on writes. */
export interface Api {
  get<T>(path: string): Promise<T>
  post<T>(path: string, body: unknown): Promise<T>
  patch<T>(path: string, body: unknown): Promise<T>
  dispose(): Promise<void>
}

export async function signInApi(baseURL: string, username: string, password: string): Promise<Api> {
  const ctx: APIRequestContext = await request.newContext({ baseURL })
  const login = await ctx.post('/api/auth/login', { data: { username, password } })
  expect(login.ok(), `sign in as ${username}: ${login.status()}`).toBe(true)
  const csrf = (await ctx.storageState()).cookies.find((c) => c.name === 'library_csrftoken')?.value
  const headers = { 'X-CSRF-Token': csrf ?? '' }
  async function send<T>(method: 'post' | 'patch', path: string, body: unknown): Promise<T> {
    const res = await ctx[method](path, { data: body, headers })
    expect(res.ok(), `${method.toUpperCase()} ${path}: ${res.status()} ${await res.text()}`).toBe(true)
    const text = await res.text()
    return (text ? JSON.parse(text) : undefined) as T
  }
  return {
    async get<T>(path: string) {
      const res = await ctx.get(path)
      expect(res.ok(), `GET ${path}: ${res.status()}`).toBe(true)
      return (await res.json()) as T
    },
    post: (path, body) => send('post', path, body),
    patch: (path, body) => send('patch', path, body),
    dispose: () => ctx.dispose(),
  }
}

/** The element sits wholly inside the viewport: nothing to scroll sideways to on a phone. */
export async function expectInViewport(page: Page, selector: string, label: string): Promise<void> {
  const box = await page.locator(selector).boundingBox()
  const width = page.viewportSize()!.width
  expect(box, label).not.toBeNull()
  expect(box!.x, `${label}: left edge`).toBeGreaterThanOrEqual(0)
  expect(box!.x + box!.width, `${label}: right edge within ${width}px`).toBeLessThanOrEqual(width + 1)
}

/** axe, WCAG 2 A and AA. Call it on chromium only (as a11y.spec.ts). */
export async function expectNoAxeViolations(page: Page, label: string): Promise<void> {
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa']).analyze()
  expect(
    violations.map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(' ')).join(', ')})`),
    label,
  ).toEqual([])
}
