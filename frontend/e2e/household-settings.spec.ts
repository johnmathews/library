/**
 * The household page and the way into a first household (W35; mockup
 * 261203-household-settings, decided 1A and 2A).
 *
 *  - A member sees the read-only tabs: Members (no role controls), AI usage
 *    and Email triage, and no Rename.
 *  - Someone in no household is sent to create one. Its dashboard is empty
 *    and offers the ways in. Its owner, who is not the operator, has the
 *    Household page with every tab and no Admin link.
 *
 * Every page is checked for sideways scroll on each project (the phone one is
 * 375px wide) and with axe on chromium. Setup goes through the API as the
 * operator (`e2e-admin`), with a per-run token in every name.
 *
 * Requires the real stack, the `e2e` member and the `e2e-admin` operator
 * (ci.yml). Skips locally when E2E_BASE_URL is unset.
 */
import { expect, test, type Page } from '@playwright/test'

import { expectNoAxeViolations, signInApi } from './fixtures/households'
import { expectNoHorizontalOverflow } from './fixtures/layout'
import { requireStack } from './fixtures/require-stack'

const BASE_URL = requireStack()
const MEMBER_USERNAME = process.env.E2E_USERNAME ?? 'e2e'
const MEMBER_PASSWORD = process.env.E2E_PASSWORD ?? 'e2e-password-123'
const ADMIN_USERNAME = process.env.E2E_ADMIN_USERNAME ?? 'e2e-admin'
const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD ?? 'e2e-admin-password-123'
const PASSWORD = 'household-settings-password-123'

async function signIn(page: Page, username: string, password: string): Promise<void> {
  await page.goto('/login')
  await page.locator('#username').fill(username)
  await page.locator('#password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

async function checkPage(page: Page, label: string, chromium: boolean): Promise<void> {
  await expectNoHorizontalOverflow(page, label)
  if (chromium) await expectNoAxeViolations(page, label)
}

const tabLabels = (page: Page) => page.locator('#household-page [role="tab"]').allInnerTexts()

/**
 * Each tab loads when it first shows. Checks of what a tab holds, and the
 * axe and width scans, wait for the loaded state, never a placeholder.
 */
async function membersLoaded(page: Page): Promise<void> {
  await expect(
    page.locator('[data-testid^="member-row-"]').filter({ hasText: '· you' }),
    'your own row in Members',
  ).toBeVisible()
}

async function emailTriageLoaded(page: Page): Promise<void> {
  await expect(
    page.getByTestId('email-triage-config').or(page.getByTestId('email-triage-unconfigured')),
  ).toBeVisible()
}

test('a member sees the household\'s read-only tabs, and no Rename', async ({ page }, testInfo) => {
  const chromium = testInfo.project.name === 'chromium'
  await signIn(page, MEMBER_USERNAME, MEMBER_PASSWORD)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()

  await page.goto('/household')
  await membersLoaded(page)
  expect((await tabLabels(page)).map((t) => t.trim())).toEqual(['Members', 'AI usage', 'Email triage'])
  await expect(page.getByTestId('household-rename')).toHaveCount(0)
  // Read-only, checked on the loaded list: no role select and no Remove on any row.
  await expect(page.locator('#household-panel-members select')).toHaveCount(0)
  await expect(page.locator('[data-testid^="member-remove-"]')).toHaveCount(0)
  await checkPage(page, 'household page, Members, as a member', chromium)

  await page.getByTestId('household-tab-ai-usage-btn').click()
  await expect(page.getByTestId('ai-usage-spent')).toBeVisible()
  await checkPage(page, 'household page, AI usage, as a member', chromium)

  await page.getByTestId('household-tab-email-triage-btn').click()
  await emailTriageLoaded(page)
  await checkPage(page, 'household page, Email triage, as a member', chromium)
})

test('someone in no household creates one: an empty dashboard with ways in, a household page, and no Admin', async ({
  page,
}, testInfo) => {
  const chromium = testInfo.project.name === 'chromium'
  const token = `${testInfo.project.name.replace(/[^a-z]/g, '')}${Date.now().toString(36)}`
  const username = `hset-${token}`
  const householdName = `Home ${token}`

  // A person who joined household 1, then left it: in no household now.
  const admin = await signInApi(BASE_URL, ADMIN_USERNAME, ADMIN_PASSWORD)
  const made = await admin.post<{ household_id: number }>('/api/admin/users', {
    username,
    password: PASSWORD,
    display_name: `Founder ${token}`,
    household_id: 1,
    role: 'member',
  })
  await admin.dispose()
  const founder = await signInApi(BASE_URL, username, PASSWORD)
  await founder.post('/api/household/leave', { household_id: made.household_id })
  await founder.dispose()

  await signIn(page, username, PASSWORD)
  await expect(page).toHaveURL(/\/households\/new$/)
  await expect(page.getByRole('heading', { name: 'Create your household' })).toBeVisible()
  await checkPage(page, 'create your household', chromium)

  await page.getByTestId('new-household-name').fill(householdName)
  await page.getByTestId('new-household-submit').click()

  // A fresh household: the empty dashboard offers Upload and Invite someone.
  const empty = page.getByTestId('empty-library')
  await expect(empty).toBeVisible()
  await expect(empty).toContainText('No documents yet. Here are two ways to start.')
  await expect(empty.getByTestId('start-upload')).toBeVisible()
  await expect(empty.getByTestId('start-invite')).toBeVisible()
  await checkPage(page, 'empty dashboard', chromium)

  // The owner is not the operator: no Admin link, and /admin sends them home.
  // The Household link is checked first, so the sidebar is known to be there.
  await expect(page.getByTestId('sidebar-household-link')).toHaveCount(1)
  await expect(page.getByTestId('sidebar-admin-link')).toHaveCount(0)
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/(\?|$)/)

  // Invite someone opens the household page on its Invites tab.
  await page.getByTestId('start-invite').getByRole('link').click()
  await expect(page).toHaveURL(/\/household\?tab=invites$/)
  await expect(page.getByTestId('household-name')).toHaveText(householdName)
  await expect(page.getByTestId('household-tab-invites-btn')).toHaveAttribute('aria-selected', 'true')
  // A new household has no invites waiting: the loaded list says so.
  await expect(page.getByTestId('invites-empty')).toBeVisible()
  expect((await tabLabels(page)).map((t) => t.trim())).toEqual([
    'Members',
    'Invites',
    'AI usage',
    'Email triage',
    'Taxonomy',
    'Export and delete',
  ])
  await checkPage(page, 'household page, Invites, as owner', chromium)

  await page.getByTestId('household-tab-members-btn').click()
  await membersLoaded(page)
  await checkPage(page, 'household page, Members, as owner', chromium)

  await page.getByTestId('household-tab-export-btn').click()
  await expect(page.getByTestId('export-loading')).toHaveCount(0)
  await expect(page.getByTestId('export-start')).toBeEnabled()
  await checkPage(page, 'household page, Export and delete, as owner', chromium)
})
