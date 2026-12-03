import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import NewHouseholdView from '../NewHouseholdView.vue'
import { useAuthStore } from '@/stores/auth'

const nav = vi.hoisted(() => ({ leaving: false, hardNavigate: vi.fn() }))
const hardNavigateMock = nav.hardNavigate
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: (url: string) => {
    nav.leaving = true
    nav.hardNavigate(url)
  },
  isLeaving: () => nav.leaving,
}))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('NewHouseholdView', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    nav.leaving = false
    useAuthStore().user = {
      id: 1,
      username: 'sam',
      display_name: 'Sam Example',
      is_operator: false,
      is_admin: false,
      active_household: null,
      preferences: { dashboard_fields: [] },
    }
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  function mountView(): VueWrapper {
    wrapper = mount(NewHouseholdView, { attachTo: document.body })
    return wrapper
  }

  it('says why the page shows, and how else to get a household', () => {
    const w = mountView()

    expect(w.find('h1').text()).toBe('Create your household')
    expect(w.text()).toContain('You are not in a household yet.')
    expect(w.text()).toContain('ask someone to send you an invite link')
  })

  it('creates the household, then loads its dashboard fresh', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ id: 4, name: 'Home', role: 'owner', active: true }, 201))
      .mockResolvedValueOnce(jsonResponse({ id: 1, username: 'sam' }))
    const w = mountView()

    await w.find('#new-household-name').setValue('Home')
    await w.find('form').trigger('submit')
    await flushPromises()

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/households')
    expect(init.body).toBe(JSON.stringify({ name: 'Home' }))
    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('asks for a name before asking the server', async () => {
    const w = mountView()

    await w.find('form').trigger('submit')
    await flushPromises()

    expect(w.text()).toContain('Enter a name for the household')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('shows the server\'s reason when it refuses the name', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'Enter a name of 120 characters or fewer.' }, 422))
    const w = mountView()

    await w.find('#new-household-name').setValue('Home')
    await w.find('form').trigger('submit')
    await flushPromises()

    expect(w.find('[data-testid="new-household-error"]').text()).toBe('Enter a name of 120 characters or fewer.')
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })

  it('offers to sign in as someone else', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    const w = mountView()

    await w.find('[data-testid="new-household-sign-out"]').trigger('click')
    await flushPromises()

    expect(hardNavigateMock).toHaveBeenCalledWith('/login')
  })
})
