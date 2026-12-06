/**
 * The "Documents added" card on `/charts` (docs/frontend.md, SpendingBoardView):
 * monthly counts of documents added over the last 12 months, stacked by
 * source, with a legend and a visually hidden table of the same numbers.
 *
 * Runs on every project in the matrix (chromium 1280px, mobile-webkit 375px,
 * tablet-webkit iPad portrait), because the card spans the board's column at
 * every width and its legend wraps.
 *
 * A note is seeded first through `POST /api/notes`, the same way
 * detail-layout.spec.ts seeds one: a note is a document the moment it is saved
 * (no OCR to wait for), its source is `note`, and it was added this month, so
 * the card has at least one bar whatever else the shared e2e database holds.
 * Its exact counts depend on what earlier specs added, so the spec never
 * asserts a fixed number. It asserts that the legend's Note total equals the
 * table's Note column summed: the legend and the table must show the same
 * numbers, the acceptance criterion for this card.
 */
import { expect, test, type Page } from '@playwright/test'

import { requireStack } from './fixtures/require-stack'
import { signIn } from './fixtures/auth'
import { expectNoHorizontalOverflow, rectOf } from './fixtures/layout'

requireStack()

const SHORT_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** "Dec 2026": the current month in Europe/Amsterdam, where the server buckets. */
function currentMonthLabel(): string {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Europe/Amsterdam',
    year: 'numeric',
    month: 'numeric',
  }).formatToParts(new Date())
  const year = parts.find((p) => p.type === 'year')!.value
  const month = Number(parts.find((p) => p.type === 'month')!.value)
  return `${SHORT_MONTHS[month - 1]} ${year}`
}

async function seedNote(page: Page, marker: string): Promise<void> {
  const csrf = (await page.context().cookies()).find((c) => c.name === 'library_csrftoken')
  expect(csrf, 'library_csrftoken cookie must exist after sign-in').toBeDefined()
  const response = await page.request.post('/api/notes', {
    headers: { 'X-CSRF-Token': csrf!.value },
    data: { title: `documents-added fixture — ${marker}`, body_markdown: `Counted on the charts board. ${marker}` },
  })
  expect(response.status(), 'seeding the note failed').toBe(201)
}

test('the documents-added card shows this month\'s note in its bars, legend and table', async ({ page }, testInfo) => {
  await signIn(page)
  await seedNote(page, `${testInfo.project.name}-${Date.now()}`)

  await page.goto('/charts')
  const card = page.getByTestId('documents-added-card')
  await expect(card).toBeVisible()
  await expect(card).toHaveAttribute('data-state', 'ready')

  // The card comes before the board's own content: above the saved charts,
  // or above the empty state on a board with none.
  const board = page.locator('#spending-board-view')
  const boardContent = board.locator(
    '[data-testid="spending-board-grid"], [data-testid="spending-empty-state"], [data-testid="board-load-error"]',
  )
  await expect(boardContent.first()).toBeVisible()
  const cardRect = await rectOf(page, '[data-testid="documents-added-card"]')
  const contentRect = await rectOf(
    page,
    '[data-testid="spending-board-grid"], [data-testid="spending-empty-state"], [data-testid="board-load-error"]',
  )
  expect(cardRect.bottom, 'the card sits above the board content').toBeLessThanOrEqual(contentRect.top)

  // The chart: a drawn canvas with real size at this width.
  const chart = page.getByTestId('documents-added-chart')
  await expect(chart).toBeVisible()
  await expect(chart.locator('canvas')).toBeVisible()
  const chartRect = await rectOf(page, '[data-testid="documents-added-chart"]')
  expect(chartRect.width, 'the chart has width').toBeGreaterThan(200)
  expect(chartRect.height, 'the chart has height').toBeGreaterThan(100)

  // The legend names the note's band with a count beside its swatch.
  const legend = page.getByTestId('documents-added-legend')
  await expect(legend).toBeVisible()
  const noteRow = legend
    .getByTestId('documents-added-legend-row')
    .filter({ has: page.getByTestId('documents-added-legend-label').getByText('Note', { exact: true }) })
  await expect(noteRow).toHaveCount(1)
  await expect(noteRow.getByTestId('documents-added-legend-swatch')).toBeVisible()
  const legendNotes = Number((await noteRow.getByTestId('documents-added-legend-count').innerText()).replace(/,/g, ''))
  expect(legendNotes).toBeGreaterThanOrEqual(1)

  // The table is visually hidden (a screen reader's view of the canvas), so
  // it is asserted attached, not visible. Twelve months, ending this month.
  const table = page.getByTestId('documents-added-table')
  await expect(table).toBeAttached()
  const rows = table.locator('tbody tr')
  await expect(rows).toHaveCount(12)
  await expect(rows.last().locator('th')).toContainText(currentMonthLabel())

  // The same numbers: the table's Note column sums to the legend's Note total.
  const headers = await table.locator('thead th').allTextContents()
  const noteColumn = headers.map((h) => h.trim()).indexOf('Note')
  expect(noteColumn, 'the table has a Note column').toBeGreaterThan(1)
  const noteCells = await rows.evaluateAll(
    (trs, column) => trs.map((tr) => tr.querySelectorAll('th, td')[column]?.textContent?.trim() ?? ''),
    noteColumn,
  )
  const tableNotes = noteCells.reduce((sum, text) => sum + Number(text.replace(/,/g, '')), 0)
  expect(tableNotes).toBe(legendNotes)

  // Nothing on the board scrolls sideways at this width, and the card stays
  // inside the content column.
  await expectNoHorizontalOverflow(page, `/charts at ${testInfo.project.name}`)
  const content = await rectOf(page, '#app-content')
  expect(cardRect.right, 'the card stays inside the content column').toBeLessThanOrEqual(content.right + 1)
})
