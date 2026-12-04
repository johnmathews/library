/**
 * The household page and the way into a first household (W35; mockup
 * 261203-household-settings, decided 1A and 2A).
 *
 *  - A member sees the read-only tabs: Members (no role controls), AI usage,
 *    Storage and Email triage, and no Rename and no PDF passwords.
 *  - Someone in no household is sent to create one. Its dashboard is empty
 *    and offers the ways in. Its owner, who is not the operator, has the
 *    Household page with every tab and no Admin link.
 *  - An owner sees the household's storage in figures, and saves two PDF
 *    passwords (the page then says 2, and shows none of them), then clears
 *    them.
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
import {
  E2E_ADMIN_PASSWORD as ADMIN_PASSWORD,
  E2E_ADMIN_USERNAME as ADMIN_USERNAME,
  E2E_PASSWORD as MEMBER_PASSWORD,
  E2E_USERNAME as MEMBER_USERNAME,
  fillSignIn,
} from './fixtures/auth'

const BASE_URL = requireStack()
const PASSWORD = 'household-settings-password-123'

/** Sign in wherever it lands: a person in no household lands on /households/new. */
async function signIn(page: Page, username: string, password: string): Promise<void> {
  await page.goto('/login')
  await fillSignIn(page, username, password)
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

/** The e2e stack sets mail-in up (compose.e2e.yml), so the tab has an address. */
async function emailInLoaded(page: Page): Promise<void> {
  await expect(page.getByTestId('email-in-address')).toHaveValue(/@example\.com$/)
}

/** Storage in figures: "0 bytes of 5 GB used", "2,140 documents". */
async function storageLoaded(page: Page): Promise<void> {
  await expect(page.getByTestId('storage-bytes-summary')).toHaveText(/^\d[\d.,]* (bytes?|KB|MB|GB|TB)( of .+)? used$/)
  await expect(page.getByTestId('storage-documents-summary')).toHaveText(/^\d[\d,]*( of [\d,]+)? documents?$/)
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
  expect((await tabLabels(page)).map((t) => t.trim())).toEqual([
    'Members',
    'Email-in',
    'AI usage',
    'Storage',
    'Email triage',
  ])
  await expect(page.getByTestId('household-rename')).toHaveCount(0)
  await expect(page.getByTestId('household-tab-pdf-passwords-btn')).toHaveCount(0)
  // Read-only, checked on the loaded list: no role select and no Remove on any row.
  await expect(page.locator('#household-panel-members select')).toHaveCount(0)
  await expect(page.locator('[data-testid^="member-remove-"]')).toHaveCount(0)
  await checkPage(page, 'household page, Members, as a member', chromium)

  // Email-in: a member sees the address and the list, and changes neither.
  await page.getByTestId('household-tab-email-in-btn').click()
  await emailInLoaded(page)
  await expect(page.getByTestId('email-in-senders-card')).toContainText('Only an admin or an owner can change these.')
  await expect(page.getByTestId('email-in-rotate')).toHaveCount(0)
  await expect(page.getByTestId('email-in-add-form')).toHaveCount(0)
  await checkPage(page, 'household page, Email-in, as a member', chromium)

  await page.getByTestId('household-tab-ai-usage-btn').click()
  await expect(page.getByTestId('ai-usage-spent')).toBeVisible()
  await checkPage(page, 'household page, AI usage, as a member', chromium)

  // Storage: the figures, and nothing to change.
  await page.getByTestId('household-tab-storage-btn').click()
  await storageLoaded(page)
  await expect(page.locator('#household-panel-storage input')).toHaveCount(0)
  await checkPage(page, 'household page, Storage, as a member', chromium)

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

  // A fresh household: the empty dashboard offers Upload, Forward mail (mail-in
  // is set up on this stack) and Invite someone.
  const empty = page.getByTestId('empty-library')
  await expect(empty).toBeVisible()
  await expect(empty.getByTestId('start-upload')).toBeVisible()
  await expect(empty.getByTestId('start-forward')).toBeVisible()
  await expect(empty.getByTestId('start-invite')).toBeVisible()
  await expect(empty).toContainText('No documents yet. Here are three ways to start.')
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
    'Email-in',
    'AI usage',
    'Storage',
    'Email triage',
    'PDF passwords',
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

  // Forward mail opens the household's Email-in tab, with its own address.
  await page.goto('/')
  await page.getByTestId('start-forward').getByRole('link').click()
  await expect(page).toHaveURL(/\/household\?tab=email-in$/)
  await emailInLoaded(page)
  await expect(page.getByTestId('email-in-senders-empty')).toBeVisible()
  await checkPage(page, 'household page, Email-in, as owner', chromium)

  // A sender is added (case folded by the server), survives a reload, and goes.
  const sender = `post-${token}@example.com`
  await page.locator('#email-in-sender').fill(`Post-${token}@Example.com`)
  await page.getByTestId('email-in-add').click()
  await expect(page.getByTestId(`email-in-sender-row-${sender}`)).toBeVisible()
  await expect(page.getByTestId('email-in-count')).toHaveText('1 of 100 senders')
  await page.reload()
  await expect(page.getByTestId(`email-in-sender-row-${sender}`)).toBeVisible()
  await page.getByTestId(`email-in-remove-${sender}`).click()
  await expect(page.getByTestId('email-in-senders-empty')).toBeVisible()

  // A new address: the old one keeps working for a while, and the page says until when.
  const before = await page.getByTestId('email-in-address').inputValue()
  await page.getByTestId('email-in-rotate').click()
  const dialog = page.getByTestId('email-in-rotate-dialog')
  await expect(dialog).toContainText(`Get a new address for ${householdName}?`)
  await dialog.getByTestId('confirm-accept').click()
  await expect(page.getByTestId('email-in-address')).not.toHaveValue(before)
  await emailInLoaded(page)
  await expect(page.getByTestId('email-in-grace')).toContainText('The old address keeps working until')
  await checkPage(page, 'household page, Email-in after a new address, as owner', chromium)
})

test('an owner sees the storage, saves two PDF passwords, and clears them', async ({ page }, testInfo) => {
  const chromium = testInfo.project.name === 'chromium'
  const token = `${testInfo.project.name.replace(/[^a-z]/g, '')}${Date.now().toString(36)}`
  const username = `hpdf-${token}`

  // An owner of a household of their own, so the passwords touch no other spec.
  const admin = await signInApi(BASE_URL, ADMIN_USERNAME, ADMIN_PASSWORD)
  await admin.post('/api/admin/users', {
    username,
    password: PASSWORD,
    display_name: `Owner ${token}`,
    new_household_name: `Passwords ${token}`,
  })
  await admin.dispose()

  await signIn(page, username, PASSWORD)
  await expect(page.getByTestId('empty-library')).toBeVisible()

  await page.goto('/household?tab=storage')
  await expect(page.getByTestId('household-tab-storage-btn')).toHaveAttribute('aria-selected', 'true')
  await storageLoaded(page)
  // A new household holds nothing yet.
  await expect(page.getByTestId('storage-documents-summary')).toHaveText(/^0( of [\d,]+)? documents$/)
  await checkPage(page, 'household page, Storage, as owner', chromium)

  await page.getByTestId('household-tab-pdf-passwords-btn').click()
  const count = page.getByTestId('pdf-passwords-count')
  await expect(count).toHaveText('No passwords saved.')
  await expect(page.getByTestId('pdf-passwords-replace-warning')).toHaveCount(0)
  await checkPage(page, 'household page, PDF passwords, as owner', chromium)

  // Two passwords, saved: the count says 2 and the fields are empty again.
  await page.getByTestId('pdf-password-input-0').fill(`first-${token}`)
  await page.getByTestId('pdf-passwords-add-row').click()
  await page.getByTestId('pdf-password-input-1').fill(`second-${token}`)
  await page.getByTestId('pdf-passwords-save').click()
  await expect(count).toHaveText('2 passwords saved.')
  await expect(page.getByTestId('pdf-password-input-0')).toHaveValue('')
  await expect(page.getByTestId('pdf-password-input-1')).toHaveCount(0)

  // The count survives a fresh page (opened on its tab by link), and saving
  // again now says it replaces them.
  await page.goto('/household?tab=pdf-passwords')
  await expect(count).toHaveText('2 passwords saved.')
  await expect(page.getByTestId('pdf-passwords-replace-warning')).toContainText('replaces all 2 saved passwords')
  await checkPage(page, 'household page, PDF passwords with two saved, as owner', chromium)

  // Clear asks first, then the list is empty.
  await page.getByTestId('pdf-passwords-clear').click()
  const dialog = page.getByTestId('pdf-passwords-clear-dialog')
  await expect(dialog).toContainText('Clear all 2 PDF passwords?')
  await dialog.getByTestId('confirm-accept').click()
  await expect(count).toHaveText('No passwords saved.')
  await expect(page.getByTestId('pdf-passwords-clear')).toHaveCount(0)
})
