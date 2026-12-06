/**
 * The public demo, end to end (issue #252; docs/frontend.md "Demo accounts"):
 *
 *  - Signed out, the sign-in page offers "Try the demo"; one press signs in a
 *    throwaway viewer of the demo household and lands on its dashboard, with
 *    the demo banner first in the page and the seeded documents below it.
 *  - The demo account is offered nothing the server refuses it: no Create
 *    household in the user menu, no password or delete cards in Settings, no
 *    Notifications or Connected apps tabs, and `/households/new` and
 *    `/invite` send it home.
 *  - Ask leaves the banner out (its layout fills the screen under the header),
 *    so the composer stays inside the viewport on every project.
 *  - A member who is not a demo account still sees Settings in full.
 *
 * The stack needs `LIBRARY_DEMO_ENABLED` (compose.e2e.yml) and a demo
 * household, which `library demo setup` makes in the worker (a CI step before
 * the specs). Without either, `GET /api/auth/demo` answers 404 and every test
 * here skips with that reason.
 *
 * Each test starts its own demo session from its own client address: the stack
 * trusts X-Forwarded-For (compose.e2e.yml), and the server allows a client a
 * few demo sessions an hour, so one address per project and test keeps a run
 * (and a retry) inside that limit. Documentation addresses, 198.51.100.0/24.
 *
 * Runs on chromium@1280, mobile-webkit@375 and tablet-webkit@656, with axe on
 * chromium only. Requires the real stack; skips locally when E2E_BASE_URL is
 * unset.
 */
import { expect, test, type Page } from '@playwright/test'

import { signIn } from './fixtures/auth'
import { expectNoAxeViolations } from './fixtures/households'
import { expectNoHorizontalOverflow, rectOf, viewportOf } from './fixtures/layout'
import { requireStack } from './fixtures/require-stack'

requireStack()

const BANNER = '[data-testid="demo-banner"]'
const BANNER_TEXT = 'Demo library. The documents are made up, and everything resets every night.'
const PROJECTS = ['chromium', 'mobile-webkit', 'tablet-webkit']

test.beforeEach(async ({ page, request }, info) => {
  const demo = await request.get('/api/auth/demo')
  const off =
    'GET /api/auth/demo answered 404: the stack needs LIBRARY_DEMO_ENABLED and `library demo setup` in the worker'
  // In CI the e2e job sets the demo up, so a 404 is a broken job, not a skip:
  // a skipped spec reports as a passing one (as requireStack does).
  if (demo.status() === 404 && process.env.CI) throw new Error(off)
  test.skip(demo.status() === 404, off)
  const host = 10 + PROJECTS.indexOf(info.project.name) * 60 + (info.line % 60)
  await page.setExtraHTTPHeaders({ 'X-Forwarded-For': `198.51.100.${host}` })
})

/** From a signed-out page, press "Try the demo" and wait for the demo's dashboard. */
async function tryTheDemo(page: Page): Promise<void> {
  await page.goto('/login')
  const button = page.locator('#try-demo')
  await expect(button).toBeVisible()
  await expect(button).toHaveText('Try the demo')
  await button.click()
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()
}

test('a signed-out visitor tries the demo and lands on its dashboard, with the banner', async ({ page }, info) => {
  await page.goto('/login')
  await expect(page.getByTestId('login-demo-hint')).toHaveText('A library of made-up documents. No account needed.')
  if (info.project.name === 'chromium') await expectNoAxeViolations(page, 'sign-in page with Try the demo')

  await tryTheDemo(page)

  const banner = page.locator(BANNER)
  await expect(banner).toBeVisible()
  await expect(banner).toHaveAttribute('role', 'note')
  await expect(banner).toHaveText(BANNER_TEXT)
  // The seeded made-up documents, not an empty household.
  // doc-card marks a document in every dashboard layout (.app-doc-card is the grid's only).
  await expect(page.getByTestId('doc-card').first()).toBeVisible()
  await expectNoHorizontalOverflow(page, 'demo dashboard')
  if (info.project.name === 'chromium') await expectNoAxeViolations(page, 'demo dashboard with the banner')
})

test('the demo offers no way to create a household, change a password or reach outside the app', async ({ page }, info) => {
  await tryTheDemo(page)

  await page.locator('#header-user-menu-button').click()
  await expect(page.locator('#header-user-menu-dropdown')).toBeVisible()
  await expect(page.locator('[data-testid="household-current"]')).toBeVisible()
  await expect(page.locator('[data-testid="household-create"]')).toHaveCount(0)
  await page.keyboard.press('Escape')

  await page.goto('/settings')
  await expect(page.locator('#settings-tab-account')).toBeVisible()
  await expect(page.locator(BANNER)).toBeVisible()
  await expect(page.locator('#settings-tab-notifications')).toHaveCount(0)
  await expect(page.locator('#settings-tab-connected-apps')).toHaveCount(0)
  await expect(page.locator('[data-testid="account-password-form"]')).toHaveCount(0)
  await expect(page.locator('[data-testid="account-delete"]')).toHaveCount(0)
  await expect(page.locator('[data-testid="account-email"]')).toBeVisible()
  if (info.project.name === 'chromium') await expectNoAxeViolations(page, 'demo settings')

  await page.goto('/households/new')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()

  await page.goto('/invite#token=e2e-placeholder-token')
  await expect(page).toHaveURL(/\/$/)
})

test('Ask leaves the banner out, so the composer stays inside the viewport', async ({ page }) => {
  await tryTheDemo(page)

  await page.goto('/ask/new')
  const composer = page.locator('[data-testid="ask-form"]')
  await expect(composer).toBeVisible()
  await expect(page.locator(BANNER)).toHaveCount(0)
  const rect = await rectOf(page, '[data-testid="ask-form"]')
  const viewport = await viewportOf(page)
  expect(rect.top, 'composer top inside the viewport').toBeGreaterThanOrEqual(0)
  expect(rect.bottom, `composer bottom ${rect.bottom} within ${viewport.height}px`).toBeLessThanOrEqual(viewport.height + 1)
})

test('a member who is not a demo account still sees Settings in full, and no banner', async ({ page }) => {
  await signIn(page)
  await expect(page.locator(BANNER)).toHaveCount(0)

  await page.goto('/settings')
  await expect(page.locator('#settings-tab-notifications')).toBeVisible()
  await expect(page.locator('#settings-tab-connected-apps')).toBeVisible()
  await expect(page.locator('[data-testid="account-password-form"]')).toBeVisible()
  await expect(page.locator('[data-testid="account-delete"]')).toBeVisible()
})
