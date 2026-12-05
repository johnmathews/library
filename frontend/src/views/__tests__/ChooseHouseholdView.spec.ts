import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { useAuthStore } from '@/stores/auth'
import ChooseHouseholdView from '../ChooseHouseholdView.vue'

const hardNavigateMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: hardNavigateMock,
}))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOUSEHOLDS = [
  { id: 3, name: 'Garden club', role: 'admin', active: false },
  { id: 1, name: 'Home', role: 'owner', active: false },
]

describe('ChooseHouseholdView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let pinia: Pinia
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    pinia = createPinia()
    setActivePinia(pinia)
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'documents', component: { template: '<div />' } },
        { path: '/households/choose', name: 'choose-household', component: ChooseHouseholdView },
      ],
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountAt(path: string, households: unknown = HOUSEHOLDS, status = 200): Promise<VueWrapper> {
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const key = `${init?.method ?? 'GET'} ${url}`
      if (key === 'GET /api/households') return Promise.resolve(jsonResponse(households, status))
      if (key === 'POST /api/auth/active-household') return Promise.resolve(jsonResponse({ id: 1 }))
      throw new Error(`unexpected ${key}`)
    })
    await router.push(path)
    wrapper = mount(ChooseHouseholdView, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  it('asks which household to work in, with nothing chosen yet', async () => {
    const w = await mountAt('/households/choose')

    expect(w.get('h1').text()).toBe('Choose a household')
    expect(w.text()).toContain('You belong to more than one household.')
    expect(w.findAll('button[data-testid^="household-option-"]')).toHaveLength(2)
    expect(w.find('[aria-current]').exists()).toBe(false)
  })

  it('offers Create household to a person who may make one', async () => {
    const w = await mountAt('/households/choose')
    expect(w.find('[data-testid="household-create"]').exists()).toBe(true)
  })

  it('offers a demo account no Create household', async () => {
    useAuthStore().user = {
      id: 9,
      username: 'demo-abc',
      display_name: 'Demo visitor',
      is_admin: false,
      is_demo: true,
      active_household: null,
      preferences: { dashboard_fields: [] },
    }
    const w = await mountAt('/households/choose')
    expect(w.findAll('button[data-testid^="household-option-"]')).toHaveLength(2)
    expect(w.find('[data-testid="household-create"]').exists()).toBe(false)
  })

  it('choosing one loads the page the person was going to, fresh', async () => {
    const w = await mountAt('/households/choose?redirect=/documents/7')

    await w.get('[data-testid="household-option-3"]').trigger('click')
    await flushPromises()

    const call = fetchMock.mock.calls.find(([url]) => url === '/api/auth/active-household')
    expect(call?.[1]?.body).toBe(JSON.stringify({ household_id: 3 }))
    expect(hardNavigateMock).toHaveBeenCalledWith('/documents/7')
  })

  it('never follows a redirect off the site', async () => {
    const w = await mountAt('/households/choose?redirect=https://example.com/')

    await w.get('[data-testid="household-option-1"]').trigger('click')
    await flushPromises()

    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('offers Create household', async () => {
    const w = await mountAt('/households/choose')

    expect(w.find('[data-testid="household-create"]').exists()).toBe(true)
  })

  it('says so when the households cannot be loaded, and offers to try again', async () => {
    const w = await mountAt('/households/choose', { detail: 'boom' }, 500)

    expect(w.text()).toContain('Sorry, there is a problem with the service. Try again.')
    expect(w.find('[data-testid="choose-household-retry"]').exists()).toBe(true)
  })
})
