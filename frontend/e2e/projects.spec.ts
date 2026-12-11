/**
 * Journey (b): create a project by assigning a uniquely-named project to a
 * document, then filter the dashboard by that project via the DocumentFilterBar
 * Project pill and confirm the document appears (and the URL carries the slug).
 *
 * Mirrors library.spec.ts: env-driven self-skip, shared sign-in helper, and the
 * API-seeding trick (POST /api/documents with the CSRF cookie) to create a
 * unique throwaway document per project/run.
 */
import { expect, test, type Page } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import { signIn } from './fixtures/auth'

requireStack()

/** On narrow screens the filter pill row collapses behind a "Filters" toggle
 * (it is always shown from the sm breakpoint up). Reveal it when present. */
async function openFilters(page: Page): Promise<void> {
  const toggle = page.getByTestId('filter-toggle')
  if (await toggle.isVisible()) {
    await toggle.click()
  }
  await expect(page.getByTestId('filter-pills')).toBeVisible()
}

test('create a project, assign a document, filter the dashboard by it', async ({
  page,
}, testInfo) => {
  await signIn(page)

  // Seed a unique throwaway document via the API (the browser session cookie +
  // CSRF cookie authenticate the call). A lowercase, hyphenated, digit-only
  // marker is slug-safe, so the project slug equals the project name.
  const marker = `proj-${testInfo.project.name}-${Date.now()}`
  const projectName = `e2e-${marker}`
  const projectSlug = projectName
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  const response = await page.request.post('/api/documents', {
    headers: { 'X-CSRF-Token': csrf!.value },
    multipart: {
      file: {
        name: `${marker}.txt`,
        mimeType: 'text/plain',
        buffer: Buffer.from(`Testdocument ${marker} for the projects journey.`),
      },
    },
  })
  expect(response.status()).toBe(201)
  const { id } = (await response.json()) as { id: number }
  const docTitle = `Titel ${marker}`

  // Open the detail page, give it a unique title (so we can identify its tile
  // later) by clicking its heading, and assign the brand-new project. The
  // projects editor opens from the row's value ("Not set" here) and is a token
  // multiselect whose text input (#edit-projects) creates a new project when a
  // typed name matches no existing option; Enter commits the token and
  // autosaves the field.
  await page.goto(`/documents/${id}`)
  await expect(page.getByText('Status', { exact: true })).toBeVisible()

  const title = page.locator('#edit-title')
  await title.click()
  await title.fill(docTitle)
  const titleSaved = page.waitForResponse(
    (r) => r.url().endsWith(`/api/documents/${id}`) && r.request().method() === 'PATCH',
  )
  await title.press('Enter')
  expect((await titleSaved).ok()).toBe(true)

  await page.getByTestId('edit-field-projects').click()
  await page.locator('#edit-projects').fill(projectName)
  await page.locator('#edit-projects').press('Enter')
  await expect(page.getByTestId('saved-projects')).toBeVisible()

  // Persisted: after a reload the project renders as a read-only badge.
  await page.reload()
  await expect(page.getByTestId('project-badge').filter({ hasText: projectName })).toBeVisible()

  // The project appears on the dedicated /projects index (with a doc count),
  // and its link navigates to the project-filtered dashboard.
  await page.goto('/projects')
  const row = page.getByTestId(`project-row-${projectSlug}`)
  await expect(row).toBeVisible()
  await expect(row).toContainText('1 document')
  await page.getByTestId(`project-link-${projectSlug}`).click()
  await expect(page).toHaveURL(new RegExp(`[?&]project=${projectSlug}(?:&|$)`))

  // From the dashboard, apply the Project filter for the new project. The pill
  // is now a multi-select of checkboxes (projects OR-compose).
  await page.goto('/')
  await openFilters(page)
  await page.getByTestId('pill-project').getByTestId('filter-pill-button').click()
  await page.getByTestId('pill-project').locator(`input[value="${projectSlug}"]`).check()

  // The URL reflects the project slug and the document is listed.
  await expect(page).toHaveURL(new RegExp(`[?&]project=${projectSlug}(?:&|$)`))
  await expect(page.locator('[data-testid="doc-card"] a', { hasText: docTitle })).toBeVisible()

  // A different filter state (a nonexistent project slug) does not show it.
  await page.goto(`/?project=${projectSlug}-nope`)
  await expect(page.locator('[data-testid="doc-card"] a', { hasText: docTitle })).toHaveCount(0)

  // Clean up the throwaway document (settings/taxonomy are shared across specs).
  const del = await page.request.delete(`/api/documents/${id}`, {
    headers: { 'X-CSRF-Token': csrf!.value },
  })
  expect([200, 204]).toContain(del.status())
})
