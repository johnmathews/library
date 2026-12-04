/**
 * Cross-browser proof for the self-rendered (pdf.js) document preview.
 * Runs in every matrix project — crucially desktop Chromium, Firefox, and
 * desktop WebKit (Safari) — and asserts the preview paints canvases and
 * scrolls through pages. This is the regression guard for the bug that the
 * original native <iframe> PDF viewer got wrong differently in each engine;
 * the self-drawn canvas approach in DocumentPdfPreview.vue is identical
 * across all three, and this spec verifies it.
 *
 * Skips when E2E_BASE_URL is unset (see docs/frontend.md §1.5).
 *
 * Fixture: frontend/e2e/fixtures/pdf-preview-2page.pdf — 2 pages created by
 * pdfunite duplicating library-fixture.pdf. The 2-page fixture is required to
 * prove the lazy multi-page scroll-through behavior (canvas[data-page="2"]).
 */
import { expect, test, type Page } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { signIn } from './fixtures/auth'

const FIXTURE = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  'fixtures',
  'pdf-preview-2page.pdf',
)

requireStack()

/**
 * Upload the 2-page fixture via the API (session + CSRF cookie, same as
 * library.spec.ts), wait for indexing, navigate to the detail page, and
 * return. The test's `page` already has a signed-in session from `signIn`.
 *
 * The backend deduplicates by CONTENT hash, and the five matrix projects run
 * serially against one stack — so a unique filename is not enough (only the
 * first project would get 201, the rest 409). Append the per-project marker as
 * a trailing PDF comment so every project uploads unique bytes while the file
 * stays a valid 2-page PDF (readers ignore bytes after %%EOF), the same
 * unique-bytes trick library.spec.ts uses.
 */
async function uploadAndOpenDetailPage(page: Page, marker: string): Promise<number> {
  // Fetch the CSRF cookie that Django sets on page load.
  await page.goto('/')
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  const fixture = await import('node:fs/promises').then((fs) => fs.readFile(FIXTURE))
  const uniqueBytes = Buffer.concat([fixture, Buffer.from(`\n% ${marker}\n`)])
  const response = await page.request.post('/api/documents', {
    headers: { 'X-CSRF-Token': csrf!.value },
    multipart: {
      file: {
        name: `pdf-preview-${marker}.pdf`,
        mimeType: 'application/pdf',
        buffer: uniqueBytes,
      },
    },
  })
  expect(response.status()).toBe(201)
  const { id } = (await response.json()) as { id: number }

  // Wait for the pipeline to index the document (poll, up to 150 s).
  await expect(async () => {
    const detail = await page.request.get(`/api/documents/${id}`)
    expect(detail.status()).toBe(200)
    const doc = (await detail.json()) as { status: string }
    expect(doc.status).toBe('indexed')
  }).toPass({ timeout: 150_000, intervals: [2_000] })

  // Navigate to the detail page and wait for it to finish loading. "Status"
  // (the always-present System group label) renders as soon as the document
  // ref is populated, so it is the page-loaded gate. This is a COLD full-page
  // navigation — fresh document load, JS bundle eval, Vue mount, then a
  // getDocument round-trip — categorically slower than the in-app assertions
  // the 15s global expect timeout targets. On desktop Firefox (the slowest
  // matrix engine) this cold boot occasionally crept past 15s and flaked the
  // job, so give this one navigation gate a generous, explicit budget. Start
  // the wait as early as possible (domcontentloaded) so the budget covers the
  // app boot rather than being eaten by Firefox's slower full `load` event.
  await page.goto(`/documents/${id}`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByText('Status', { exact: true })).toBeVisible({ timeout: 30_000 })

  return id
}

/**
 * Wait until the preview has painted page 1. Until then the detail page is
 * still settling (pdf.js loading, layout shifting under the toolbar), and a
 * tap on the toolbar can land before the page is ready for it (#270: one
 * share-sheet run in six missed under full-suite load on mobile-webkit).
 */
async function waitForFirstPage(page: Page): Promise<void> {
  const firstCanvas = page.getByTestId('preview-pdf').locator('canvas[data-page="1"]')
  await expect(firstCanvas).toBeVisible()
  await expect
    .poll(async () => firstCanvas.evaluate((c: HTMLCanvasElement) => c.width), {
      message: 'canvas[data-page="1"] width should be > 0 (canvas must be painted)',
      timeout: 15_000,
    })
    .toBeGreaterThan(0)
}

test('pdf preview renders canvas pages and scrolls through them', async ({ page }, testInfo) => {
  await signIn(page)

  const marker = `pdf-preview-${testInfo.project.name}-${Date.now()}`
  const id = await uploadAndOpenDetailPage(page, marker)

  // The PDF preview mount must be present on the detail page.
  const preview = page.getByTestId('preview-pdf')
  await expect(preview).toBeVisible()

  // Page 1 must paint to a canvas element (not a native viewer, not a
  // black-box embed). A non-zero .width proves the canvas was drawn into.
  await waitForFirstPage(page)

  // The pdf-preview-pages scroll container must be visible.
  const pagesContainer = page.getByTestId('pdf-preview-pages')
  await expect(pagesContainer).toBeVisible()

  // Scroll to page 2; the component should lazy-render it into a canvas.
  // A non-zero width proves the second page was also drawn (cross-browser
  // scroll-through works correctly in pdf.js canvas mode).
  const secondCanvas = preview.locator('canvas[data-page="2"]')
  await secondCanvas.scrollIntoViewIfNeeded()
  await expect
    .poll(async () => secondCanvas.evaluate((c: HTMLCanvasElement) => c.width), {
      message: 'canvas[data-page="2"] width should be > 0 (scroll-through must paint page 2)',
      timeout: 15_000,
    })
    .toBeGreaterThan(0)

  // Cleanup: delete the throwaway document so it does not pollute the library.
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  await page.request.delete(`/api/documents/${id}`, {
    headers: { 'X-CSRF-Token': csrf!.value },
  })
})

/**
 * An iOS home-screen web app cannot download a file: following the attachment
 * link opens a viewer with no save or share control (WebKit bug 290847), so
 * DownloadLink hands the file to the share sheet instead. Playwright cannot
 * launch a real home-screen app, so fake the two things the component reads —
 * `navigator.standalone` and the Web Share API — and record what would have
 * been shared. Against the real stack this proves the authenticated fetch
 * works and the backend's Content-Disposition name survives into the File.
 */
test('in an iOS home-screen app, Download opens the share sheet with the named file', async ({
  page,
}, testInfo) => {
  await page.addInitScript(() => {
    const shared: Array<{ name: string; type: string; size: number }> = []
    Object.assign(window, { __shared: shared })
    Object.defineProperty(navigator, 'standalone', { value: true, configurable: true })
    Object.defineProperty(navigator, 'canShare', { value: () => true, configurable: true })
    Object.defineProperty(navigator, 'share', {
      value: async ({ files }: { files: File[] }) => {
        for (const f of files) shared.push({ name: f.name, type: f.type, size: f.size })
      },
      configurable: true,
    })
  })
  await signIn(page)

  const marker = `pdf-share-${testInfo.project.name}-${Date.now()}`
  const id = await uploadAndOpenDetailPage(page, marker)
  const detailUrl = page.url()

  // Tap only once the preview has loaded, as a person would.
  await waitForFirstPage(page)
  await page.getByTestId('preview-download').click()
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __shared: unknown[] }).__shared))
    .toEqual([
      {
        name: expect.stringMatching(new RegExp(`^pdf-preview-${marker}.*\\.pdf$`)),
        type: 'application/pdf',
        size: expect.any(Number),
      },
    ])
  const [file] = await page.evaluate(
    () => (window as unknown as { __shared: Array<{ size: number }> }).__shared,
  )
  expect(file!.size).toBeGreaterThan(0)
  // The app never navigated away to the file.
  expect(page.url()).toBe(detailUrl)

  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  await page.request.delete(`/api/documents/${id}`, {
    headers: { 'X-CSRF-Token': csrf!.value },
  })
})
