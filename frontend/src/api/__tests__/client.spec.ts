import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiFetch, getCookie, setExpectedHousehold } from '../client'

const hardNavigateMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/hardNavigate', () => ({ hardNavigate: hardNavigateMock }))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function clearCookies(): void {
  for (const part of document.cookie.split(';')) {
    const name = part.split('=')[0]?.trim()
    if (name) document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT`
  }
}

describe('getCookie', () => {
  afterEach(clearCookies)

  it('reads a cookie by name', () => {
    document.cookie = 'library_csrftoken=tok-123'
    document.cookie = 'other=value'
    expect(getCookie('library_csrftoken')).toBe('tok-123')
  })

  it('returns null when absent', () => {
    expect(getCookie('missing')).toBeNull()
  })
})

describe('apiFetch', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    clearCookies()
  })

  it('sends GET requests with same-origin credentials and no CSRF header', async () => {
    document.cookie = 'library_csrftoken=tok-123'
    fetchMock.mockResolvedValue(jsonResponse({ ok: true }))

    await apiFetch('/api/documents')

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/documents')
    expect(init.method).toBe('GET')
    expect(init.credentials).toBe('same-origin')
    expect((init.headers as Headers).get('X-CSRF-Token')).toBeNull()
  })

  it('echoes the CSRF cookie on state-changing requests', async () => {
    document.cookie = 'library_csrftoken=tok-456'
    fetchMock.mockResolvedValue(jsonResponse({ ok: true }))

    await apiFetch('/api/documents', { method: 'POST', body: { a: 1 } })

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    const headers = init.headers as Headers
    expect(headers.get('X-CSRF-Token')).toBe('tok-456')
    expect(headers.get('Content-Type')).toBe('application/json')
    expect(init.body).toBe(JSON.stringify({ a: 1 }))
  })

  it('serialises query parameters, skipping undefined values', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]))

    await apiFetch('/api/documents', { query: { q: 'belasting', page: 2, kind: undefined } })

    const [url] = fetchMock.mock.calls[0] as [string]
    expect(url).toBe('/api/documents?q=belasting&page=2')
  })

  it('normalises JSON error bodies into ApiError', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'invalid credentials' }, 401))

    const error = await apiFetch('/api/auth/login', { method: 'POST', body: {} }).catch(
      (e: unknown) => e,
    )

    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(401)
    expect((error as ApiError).detail).toBe('invalid credentials')
  })

  it('falls back to status text for non-JSON error bodies', async () => {
    fetchMock.mockResolvedValue(
      new Response('boom', { status: 502, statusText: 'Bad Gateway' }),
    )

    const error = await apiFetch('/api/x').catch((e: unknown) => e)
    expect((error as ApiError).detail).toBe('Bad Gateway')
  })

  it('returns undefined for 204 responses', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await expect(apiFetch<void>('/api/x', { method: 'DELETE' })).resolves.toBeUndefined()
  })
})

describe('apiFetch and the household another tab switched to', () => {
  const fetchMock = vi.fn()

  function withHousehold(id: string | null, body: unknown = { ok: true }): Response {
    const headers = new Headers({ 'Content-Type': 'application/json' })
    if (id !== null) headers.set('X-Library-Household', id)
    return new Response(JSON.stringify(body), { status: 200, headers })
  }

  /** Settles to 'pending' when the promise has not settled after a few ticks. */
  async function settled<T>(promise: Promise<T>): Promise<T | 'pending'> {
    const pending = new Promise<'pending'>((resolve) => setTimeout(() => resolve('pending'), 20))
    return Promise.race([promise, pending])
  }

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    sessionStorage.clear()
    setExpectedHousehold(1)
  })

  afterEach(() => {
    setExpectedHousehold(null)
    vi.unstubAllGlobals()
  })

  it('answers as usual when the response works in the expected household', async () => {
    fetchMock.mockResolvedValue(withHousehold('1', { id: 5 }))

    await expect(apiFetch('/api/documents')).resolves.toEqual({ id: 5 })
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })

  it('answers as usual for a response without the header (auth routes, files)', async () => {
    fetchMock.mockResolvedValue(withHousehold(null, { id: 1 }))

    await expect(apiFetch('/api/auth/me')).resolves.toEqual({ id: 1 })
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })

  it('reloads on the dashboard, and never hands over the data, when another household answered', async () => {
    fetchMock.mockResolvedValue(withHousehold('2', { items: ['from household 2'] }))

    const result = await settled(apiFetch('/api/documents'))

    expect(hardNavigateMock).toHaveBeenCalledWith('/')
    // The other household's rows never reach a store or the screen.
    expect(result).toBe('pending')
  })

  it('does not reload while no household is known yet', async () => {
    setExpectedHousehold(null)
    fetchMock.mockResolvedValue(withHousehold('2', { id: 1 }))

    await expect(apiFetch('/api/documents')).resolves.toEqual({ id: 1 })
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })

  it('reloads at most once in a short time, so a server that disagrees cannot loop the page', async () => {
    fetchMock.mockResolvedValue(withHousehold('2', { id: 1 }))
    await settled(apiFetch('/api/documents'))
    expect(hardNavigateMock).toHaveBeenCalledTimes(1)

    // The reloaded page learns household 1 again (say /me disagrees with the routes).
    fetchMock.mockResolvedValue(withHousehold('2', { id: 1 }))
    await expect(apiFetch('/api/documents')).resolves.toEqual({ id: 1 })
    expect(hardNavigateMock).toHaveBeenCalledTimes(1)
  })
})
