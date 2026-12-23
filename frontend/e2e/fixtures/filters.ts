import { expect, type Page } from '@playwright/test'

/** The dashboard's filters start closed: open them, unless they already are. */
export async function openFilters(page: Page): Promise<void> {
  const options = page.getByTestId('filter-options')
  await expect(options).toBeVisible()
  if ((await options.getAttribute('aria-expanded')) !== 'true') await options.click()
  await expect(page.getByTestId('filter-panel')).toBeVisible()
}
