/**
 * The tooltip on a `/charts` card (issue #294): hovering a bar with several
 * bands shows every row and the Total line, all inside the viewport.
 *
 * The card's chart is 112px tall. Chart.js drew its own tooltip inside that
 * canvas, so a bar with three or more bands lost its last rows and the Total.
 * The tooltip is now HTML over the page (`ChartTooltip.vue`), and this spec
 * measures it in a real browser, where jsdom cannot.
 *
 * The e2e database has no documents with amounts, so the board and the card's
 * data are answered here (`page.route`): one saved chart split six ways, the
 * same six bands in each of three months. Nothing is written to the shared
 * backend, so no other spec sees this card.
 *
 * Runs on chromium@1280, mobile-webkit@375 and tablet-webkit@656, in light and
 * dark, since the tooltip must fit a phone and take each theme's `panel`.
 */
import { expect, test, type Locator, type Page } from '@playwright/test'

import { signIn } from './fixtures/auth'
import { expectNoHorizontalOverflow, viewportOf, type Rect } from './fixtures/layout'
import { requireStack } from './fixtures/require-stack'

requireStack()

const CHART_ID = 990294
const CHART_NAME = 'Tooltip fixture'
const BANDS = ['Rent', 'Energy', 'Insurance', 'Water', 'Phone', 'Streaming']
const MONTHS = ['2026-01-01', '2026-02-01', '2026-03-01']

const chart = {
  id: CHART_ID,
  name: CHART_NAME,
  question_text: 'What do the bills come to each month?',
  rule: { all: [] },
  default_grain: 'month',
  default_split: 'category',
  display_currency: 'EUR',
  ordinal: 0,
}

const emptyFooter = {
  netted_refunds: '0.00',
  refund_count: 0,
  excluded: [],
  unclassified: null,
  uncategorised: null,
  conflicting: null,
  undated: null,
  unaccounted: null,
  unconvertible: [],
}

// Every month carries all six bands, so a pointer anywhere on a bar lists six rows.
const cells = MONTHS.flatMap((period) =>
  BANDS.map((label, i) => ({ period, split_value: label.toLowerCase(), total: `${(6 - i) * 10}.00`, payments: 1 })),
)
const chartData = {
  chart_id: CHART_ID,
  grain: 'month',
  split: 'category',
  currency: 'EUR',
  since: MONTHS[0],
  until: '2026-03-31',
  cells,
  splits: BANDS.map((label) => ({ value: label.toLowerCase(), label, colour: null })),
  total: '630.00',
  payments: cells.length,
  documents: cells.length,
  footer: emptyFooter,
}

async function boxOf(locator: Locator): Promise<Rect> {
  return locator.evaluate((element) => {
    const r = element.getBoundingClientRect()
    return { x: r.x, y: r.y, width: r.width, height: r.height, top: r.top, right: r.right, bottom: r.bottom, left: r.left }
  })
}

async function answerTheBoard(page: Page): Promise<void> {
  await page.route(
    (url) => url.pathname === '/api/spending',
    (route) =>
      route.request().method() === 'GET' ? route.fulfill({ json: { charts: [chart] } }) : route.fallback(),
  )
  await page.route(
    (url) => url.pathname === `/api/spending/${CHART_ID}/data`,
    (route) => route.fulfill({ json: chartData }),
  )
}

for (const scheme of ['light', 'dark'] as const) {
  test(`a card's tooltip shows every row and the total inside the viewport (${scheme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme })
    await answerTheBoard(page)
    await signIn(page)
    await page.goto('/charts')
    await expect(page.locator('html')).toHaveClass(scheme === 'dark' ? /\bdark\b/ : /^(?!.*\bdark\b)/)

    const card = page.getByTestId('spending-card').filter({ hasText: CHART_NAME })
    const plot = card.getByTestId('spending-chart')
    await plot.scrollIntoViewIfNeeded()
    const box = (await plot.boundingBox())!
    // Walk down the middle month's bar until the pointer is on it: where its
    // top lands depends on the axis Chart.js picks, so no fixed point is safe.
    const tip = page.getByTestId('chart-tooltip')
    for (let y = box.y + 2; y < box.y + box.height && (await tip.count()) === 0; y += 4) {
      await page.mouse.move(box.x + box.width / 2, y)
    }
    await expect(tip).toBeVisible()
    await expect(tip.getByTestId('chart-tooltip-row')).toHaveCount(BANDS.length)
    const total = tip.getByTestId('chart-tooltip-footer')
    await expect(total).toHaveText('Total: EUR 210.00')

    // What #294 was about: the last row and the Total are on screen, and so
    // is every edge of the tooltip, though it is taller than the chart.
    const viewport = await viewportOf(page)
    const tipRect = await boxOf(tip)
    expect(tipRect.height, 'the tooltip is taller than the card chart').toBeGreaterThan(box.height)
    for (const [name, rect] of [
      ['tooltip', tipRect],
      ['Total line', await boxOf(total)],
      ['last row', await boxOf(tip.getByTestId('chart-tooltip-row').last())],
    ] as const) {
      expect(rect.left, `${name} left`).toBeGreaterThanOrEqual(0)
      expect(rect.top, `${name} top`).toBeGreaterThanOrEqual(0)
      expect(rect.right, `${name} right`).toBeLessThanOrEqual(viewport.width)
      expect(rect.bottom, `${name} bottom`).toBeLessThanOrEqual(viewport.height)
    }

    // The tooltip ignores the pointer: what a click on it reaches is the page
    // under it, so a click on a bar under the tooltip still drills.
    const underTip = await page.evaluate(
      ([x, y]) => document.elementFromPoint(x, y)?.closest('[data-testid="chart-tooltip"]') === null,
      [tipRect.left + tipRect.width / 2, tipRect.top + tipRect.height / 2],
    )
    expect(underTip, 'a click on the tooltip reaches the page under it').toBe(true)

    // The tooltip is a popover in the theme: the same `panel` fill as the card.
    const fill = (el: Element) => getComputedStyle(el).backgroundColor
    expect(await tip.evaluate(fill)).toBe(await card.evaluate(fill))

    await expectNoHorizontalOverflow(page, `card tooltip (${scheme})`)
  })
}
