import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AdminAiSpendPanel from '../AdminAiSpendPanel.vue'
import type { AdminAiUsage, HouseholdSpend } from '@/api/households'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOME: HouseholdSpend = {
  household_id: 1,
  name: 'Home',
  cap_usd: 5,
  cap_is_default: true,
  settled_usd: 1.17,
  reserved_usd: 0.06,
  remaining_usd: 3.77,
}
const CABIN: HouseholdSpend = {
  household_id: 2,
  name: 'Cabin',
  cap_usd: 20,
  cap_is_default: false,
  settled_usd: 4,
  reserved_usd: 0,
  remaining_usd: 16,
}
const ERASED: HouseholdSpend = {
  household_id: 7,
  name: null,
  cap_usd: 5,
  cap_is_default: true,
  settled_usd: 0.5,
  reserved_usd: 0,
  remaining_usd: 4.5,
}

function adminUsage(): AdminAiUsage {
  return { month: '2026-12', default_cap_usd: 5, households: [HOME, CABIN, ERASED], eval_usd: 0.42 }
}

function cellTexts(w: VueWrapper, id: number): string[] {
  return w.get(`[data-testid="ai-spend-row-${id}"]`).findAll('td').map((td) => td.text())
}

describe('AdminAiSpendPanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    document.cookie = 'library_csrftoken=csrf-1'
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountActive(): Promise<VueWrapper> {
    fetchMock.mockResolvedValueOnce(jsonResponse(adminUsage()))
    wrapper = mount(AdminAiSpendPanel, { props: { active: true }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  function patchCalls(): Array<[string, RequestInit]> {
    return fetchMock.mock.calls.filter(
      ([, init]) => (init as RequestInit | undefined)?.method === 'PATCH',
    ) as Array<[string, RequestInit]>
  }

  it('asks for nothing until its tab shows, then loads once', async () => {
    fetchMock.mockResolvedValue(jsonResponse(adminUsage()))
    wrapper = mount(AdminAiSpendPanel, { props: { active: false } })
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/admin/ai-usage')

    await wrapper.setProps({ active: false })
    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("shows the month, the default cap, every household's spend and the evaluation spend", async () => {
    const w = await mountActive()

    expect(w.get('h2').text()).toBe('December')
    expect(w.text()).toContain('Default cap $5.00 a month.')
    expect(w.findAll('th').map((th) => th.text())).toEqual(['Household', 'Spent', 'Cap', 'Left', 'Actions'])
    expect(cellTexts(w, 1).slice(0, 4)).toEqual(['Home', '$1.23', '$5.00 default', '$3.77'])
    expect(cellTexts(w, 2).slice(0, 4)).toEqual(['Cabin', '$4.00', '$20.00', '$16.00'])
    expect(cellTexts(w, 7).slice(0, 4)).toEqual(['Deleted household', '$0.50', '$5.00 default', '$4.50'])
    expect(w.get('[data-testid="ai-spend-eval"]').text()).toBe('Evaluation commands: $0.42 this month.')
  })

  it('offers no cap change for an erased household', async () => {
    const w = await mountActive()
    expect(w.find('[data-testid="ai-cap-edit-1"]').exists()).toBe(true)
    expect(w.find('[data-testid="ai-cap-edit-7"]').exists()).toBe(false)
  })

  it('changes a cap and shows the row the server answers with', async () => {
    const w = await mountActive()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ ...HOME, cap_usd: 12.5, cap_is_default: false, remaining_usd: 11.27 }),
    )

    await w.get('[data-testid="ai-cap-edit-1"]').trigger('click')
    const input = w.get('[data-testid="ai-cap-input-1"]')
    expect((input.element as HTMLInputElement).value).toBe('5')
    expect(input.attributes('type')).toBe('number')
    expect(input.attributes('min')).toBe('0')
    expect(input.attributes('step')).toBe('0.5')
    const label = w.get(`label[for="${input.attributes('id')}"]`)
    expect(label.text()).toContain('Home')

    await input.setValue('12.5')
    await w.get('[data-testid="ai-cap-save-1"]').trigger('click')
    await flushPromises()

    const [url, init] = patchCalls()[0]!
    expect(url).toBe('/api/admin/households/1/ai-cap')
    expect(init.body).toBe(JSON.stringify({ monthly_ai_cap_usd: 12.5 }))
    expect(w.find('[data-testid="ai-cap-input-1"]').exists()).toBe(false)
    expect(cellTexts(w, 1).slice(0, 4)).toEqual(['Home', '$1.23', '$12.50', '$11.27'])
  })

  it('puts a cap back on the default', async () => {
    const w = await mountActive()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ ...CABIN, cap_usd: 5, cap_is_default: true, remaining_usd: 1 }),
    )

    await w.get('[data-testid="ai-cap-edit-2"]').trigger('click')
    await w.get('[data-testid="ai-cap-default-2"]').trigger('click')
    await flushPromises()

    const [url, init] = patchCalls()[0]!
    expect(url).toBe('/api/admin/households/2/ai-cap')
    expect(init.body).toBe(JSON.stringify({ monthly_ai_cap_usd: null }))
    expect(cellTexts(w, 2).slice(0, 4)).toEqual(['Cabin', '$4.00', '$5.00 default', '$1.00'])
  })

  it('shows the server reason when it refuses a cap, and keeps the editor open', async () => {
    const w = await mountActive()
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'A cap cannot be below 0.' }, 422))

    await w.get('[data-testid="ai-cap-edit-1"]').trigger('click')
    await w.get('[data-testid="ai-cap-input-1"]').setValue('-1')
    await w.get('[data-testid="ai-cap-save-1"]').trigger('click')
    await flushPromises()

    const error = w.get('[data-testid="ai-cap-error-1"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toBe('A cap cannot be below 0.')
    expect(w.find('[data-testid="ai-cap-input-1"]').exists()).toBe(true)
    expect(cellTexts(w, 1)[3]).toBe('$3.77')
  })

  it('asks for a number before sending an empty cap', async () => {
    const w = await mountActive()

    await w.get('[data-testid="ai-cap-edit-1"]').trigger('click')
    await w.get('[data-testid="ai-cap-input-1"]').setValue('')
    await w.get('[data-testid="ai-cap-save-1"]').trigger('click')
    await flushPromises()

    expect(patchCalls()).toHaveLength(0)
    expect(w.get('[data-testid="ai-cap-error-1"]').text()).toBe('Enter the cap in US dollars, 0 or more.')
  })

  it('cancels without sending anything', async () => {
    const w = await mountActive()

    await w.get('[data-testid="ai-cap-edit-1"]').trigger('click')
    await w.get('[data-testid="ai-cap-cancel-1"]').trigger('click')

    expect(patchCalls()).toHaveLength(0)
    expect(w.find('[data-testid="ai-cap-input-1"]').exists()).toBe(false)
    expect(w.find('[data-testid="ai-cap-edit-1"]').exists()).toBe(true)
  })

  it('says the spend did not load when the request fails', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'nope' }, 500))
    wrapper = mount(AdminAiSpendPanel, { props: { active: true } })
    await flushPromises()

    const error = wrapper.get('[data-testid="ai-spend-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toContain("AI spend didn't load")
  })
})
