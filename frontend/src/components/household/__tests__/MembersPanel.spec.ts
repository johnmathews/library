import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import MembersPanel from '../MembersPanel.vue'
import type { Household, Member } from '@/api/households'
import { useAuthStore, type HouseholdRole, type User } from '@/stores/auth'

const hardNavigateMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: hardNavigateMock,
}))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const SAM: Member = { user_id: 1, username: 'sam', display_name: 'Sam Example', role: 'owner', joined_at: '2026-03-02T12:00:00Z' }
const ALEX: Member = { user_id: 2, username: 'alex', display_name: 'Alex Example', role: 'admin', joined_at: '2026-03-05T12:00:00Z' }
const ROBIN: Member = { user_id: 3, username: 'robin', display_name: 'Robin Example', role: 'member', joined_at: '2026-09-12T12:00:00Z' }
const KIM: Member = { user_id: 4, username: 'kim', display_name: 'Kim Example', role: 'viewer', joined_at: '2026-12-01T12:00:00Z' }
const LEE: Member = { user_id: 5, username: 'lee', display_name: 'Lee Example', role: 'admin', joined_at: '2026-12-02T12:00:00Z' }

function household(role: HouseholdRole): Household {
  return { id: 7, name: 'Home', created_at: '2026-03-02T12:00:00Z', role }
}

function signIn(member: Member): void {
  useAuthStore().user = {
    id: member.user_id,
    username: member.username,
    display_name: member.display_name,
    is_admin: false,
    preferences: {},
  } as unknown as User
}

describe('MembersPanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined
  let members: Member[]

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
    document.cookie = 'library_csrftoken=csrf-1'
    members = [SAM, ALEX, ROBIN, KIM].map((m) => ({ ...m }))
    fetchMock.mockImplementation(async (url: string, init: RequestInit) => {
      if (url === '/api/household/members' && init.method === 'GET') return jsonResponse(members)
      throw new Error(`unexpected ${init.method} ${url}`)
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountPanel(role: HouseholdRole, me: Member = SAM): Promise<VueWrapper> {
    signIn(me)
    wrapper = mount(MembersPanel, { props: { household: household(role), active: true }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  function row(w: VueWrapper, member: Member) {
    return w.get(`[data-testid="member-row-${member.user_id}"]`)
  }

  function roleOptions(w: VueWrapper, member: Member): string[] {
    return w.get(`[data-testid="member-role-${member.user_id}"]`).findAll('option').map((o) => o.text())
  }

  /** Answer the next PATCH or DELETE of a member; the list stays as it is. */
  function answerWrite(response: () => Response): void {
    fetchMock.mockImplementation(async (url: string, init: RequestInit) => {
      if (url === '/api/household/members' && init.method === 'GET') return jsonResponse(members)
      return response()
    })
  }

  it('loads nothing until its tab is showing', async () => {
    signIn(SAM)
    wrapper = mount(MembersPanel, { props: { household: household('owner'), active: false } })
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    await flushPromises()
    await wrapper.setProps({ active: false })
    await wrapper.setProps({ active: true })
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('Robin Example')
  })

  it('shows each member with their username, role and the day they joined', async () => {
    const w = await mountPanel('owner')

    expect(row(w, SAM).text()).toContain('Sam Example')
    expect(row(w, SAM).text()).toContain('sam · you')
    expect(row(w, SAM).text()).toContain('Owner')
    expect(row(w, SAM).text()).toContain('2 Mar 2026')
    expect(row(w, ALEX).text()).toContain('alex')
    expect(row(w, ALEX).text()).not.toContain('you')
    expect(row(w, KIM).text()).toContain('1 Dec 2026')
    expect(w.findAll('th').map((th) => th.text())).toEqual(['Name', 'Role', 'Joined', 'Actions'])
  })

  it('gives an owner a role control and Remove for everyone else, owner included', async () => {
    members.push({ ...LEE, role: 'owner' })
    const w = await mountPanel('owner')

    expect(w.find(`[data-testid="member-role-${SAM.user_id}"]`).exists()).toBe(false)
    expect(w.find(`[data-testid="member-remove-${SAM.user_id}"]`).exists()).toBe(false)
    for (const m of [ALEX, ROBIN, KIM, LEE]) {
      expect(roleOptions(w, m)).toEqual(['Owner', 'Admin', 'Member', 'Viewer'])
      expect(w.find(`[data-testid="member-remove-${m.user_id}"]`).exists()).toBe(true)
    }
  })

  it('an owner makes someone an owner at once, with no Save', async () => {
    answerWrite(() => jsonResponse({ ...ROBIN, role: 'owner' }))
    const w = await mountPanel('owner')

    await w.get(`[data-testid="member-role-${ROBIN.user_id}"]`).setValue('owner')
    await flushPromises()

    const patch = fetchMock.mock.calls.find(([, init]) => (init as RequestInit).method === 'PATCH') as [string, RequestInit]
    expect(patch[0]).toBe(`/api/household/members/${ROBIN.user_id}`)
    expect(patch[1].body).toBe(JSON.stringify({ role: 'owner' }))
    expect((w.get(`[data-testid="member-role-${ROBIN.user_id}"]`).element as HTMLSelectElement).value).toBe('owner')
    expect(w.find('[data-testid="members-error"]').exists()).toBe(false)
  })

  it('an admin cannot touch an owner or another admin, and cannot grant owner', async () => {
    members.push({ ...LEE })
    const w = await mountPanel('admin', ALEX)

    // Owner and the other admin: plain text, no Remove.
    for (const m of [SAM, LEE]) {
      expect(w.find(`[data-testid="member-role-${m.user_id}"]`).exists()).toBe(false)
      expect(w.find(`[data-testid="member-remove-${m.user_id}"]`).exists()).toBe(false)
    }
    expect(row(w, SAM).text()).toContain('Owner')
    // Own row: nothing to press.
    expect(w.find(`[data-testid="member-role-${ALEX.user_id}"]`).exists()).toBe(false)
    expect(w.find(`[data-testid="member-remove-${ALEX.user_id}"]`).exists()).toBe(false)
    // Members and viewers: admin, member or viewer.
    for (const m of [ROBIN, KIM]) {
      expect(roleOptions(w, m)).toEqual(['Admin', 'Member', 'Viewer'])
      expect(w.find(`[data-testid="member-remove-${m.user_id}"]`).exists()).toBe(true)
    }
  })

  it.each(['member', 'viewer'] as const)('a %s sees the members read-only', async (role) => {
    const me = { ...ROBIN, role }
    members[2] = me
    const w = await mountPanel(role, me)

    expect(w.findAll('select')).toHaveLength(0)
    expect(w.findAll('[data-testid^="member-remove-"]')).toHaveLength(0)
    expect(row(w, ALEX).text()).toContain('Admin')
    expect(row(w, KIM).text()).toContain('Viewer')
  })

  it('shows the server’s reason when a role change is refused, and puts the role back', async () => {
    const detail = 'Home must keep an owner. Make someone else an owner first.'
    members.push({ ...LEE, role: 'owner' })
    answerWrite(() => jsonResponse({ detail }, 409))
    const w = await mountPanel('owner')

    await w.get(`[data-testid="member-role-${LEE.user_id}"]`).setValue('member')
    await flushPromises()

    const error = w.get('[data-testid="members-error"]')
    expect(error.text()).toBe(detail)
    expect(error.attributes('role')).toBe('alert')
    expect((w.get(`[data-testid="member-role-${LEE.user_id}"]`).element as HTMLSelectElement).value).toBe('owner')
  })

  it('asks before removing a member, then drops the row', async () => {
    answerWrite(() => new Response(null, { status: 204 }))
    const w = await mountPanel('owner')

    await w.get(`[data-testid="member-remove-${ROBIN.user_id}"]`).trigger('click')
    const dialog = w.get('[data-testid="remove-member-dialog"]')
    expect(dialog.attributes('open')).toBeDefined()
    expect(dialog.text()).toContain('Remove Robin Example from Home?')
    expect(dialog.text()).toContain('API tokens and app connections')
    expect(fetchMock.mock.calls.some(([, init]) => (init as RequestInit).method === 'DELETE')).toBe(false)

    await dialog.get('[data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    const del = fetchMock.mock.calls.find(([, init]) => (init as RequestInit).method === 'DELETE') as [string, RequestInit]
    expect(del[0]).toBe(`/api/household/members/${ROBIN.user_id}`)
    expect(w.find(`[data-testid="member-row-${ROBIN.user_id}"]`).exists()).toBe(false)
    expect(w.text()).not.toContain('Robin Example')
    expect(dialog.attributes('open')).toBeUndefined()
  })

  it('Cancel removes no one', async () => {
    const w = await mountPanel('owner')

    await w.get(`[data-testid="member-remove-${ROBIN.user_id}"]`).trigger('click')
    await w.get('[data-testid="remove-member-dialog"] [data-testid="confirm-cancel"]').trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(w.find(`[data-testid="member-row-${ROBIN.user_id}"]`).exists()).toBe(true)
    expect(w.get('[data-testid="remove-member-dialog"]').attributes('open')).toBeUndefined()
  })

  it('keeps the row and says why when a removal is refused', async () => {
    const detail = 'Your role may not remove an admin.'
    answerWrite(() => jsonResponse({ detail }, 403))
    const w = await mountPanel('owner')

    await w.get(`[data-testid="member-remove-${KIM.user_id}"]`).trigger('click')
    await w.get('[data-testid="remove-member-dialog"] [data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="members-error"]').text()).toBe(detail)
    expect(w.find(`[data-testid="member-row-${KIM.user_id}"]`).exists()).toBe(true)
  })

  it('keeps the only owner from leaving, until someone else is an owner', async () => {
    answerWrite(() => jsonResponse({ ...ALEX, role: 'owner' }))
    const w = await mountPanel('owner')

    const leave = () => w.get('[data-testid="leave-household"]')
    expect(leave().attributes('aria-disabled')).toBe('true')
    expect(w.text()).toContain('A household always keeps an owner. Make someone else an owner before you leave.')

    await w.get(`[data-testid="member-role-${ALEX.user_id}"]`).setValue('owner')
    await flushPromises()

    expect(leave().attributes('aria-disabled')).toBeUndefined()
    expect(w.text()).not.toContain('A household always keeps an owner.')
  })

  it('lets an admin leave even when there is one owner', async () => {
    const w = await mountPanel('admin', ALEX)

    expect(w.get('[data-testid="leave-household"]').attributes('aria-disabled')).toBeUndefined()
  })

  it('says so when the members do not load', async () => {
    fetchMock.mockImplementation(async () => jsonResponse({ detail: 'boom' }, 500))
    const w = await mountPanel('owner')

    expect(w.get('[data-testid="members-load-error"]').text()).toContain('Members didn’t load.')
    fetchMock.mockImplementation(async () => jsonResponse(members))
    await w.get('[data-testid="members-retry"]').trigger('click')
    await flushPromises()

    expect(w.find('[data-testid="members-load-error"]').exists()).toBe(false)
    expect(row(w, ROBIN).text()).toContain('Robin Example')
  })
})
