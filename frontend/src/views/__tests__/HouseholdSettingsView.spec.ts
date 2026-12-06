import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import HouseholdSettingsView from '../HouseholdSettingsView.vue'
import { useAuthStore, type HouseholdRole } from '@/stores/auth'
import { usePageTitle } from '@/composables/usePageTitle'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

// The panels have their own specs; here they only show which tab is mounted.
const panel = (name: string) => ({
  props: ['household', 'active', 'onlyOwner'],
  template: `<div data-testid="panel-${name}" :data-active="String(active)" />`,
})
const STUBS = {
  MembersPanel: panel('members'),
  InvitesPanel: panel('invites'),
  EmailInPanel: panel('email-in'),
  AiUsagePanel: panel('ai-usage'),
  StoragePanel: panel('storage'),
  PdfPasswordsPanel: panel('pdf-passwords'),
  EmailTriagePanel: panel('email-triage'),
  AdminMetadataPanel: panel('taxonomy'),
  ExportPanel: panel('export'),
  LeaveHouseholdCard: panel('leave'),
}

describe('HouseholdSettingsView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let wrapper: VueWrapper | undefined

  beforeEach(async () => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    })
    HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    })
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'documents', component: { template: '<div />' } },
        { path: '/household', name: 'household', component: HouseholdSettingsView },
      ],
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountAs(role: HouseholdRole, path = '/household', isDemo = false): Promise<VueWrapper> {
    useAuthStore().user = {
      id: 1,
      username: 'sam',
      display_name: 'Sam Example',
      is_operator: false,
      is_admin: false,
      is_demo: isDemo,
      active_household: { id: 1, name: 'Home', role },
      preferences: { dashboard_fields: [] },
    }
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/household' && (init?.method ?? 'GET') === 'GET') {
        return Promise.resolve(jsonResponse({ id: 1, name: 'Home', created_at: '2026-03-02T09:00:00Z', role }))
      }
      if (url === '/api/household' && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body)) as { name: string }
        return Promise.resolve(jsonResponse({ id: 1, name: body.name, created_at: '2026-03-02T09:00:00Z', role }))
      }
      throw new Error(`unexpected request ${init?.method ?? 'GET'} ${url}`)
    })
    await router.push(path)
    await router.isReady()
    wrapper = mount(HouseholdSettingsView, {
      global: { plugins: [router], stubs: STUBS },
      attachTo: document.body,
    })
    await flushPromises()
    return wrapper
  }

  const tabLabels = (w: VueWrapper) => w.findAll('[role="tab"]').map((t) => t.text())

  it('claims the page title and names the household with your role in it', async () => {
    const w = await mountAs('owner')

    expect(usePageTitle().pageTitle.value).toBe('Household')
    expect(w.find('[data-testid="household-name"]').text()).toBe('Home')
    expect(w.find('[data-testid="household-your-role"]').text()).toBe('You are its owner.')
  })

  it('shows an owner every tab, Members first and mounted', async () => {
    const w = await mountAs('owner')

    expect(tabLabels(w)).toEqual([
      'Members',
      'Invites',
      'Email-in',
      'AI usage',
      'Storage',
      'Email triage',
      'PDF passwords',
      'Taxonomy',
      'Export and delete',
    ])
    expect(w.find('[data-testid="panel-members"]').attributes('data-active')).toBe('true')
  })

  it('shows an admin every tab but Export and delete', async () => {
    const w = await mountAs('admin')

    expect(tabLabels(w)).toEqual([
      'Members',
      'Invites',
      'Email-in',
      'AI usage',
      'Storage',
      'Email triage',
      'PDF passwords',
      'Taxonomy',
    ])
    expect(w.find('[data-testid="panel-export"]').exists()).toBe(false)
    expect(w.find('[data-testid="panel-storage"]').exists()).toBe(true)
    expect(w.find('[data-testid="panel-pdf-passwords"]').exists()).toBe(true)
  })

  it('shows a member the read-only tabs and no Rename', async () => {
    const w = await mountAs('member')

    expect(tabLabels(w)).toEqual(['Members', 'Email-in', 'AI usage', 'Storage', 'Email triage'])
    expect(w.find('[data-testid="panel-invites"]').exists()).toBe(false)
    expect(w.find('[data-testid="panel-storage"]').exists()).toBe(true)
    expect(w.find('[data-testid="panel-pdf-passwords"]').exists()).toBe(false)
    expect(w.find('[data-testid="panel-taxonomy"]').exists()).toBe(false)
    expect(w.find('[data-testid="household-rename"]').exists()).toBe(false)
  })

  it('shows a viewer no tabs, only the household and how to leave it', async () => {
    const w = await mountAs('viewer')

    expect(tabLabels(w)).toEqual([])
    expect(w.find('[data-testid="panel-storage"]').exists()).toBe(false)
    expect(w.find('[data-testid="panel-pdf-passwords"]').exists()).toBe(false)
    expect(w.find('[data-testid="household-name"]').text()).toBe('Home')
    expect(w.find('[data-testid="panel-leave"]').exists()).toBe(true)
  })

  it('shows a demo account the household but no way to leave it', async () => {
    const w = await mountAs('viewer', '/household', true)

    expect(w.find('[data-testid="household-name"]').text()).toBe('Home')
    expect(w.find('[data-testid="panel-leave"]').exists()).toBe(false)
  })

  it('tells each tab when it shows, so a tab loads only once it is opened', async () => {
    const w = await mountAs('owner')
    expect(w.find('[data-testid="panel-ai-usage"]').attributes('data-active')).toBe('false')

    await w.find('[data-testid="household-tab-ai-usage-btn"]').trigger('click')

    expect(w.find('[data-testid="panel-ai-usage"]').attributes('data-active')).toBe('true')
    expect(w.find('[data-testid="panel-members"]').attributes('data-active')).toBe('false')
  })

  it('opens the tab a link names, like the Ask page\'s link to AI usage', async () => {
    const w = await mountAs('member', '/household?tab=ai-usage')

    expect(w.find('[data-testid="household-tab-ai-usage-btn"]').attributes('aria-selected')).toBe('true')
  })

  it('opens Email-in from the Forward mail card\'s link, for a member', async () => {
    const w = await mountAs('member', '/household?tab=email-in')

    expect(w.find('[data-testid="household-tab-email-in-btn"]').attributes('aria-selected')).toBe('true')
    expect(w.find('[data-testid="panel-email-in"]').attributes('data-active')).toBe('true')
  })

  it('never shows a viewer Email-in, even from a link', async () => {
    const w = await mountAs('viewer', '/household?tab=email-in')

    expect(w.find('[data-testid="panel-email-in"]').exists()).toBe(false)
  })

  it('follows a link to another tab while the page is open', async () => {
    const w = await mountAs('owner')

    await router.push('/household?tab=invites')
    await flushPromises()

    expect(w.find('[data-testid="household-tab-invites-btn"]').attributes('aria-selected')).toBe('true')
  })

  it('tells Storage and PDF passwords when they show, so each loads on first opening', async () => {
    const w = await mountAs('admin')
    expect(w.find('[data-testid="panel-storage"]').attributes('data-active')).toBe('false')
    expect(w.find('[data-testid="panel-pdf-passwords"]').attributes('data-active')).toBe('false')

    await w.find('[data-testid="household-tab-storage-btn"]').trigger('click')
    expect(w.find('[data-testid="panel-storage"]').attributes('data-active')).toBe('true')

    await w.find('[data-testid="household-tab-pdf-passwords-btn"]').trigger('click')
    expect(w.find('[data-testid="panel-pdf-passwords"]').attributes('data-active')).toBe('true')
    expect(w.find('[data-testid="panel-storage"]').attributes('data-active')).toBe('false')
  })

  it('never opens PDF passwords for a member, even from a link', async () => {
    const w = await mountAs('member', '/household?tab=pdf-passwords')

    expect(w.find('[data-testid="panel-pdf-passwords"]').exists()).toBe(false)
    expect(w.find('[data-testid="household-tab-members-btn"]').attributes('aria-selected')).toBe('true')
  })

  it('ignores a tab the role may not see', async () => {
    const w = await mountAs('member', '/household?tab=export')

    expect(w.find('[data-testid="household-tab-members-btn"]').attributes('aria-selected')).toBe('true')
  })

  it('lets an admin rename the household, and the new name shows at once', async () => {
    const w = await mountAs('admin')

    await w.find('[data-testid="household-rename"]').trigger('click')
    await w.find('#household-rename-name').setValue('Cabin')
    await w.find('[data-testid="household-rename-dialog"] form').trigger('submit')
    await flushPromises()

    const patch = fetchMock.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === 'PATCH')
    expect(patch?.[1]?.body).toBe(JSON.stringify({ name: 'Cabin' }))
    expect(w.find('[data-testid="household-name"]').text()).toBe('Cabin')
    expect(useAuthStore().user?.active_household?.name).toBe('Cabin')
    expect(w.find('[data-testid="household-rename-dialog"]').attributes('open')).toBeUndefined()
  })

  it('refuses an empty name without asking the server', async () => {
    const w = await mountAs('owner')

    await w.find('[data-testid="household-rename"]').trigger('click')
    await w.find('#household-rename-name').setValue('  ')
    await w.find('[data-testid="household-rename-dialog"] form').trigger('submit')
    await flushPromises()

    expect(w.text()).toContain('Enter a name for the household')
    expect(fetchMock.mock.calls.some(([, init]) => (init as RequestInit | undefined)?.method === 'PATCH')).toBe(false)
  })

  it('says so when the household cannot be loaded, and tries again', async () => {
    useAuthStore().user = {
      id: 1,
      username: 'sam',
      display_name: 'Sam Example',
      is_operator: false,
      is_admin: false,
      active_household: { id: 1, name: 'Home', role: 'owner' },
      preferences: { dashboard_fields: [] },
    }
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500))
    await router.push('/household')
    wrapper = mount(HouseholdSettingsView, { global: { plugins: [router], stubs: STUBS } })
    await flushPromises()

    expect(wrapper.find('[data-testid="household-load-error"]').exists()).toBe(true)

    fetchMock.mockResolvedValueOnce(
      jsonResponse({ id: 1, name: 'Home', created_at: '2026-03-02T09:00:00Z', role: 'owner' }),
    )
    await wrapper.find('[data-testid="household-retry"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="household-name"]').text()).toBe('Home')
  })
})
