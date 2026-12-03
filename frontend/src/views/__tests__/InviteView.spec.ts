import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import InviteView from '../InviteView.vue'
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

const PREVIEW = { household_name: 'Garden club', role: 'member', expires_at: '2026-12-10T10:00:00Z' }

describe('InviteView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    nav.leaving = false
    sessionStorage.clear()
    useAuthStore().user = {
      id: 1,
      username: 'sam',
      display_name: 'Sam Example',
      is_operator: false,
      is_admin: false,
      active_household: { id: 1, name: 'Home', role: 'owner' },
      preferences: { dashboard_fields: [] },
    }
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'documents', component: { template: '<div />' } },
        { path: '/invite', name: 'invite', component: InviteView },
      ],
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function open(hash = '#token=tok-1'): Promise<VueWrapper> {
    await router.push(`/invite${hash}`)
    await router.isReady()
    wrapper = mount(InviteView, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  it('reads the token from the link and shows only the household\'s name and the role', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(PREVIEW))
    const w = await open()

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/invites/preview')
    expect(init.body).toBe(JSON.stringify({ token: 'tok-1' }))
    expect(w.find('h1').text()).toBe('Join Garden club?')
    expect(w.text()).toContain('as a member')
    expect(w.text()).toContain('Sam Example (sam)')
  })

  it('joins, then switches to the household with a fresh page', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(PREVIEW))
      .mockResolvedValueOnce(jsonResponse({ id: 7, name: 'Garden club', role: 'member', active: false }))
      .mockResolvedValueOnce(jsonResponse({ id: 1, username: 'sam' }))
    const w = await open()

    await w.find('[data-testid="invite-join"]').trigger('click')
    await flushPromises()

    const urls = fetchMock.mock.calls.map(([url]) => url)
    expect(urls).toEqual(['/api/invites/preview', '/api/invites/accept', '/api/auth/active-household'])
    expect(fetchMock.mock.calls[2]![1]!.body).toBe(JSON.stringify({ household_id: 7 }))
    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('reads the token kept through sign-in when the link\'s fragment is gone, and forgets it after joining', async () => {
    sessionStorage.setItem('library:invite-token', 'tok-kept')
    fetchMock
      .mockResolvedValueOnce(jsonResponse(PREVIEW))
      .mockResolvedValueOnce(jsonResponse({ id: 7, name: 'Garden club', role: 'member', active: false }))
      .mockResolvedValueOnce(jsonResponse({ id: 1, username: 'sam' }))
    const w = await open('')

    expect((fetchMock.mock.calls[0] as [string, RequestInit])[1].body).toBe(JSON.stringify({ token: 'tok-kept' }))
    await w.find('[data-testid="invite-join"]').trigger('click')
    await flushPromises()

    expect(sessionStorage.getItem('library:invite-token')).toBeNull()
  })

  it.each([404, 410])('forgets the kept token after a %s', async (status) => {
    sessionStorage.setItem('library:invite-token', 'tok-kept')
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'No.' }, status))
    await open('')

    expect(sessionStorage.getItem('library:invite-token')).toBeNull()
  })

  it('forgets the kept token when joining answers 404', async () => {
    sessionStorage.setItem('library:invite-token', 'tok-kept')
    fetchMock
      .mockResolvedValueOnce(jsonResponse(PREVIEW))
      .mockResolvedValueOnce(jsonResponse({ detail: 'This invite does not exist.' }, 404))
    const w = await open('')

    await w.find('[data-testid="invite-join"]').trigger('click')
    await flushPromises()

    expect(sessionStorage.getItem('library:invite-token')).toBeNull()
  })

  it('after a join whose switch failed, trying again only switches', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(PREVIEW))
      .mockResolvedValueOnce(jsonResponse({ id: 7, name: 'Garden club', role: 'member', active: false }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500))
      .mockResolvedValueOnce(jsonResponse({ id: 1, username: 'sam' }))
    const w = await open()

    await w.find('[data-testid="invite-join"]').trigger('click')
    await flushPromises()
    await w.find('[data-testid="invite-join"]').trigger('click')
    await flushPromises()

    const urls = fetchMock.mock.calls.map(([url]) => url)
    expect(urls).toEqual([
      '/api/invites/preview',
      '/api/invites/accept',
      '/api/auth/active-household',
      '/api/auth/active-household',
    ])
    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('says a used, withdrawn or expired link no longer works', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'This invite was used.' }, 410))
    const w = await open()

    expect(w.find('h1').text()).toBe('This invite link no longer works')
    expect(w.text()).toContain('Ask the person who invited you for a new link.')
    expect(w.find('[data-testid="invite-join"]').exists()).toBe(false)
  })

  it('says an unknown link is not an invite', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'Not found.' }, 404))
    const w = await open()

    expect(w.find('h1').text()).toBe('This invite link is not right')
  })

  it('says so without asking the server when the link carries no token', async () => {
    const w = await open('')

    expect(w.find('h1').text()).toBe('This invite link is not right')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('says so when the person is already a member', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse(PREVIEW))
      .mockResolvedValueOnce(jsonResponse({ detail: 'You are already a member.' }, 409))
    const w = await open()

    await w.find('[data-testid="invite-join"]').trigger('click')
    await flushPromises()

    expect(w.find('[data-testid="invite-error"]').text()).toBe('You are already a member.')
  })

  it('goes back to the dashboard on Not now, joining nothing', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(PREVIEW))
    const w = await open()

    await w.find('[data-testid="invite-not-now"]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('documents')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
