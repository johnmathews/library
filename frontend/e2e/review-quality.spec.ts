/**
 * Extraction-quality review e2e — Task 13.
 *
 * Covers the two flows that are achievable on the real e2e stack WITHOUT
 * Claude extraction (the e2e compose stack runs no Claude extraction, so
 * freshly-uploaded documents always land in `review_status = "unreviewed"`
 * with no validation findings).
 *
 * 1. The review strip (mockup 261213-review-in-place): a fresh (unreviewed)
 *    document has no strip and no Resolve. A flagged one (currency without an
 *    amount trips `amount_currency_coupling` on save — no Claude extraction
 *    needed) shows the strip; its reason highlights the Amount row; the
 *    reason's Resolve verifies the document and the strip becomes the Verified
 *    line; Undo puts it back in review.
 *
 * 2. Needs-review filter navigation: navigate to the dashboard with the
 *    `?review=needs_review` query (or via the "Needs review" preset pill) →
 *    the page loads without error, the URL retains the filter param, and
 *    the list renders its empty/loaded state cleanly.
 *
 * Same contract as library.spec.ts: requires the real stack and the `e2e`
 * user; gated by requireStack(): skips locally, fails in CI.
 */
import { expect, test, type Page } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import { signIn } from './fixtures/auth'

requireStack()

/**
 * Upload a minimal text document via the API and return its id.  The API
 * call reuses the session cookie set by signIn().  Using the API (not the
 * upload UI) keeps this spec fast and independent of the file-upload form.
 */
async function seedDocument(page: Page, marker: string): Promise<number> {
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  expect(csrf, 'library_csrftoken cookie must exist after sign-in').toBeDefined()
  const response = await page.request.post('/api/documents', {
    headers: { 'X-CSRF-Token': csrf!.value },
    multipart: {
      file: {
        name: `${marker}.txt`,
        mimeType: 'text/plain',
        buffer: Buffer.from(`Extraction quality review fixture — ${marker}.`),
      },
    },
  })
  expect(response.status()).toBe(201)
  const { id } = (await response.json()) as { id: number }
  return id
}

/**
 * Seed a document and flag it `needs_review` by PATCHing a currency with no
 * amount, which trips `amount_currency_coupling` on save (revalidation-on-save;
 * no Claude extraction required). Mirrors review-queue.spec's helper.
 */
async function seedFlaggedDocument(page: Page, marker: string): Promise<number> {
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  expect(csrf, 'library_csrftoken cookie must exist after sign-in').toBeDefined()
  const id = await seedDocument(page, marker)
  const patch = await page.request.patch(`/api/documents/${id}`, {
    headers: { 'X-CSRF-Token': csrf!.value },
    data: { currency: 'EUR' },
  })
  expect(patch.ok(), await patch.text()).toBeTruthy()
  expect((await patch.json()).review_status).toBe('needs_review')
  return id
}

// ---------------------------------------------------------------------------
// Test 1: The review strip — jump to the field, Resolve, Undo
// ---------------------------------------------------------------------------

test('review strip: a reason opens its field, Resolve verifies, Undo puts it back', async ({
  page,
}, testInfo) => {
  await signIn(page)
  const suffix = `${testInfo.project.name}-${Date.now()}`

  // A fresh document is `unreviewed`: nothing is flagged, so no strip and no
  // Resolve.
  const cleanId = await seedDocument(page, `t13-clean-${suffix}`)
  await page.goto(`/documents/${cleanId}`)
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await expect(page.getByTestId('validation-findings')).toHaveCount(0)
  await expect(page.getByTestId('resolve-reason')).toHaveCount(0)

  const flaggedId = await seedFlaggedDocument(page, `t13-flagged-${suffix}`)
  await page.goto(`/documents/${flaggedId}`)
  const strip = page.getByTestId('validation-findings')
  await expect(strip).toBeVisible()

  // The reason brings the Amount row into view, highlighted, with focus on its
  // value; the value stays on screen to be checked, so no editor opens.
  await strip.getByTestId('reason-go').first().click()
  await expect(page.getByTestId('edit-field-amount')).toBeFocused()
  await expect(page.getByTestId('row-amount')).toHaveAttribute('data-highlighted', 'true')
  await expect(page.locator('#edit-amount')).toHaveCount(0)

  // Resolve marks its reason Resolved; the reason stays on the strip.
  await strip.getByTestId('resolve-reason').first().click()
  await expect(strip.getByTestId('review-reason').first().getByTestId('reason-done')).toHaveText(
    'Resolved',
  )

  // The fixture raises other reasons too (little information found, say):
  // resolve each still open, one at a time, until none is left. Then the
  // document is verified and the strip becomes the Verified line.
  const open = strip.getByTestId('resolve-reason')
  const busy = page.locator('[data-testid="resolve-reason"][aria-busy="true"]')
  for (let left = await open.count(); left > 0; left = await open.count()) {
    await open.first().click()
    await expect(busy).toHaveCount(0)
    await expect(open).not.toHaveCount(left)
  }
  const verified = page.getByTestId('review-verified')
  await expect(verified).toContainText('Verified')
  await expect(strip).toHaveCount(0)

  // Undo: back in review, with the reason on the strip again.
  await verified.getByTestId('review-undo').click()
  await expect(page.getByTestId('validation-findings')).toBeVisible()
  await expect(page.getByTestId('resolve-reason').first()).toBeVisible()
})

// ---------------------------------------------------------------------------
// Test 2: Needs-review filter navigation
// ---------------------------------------------------------------------------

test('needs-review filter: URL retains param and list renders cleanly', async ({ page }) => {
  await signIn(page)

  // Navigate directly via query string — the app should apply the filter.
  await page.goto('/?review=needs_review')

  // The page must not crash; the Documents heading must be visible.
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()

  // The URL must still carry the filter param after navigation settles.
  await expect(page).toHaveURL(/review=needs_review/)

  // The "Needs review" preset pill must be visible.  The pill is a plain
  // <button> (no aria-pressed) that changes its CSS class when active; we
  // verify only that it is rendered and the URL is carrying the param (above).
  const pill = page.getByTestId('needs-review-filter')
  await expect(pill).toBeVisible()

  // The list must reach a stable, non-error state: either the empty-results
  // placeholder (the e2e stack produces no needs_review docs) or doc cards if
  // some happened to be flagged.  Either is a clean, non-crashed render.
  const emptyResults = page.getByTestId('empty-results')
  const firstCard = page.locator('[data-testid="doc-card"]').first()
  await expect(emptyResults.or(firstCard)).toBeVisible()
})
