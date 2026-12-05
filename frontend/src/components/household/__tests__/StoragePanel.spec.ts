import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import StoragePanel from '../StoragePanel.vue'
import type { Household, HouseholdStorage } from '@/api/households'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOME: Household = { id: 1, name: 'Home', created_at: '2026-01-01T00:00:00Z', role: 'member' }

function storage(overrides: Partial<HouseholdStorage> = {}): HouseholdStorage {
  return {
    household_id: 1,
    used_bytes: 1_830_000_000,
    documents: 2140,
    max_bytes: 5_000_000_000,
    max_documents: 10_000,
    bytes_is_default: true,
    documents_is_default: true,
    ...overrides,
  }
}

describe('StoragePanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountActive(body: HouseholdStorage): Promise<VueWrapper> {
    fetchMock.mockResolvedValue(jsonResponse(body))
    wrapper = mount(StoragePanel, { props: { household: HOME, active: true } })
    await flushPromises()
    return wrapper
  }

  const text = (w: VueWrapper, id: string): string => w.get(`[data-testid="${id}"]`).text()

  it('asks for nothing until its tab shows, then loads once', async () => {
    fetchMock.mockResolvedValue(jsonResponse(storage()))
    wrapper = mount(StoragePanel, { props: { household: HOME, active: false } })
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/household/storage')

    await wrapper.setProps({ active: false })
    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('shows the space and the documents held against each limit, and what is left', async () => {
    const w = await mountActive(storage())

    expect(text(w, 'storage-bytes-summary')).toBe('1.8 GB of 5 GB used')
    expect(text(w, 'storage-bytes-left')).toBe('3.2 GB left.')
    expect(text(w, 'storage-documents-summary')).toBe('2,140 of 10,000 documents')
    expect(text(w, 'storage-documents-left')).toBe('7,860 left.')
    expect(w.text()).toContain('the trash included')
  })

  it("marks a limit that is the server's default, and one the operator set", async () => {
    const w = await mountActive(storage({ bytes_is_default: true, documents_is_default: false }))

    expect(text(w, 'storage-bytes-limit')).toBe("The limit is the server's default.")
    expect(text(w, 'storage-documents-limit')).toBe('The operator set this limit.')
  })

  it('says No limit for a limit of 0, with no meter', async () => {
    const w = await mountActive(
      storage({ max_bytes: 0, max_documents: 0, bytes_is_default: false, documents_is_default: true }),
    )

    expect(text(w, 'storage-bytes-summary')).toBe('1.8 GB used')
    expect(text(w, 'storage-bytes-limit')).toBe('No limit. The operator set this.')
    expect(text(w, 'storage-documents-summary')).toBe('2,140 documents')
    expect(text(w, 'storage-documents-limit')).toBe("No limit. This is the server's default.")
    expect(w.find('[data-testid="storage-bytes-meter"]').exists()).toBe(false)
    expect(w.find('[data-testid="storage-documents-meter"]').exists()).toBe(false)
    expect(w.find('[data-testid="storage-bytes-left"]').exists()).toBe(false)
  })

  it('counts one document in the singular', async () => {
    const w = await mountActive(storage({ documents: 1, max_documents: 0 }))
    expect(text(w, 'storage-documents-summary')).toBe('1 document')
  })

  it('draws each meter as the share of the limit used, for screen readers too', async () => {
    const w = await mountActive(storage({ used_bytes: 1_250_000_000, documents: 2500 }))

    const bytes = w.get('[data-testid="storage-bytes-meter"]')
    expect(bytes.attributes('role')).toBe('meter')
    expect(bytes.attributes('aria-valuenow')).toBe('25')
    expect(bytes.attributes('aria-label')).toBe('25% of the space used')
    const documents = w.get('[data-testid="storage-documents-meter"]')
    expect(documents.attributes('aria-valuenow')).toBe('25')
    expect(documents.attributes('aria-label')).toBe('25% of the document limit used')
  })

  it('says new documents are refused once a limit is reached', async () => {
    const w = await mountActive(storage({ used_bytes: 5_100_000_000, documents: 10_000 }))

    expect(text(w, 'storage-bytes-left')).toBe('The limit is reached, so new documents are refused.')
    expect(text(w, 'storage-documents-left')).toBe('The limit is reached, so new documents are refused.')
    expect(w.get('[data-testid="storage-bytes-meter"]').attributes('aria-valuenow')).toBe('100')
  })

  it('offers nothing to change: only the operator sets the limits', async () => {
    const w = await mountActive(storage())

    expect(w.findAll('button')).toHaveLength(0)
    expect(w.findAll('input')).toHaveLength(0)
    expect(text(w, 'storage-who-sets')).toBe('Only the person who runs this Library can change the limits.')
  })

  it('says the storage did not load when the request fails', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'boom' }, 500))
    wrapper = mount(StoragePanel, { props: { household: HOME, active: true } })
    await flushPromises()

    const error = wrapper.get('[data-testid="storage-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toContain("Storage didn't load")
  })
})
