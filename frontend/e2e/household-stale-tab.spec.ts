/**
 * A write from a page that still shows another household is refused, and the
 * page moves to the household the session now works in (docs/api.md, the
 * expected-household header; docs/frontend.md, *Writes from a stale tab*).
 *
 * A person in two households has a note typed in Alpha. Their session is
 * switched to Beta behind the page's back (a request on the same session,
 * the way a tab that never hears of the switch would be), then they press
 * Save. The server refuses the write before doing anything (409,
 * `household_changed`); the page loads fresh on the dashboard in Beta; and
 * the note is in neither household.
 *
 * Setup goes through the API as the operator (`e2e-admin`), with a per-run
 * token in every name. Requires the real stack (ci.yml); skips locally when
 * E2E_BASE_URL is unset.
 *
 * Skipped until this branch is rebased onto the backend that refuses such a
 * write: the page already sends the header, but the server on this branch
 * does not check it yet. It passed 6/6 on all three projects against that
 * backend, and failed with the header taken out.
 */
import { expect, test } from '@playwright/test'

import { E2E_ADMIN_PASSWORD as ADMIN_PASSWORD, E2E_ADMIN_USERNAME as ADMIN_USERNAME, fillSignIn } from './fixtures/auth'
import { signInApi } from './fixtures/households'
import { requireStack } from './fixtures/require-stack'

const BASE_URL = requireStack()
const PASSWORD = 'stale-tab-password-123'

test('a write from a tab that still shows another household is refused, and the tab moves to the new one', async ({
  page,
}, testInfo) => {
  test.skip(
    true,
    'Waits for the rebase onto the backend that refuses a write naming another household (409 household_changed); remove this skip at that rebase.',
  )
  const token = `${testInfo.project.name.replace(/[^a-z]/g, '')}${Date.now().toString(36)}`
  const username = `stale-${token}`
  const alphaName = `Alpha ${token}`
  const betaName = `Beta ${token}`
  const marker = `stalenote${token}`

  const admin = await signInApi(BASE_URL, ADMIN_USERNAME, ADMIN_PASSWORD)
  const made = await admin.post<{ household_id: number }>('/api/admin/users', {
    username,
    password: PASSWORD,
    display_name: `Stale ${token}`,
    new_household_name: alphaName,
  })
  await admin.dispose()
  const setup = await signInApi(BASE_URL, username, PASSWORD)
  const beta = await setup.post<{ id: number }>('/api/households', { name: betaName })
  await setup.dispose()

  await page.goto('/login')
  await fillSignIn(page, username, PASSWORD)
  // Two households and a new session: the person chooses one first.
  await expect(page).toHaveURL(/\/households\/choose/)
  await page.getByTestId(`household-option-${made.household_id}`).click()
  await expect(page).not.toHaveURL(/\/households\/choose/)
  await page.locator('#header-user-menu-button').click()
  await expect(page.getByTestId('household-current')).toContainText(alphaName)
  await page.keyboard.press('Escape')

  await page.goto('/notes/new')
  await page.locator('#note-body').fill(`# Note ${marker}\n\nTyped while the page showed ${alphaName}.`)
  // A value in the page's memory: gone after a fresh page load, kept by a
  // router navigation, so it tells the two apart.
  await page.evaluate(() => {
    ;(window as unknown as { __staleProbe?: boolean }).__staleProbe = true
  })

  // The same session moves to Beta; this page is not told.
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')?.value ?? ''
  const switched = await page.request.post('/api/auth/active-household', {
    headers: { 'X-CSRF-Token': csrf },
    data: { household_id: beta.id },
  })
  expect(switched.ok(), `switch the session: ${switched.status()}`).toBe(true)

  // Read the answer on its way to the page: the page reloads at once, and a
  // reloaded page's response bodies are gone.
  const seen: { expected?: string; status?: number; code?: string }[] = []
  await page.route('**/api/notes', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    const answer = await route.fetch()
    const body = (await answer.json().catch(() => ({}))) as { code?: string }
    seen.push({
      expected: route.request().headers()['x-library-expected-household'],
      status: answer.status(),
      code: body.code,
    })
    await route.fulfill({ response: answer })
  })
  await page.locator('#note-save').click()
  await expect.poll(() => seen.length).toBe(1)
  expect(seen[0]).toEqual({ expected: String(made.household_id), status: 409, code: 'household_changed' })

  // A fresh page on the dashboard, working in Beta.
  await expect(page).toHaveURL(/\/(\?|$)/)
  await expect(page.locator('#app-page')).toBeVisible()
  const probe = await page.evaluate(() => (window as unknown as { __staleProbe?: boolean }).__staleProbe)
  expect(probe, 'the page was loaded fresh').toBeUndefined()
  await page.locator('#header-user-menu-button').click()
  await expect(page.getByTestId('household-current')).toContainText(betaName)

  // The note was written nowhere.
  const check = await signInApi(BASE_URL, username, PASSWORD)
  for (const [id, name] of [
    [made.household_id, alphaName],
    [beta.id, betaName],
  ] as const) {
    await check.post('/api/auth/active-household', { household_id: id })
    const list = await check.get<{ items: { title: string | null }[] }>('/api/documents?limit=100')
    expect(
      list.items.filter((d) => d.title?.includes(marker)),
      `no note in ${name}`,
    ).toHaveLength(0)
  }
  await check.dispose()
})
