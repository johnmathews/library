import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('@/api/admin', () => ({
  listUsers: vi.fn(),
  createUser: vi.fn(),
  updateUser: vi.fn(),
  deleteUser: vi.fn(),
}))

vi.mock('@/api/households', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/households')>()),
  getAdminStorage: vi.fn(),
}))

import { createUser, listUsers, type AdminUserCreated } from '@/api/admin'
import { getAdminStorage, type HouseholdStorage } from '@/api/households'
import { useAuthStore } from '@/stores/auth'
import AdminUsersPanel from '../AdminUsersPanel.vue'

function storageRow(householdId: number, name: string | null): HouseholdStorage {
  return {
    household_id: householdId,
    name,
    used_bytes: 0,
    documents: 0,
    max_bytes: 0,
    max_documents: 0,
    bytes_is_default: true,
    documents_is_default: true,
  }
}

function created(over: Partial<AdminUserCreated> = {}): AdminUserCreated {
  return {
    id: 7,
    username: 'carol',
    display_name: '',
    is_admin: false,
    is_active: true,
    created_at: '2026-06-28T00:00:00Z',
    household_id: 1,
    household_role: 'member',
    ...over,
  }
}

describe('AdminUsersPanel', () => {
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    vi.mocked(listUsers).mockResolvedValue([])
    vi.mocked(createUser).mockResolvedValue(created())
    vi.mocked(getAdminStorage).mockResolvedValue({
      default_max_bytes: 0,
      default_max_documents: 0,
      // The operator works in "Home"; "Cabin" is another household; the
      // third is erased (its name is gone) and can take no one.
      households: [storageRow(1, 'Home'), storageRow(2, 'Cabin'), storageRow(3, null)],
    })
    useAuthStore().user = {
      id: 1,
      username: 'root',
      display_name: 'Root',
      is_operator: true,
      is_admin: true,
      active_household: { id: 1, name: 'Home', role: 'owner' },
      preferences: { dashboard_fields: [] },
    }
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
  })

  async function open(): Promise<VueWrapper> {
    wrapper = mount(AdminUsersPanel)
    await flushPromises()
    return wrapper
  }

  async function fillAndSubmit(w: VueWrapper): Promise<void> {
    await w.find('#new-username').setValue('carol')
    await w.find('#new-password').setValue('s3cret')
    await w.find('[data-testid="create-user-form"]').trigger('submit.prevent')
    await flushPromises()
  }

  const sentBody = () => vi.mocked(createUser).mock.calls[0]![0]

  it('offers this household first, then each other household by name, then a new one, and never an erased one', async () => {
    const w = await open()
    const select = w.find('[data-testid="new-user-household"]')
    expect(select.exists()).toBe(true)
    expect(w.find('label[for="new-user-household"]').exists()).toBe(true)
    const labels = select.findAll('option').map((o) => o.text())
    expect(labels).toEqual(['This household (Home)', 'Cabin', 'A new household…'])
    expect((select.element as HTMLSelectElement).selectedOptions[0]!.text).toBe('This household (Home)')
  })

  it('an operator working in no household is not offered "this household", and the first one is chosen', async () => {
    useAuthStore().user = { ...useAuthStore().user!, active_household: null }
    const w = await open()
    const select = w.get('[data-testid="new-user-household"]')
    expect(select.findAll('option').map((o) => o.text())).toEqual(['Home', 'Cabin', 'A new household…'])
    await fillAndSubmit(w)
    // Never the bare default, which the server refuses for an operator in no household.
    expect(sentBody()).toMatchObject({ household_id: 1 })
  })

  it('by default sends no household, so the user joins the one the operator works in', async () => {
    const w = await open()
    await fillAndSubmit(w)
    const body = sentBody()
    expect(body).not.toHaveProperty('household_id')
    expect(body).not.toHaveProperty('new_household_name')
    expect(body).not.toHaveProperty('role')
    expect(body).toMatchObject({ username: 'carol', password: 's3cret', is_admin: false })
  })

  it('sends household_id for an existing household', async () => {
    const w = await open()
    await w.find('[data-testid="new-user-household"]').setValue('2')
    await fillAndSubmit(w)
    const body = sentBody()
    expect(body.household_id).toBe(2)
    expect(body).not.toHaveProperty('new_household_name')
  })

  it('reveals a name field for a new household and sends new_household_name, with no role', async () => {
    const w = await open()
    expect(w.find('[data-testid="new-user-household-name"]').exists()).toBe(false)
    await w.find('[data-testid="new-user-household"]').setValue('new')
    const name = w.find('[data-testid="new-user-household-name"]')
    expect(name.exists()).toBe(true)
    expect(name.attributes('maxlength')).toBe('120')
    // Whoever founds a household owns it: there is no role to choose.
    expect(w.find('[data-testid="new-user-role"]').exists()).toBe(false)
    await name.setValue('  Second home  ')
    await fillAndSubmit(w)
    const body = sentBody()
    expect(body.new_household_name).toBe('Second home')
    expect(body).not.toHaveProperty('household_id')
    expect(body).not.toHaveProperty('role')
  })

  it('will not create a new household without a name', async () => {
    const w = await open()
    await w.find('[data-testid="new-user-household"]').setValue('new')
    await w.find('#new-username').setValue('carol')
    await w.find('#new-password').setValue('s3cret')
    expect(w.find('[data-testid="create-user-submit"]').attributes('aria-disabled')).toBe('true')
    await w.find('[data-testid="create-user-form"]').trigger('submit.prevent')
    await flushPromises()
    expect(createUser).not.toHaveBeenCalled()
  })

  it("leaves the role to the server's default unless one is chosen, and names that default", async () => {
    const w = await open()
    const role = w.find('[data-testid="new-user-role"]')
    expect(w.find('label[for="new-user-role"]').exists()).toBe(true)
    expect(role.findAll('option')[0]!.text()).toBe('Default (Member)')
    await w.find('[data-testid="new-is-admin"]').setValue(true)
    expect(role.findAll('option')[0]!.text()).toBe('Default (Owner)')
    await role.setValue('viewer')
    await fillAndSubmit(w)
    expect(sentBody().role).toBe('viewer')
  })

  it('says where the user went, and as what', async () => {
    vi.mocked(createUser).mockResolvedValue(created({ household_id: 2, household_role: 'viewer' }))
    const w = await open()
    await w.find('[data-testid="new-user-household"]').setValue('2')
    await w.find('[data-testid="new-user-role"]').setValue('viewer')
    await fillAndSubmit(w)
    expect(w.find('[data-testid="create-user-success"]').text()).toBe('Created carol, a viewer in Cabin.')
    // The form is ready for the next one.
    expect((w.find('[data-testid="new-user-household"]').element as HTMLSelectElement).value).toBe('current')
  })

  it('names a new household the user now owns', async () => {
    vi.mocked(createUser).mockResolvedValue(created({ household_id: 9, household_role: 'owner' }))
    const w = await open()
    await w.find('[data-testid="new-user-household"]').setValue('new')
    await w.find('[data-testid="new-user-household-name"]').setValue('Second home')
    await fillAndSubmit(w)
    expect(w.find('[data-testid="create-user-success"]').text()).toBe(
      'Created carol, an owner in Second home.',
    )
  })

  it('still offers this household and a new one when the household list does not load', async () => {
    vi.mocked(getAdminStorage).mockRejectedValue(new Error('boom'))
    const w = await open()
    const labels = w.find('[data-testid="new-user-household"]').findAll('option').map((o) => o.text())
    expect(labels).toEqual(['This household (Home)', 'A new household…'])
  })
})
