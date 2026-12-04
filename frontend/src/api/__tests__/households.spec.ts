import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  acceptInvite,
  budgetExhausted,
  changeMemberRole,
  createInvite,
  eraseHousehold,
  exportDownloadUrl,
  getAdminAiUsage,
  getAdminStorage,
  getAiUsage,
  getExport,
  getHousehold,
  getHouseholdStorage,
  getPdfPasswordCount,
  leaveHousehold,
  listExports,
  listInvites,
  listMembers,
  previewInvite,
  removeMember,
  renameHousehold,
  setHouseholdAiCap,
  setHouseholdStorageQuota,
  setPdfPasswords,
  startExport,
  withdrawInvite,
} from '../households'
import { ApiError } from '../client'

describe('households API', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({}), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )
    document.cookie = 'library_csrftoken=csrf-xyz'
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    document.cookie = 'library_csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
  })

  function sent(): { url: string; method: string; body: unknown } {
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    return {
      url,
      method: init.method ?? 'GET',
      body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined,
    }
  }

  // Each call, and the request it must make (docs/api.md §1.26).
  const cases: [string, () => Promise<unknown>, { url: string; method: string; body?: unknown }][] = [
    ['getHousehold', () => getHousehold(), { url: '/api/household', method: 'GET' }],
    ['renameHousehold', () => renameHousehold('Cabin'), { url: '/api/household', method: 'PATCH', body: { name: 'Cabin' } }],
    ['listMembers', () => listMembers(), { url: '/api/household/members', method: 'GET' }],
    [
      'changeMemberRole',
      () => changeMemberRole(7, 'admin'),
      { url: '/api/household/members/7', method: 'PATCH', body: { role: 'admin' } },
    ],
    ['removeMember', () => removeMember(7), { url: '/api/household/members/7', method: 'DELETE' }],
    ['leaveHousehold', () => leaveHousehold(3), { url: '/api/household/leave', method: 'POST', body: { household_id: 3 } }],
    ['listInvites', () => listInvites(), { url: '/api/household/invites', method: 'GET' }],
    [
      'createInvite',
      () => createInvite('jo@example.com', 'viewer'),
      { url: '/api/household/invites', method: 'POST', body: { email: 'jo@example.com', role: 'viewer' } },
    ],
    ['withdrawInvite', () => withdrawInvite(4), { url: '/api/household/invites/4', method: 'DELETE' }],
    ['startExport', () => startExport(), { url: '/api/household/export', method: 'POST' }],
    ['listExports', () => listExports(), { url: '/api/household/exports', method: 'GET' }],
    ['getExport', () => getExport(12), { url: '/api/household/exports/12', method: 'GET' }],
    ['eraseHousehold', () => eraseHousehold('Home'), { url: '/api/household', method: 'DELETE', body: { name: 'Home' } }],
    ['previewInvite', () => previewInvite('tok-1'), { url: '/api/invites/preview', method: 'POST', body: { token: 'tok-1' } }],
    ['acceptInvite', () => acceptInvite('tok-1'), { url: '/api/invites/accept', method: 'POST', body: { token: 'tok-1' } }],
    ['getAiUsage', () => getAiUsage(), { url: '/api/household/ai-usage', method: 'GET' }],
    ['getAdminAiUsage', () => getAdminAiUsage(), { url: '/api/admin/ai-usage', method: 'GET' }],
    [
      'setHouseholdAiCap',
      () => setHouseholdAiCap(2, 20),
      { url: '/api/admin/households/2/ai-cap', method: 'PATCH', body: { monthly_ai_cap_usd: 20 } },
    ],
    [
      'setHouseholdAiCap back to the default',
      () => setHouseholdAiCap(2, null),
      { url: '/api/admin/households/2/ai-cap', method: 'PATCH', body: { monthly_ai_cap_usd: null } },
    ],
    ['getHouseholdStorage', () => getHouseholdStorage(), { url: '/api/household/storage', method: 'GET' }],
    ['getAdminStorage', () => getAdminStorage(), { url: '/api/admin/storage', method: 'GET' }],
    [
      'setHouseholdStorageQuota',
      () => setHouseholdStorageQuota(2, { storage_quota_bytes: 20_000_000_000, document_quota: 0 }),
      {
        url: '/api/admin/households/2/storage-quota',
        method: 'PATCH',
        body: { storage_quota_bytes: 20_000_000_000, document_quota: 0 },
      },
    ],
    [
      'setHouseholdStorageQuota back to the defaults',
      () => setHouseholdStorageQuota(2, { storage_quota_bytes: null, document_quota: null }),
      {
        url: '/api/admin/households/2/storage-quota',
        method: 'PATCH',
        body: { storage_quota_bytes: null, document_quota: null },
      },
    ],
    ['getPdfPasswordCount', () => getPdfPasswordCount(), { url: '/api/household/pdf-passwords', method: 'GET' }],
    [
      'setPdfPasswords',
      () => setPdfPasswords(['first', 'second']),
      { url: '/api/household/pdf-passwords', method: 'PUT', body: { passwords: ['first', 'second'] } },
    ],
    [
      'setPdfPasswords clearing the list',
      () => setPdfPasswords([]),
      { url: '/api/household/pdf-passwords', method: 'PUT', body: { passwords: [] } },
    ],
  ]

  it.each(cases)('%s makes the documented request', async (_name, call, expected) => {
    await call()
    expect(sent()).toEqual({ body: undefined, ...expected })
  })

  it('sends the CSRF token on writes', async () => {
    await removeMember(7)
    const init = fetchMock.mock.calls[0]![1] as RequestInit
    expect((init.headers as Headers).get('X-CSRF-Token')).toBe('csrf-xyz')
  })

  it('answers the PDF password count, never the passwords', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ count: 3 }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )
    await expect(getPdfPasswordCount()).resolves.toBe(3)
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ count: 2 }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )
    await expect(setPdfPasswords(['a', 'b'])).resolves.toBe(2)
  })

  it('downloads an export from a plain link, which the browser follows with its cookie', () => {
    expect(exportDownloadUrl(12)).toBe('/api/household/exports/12/download')
  })

  it('tells a spent AI budget apart from other errors by its code', () => {
    const spent = new ApiError(429, 'This household has used its AI budget.', {
      detail: 'This household has used its AI budget.',
      code: 'household_ai_budget_exhausted',
    })
    expect(budgetExhausted(spent)).toBe(true)
    expect(budgetExhausted(new ApiError(429, 'Too many requests'))).toBe(false)
    expect(budgetExhausted(new Error('boom'))).toBe(false)
  })
})
