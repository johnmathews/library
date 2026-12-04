/**
 * Admin-gating + admin-views acceptance e2e: proves the admin role actually
 * gates the UI.
 *
 *  - A normal user (`e2e`) sees no Admin sidebar link, and navigating straight
 *    to /admin bounces them back to the documents dashboard.
 *  - The operator (`e2e-admin`) sees the link, reaches /admin, and the seven
 *    tabs (Users / AI spend / Storage / LLM backend / Architecture / Coverage /
 *    System) render real data. Storage lists household 1 with its limits.
 *  - Taxonomy is the household's, so a sender rename shows on the household
 *    page's Taxonomy tab (W35).
 *
 * Requires the real stack (docker compose db/migrate/api/worker + the built
 * frontend behind `vite preview`'s /api proxy), a normal `e2e` user, and an
 * admin `e2e-admin` user (see .github/workflows/ci.yml). Skips itself entirely
 * when E2E_BASE_URL is unset.
 */
import { expect, test } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import {
  E2E_ADMIN_PASSWORD as ADMIN_PASSWORD,
  E2E_ADMIN_USERNAME as ADMIN_USERNAME,
  E2E_PASSWORD as PASSWORD,
  E2E_USERNAME as USERNAME,
  signIn,
} from './fixtures/auth'

requireStack()

test('a normal user has no admin link and is redirected away from /admin', async ({ page }) => {
  await signIn(page, USERNAME, PASSWORD)

  // No admin entry point in the sidebar.
  await expect(page.getByTestId('sidebar-admin-link')).toHaveCount(0)

  // Deep-linking to /admin bounces back to the documents dashboard.
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/(\?|$)/)
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible()
})

test('the operator reaches /admin and the seven tabs render', async ({ page }) => {
  await signIn(page, ADMIN_USERNAME, ADMIN_PASSWORD)

  // The admin link is present in the sidebar (the gating signal). We assert its
  // presence rather than clicking it: on mobile/tablet the sidebar is a closed
  // overlay, so nav links aren't clickable without opening the hamburger —
  // existing specs navigate via goto for the same reason.
  await expect(page.getByTestId('sidebar-admin-link')).toHaveCount(1)

  // Reach the page directly (the guard allows admins through).
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/admin$/)

  // Users tab is the default panel and is visible on arrival.
  const usersPanel = page.getByTestId('admin-tab-users')
  await expect(usersPanel).toBeVisible()

  // Each of the other tabs is reachable and reveals its own panel.
  await page.getByTestId('admin-tab-ai-spend-btn').click()
  await expect(page.getByTestId('admin-tab-ai-spend')).toBeVisible()

  // Storage lists every household: household 1, with its figures and a change.
  await page.getByTestId('admin-tab-storage-btn').click()
  await expect(page.getByTestId('admin-tab-storage')).toBeVisible()
  const home = page.getByTestId('admin-storage-row-1')
  await expect(home).toBeVisible()
  await expect(home).toContainText(/\d[\d.,]* (bytes?|KB|MB|GB|TB)/)
  await expect(home.getByTestId('admin-storage-edit-1')).toBeVisible()

  await page.getByTestId('admin-tab-llm-backend-btn').click()
  await expect(page.getByTestId('admin-tab-llm-backend')).toBeVisible()

  await page.getByTestId('admin-tab-architecture-btn').click()
  await expect(page.getByTestId('admin-tab-architecture')).toBeVisible()

  await page.getByTestId('admin-tab-coverage-btn').click()
  await expect(page.getByTestId('admin-tab-coverage')).toBeVisible()

  await page.getByTestId('admin-tab-system-btn').click()
  await expect(page.getByTestId('admin-tab-system')).toBeVisible()

  await page.getByTestId('admin-tab-users-btn').click()
  await expect(usersPanel).toBeVisible()
  // The admin themself appears in the user list. Scope the lookup to the Users
  // panel: the raw username also renders in the header user-menu dropdown
  // (`AppHeader`), which is hidden until clicked, so a page-wide
  // getByText(...).first() would match that hidden copy and fail.
  await expect(usersPanel.getByText(ADMIN_USERNAME).first()).toBeVisible()
})

/**
 * Admin-write round-trip through the real API (W6): create a sender, rename it,
 * and prove the rename lands on the household page's Taxonomy tab. This is the only e2e that
 * mutates admin taxonomy state end-to-end. Everything is keyed to a per-run
 * UNIQUE marker so the shared backend and parallel browser projects never
 * collide, and no document_date is written (senders carry no date), so the
 * dashboard-sort invariant the other specs rely on is untouched.
 */
test('an admin creates and renames a sender through the API and the UI reflects it', async ({
  page,
}, testInfo) => {
  await signIn(page, ADMIN_USERNAME, ADMIN_PASSWORD)

  // Admin write endpoints are CSRF-protected like the document routes: read the
  // double-submit cookie set at sign-in and echo it in the header (mirrors
  // review-queue.spec.ts's seed pattern).
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  expect(csrf, 'library_csrftoken cookie must exist after sign-in').toBeDefined()
  const headers = { 'X-CSRF-Token': csrf!.value }

  // Unique per project + run so concurrent projects and reruns never collide on
  // the case-insensitive dedupe.
  const marker = `${testInfo.project.name}-${Date.now()}`
  const originalName = `W6 Sender ${marker}`
  const renamedName = `W6 Renamed ${marker}`

  // 1. Seed a brand-new sender — a fresh name is a 201 create (a dedupe hit
  //    would be 200), returning the {id, name} contract.
  const create = await page.request.post('/api/admin/senders', {
    headers,
    data: { name: originalName },
  })
  expect(create.status(), await create.text()).toBe(201)
  const created = (await create.json()) as { id: number; name: string }
  expect(created.name).toBe(originalName)
  const id = created.id

  // 2. Rename it through the real API. A plain rename (no collision) is a 200
  //    echoing the same id with the new name.
  const rename = await page.request.patch(`/api/admin/senders/${id}`, {
    headers,
    data: { name: renamedName },
  })
  expect(rename.status(), await rename.text()).toBe(200)
  expect(await rename.json()).toMatchObject({ id, name: renamedName })

  // 3. The household's Taxonomy tab reflects the rename (`e2e-admin` owns
  //    household 1). Senders load when the tab first shows; the row is keyed
  //    by id (`sender-row-{id}`) and shows the new name.
  await page.goto('/household?tab=taxonomy')
  await expect(page.getByTestId('household-tab-taxonomy')).toBeVisible()
  const row = page.getByTestId(`sender-row-${id}`)
  await expect(row).toBeVisible()
  await expect(row).toContainText(renamedName)
  await expect(row).not.toContainText(originalName)
})
