import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import PdfPasswordsPanel from '../PdfPasswordsPanel.vue'
import type { Household } from '@/api/households'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOME: Household = { id: 1, name: 'Home', created_at: '2026-01-01T00:00:00Z', role: 'admin' }

describe('PdfPasswordsPanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined
  /** The server's side: how many passwords it holds, and what a PUT answers. */
  let stored: number
  let putAnswer: (() => Response) | null

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    document.cookie = 'library_csrftoken=csrf-1'
    stored = 0
    putAnswer = null
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    })
    HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    })
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (url === '/api/household/pdf-passwords' && method === 'GET') {
        return Promise.resolve(jsonResponse({ count: stored }))
      }
      if (url === '/api/household/pdf-passwords' && method === 'PUT') {
        if (putAnswer) return Promise.resolve(putAnswer())
        const { passwords } = JSON.parse(String(init!.body)) as { passwords: string[] }
        stored = new Set(passwords).size
        return Promise.resolve(jsonResponse({ count: stored }))
      }
      throw new Error(`unexpected request ${method} ${url}`)
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountWith(count: number, active = true): Promise<VueWrapper> {
    stored = count
    wrapper = mount(PdfPasswordsPanel, { props: { household: HOME, active }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  function putBodies(): unknown[] {
    return fetchMock.mock.calls
      .filter(([, init]) => (init as RequestInit | undefined)?.method === 'PUT')
      .map(([, init]) => JSON.parse(String((init as RequestInit).body)))
  }

  const inputs = (w: VueWrapper) => w.findAll('[data-testid^="pdf-password-input-"]')

  async function fill(w: VueWrapper, values: string[]): Promise<void> {
    for (let i = 0; i < values.length; i += 1) {
      if (inputs(w).length <= i) await w.get('[data-testid="pdf-passwords-add-row"]').trigger('click')
      await inputs(w)[i]!.setValue(values[i]!)
    }
  }

  async function save(w: VueWrapper): Promise<void> {
    await w.get('[data-testid="pdf-passwords-form"]').trigger('submit')
    await flushPromises()
  }

  it('asks for nothing until its tab shows, then loads the count once', async () => {
    const w = await mountWith(2, false)
    expect(fetchMock).not.toHaveBeenCalled()

    await w.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/household/pdf-passwords')

    await w.setProps({ active: false })
    await w.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('shows how many passwords there are, never what they are', async () => {
    const w = await mountWith(2)
    expect(w.get('[data-testid="pdf-passwords-count"]').text()).toBe('2 passwords saved.')

    wrapper!.unmount()
    const one = await mountWith(1)
    expect(one.get('[data-testid="pdf-passwords-count"]').text()).toBe('1 password saved.')

    wrapper!.unmount()
    const none = await mountWith(0)
    expect(none.get('[data-testid="pdf-passwords-count"]').text()).toBe('No passwords saved.')
  })

  it('takes each password in a hidden field the browser does not fill in', async () => {
    const w = await mountWith(0)
    const input = inputs(w)[0]!
    expect(input.attributes('type')).toBe('password')
    expect(input.attributes('autocomplete')).toBe('off')
    expect(input.attributes('maxlength')).toBe('256')
    expect(w.get(`label[for="${input.attributes('id')}"]`).text()).toBe('Password 1')
  })

  it('sends the non-blank passwords in order, each exactly as typed', async () => {
    const w = await mountWith(0)

    await fill(w, ['first', '   ', ' second pass ', ''])
    await save(w)

    expect(putBodies()).toEqual([{ passwords: ['first', ' second pass '] }])
    expect(w.get('[data-testid="pdf-passwords-count"]').text()).toBe('2 passwords saved.')
  })

  it('empties every field once the passwords are saved', async () => {
    const w = await mountWith(0)

    await fill(w, ['pw-alpha-7', 'pw-beta-8'])
    await save(w)

    expect(inputs(w)).toHaveLength(1)
    expect((inputs(w)[0]!.element as HTMLInputElement).value).toBe('')
    expect(w.html()).not.toContain('pw-alpha-7')
    expect(w.html()).not.toContain('pw-beta-8')
    expect(w.get('[data-testid="pdf-passwords-status"]').text()).toBe('2 passwords saved.')
  })

  it('asks for a password before sending an empty list', async () => {
    const w = await mountWith(0)

    await fill(w, ['  '])
    await save(w)

    expect(putBodies()).toEqual([])
    const error = w.get('[data-testid="pdf-passwords-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toBe('Enter a password.')
  })

  it('says saving replaces the saved passwords only when there are some', async () => {
    const none = await mountWith(0)
    expect(none.find('[data-testid="pdf-passwords-replace-warning"]').exists()).toBe(false)
    expect(none.get('[data-testid="pdf-passwords-save"]').text()).toBe('Save passwords')

    wrapper!.unmount()
    const some = await mountWith(3)
    expect(some.get('[data-testid="pdf-passwords-replace-warning"]').text()).toBe(
      'Saving replaces all 3 saved passwords with the ones entered here.',
    )
    expect(some.get('[data-testid="pdf-passwords-save"]').text()).toBe('Replace passwords')
  })

  it('stops at 50 fields: a 51st password cannot be added', async () => {
    const w = await mountWith(0)
    const add = w.get('[data-testid="pdf-passwords-add-row"]')

    for (let i = 1; i < 50; i += 1) await add.trigger('click')
    expect(inputs(w)).toHaveLength(50)
    expect(add.attributes('aria-disabled')).toBe('true')

    await add.trigger('click')
    expect(inputs(w)).toHaveLength(50)
    expect(w.get('[data-testid="pdf-passwords-full"]').text()).toBe('A household keeps 50 passwords at most.')
  })

  it('removes a field, keeping the others in order', async () => {
    const w = await mountWith(0)

    await fill(w, ['one', 'two', 'three'])
    await w.get('[data-testid="pdf-password-remove-1"]').trigger('click')
    await save(w)

    expect(putBodies()).toEqual([{ passwords: ['one', 'three'] }])
  })

  it('clears the list only after asking, then sends an empty list', async () => {
    const w = await mountWith(2)

    await w.get('[data-testid="pdf-passwords-clear"]').trigger('click')
    expect(putBodies()).toEqual([])
    const dialog = w.get('[data-testid="pdf-passwords-clear-dialog"]')
    expect(dialog.attributes('open')).toBeDefined()
    expect(dialog.text()).toContain('Clear all 2 PDF passwords?')

    await dialog.get('[data-testid="confirm-accept"]').trigger('click')
    await flushPromises()

    expect(putBodies()).toEqual([{ passwords: [] }])
    expect(w.get('[data-testid="pdf-passwords-count"]').text()).toBe('No passwords saved.')
    expect(w.find('[data-testid="pdf-passwords-clear"]').exists()).toBe(false)
  })

  it('keeps the list when the clear is cancelled', async () => {
    const w = await mountWith(2)

    await w.get('[data-testid="pdf-passwords-clear"]').trigger('click')
    await w.get('[data-testid="pdf-passwords-clear-dialog"] [data-testid="confirm-cancel"]').trigger('click')
    await flushPromises()

    expect(putBodies()).toEqual([])
    expect(w.get('[data-testid="pdf-passwords-count"]').text()).toBe('2 passwords saved.')
  })

  it('says passwords cannot be stored when the server has no key', async () => {
    const w = await mountWith(0)
    putAnswer = () => jsonResponse({ detail: 'LIBRARY_SECRET_KEY is not set' }, 503)

    await fill(w, ['first'])
    await save(w)

    expect(w.get('[data-testid="pdf-passwords-error"]').text()).toBe(
      "Passwords can't be stored on this server. Ask the person who runs this Library to set it up.",
    )
    expect(w.get('[data-testid="pdf-passwords-count"]').text()).toBe('No passwords saved.')
  })

  it("shows the server's reason for a refused list", async () => {
    const w = await mountWith(0)
    putAnswer = () =>
      jsonResponse(
        { detail: [{ loc: ['body', 'passwords', 0], msg: 'String should have at least 1 character', type: 'too_short' }] },
        422,
      )

    await fill(w, ['pw-gamma-9'])
    await save(w)

    const error = w.get('[data-testid="pdf-passwords-error"]').text()
    expect(error).not.toBe('')
    expect(error).not.toContain('pw-gamma-9')
  })

  it('says the count did not load when the request fails', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'boom' }, 500))
    wrapper = mount(PdfPasswordsPanel, { props: { household: HOME, active: true } })
    await flushPromises()

    const error = wrapper.get('[data-testid="pdf-passwords-load-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toContain("PDF passwords didn't load")
  })
})
