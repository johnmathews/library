/**
 * From a board card's bar to the payments behind it, and counting a doubled
 * payment once (issue #296).
 *
 * A card's chart is too small to drill in place, so a click on one of its
 * bars opens the chart's own page with the drill panel already on that
 * segment. There, an invoice and a receipt for the same amount, counted as
 * two payments, carry a "Count once" suggestion that merges them.
 *
 * The e2e database has no documents with amounts, so every spending and
 * payment request is answered here (`page.route`) and nothing is written to
 * the shared backend. The merge is answered too, and the second `/cell`
 * answer is the merged payment, which is what the server would then return.
 */
import { expect, test, type Page } from '@playwright/test'

import { signIn } from './fixtures/auth'
import { requireStack } from './fixtures/require-stack'

requireStack()

const CHART_ID = 990296
const CHART_NAME = 'Drill fixture'
const MONTHS = ['2026-01-01', '2026-02-01', '2026-03-01']
const INVOICE = 99029601
const RECEIPT = 99029602

const chart = {
  id: CHART_ID,
  name: CHART_NAME,
  question_text: 'What does the software cost each month?',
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

// One band, the same height every month: any point on the middle bar is on it.
const cells = MONTHS.map((period) => ({ period, split_value: 'software', total: '80.00', payments: 2 }))
const chartData = {
  chart_id: CHART_ID,
  grain: 'month',
  split: 'category',
  currency: 'EUR',
  since: MONTHS[0],
  until: '2026-03-31',
  cells,
  splits: [{ value: 'software', label: 'Software', colour: null }],
  total: '240.00',
  payments: 6,
  documents: 6,
  footer: emptyFooter,
}

const document = (id: number, kind: string) => ({
  id,
  title: kind === 'payment_due' ? 'Example Cloud invoice' : 'Example Cloud receipt',
  date: '2026-02-14',
  amount: '40.00',
  currency: 'EUR',
  amount_kind: kind,
  reference: `REF-${id}`,
  is_canonical: true,
})

const cellBody = (payments: { payment_id: number; total: string; documents: unknown[] }[]) => ({
  period: '2026-02-01',
  split_value: 'software',
  total: '80.00',
  label: 'Software',
  colour: null,
  payments,
})

const doubled = cellBody([
  { payment_id: INVOICE, total: '40.00', documents: [document(INVOICE, 'payment_due')] },
  { payment_id: RECEIPT, total: '40.00', documents: [document(RECEIPT, 'payment_made')] },
])
const merged = cellBody([
  {
    payment_id: INVOICE,
    total: '80.00',
    documents: [document(INVOICE, 'payment_due'), { ...document(RECEIPT, 'payment_made'), is_canonical: false }],
  },
])

async function answerSpending(page: Page): Promise<{ cellQueries: URLSearchParams[]; merges: unknown[] }> {
  const cellQueries: URLSearchParams[] = []
  const merges: unknown[] = []
  await page.route(
    (url) => url.pathname === '/api/spending',
    (route) =>
      route.request().method() === 'GET' ? route.fulfill({ json: { charts: [chart] } }) : route.fallback(),
  )
  await page.route(
    (url) => url.pathname === `/api/spending/${CHART_ID}`,
    (route) => route.fulfill({ json: chart }),
  )
  await page.route(
    (url) => url.pathname === `/api/spending/${CHART_ID}/data`,
    (route) => route.fulfill({ json: chartData }),
  )
  await page.route(
    (url) => url.pathname === `/api/spending/${CHART_ID}/cell`,
    (route) => {
      cellQueries.push(new URL(route.request().url()).searchParams)
      return route.fulfill({ json: merges.length === 0 ? doubled : merged })
    },
  )
  await page.route(
    (url) => url.pathname === '/api/payments/merge',
    (route) => {
      merges.push(route.request().postDataJSON())
      return route.fulfill({ json: { payment_id: INVOICE, documents: [] } })
    },
  )
  // The panel's per-document parts: a payment group of one, and no labels.
  await page.route(
    (url) => /^\/api\/documents\/\d+\/(payment|labels)$/.test(url.pathname),
    (route) => {
      const id = Number(new URL(route.request().url()).pathname.split('/')[3])
      return route.request().url().endsWith('/labels')
        ? route.fulfill({ json: { labels: {} } })
        : route.fulfill({
            json: {
              payment_id: id,
              documents: [{ id, title: null, document_date: null, amount_kind: null, reference: null }],
            },
          })
    },
  )
  return { cellQueries, merges }
}

test("a card's bar opens the chart with the panel on that bar, where a doubled payment counts once", async ({
  page,
}) => {
  const { cellQueries, merges } = await answerSpending(page)
  await signIn(page)
  await page.goto('/charts')

  const card = page.getByTestId('spending-card').filter({ hasText: CHART_NAME })
  const plot = card.getByTestId('spending-chart')
  await plot.scrollIntoViewIfNeeded()
  const box = (await plot.boundingBox())!
  // Walk down the middle month's bar until the pointer is on it (the tooltip
  // shows), then click there.
  const tip = page.getByTestId('chart-tooltip')
  let y = box.y + 2
  for (; y < box.y + box.height && (await tip.count()) === 0; y += 3) {
    await page.mouse.move(box.x + box.width / 2, y)
  }
  await expect(tip).toBeVisible()
  await page.mouse.click(box.x + box.width / 2, y - 3)

  // The chart's own page, with the panel open on February's Software bar,
  // and the drill query gone so a reload does not open it again.
  await expect(page).toHaveURL(new RegExp(`/charts/${CHART_ID}$`))
  const panel = page.getByTestId('drill-panel')
  await expect(panel.getByTestId('drill-cell-body')).toBeVisible()
  expect(cellQueries[0]!.get('period')).toBe('2026-02-01')
  expect(cellQueries[0]!.get('split_value')).toBe('software')
  await expect(panel.getByTestId('drill-payment')).toHaveCount(2)

  // The invoice and its receipt for the same amount: count them once.
  const suggestion = panel.getByTestId('drill-count-once')
  await expect(suggestion).toHaveCount(1)
  await suggestion.getByRole('button', { name: 'Count once' }).click()

  await expect(panel.getByTestId('drill-payment')).toHaveCount(1)
  await expect(panel.getByTestId('drill-count-once')).toHaveCount(0)
  expect(merges).toEqual([{ doc_a: INVOICE, doc_b: RECEIPT }])
})

// A document's title in the panel is a link with the `ink` colour of the
// cell total above it. Without one it took a near-black colour in dark mode,
// unreadable on the dark tile.
test('the panel keeps document titles readable in dark mode', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' })
  await answerSpending(page)
  await signIn(page)
  await page.goto(`/charts/${CHART_ID}?drill=2026-02-01&value=software`)
  const panel = page.getByTestId('drill-panel')
  const title = panel.getByRole('link', { name: 'Example Cloud invoice' })
  await expect(title).toBeVisible()
  const colour = (el: Element) => getComputedStyle(el).color
  expect(await title.evaluate(colour)).toBe(await panel.getByTestId('drill-cell-total').evaluate(colour))
})
