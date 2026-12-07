import type { Ref } from 'vue'
import { useStorage } from '@vueuse/core'
import { useCurrencyOptions } from '@/composables/useCurrencyOptions'

/** Kept from when only the board read it, so a choice already made survives. */
export const CHARTS_CURRENCY_STORAGE_KEY = 'library:charts-board-currency'

/**
 * The currency the charts are shown in, on the board and on a chart's page.
 *
 * A per-machine display preference, persisted in `localStorage` like
 * `useCurrencyOptions`: the API converts each chart's money into whatever
 * currency a request names, at each document's own date, so this never
 * changes a saved chart. It is also the currency a chart drafted on the board
 * is created in. Defaults to the first configured option (`EUR`).
 *
 * `useStorage` keeps every instance on one key in step within the page, so a
 * currency picked on a chart's page is the board's when the owner goes back.
 */
export function useChartsCurrency(): Ref<string> {
  const { options } = useCurrencyOptions()
  return useStorage<string>(CHARTS_CURRENCY_STORAGE_KEY, options.value[0] ?? 'EUR')
}
