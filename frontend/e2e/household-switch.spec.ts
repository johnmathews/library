/**
 * Switching household and changing person leave nothing of the previous one
 * on screen (W34, D13).
 *
 * Every store keeps private state that no reset reaches, so switching,
 * signing out and signing in end in a fresh page load. These specs check what
 * a person sees, not how: a marker planted in household A (a note's title, a
 * tag and a pinned saved view) is visible in A, and after a switch to B it is
 * on none of the dashboard, the sidebar, the search results or the filters.
 * Each absence is paired with the same check passing on the other side, so a
 * screen that simply failed to render cannot pass.
 *
 * Setup goes through the API as the operator (`e2e-admin`): one person in two
 * new households (Alpha, then Beta, which they create), and another person in
 * a household of their own. Every name carries a per-run token, so the specs
 * never depend on, or disturb, what other specs left in the shared stack.
 *
 * Requires the real stack and the `e2e-admin` operator (ci.yml). Skips
 * locally when E2E_BASE_URL is unset.
 */
import AxeBuilder from '@axe-core/playwright'
import { expect, request, test, type APIRequestContext, type Page } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'

const BASE_URL = requireStack()
const ADMIN_USERNAME = process.env.E2E_ADMIN_USERNAME ?? 'e2e-admin'
const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD ?? 'e2e-admin-password-123'
const PASSWORD = 'household-switch-password-123'

/** A signed-in API client: cookies kept, the CSRF cookie echoed on writes. */
interface Api {
  get<T>(path: string): Promise<T>
  post<T>(path: string, body: unknown): Promise<T>
  patch<T>(path: string, body: unknown): Promise<T>
  dispose(): Promise<void>
}

async function signInApi(username: string, password: string): Promise<Api> {
  const ctx: APIRequestContext = await request.newContext({ baseURL: BASE_URL })
  const login = await ctx.post('/api/auth/login', { data: { username, password } })
  expect(login.ok(), `sign in as ${username}: ${login.status()}`).toBe(true)
  const csrf = (await ctx.storageState()).cookies.find((c) => c.name === 'library_csrftoken')?.value
  const headers = { 'X-CSRF-Token': csrf ?? '' }
  async function send<T>(method: 'post' | 'patch', path: string, body: unknown): Promise<T> {
    const res = await ctx[method](path, { data: body, headers })
    expect(res.ok(), `${method.toUpperCase()} ${path}: ${res.status()} ${await res.text()}`).toBe(true)
    return (await res.json()) as T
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

/** What one household holds: the strings that must never show in another. */
interface Planted {
  householdId: number
  householdName: string
  /** The bare marker, one word, which the search box can look for. */
  marker: string
  noteTitle: string
  /** A second note without the marker: it must drop out when a search applies. */
  plainTitle: string
  /** The tag's name, as the Tag filter lists it. */
  tag: string
  viewName: string
}

/** A note, a tag on it and a pinned saved view, in the household `api` works in. */
async function plant(api: Api, householdId: number, householdName: string, marker: string): Promise<Planted> {
  const noteTitle = `Note ${marker}`
  const plainTitle = `Plain note in ${householdName}`
  const viewName = `View ${marker}`
  const note = await api.post<{ id: number }>('/api/notes', {
    title: noteTitle,
    body_markdown: `Planted for the household switch spec: ${marker}.`,
  })
  // The filter shows a tag's name, which the server makes from the slug.
  const tagged = await api.patch<{ tags: { slug: string; name: string }[] }>(`/api/documents/${note.id}`, {
    tags: [`tag-${marker}`],
  })
  const tag = tagged.tags[0]!.name
  await api.post('/api/saved-views', { name: viewName, filter_state: {}, pinned: true })
  await api.post('/api/notes', { title: plainTitle, body_markdown: 'No marker in here.' })
  return { householdId, householdName, marker, noteTitle, plainTitle, tag, viewName }
}

interface World {
  switcher: { username: string; alpha: Planted; beta: Planted }
  other: { username: string; planted: Planted }
}

/**
 * One person in Alpha and Beta, another in Gamma, each household holding its
 * own markers. Built once per project run, with that run's token.
 */
async function buildWorld(token: string): Promise<World> {
  const admin = await signInApi(ADMIN_USERNAME, ADMIN_PASSWORD)
  const switcherName = `hs-${token}`
  const otherName = `hs-other-${token}`
  const made = await admin.post<{ household_id: number }>('/api/admin/users', {
    username: switcherName,
    password: PASSWORD,
    display_name: `Switcher ${token}`,
    new_household_name: `Alpha ${token}`,
  })
  const otherMade = await admin.post<{ household_id: number }>('/api/admin/users', {
    username: otherName,
    password: PASSWORD,
    display_name: `Other ${token}`,
    new_household_name: `Gamma ${token}`,
  })
  await admin.dispose()

  // The switcher: plant in Alpha (their only household, so the session works
  // in it), then create Beta, switch this API session to it and plant there.
  const switcher = await signInApi(switcherName, PASSWORD)
  const alpha = await plant(switcher, made.household_id, `Alpha ${token}`, `alpha${token}`)
  const beta = await switcher.post<{ id: number }>('/api/households', { name: `Beta ${token}` })
  await switcher.post('/api/auth/active-household', { household_id: beta.id })
  const betaPlanted = await plant(switcher, beta.id, `Beta ${token}`, `beta${token}`)
  await switcher.dispose()

  const other = await signInApi(otherName, PASSWORD)
  const gamma = await plant(other, otherMade.household_id, `Gamma ${token}`, `gamma${token}`)
  await other.dispose()

  return {
    switcher: { username: switcherName, alpha, beta: betaPlanted },
    other: { username: otherName, planted: gamma },
  }
}

async function signIn(page: Page, username: string): Promise<void> {
  await page.goto('/login')
  await fillSignIn(page, username)
}

/** Sign in on the sign-in page already showing, without loading a new one. */
async function fillSignIn(page: Page, username: string): Promise<void> {
  await expect(page).toHaveURL(/\/login/)
  await page.locator('#username').fill(username)
  await page.locator('#password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

/**
 * Leave a value in the page's memory. It survives a router navigation and
 * vanishes with a fresh page load, so it tells the two apart (D13).
 */
async function plantProbe(page: Page): Promise<void> {
  await page.evaluate(() => {
    ;(window as unknown as { __w34Probe?: boolean }).__w34Probe = true
  })
}

async function expectFreshPage(page: Page, label: string): Promise<void> {
  const probe = await page.evaluate(() => (window as unknown as { __w34Probe?: boolean }).__w34Probe)
  expect(probe, `${label}: the page was loaded fresh`).toBeUndefined()
}

const dashboardList = (page: Page) => page.locator('#app-page')
const sidebar = (page: Page) => page.locator('#sidebar')

/** Open the Tag filter and return its panel. */
async function openTagFilter(page: Page) {
  await page.getByTestId('pill-tag').getByTestId('filter-pill-button').click()
  return page.getByTestId('filter-pill-panel')
}

async function closeFilter(page: Page): Promise<void> {
  await page.keyboard.press('Escape')
}

/** Type into the dashboard search and wait until its answer is on screen. */
async function search(page: Page, text: string): Promise<void> {
  const input = page.getByTestId('filter-search')
  const answered = page.waitForResponse(
    (r) => r.url().includes('/api/documents') && r.url().includes(`q=${text}`),
  )
  await input.fill(text)
  await input.press('Enter')
  await answered
  await expect(page).toHaveURL(new RegExp(`[?&]q=${text}`))
  // The list renders once loading ends: a count, or the no-results state.
  await expect(page.getByTestId('result-count').or(page.getByTestId('empty-results'))).toBeVisible()
}

/**
 * Every surface shows `seen`'s markers and none of `unseen`'s. The positive
 * half runs first on each surface, so a blank surface fails rather than
 * passing the absence check.
 */
async function expectOnlyHousehold(page: Page, seen: Planted, ...unseen: Planted[]): Promise<void> {
  // Dashboard, as the page landed. The note may still be processing; it is
  // listed either way.
  await expect(page).toHaveURL(/\/(\?|$)/)
  await expect(dashboardList(page).getByText(seen.noteTitle)).toBeVisible()
  for (const other of unseen) await expect(dashboardList(page).getByText(other.noteTitle)).toHaveCount(0)

  // Sidebar: pinned saved views. textContent, so it holds on a phone too,
  // where the sidebar is a closed drawer.
  await expect(sidebar(page)).toContainText(seen.viewName)
  for (const other of unseen) await expect(sidebar(page)).not.toContainText(other.viewName)

  // Filters: the Tag filter's options.
  const panel = await openTagFilter(page)
  await expect(panel).toContainText(seen.tag)
  for (const other of unseen) await expect(panel).not.toContainText(other.tag)
  await closeFilter(page)

  // Search: the household's own marker is found, and the search applied (its
  // unmarked note dropped out). The worker indexes a note after it is made,
  // so the found half may wait. Then the other's marker finds nothing.
  await expect(dashboardList(page).getByText(seen.plainTitle)).toBeVisible()
  await expect(async () => {
    await search(page, seen.marker)
    await expect(dashboardList(page).getByText(seen.noteTitle)).toBeVisible({ timeout: 2_000 })
  }).toPass({ timeout: 60_000 })
  await expect(dashboardList(page).getByText(seen.plainTitle)).toHaveCount(0)
  for (const other of unseen) {
    await search(page, other.marker)
    await expect(page.getByTestId('empty-results')).toBeVisible()
    await expect(dashboardList(page).getByText(other.noteTitle)).toHaveCount(0)
  }
}

async function openUserMenu(page: Page) {
  await page.locator('#header-user-menu-button').click()
  const menu = page.locator('#header-user-menu-dropdown')
  await expect(menu.locator('[data-household-row]').first()).toBeVisible()
  return menu
}

/** The element sits wholly inside the viewport: nothing to scroll sideways to on a phone. */
async function expectInViewport(page: Page, selector: string, label: string): Promise<void> {
  const box = await page.locator(selector).boundingBox()
  const width = page.viewportSize()!.width
  expect(box, label).not.toBeNull()
  expect(box!.x, `${label}: left edge`).toBeGreaterThanOrEqual(0)
  expect(box!.x + box!.width, `${label}: right edge within ${width}px`).toBeLessThanOrEqual(width + 1)
}

/** axe, WCAG 2 A and AA, on chromium only (as a11y.spec.ts). */
async function expectNoAxeViolations(page: Page, label: string): Promise<void> {
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa']).analyze()
  expect(violations.map((v) => `${v.id}: ${v.help}`), label).toEqual([])
}

test.describe.configure({ mode: 'serial' })

let world: World

test.beforeAll(async ({}, testInfo) => {
  const token = `${testInfo.project.name.replace(/[^a-z]/g, '')}${Date.now().toString(36)}`
  world = await buildWorld(token)
})

test('a person in two households chooses one, then switching leaves nothing of the first on screen', async ({
  page,
}, testInfo) => {
  const { alpha, beta } = world.switcher
  await signIn(page, world.switcher.username)

  // A new session in two households has not chosen one yet.
  await expect(page).toHaveURL(/\/households\/choose/)
  await expect(page.getByRole('heading', { name: 'Choose a household' })).toBeVisible()
  if (testInfo.project.name === 'chromium') await expectNoAxeViolations(page, 'choose a household')
  await page.getByTestId(`household-option-${alpha.householdId}`).click()
  await expectOnlyHousehold(page, alpha, beta)

  // The menu under the name says where they are and switches in one press.
  await page.goto('/')
  const menu = await openUserMenu(page)
  await expect(menu.getByTestId('household-current')).toContainText(alpha.householdName)
  await expectInViewport(page, '#header-user-menu-dropdown', 'user menu')
  if (testInfo.project.name === 'chromium') await expectNoAxeViolations(page, 'user menu open')
  await plantProbe(page)
  await menu.getByTestId(`household-option-${beta.householdId}`).click()

  await expect(dashboardList(page).getByText(beta.noteTitle)).toBeVisible()
  await expectFreshPage(page, 'after switching')
  await expectOnlyHousehold(page, beta, alpha)
  const after = await openUserMenu(page)
  await expect(after.getByTestId('household-current')).toContainText(beta.householdName)
})

test('a ?household= link switches before the page shows, and drops the parameter', async ({ page }) => {
  const { alpha, beta } = world.switcher
  await signIn(page, world.switcher.username)
  await page.getByTestId(`household-option-${beta.householdId}`).click()
  await expect(dashboardList(page).getByText(beta.noteTitle)).toBeVisible()

  await page.goto(`/?household=${alpha.householdId}`)

  await expect(page).not.toHaveURL(/household=/)
  await expectOnlyHousehold(page, alpha, beta)

  // A household this person is not in: the parameter goes, nothing switches.
  const gamma = world.other.planted
  await page.goto(`/?household=${gamma.householdId}`)
  await expect(page).not.toHaveURL(/household=/)
  await expect(dashboardList(page).getByText(alpha.noteTitle)).toBeVisible()
  await expect(dashboardList(page).getByText(gamma.noteTitle)).toHaveCount(0)
})

test("another tab's switch reloads this tab on its next request", async ({ context }) => {
  const { alpha, beta } = world.switcher
  const first = await context.newPage()
  await signIn(first, world.switcher.username)
  await first.getByTestId(`household-option-${alpha.householdId}`).click()
  await expect(dashboardList(first).getByText(alpha.noteTitle)).toBeVisible()

  // The same browser session, in a second tab, switches to Beta.
  const second = await context.newPage()
  await second.goto('/')
  const menu = await openUserMenu(second)
  await menu.getByTestId(`household-option-${beta.householdId}`).click()
  await expect(dashboardList(second).getByText(beta.noteTitle)).toBeVisible()

  // The first tab still shows Alpha until it asks the server for anything.
  // Its next answer comes from Beta, so it reloads on the dashboard, and the
  // answer itself never reaches the screen.
  await search(first, alpha.marker).catch(() => {})
  await expectOnlyHousehold(first, beta, alpha)
})

test('signing out, then in as someone else, shows none of the first person\'s households', async ({ page }) => {
  const { alpha, beta } = world.switcher
  await signIn(page, world.switcher.username)
  await page.getByTestId(`household-option-${beta.householdId}`).click()
  await expect(dashboardList(page).getByText(beta.noteTitle)).toBeVisible()

  // Load the Tag filter's options, so a stale copy would have something to show.
  const panel = await openTagFilter(page)
  await expect(panel).toContainText(beta.tag)
  await closeFilter(page)

  // Signing out and signing in each load a fresh page (the probe vanishes),
  // and the second person signs in on the page the sign-out left.
  await plantProbe(page)
  const menu = await openUserMenu(page)
  await menu.getByTestId('header-sign-out').click()
  await expect(page).toHaveURL(/\/login/)
  await expectFreshPage(page, 'after signing out')
  await plantProbe(page)
  await fillSignIn(page, world.other.username)

  await expect(dashboardList(page).getByText(world.other.planted.noteTitle)).toBeVisible()
  await expectFreshPage(page, 'after signing in')
  await expectOnlyHousehold(page, world.other.planted, alpha, beta)
})

test('Create household makes a new one and switches to it', async ({ page }, testInfo) => {
  const { beta } = world.switcher
  await signIn(page, world.switcher.username)
  await page.getByTestId(`household-option-${beta.householdId}`).click()
  await expect(dashboardList(page).getByText(beta.noteTitle)).toBeVisible()

  const menu = await openUserMenu(page)
  await menu.getByTestId('household-create').click()
  const dialog = page.getByTestId('household-create-dialog')
  await expect(dialog).toBeVisible()
  await expectInViewport(page, '[data-testid="household-create-dialog"]', 'create dialog')
  if (testInfo.project.name === 'chromium') await expectNoAxeViolations(page, 'create a household')
  const name = `Delta ${testInfo.project.name} ${Date.now().toString(36)}`
  await page.getByTestId('household-create-name').fill(name)
  await page.getByTestId('household-create-submit').click()

  // A fresh, empty household: the empty library shows, Beta's note is gone,
  // and the menu names Delta.
  await expect(page.getByTestId('empty-library')).toBeVisible()
  await expect(dashboardList(page).getByText(beta.noteTitle)).toHaveCount(0)
  const after = await openUserMenu(page)
  await expect(after.getByTestId('household-current')).toContainText(name)
})

test('the consent page lists the households as the menu does, and passes axe and a phone screen', async ({
  page,
}, testInfo) => {
  const { alpha, beta } = world.switcher
  await signIn(page, world.switcher.username)
  await page.getByTestId(`household-option-${alpha.householdId}`).click()
  await expect(dashboardList(page).getByText(alpha.noteTitle)).toBeVisible()

  // A pending connection request, as /mcp/authorize would leave it. Only the
  // request is stubbed; the person and their households are real.
  await page.route('**/api/oauth/requests/req-w34', (route) =>
    route.fulfill({
      json: {
        client_id: 'client-w34',
        client_name: 'Example Assistant',
        redirect_uri: 'https://assistant.example.com/callback',
        redirect_host: 'assistant.example.com',
        scopes: ['library'],
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        expired: false,
        households: [
          { id: alpha.householdId, name: alpha.householdName },
          { id: beta.householdId, name: beta.householdName },
        ],
      },
    }),
  )
  await page.goto('/oauth/consent?request=req-w34')

  const choice = page.getByTestId('consent-household-choice')
  await expect(choice).toBeVisible()
  // By name, each with the role, as the user menu lists them.
  await expect(choice.locator('label')).toHaveText([alpha.householdName, beta.householdName])
  await expect(choice).toContainText('Owner')
  await expectInViewport(page, '#oauth-consent-card', 'consent card')
  await expectInViewport(page, '[data-testid="consent-household-choice"]', 'household choice')
  if (testInfo.project.name === 'chromium') await expectNoAxeViolations(page, 'consent page')
})
