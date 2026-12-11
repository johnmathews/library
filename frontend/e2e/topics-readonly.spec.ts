/**
 * Journey (d): topics are READ-ONLY. There is no topics editor anymore — the
 * core contract this asserts. Topics are auto-extracted (which needs an LLM API
 * key that may be absent in CI), so this test does not depend on any topics
 * being present: it seeds a plain document and asserts there is no topics edit
 * control, and — when topics happen to be present — that they render as
 * read-only badges with no input.
 *
 * Mirrors library.spec.ts: env-driven self-skip, shared sign-in helper, and the
 * API-seeding trick (POST /api/documents with the CSRF cookie).
 */
import { expect, test } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import { signIn } from './fixtures/auth'

requireStack()

test('topics render read-only — no topics editor', async ({ page }, testInfo) => {
  await signIn(page)

  // Seed a unique throwaway document via the API.
  const marker = `topics-${testInfo.project.name}-${Date.now()}`
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  const response = await page.request.post('/api/documents', {
    headers: { 'X-CSRF-Token': csrf!.value },
    multipart: {
      file: {
        name: `${marker}.txt`,
        mimeType: 'text/plain',
        buffer: Buffer.from(`Testdocument ${marker} for the topics journey.`),
      },
    },
  })
  expect(response.status()).toBe(201)
  const { id } = (await response.json()) as { id: number }

  await page.goto(`/documents/${id}`)
  await expect(page.getByText('Status', { exact: true })).toBeVisible()

  // Read mode: topics, when present, are read-only badges — never inputs. The
  // section is absent for a topic-less document, so guard on its presence.
  const topicsRow = page.getByTestId('row-topics')
  if (await topicsRow.count()) {
    await expect(topicsRow.getByTestId('topic-badge').first()).toBeVisible()
    await expect(topicsRow.locator('input, textarea, select')).toHaveCount(0)
  }

  // The read-only contract: fields edit in place from their value, and topics
  // have no such value button and no `#edit-topics` control. This seeded
  // document has no topics, so their row stays absent too. Another field's
  // value button is there, so the absence is not just an unloaded page.
  await expect(page.getByTestId('edit-field-language')).toBeVisible()
  await expect(page.getByTestId('edit-field-topics')).toHaveCount(0)
  await expect(page.locator('#edit-topics')).toHaveCount(0)
  await expect(page.getByTestId('row-topics')).toHaveCount(0)

  // Clean up the throwaway document.
  const del = await page.request.delete(`/api/documents/${id}`, {
    headers: { 'X-CSRF-Token': csrf!.value },
  })
  expect([200, 204]).toContain(del.status())
})
