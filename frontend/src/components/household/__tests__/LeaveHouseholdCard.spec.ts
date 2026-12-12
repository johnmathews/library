import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import LeaveHouseholdCard from '../LeaveHouseholdCard.vue'
import type { Household } from '@/api/households'
import type { HouseholdRole } from '@/stores/auth'

const hardNavigateMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: hardNavigateMock,
}))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function household(role: HouseholdRole): Household {
  return { id: 7, name: 'Home', created_at: '2026-03-02T12:00:00Z', role }
}

describe('LeaveHouseholdCard', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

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
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  function mountCard(props: { household: Household; onlyOwner?: boolean }): VueWrapper {
    wrapper = mount(LeaveHouseholdCard, { props, attachTo: document.body })
    return wrapper
  }

  it('names the household it leaves', () => {
    const w = mountCard({ household: household('member') })

    expect(w.get('h2').text()).toBe('Leave Home')
    expect(w.text()).toContain('You lose access to its documents.')
  })

  it('keeps the only owner from leaving and says what to do first', async () => {
    const w = mountCard({ household: household('owner'), onlyOwner: true })

    const button = w.get('[data-testid="leave-household"]')
    expect(button.attributes('aria-disabled')).toBe('true')
    expect(w.text()).toContain('A household always keeps an owner. Make someone else an owner before you leave.')
    await button.trigger('click')
    expect(w.get('[data-testid="leave-dialog"]').attributes('open')).toBeUndefined()
  })

  it('asks first, leaves, then loads a fresh page on the dashboard', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    const w = mountCard({ household: household('admin') })

    await w.get('[data-testid="leave-household"]').trigger('click')
    const dialog = w.get('[data-testid="leave-dialog"]')
    expect(dialog.attributes('open')).toBeDefined()
    expect(dialog.text()).toContain('Leave Home?')
    expect(fetchMock).not.toHaveBeenCalled()

    await dialog.get('[data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/household/leave')
    expect(init.method).toBe('POST')
    expect(init.body).toBe(JSON.stringify({ household_id: 7 }))
    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('an owner who is not the only one may leave', () => {
    const w = mountCard({ household: household('owner'), onlyOwner: false })

    expect(w.get('[data-testid="leave-household"]').attributes('aria-disabled')).toBeUndefined()
  })

  it('Cancel leaves nothing', async () => {
    const w = mountCard({ household: household('viewer') })

    await w.get('[data-testid="leave-household"]').trigger('click')
    await w.get('[data-testid="leave-dialog"] [data-testid="confirm-cancel"]').trigger('click')
    await flushPromises()

    expect(fetchMock).not.toHaveBeenCalled()
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })

  it('shows the server’s reason when it refuses, and stays put', async () => {
    const detail = 'You are the only owner of Home. Make someone else an owner first.'
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail }, 409))
    const w = mountCard({ household: household('owner') })

    await w.get('[data-testid="leave-household"]').trigger('click')
    await w.get('[data-testid="leave-dialog"] [data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    const error = w.get('[data-testid="leave-error"]')
    expect(error.text()).toBe(detail)
    expect(error.attributes('role')).toBe('alert')
    expect(hardNavigateMock).not.toHaveBeenCalled()
    expect(w.get('[data-testid="leave-household"]').attributes('aria-disabled')).toBeUndefined()
  })

  it('says leaving did not work when the service fails', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500))
    const w = mountCard({ household: household('member') })

    await w.get('[data-testid="leave-household"]').trigger('click')
    await w.get('[data-testid="leave-dialog"] [data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="leave-error"]').text()).toBe('Leaving Home didn’t work. Try again.')
  })
})
