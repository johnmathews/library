import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import CreateHouseholdDialog from '../CreateHouseholdDialog.vue'

const hardNavigateMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: hardNavigateMock,
}))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('CreateHouseholdDialog', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    // jsdom has no showModal/close; model them on the open attribute.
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

  async function mountOpen(): Promise<VueWrapper> {
    wrapper = mount(CreateHouseholdDialog, { props: { open: false }, attachTo: document.body })
    await wrapper.setProps({ open: true })
    return wrapper
  }

  it('opens with the name field focused and says who will own it', async () => {
    const w = await mountOpen()

    expect(w.find('dialog').attributes('open')).toBeDefined()
    expect(w.find('h2').text()).toBe('Create a household')
    expect(w.text()).toContain('You will be its owner. You can rename it later.')
    expect(document.activeElement).toBe(w.find('#household-name').element)
  })

  it('creates the household, then switches to it with a fresh page load', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ id: 9, name: 'Cabin', role: 'owner', active: false }, 201))
      .mockResolvedValueOnce(jsonResponse({ id: 1, username: 'anna' }))
    const w = await mountOpen()

    await w.find('#household-name').setValue('  Cabin  ')
    await w.find('form').trigger('submit')
    await flushPromises()

    const [createUrl, createInit] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(createUrl).toBe('/api/households')
    expect(createInit.body).toBe(JSON.stringify({ name: 'Cabin' }))
    const [switchUrl, switchInit] = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(switchUrl).toBe('/api/auth/active-household')
    expect(switchInit.body).toBe(JSON.stringify({ household_id: 9 }))
    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('asks for a name before sending anything', async () => {
    const w = await mountOpen()

    await w.find('form').trigger('submit')
    await flushPromises()

    expect(fetchMock).not.toHaveBeenCalled()
    expect(w.text()).toContain('Enter a name for the household')
    expect(w.find('#household-name').attributes('aria-invalid')).toBe('true')
  })

  it('refuses a name longer than the server takes', async () => {
    const w = await mountOpen()

    await w.find('#household-name').setValue('x'.repeat(121))
    await w.find('form').trigger('submit')
    await flushPromises()

    expect(fetchMock).not.toHaveBeenCalled()
    expect(w.text()).toContain('Enter a name of 120 characters or fewer')
  })

  it('shows what went wrong and stays open when the server refuses', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500))
    const w = await mountOpen()

    await w.find('#household-name').setValue('Cabin')
    await w.find('form').trigger('submit')
    await flushPromises()

    expect(w.text()).toContain('Sorry, there is a problem with the service. Try again.')
    expect(w.find('dialog').attributes('open')).toBeDefined()
    expect(hardNavigateMock).not.toHaveBeenCalled()
    expect(w.find('[data-testid="household-create-submit"]').attributes('disabled')).toBeUndefined()
  })

  it('after a failed switch, trying again only switches: it never makes a second household', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ id: 9, name: 'Cabin', role: 'owner', active: false }, 201))
      .mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500))
      .mockResolvedValueOnce(jsonResponse({ id: 1, username: 'anna' }))
    const w = await mountOpen()
    await w.find('#household-name').setValue('Cabin')

    await w.find('form').trigger('submit')
    await flushPromises()
    expect(hardNavigateMock).not.toHaveBeenCalled()
    await w.find('form').trigger('submit')
    await flushPromises()

    const urls = fetchMock.mock.calls.map(([url]) => url)
    expect(urls).toEqual(['/api/households', '/api/auth/active-household', '/api/auth/active-household'])
    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('keeps the primary button in full colour and says what it is doing while it works', async () => {
    let finish: (r: Response) => void = () => {}
    fetchMock.mockReturnValueOnce(new Promise<Response>((resolve) => (finish = resolve)))
    const w = await mountOpen()

    await w.find('#household-name').setValue('Cabin')
    await w.find('form').trigger('submit')

    const submit = w.find('[data-testid="household-create-submit"]')
    expect(submit.text()).toBe('Creating…')
    expect(submit.attributes('aria-busy')).toBe('true')
    finish(jsonResponse({ detail: 'boom' }, 500))
    await flushPromises()
  })

  it('Cancel closes it without sending anything', async () => {
    const w = await mountOpen()

    await w.find('[data-testid="household-create-cancel"]').trigger('click')

    expect(w.emitted('close')).toHaveLength(1)
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
