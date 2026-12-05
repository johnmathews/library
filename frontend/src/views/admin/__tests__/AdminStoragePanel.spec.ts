import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AdminStoragePanel from '../AdminStoragePanel.vue'
import type { AdminStorage, HouseholdStorage } from '@/api/households'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOME: HouseholdStorage = {
  household_id: 1,
  name: 'Home',
  used_bytes: 1_830_000_000,
  documents: 2140,
  max_bytes: 5_000_000_000,
  max_documents: 10_000,
  bytes_is_default: true,
  documents_is_default: true,
}
const CABIN: HouseholdStorage = {
  household_id: 2,
  name: 'Cabin',
  used_bytes: 250_000,
  documents: 3,
  max_bytes: 0,
  max_documents: 500,
  bytes_is_default: false,
  documents_is_default: false,
}
const ERASED: HouseholdStorage = {
  household_id: 7,
  name: null,
  used_bytes: 0,
  documents: 0,
  max_bytes: 5_000_000_000,
  max_documents: 10_000,
  bytes_is_default: true,
  documents_is_default: true,
}

function adminStorage(): AdminStorage {
  return { default_max_bytes: 5_000_000_000, default_max_documents: 10_000, households: [HOME, CABIN, ERASED] }
}

function cellTexts(w: VueWrapper, id: number): string[] {
  return w.get(`[data-testid="admin-storage-row-${id}"]`).findAll('td').map((td) => td.text())
}

describe('AdminStoragePanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    document.cookie = 'library_csrftoken=csrf-1'
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountActive(): Promise<VueWrapper> {
    fetchMock.mockResolvedValueOnce(jsonResponse(adminStorage()))
    wrapper = mount(AdminStoragePanel, { props: { active: true }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  function patchCalls(): Array<[string, unknown]> {
    return fetchMock.mock.calls
      .filter(([, init]) => (init as RequestInit | undefined)?.method === 'PATCH')
      .map(([url, init]) => [url as string, JSON.parse(String((init as RequestInit).body))])
  }

  it('asks for nothing until its tab shows, then loads once', async () => {
    fetchMock.mockResolvedValue(jsonResponse(adminStorage()))
    wrapper = mount(AdminStoragePanel, { props: { active: false } })
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/admin/storage')

    await wrapper.setProps({ active: false })
    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("shows the defaults and every household's use against its limits", async () => {
    const w = await mountActive()

    expect(w.get('[data-testid="admin-storage-defaults"]').text()).toBe(
      'Default limits: 5 GB and 10,000 documents a household.',
    )
    expect(w.findAll('th').map((th) => th.text())).toEqual(['Household', 'Space', 'Documents', 'Actions'])
    expect(cellTexts(w, 1).slice(0, 3)).toEqual(['Home', '1.8 GB of 5 GB default', '2,140 of 10,000 default'])
    expect(cellTexts(w, 2).slice(0, 3)).toEqual(['Cabin', '250 KB, no limit', '3 of 500'])
    expect(cellTexts(w, 7).slice(0, 3)).toEqual(['Deleted household', '0 bytes of 5 GB default', '0 of 10,000 default'])
  })

  it('offers no change for an erased household', async () => {
    const w = await mountActive()
    expect(w.find('[data-testid="admin-storage-edit-1"]').exists()).toBe(true)
    expect(w.find('[data-testid="admin-storage-edit-7"]').exists()).toBe(false)
  })

  it('takes the space limit in GB and sends it in bytes, with the document limit', async () => {
    const w = await mountActive()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        ...CABIN,
        max_bytes: 20_000_000_000,
        max_documents: 1200,
      }),
    )

    await w.get('[data-testid="admin-storage-edit-2"]').trigger('click')
    const gb = w.get('[data-testid="admin-storage-bytes-input-2"]')
    const docs = w.get('[data-testid="admin-storage-documents-input-2"]')
    expect((gb.element as HTMLInputElement).value).toBe('0')
    expect((docs.element as HTMLInputElement).value).toBe('500')
    expect(w.get(`label[for="${gb.attributes('id')}"]`).text()).toContain('Cabin')
    expect(w.get(`label[for="${docs.attributes('id')}"]`).text()).toContain('Cabin')
    expect(w.get('[data-testid="admin-storage-edit-form-2"]').text()).toContain(
      'Lowering a limit below what the household holds removes nothing.',
    )

    await gb.setValue('20')
    await docs.setValue('1200')
    await w.get('[data-testid="admin-storage-save-2"]').trigger('click')
    await flushPromises()

    expect(patchCalls()).toEqual([
      ['/api/admin/households/2/storage-quota', { storage_quota_bytes: 20_000_000_000, document_quota: 1200 }],
    ])
    expect(w.find('[data-testid="admin-storage-bytes-input-2"]').exists()).toBe(false)
    expect(cellTexts(w, 2).slice(0, 3)).toEqual(['Cabin', '250 KB of 20 GB', '3 of 1,200'])
  })

  it('converts a fraction of a GB to whole bytes', async () => {
    const w = await mountActive()
    fetchMock.mockResolvedValueOnce(jsonResponse({ ...CABIN, max_bytes: 1_500_000_000 }))

    await w.get('[data-testid="admin-storage-edit-2"]').trigger('click')
    await w.get('[data-testid="admin-storage-bytes-input-2"]').setValue('1.5')
    await w.get('[data-testid="admin-storage-save-2"]').trigger('click')
    await flushPromises()

    expect(patchCalls()[0]![1]).toEqual({ storage_quota_bytes: 1_500_000_000, document_quota: 500 })
  })

  it('leaves a default limit on the default when only the other one changes', async () => {
    const w = await mountActive()
    fetchMock.mockResolvedValueOnce(jsonResponse({ ...HOME, max_documents: 50, documents_is_default: false }))

    await w.get('[data-testid="admin-storage-edit-1"]').trigger('click')
    expect((w.get('[data-testid="admin-storage-bytes-input-1"]').element as HTMLInputElement).value).toBe('5')
    await w.get('[data-testid="admin-storage-documents-input-1"]').setValue('50')
    await w.get('[data-testid="admin-storage-save-1"]').trigger('click')
    await flushPromises()

    expect(patchCalls()[0]![1]).toEqual({ storage_quota_bytes: null, document_quota: 50 })
  })

  it('puts both limits back on the defaults', async () => {
    const w = await mountActive()
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        ...CABIN,
        max_bytes: 5_000_000_000,
        max_documents: 10_000,
        bytes_is_default: true,
        documents_is_default: true,
      }),
    )

    await w.get('[data-testid="admin-storage-edit-2"]').trigger('click')
    await w.get('[data-testid="admin-storage-default-2"]').trigger('click')
    await flushPromises()

    expect(patchCalls()).toEqual([
      ['/api/admin/households/2/storage-quota', { storage_quota_bytes: null, document_quota: null }],
    ])
    expect(cellTexts(w, 2).slice(0, 3)).toEqual(['Cabin', '250 KB of 5 GB default', '3 of 10,000 default'])
  })

  it('shows the server reason when it refuses, and keeps the editor open', async () => {
    const w = await mountActive()
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'Household not found.' }, 404))

    await w.get('[data-testid="admin-storage-edit-1"]').trigger('click')
    await w.get('[data-testid="admin-storage-documents-input-1"]').setValue('50')
    await w.get('[data-testid="admin-storage-save-1"]').trigger('click')
    await flushPromises()

    const error = w.get('[data-testid="admin-storage-error-1"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toBe('Household not found.')
    expect(w.find('[data-testid="admin-storage-documents-input-1"]').exists()).toBe(true)
  })

  it('asks for numbers before sending a limit it cannot read', async () => {
    const w = await mountActive()

    await w.get('[data-testid="admin-storage-edit-1"]').trigger('click')
    await w.get('[data-testid="admin-storage-bytes-input-1"]').setValue('')
    await w.get('[data-testid="admin-storage-save-1"]').trigger('click')
    expect(w.get('[data-testid="admin-storage-error-1"]').text()).toBe('Enter the space limit in GB, 0 or more.')

    await w.get('[data-testid="admin-storage-bytes-input-1"]').setValue('5')
    await w.get('[data-testid="admin-storage-documents-input-1"]').setValue('2.5')
    await w.get('[data-testid="admin-storage-save-1"]').trigger('click')
    expect(w.get('[data-testid="admin-storage-error-1"]').text()).toBe(
      'Enter the document limit as a whole number, 0 or more.',
    )
    expect(patchCalls()).toHaveLength(0)
  })

  it('cancels without sending anything', async () => {
    const w = await mountActive()

    await w.get('[data-testid="admin-storage-edit-1"]').trigger('click')
    await w.get('[data-testid="admin-storage-cancel-1"]').trigger('click')

    expect(patchCalls()).toHaveLength(0)
    expect(w.find('[data-testid="admin-storage-bytes-input-1"]').exists()).toBe(false)
    expect(w.find('[data-testid="admin-storage-edit-1"]').exists()).toBe(true)
  })

  it('says the storage did not load when the request fails', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'nope' }, 500))
    wrapper = mount(AdminStoragePanel, { props: { active: true } })
    await flushPromises()

    const error = wrapper.get('[data-testid="admin-storage-load-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toContain("Storage didn't load")
  })
})
