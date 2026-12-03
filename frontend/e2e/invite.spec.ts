/**
 * An invite link, end to end (W35; docs/api.md §1.26.3).
 *
 * A second person opens the link signed out, signs in, and lands back on the
 * invite with its token. They join, the page loads fresh in the inviting
 * household, and only that household's note shows: the note from their own
 * household is gone. The same link then no longer works: the page says so,
 * and the API answers 410.
 *
 * The invite page is checked for sideways scroll on each project (the phone
 * one is 375px wide) and with axe on chromium. Setup goes through the API as
 * the operator (`e2e-admin`), with a per-run token in every name.
 *
 * Requires the real stack and the `e2e-admin` operator (ci.yml). Skips
 * locally when E2E_BASE_URL is unset.
 */
import { expect, test, type Page } from '@playwright/test'

import { expectNoAxeViolations, signInApi } from './fixtures/households'
import { expectNoHorizontalOverflow } from './fixtures/layout'
import { requireStack } from './fixtures/require-stack'

const BASE_URL = requireStack()
const ADMIN_USERNAME = process.env.E2E_ADMIN_USERNAME ?? 'e2e-admin'
const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD ?? 'e2e-admin-password-123'
const PASSWORD = 'invite-password-123'

async function fillSignIn(page: Page, username: string): Promise<void> {
  await expect(page).toHaveURL(/\/login/)
  await page.locator('#username').fill(username)
  await page.locator('#password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

test('a second person joins through an invite link, and sees only the inviting household', async ({
  page,
}, testInfo) => {
  const chromium = testInfo.project.name === 'chromium'
  const token = `${testInfo.project.name.replace(/[^a-z]/g, '')}${Date.now().toString(36)}`
  const garden = `Garden ${token}`
  const ownerName = `inv-owner-${token}`
  const inviteeName = `inv-guest-${token}`
  const gardenNote = `Note garden${token}`
  const cabinNote = `Note cabin${token}`

  // Two people, each in a household of their own with a note in it.
  const admin = await signInApi(BASE_URL, ADMIN_USERNAME, ADMIN_PASSWORD)
  for (const [username, household] of [
    [ownerName, garden],
    [inviteeName, `Cabin ${token}`],
  ]) {
    await admin.post('/api/admin/users', {
      username,
      password: PASSWORD,
      display_name: `Person ${username}`,
      new_household_name: household,
    })
  }
  await admin.dispose()
  const owner = await signInApi(BASE_URL, ownerName, PASSWORD)
  await owner.post('/api/notes', { title: gardenNote, body_markdown: 'Planted for the invite spec.' })
  const invite = await owner.post<{ url: string }>('/api/household/invites', {
    email: `guest-${token}@example.com`,
    role: 'member',
  })
  await owner.dispose()
  const invitee = await signInApi(BASE_URL, inviteeName, PASSWORD)
  await invitee.post('/api/notes', { title: cabinNote, body_markdown: 'Planted for the invite spec.' })
  await invitee.dispose()

  // The server's link may be whole or a path; open it on this stack.
  const link = new URL(invite.url, BASE_URL)
  const path = `${link.pathname}${link.hash}`
  expect(path).toMatch(/^\/invite#token=/)

  // Signed out: the token never enters a URL a server sees (the sign-in
  // page's query, a Referer); it waits in this tab's storage, and the
  // invite page reads it back after sign-in.
  const tokenValue = new URLSearchParams(link.hash.slice(1)).get('token')!
  await page.goto(path)
  await expect(page).toHaveURL(/\/login\?redirect=(%2F|\/)invite$/)
  expect(page.url()).not.toContain(tokenValue)
  await fillSignIn(page, inviteeName)
  await expect(page).toHaveURL(/\/invite$/)
  await expect(page.getByRole('heading', { name: `Join ${garden}?` })).toBeVisible()
  await expect(page.getByTestId('invite-signed-in-as')).toContainText(inviteeName)
  await expectNoHorizontalOverflow(page, 'invite page')
  if (chromium) await expectNoAxeViolations(page, 'invite page')

  await page.getByTestId('invite-join').click()

  // A fresh page in Garden: its note shows, Cabin's does not.
  await expect(page).toHaveURL(/\/(\?|$)/)
  const dashboard = page.locator('#app-page')
  await expect(dashboard.getByText(gardenNote)).toBeVisible()
  await expect(dashboard.getByText(cabinNote)).toHaveCount(0)
  await page.locator('#header-user-menu-button').click()
  await expect(page.getByTestId('household-current')).toContainText(garden)

  // The link is spent: the page says so, and the API answers 410.
  await page.goto(path)
  await expect(page.getByRole('heading', { name: 'This invite link no longer works' })).toBeVisible()
  await expectNoHorizontalOverflow(page, 'spent invite page')
  if (chromium) await expectNoAxeViolations(page, 'spent invite page')
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  const preview = await page.request.post('/api/invites/preview', {
    headers: { 'X-CSRF-Token': csrf?.value ?? '' },
    data: { token: tokenValue },
  })
  expect(preview.status()).toBe(410)
})
