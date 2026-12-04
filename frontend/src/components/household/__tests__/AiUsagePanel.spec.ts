import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AiUsagePanel from '../AiUsagePanel.vue'
import type { AiUsage, Household } from '@/api/households'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOME: Household = { id: 1, name: 'Home', created_at: '2026-01-01T00:00:00Z', role: 'member' }

function usage(overrides: Partial<AiUsage> = {}): AiUsage {
  return {
    household_id: 1,
    month: '2026-12',
    cap_usd: 5,
    cap_is_default: true,
    settled_usd: 1.17,
    reserved_usd: 0.06,
    remaining_usd: 3.77,
    by_surface: [
      { surface: 'ask', calls: 12, settled_usd: 0.3, reserved_usd: 0 },
      { surface: 'chart_draft', calls: 2, settled_usd: 0.02, reserved_usd: 0.01 },
      { surface: 'extraction', calls: 41, settled_usd: 0.9, reserved_usd: 0 },
    ],
    ...overrides,
  }
}

describe('AiUsagePanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountActive(body: AiUsage): Promise<VueWrapper> {
    fetchMock.mockResolvedValue(jsonResponse(body))
    wrapper = mount(AiUsagePanel, { props: { household: HOME, active: true } })
    await flushPromises()
    return wrapper
  }

  it('asks for nothing until its tab shows, then loads once', async () => {
    fetchMock.mockResolvedValue(jsonResponse(usage()))
    wrapper = mount(AiUsagePanel, { props: { household: HOME, active: false } })
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/household/ai-usage')

    await wrapper.setProps({ active: false })
    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('shows the month, the spend against the cap, and what is left', async () => {
    const w = await mountActive(usage())

    expect(w.get('h2').text()).toBe('December')
    expect(w.get('[data-testid="ai-usage-spent"]').text()).toBe('$1.23')
    expect(w.text()).toContain('of $5.00 used')
    const left = w.get('[data-testid="ai-usage-left"]').text()
    expect(left).toContain('$3.77 left.')
    expect(left).toContain("The cap is the server's default.")
    expect(left).toContain('It starts again on 1 January.')
    expect(left).toContain('Ask and chart drafts stop when it runs out.')
  })

  it('names a cap the operator set', async () => {
    const w = await mountActive(usage({ month: '2027-03', cap_is_default: false, cap_usd: 20 }))

    expect(w.get('h2').text()).toBe('March')
    expect(w.text()).toContain('of $20.00 used')
    const left = w.get('[data-testid="ai-usage-left"]').text()
    expect(left).toContain('The operator set this cap.')
    expect(left).not.toContain('default')
    expect(left).toContain('It starts again on 1 April.')
  })

  it('draws the meter as the share of the cap used, for screen readers too', async () => {
    const w = await mountActive(usage({ settled_usd: 1.2, reserved_usd: 0.05, cap_usd: 5 }))

    const meter = w.get('[data-testid="ai-usage-meter"]')
    expect(meter.attributes('role')).toBe('meter')
    expect(meter.attributes('aria-valuemin')).toBe('0')
    expect(meter.attributes('aria-valuemax')).toBe('100')
    expect(meter.attributes('aria-valuenow')).toBe('25')
    expect(meter.attributes('aria-label')).toBe("25% of this month's AI budget used")
    expect((meter.get('span').element as HTMLElement).style.width).toBe('25%')
  })

  it('fills the meter no further than the cap when spend runs over it', async () => {
    const w = await mountActive(usage({ settled_usd: 6.5, reserved_usd: 0.2, cap_usd: 5, remaining_usd: 0 }))

    const meter = w.get('[data-testid="ai-usage-meter"]')
    expect(meter.attributes('aria-valuenow')).toBe('100')
    expect((meter.get('span').element as HTMLElement).style.width).toBe('100%')
    expect(w.get('[data-testid="ai-usage-spent"]').text()).toBe('$6.70')
    expect(w.get('[data-testid="ai-usage-left"]').text()).toContain('$0.00 left.')
  })

  it('lists each feature by a plain name with its calls and spend', async () => {
    const w = await mountActive(
      usage({
        by_surface: [
          { surface: 'ask', calls: 12, settled_usd: 0.3, reserved_usd: 0 },
          { surface: 'chart_draft', calls: 2, settled_usd: 0.02, reserved_usd: 0.01 },
          { surface: 'extraction', calls: 41, settled_usd: 0.9, reserved_usd: 0 },
          { surface: 'ask_title', calls: 3, settled_usd: 0.004, reserved_usd: 0 },
          { surface: 'new_thing', calls: 1, settled_usd: 0, reserved_usd: 0 },
        ],
      }),
    )

    expect(w.findAll('th').map((th) => th.text())).toEqual(['Feature', 'Calls', 'Spent'])
    const cells = (key: string): string[] =>
      w.get(`[data-testid="ai-surface-${key}"]`).findAll('td').map((td) => td.text())
    expect(cells('ask')).toEqual(['Ask', '12', '$0.30'])
    expect(cells('chart_draft')).toEqual(['Chart drafts', '2', '$0.03'])
    expect(cells('extraction')).toEqual(['Reading new documents', '41', '$0.90'])
    expect(cells('ask_title')).toEqual(['Naming Ask conversations', '3', 'under $0.01'])
    expect(cells('new_thing')).toEqual(['New thing', '1', '$0.00'])
  })

  it('says so when no AI call was made this month', async () => {
    const w = await mountActive(
      usage({ settled_usd: 0, reserved_usd: 0, remaining_usd: 5, by_surface: [] }),
    )

    expect(w.get('[data-testid="ai-usage-empty"]').text()).toBe('No AI calls yet this month.')
    expect(w.find('[data-testid="ai-usage-empty"]').element.closest('table')).toBeNull()
    expect(w.get('[data-testid="ai-usage-spent"]').text()).toBe('$0.00')
    expect(w.get('[data-testid="ai-usage-meter"]').attributes('aria-valuenow')).toBe('0')
  })

  it('shows a small spend as under a cent', async () => {
    const w = await mountActive(usage({ settled_usd: 0.003, reserved_usd: 0, remaining_usd: 4.997 }))
    expect(w.get('[data-testid="ai-usage-spent"]').text()).toBe('under $0.01')
  })

  it('says the usage did not load when the request fails', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'boom' }, 500))
    wrapper = mount(AiUsagePanel, { props: { household: HOME, active: true } })
    await flushPromises()

    const error = wrapper.get('[data-testid="ai-usage-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toContain("AI usage didn't load")
  })
})
