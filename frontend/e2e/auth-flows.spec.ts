/**
 * A person's own account, end to end (docs/frontend.md, *The account pages*):
 * signing up and confirming the address from the mail, resetting a forgotten
 * password, and changing or deleting the account from Settings → Account.
 *
 * Mail lands in the stack's Mailpit sink (compose.e2e.yml), where
 * fixtures/mail.ts reads the links. The signup check is the real ALTCHA
 * widget solving the server's real challenge. Every address is
 * `…@example.com` with a per-run token, so the three projects never meet.
 *
 * Requires the real stack with signup on (compose.e2e.yml, ci.yml). Skips
 * locally when E2E_BASE_URL is unset.
 */
import { expect, test, type Page } from '@playwright/test'

import { fillSignIn } from './fixtures/auth'
import { linkFromMail } from './fixtures/mail'
import { requireStack } from './fixtures/require-stack'

requireStack()

// Each test is a different person on a different connection: the stack trusts
// X-Forwarded-For (compose.e2e.yml), so signup's per-client limit counts each
// test alone, never every test on the one machine. Documentation addresses
// (203.0.113.0/24), one per project and test.
const PROJECTS = ['chromium', 'mobile-webkit', 'tablet-webkit']

test.beforeEach(async ({ page }, info) => {
  const host = 10 + PROJECTS.indexOf(info.project.name) * 20 + info.line % 20
  await page.setExtraHTTPHeaders({ 'X-Forwarded-For': `203.0.113.${host}` })
})

interface Person {
  email: string
  name: string
  password: string
}

/**
 * A fresh person. The name is long on purpose: on a phone the app bar shows it
 * beside the page's <h1>, which must stay visible (the Documents heading
 * checks below fail on mobile-webkit if a long name squeezes it out).
 */
function newPerson(label: string): Person {
  const token = `${test.info().project.name.replace(/[^a-z]/g, '')}${Date.now().toString(36)}`
  return {
    email: `${label}-${token}@example.com`,
    name: `Person ${label} ${token}`,
    password: 'quiet lantern orchard pebble',
  }
}

/** Fill the signup form, let the check prove a person, and send it. */
async function signUp(page: Page, person: Person): Promise<void> {
  await page.goto('/signup')
  await expect(page.getByRole('heading', { name: 'Create an account' })).toBeVisible()
  await page.locator('#email').fill(person.email)
  await page.locator('#display-name').fill(person.name)
  await page.locator('#password').fill(person.password)
  await page.locator('#accept-terms').check()
  // The widget unchecks its box while it works, so click rather than check().
  await page.getByRole('checkbox', { name: 'I’m not a robot' }).click()
  await expect(page.getByText('Checked: you are a person')).toBeVisible({ timeout: 20_000 })
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()
}

/** Open the link from the confirmation mail; give the signup password if asked. */
async function confirmFromMail(page: Page, person: Person): Promise<void> {
  const link = await linkFromMail(person.email, 'Confirm your email address for Library', '/verify-email')
  await page.goto(link)
  const confirmed = page.getByRole('heading', { name: 'Address confirmed' })
  const asked = page.locator('#verify-password')
  await expect(confirmed.or(asked)).toBeVisible()
  if (await asked.isVisible()) {
    await asked.fill(person.password)
    await page.getByRole('button', { name: 'Confirm address' }).click()
  }
  await expect(confirmed).toBeVisible()
  // The spent token leaves the address bar.
  await expect(page).not.toHaveURL(/token=/)
}

async function signInAs(page: Page, login: string, password: string): Promise<void> {
  await page.goto('/login')
  await fillSignIn(page, login, password)
}

async function expectSignInRefused(page: Page, login: string, password: string): Promise<void> {
  await signInAs(page, login, password)
  await expect(page.getByRole('alert')).toContainText('Enter a correct email or username and password')
  await expect(page).toHaveURL(/\/login/)
}

async function openAccountTab(page: Page): Promise<void> {
  await page.goto('/settings')
  await expect(page.getByTestId('tab-account')).toBeVisible()
}

test('a new person signs up, confirms their address from the mail, and lands in a household of their own', async ({
  page,
}) => {
  const person = newPerson('signup')
  await signUp(page, person)
  await confirmFromMail(page, person)

  await signInAs(page, person.email, person.password)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()
  // A fresh household: nothing in it but the ways to start.
  await expect(page.getByTestId('empty-library')).toContainText('No documents yet')

  await openAccountTab(page)
  await expect(page.getByTestId('account-email')).toContainText(person.email)
  await expect(page.getByTestId('account-email-state')).toHaveText('Confirmed')
})

test('a forgotten password is reset from the mailed link in a signed-in browser, and only the new one signs in', async ({
  page,
}) => {
  const person = newPerson('reset')
  await signUp(page, person)
  await confirmFromMail(page, person)

  await page.goto('/login')
  await page.getByTestId('login-forgot').click()
  await expect(page.getByRole('heading', { name: 'Reset your password' })).toBeVisible()
  await page.locator('#email').fill(person.email)
  await page.getByRole('button', { name: 'Send the link' }).click()
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()

  // Signed in when the mail is opened: the reset signs out every session,
  // this browser's included.
  await signInAs(page, person.email, person.password)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()

  const link = await linkFromMail(person.email, 'Reset your Library password', '/reset-password')
  await page.goto(link)
  await expect(page.getByRole('heading', { name: 'Choose a new password' })).toBeVisible()
  const newPassword = 'copper meadow whistle harbour'
  await page.locator('#new-password').fill(newPassword)
  await page.getByRole('button', { name: 'Save the new password' }).click()
  await expect(page.getByRole('heading', { name: 'Password changed' })).toBeVisible()
  // The spent token leaves the address bar.
  await expect(page).not.toHaveURL(/token=/)

  // Sign in is a fresh page: the store forgets the revoked session, so it
  // stays on the sign-in form instead of carrying on to the dashboard.
  await page.getByTestId('sign-in-again').click()
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await expect(page).toHaveURL(/\/login$/)

  await expectSignInRefused(page, person.email, person.password)
  await signInAs(page, person.email, newPassword)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()
})

test('Settings → Account changes the password, then deletes the account, which can no longer sign in', async ({
  page,
}) => {
  const person = newPerson('account')
  await signUp(page, person)
  await confirmFromMail(page, person)
  await signInAs(page, person.email, person.password)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()

  await openAccountTab(page)
  const newPassword = 'velvet compass lantern drift'
  await page.locator('#current-password').fill(person.password)
  await page.locator('#account-new-password').fill(newPassword)
  await page.getByRole('button', { name: 'Change password' }).click()
  await expect(page.getByTestId('account-password-done')).toBeVisible()

  await page.locator('#delete-password').fill(newPassword)
  await page.getByTestId('account-delete-submit').click()
  const dialog = page.getByTestId('account-delete-dialog')
  await expect(dialog).toBeVisible()
  await dialog.getByTestId('confirm-accept').click()
  await expect(page).toHaveURL(/\/login/)

  await expectSignInRefused(page, person.email, newPassword)
})
