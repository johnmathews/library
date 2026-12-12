/**
 * Journey: rename a document by clicking its title, as in a Linear issue. The
 * page's heading is the title's own field (`InlineTitle`): there is no Edit
 * mode to enter first. Enter saves with exactly one PATCH; Escape puts the old
 * title back and saves nothing.
 *
 * Runs on every default project (chromium 1280, mobile-webkit 375,
 * tablet-webkit 656), so the click-to-edit heading is proven by tap-sized
 * viewports and WebKit's contenteditable too. Mirrors tags-editing.spec.ts:
 * env-driven self-skip, the shared sign-in helper, and a throwaway document
 * seeded through the API.
 */
import { expect, test } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import { signIn } from './fixtures/auth'

requireStack()

test('rename a document by clicking its title; Escape cancels', async ({ page }, testInfo) => {
  await signIn(page)

  const marker = `title-${testInfo.project.name}-${Date.now()}`
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  const response = await page.request.post('/api/documents', {
    headers: { 'X-CSRF-Token': csrf!.value },
    multipart: {
      file: {
        name: `${marker}.txt`,
        mimeType: 'text/plain',
        buffer: Buffer.from(`Testdocument ${marker} for the title journey.`),
      },
    },
  })
  expect(response.status()).toBe(201)
  const { id } = (await response.json()) as { id: number }

  // Every PATCH of this document, so "exactly one" and "none" can be asserted.
  const patches: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'PATCH' && new URL(request.url()).pathname === `/api/documents/${id}`)
      patches.push(request.postData() ?? '')
  })

  await page.goto(`/documents/${id}`)
  const heading = page.locator('h1#document-title')
  await expect(heading).toBeVisible()
  // No mode: the title is a textbox in the heading from the start.
  await expect(page.getByTestId('edit-toggle')).toHaveCount(0)
  const title = page.getByRole('textbox', { name: 'Title' })
  await expect(title).toHaveAttribute('id', 'edit-title')

  // Click, type, Enter: one PATCH carrying the new title, and the heading says it.
  const newTitle = `Renamed ${marker}`
  await title.click()
  await title.fill(newTitle)
  const saved = page.waitForResponse(
    (r) => new URL(r.url()).pathname === `/api/documents/${id}` && r.request().method() === 'PATCH',
  )
  await title.press('Enter')
  expect((await saved).ok()).toBe(true)
  await expect(heading).toHaveText(newTitle)
  await expect(page.getByRole('heading', { level: 1, name: newTitle })).toBeVisible()
  expect(patches).toHaveLength(1)
  expect(JSON.parse(patches[0]!)).toEqual({ title: newTitle })
  // Enter left the field.
  await expect(title).not.toBeFocused()

  // Escape: the typing goes, the old title comes back, nothing is sent.
  await title.click()
  await title.fill('This must not be saved')
  await title.press('Escape')
  await expect(heading).toHaveText(newTitle)
  await expect(title).not.toBeFocused()

  // The server agrees: after a reload the title is the one Enter saved, and
  // Escape added no request.
  await page.reload()
  await expect(page.locator('h1#document-title')).toHaveText(newTitle)
  expect(patches).toHaveLength(1)

  const del = await page.request.delete(`/api/documents/${id}`, {
    headers: { 'X-CSRF-Token': csrf!.value },
  })
  expect([200, 204]).toContain(del.status())
})
