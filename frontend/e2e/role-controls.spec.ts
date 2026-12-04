/**
 * The vocabulary page shows each household role only the controls it may use
 * (issue #267; the rules are src/library/auth/route_policy.py):
 *
 *  - A viewer reads facets, senders and suggestions and sees no control to
 *    create, rename, alias, merge, delete, colour, accept or dismiss; the merge
 *    page offers no Apply.
 *  - A member creates facets and values, sets a sender's colour, and accepts
 *    or dismisses a suggestion, but sees no rename, alias, merge, delete or
 *    colour control on a facet value (those are an admin's or an owner's); the
 *    merge page offers no Apply.
 *
 * Every role-hidden control is left out of the DOM (`v-if`), so absence is
 * asserted with `toHaveCount(0)` over the whole page, hidden tabs included.
 *
 * Setup goes through the API as the operator (`e2e-admin`, owner of household
 * 1), as household-settings.spec.ts does: a facet with one value and a sender,
 * named with a per-run token, and a viewer made in household 1. The member is
 * the stack's `e2e` user. The stack has no labeller model, so its suggestion
 * queue is empty: the queue's GET is answered with one invented suggestion,
 * enough to show (or not) the controls on a row. Every name here is an
 * invented placeholder (this repo is public).
 *
 * Runs on chromium@1280, mobile-webkit@375 and tablet-webkit@656, with axe on
 * chromium only. Requires the real stack; skips locally when E2E_BASE_URL is
 * unset.
 */
import { expect, request, test, type Page } from '@playwright/test'

import { expectNoAxeViolations, signInApi } from './fixtures/households'
import { requireStack } from './fixtures/require-stack'
import {
  E2E_ADMIN_PASSWORD as ADMIN_PASSWORD,
  E2E_ADMIN_USERNAME as ADMIN_USERNAME,
  E2E_PASSWORD as MEMBER_PASSWORD,
  E2E_USERNAME as MEMBER_USERNAME,
  signIn,
} from './fixtures/auth'

const BASE_URL = requireStack()
const PASSWORD = 'role-controls-password-123'
const READONLY = 'Only a member, an admin or an owner can change these.'

interface Fixture {
  facetKey: string
  valueKey: string
  senderId: number
  senderName: string
}

/** A run-unique facet with one value, and a sender, in household 1. */
async function seed(run: string): Promise<Fixture> {
  const facetKey = `e2e-roles-${run}`
  const valueKey = `alpha-${run}`
  const senderName = `Role Widget ${run}`
  const admin = await signInApi(BASE_URL, ADMIN_USERNAME, ADMIN_PASSWORD)
  await admin.post('/api/facets', { key: facetKey, label: `Role Widgets ${run}`, ordinal: 0 })
  await admin.post(`/api/facets/${facetKey}/values`, { key: valueKey, label: `Alpha Widget ${run}` })
  const sender = await admin.post<{ id: number }>('/api/admin/senders', { name: senderName })
  await admin.dispose()
  return { facetKey, valueKey, senderId: sender.id, senderName }
}

/** Remove what `seed` made (the facet itself has no delete route, as in vocabulary.spec.ts). */
async function cleanUp(f: Fixture): Promise<void> {
  const ctx = await request.newContext({ baseURL: BASE_URL })
  const login = await ctx.post('/api/auth/login', { data: { username: ADMIN_USERNAME, password: ADMIN_PASSWORD } })
  expect(login.ok(), `sign in as ${ADMIN_USERNAME}: ${login.status()}`).toBe(true)
  const csrf = (await ctx.storageState()).cookies.find((c) => c.name === 'library_csrftoken')?.value ?? ''
  for (const path of [`/api/facets/${f.facetKey}/values/${f.valueKey}`, `/api/admin/senders/${f.senderId}`]) {
    const res = await ctx.delete(path, { headers: { 'X-CSRF-Token': csrf } })
    expect([200, 204], `DELETE ${path}: ${res.status()}`).toContain(res.status())
  }
  await ctx.dispose()
}

/** The suggestion queue's GET answers one invented suggestion on the run's facet. */
async function stageSuggestion(page: Page, f: Fixture): Promise<number> {
  const id = 990_001
  await page.route('**/api/facet-suggestions', (route) =>
    route.request().method() === 'GET'
      ? route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            suggestions: [
              { id, facet: f.facetKey, suggested_label: 'Widget Suggestion', reason: null, document_id: 1 },
            ],
          }),
        })
      : route.continue(),
  )
  return id
}

/**
 * No control of these kinds anywhere on the vocabulary page, the hidden tabs
 * included (scoped to the page, so nothing in the app's header or sidebar can match).
 */
async function expectNone(page: Page, selectors: Record<string, string>): Promise<void> {
  const root = page.locator('#vocabulary-page')
  for (const [label, selector] of Object.entries(selectors)) {
    await expect(root.locator(selector), label).toHaveCount(0)
  }
}

const CURATE = {
  rename: '[data-testid$="-rename-btn"]',
  alias: '[data-testid$="-alias-btn"]',
  merge: '[data-testid$="-merge-btn"]',
  delete: '[data-testid$="-delete-btn"]',
  'value colour': '[data-testid^="value-"][data-testid$="-colour"]',
}

async function openFacets(page: Page, f: Fixture): Promise<void> {
  await page.goto('/vocabulary')
  await expect(page.getByTestId(`value-${f.facetKey}-${f.valueKey}`)).toBeVisible()
}

async function openSenders(page: Page, f: Fixture): Promise<void> {
  await page.getByTestId('vocab-tab-senders-btn').click()
  await page.getByTestId('sender-filter').fill(f.senderName)
  await expect(page.getByTestId(`sender-row-${f.senderId}`)).toBeVisible()
}

async function openSuggestions(page: Page, id: number): Promise<void> {
  await page.getByTestId('vocab-tab-suggestions-btn').click()
  await expect(page.getByTestId(`suggestion-${id}`)).toBeVisible()
}

async function expectNoMerge(page: Page, f: Fixture, chromium: boolean, label: string): Promise<void> {
  await page.goto(`/vocabulary/${f.facetKey}/${f.valueKey}/merge`)
  await expect(page.getByTestId('merge-not-allowed')).toHaveText('Only an admin or an owner can merge values.')
  await expect(page.getByTestId('merge-apply')).toHaveCount(0)
  await expect(page.getByTestId('merge-target')).toHaveCount(0)
  await expect(page.locator('#value-merge-page').getByRole('link', { name: 'Back to vocabulary' })).toBeVisible()
  if (chromium) await expectNoAxeViolations(page, label)
}

test('a viewer reads the vocabulary and sees no control to change it', async ({ page }, testInfo) => {
  const chromium = testInfo.project.name === 'chromium'
  const run = `${testInfo.project.name.replace(/[^a-z]/g, '')}${Date.now().toString(36)}`
  const f = await seed(run)
  const username = `roles-viewer-${run}`
  const admin = await signInApi(BASE_URL, ADMIN_USERNAME, ADMIN_PASSWORD)
  await admin.post('/api/admin/users', {
    username,
    password: PASSWORD,
    display_name: `Viewer ${run}`,
    household_id: 1,
    role: 'viewer',
  })
  await admin.dispose()

  try {
    const suggestionId = await stageSuggestion(page, f)
    await signIn(page, username, PASSWORD)

    await openFacets(page, f)
    await expect(page.getByTestId('facets-readonly-note')).toHaveText(READONLY)
    await expectNone(page, {
      ...CURATE,
      'create facet': '[data-testid^="create-facet-"]',
      'create value': '[data-testid^="create-value-"]',
    })
    if (chromium) await expectNoAxeViolations(page, 'vocabulary, Facets, as a viewer')

    await openSenders(page, f)
    await expect(page.getByTestId('senders-readonly-note')).toHaveText(READONLY)
    await expectNone(page, { 'sender colour': '[data-testid^="sender-"][data-testid$="-colour"]' })
    if (chromium) await expectNoAxeViolations(page, 'vocabulary, Senders, as a viewer')

    await openSuggestions(page, suggestionId)
    await expect(page.getByTestId('suggestions-readonly-note')).toHaveText(READONLY)
    await expectNone(page, {
      accept: '[data-testid$="-accept"]',
      dismiss: '[data-testid$="-dismiss"]',
    })
    if (chromium) await expectNoAxeViolations(page, 'vocabulary, Suggestions, as a viewer')

    await expectNoMerge(page, f, chromium, 'merge page, as a viewer')
  } finally {
    await cleanUp(f)
  }
})

test('a member creates and handles suggestions, and sees no rename, alias, merge or delete', async ({
  page,
}, testInfo) => {
  const chromium = testInfo.project.name === 'chromium'
  const run = `${testInfo.project.name.replace(/[^a-z]/g, '')}${Date.now().toString(36)}`
  const f = await seed(run)

  try {
    const suggestionId = await stageSuggestion(page, f)
    await signIn(page, MEMBER_USERNAME, MEMBER_PASSWORD)

    await openFacets(page, f)
    await expect(page.getByTestId('create-facet-save')).toBeVisible()
    await expect(page.getByTestId(`create-value-${f.facetKey}-btn`)).toBeVisible()
    await expect(page.getByTestId('facets-curate-note')).toHaveText(
      'Only an admin or an owner can rename, alias, merge, delete or colour a value.',
    )
    await expectNone(page, CURATE)
    if (chromium) await expectNoAxeViolations(page, 'vocabulary, Facets, as a member')

    await openSenders(page, f)
    await expect(page.getByTestId(`sender-${f.senderId}-colour`)).toBeVisible()
    await expect(page.getByTestId('senders-readonly-note')).toHaveCount(0)

    await openSuggestions(page, suggestionId)
    await expect(page.getByTestId(`suggestion-${suggestionId}-accept`)).toBeVisible()
    await expect(page.getByTestId(`suggestion-${suggestionId}-dismiss`)).toBeVisible()
    await expect(page.getByTestId('suggestions-readonly-note')).toHaveCount(0)
    if (chromium) await expectNoAxeViolations(page, 'vocabulary, Suggestions, as a member')

    await expectNoMerge(page, f, chromium, 'merge page, as a member')
  } finally {
    await cleanUp(f)
  }
})
