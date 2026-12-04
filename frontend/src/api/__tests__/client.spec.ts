import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiFetch, getCookie, holdHouseholdChecks, setExpectedHousehold } from '../client'

// hardNavigate is faked, but keeps the real module's "leaving" bookkeeping:
// once a page load starts, the page is on its way out.
const nav = vi.hoisted(() => ({ leaving: false, hardNavigate: vi.fn() }))
const hardNavigateMock = nav.hardNavigate
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: (url: string) => {
    nav.leaving = true
    nav.hardNavigate(url)
  },
  isLeaving: () => nav.leaving,
}))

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

  it('reads a list-shaped 422 detail (a validation error) as a sentence, keeping the list on body', async () => {
    const list = [
      { type: 'string_too_long', loc: ['body', 'email'], msg: 'String should have at most 254 characters' },
      { type: 'missing', loc: ['body', 'new_password'], msg: 'Field required' },
    ]
    fetchMock.mockResolvedValue(jsonResponse({ detail: list }, 422))

    const error = (await apiFetch('/api/auth/forgot-password', { method: 'POST', body: {} }).catch(
      (e: unknown) => e,
    )) as ApiError

    expect(error.detail).toBe('Email: string should have at most 254 characters. New password: field required.')
    expect(error.body?.detail).toEqual(list)
  })

  it('reads a list item with a value error or no field as plain words', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ detail: [{ loc: ['body'], msg: 'Value error, Enter a name.' }, { msg: 'Too long' }] }, 422),
    )

    const error = (await apiFetch('/api/x', { method: 'POST', body: {} }).catch((e: unknown) => e)) as ApiError

    expect(error.detail).toBe('Enter a name. Too long.')
  })

  it('falls back to the status text when a list detail carries no words', async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ detail: [{ loc: ['body', 'email'] }] }), {
        status: 422,
        statusText: 'Unprocessable Content',
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    const error = (await apiFetch('/api/x').catch((e: unknown) => e)) as ApiError

    expect(error.detail).toBe('Unprocessable Content')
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
    nav.leaving = false
    sessionStorage.clear()
    setExpectedHousehold(1)
  })

  afterEach(() => {
    setExpectedHousehold(null)
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    vi.useRealTimers()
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

  it('reloads at most once in a short time, and never hands over the other household\'s data', async () => {
    fetchMock.mockResolvedValue(withHousehold('2', { id: 1 }))
    await settled(apiFetch('/api/documents'))
    expect(hardNavigateMock).toHaveBeenCalledTimes(1)

    // The reloaded page (a fresh module: not leaving) learns household 1
    // again, and the next answer comes from yet another household.
    nav.leaving = false
    fetchMock.mockResolvedValue(withHousehold('3', { secret: 'household 3' }))
    const error = await apiFetch('/api/documents').catch((e: unknown) => e)

    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(409)
    expect((error as ApiError).detail).toMatch(/another tab/i)
    expect(hardNavigateMock).toHaveBeenCalledTimes(1)
  })

  it('reloads again once the quiet time has passed', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-03T12:00:00Z'))
    fetchMock.mockResolvedValue(withHousehold('2', {}))
    await settled(apiFetch('/api/documents'))

    nav.leaving = false
    vi.setSystemTime(new Date('2026-12-03T12:00:11Z'))
    await settled(apiFetch('/api/documents'))

    expect(hardNavigateMock).toHaveBeenCalledTimes(2)
  })

  it('still reloads when the browser refuses session storage', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    fetchMock.mockResolvedValue(withHousehold('2', {}))

    const result = await settled(apiFetch('/api/documents'))

    expect(hardNavigateMock).toHaveBeenCalledWith('/')
    expect(result).toBe('pending')
  })

  it('once the page is leaving, no answer settles and nothing navigates again', async () => {
    nav.leaving = true
    fetchMock.mockResolvedValue(withHousehold('1', { id: 5 }))
    expect(await settled(apiFetch('/api/documents'))).toBe('pending')

    fetchMock.mockResolvedValue(withHousehold('2', { id: 6 }))
    expect(await settled(apiFetch('/api/documents'))).toBe('pending')
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })

  it('while this tab is switching, an answer from the new household neither settles nor navigates', async () => {
    const release = holdHouseholdChecks()
    fetchMock.mockResolvedValue(withHousehold('2', { id: 6 }))

    expect(await settled(apiFetch('/api/documents'))).toBe('pending')
    expect(hardNavigateMock).not.toHaveBeenCalled()

    // A refused switch releases the hold: checks work as before.
    release()
    await settled(apiFetch('/api/documents'))
    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('a refused switch settles what it held: the page reloads, since the household did change', async () => {
    const release = holdHouseholdChecks()
    fetchMock.mockResolvedValue(withHousehold('2', { id: 6 }))
    const held = apiFetch('/api/documents')
    expect(await settled(held)).toBe('pending')

    release()
    await settled(held)

    expect(hardNavigateMock).toHaveBeenCalledWith('/')
  })

  it('a refused switch settles what it held: refused as out of date right after a reload', async () => {
    // A reload just happened (another tab's switch), so this one is not allowed another.
    fetchMock.mockResolvedValue(withHousehold('2', {}))
    await settled(apiFetch('/api/documents'))
    nav.leaving = false
    hardNavigateMock.mockReset()
    const release = holdHouseholdChecks()
    fetchMock.mockResolvedValue(withHousehold('3', { secret: 'household 3' }))
    const held = apiFetch('/api/documents').catch((e: unknown) => e)
    expect(await settled(held)).toBe('pending')

    release()
    const error = await held

    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(409)
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })
})

describe('apiFetch and a write aimed at a household this session left (C3)', () => {
  const fetchMock = vi.fn()
  const CHANGED = {
    detail: 'This session now works in another household. Reload the page.',
    code: 'household_changed',
  }

  function sentHeaders(): Headers {
    return (fetchMock.mock.calls[0]![1] as RequestInit).headers as Headers
  }

  async function settled<T>(promise: Promise<T>): Promise<T | 'pending'> {
    const pending = new Promise<'pending'>((resolve) => setTimeout(() => resolve('pending'), 20))
    return Promise.race([promise, pending])
  }

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    nav.leaving = false
    sessionStorage.clear()
    setExpectedHousehold(1)
  })

  afterEach(() => {
    setExpectedHousehold(null)
    vi.unstubAllGlobals()
  })

  it.each(['POST', 'PUT', 'PATCH', 'DELETE'] as const)('a %s names the household the page works in', async (method) => {
    fetchMock.mockResolvedValue(jsonResponse({}))

    await apiFetch('/api/household/members/7', { method })

    expect(sentHeaders().get('X-Library-Expected-Household')).toBe('1')
  })

  it('a read names no household: only writes are checked', async () => {
    fetchMock.mockResolvedValue(jsonResponse({}))

    await apiFetch('/api/documents')

    expect(sentHeaders().has('X-Library-Expected-Household')).toBe(false)
  })

  it('a write names no household while the page knows none', async () => {
    setExpectedHousehold(null)
    fetchMock.mockResolvedValue(jsonResponse({}))

    await apiFetch('/api/households', { method: 'POST', body: { name: 'Home' } })

    expect(sentHeaders().has('X-Library-Expected-Household')).toBe(false)
  })

  it('reloads on the dashboard when the server refuses a write as household_changed, and never settles', async () => {
    fetchMock.mockResolvedValue(jsonResponse(CHANGED, 409))

    const result = await settled(apiFetch('/api/household/members/7', { method: 'DELETE' }))

    expect(hardNavigateMock).toHaveBeenCalledWith('/')
    expect(result).toBe('pending')
  })

  it('refuses instead of reloading again within the quiet time', async () => {
    fetchMock.mockResolvedValue(jsonResponse(CHANGED, 409))
    void apiFetch('/api/household/members/7', { method: 'DELETE' })
    await vi.waitFor(() => expect(hardNavigateMock).toHaveBeenCalledTimes(1))
    nav.leaving = false

    const error = await apiFetch('/api/household/members/7', { method: 'DELETE' }).catch((e: unknown) => e)

    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(409)
    expect(hardNavigateMock).toHaveBeenCalledTimes(1)
  })

  it('leaves any other 409 to the caller', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'You are already a member.' }, 409))

    const error = await apiFetch('/api/invites/accept', { method: 'POST' }).catch((e: unknown) => e)

    expect((error as ApiError).detail).toBe('You are already a member.')
    expect(hardNavigateMock).not.toHaveBeenCalled()
  })
})

describe('apiFetch and an accepted request with no body', () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })
  afterEach(() => vi.unstubAllGlobals())

  it('resolves a 202 with an empty body to undefined (signup, resend, forgot password)', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 202 }))
    await expect(apiFetch('/api/auth/forgot-password', { method: 'POST', body: { email: 'a@example.com' } })).resolves.toBeUndefined()
  })

  it('still reads a 202 that carries a body (starting an export)', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 12 }, 202))
    await expect(apiFetch('/api/household/export', { method: 'POST' })).resolves.toEqual({ id: 12 })
  })
})
