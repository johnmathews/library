/**
 * W16 viewport regression spec, run by every project in the matrix
 * (chromium desktop, mobile-webkit 375px, tablet-webkit iPad portrait):
 *
 *   - no horizontal overflow on /login, / (documents) and /upload;
 *   - nor on the six signed-out account pages, or on Settings → Account with
 *     its delete question open (which must sit inside the viewport);
 *   - the Mosaic sidebar is reachable: translated offscreen behind the
 *     header hamburger below the Tailwind `lg` breakpoint (1024px), in
 *     flow above it;
 *   - the mobile project re-checks overflow at the 320px floor;
 *   - the chromium project re-checks at 1920×1080 that the wide-desktop
 *     content container (the max-w-[96rem] wrapper in DefaultLayout) is
 *     wider than 1100px without overflow, and that the dashboard grid
 *     reaches its 4-column wide layout;
 *   - the dashboard document grid (app-doc-grid, docs/frontend.md §1.2.6)
 *     renders the expected DEFAULT (Auto) column count per viewport: 2 at
 *     375px, 2 on iPad portrait (656px, tablet band) and 3 on the 1280px
 *     desktop — and, on chromium, that the per-machine "tiles per row"
 *     preference (localStorage `library:doc-grid-cols`, W6) overrides the
 *     desktop count when set.
 *
 * Same contract as library.spec.ts: requires the real stack and the `e2e`
 * user; gated by requireStack(): skips locally, fails in CI.
 */
import { expect, test, type Page } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import { expectNoHorizontalOverflow, gridColumnCount, pinDashboardLayout } from './fixtures/layout'
import { signIn } from './fixtures/auth'
import { expectInViewport } from './fixtures/households'

requireStack()

test('no horizontal overflow on login, documents and upload', async ({ page }) => {
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await expectNoHorizontalOverflow(page, '/login')

  await signIn(page) // lands on / (documents)
  await expectNoHorizontalOverflow(page, '/')

  await page.goto('/upload')
  await expect(page.getByRole('heading', { name: 'Upload documents' })).toBeVisible()
  await expectNoHorizontalOverflow(page, '/upload')
})

/** The signed-out account pages, each with what shows it has drawn. */
const ACCOUNT_PAGES: [path: string, ready: string][] = [
  ['/signup', '[data-testid="signup-form"]'],
  ['/verify-email', 'h1'],
  ['/forgot-password', '#email'],
  // A token (not a working one), so the form rather than the broken-link page.
  ['/reset-password#token=e2e-not-a-working-token', '#new-password'],
  ['/terms', 'h2'],
  ['/privacy', 'h2'],
]

test('no horizontal overflow on the account pages, or on Settings → Account with its delete question', async ({
  page,
}) => {
  for (const [path, ready] of ACCOUNT_PAGES) {
    await page.goto(path)
    await expect(page.locator(ready).first()).toBeVisible()
    await expectNoHorizontalOverflow(page, path)
  }

  await signIn(page)
  await page.goto('/settings')
  await expect(page.getByTestId('account-delete')).toBeVisible()
  await expectNoHorizontalOverflow(page, '/settings, Account')

  // The question only: it is cancelled, never answered, for the shared e2e user.
  await page.locator('#delete-password').fill('not-the-password')
  await page.getByTestId('account-delete-submit').click()
  const dialog = page.getByTestId('account-delete-dialog')
  await expect(dialog).toBeVisible()
  await expectInViewport(page, '[data-testid="account-delete-dialog"]', 'the delete question')
  await expectNoHorizontalOverflow(page, '/settings, Account, delete question open')
  await dialog.getByTestId('confirm-cancel').click()
  await expect(dialog).toBeHidden()
})

test('no horizontal overflow at the 320px floor', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'mobile-webkit', '320px floor is checked once, on the mobile project')
  await page.setViewportSize({ width: 320, height: 568 })

  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await expectNoHorizontalOverflow(page, '/login @320')

  await signIn(page)
  await expectNoHorizontalOverflow(page, '/ @320')

  await page.goto('/upload')
  await expect(page.getByRole('heading', { name: 'Upload documents' })).toBeVisible()
  await expectNoHorizontalOverflow(page, '/upload @320')
})

test('wide desktops get the widened content container', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'chromium', 'wide-desktop layout is checked once, on the desktop project')
  await page.setViewportSize({ width: 1920, height: 1080 })

  await pinDashboardLayout(page, 'tiles')
  await signIn(page) // lands on / (documents)
  // DefaultLayout wraps the routed view in a max-w-[96rem] container inside
  // <main class="grow">; measure that wrapper (main's first child element).
  const containerWidth = await page.evaluate(
    () =>
      document.querySelector('main')?.firstElementChild?.getBoundingClientRect()
        .width ?? 0,
  )
  expect(
    containerWidth,
    `at 1920px the main content container must exceed 1100px, got ${containerWidth}`,
  ).toBeGreaterThan(1100)
  await expectNoHorizontalOverflow(page, '/ @1920')

  // Above the 1400px app breakpoint the dashboard grid goes 4-up
  // (library.spec.ts ran first in this project, so documents exist). Wait for a
  // card before measuring — otherwise the grid may not have rendered yet on a
  // slow first attempt and gridColumnCount returns 0 (this was a CI flake the
  // retry masked). Mirrors the sibling per-viewport test below.
  await expect(page.locator('.app-doc-card').first()).toBeVisible()
  expect(await gridColumnCount(page)).toBe(4)
})

test('the dashboard grid has the expected column count per viewport', async ({
  page,
}, testInfo) => {
  await pinDashboardLayout(page, 'tiles')
  await signIn(page) // lands on / (documents)

  // library.spec.ts runs first within each project, so the library holds
  // at least the uploaded PDF fixture and the grid is present.
  const expected = {
    chromium: 3, // 1280px default viewport: desktop, below the 1400px wide breakpoint
    'mobile-webkit': 2, // 375px: phone band defaults to 2 columns (--doc-grid-cols-phone)
    'tablet-webkit': 2, // iPad (gen 11) portrait is 656px: tablet band (641–768px)
  }[testInfo.project.name]
  expect(expected, `unknown project ${testInfo.project.name}`).toBeDefined()

  await expect(page.locator('.app-doc-card').first()).toBeVisible()
  expect(await gridColumnCount(page)).toBe(expected)

  // The tiles-per-row control is desktop-only (below `lg` the grid is fixed):
  // visible on the desktop project, hidden on phone/tablet.
  const tilesControl = page.getByTestId('grid-cols-select')
  if (testInfo.project.name === 'chromium') {
    await expect(tilesControl).toBeVisible()
  } else {
    await expect(tilesControl).toBeHidden()
  }

  await expectNoHorizontalOverflow(page, `/ grid (${testInfo.project.name})`)
})

test('the tiles-per-row preference overrides the desktop column count', async ({
  page,
}, testInfo) => {
  test.skip(testInfo.project.name !== 'chromium', 'tiles-per-row override is checked once, on the desktop project')

  // Seed the per-machine preference before the app boots, then sign in.
  await page.goto('/login')
  await page.addInitScript(() => localStorage.setItem('library:doc-grid-cols', '5'))
  await pinDashboardLayout(page, 'tiles')
  await signIn(page) // lands on / (documents)

  await expect(page.locator('.app-doc-card').first()).toBeVisible()
  // 1280px desktop would default to 3; the stored preference forces 5.
  expect(await gridColumnCount(page)).toBe(5)
  await expectNoHorizontalOverflow(page, '/ grid (cols=5)')
})

/** Left edge x of #sidebar; negative when it is translated offscreen. */
async function sidebarLeftEdge(page: Page): Promise<number> {
  return page.locator('#sidebar').evaluate((el) => el.getBoundingClientRect().left)
}

test('the sidebar is reachable on every viewport', async ({ page }, testInfo) => {
  await signIn(page)

  // The header hamburger toggles the sidebar; it is rendered lg:hidden, so it
  // is present below the Tailwind lg breakpoint (1024px) and hidden above it.
  const hamburger = page.locator('button[aria-controls="sidebar"]')
  const uploadLink = page.getByTestId('sidebar-upload-link')

  if (testInfo.project.name === 'chromium') {
    // Desktop (1280px ≥ lg): sidebar sits in flow, no hamburger.
    await expect(hamburger).toBeHidden()
    expect(await sidebarLeftEdge(page), 'sidebar should be on-screen at lg+').toBeGreaterThanOrEqual(0)
  } else {
    // mobile-webkit (375px) and tablet-webkit (656px) are both below lg, so the
    // sidebar starts translated offscreen behind the hamburger.
    await expect(hamburger).toBeVisible()
    expect(await sidebarLeftEdge(page), 'sidebar should start offscreen below lg').toBeLessThan(0)
    // Toggling the hamburger slides the sidebar into view (translate-x-0).
    await hamburger.click()
    await expect(async () => {
      expect(await sidebarLeftEdge(page)).toBeGreaterThanOrEqual(0)
    }).toPass()
  }

  await uploadLink.click()
  await expect(page.getByRole('heading', { name: 'Upload documents' })).toBeVisible()
})
