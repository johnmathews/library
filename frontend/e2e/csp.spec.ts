/**
 * The Content-Security-Policy, as a browser enforces it (docs/deployment.md,
 * *Security headers*).
 *
 * The rest of the suite reaches the app through `vite preview`, which serves
 * the frontend without the api's headers; this spec loads the app from the api
 * itself (E2E_API_URL, the published :8000), where the enforced policy and the
 * built index.html's script hashes are the ones production serves
 * (LIBRARY_CSP_ENFORCE in compose.e2e.yml).
 *
 * A refusal is caught two ways: the document's `securitypolicyviolation` event,
 * and the console line every engine prints (a refusal inside a worker reaches
 * only the console). The first test proves the catching works, by planting an
 * inline script the policy must refuse; without it, a deaf listener would pass
 * every page.
 *
 * Requires the real stack. Skips locally when E2E_BASE_URL is unset.
 */
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test, type Page } from '@playwright/test'

import { signIn } from './fixtures/auth'
import { requireStack } from './fixtures/require-stack'

requireStack()

const API_URL = process.env.E2E_API_URL ?? 'http://localhost:8000'
const PDF = path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures', 'library-fixture.pdf')

test.use({ baseURL: API_URL })

declare global {
  interface Window {
    __cspRefusals: string[]
  }
}

/** Start recording every refusal on this page, from its first script on. */
async function recordRefusals(page: Page): Promise<string[]> {
  const fromConsole: string[] = []
  page.on('console', (message) => {
    const text = message.text()
    if (/Content[- ]Security[- ]Policy|Refused to/i.test(text)) fromConsole.push(text)
  })
  await page.addInitScript(() => {
    window.__cspRefusals = []
    document.addEventListener('securitypolicyviolation', (event) => {
      window.__cspRefusals.push(`${event.effectiveDirective} ${event.blockedURI}`)
    })
  })
  return fromConsole
}

async function refusals(page: Page, fromConsole: string[]): Promise<string[]> {
  const fromEvents = await page.evaluate(() => window.__cspRefusals ?? [])
  return [...fromEvents, ...fromConsole]
}

/** Open `path` and wait for its heading and what it must draw. */
async function visit(page: Page, url: string, ready?: string): Promise<void> {
  await page.goto(url)
  await expect(page.locator('h1').first()).toBeVisible()
  if (ready) await expect(page.locator(ready).first()).toBeVisible()
}

test('the policy is enforced, and a refusal is caught when one happens', async ({ page }) => {
  const fromConsole = await recordRefusals(page)
  const response = await page.goto('/login')
  const headers = response!.headers()
  expect(headers['content-security-policy'], 'enforced, not Report-Only').toBeTruthy()
  expect(headers['content-security-policy']).toContain("frame-ancestors 'none'")
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()

  // The canary: an inline script the policy has no hash for.
  await page.evaluate(() => {
    const script = document.createElement('script')
    script.textContent = 'window.__cspCanaryRan = true'
    document.head.append(script)
  })
  await expect.poll(() => refusals(page, fromConsole)).not.toEqual([])
  expect(await page.evaluate(() => 'cspCanaryRan' in window && (window as never)['__cspCanaryRan'])).toBeFalsy()
})

test('the signed-out pages run under the policy, and the signup check solves inside it', async ({ page }) => {
  const fromConsole = await recordRefusals(page)
  await visit(page, '/login', '#login-form')
  await visit(page, '/terms', 'h2')

  // The check starts its proof-of-work worker from a blob: URL and styles
  // itself inline: the two things the policy must allow (worker-src, style-src-attr).
  await visit(page, '/signup', '[data-testid="signup-form"]')
  await page.getByRole('checkbox', { name: 'I’m not a robot' }).click()
  await expect(page.getByText('Checked: you are a person')).toBeVisible({ timeout: 20_000 })

  expect(await refusals(page, fromConsole)).toEqual([])
})

test('the signed-in pages, and a PDF drawn by its worker, run under the policy', async ({ page }, testInfo) => {
  const fromConsole = await recordRefusals(page)
  await signIn(page)
  await visit(page, '/ask')
  await visit(page, '/charts')
  await visit(page, '/settings', '[data-testid="account-email"]')
  await visit(page, '/household?tab=email-in', '[data-testid="email-in-address-card"]')

  // pdf.js renders in a worker of its own.
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  const bytes = Buffer.concat([await readFile(PDF), Buffer.from(`\n% csp-${testInfo.project.name}-${Date.now()}\n`)])
  const upload = await page.request.post('/api/documents', {
    headers: { 'X-CSRF-Token': csrf!.value },
    multipart: { file: { name: 'csp-check.pdf', mimeType: 'application/pdf', buffer: bytes } },
  })
  expect(upload.status()).toBe(201)
  const { id } = (await upload.json()) as { id: number }
  await expect(async () => {
    const detail = await page.request.get(`/api/documents/${id}`)
    expect(((await detail.json()) as { status: string }).status).toBe('indexed')
  }).toPass({ timeout: 150_000, intervals: [2_000] })
  await page.goto(`/documents/${id}`, { waitUntil: 'domcontentloaded' })
  const canvas = page.getByTestId('preview-pdf').locator('canvas').first()
  await expect(canvas).toBeVisible({ timeout: 30_000 })
  await expect.poll(() => canvas.evaluate((c: HTMLCanvasElement) => c.width)).toBeGreaterThan(0)

  expect(await refusals(page, fromConsole)).toEqual([])
})
