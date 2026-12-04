const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })

/**
 * An AI spend in US dollars, as the household's AI usage and the operator's
 * AI spend show it: "$1.23"; a spend above 0 that rounds to nothing is
 * "under $0.01", so a little use never reads as none.
 */
export function formatAiSpend(amount: number): string {
  if (amount > 0 && amount < 0.005) return 'under $0.01'
  return usd.format(amount)
}
