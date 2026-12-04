import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import InvitesPanel from '../InvitesPanel.vue'
import type { Household, Invite } from '@/api/households'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOME: Household = { id: 7, name: 'Home', created_at: '2026-03-02T12:00:00Z', role: 'owner' }

const LEE: Invite = {
  id: 4,
  email: 'lee@example.com',
  role: 'viewer',
  created_at: '2026-12-01T12:00:00Z',
  expires_at: '2026-12-08T12:00:00Z',
  invited_by_user_id: 1,
}

const URL_ONCE = 'https://library.example.com/invite#token=Zq4secret'

const JO_CREATED: Invite = {
  id: 5,
  email: 'jo@example.com',
  role: 'member',
  created_at: '2026-12-03T12:00:00Z',
  expires_at: '2026-12-10T12:00:00Z',
  invited_by_user_id: 1,
  token: 'Zq4secret',
  url: URL_ONCE,
}

describe('InvitesPanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined
  let pending: Invite[]
  let onWrite: (url: string, init: RequestInit) => Response

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    }
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    }
    document.cookie = 'library_csrftoken=csrf-1'
    pending = [{ ...LEE }]
    onWrite = () => {
      throw new Error('unexpected write')
    }
    fetchMock.mockImplementation(async (url: string, init: RequestInit) => {
      if (url === '/api/household/invites' && init.method === 'GET') return jsonResponse(pending)
      return onWrite(url, init)
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountPanel(): Promise<VueWrapper> {
    wrapper = mount(InvitesPanel, { props: { household: HOME, active: true }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  function writes(method: string): Array<[string, RequestInit]> {
    return fetchMock.mock.calls.filter(([, init]) => (init as RequestInit).method === method) as Array<
      [string, RequestInit]
    >
  }

  async function invite(w: VueWrapper, email: string): Promise<void> {
    await w.get('[data-testid="invite-email"]').setValue(email)
    await w.get('[data-testid="invite-create"]').trigger('click')
    await flushPromises()
  }

  it('loads nothing until its tab is showing', async () => {
    wrapper = mount(InvitesPanel, { props: { household: HOME, active: false } })
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(wrapper.get(`[data-testid="invite-row-${LEE.id}"]`).text()).toContain('lee@example.com')
  })

  it('lists the invites waiting to be accepted, with role and expiry', async () => {
    const w = await mountPanel()

    const row = w.get(`[data-testid="invite-row-${LEE.id}"]`)
    expect(row.text()).toContain('lee@example.com')
    expect(row.text()).toContain('Viewer')
    expect(row.text()).toContain('8 Dec 2026')
    expect(w.text()).toContain('Waiting to be accepted')
    expect(w.findAll('th').map((th) => th.text())).toEqual(['Email', 'Role', 'Expires', 'Actions'])
  })

  it('says when no invites are waiting', async () => {
    pending = []
    const w = await mountPanel()

    expect(w.get('[data-testid="invites-empty"]').text()).toBe('No invites are waiting.')
  })

  it('offers admin, member and viewer, with member chosen, and never owner', async () => {
    const w = await mountPanel()

    const select = w.get('[data-testid="invite-role"]')
    expect(select.findAll('option').map((o) => o.text())).toEqual(['Admin', 'Member', 'Viewer'])
    expect((select.element as HTMLSelectElement).value).toBe('member')
  })

  it('asks for an email address before sending anything', async () => {
    const w = await mountPanel()

    await invite(w, '')
    expect(w.text()).toContain('Enter an email address')
    expect(w.get('[data-testid="invite-email"]').attributes('aria-invalid')).toBe('true')

    await invite(w, 'jo at example')
    expect(w.text()).toContain('Enter an email address in the correct format, like name@example.com')

    expect(writes('POST')).toHaveLength(0)
  })

  it('creates the invite, shows its link once, and adds it to the waiting list', async () => {
    onWrite = () => jsonResponse(JO_CREATED, 201)
    const w = await mountPanel()

    await w.get('[data-testid="invite-role"]').setValue('member')
    await invite(w, '  jo@example.com ')

    const [url, init] = writes('POST')[0]!
    expect(url).toBe('/api/household/invites')
    expect(init.body).toBe(JSON.stringify({ email: 'jo@example.com', role: 'member' }))
    const banner = w.get('[data-testid="invite-created"]')
    expect(banner.text()).toContain('Invite link for jo@example.com')
    expect(banner.text()).toContain(
      'Copy it now. It is shown only this once. Library sends no email, so pass it on yourself. It works for 7 days.',
    )
    const link = w.get('[data-testid="invite-link"]')
    expect((link.element as HTMLInputElement).value).toBe(URL_ONCE)
    expect(link.attributes('readonly')).toBeDefined()
    const row = w.get(`[data-testid="invite-row-${JO_CREATED.id}"]`)
    expect(row.text()).toContain('jo@example.com')
    expect(row.text()).toContain('10 Dec 2026')
    expect(row.html()).not.toContain('Zq4secret')
    // Newest first, as the server lists them.
    expect(w.findAll('[data-testid^="invite-row-"]').map((r) => r.attributes('data-testid'))).toEqual([
      'invite-row-5',
      'invite-row-4',
    ])
    expect((w.get('[data-testid="invite-email"]').element as HTMLInputElement).value).toBe('')
  })

  it('makes a whole link from a path, and says it only works where this page does', async () => {
    onWrite = () => jsonResponse({ ...JO_CREATED, url: '/invite#token=Zq4secret' }, 201)
    const w = await mountPanel()

    await invite(w, 'jo@example.com')

    const link = w.get('[data-testid="invite-link"]').element as HTMLInputElement
    expect(link.value).toBe(`${window.location.origin}/invite#token=Zq4secret`)
    expect(w.get('[data-testid="invite-link-local"]').text()).toContain(window.location.host)
  })

  it('adds no such note when the server sent a whole link', async () => {
    const w = await mountPanel()

    await invite(w, 'jo@example.com')

    expect(w.find('[data-testid="invite-link-local"]').exists()).toBe(false)
  })

  it('says the link was not made when the answer carries neither link nor token', async () => {
    onWrite = () => jsonResponse({ ...JO_CREATED, url: undefined, token: undefined }, 201)
    const w = await mountPanel()

    await invite(w, 'jo@example.com')

    expect(w.find('[data-testid="invite-link"]').exists()).toBe(false)
    expect(w.get('[data-testid="invite-error"]').text()).toContain('The invite link wasn’t created')
  })

  it('sends the role chosen', async () => {
    onWrite = () => jsonResponse({ ...JO_CREATED, role: 'viewer' }, 201)
    const w = await mountPanel()

    await w.get('[data-testid="invite-role"]').setValue('viewer')
    await invite(w, 'jo@example.com')

    expect(writes('POST')[0]![1].body).toBe(JSON.stringify({ email: 'jo@example.com', role: 'viewer' }))
  })

  it('copies the link', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    onWrite = () => jsonResponse(JO_CREATED, 201)
    const w = await mountPanel()
    await invite(w, 'jo@example.com')

    await w.get('[data-testid="invite-copy"]').trigger('click')
    await flushPromises()

    expect(writeText).toHaveBeenCalledWith(URL_ONCE)
    expect(w.get('[data-testid="invite-copy-status"]').text()).toBe('Link copied.')
  })

  it('selects the link and says to copy it when the clipboard refuses', async () => {
    vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn().mockRejectedValue(new Error('denied')) } })
    onWrite = () => jsonResponse(JO_CREATED, 201)
    const w = await mountPanel()
    await invite(w, 'jo@example.com')

    await w.get('[data-testid="invite-copy"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="invite-copy-status"]').text()).toBe('Select the link and copy it.')
    const input = w.get('[data-testid="invite-link"]').element as HTMLInputElement
    expect(document.activeElement).toBe(input)
    expect([input.selectionStart, input.selectionEnd]).toEqual([0, URL_ONCE.length])
  })

  it('shows the server’s reason on the email field', async () => {
    const detail = 'Enter an email address in the correct format, like name@example.com'
    onWrite = () => jsonResponse({ detail }, 422)
    const w = await mountPanel()

    await invite(w, 'jo@example.c')

    expect(w.get('#invite-email-error').text()).toBe(detail)
    expect(w.get('[data-testid="invite-email"]').attributes('aria-invalid')).toBe('true')
    expect(w.find('[data-testid="invite-created"]').exists()).toBe(false)
  })

  it('passes on the server’s wait when the household or the address has had too many invites', async () => {
    // docs/api.md §1.26.3: 20 a day per household, 3 a day per address, with Retry-After.
    const detail = 'This household has sent 20 invites today. Try again tomorrow.'
    onWrite = () =>
      new Response(JSON.stringify({ detail }), {
        status: 429,
        headers: { 'Content-Type': 'application/json', 'Retry-After': '3600' },
      })
    const w = await mountPanel()

    await invite(w, 'jo@example.com')

    const error = w.get('[data-testid="invite-error"]')
    expect(error.text()).toBe(detail)
    expect(error.attributes('role')).toBe('alert')
    expect(w.find('[data-testid="invite-created"]').exists()).toBe(false)
    // The address stays, to send once the wait is over.
    expect((w.get('#invite-email').element as HTMLInputElement).value).toBe('jo@example.com')
  })

  it('says the link was not made when the service fails', async () => {
    onWrite = () => jsonResponse({ detail: 'boom' }, 500)
    const w = await mountPanel()

    await invite(w, 'jo@example.com')

    const error = w.get('[data-testid="invite-error"]')
    expect(error.text()).toBe('The invite link wasn’t created. Try again.')
    expect(error.attributes('role')).toBe('alert')
  })

  it('asks before withdrawing an invite, then removes the row', async () => {
    onWrite = () => new Response(null, { status: 204 })
    const w = await mountPanel()

    await w.get(`[data-testid="invite-withdraw-${LEE.id}"]`).trigger('click')
    const dialog = w.get('[data-testid="invite-withdraw-dialog"]')
    expect(dialog.attributes('open')).toBeDefined()
    expect(dialog.text()).toContain('Withdraw the invite for lee@example.com?')
    expect(writes('DELETE')).toHaveLength(0)

    await dialog.get('[data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    expect(writes('DELETE')[0]![0]).toBe(`/api/household/invites/${LEE.id}`)
    expect(w.find(`[data-testid="invite-row-${LEE.id}"]`).exists()).toBe(false)
    expect(w.get('[data-testid="invites-empty"]').text()).toBe('No invites are waiting.')
  })

  it('withdrawing the invite just made hides its link too', async () => {
    onWrite = (_url, init) => (init.method === 'POST' ? jsonResponse(JO_CREATED, 201) : new Response(null, { status: 204 }))
    const w = await mountPanel()
    await invite(w, 'jo@example.com')

    await w.get(`[data-testid="invite-withdraw-${JO_CREATED.id}"]`).trigger('click')
    await w.get('[data-testid="invite-withdraw-dialog"] [data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    expect(w.find('[data-testid="invite-link"]').exists()).toBe(false)
    expect(w.text()).not.toContain(URL_ONCE)
  })

  it('keeps the row and says why when a withdrawal is refused', async () => {
    const detail = 'That invite was already accepted.'
    onWrite = () => jsonResponse({ detail }, 409)
    const w = await mountPanel()

    await w.get(`[data-testid="invite-withdraw-${LEE.id}"]`).trigger('click')
    await w.get('[data-testid="invite-withdraw-dialog"] [data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    const error = w.get('[data-testid="invites-error"]')
    expect(error.text()).toBe(detail)
    expect(error.attributes('role')).toBe('alert')
    expect(w.find(`[data-testid="invite-row-${LEE.id}"]`).exists()).toBe(true)
  })

  it('says so when the invites do not load', async () => {
    fetchMock.mockImplementation(async () => jsonResponse({ detail: 'boom' }, 500))
    const w = await mountPanel()

    expect(w.get('[data-testid="invites-load-error"]').text()).toContain('Invites didn’t load.')
  })
})
