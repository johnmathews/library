/**
 * Signing in through the real form, shared by every spec.
 *
 * The stack's two seeded accounts (docs/testing.md): `e2e`, a member of
 * household 1, and `e2e-admin`, the operator and its owner. Either can be
 * overridden from the environment.
 */
import { expect, type Page } from '@playwright/test'

export const E2E_USERNAME = process.env.E2E_USERNAME ?? 'e2e'
export const E2E_PASSWORD = process.env.E2E_PASSWORD ?? 'e2e-password-123'
export const E2E_ADMIN_USERNAME = process.env.E2E_ADMIN_USERNAME ?? 'e2e-admin'
export const E2E_ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD ?? 'e2e-admin-password-123'

/**
 * Fill and submit the sign-in form, wherever it lands afterwards, without
 * loading a new page. It waits for `/login` first: the guard redirects there,
 * and the form remounts across that redirect, taking typed values with it, so
 * a fill that races it submits an empty form and never reaches the API.
 */
export async function fillSignIn(page: Page, username: string, password: string): Promise<void> {
  await expect(page).toHaveURL(/\/login/)
  await page.locator('#username').fill(username)
  await page.locator('#password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

/** Sign in from a fresh page and wait for the dashboard. */
export async function signIn(
  page: Page,
  username: string = E2E_USERNAME,
  password: string = E2E_PASSWORD,
): Promise<void> {
  await page.goto('/')
  await fillSignIn(page, username, password)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()
}
