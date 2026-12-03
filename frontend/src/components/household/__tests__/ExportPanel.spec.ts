import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ExportPanel from '../ExportPanel.vue'
import type { Household, HouseholdExport } from '@/api/households'

const hardNavigateMock = vi.hoisted(() => vi.fn())
vi.mock('@/utils/hardNavigate', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/hardNavigate')>()),
  hardNavigate: hardNavigateMock,
}))

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HOME: Household = { id: 1, name: 'Home', created_at: '2026-01-01T00:00:00Z', role: 'owner' }

function exportRow(overrides: Partial<HouseholdExport> = {}): HouseholdExport {
  return {
    id: 12,
    status: 'pending',
    created_at: '2026-12-03T10:00:00Z',
    finished_at: null,
    expires_at: null,
    size_bytes: null,
    error: null,
    ...overrides,
  }
}

const READY: Partial<HouseholdExport> = {
  status: 'ready',
  finished_at: '2026-12-03T10:04:00Z',
  expires_at: '2026-12-10T10:04:00Z',
  size_bytes: 412_000_000,
}

type Route = (init: RequestInit) => Response
/** Answers each request by "METHOD url"; a function answers it afresh each time. */
function routeFetch(fetchMock: ReturnType<typeof vi.fn>, routes: Record<string, Route | Route[]>): void {
  fetchMock.mockImplementation(async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? 'GET'} ${url}`
    const route = routes[key]
    if (!route) throw new Error(`unexpected request ${key}`)
    if (Array.isArray(route)) {
      const next = route.length > 1 ? route.shift()! : route[0]!
      return next(init)
    }
    return route(init)
  })
}

function calls(fetchMock: ReturnType<typeof vi.fn>, key: string): number {
  return fetchMock.mock.calls.filter(
    ([url, init]) => `${(init as RequestInit | undefined)?.method ?? 'GET'} ${url as string}` === key,
  ).length
}

/** The tests' clock: 3 Dec 2026, so the exports above have not expired. */
const NOW = new Date('2026-12-03T12:00:00Z')

/** Fake the clock only, or every timer too (for polling). */
function useClock(timers = false): void {
  vi.useRealTimers()
  vi.useFakeTimers(timers ? { now: NOW } : { now: NOW, toFake: ['Date'] })
}

describe('ExportPanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    hardNavigateMock.mockReset()
    useClock()
    document.cookie = 'library_csrftoken=csrf-1'
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  async function mountActive(): Promise<VueWrapper> {
    wrapper = mount(ExportPanel, { props: { household: HOME, active: true }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  it('asks for nothing until its tab shows', async () => {
    routeFetch(fetchMock, { 'GET /api/household/exports': () => jsonResponse([]) })
    wrapper = mount(ExportPanel, { props: { household: HOME, active: false } })
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()

    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(calls(fetchMock, 'GET /api/household/exports')).toBe(1)
  })

  it('names the household and explains what an export holds', async () => {
    routeFetch(fetchMock, { 'GET /api/household/exports': () => jsonResponse([]) })
    const w = await mountActive()

    expect(w.text()).toContain('Export Home')
    expect(w.text()).toContain(
      'A zip of every document, file and setting in Home, for you to keep or move elsewhere. It is ready in a few minutes and kept for 7 days.',
    )
    expect(w.get('[data-testid="export-start"]').text()).toBe('Start an export')
  })

  it('lists a ready export with its expiry, size and a download link', async () => {
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([exportRow(READY)]),
    })
    const w = await mountActive()

    const row = w.get('[data-testid="export-row-12"]')
    expect(row.text()).toContain('Ready, until 10 Dec')
    expect(row.text()).toContain('412 MB')
    const link = w.get('[data-testid="export-download-12"]')
    expect(link.element.tagName).toBe('A')
    expect(link.attributes('href')).toBe('/api/household/exports/12/download')
    expect(link.attributes('download')).toBeDefined()
    expect(link.text()).toBe('Download')
  })

  it('offers no download once an export has expired', async () => {
    routeFetch(fetchMock, {
      'GET /api/household/exports': () =>
        jsonResponse([exportRow({ ...READY, expires_at: '2026-12-02T10:04:00Z' })]),
    })
    const w = await mountActive()

    expect(w.get('[data-testid="export-row-12"]').text()).toContain('Expired')
    expect(w.find('[data-testid="export-download-12"]').exists()).toBe(false)
  })

  it('shows a large export in GB', async () => {
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([exportRow({ ...READY, size_bytes: 3_140_000_000 })]),
    })
    const w = await mountActive()
    expect(w.get('[data-testid="export-row-12"]').text()).toContain('3.1 GB')
  })

  it('starts an export, polls it every 3 seconds until it is ready, then offers the download', async () => {
    useClock(true)
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([]),
      'POST /api/household/export': () => jsonResponse(exportRow(), 202),
      'GET /api/household/exports/12': [
        () => jsonResponse(exportRow({ status: 'running' })),
        () => jsonResponse(exportRow(READY)),
      ],
    })
    const w = await mountActive()

    await w.get('[data-testid="export-start"]').trigger('click')
    await flushPromises()
    expect(calls(fetchMock, 'POST /api/household/export')).toBe(1)
    expect(w.get('[data-testid="export-row-12"]').text()).toContain('Waiting to start')
    expect(w.find('[data-testid="export-download-12"]').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(1)
    expect(w.get('[data-testid="export-row-12"]').text()).toContain('Preparing')

    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(2)
    expect(w.get('[data-testid="export-row-12"]').text()).toContain('Ready, until 10 Dec')
    expect(w.get('[data-testid="export-download-12"]').attributes('href')).toBe(
      '/api/household/exports/12/download',
    )

    // Settled: no more polling.
    await vi.advanceTimersByTimeAsync(12000)
    await flushPromises()
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(2)
  })

  it('stops polling and says why when the server refuses (a 403 never clears by asking again)', async () => {
    useClock(true)
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([exportRow({ status: 'running' })]),
      'GET /api/household/exports/12': () => jsonResponse({ detail: 'Only an owner can export.' }, 403),
    })
    const w = await mountActive()

    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(w.get('[data-testid="export-poll-error"]').text()).toBe('Only an owner can export.')

    await vi.advanceTimersByTimeAsync(12000)
    await flushPromises()
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(1)
  })

  it('keeps a server fault\'s own words off the screen when starting fails', async () => {
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([]),
      'POST /api/household/export': () => jsonResponse({ detail: 'Traceback (most recent call last)' }, 500),
    })
    const w = await mountActive()

    await w.get('[data-testid="export-start"]').trigger('click')
    await flushPromises()

    expect(w.get('[data-testid="export-error"]').text()).toBe("The export didn't start. Try again.")
  })

  it('resumes polling an export still running when the tab first shows', async () => {
    useClock(true)
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([exportRow({ status: 'running' })]),
      'GET /api/household/exports/12': () => jsonResponse(exportRow({ status: 'running' })),
    })
    await mountActive()

    await vi.advanceTimersByTimeAsync(3000)
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(1)
  })

  it('shows a failed export with the kind of failure', async () => {
    useClock(true)
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([exportRow({ status: 'running' })]),
      'GET /api/household/exports/12': () =>
        jsonResponse(exportRow({ status: 'failed', finished_at: '2026-12-03T10:01:00Z', error: 'OSError' })),
    })
    const w = await mountActive()

    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    const row = w.get('[data-testid="export-row-12"]')
    expect(row.text()).toContain('Failed')
    expect(row.text()).toContain('OSError')
    expect(w.find('[data-testid="export-download-12"]').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(9000)
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(1)
  })

  it('stops polling when unmounted', async () => {
    useClock(true)
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([exportRow({ status: 'running' })]),
      'GET /api/household/exports/12': () => jsonResponse(exportRow({ status: 'running' })),
    })
    const w = await mountActive()
    await vi.advanceTimersByTimeAsync(3000)
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(1)

    w.unmount()
    wrapper = undefined
    await vi.advanceTimersByTimeAsync(15000)
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(1)
  })

  it('stops polling while the tab is hidden and picks up again when it shows', async () => {
    useClock(true)
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([exportRow({ status: 'running' })]),
      'GET /api/household/exports/12': () => jsonResponse(exportRow({ status: 'running' })),
    })
    const w = await mountActive()

    await w.setProps({ active: false })
    await vi.advanceTimersByTimeAsync(15000)
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(0)

    await w.setProps({ active: true })
    await vi.advanceTimersByTimeAsync(3000)
    expect(calls(fetchMock, 'GET /api/household/exports/12')).toBe(1)
    // The list itself is not fetched again.
    expect(calls(fetchMock, 'GET /api/household/exports')).toBe(1)
  })

  it('shows the server reason when an export is already running', async () => {
    routeFetch(fetchMock, {
      'GET /api/household/exports': () => jsonResponse([]),
      'POST /api/household/export': () =>
        jsonResponse({ detail: 'An export of yours is still being prepared.' }, 409),
    })
    const w = await mountActive()

    await w.get('[data-testid="export-start"]').trigger('click')
    await flushPromises()
    const error = w.get('[data-testid="export-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toBe('An export of yours is still being prepared.')
  })

  describe('deleting the household', () => {
    beforeEach(() => {
      routeFetch(fetchMock, {
        'GET /api/household/exports': () => jsonResponse([]),
        'DELETE /api/household': () => jsonResponse({ id: 1, erasing_at: '2026-12-03T10:00:00Z' }, 202),
      })
    })

    it('says what deleting does, in the danger card', async () => {
      const w = await mountActive()
      expect(w.text()).toContain('Delete Home')
      expect(w.text()).toContain(
        'Deletes every document, file and member of Home for good. It cannot be undone. Export it first if you may want it back.',
      )
      expect(w.find('label[for="erase-name"]').text()).toBe('Type Home to confirm')
      expect(w.get('[data-testid="erase-submit"]').text()).toBe('Delete household')
    })

    it('sends nothing when the typed name does not match', async () => {
      const w = await mountActive()

      await w.get('[data-testid="erase-name"]').setValue('home')
      await w.get('[data-testid="erase-submit"]').trigger('click')
      await flushPromises()

      expect(calls(fetchMock, 'DELETE /api/household')).toBe(0)
      const error = w.get('[data-testid="erase-error"]')
      expect(error.attributes('role')).toBe('alert')
      expect(error.text()).toBe("Type the household's name exactly as shown: Home")
      expect(hardNavigateMock).not.toHaveBeenCalled()
    })

    it('erases with the exact name, then loads a fresh page', async () => {
      const w = await mountActive()

      await w.get('[data-testid="erase-name"]').setValue('Home')
      await w.get('[data-testid="erase-submit"]').trigger('click')
      await flushPromises()

      const erase = fetchMock.mock.calls.find(
        ([, init]) => (init as RequestInit | undefined)?.method === 'DELETE',
      ) as [string, RequestInit]
      expect(erase[0]).toBe('/api/household')
      expect(erase[1].body).toBe(JSON.stringify({ name: 'Home' }))
      expect(hardNavigateMock).toHaveBeenCalledWith('/')
    })

    it('shows the server reason when it refuses', async () => {
      routeFetch(fetchMock, {
        'GET /api/household/exports': () => jsonResponse([]),
        'DELETE /api/household': () =>
          jsonResponse({ detail: 'Files from before households remain, so nothing was erased.' }, 409),
      })
      const w = await mountActive()

      await w.get('[data-testid="erase-name"]').setValue('Home')
      await w.get('[data-testid="erase-submit"]').trigger('click')
      await flushPromises()

      expect(w.get('[data-testid="erase-error"]').text()).toBe(
        'Files from before households remain, so nothing was erased.',
      )
      expect(hardNavigateMock).not.toHaveBeenCalled()
    })
  })
})
