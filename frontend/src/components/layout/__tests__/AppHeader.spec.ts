import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import AppHeader from '../AppHeader.vue'
import { useJobsStore, type DocumentEvent } from '@/stores/jobs'
import { usePageTitle } from '@/composables/usePageTitle'
import { useAuthStore } from '@/stores/auth'

const hardNavigateMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: hardNavigateMock,
}))

function docEvent(id: number, status: string, title: string): DocumentEvent {
  return { document_id: id, event: 'status_changed', status, title }
}

beforeEach(() => {
  if (!window.matchMedia) {
    window.matchMedia = (() => ({
      matches: false,
      media: '',
      addEventListener() {},
      removeEventListener() {},
      addListener() {},
      removeListener() {},
      dispatchEvent() {
        return false
      },
    })) as unknown as typeof window.matchMedia
  }
})

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/', name: 'documents', component: { template: '<div/>' } },
    { path: '/settings', name: 'settings', component: { template: '<div/>' } },
    { path: '/login', name: 'login', component: { template: '<div/>' } },
    { path: '/jobs', name: 'jobs', component: { template: '<div/>' } },
    { path: '/documents/:id', name: 'document-detail', component: { template: '<div/>' } },
  ],
})

describe('AppHeader', () => {
  it('emits open-search when the search button is clicked', async () => {
    setActivePinia(createPinia())
    await router.push('/')
    await router.isReady()
    const wrapper = mount(AppHeader, { props: { sidebarOpen: false }, global: { plugins: [router] } })
    await wrapper.get('[data-testid="header-search-button"]').trigger('click')
    expect(wrapper.emitted('open-search')).toBeTruthy()
  })
  it('emits toggle-sidebar from the hamburger', async () => {
    setActivePinia(createPinia())
    await router.push('/')
    await router.isReady()
    const wrapper = mount(AppHeader, { props: { sidebarOpen: false }, global: { plugins: [router] } })
    await wrapper.get('[aria-controls="sidebar"]').trigger('click')
    expect(wrapper.emitted('toggle-sidebar')).toBeTruthy()
  })

  it('hides the jobs indicator when nothing is running', async () => {
    setActivePinia(createPinia())
    await router.push('/')
    await router.isReady()
    const wrapper = mount(AppHeader, { props: { sidebarOpen: false }, global: { plugins: [router] } })
    expect(wrapper.find('[data-testid="header-jobs-button"]').exists()).toBe(false)
  })

  it('shows a count badge and dropdown of active jobs when work is in flight', async () => {
    setActivePinia(createPinia())
    const jobs = useJobsStore()
    jobs.handle(docEvent(1, 'ocr', 'Invoice'))
    jobs.handle(docEvent(2, 'extract', 'Receipt'))
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppHeader, { props: { sidebarOpen: false }, global: { plugins: [router] } })
    expect(wrapper.get('[data-testid="header-jobs-count"]').text()).toBe('2')

    await wrapper.get('[data-testid="header-jobs-button"]').trigger('click')
    const items = wrapper.findAll('[data-testid="header-jobs-item"]')
    expect(items).toHaveLength(2)
    expect(wrapper.text()).toContain('Invoice')
    expect(wrapper.text()).toContain('Receipt')
    expect(wrapper.get('[data-testid="header-jobs-viewall"]').attributes('href')).toBe('/jobs')
  })

  it('renders the claimed page title as the page h1', async () => {
    const { claimPageTitle, releasePageTitle } = usePageTitle()
    const view = Symbol('view')
    claimPageTitle(view, 'Ask', 'ask-title')
    const wrapper = mount(AppHeader, { props: { sidebarOpen: false }, global: { plugins: [router] } })
    const h1 = wrapper.get('[data-testid="app-bar-title"]')
    expect(h1.element.tagName).toBe('H1')
    expect(h1.text()).toBe('Ask')
    expect(h1.attributes('id')).toBe('ask-title')
    // It must be the element that yields when the bar is tight, so a long
    // title cannot push the search/theme/user cluster off a phone.
    expect(h1.classes()).toContain('truncate')
    releasePageTitle(view)
  })

  it('shows no title when the view claims none', () => {
    // Detail views carry their own hero title; the bar stays empty rather than
    // naming a section you are not on.
    const wrapper = mount(AppHeader, { props: { sidebarOpen: false }, global: { plugins: [router] } })
    expect(wrapper.find('[data-testid="app-bar-title"]').exists()).toBe(false)
  })

  describe('the household part of the user menu', () => {
    const fetchMock = vi.fn()

    function jsonResponse(body: unknown, status = 200): Response {
      return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
    }

    const HOUSEHOLDS = [
      { id: 3, name: 'Garden club', role: 'admin', active: false },
      { id: 1, name: 'Home', role: 'owner', active: true },
      { id: 2, name: "Parents' flat", role: 'member', active: false },
    ]

    beforeEach(() => {
      setActivePinia(createPinia())
      vi.stubGlobal('fetch', fetchMock)
      fetchMock.mockReset()
      hardNavigateMock.mockReset()
      HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
        this.setAttribute('open', '')
      }
      HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
        this.removeAttribute('open')
      }
      useAuthStore().user = {
        id: 1,
        username: 'sam',
        display_name: 'Sam Example',
        is_admin: false,
        active_household: { id: 1, name: 'Home', role: 'owner' },
        preferences: { dashboard_fields: [] },
      }
    })

    afterEach(() => vi.unstubAllGlobals())

    async function openMenu() {
      fetchMock.mockImplementation((url: string, init?: RequestInit) => {
        const key = `${init?.method ?? 'GET'} ${url}`
        if (key === 'GET /api/households') return Promise.resolve(jsonResponse(HOUSEHOLDS))
        if (key === 'POST /api/auth/active-household') return Promise.resolve(jsonResponse({ id: 1 }))
        if (key === 'POST /api/auth/logout') return Promise.resolve(new Response(null, { status: 204 }))
        throw new Error(`unexpected ${key}`)
      })
      await router.push('/')
      await router.isReady()
      const wrapper = mount(AppHeader, {
        props: { sidebarOpen: false },
        global: { plugins: [router] },
        attachTo: document.body,
      })
      await wrapper.get('#header-user-menu-button').trigger('click')
      await flushPromises()
      return wrapper
    }

    it('lists every household with the one in use marked current', async () => {
      const w = await openMenu()

      const menu = w.get('#header-user-menu-dropdown')
      expect(menu.text()).toContain('Household')
      expect(menu.findAll('[data-household-row]')).toHaveLength(3)
      expect(menu.get('[data-testid="household-current"]').text()).toContain('Home')
      w.unmount()
    })

    it('switches with one press, landing on a fresh dashboard', async () => {
      const w = await openMenu()

      await w.get('[data-testid="household-option-2"]').trigger('click')
      await flushPromises()

      const call = fetchMock.mock.calls.find(([url]) => url === '/api/auth/active-household')
      expect(call?.[1]?.body).toBe(JSON.stringify({ household_id: 2 }))
      expect(hardNavigateMock).toHaveBeenCalledWith('/')
      w.unmount()
    })

    it('says so in the menu when a switch is refused, and stays put', async () => {
      const w = await openMenu()
      fetchMock.mockImplementation(() =>
        Promise.resolve(jsonResponse({ detail: 'You are not a member of that household.' }, 403)),
      )

      await w.get('[data-testid="household-option-2"]').trigger('click')
      await flushPromises()

      expect(w.get('[data-testid="household-switch-error"]').text()).toContain('not a member')
      expect(hardNavigateMock).not.toHaveBeenCalled()
      w.unmount()
    })

    it('Create household opens the create dialog', async () => {
      const w = await openMenu()

      await w.get('[data-testid="household-create"]').trigger('click')
      await flushPromises()

      expect(w.get('[data-testid="household-create-dialog"]').attributes('open')).toBeDefined()
      w.unmount()
    })

    it('offers a demo account no Create household: it may not own one', async () => {
      useAuthStore().user = { ...useAuthStore().user!, is_demo: true, active_household: { id: 1, name: 'Home', role: 'viewer' } }
      const w = await openMenu()

      expect(w.find('[data-testid="household-create"]').exists()).toBe(false)
      expect(w.get('#header-user-menu-dropdown').findAll('[data-household-row]')).toHaveLength(3)
      w.unmount()
    })

    it('Sign out loads the sign-in page fresh', async () => {
      const w = await openMenu()

      await w.get('[data-testid="header-sign-out"]').trigger('click')
      await flushPromises()

      expect(hardNavigateMock).toHaveBeenCalledWith('/login')
      w.unmount()
    })
  })
})
