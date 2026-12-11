/**
 * Accessibility gate for the design system (docs/brand.md): axe's WCAG 2 A/AA
 * rules on the main screens, in light and in dark.
 *
 * The design system's own gate (scripts/check_design_system.py) measures
 * contrast between token PAIRS. This measures what a screen actually paints,
 * which is where a role used on the wrong ground shows up.
 *
 * Two lessons from the design-system skill are kept:
 * - Controls animate colour; measuring right after a theme flip reads a
 *   half-way value, so each audit waits for transitions to settle.
 * - Dark mode is flipped on <html> (the `.dark` class tokens.css was generated
 *   for). The first test fails if flipping it changes nothing, so a "dark"
 *   audit can never silently re-run light.
 *
 * Runs on the chromium project only: axe's verdicts do not depend on the
 * engine, and the WebKit projects already cover layout.
 */
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import { signIn } from './fixtures/auth'

const SETTLE_MS = 600

const PAGES = [
  '/',
  '/ask',
  '/charts',
  '/upload',
  '/vocabulary',
  '/jobs',
  '/settings',
  '/household',
  '/household?tab=email-in',
]

/**
 * The pages a person reaches signed out, besides /login. Reset-password gets a
 * token (not a working one) so axe audits its form, not the broken-link page.
 */
const SIGNED_OUT = [
  '/signup',
  '/verify-email',
  '/forgot-password',
  '/reset-password#token=e2e-not-a-working-token',
  '/terms',
  '/privacy',
]

/** A page whose content loads after its heading: wait for that, not a placeholder. */
const READY: Record<string, string> = {
  // The documents-added card loads its counts after the heading: audit its
  // chart, legend and hidden table, not its loading line.
  '/charts': '[data-testid="documents-added-card"]:not([data-state="loading"])',
  // Settings opens on the Account tab.
  '/settings': '[data-testid="account-email"]',
  '/household': '[data-testid^="member-row-"]',
  '/household?tab=email-in': '[data-testid="email-in-address-card"]',
  '/signup': '[data-testid="signup-form"]',
  '/reset-password#token=e2e-not-a-working-token': '#new-password',
  '/terms': 'h2',
  '/privacy': 'h2',
}

requireStack()

test.beforeEach(({}, testInfo) => {
  test.skip(testInfo.project.name !== 'chromium', 'axe runs once, on chromium')
})

async function setTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await page.evaluate((on) => document.documentElement.classList.toggle('dark', on), theme === 'dark')
  await page.waitForTimeout(SETTLE_MS)
}

async function violations(page: Page): Promise<string[]> {
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa']).analyze()
  return violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`)
}

test('switching to dark changes the tokens (the .dark class matches tokens.css)', async ({ page }) => {
  await signIn(page)
  const canvas = () =>
    page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--canvas').trim())
  await setTheme(page, 'light')
  const light = await canvas()
  await setTheme(page, 'dark')
  expect(await canvas(), '--canvas is identical in both themes').not.toBe(light)
})

test('the sign-in page has no WCAG A/AA violations in light or dark', async ({ page }) => {
  await page.goto('/login')
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    expect(await violations(page), theme).toEqual([])
  }
})

async function auditBothThemes(page: Page, path: string): Promise<void> {
  // Not 'networkidle': the app holds a live /api/events stream open, so the
  // network never goes idle. Wait for the page's own heading instead.
  await expect(page.locator('h1').first()).toBeVisible()
  const ready = READY[path]
  if (ready) await expect(page.locator(ready).first()).toBeVisible()
  await page.waitForTimeout(SETTLE_MS)
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    expect(await violations(page), theme).toEqual([])
  }
}

for (const path of SIGNED_OUT) {
  test(`${path} (signed out) has no WCAG A/AA violations in light or dark`, async ({ page }) => {
    await page.goto(path)
    await auditBothThemes(page, path)
  })
}

// /verify-email asks for the signup password only after the server answers
// 403 for the link alone; a made-up token gets a 400 and the broken-link page.
// Answer for the server so axe audits the password step itself.
test('/verify-email\'s password step (signed out) has no WCAG A/AA violations in light or dark', async ({ page }) => {
  await page.route('**/api/auth/verify-email', (route) =>
    route.fulfill({
      status: 403,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Enter the password chosen at signup to confirm this address.' }),
    }),
  )
  await page.goto('/verify-email#token=e2e-password-step')
  await expect(page.locator('#verify-password')).toBeVisible()
  await auditBothThemes(page, '/verify-email#token=e2e-password-step')
})

for (const path of PAGES) {
  test(`${path} has no WCAG A/AA violations in light or dark`, async ({ page }) => {
    await signIn(page)
    await page.goto(path)
    await auditBothThemes(page, path)
  })
}

// The document page: the hero (title, summary, property list, stamp line) and
// the Actions card's caution and danger buttons, whose tints were picked for
// contrast on the card (mockup 261211-document-detail, option B). A note is
// seeded so the page needs no OCR or extraction to finish first.
test('a document page has no WCAG A/AA violations in light or dark', async ({ page }) => {
  await signIn(page)
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  const response = await page.request.post('/api/notes', {
    headers: { 'X-CSRF-Token': csrf?.value ?? '' },
    data: { title: 'a11y fixture — document page', body_markdown: 'A short note for the accessibility audit.' },
  })
  expect(response.status(), 'seeding the note failed').toBe(201)
  const { id } = (await response.json()) as { id: number }

  await page.goto(`/documents/${id}`)
  await expect(page.getByTestId('document-stamp')).toBeVisible()
  await expect(page.getByTestId('rerun-extraction')).toBeVisible()
  await expect(page.getByTestId('delete-link')).toBeVisible()
  await auditBothThemes(page, '/documents/:id')
})

// axe does not judge focus visibility, and the @tailwindcss/forms plugin once
// hid the ring on every select and textarea (its rule outranked ours at equal
// specificity). Tab onto a real select and measure the ring a keyboard user sees.
test('keyboard focus on a select shows the focus ring', async ({ page }) => {
  await signIn(page)
  await page.goto('/jobs')
  await expect(page.locator('h1').first()).toBeVisible()
  let tag = ''
  for (let i = 0; i < 40 && tag !== 'SELECT'; i++) {
    await page.keyboard.press('Tab')
    tag = await page.evaluate(() => document.activeElement?.tagName ?? '')
  }
  expect(tag, 'no select reachable by Tab on /jobs').toBe('SELECT')
  await page.waitForTimeout(SETTLE_MS)
  const ring = await page.evaluate(() => {
    const s = getComputedStyle(document.activeElement as Element)
    return { style: s.outlineStyle, width: s.outlineWidth, colour: s.outlineColor }
  })
  expect(ring.style).toBe('solid')
  expect(ring.width).toBe('2px')
  expect(ring.colour).not.toMatch(/rgba\(0, 0, 0, 0\)|transparent/)
})
