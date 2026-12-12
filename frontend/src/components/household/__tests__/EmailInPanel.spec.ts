import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import EmailInPanel from '../EmailInPanel.vue'
import { useAuthStore, type HouseholdRole } from '@/stores/auth'
import type { MailIn } from '@/api/householdEmail'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOUSEHOLD = { id: 1, name: 'Home', created_at: '2026-03-02T09:00:00Z', role: 'owner' as const }
const ADDRESS = 'dropbox+abcdefghijklmnopqrstuvwxyz@example.com'

function mailIn(over: Partial<MailIn> = {}): MailIn {
  return {
    enabled: true,
    address: ADDRESS,
    previous_address_until: null,
    senders: ['robin@example.com', 'sam@example.com'],
    ...over,
  }
}

/** A promise the test settles by hand, to hold a request in flight. */
function deferred<T>(): { promise: Promise<T>; resolve: (v: T) => void } {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

describe('EmailInPanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined
  let state: MailIn

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    state = mailIn()
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    })
    HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    })
    // The server's side: GET answers the state, PUT replaces the senders
    // (lowercased, sorted, deduplicated), rotate gives a new address.
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (url === '/api/household/email' && method === 'GET') return Promise.resolve(jsonResponse(state))
      if (url === '/api/household/email/senders' && method === 'PUT') {
        const { senders } = JSON.parse(String(init!.body)) as { senders: string[] }
        state = { ...state, senders: [...new Set(senders.map((s) => s.toLowerCase()))].sort() }
        return Promise.resolve(jsonResponse(state))
      }
      if (url === '/api/household/email/rotate' && method === 'POST') {
        state = { ...state, address: 'dropbox+zyxwvutsrqponmlkjihgfedcba@example.com', previous_address_until: '2099-12-10T22:30:00Z' }
        return Promise.resolve(jsonResponse(state))
      }
      throw new Error(`unexpected request ${method} ${url}`)
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountAs(role: HouseholdRole, active = true): Promise<VueWrapper> {
    useAuthStore().user = {
      id: 1,
      username: 'robin',
      display_name: 'Robin Example',
      is_operator: false,
      is_admin: false,
      active_household: { id: 1, name: 'Home', role },
      preferences: { dashboard_fields: [] },
    }
    wrapper = mount(EmailInPanel, {
      props: { household: HOUSEHOLD, active },
      global: { stubs: { RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' } } },
      attachTo: document.body,
    })
    await flushPromises()
    return wrapper
  }

  const puts = () => fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'PUT')
  const putBody = (i: number) => JSON.parse(String((puts()[i]![1] as RequestInit).body)) as { senders: string[] }

  it('loads nothing until the tab first shows', async () => {
    const w = await mountAs('owner', false)
    expect(fetchMock).not.toHaveBeenCalled()
    await w.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await w.setProps({ active: false })
    await w.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('shows the household’s address, read only, and its senders', async () => {
    const w = await mountAs('owner')
    const address = w.get<HTMLInputElement>('[data-testid="email-in-address"]')
    expect(address.element.value).toBe(ADDRESS)
    expect(address.attributes('readonly')).toBeDefined()
    expect(w.get('[data-testid="email-in-address-card"]').text()).toContain('Forward letters and bills here. They are read and filed in Home.')
    const rows = w.findAll('[data-testid^="email-in-sender-row-"]').map((r) => r.find('span').text())
    expect(rows).toEqual(['robin@example.com', 'sam@example.com'])
    expect(w.get('[data-testid="email-in-count"]').text()).toBe('2 of 100 senders')
    expect(w.get('[data-testid="email-in-senders-card"] a').attributes('href')).toBe('/held-emails')
  })

  describe('when mail-in is on but no address can be shown (#267)', () => {
    beforeEach(() => {
      state = mailIn({ address: null })
    })

    it('says there is no address yet instead of an empty box, and an admin gets one in one step', async () => {
      const w = await mountAs('admin')
      expect(w.find('[data-testid="email-in-address"]').exists()).toBe(false)
      expect(w.find('[data-testid="email-in-copy"]').exists()).toBe(false)
      const none = w.get('[data-testid="email-in-no-address"]').text()
      expect(none).toContain('No address yet')
      expect(none).toContain('Get a new address')

      await w.get('[data-testid="email-in-rotate"]').trigger('click')
      await flushPromises()
      // Nothing to warn about losing: no confirmation, straight to the new one.
      expect(w.find('[data-testid="email-in-rotate-dialog"][open]').exists()).toBe(false)
      expect(w.get<HTMLInputElement>('[data-testid="email-in-address"]').element.value).toBe(
        'dropbox+zyxwvutsrqponmlkjihgfedcba@example.com',
      )
      expect(w.find('[data-testid="email-in-no-address"]').exists()).toBe(false)
    })

    it.each(['member', 'viewer'] as const)('tells a %s who can get one, with no button', async (role) => {
      const w = await mountAs(role)
      const none = w.get('[data-testid="email-in-no-address"]').text()
      expect(none).toContain('No address yet')
      expect(none).toContain('An admin or an owner of the household can get a new address.')
      expect(w.find('[data-testid="email-in-rotate"]').exists()).toBe(false)
    })
  })

  // C6: besides the list, every confirmed address of a member who can add
  // documents passes, so neither sentence may say all other mail is held.
  it('says the household’s own confirmed addresses pass too, with senders listed and with none', async () => {
    const w = await mountAs('owner')
    const intro = w.get('[data-testid="email-in-senders-card"] p').text()
    expect(intro).toContain('so does mail from the confirmed email address of anyone in the household who can add documents')
    expect(intro).toContain('Mail from anyone else waits under Held emails')

    state = mailIn({ senders: [] })
    wrapper!.unmount()
    const empty = (await mountAs('owner')).get('[data-testid="email-in-senders-empty"]').text()
    expect(empty).toContain('only mail from the household’s own confirmed addresses comes in')
    expect(empty).not.toContain('all mail')
  })

  it('copies the address, and selects it for copying by hand when the clipboard refuses', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const w = await mountAs('member')
    await w.get('[data-testid="email-in-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(ADDRESS)
    expect(w.get('[data-testid="email-in-copy-status"]').text()).toBe('Address copied.')

    writeText.mockRejectedValue(new Error('denied'))
    await w.get('[data-testid="email-in-copy"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="email-in-copy-status"]').text()).toBe('Select the address and copy it.')
    expect(document.activeElement).toBe(w.get('[data-testid="email-in-address"]').element)
  })

  it('shows a member the address and the list with nothing to change', async () => {
    const w = await mountAs('member')
    expect(w.find('[data-testid="email-in-rotate"]').exists()).toBe(false)
    expect(w.find('[data-testid="email-in-add-form"]').exists()).toBe(false)
    expect(w.find('[data-testid^="email-in-remove-"]').exists()).toBe(false)
    expect(w.get('[data-testid="email-in-senders-card"]').text()).toContain('Only an admin or an owner can change these.')
    expect(w.find('[data-testid="email-in-copy"]').exists()).toBe(true)
  })

  it('says mail-in is not set up, and offers nothing to press, while the server has it off', async () => {
    state = { enabled: false, address: null, previous_address_until: null, senders: [] }
    const w = await mountAs('owner')
    expect(w.get('[data-testid="email-in-off"]').text()).toContain('Mail-in is not set up on this server')
    expect(w.find('[data-testid="email-in-address-card"]').exists()).toBe(false)
    expect(w.find('[data-testid="email-in-senders-card"]').exists()).toBe(false)
    expect(w.findAll('button')).toHaveLength(0)
  })

  it('offers a retry when the address does not load', async () => {
    fetchMock.mockImplementationOnce(() => Promise.resolve(jsonResponse({ detail: 'boom' }, 500)))
    const w = await mountAs('owner')
    expect(w.get('[data-testid="email-in-load-error"]').text()).toContain('The address didn’t load.')
    await w.get('[data-testid="email-in-retry"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="email-in-address"]').exists()).toBe(true)
  })

  describe('a new address', () => {
    it('asks first, then shows the new address and until when the old one keeps working', async () => {
      const w = await mountAs('admin')
      await w.get('[data-testid="email-in-rotate"]').trigger('click')
      const dialog = w.get('[data-testid="email-in-rotate-dialog"]')
      expect(dialog.attributes('open')).toBeDefined()
      expect(dialog.text()).toContain('Get a new address for Home?')
      expect(dialog.text()).toContain('The current address keeps working for 7 days')
      expect(fetchMock.mock.calls.some(([u]) => u === '/api/household/email/rotate')).toBe(false)

      await dialog.get('[data-testid="confirm-accept"]').trigger('click')
      await flushPromises()
      const rotate = fetchMock.mock.calls.find(([u]) => u === '/api/household/email/rotate')!
      expect((rotate[1] as RequestInit).method).toBe('POST')
      expect((rotate[1] as RequestInit).body).toBeUndefined()
      expect(w.get<HTMLInputElement>('[data-testid="email-in-address"]').element.value).toBe(
        'dropbox+zyxwvutsrqponmlkjihgfedcba@example.com',
      )
      const grace = w.get('[data-testid="email-in-grace"]')
      expect(grace.text()).toContain('The old address keeps working until')
      expect(grace.text()).toContain('2099')
    })

    it('does nothing when the question is cancelled', async () => {
      const w = await mountAs('owner')
      await w.get('[data-testid="email-in-rotate"]').trigger('click')
      await w.get('[data-testid="email-in-rotate-dialog"] [data-testid="confirm-cancel"]').trigger('click')
      await flushPromises()
      expect(fetchMock).toHaveBeenCalledTimes(1)
    })

    it('shows no grace note once the old address has stopped', async () => {
      state = mailIn({ previous_address_until: '2020-01-01T00:00:00Z' })
      const w = await mountAs('owner')
      expect(w.find('[data-testid="email-in-grace"]').exists()).toBe(false)
    })

    it('turns to “not set up” when the server answers 503', async () => {
      const w = await mountAs('owner')
      fetchMock.mockImplementationOnce(() =>
        Promise.resolve(jsonResponse({ detail: 'Mail-in is not set up on this server.' }, 503)),
      )
      await w.get('[data-testid="email-in-rotate"]').trigger('click')
      await w.get('[data-testid="email-in-rotate-dialog"] [data-testid="confirm-accept"]').trigger('click')
      await flushPromises()
      expect(w.find('[data-testid="email-in-off"]').exists()).toBe(true)
    })

    it('keeps the address and says so when the rotation fails', async () => {
      const w = await mountAs('owner')
      fetchMock.mockImplementationOnce(() => Promise.resolve(jsonResponse({ detail: 'boom' }, 500)))
      await w.get('[data-testid="email-in-rotate"]').trigger('click')
      await w.get('[data-testid="email-in-rotate-dialog"] [data-testid="confirm-accept"]').trigger('click')
      await flushPromises()
      expect(w.get<HTMLInputElement>('[data-testid="email-in-address"]').element.value).toBe(ADDRESS)
      expect(w.get('[data-testid="email-in-rotate-error"]').text()).toBe('The address wasn’t changed. Try again.')
    })
  })

  describe('senders', () => {
    async function add(w: VueWrapper, value: string): Promise<void> {
      await w.get('#email-in-sender').setValue(value)
      await w.get('[data-testid="email-in-add-form"]').trigger('submit')
      await flushPromises()
    }

    it('adds a sender by sending the whole list, and shows the server’s list back', async () => {
      const w = await mountAs('owner')
      await add(w, '  Post@Bank.example.com ')
      expect(putBody(0)).toEqual({ senders: ['robin@example.com', 'sam@example.com', 'Post@Bank.example.com'] })
      const rows = w.findAll('[data-testid^="email-in-sender-row-"]').map((r) => r.find('span').text())
      expect(rows).toEqual(['post@bank.example.com', 'robin@example.com', 'sam@example.com'])
      expect(w.get<HTMLInputElement>('#email-in-sender').element.value).toBe('')
      expect(w.get('[data-testid="email-in-count"]').text()).toBe('3 of 100 senders')
    })

    it('removes a sender at once by sending the list without it', async () => {
      const w = await mountAs('admin')
      await w.get('[data-testid="email-in-remove-robin@example.com"]').trigger('click')
      await flushPromises()
      expect(putBody(0)).toEqual({ senders: ['sam@example.com'] })
      expect(w.findAll('[data-testid^="email-in-sender-row-"]')).toHaveLength(1)
    })

    it('checks the address before sending it', async () => {
      const w = await mountAs('owner')
      await add(w, '')
      expect(w.get('#email-in-sender-error').text()).toContain('Enter an email address')
      await add(w, 'not-an-address')
      expect(w.get('#email-in-sender-error').text()).toContain('like name@example.com')
      await add(w, 'SAM@example.com')
      expect(w.get('#email-in-sender-error').text()).toContain('SAM@example.com is already on the list')
      expect(puts()).toHaveLength(0)
    })

    it('puts a refusal from the server on the field', async () => {
      const w = await mountAs('owner')
      fetchMock.mockImplementationOnce(() =>
        Promise.resolve(jsonResponse({ detail: [{ msg: 'value is not a valid email address', loc: ['body', 'senders', 2] }] }, 422)),
      )
      await add(w, 'odd@example.com')
      expect(w.get('#email-in-sender-error').text()).toBe(
        'Enter an email address in the correct format, like name@example.com',
      )
      expect(w.get<HTMLInputElement>('#email-in-sender').element.value).toBe('odd@example.com')
    })

    it('keeps the list and says which address was not removed when a save fails', async () => {
      const w = await mountAs('owner')
      fetchMock.mockImplementationOnce(() => Promise.resolve(jsonResponse({ detail: 'boom' }, 500)))
      await w.get('[data-testid="email-in-remove-sam@example.com"]').trigger('click')
      await flushPromises()
      expect(w.findAll('[data-testid^="email-in-sender-row-"]')).toHaveLength(2)
      expect(w.get('[data-testid="email-in-senders-error"]').text()).toBe('sam@example.com wasn’t removed. Try again.')
    })

    it('saves one change at a time: a second click while one is saving sends nothing', async () => {
      const w = await mountAs('owner')
      const held = deferred<Response>()
      fetchMock.mockImplementationOnce(() => held.promise)
      await w.get('[data-testid="email-in-remove-robin@example.com"]').trigger('click')
      // Everything that would change the list is disabled while it saves...
      expect(w.get('[data-testid="email-in-remove-sam@example.com"]').attributes('disabled')).toBeDefined()
      expect(w.get('[data-testid="email-in-add"]').attributes('aria-disabled')).toBe('true')
      // ...and a click that gets through anyway is dropped, not raced.
      await w.get('[data-testid="email-in-remove-sam@example.com"]').trigger('click')
      await w.get('#email-in-sender').setValue('new@example.com')
      await w.get('[data-testid="email-in-add-form"]').trigger('submit')
      expect(puts()).toHaveLength(1)

      held.resolve(jsonResponse({ ...state, senders: ['sam@example.com'] }))
      await flushPromises()
      expect(w.get('[data-testid="email-in-remove-sam@example.com"]').attributes('disabled')).toBeUndefined()
      // The next change starts from what the server answered.
      await w.get('[data-testid="email-in-remove-sam@example.com"]').trigger('click')
      await flushPromises()
      expect(putBody(1)).toEqual({ senders: [] })
      expect(w.get('[data-testid="email-in-senders-card"]').text()).toContain('No one is on the list yet')
    })

    it('stops adding at 100 senders', async () => {
      state = mailIn({ senders: Array.from({ length: 100 }, (_, i) => `p${String(i).padStart(3, '0')}@example.com`) })
      const w = await mountAs('owner')
      expect(w.get('[data-testid="email-in-count"]').text()).toBe('100 of 100 senders')
      expect(w.get('[data-testid="email-in-add"]').attributes('aria-disabled')).toBe('true')
      expect(w.get('[data-testid="email-in-full"]').text()).toBe('The list is full. Remove a sender to add another.')
    })
  })
})
