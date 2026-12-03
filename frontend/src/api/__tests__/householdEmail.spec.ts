import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../client'
import { getHouseholdEmail, MAX_SENDERS, rotateHouseholdEmail, setHouseholdSenders } from '../householdEmail'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const MAIL_IN = {
  enabled: true,
  address: 'dropbox+abcdefghijklmnopqrstuvwxyz@example.com',
  previous_address_until: null,
  senders: ['robin@example.com'],
}

describe('household email-in API (docs/api.md §1.26)', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function call(): { url: string; method: string; body: unknown } {
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    return { url, method: init.method ?? 'GET', body: init.body ? JSON.parse(String(init.body)) : undefined }
  }

  it('reads the household’s address, its grace period and its senders', async () => {
    fetchMock.mockResolvedValue(jsonResponse(MAIL_IN))
    await expect(getHouseholdEmail()).resolves.toEqual(MAIL_IN)
    expect(call()).toEqual({ url: '/api/household/email', method: 'GET', body: undefined })
  })

  it('reads “not set up” as enabled false with no address', async () => {
    const off = { enabled: false, address: null, previous_address_until: null, senders: [] }
    fetchMock.mockResolvedValue(jsonResponse(off))
    await expect(getHouseholdEmail()).resolves.toEqual(off)
  })

  it('rotates with no body and answers the new state', async () => {
    const rotated = { ...MAIL_IN, address: 'dropbox+zyx@example.com', previous_address_until: '2026-12-10T22:00:00Z' }
    fetchMock.mockResolvedValue(jsonResponse(rotated))
    await expect(rotateHouseholdEmail()).resolves.toEqual(rotated)
    expect(call()).toEqual({ url: '/api/household/email/rotate', method: 'POST', body: undefined })
  })

  it('passes on a 503 from rotate while mail-in is not set up', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'Mail-in is not set up on this server.' }, 503))
    await expect(rotateHouseholdEmail()).rejects.toMatchObject({ status: 503 })
    await expect(rotateHouseholdEmail().catch((e: unknown) => e)).resolves.toBeInstanceOf(ApiError)
  })

  it('replaces the senders with exactly the list given', async () => {
    fetchMock.mockResolvedValue(jsonResponse(MAIL_IN))
    await setHouseholdSenders(['robin@example.com', 'sam@example.com'])
    expect(call()).toEqual({
      url: '/api/household/email/senders',
      method: 'PUT',
      body: { senders: ['robin@example.com', 'sam@example.com'] },
    })
  })

  it('caps the list where the server does', () => {
    expect(MAX_SENDERS).toBe(100)
  })
})
