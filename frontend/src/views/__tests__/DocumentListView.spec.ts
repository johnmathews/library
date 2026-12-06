import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import DocumentListView from '../DocumentListView.vue'
import type { DocumentListItem } from '@/api/documents'
import { DEFAULT_KIND_COLORS, type DashboardField } from '@/api/settings'
import { useFlashStore } from '@/stores/flash'
import { useAuthStore } from '@/stores/auth'
import { useJobsStore } from '@/stores/jobs'
import { useSavedViewsStore } from '@/stores/savedViews'
import { usePageTitle } from '@/composables/usePageTitle'
import { TABLE_WIDTH_MARGIN, tableMinWidth } from '@/composables/useDashboardLayout'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeItem(overrides: Partial<DocumentListItem> = {}): DocumentListItem {
  return {
    id: 12,
    title: 'Energierekening mei 2026',
    summary: null,
    kind: { slug: 'invoice', name: 'Invoice' },
    sender: { id: 3, name: 'Eneco' },
    recipient: { id: 5, name: 'John' },
    tags: [],
    projects: [],
    matters: [],
    document_date: '2026-05-15',
    due_date: null,
    expiry_date: null,
    language: 'nld',
    status: 'indexed',
    mime_type: 'application/pdf',
    page_count: 2,
    created_at: '2026-06-10T12:00:00Z',
    updated_at: '2026-06-11T09:30:00Z',
    has_searchable_pdf: true,
    has_thumbnail: true,
    amount_total: null,
    currency: null,
    snippet: null,
    rank: null,
    review_status: 'unreviewed',
    review_findings: [],
    ...overrides,
  }
}

/** Seed the active auth store with a user whose dashboard_fields match `fields`. */
function seedPrefs(fields: DashboardField[]): void {
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username: 'a',
    display_name: 'A',
    is_admin: false,
    // A member: the to-do strip is for a role that can act on it.
    active_household: { id: 1, name: 'Home', role: 'member' },
    preferences: { dashboard_fields: fields },
  }
}

function listBody(items: DocumentListItem[], total = items.length) {
  return { items, total, limit: 25, offset: 0 }
}

const KINDS = [
  { slug: 'invoice', name: 'Invoice', document_count: 3 },
  { slug: 'receipt', name: 'Receipt', document_count: 0 },
]
const SENDERS = [{ id: 3, name: 'Eneco', document_count: 3 }]
const RECIPIENTS = [{ id: 5, name: 'John', document_count: 7 }]
const TAGS = [{ slug: 'energie', name: 'Energie', document_count: 2 }]
const PROJECTS = [{ slug: 'house-purchase', name: 'House purchase', document_count: 4 }]
const MATTERS = [{ slug: 'acme-merger', name: 'Acme merger', document_count: 6 }]
const FACETS = {
  facets: [
    {
      key: 'category',
      label: 'Category',
      ordinal: 0,
      values: [
        { key: 'software', label: 'Software', parent_id: null, aliases: [] },
        { key: 'energy', label: 'Energy', parent_id: null, aliases: [] },
      ],
    },
    { key: 'vehicle', label: 'Vehicle', ordinal: 1, values: [] },
  ],
}

const Stub = { template: '<div />' }

describe('DocumentListView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let pinia: Pinia
  let wrapper: VueWrapper | undefined
  /** What GET /api/documents responds with; tests override per case. */
  let listResponse: () => Response
  /** What the "needs review" count probe (review_status=needs_review&limit=1)
   *  responds with; defaults to zero so the button is hidden unless a test opts in. */
  let reviewCountResponse: () => Response
  /** What the held-emails count probe (GET /api/held-emails, limit=1) responds
   *  with; defaults to zero so the button is hidden unless a test opts in. */
  let heldCountResponse: () => Response
  /** The household's mail-in (GET /api/household/email); off unless a test opts in. */
  let mailInResponse: () => Response

  beforeEach(async () => {
    // Isolate persisted UI prefs (e.g. `library:doc-sort-v1`) between tests so a
    // sort choice in one case never leaks into the next.
    localStorage.clear()
    // Most of this file is about the tiles (thumbnails, the grid, the summary),
    // so it pins them; the 'layouts' block clears this to test the default.
    localStorage.setItem('library:doc-layout-v2', 'tiles')
    // The taxonomy-options cache lives in Pinia now; the fresh `createPinia()`
    // below gives each test an empty cache (no explicit reset needed).
    listResponse = () => jsonResponse(listBody([]))
    reviewCountResponse = () => jsonResponse(listBody([], 0))
    heldCountResponse = () => jsonResponse({ items: [], total: 0, limit: 1, offset: 0 })
    mailInResponse = () => jsonResponse({ enabled: false, address: null, previous_address_until: null, senders: [] })
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
      if (url === '/api/household/email') return Promise.resolve(mailInResponse())
      if (url === '/api/senders') return Promise.resolve(jsonResponse(SENDERS))
      if (url === '/api/recipients') return Promise.resolve(jsonResponse(RECIPIENTS))
      if (url === '/api/tags') return Promise.resolve(jsonResponse(TAGS))
      if (url === '/api/projects') return Promise.resolve(jsonResponse(PROJECTS))
      if (url === '/api/matters') return Promise.resolve(jsonResponse(MATTERS))
      if (url === '/api/facets') return Promise.resolve(jsonResponse(FACETS))
      if (url.startsWith('/api/settings')) {
        // Echo the persisted field list back (server-cleaned shape).
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        return Promise.resolve(jsonResponse({ dashboard_fields: body.dashboard_fields ?? [] }))
      }
      if (url === '/api/saved-views') {
        if (init?.method === 'POST') {
          const body = init.body ? JSON.parse(String(init.body)) : {}
          return Promise.resolve(
            jsonResponse(
              {
                id: 1,
                name: body.name,
                filter_state: body.filter_state ?? {},
                pinned: body.pinned ?? false,
                sort_order: 0,
                created_at: '2026-07-01T00:00:00Z',
                updated_at: '2026-07-01T00:00:00Z',
              },
              201,
            ),
          )
        }
        return Promise.resolve(jsonResponse([]))
      }
      if (url.startsWith('/api/held-emails')) {
        return Promise.resolve(heldCountResponse())
      }
      if (url.startsWith('/api/documents')) {
        // The needs-review count probe is a distinct total-only query.
        if (/review_status=needs_review/.test(url) && /[?&]limit=1(&|$)/.test(url)) {
          return Promise.resolve(reviewCountResponse())
        }
        return Promise.resolve(listResponse())
      }
      return Promise.resolve(jsonResponse({ detail: `unexpected ${url}` }, 500))
    })
    pinia = createPinia()
    setActivePinia(pinia)
    // Seed a full default field set so that tests which assert kind/sender/date
    // see those fields rendered without needing to configure prefs themselves.
    seedPrefs(['kind', 'sender', 'tags', 'date', 'language', 'status', 'amount', 'file_type'])
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'documents', component: DocumentListView },
        { path: '/documents/:id', name: 'document-detail', component: Stub },
        { path: '/documents/:id/delete', name: 'document-delete', component: Stub },
        { path: '/upload', name: 'upload', component: Stub },
        { path: '/saved-views', name: 'saved-views', component: Stub },
        { path: '/held-emails', name: 'held-emails', component: Stub },
      ],
    })
    await router.push('/')
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
  })

  async function mountView(): Promise<VueWrapper> {
    wrapper = mount(DocumentListView, { global: { plugins: [router, pinia] } })
    await flushPromises()
    return wrapper
  }

  function documentUrls(): string[] {
    return fetchMock.mock.calls
      .map((call) => String(call[0]))
      .filter((url) => url.startsWith('/api/documents'))
      // Exclude the needs-review count probe (limit=1) so list-fetch assertions
      // (order, count) aren't perturbed by it.
      .filter((url) => !(/review_status=needs_review/.test(url) && /[?&]limit=1(&|$)/.test(url)))
  }

  it('accents a tile with its kind default colour (invoice → category blue)', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()])) // makeItem() is an invoice
    const w = await mountView()
    const tile = w.find('[data-testid="doc-card"]')
    expect(tile.classes()).toContain('app-doc-card--accented')
    expect(tile.attributes('style') ?? '').toContain(`--card-accent: ${DEFAULT_KIND_COLORS.invoice}`)
  })

  it('leaves a neutral kind (other) with no border accent', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ kind: { slug: 'other', name: 'Other' } })]))
    const w = await mountView()
    const tile = w.find('[data-testid="doc-card"]')
    expect(tile.classes()).not.toContain('app-doc-card--accented')
    expect(tile.attributes('style') ?? '').not.toContain('--card-accent')
  })

  it("applies a user's per-kind override over the default palette", async () => {
    useAuthStore().user!.preferences.kind_colors = { invoice: '#112233' }
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    const tile = w.find('[data-testid="doc-card"]')
    expect(tile.attributes('style') ?? '').toContain('--card-accent: #112233')
  })

  it('hides the tile description only when the preference is on AND on a phone', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ summary: 'A description.' })]))

    // Phone + preference OFF (default): the description renders.
    stubMatchMedia(true)
    let w = await mountView()
    expect(w.find('[data-testid="doc-summary"]').exists()).toBe(true)

    // Phone + preference ON: the description is removed from the DOM.
    useAuthStore().user!.preferences.hide_summary_mobile = true
    w = await mountView()
    expect(w.find('[data-testid="doc-summary"]').exists()).toBe(false)

    // Larger screen + preference ON: the description still renders (phones only).
    stubMatchMedia(false)
    w = await mountView()
    expect(w.find('[data-testid="doc-summary"]').exists()).toBe(true)
  })

  it('renders tiles in the dashboard grid with title link, tags, sender and date', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()

    expect(usePageTitle().pageTitle.value).toBe('Documents')
    expect(w.find('ul.app-doc-grid').exists()).toBe(true)
    const tile = w.find('[data-testid="doc-card"]')
    expect(tile.exists()).toBe(true)
    // Exactly ONE anchor per tile (the title link).
    expect(tile.findAll('a')).toHaveLength(1)
    const titleLink = tile.find('.app-doc-card__title a')
    expect(titleLink.text()).toBe('Energierekening mei 2026')
    expect(titleLink.attributes('href')).toBe('/documents/12')
    // Titles are ink, not violet: the whole tile is the link (mockup 261121-documents).
    expect(titleLink.classes()).toContain('text-ink')
    expect(tile.find('.app-doc-card__meta').text()).toContain('Invoice')
    expect(tile.find('.app-doc-card__meta').text()).toContain('Dutch')
    expect(tile.find('.app-doc-card__sender').text()).toBe('Eneco')
    expect(tile.find('.app-doc-card__date').text()).toBe('Date 15 May 2026')
    expect(tile.find('.app-doc-card__thumbnail img').attributes('src')).toBe(
      '/api/documents/12/thumbnail',
    )
    expect(w.find('[data-testid="result-count"]').text()).toBe('1 document')
  })

  it('renders the extra date fields (due/expiry/added/last-edited) with prefixed labels', async () => {
    seedPrefs(['due_date', 'expiry_date', 'added_date', 'last_edited'])
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({
            due_date: '2026-06-03',
            expiry_date: '2027-08-12',
            created_at: '2026-06-10T12:00:00Z',
            updated_at: '2026-06-11T09:30:00Z',
          }),
        ]),
      )
    const w = await mountView()
    expect(w.find('[data-testid="doc-due-date"]').text()).toContain('Due')
    expect(w.find('[data-testid="doc-due-date"]').text()).toContain('3 June 2026')
    expect(w.find('[data-testid="doc-expiry-date"]').text()).toContain('Expires')
    expect(w.find('[data-testid="doc-expiry-date"]').text()).toContain('12 August 2027')
    // added/last-edited are datetimes: the date portion is shown (no time).
    expect(w.find('[data-testid="doc-added-date"]').text()).toContain('Added')
    expect(w.find('[data-testid="doc-added-date"]').text()).toContain('10 June 2026')
    expect(w.find('[data-testid="doc-last-edited"]').text()).toContain('Edited')
    expect(w.find('[data-testid="doc-last-edited"]').text()).toContain('11 June 2026')
    // The bare document-date span is absent when 'date' isn't an enabled field.
    expect(w.find('.app-doc-card__date').exists()).toBe(false)
  })

  it('omits an extra date field when the document has no value for it', async () => {
    seedPrefs(['due_date'])
    listResponse = () => jsonResponse(listBody([makeItem({ due_date: null })]))
    const w = await mountView()
    expect(w.find('[data-testid="doc-due-date"]').exists()).toBe(false)
  })

  it('lets the user choose tiles-per-row, persisted to localStorage and applied as a CSS var', async () => {
    localStorage.removeItem('library:doc-grid-cols')
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()

    const select = w.find('[data-testid="grid-cols-select"]')
    expect(select.exists()).toBe(true)
    // Default is Auto: no desktop override var on the grid (responsive
    // breakpoints win), though the phone var is always present.
    expect(w.find('#dashboard-grid').attributes('style') ?? '').not.toContain('--doc-grid-cols:')

    await select.setValue('5')
    await flushPromises()
    expect(w.find('#dashboard-grid').attributes('style')).toContain('--doc-grid-cols: 5')
    expect(localStorage.getItem('library:doc-grid-cols')).toContain('5')
  })

  it('labels the document date with a muted "Date" prefix', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    const dateEl = w.find('[data-testid="doc-date"]')
    expect(dateEl.exists()).toBe(true)
    expect(dateEl.text()).toBe('Date 15 May 2026')
  })

  /** Stub window.matchMedia so useMediaQuery reports whether we're on a phone. */
  function stubMatchMedia(isPhone: boolean): void {
    vi.stubGlobal(
      'matchMedia',
      vi.fn((query: string) => ({
        matches: isPhone && query.includes('max-width: 640px'),
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    )
  }

  it('abbreviates the month in the date on small screens', async () => {
    stubMatchMedia(true)
    listResponse = () => jsonResponse(listBody([makeItem({ document_date: '2019-09-17' })]))
    const w = await mountView()
    // en-GB would give "Sept"; the compact form is clamped to 3 letters.
    expect(w.find('[data-testid="doc-date"]').text()).toBe('Date 17 Sep 2019')
  })

  it('uses the full month name in the date on larger screens', async () => {
    stubMatchMedia(false)
    listResponse = () => jsonResponse(listBody([makeItem({ document_date: '2019-09-17' })]))
    const w = await mountView()
    expect(w.find('[data-testid="doc-date"]').text()).toBe('Date 17 September 2019')
  })

  it('applies the phone-column count as the --doc-grid-cols-phone var', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    // auth.phoneColumns defaults to 2 with no stored preference.
    expect(w.find('#dashboard-grid').attributes('style')).toContain('--doc-grid-cols-phone: 2')
  })

  it('sort control round-trips field + direction through the URL and the request', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()

    // Default is added_date; selecting a non-default field puts it in the URL
    // and re-fetches with the sort param.
    await w.find('[data-testid="sort-field-select"]').setValue('document_date')
    await flushPromises()
    expect(router.currentRoute.value.query.sort).toBe('document_date')
    expect(documentUrls().at(-1)).toContain('sort=document_date')

    // Direction toggle flips desc -> asc and appears in the URL.
    await w.find('[data-testid="sort-dir-toggle"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.dir).toBe('asc')
    expect(documentUrls().at(-1)).toContain('direction=asc')

    // Back to the default field clears the sort param (canonical URL stays clean).
    await w.find('[data-testid="sort-field-select"]').setValue('added_date')
    await flushPromises()
    expect(router.currentRoute.value.query.sort).toBeUndefined()
  })

  it('remembers the sort choice and re-applies it on a fresh bare-URL mount', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()

    // Choose a non-default field + direction, then confirm it was persisted.
    // (Each change re-fetches; the controls row unmounts while loading, so flush
    // between interactions before re-querying the DOM.)
    await w.find('[data-testid="sort-field-select"]').setValue('document_date')
    await flushPromises()
    await w.find('[data-testid="sort-dir-toggle"]').trigger('click')
    await flushPromises()
    expect(localStorage.getItem('library:doc-sort-v1')).toContain('document_date')

    // Navigate away, then back to a bare `/` (no sort param) and remount: the
    // remembered preference drives both the control and the request.
    w.unmount()
    await router.push('/')
    const w2 = await mountView()
    expect(
      (w2.find('[data-testid="sort-field-select"]').element as HTMLSelectElement).value,
    ).toBe('document_date')
    expect(documentUrls().at(-1)).toContain('sort=document_date')
    expect(documentUrls().at(-1)).toContain('direction=asc')
  })

  it('disables the sort control while a search query is active (rank wins)', async () => {
    await router.push({ path: '/', query: { q: 'factuur' } })
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()

    expect(w.find('[data-testid="sort-field-select"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="sort-dir-toggle"]').attributes('disabled')).toBeDefined()
  })

  it('renders card meta fields in the stored order', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    seedPrefs(['date', 'kind'])
    const w = await mountView()
    const html = w.find('.app-doc-card__meta').html()
    // date span before kind badge.
    expect(html.indexOf('app-doc-card__date')).toBeLessThan(html.indexOf('Invoice'))

    w.unmount()
    seedPrefs(['kind', 'date'])
    const w2 = await mountView()
    const html2 = w2.find('.app-doc-card__meta').html()
    expect(html2.indexOf('Invoice')).toBeLessThan(html2.indexOf('app-doc-card__date'))
  })

  it('keeps the ungated "Needs review" badge pinned first, outside the ordered fields', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ review_status: 'needs_review' })]))
    // Even with no fields enabled, the review badge still renders.
    seedPrefs([])
    const w = await mountView()
    const meta = w.find('.app-doc-card__meta')
    expect(meta.find('[data-testid="review-badge"]').exists()).toBe(true)
  })

  it('start-review-queue loads the queue and navigates to the first flagged doc', async () => {
    // Count probe says work exists (button shows); the queue-load query returns
    // the flagged docs so start() has an id to open.
    reviewCountResponse = () => jsonResponse(listBody([], 2))
    const flagged = [
      makeItem({ id: 41, review_status: 'needs_review' }),
      makeItem({ id: 42, review_status: 'needs_review' }),
    ]
    listResponse = () => jsonResponse(listBody(flagged, 2))
    seedPrefs([])
    const w = await mountView()
    const push = vi.spyOn(router, 'push')

    const startBtn = w.find('[data-testid="start-review-queue"]')
    expect(startBtn.exists()).toBe(true)
    await startBtn.trigger('click')
    await flushPromises()

    expect(push).toHaveBeenCalledWith({
      name: 'document-detail',
      params: { id: 41 },
      query: { queue: '1' },
    })
  })

  it('shows a short plain-language reason next to the review badge', async () => {
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({
            review_status: 'needs_review',
            review_findings: [
              { rule: 'date_plausibility', field: 'document_date', message: 'future date' },
            ],
          }),
        ]),
      )
    seedPrefs([])
    const w = await mountView()
    const reason = w.find('[data-testid="review-reason"]')
    expect(reason.exists()).toBe(true)
    expect(reason.text()).toBe('Unlikely date')
  })

  it('Fields menu opens a popover and persists a toggle via PUT /api/settings', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    seedPrefs(['kind'])
    const w = await mountView()

    expect(w.find('[data-testid="dashboard-fields-panel"]').exists()).toBe(false)
    await w.find('[data-testid="dashboard-fields-button"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="dashboard-fields-panel"]').exists()).toBe(true)

    // Enable "sender" (currently off) — persists and updates the store.
    await w.find('[data-testid="dashboard-field-sender"]').setValue(true)
    await flushPromises()

    const settingsPut = fetchMock.mock.calls.find(
      (call) => String(call[0]) === '/api/settings' && (call[1] as RequestInit)?.method === 'PUT',
    )
    expect(settingsPut).toBeTruthy()
    expect(JSON.parse(String((settingsPut![1] as RequestInit).body))).toEqual({
      dashboard_fields: ['kind', 'sender'],
    })
    expect(useAuthStore().dashboardFields).toEqual(['kind', 'sender'])
  })

  it('saves the current filter/search state as a named view via the Save-view control', async () => {
    await router.push('/?kind=invoice&q=rekening')
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()

    // The control opens a popover with the name input + pin checkbox.
    expect(w.find('[data-testid="save-view-panel"]').exists()).toBe(false)
    await w.find('[data-testid="save-view-menu"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="save-view-panel"]').exists()).toBe(true)

    await w.find('[data-testid="save-view-name"]').setValue('Unpaid invoices')
    await w.find('[data-testid="save-view-pinned"]').setValue(true)
    await w.find('[data-testid="save-view-panel"] form').trigger('submit')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) => String(call[0]) === '/api/saved-views' && (call[1] as RequestInit)?.method === 'POST',
    )
    expect(post).toBeTruthy()
    // The saved filter_state is the EXACT current URL query (buildDocumentQuery).
    expect(JSON.parse(String((post![1] as RequestInit).body))).toEqual({
      name: 'Unpaid invoices',
      filter_state: { q: 'rekening', kind: 'invoice' },
      pinned: true,
    })
    // A success flash is queued for the next view render.
    expect(useFlashStore().message).toBe('View saved')
  })

  it("a saved view's captured filter_state includes the active facet selection", async () => {
    await router.push('/?kind=invoice&facet=category:software')
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    await flushPromises() // GET /api/facets

    await w.find('[data-testid="save-view-menu"]').trigger('click')
    await flushPromises()
    await w.find('[data-testid="save-view-name"]').setValue('Software invoices')
    await w.find('[data-testid="save-view-panel"] form').trigger('submit')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) => String(call[0]) === '/api/saved-views' && (call[1] as RequestInit)?.method === 'POST',
    )
    expect(post).toBeTruthy()
    expect(JSON.parse(String((post![1] as RequestInit).body))).toEqual({
      name: 'Software invoices',
      filter_state: { kind: 'invoice', facet: ['category:software'] },
      pinned: false,
    })
  })

  it("re-applying a saved view whose filter_state carries a facet restores it (selects + request)", async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    const savedViews = useSavedViewsStore()
    savedViews.views = [
      {
        id: 4,
        name: 'Software invoices',
        filter_state: { kind: 'invoice', facet: ['category:software'] },
        pinned: false,
        sort_order: 0,
        created_at: '2026-07-01T00:00:00Z',
        updated_at: '2026-07-01T00:00:00Z',
      },
    ]
    savedViews.loaded = true
    await w.find('[data-testid="save-view-menu"]').trigger('click')
    await flushPromises()
    await w.find('[data-testid="apply-view-4"]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.query).toEqual({
      kind: 'invoice',
      facet: ['category:software'],
    })
    expect(
      (w.get('[data-testid="facet-select-category"]').element as HTMLSelectElement).value,
    ).toBe('software')
    const listCall = documentUrls().at(-1)
    expect(listCall).toBeDefined()
    expect(new URLSearchParams(listCall!.split('?')[1]).getAll('facet')).toEqual([
      'category:software',
    ])
  })

  it('quick-applies an existing saved view from the popover, navigating home with its query', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    const savedViews = useSavedViewsStore()
    savedViews.views = [
      {
        id: 3,
        name: 'Tax 2026',
        filter_state: { tag: 'tax' },
        pinned: false,
        sort_order: 0,
        created_at: '2026-07-01T00:00:00Z',
        updated_at: '2026-07-01T00:00:00Z',
      },
    ]
    savedViews.loaded = true
    await w.find('[data-testid="save-view-menu"]').trigger('click')
    await flushPromises()
    await w.find('[data-testid="apply-view-3"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ tag: 'tax' })
  })

  it('places the Fields button in the sort/tiles controls row', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    // The controls row aligns its items at the bottom (items-end); the Fields
    // button now lives there alongside the sort field + tiles-per-row selects.
    const controls = w
      .findAll('.items-end')
      .find((el) => el.find('[data-testid="grid-cols-select"]').exists())
    expect(controls).toBeTruthy()
    expect(controls!.find('[data-testid="dashboard-fields-button"]').exists()).toBe(true)
    expect(controls!.find('[data-testid="sort-field-select"]').exists()).toBe(true)
  })

  it('links to the saved-views management page from the dashboard controls row', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    const link = w.find('[data-testid="manage-saved-views-link"]')
    expect(link.exists()).toBe(true)
    expect(link.attributes('href')).toBe('/saved-views')
    expect(link.text()).toContain('Saved views')
  })

  it('shows "N documents need review" in the yellow to-do strip when some need review', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    reviewCountResponse = () => jsonResponse(listBody([], 4))
    const w = await mountView()

    const button = w.find('[data-testid="needs-review-filter"]')
    expect(button.exists()).toBe(true)
    expect(button.text()).toContain('4 documents need review')
    expect(button.text()).toContain('Show them')
    expect(button.attributes('aria-pressed')).toBe('false')
    // It sits in the to-do strip: attention ground, a "To do" label (brand
    // spec §3.2: yellow = the owner has something to do), not a red alarm.
    const strip = w.find('[data-testid="attention-row"]')
    expect(strip.element.contains(button.element)).toBe(true)
    expect(strip.classes()).toContain('bg-attention-tint')
    expect(strip.text()).toContain('To do')
    expect(strip.classes().join(' ')).not.toMatch(/red|deficit|error/)
  })

  it('says the review filter is active and offers to clear it', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    reviewCountResponse = () => jsonResponse(listBody([], 2))
    const w = await mountView()
    await w.find('[data-testid="needs-review-filter"]').trigger('click')
    await flushPromises()
    const button = w.find('[data-testid="needs-review-filter"]')
    expect(button.attributes('aria-pressed')).toBe('true')
    expect(button.text()).toContain('Showing these · Clear')
  })

  it('singularises the review count for exactly one document', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    reviewCountResponse = () => jsonResponse(listBody([], 1))
    const w = await mountView()
    expect(w.find('[data-testid="needs-review-filter"]').text()).toContain('1 document needs review')
  })

  it('hides the review button entirely when nothing needs review', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    reviewCountResponse = () => jsonResponse(listBody([], 0))
    const w = await mountView()
    expect(w.find('[data-testid="needs-review-filter"]').exists()).toBe(false)
  })

  it('hides the held-emails button entirely when nothing is held', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    expect(w.find('[data-testid="held-emails-button"]').exists()).toBe(false)
  })

  it('shows "N emails held" with the probe total, next to the review button', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    reviewCountResponse = () => jsonResponse(listBody([], 2))
    heldCountResponse = () => jsonResponse({ items: [], total: 3, limit: 1, offset: 0 })
    const w = await mountView()

    const button = w.find('[data-testid="held-emails-button"]')
    expect(button.exists()).toBe(true)
    expect(button.text()).toContain('3 emails held')
    expect(button.attributes('href')).toBe('/held-emails')
    expect(button.text()).toContain('Review them')
    // It shares the to-do strip with the review button.
    expect(w.find('[data-testid="needs-review-filter"]').exists()).toBe(true)
  })

  it('shows the held-emails button even when nothing needs review', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    heldCountResponse = () => jsonResponse({ items: [], total: 1, limit: 1, offset: 0 })
    const w = await mountView()
    expect(w.find('[data-testid="needs-review-filter"]').exists()).toBe(false)
    expect(w.find('[data-testid="held-emails-button"]').text()).toContain('1 email held')
  })

  it('navigates to /held-emails when the held-emails button is clicked', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    heldCountResponse = () => jsonResponse({ items: [], total: 2, limit: 1, offset: 0 })
    const w = await mountView()

    await w.find('[data-testid="held-emails-button"]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/held-emails')
  })

  it('toggles the needs_review filter through the URL when clicked', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    reviewCountResponse = () => jsonResponse(listBody([], 2))
    const w = await mountView()

    await w.find('[data-testid="needs-review-filter"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.review).toBe('needs_review')

    // Clicking again clears it.
    await w.find('[data-testid="needs-review-filter"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.review).toBeUndefined()
  })

  it('makes the whole card clickable via a stretched title link', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    const tile = w.find('[data-testid="doc-card"]')
    // The card is the positioning context; the single title anchor stretches
    // over it (after:absolute after:inset-0) so a tap anywhere navigates.
    expect(tile.classes()).toContain('relative')
    const titleLink = tile.find('.app-doc-card__title a')
    expect(titleLink.classes()).toContain('after:absolute')
    expect(titleLink.classes()).toContain('after:inset-0')
    // Still exactly one anchor — no nested links introduced.
    expect(tile.findAll('a')).toHaveLength(1)
  })

  it('falls back to an untitled label and a placeholder thumbnail', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ title: null, has_thumbnail: false })]))
    const w = await mountView()
    expect(w.find('.app-doc-card__title a').text()).toBe('Untitled document')
    expect(w.find('.app-doc-card__thumbnail img').exists()).toBe(false)
    // Default fixture is a PDF; with no thumbnail it renders the padlock placeholder.
    expect(w.find('.app-doc-card__thumbnail-fallback').text()).toContain('Protected PDF')
  })

  it('shows a padlock placeholder for a PDF with no thumbnail (password-protected)', async () => {
    listResponse = () =>
      jsonResponse(listBody([makeItem({ has_thumbnail: false, mime_type: 'application/pdf' })]))
    const w = await mountView()
    expect(w.find('[data-testid="thumbnail-locked"]').exists()).toBe(true)
    expect(w.find('.app-doc-card__thumbnail-fallback').text()).toContain('Protected PDF')
  })

  it('shows the generic "File" label for a non-text file without a thumbnail', async () => {
    listResponse = () =>
      jsonResponse(
        listBody([makeItem({ has_thumbnail: false, mime_type: 'application/octet-stream' })]),
      )
    const w = await mountView()
    expect(w.find('[data-testid="thumbnail-locked"]').exists()).toBe(false)
    // A non-text type never renders the metadata facsimile, even with metadata.
    expect(w.find('[data-testid="markdown-preview"]').exists()).toBe(false)
    expect(w.find('.app-doc-card__thumbnail-fallback').text()).toBe('File')
  })

  it('renders a metadata facsimile (not "Text") for a text/markdown tile', async () => {
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({
            has_thumbnail: false,
            mime_type: 'text/markdown',
            title: 'Energierekening mei 2026',
            kind: { slug: 'invoice', name: 'Invoice' },
            sender: { id: 3, name: 'Eneco' },
            recipient: { id: 5, name: 'John' },
            document_date: '2026-05-15',
          }),
        ]),
      )
    const w = await mountView()
    const preview = w.find('[data-testid="markdown-preview"]')
    expect(preview.exists()).toBe(true)
    const text = preview.text()
    // Title heading + one line per non-empty field (kind / sender / recipient / date).
    expect(text).toContain('Energierekening mei 2026')
    expect(text).toContain('Invoice')
    expect(text).toContain('Eneco')
    expect(text).toContain('John')
    // The generic "Text" placeholder is gone.
    expect(w.find('.app-doc-card__thumbnail-fallback').text()).not.toBe('Text')
  })

  it('omits empty metadata rows in the facsimile', async () => {
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({
            has_thumbnail: false,
            mime_type: 'text/markdown',
            title: 'Just a title',
            kind: null,
            sender: null,
            recipient: null,
            document_date: null,
          }),
        ]),
      )
    const w = await mountView()
    const preview = w.find('[data-testid="markdown-preview"]')
    expect(preview.exists()).toBe(true)
    expect(preview.text()).toContain('Just a title')
    // No dangling field labels when their values are absent.
    expect(preview.text()).not.toContain('From')
    expect(preview.text()).not.toContain('To')
  })

  it('renders a metadata facsimile (not "Text") for a text/plain tile with metadata', async () => {
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({
            has_thumbnail: false,
            mime_type: 'text/plain',
            title: 'Meterstanden 2026',
            kind: { slug: 'invoice', name: 'Invoice' },
            sender: { id: 3, name: 'Eneco' },
          }),
        ]),
      )
    const w = await mountView()
    const preview = w.find('[data-testid="markdown-preview"]')
    expect(preview.exists()).toBe(true)
    const text = preview.text()
    expect(text).toContain('Meterstanden 2026')
    expect(text).toContain('Invoice')
    expect(text).toContain('Eneco')
    // The generic "Text" placeholder is gone.
    expect(w.find('.app-doc-card__thumbnail-fallback').text()).not.toBe('Text')
  })

  it('falls through to "Text" for a text tile with no title or metadata', async () => {
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({
            has_thumbnail: false,
            mime_type: 'text/plain',
            title: null,
            kind: null,
            sender: null,
            recipient: null,
            document_date: null,
          }),
        ]),
      )
    const w = await mountView()
    // hasPreviewMetadata is false, so no facsimile — just the bare "Text" label.
    expect(w.find('[data-testid="markdown-preview"]').exists()).toBe(false)
    expect(w.find('.app-doc-card__thumbnail-fallback').text()).toBe('Text')
  })

  it('swaps a broken thumbnail for the placeholder on image error', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    await w.find('.app-doc-card__thumbnail img').trigger('error')
    expect(w.find('.app-doc-card__thumbnail img').exists()).toBe(false)
    expect(w.find('.app-doc-card__thumbnail-fallback').exists()).toBe(true)
  })

  function inHouseholdAs(role: 'viewer' | 'member' | 'admin' | 'owner'): void {
    const auth = useAuthStore()
    auth.user = { ...auth.user!, active_household: { id: 1, name: 'Home', role } }
  }

  it('shows a viewer no to-do strip: reviewing and held emails are a member\'s to act on', async () => {
    inHouseholdAs('viewer')
    listResponse = () => jsonResponse(listBody([makeItem()]))
    reviewCountResponse = () => jsonResponse(listBody([], 4))
    heldCountResponse = () => jsonResponse({ items: [], total: 3, limit: 1, offset: 0 })
    const w = await mountView()
    expect(w.find('[data-testid="attention-row"]').exists()).toBe(false)
    expect(w.find('[data-testid="needs-review-filter"]').exists()).toBe(false)
    expect(w.find('[data-testid="start-review-queue"]').exists()).toBe(false)
    expect(w.find('[data-testid="held-emails-button"]').exists()).toBe(false)
    // Its documents still show.
    expect(w.findAll('[data-testid="document-card"], .app-doc-card').length).toBeGreaterThan(0)
  })

  it('offers an owner of an empty household two ways to start: upload, and invite someone', async () => {
    inHouseholdAs('owner')
    const w = await mountView()
    const empty = w.find('[data-testid="empty-library"]')
    expect(empty.text()).toContain('No documents yet. Here are two ways to start.')
    expect(empty.find('[data-testid="start-upload"] a').attributes('href')).toBe('/upload')
    expect(empty.find('[data-testid="start-invite"] a').attributes('href')).toBe('/household?tab=invites')
    expect(w.find('[data-testid="empty-results"]').exists()).toBe(false)
  })

  const MAIL_ON = { enabled: true, address: 'dropbox+abc@example.com', previous_address_until: null, senders: [] }

  it('adds Forward mail between the two once the server has mail-in on, leading to the Email-in tab', async () => {
    mailInResponse = () => jsonResponse(MAIL_ON)
    inHouseholdAs('owner')
    const w = await mountView()
    const empty = w.find('[data-testid="empty-library"]')
    expect(empty.text()).toContain('No documents yet. Here are three ways to start.')
    const ids = empty.findAll('[data-testid^="start-"]').map((c) => c.attributes('data-testid'))
    expect(ids).toEqual(['start-upload', 'start-forward', 'start-invite'])
    const card = empty.get('[data-testid="start-forward"]')
    expect(card.text()).toContain('Send letters and bills to Home’s own address. They file themselves.')
    expect(card.get('a').text()).toBe('Get the address')
    expect(card.get('a').attributes('href')).toBe('/household?tab=email-in')
  })

  it('offers a member Forward mail too, who can see the address', async () => {
    mailInResponse = () => jsonResponse(MAIL_ON)
    inHouseholdAs('member')
    const w = await mountView()
    const empty = w.find('[data-testid="empty-library"]')
    expect(empty.find('[data-testid="start-forward"]').exists()).toBe(true)
    expect(empty.text()).toContain('Here are two ways to start.')
  })

  it('leaves Forward mail out when mail-in is off or its answer fails', async () => {
    inHouseholdAs('owner')
    for (const answer of [
      () => jsonResponse({ enabled: false, address: null, previous_address_until: null, senders: [] }),
      () => jsonResponse({ detail: 'boom' }, 500),
    ]) {
      mailInResponse = answer
      const w = await mountView()
      expect(w.find('[data-testid="start-forward"]').exists()).toBe(false)
      w.unmount()
    }
  })

  it('never asks about mail-in for a viewer, who is offered nothing', async () => {
    mailInResponse = () => jsonResponse(MAIL_ON)
    inHouseholdAs('viewer')
    await mountView()
    expect(fetchMock.mock.calls.map((c) => String(c[0]))).not.toContain('/api/household/email')
  })

  it('offers a member only the upload card: inviting is for admins', async () => {
    inHouseholdAs('member')
    const w = await mountView()
    const empty = w.find('[data-testid="empty-library"]')
    expect(empty.text()).toContain('No documents yet. Here is how to start.')
    expect(empty.find('[data-testid="start-upload"]').exists()).toBe(true)
    expect(empty.find('[data-testid="start-invite"]').exists()).toBe(false)
  })

  it('tells a viewer the household is empty, and offers nothing they cannot do', async () => {
    inHouseholdAs('viewer')
    const w = await mountView()
    const empty = w.find('[data-testid="empty-library"]')
    expect(empty.text()).toContain('There are no documents in this household yet.')
    expect(empty.findAll('[data-testid^="start-"]')).toHaveLength(0)
  })

  it('shows the no-results state when a search returns nothing', async () => {
    await router.push('/?q=zonnepanelen')
    const w = await mountView()
    expect(w.find('[data-testid="empty-results"]').text()).toContain('No documents match')
    expect(w.find('[data-testid="empty-library"]').exists()).toBe(false)
  })

  it('fetches with the URL query parameters applied', async () => {
    await router.push('/?q=rekening&kind=invoice&sender_id=3&tag=energie&page=2')
    await mountView()

    const last = new URL(documentUrls().at(-1)!, 'http://test')
    expect(last.searchParams.get('q')).toBe('rekening')
    expect(last.searchParams.get('kind')).toBe('invoice')
    expect(last.searchParams.get('sender_id')).toBe('3')
    expect(last.searchParams.getAll('tag')).toEqual(['energie'])
    // Deep-linked ?page=2 loads pages 1..2 in one batch at offset 0 (limit 50).
    expect(last.searchParams.get('offset')).toBe('0')
    expect(last.searchParams.get('limit')).toBe('50')
  })

  it('sends the recipient filter from the URL to the API', async () => {
    await router.push('/?recipient_id=5')
    await mountView()
    await flushPromises()

    const listCall = fetchMock.mock.calls
      .map((c) => String(c[0]))
      .find((url) => url.startsWith('/api/documents'))
    expect(listCall).toBeDefined()
    const params = new URLSearchParams(listCall!.split('?')[1])
    expect(params.get('recipient_id')).toBe('5')
  })

  it('sends the project filter from the URL to the API', async () => {
    await router.push('/?project=house-purchase')
    await mountView()
    await flushPromises()

    const listCall = fetchMock.mock.calls
      .map((c) => String(c[0]))
      .find((url) => url.startsWith('/api/documents'))
    expect(listCall).toBeDefined()
    const params = new URLSearchParams(listCall!.split('?')[1])
    expect(params.get('project')).toBe('house-purchase')
  })

  it('sends repeated matter filters from the URL to the API (OR)', async () => {
    await router.push('/?matter=acme-merger&matter=estate')
    await mountView()
    await flushPromises()

    const listCall = fetchMock.mock.calls
      .map((c) => String(c[0]))
      .find((url) => url.startsWith('/api/documents'))
    expect(listCall).toBeDefined()
    const params = new URLSearchParams(listCall!.split('?')[1])
    expect(params.getAll('matter')).toEqual(['acme-merger', 'estate'])
  })

  it('applies a facet already in the route query to both the select and the outgoing document request', async () => {
    await router.push('/?facet=category:software')
    const w = await mountView()
    await flushPromises() // GET /api/facets resolves after the initial mount

    // The select shows the right value...
    const select = w.get('[data-testid="facet-select-category"]')
    expect((select.element as HTMLSelectElement).value).toBe('software')

    // ...and the document request was made with it.
    const listCall = documentUrls().at(-1)
    expect(listCall).toBeDefined()
    const params = new URLSearchParams(listCall!.split('?')[1])
    expect(params.getAll('facet')).toEqual(['category:software'])
  })

  it('applies two facets from the route query, AND-composed in the request', async () => {
    await router.push('/?facet=category:software&facet=vehicle:sedan')
    await mountView()
    await flushPromises()

    const listCall = documentUrls().at(-1)
    expect(listCall).toBeDefined()
    const params = new URLSearchParams(listCall!.split('?')[1])
    // vehicle ships with no values in the fetched vocabulary, so its select
    // does not render — but the URL-driven value still reaches the request.
    expect(params.getAll('facet').sort()).toEqual(['category:software', 'vehicle:sedan'])
  })

  it('renders snippets via renderSnippet: <b> kept, script neutralised', async () => {
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({ snippet: 'uw <b>rekening</b> <script>alert(1)</script>', rank: 0.3 }),
        ]),
      )
    await router.push('/?q=rekening')
    const w = await mountView()

    const snippet = w.find('.app-doc-card__snippet')
    expect(snippet.findAll('b')).toHaveLength(1)
    expect(snippet.find('b').text()).toBe('rekening')
    expect(snippet.element.querySelector('script')).toBeNull()
    expect(snippet.text()).toContain('<script>alert(1)</script>')
  })

  it('links a result to its detail page', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ snippet: '<b>rekening</b>' })]))
    await router.push('/?q=rekening')
    const w = await mountView()
    const href = w.find('.app-doc-card__title a').attributes('href') ?? ''
    // The path is what this test is about; the query is asserted separately
    // below, since #140 made the link deliberately carry the active filter.
    expect(href.split('?')[0]).toBe('/documents/12')
  })

  // --- The link carries the active filter (#140) ------------------------------
  //
  // Previous/Next on the detail page walks the set the user was looking at, and
  // the ONLY way it learns that set is from the query on the link that opened
  // it. So this is not cosmetic: without it the whole feature is inert.

  it('carries the active filter on a result link, so detail navigation can follow it', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ snippet: '<b>rekening</b>' })]))
    await router.push('/?q=rekening&tag=post')
    const w = await mountView()
    const href = w.find('.app-doc-card__title a').attributes('href') ?? ''
    expect(href).toContain('q=rekening')
    expect(href).toContain('tag=post')
  })

  it('leaves the link bare when no filter is active', async () => {
    // An unfiltered dashboard would otherwise put sort/page params on every
    // link for no gain, and the detail page treats their absence as the
    // whole-archive fallback.
    listResponse = () => jsonResponse(listBody([makeItem({})]))
    await router.push('/')
    const w = await mountView()
    expect(w.find('.app-doc-card__title a').attributes('href')).toBe('/documents/12')
  })

  it('renders no old text filter-summary element (the bar replaces it)', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    // The DocumentFilterBar replaces the old text-only filter-summary paragraph.
    expect(w.find('[data-testid=”filter-summary”]').exists()).toBe(false)
  })

  // NOTE: “summarises active filters with names resolved from the taxonomy” and
  // “clears all filters from the summary link and refetches unfiltered” were
  // removed because the old text filter-summary / clear-filters link are
  // intentionally replaced by DocumentFilterBar (chips + clear button).
  // Active-filter chip rendering is covered in DocumentFilterBar.spec.ts.

  it('appends a second batch when "Load more" is clicked (offset 25)', async () => {
    // First batch (offset 0) returns a full page of 25; the next offset is the
    // number of loaded items (25). Second batch (offset 25) appends "Second
    // doc". The list must accumulate, not replace.
    const firstBatch = Array.from({ length: 25 }, (_, i) =>
      makeItem({ id: i + 1, title: i === 0 ? 'First doc' : `Doc ${i + 1}` }),
    )
    listResponse = () => jsonResponse(listBody(firstBatch, 60))
    const w = await mountView()

    expect(w.text()).toContain('First doc')
    expect(w.findAll('[data-testid="doc-card"]')).toHaveLength(25)
    const loadMore = w.find('[data-testid="load-more"]')
    expect(loadMore.exists()).toBe(true)

    listResponse = () =>
      jsonResponse(listBody([makeItem({ id: 2, title: 'Second doc' })], 60))
    await loadMore.trigger('click')
    await flushPromises()

    // Both batches present — the list accumulated.
    expect(w.text()).toContain('First doc')
    expect(w.text()).toContain('Second doc')
    expect(w.findAll('[data-testid="doc-card"]')).toHaveLength(26)

    const last = new URL(documentUrls().at(-1)!, 'http://test')
    expect(last.searchParams.get('offset')).toBe('25')
    expect(last.searchParams.get('limit')).toBe('25')
  })

  it('hides "Load more" and stops fetching once all items are loaded', async () => {
    // total === items.length on the first batch: nothing more to load.
    listResponse = () => jsonResponse(listBody([makeItem({ id: 1, title: 'Only doc' })], 1))
    const w = await mountView()

    expect(w.text()).toContain('Only doc')
    expect(w.find('[data-testid="load-more"]').exists()).toBe(false)
    // Exactly one documents fetch (the initial load) — no extra batch attempted.
    expect(documentUrls()).toHaveLength(1)
  })

  it('deep-links ?page=3 by loading the first three pages worth', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ id: 1 })], 100))
    await router.push('/?page=3')
    await mountView()

    // The first apply fetches with limit 75 (3 * PAGE_SIZE) at offset 0, so a
    // deep-linked page shows everything up to that page.
    const last = new URL(documentUrls().at(-1)!, 'http://test')
    expect(last.searchParams.get('offset')).toBe('0')
    expect(last.searchParams.get('limit')).toBe('75')
  })

  it('resets the list when a filter changes (offset 0, old items gone)', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ id: 1, title: 'Old doc' })], 60))
    const w = await mountView()
    expect(w.text()).toContain('Old doc')

    // Apply a new filter via the bar — accumulation must reset.
    listResponse = () => jsonResponse(listBody([makeItem({ id: 2, title: 'New doc' })], 60))
    const bar = w.findComponent({ name: 'DocumentFilterBar' })
    bar.vm.$emit('apply', { kind: 'invoice' }, {})
    await flushPromises()

    expect(w.text()).toContain('New doc')
    expect(w.text()).not.toContain('Old doc')
    expect(w.findAll('[data-testid="doc-card"]')).toHaveLength(1)
    const last = new URL(documentUrls().at(-1)!, 'http://test')
    expect(last.searchParams.get('offset')).toBe('0')
  })

  it('shows a load error message when the API fails', async () => {
    listResponse = () => jsonResponse({ detail: 'boom' }, 500)
    const w = await mountView()
    expect(w.find('[data-testid="load-error"]').text()).toContain('could not be loaded')
  })

  it('shows the flash message once after a redirect (e.g. delete)', async () => {
    useFlashStore().set('Energierekening mei 2026 has been deleted.')
    const w = await mountView()
    const banner = w.find('[data-testid="flash-banner"]')
    expect(banner.text()).toContain('has been deleted')
    expect(useFlashStore().message).toBeNull() // consumed: a refresh won't re-show it
  })

  it('renders only the toggled-on fields', async () => {
    seedPrefs(['kind'])
    listResponse = () =>
      jsonResponse(
        listBody([makeItem({ sender: { id: 3, name: 'Eneco' }, document_date: '2026-05-15' })]),
      )
    const w = await mountView()
    expect(w.text()).toContain('Invoice')
    expect(w.find('.app-doc-card__sender').exists()).toBe(false)
    expect(w.find('.app-doc-card__date').exists()).toBe(false)
  })

  it('uses object-cover top crop for the full_width tile preview (default)', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    const img = w.find('.app-doc-card__thumbnail img')
    expect(img.classes()).toContain('object-cover')
    expect(img.classes()).toContain('object-top')
    expect(img.classes()).not.toContain('object-contain')
  })

  it('uses object-contain for the whole_page tile preview', async () => {
    useAuthStore().user!.preferences.tile_preview = 'whole_page'
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    const img = w.find('.app-doc-card__thumbnail img')
    expect(img.classes()).toContain('object-contain')
    expect(img.classes()).not.toContain('object-cover')
  })

  it('fades the preview into the body for a full_width thumbnail', async () => {
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    expect(w.find('[data-testid="thumbnail-fade"]').exists()).toBe(true)
  })

  it('omits the fade in whole_page mode (image is letterboxed, not bled to edge)', async () => {
    useAuthStore().user!.preferences.tile_preview = 'whole_page'
    listResponse = () => jsonResponse(listBody([makeItem()]))
    const w = await mountView()
    expect(w.find('[data-testid="thumbnail-fade"]').exists()).toBe(false)
  })

  it('omits the fade when there is no thumbnail to fade', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ has_thumbnail: false })]))
    const w = await mountView()
    expect(w.find('[data-testid="thumbnail-fade"]').exists()).toBe(false)
  })

  it('sends repeated tag params and status from the URL to the API', async () => {
    await router.push('/?tag=energie&tag=wonen&status=indexed')
    await mountView()
    await flushPromises()

    const listCall = fetchMock.mock.calls
      .map((c) => String(c[0]))
      .find((url) => url.startsWith('/api/documents'))
    expect(listCall).toBeDefined()
    const params = new URLSearchParams(listCall!.split('?')[1])
    expect(params.getAll('tag')).toEqual(['energie', 'wonen'])
    expect(params.get('status')).toBe('indexed')
  })

  it('renders the filter bar and applies its emitted query to the URL', async () => {
    const w = await mountView()
    await flushPromises()
    const bar = w.findComponent({ name: 'DocumentFilterBar' })
    expect(bar.exists()).toBe(true)

    bar.vm.$emit('apply', { kind: 'invoice' }, {})
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ kind: 'invoice' })

    bar.vm.$emit('clear')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({})
  })

  it('selecting a facet value on the real filter bar updates the URL query and the request', async () => {
    const w = await mountView()
    await flushPromises() // GET /api/facets

    await w.get('[data-testid="facet-select-category"]').setValue('software')
    await flushPromises()

    expect(router.currentRoute.value.query).toEqual({ facet: ['category:software'] })
    const listCall = documentUrls().at(-1)
    expect(listCall).toBeDefined()
    expect(new URLSearchParams(listCall!.split('?')[1]).getAll('facet')).toEqual([
      'category:software',
    ])

    // Choosing the blank option removes the param entirely rather than
    // leaving `facet=` behind.
    await w.get('[data-testid="facet-select-category"]').setValue('')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({})
    expect(documentUrls().at(-1)).not.toContain('facet=')
  })

  it("a facet selection survives back/forward navigation like the page's other filters", async () => {
    const w = await mountView()
    await flushPromises()

    await w.get('[data-testid="facet-select-category"]').setValue('software')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ facet: ['category:software'] })

    await router.push('/?kind=invoice') // a second, unrelated navigation
    await flushPromises()

    await router.back()
    await flushPromises()
    // A real back-navigation re-parses the stored URL string, so a single
    // repeated-param value comes back as a scalar rather than a one-element
    // array (unlike a direct object `router.push`) — `parseDocumentQuery`
    // already handles both shapes via `asStringArray`.
    expect(router.currentRoute.value.query).toEqual({ facet: 'category:software' })
    expect((w.get('[data-testid="facet-select-category"]').element as HTMLSelectElement).value).toBe(
      'software',
    )
    const listCall = documentUrls().at(-1)
    expect(listCall).toBeDefined()
    expect(new URLSearchParams(listCall!.split('?')[1]).getAll('facet')).toEqual([
      'category:software',
    ])
  })

  it('uses router.replace when the bar requests a replace (debounced typing)', async () => {
    await mountView()
    await flushPromises()
    const bar = wrapper!.findComponent({ name: 'DocumentFilterBar' })
    const replaceSpy = vi.spyOn(router, 'replace')
    const pushSpy = vi.spyOn(router, 'push')

    bar.vm.$emit('apply', { q: 'hello' }, { replace: true })
    await flushPromises()

    expect(replaceSpy).toHaveBeenCalledWith({ query: { q: 'hello' } })
    expect(pushSpy).not.toHaveBeenCalled()
    expect(router.currentRoute.value.query).toEqual({ q: 'hello' })
  })

  it('caps tag chips with a +N overflow', async () => {
    seedPrefs(['tags'])
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({
            tags: [
              { slug: 'a', name: 'A' },
              { slug: 'b', name: 'B' },
              { slug: 'c', name: 'C' },
              { slug: 'd', name: 'D' },
              { slug: 'e', name: 'E' },
              { slug: 'f', name: 'F' },
            ],
          }),
        ]),
      )
    const w = await mountView()
    // 6 tags, MAX 4 shown — the overflow counter must read "+2"
    expect(w.find('[data-testid="doc-tags"]').exists()).toBe(true)
    expect(w.find('[data-testid="doc-tags"]').text()).toContain('+2')
    // Only 4 chips rendered (AppBadge renders a rounded-full span per chip).
    expect(w.findAll('[data-testid="doc-tags"] .rounded-full')).toHaveLength(4)
  })

  it('requests needs_review documents when the review query is set', async () => {
    await router.push('/?review=needs_review')
    await mountView()
    await flushPromises()

    const listCall = fetchMock.mock.calls
      .map((c) => String(c[0]))
      .find((url) => url.startsWith('/api/documents'))
    expect(listCall).toBeDefined()
    const params = new URLSearchParams(listCall!.split('?')[1])
    expect(params.get('review_status')).toBe('needs_review')
  })

  it('renders a "needs review" badge on a card when review_status is needs_review', async () => {
    listResponse = () =>
      jsonResponse(listBody([makeItem({ review_status: 'needs_review' })]))
    const w = await mountView()
    const card = w.find('[data-testid="doc-card"]')
    expect(card.find('[data-testid="review-badge"]').exists()).toBe(true)
    expect(card.find('[data-testid="review-badge"]').text()).toContain('Needs review')
  })

  it('does not render a review badge when review_status is not needs_review', async () => {
    listResponse = () =>
      jsonResponse(listBody([makeItem({ review_status: 'unreviewed' })]))
    const w = await mountView()
    expect(w.find('[data-testid="review-badge"]').exists()).toBe(false)
  })

  it('renders the document summary on a tile when item.summary is set', async () => {
    listResponse = () =>
      jsonResponse(listBody([makeItem({ summary: 'A short overview of the energy bill.' })]))
    const w = await mountView()
    const summary = w.find('[data-testid="doc-summary"]')
    expect(summary.exists()).toBe(true)
    expect(summary.text()).toBe('A short overview of the energy bill.')
  })

  it('hides the summary in favour of the search snippet when both are present', async () => {
    listResponse = () =>
      jsonResponse(
        listBody([
          makeItem({ summary: 'A short overview.', snippet: 'uw <b>rekening</b>', rank: 0.3 }),
        ]),
      )
    await router.push('/?q=rekening')
    const w = await mountView()
    expect(w.find('[data-testid="doc-summary"]').exists()).toBe(false)
    expect(w.find('.app-doc-card__snippet').exists()).toBe(true)
  })

  it('updates a tile status badge live when the jobs store reports an event', async () => {
    listResponse = () => jsonResponse(listBody([makeItem({ id: 12, status: 'ocr' })]))
    const w = await mountView()
    const tile = (): ReturnType<VueWrapper['find']> => w.find('[data-testid="doc-card"]')
    expect(tile().text()).toContain('Processing')

    const fetchesBefore = documentUrls().length
    const store = useJobsStore()
    store.handle({ document_id: 12, event: 'status_changed', status: 'failed', title: null })
    await flushPromises()

    // The badge flips in place — no extra /api/documents fetch (scroll preserved).
    expect(tile().text()).toContain('Failed')
    expect(tile().text()).not.toContain('Processing')
    expect(documentUrls().length).toBe(fetchesBefore)
  })

  describe('layouts', () => {
    const LAYOUT_ROOT: Record<string, string> = {
      tiles: '#dashboard-grid',
      rows: '[data-testid="doc-rows"]',
      table: '[data-testid="doc-table"]',
      list: '[data-testid="doc-list"]',
    }

    function twoDocs(): void {
      listResponse = () =>
        jsonResponse(
          listBody([
            makeItem({ id: 12, title: 'Energierekening mei 2026' }),
            makeItem({
              id: 13,
              title: 'Waterrekening',
              kind: { slug: 'other', name: 'Other' },
              review_status: 'needs_review',
            }),
          ]),
        )
    }

    it('offers Rows, Tiles, Table and List, with Rows chosen on a fresh device', async () => {
      localStorage.removeItem('library:doc-layout-v2')
      // The trial's key holds `tiles` on every browser that opened the
      // dashboard before Rows became the default; it must not win.
      localStorage.setItem('library:doc-layout', 'tiles')
      twoDocs()
      const w = await mountView()
      const select = w.find<HTMLSelectElement>('[data-testid="layout-select"]')
      expect(select.findAll('option').map((o) => o.text())).toEqual(['Rows', 'Tiles', 'Table', 'List'])
      expect(select.element.value).toBe('rows')
      expect(w.find(LAYOUT_ROOT.rows!).exists()).toBe(true)
      expect(w.find(LAYOUT_ROOT.tiles!).exists()).toBe(false)
    })

    for (const layout of ['rows', 'table', 'list'] as const) {
      it(`shows the same documents as ${layout}, each linking to its detail page`, async () => {
        twoDocs()
        const w = await mountView()
        await w.find('[data-testid="layout-select"]').setValue(layout)
        await flushPromises()

        expect(w.find('[data-testid="dashboard-results"]').attributes('data-layout')).toBe(layout)
        expect(w.find(LAYOUT_ROOT[layout]!).exists()).toBe(true)
        expect(w.find(LAYOUT_ROOT.tiles!).exists()).toBe(false)
        const cards = w.findAll('[data-testid="doc-card"]')
        expect(cards.map((c) => c.attributes('id'))).toEqual(['doc-card-12', 'doc-card-13'])
        expect(cards[0]!.find('a').attributes('href')).toBe('/documents/12')
        expect(cards[0]!.text()).toContain('Eneco')
        expect(cards[1]!.find('[data-testid="review-badge"]').exists()).toBe(true)
        // No page preview outside the tiles.
        expect(w.find('.app-doc-card__thumbnail').exists()).toBe(false)
        expect(localStorage.getItem('library:doc-layout-v2')).toBe(layout)
      })
    }

    it('keeps the chosen layout on the next visit', async () => {
      twoDocs()
      localStorage.setItem('library:doc-layout-v2', 'list')
      const w = await mountView()
      expect(w.find(LAYOUT_ROOT.list!).exists()).toBe(true)
      expect(w.find<HTMLSelectElement>('[data-testid="layout-select"]').element.value).toBe('list')
    })

    it('shows Tiles per row only under tiles', async () => {
      twoDocs()
      const w = await mountView()
      expect(w.find('[data-testid="grid-cols-select"]').exists()).toBe(true)
      await w.find('[data-testid="layout-select"]').setValue('rows')
      expect(w.find('[data-testid="grid-cols-select"]').exists()).toBe(false)
    })

    it('gives the table one column per chosen field, in the chosen order', async () => {
      seedPrefs(['amount', 'date', 'sender'])
      twoDocs()
      localStorage.setItem('library:doc-layout-v2', 'table')
      const w = await mountView()
      const headings = w.findAll('[data-testid="doc-table"] th').map((th) => th.text())
      expect(headings).toEqual(['Title', 'Amount', 'Date', 'From'])
      expect(w.findAll('[data-testid="doc-table"] tbody tr')[0]!.findAll('td')).toHaveLength(4)
    })

    it('opens a document from a click anywhere on its table row', async () => {
      twoDocs()
      localStorage.setItem('library:doc-layout-v2', 'table')
      const w = await mountView()
      await w.findAll('[data-testid="doc-table"] tbody tr')[1]!.findAll('td')[1]!.trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.fullPath).toBe('/documents/13')
    })

    it('ignores a modified click on a table row, leaving it to the browser', async () => {
      twoDocs()
      localStorage.setItem('library:doc-layout-v2', 'table')
      const w = await mountView()
      const cell = w.findAll('[data-testid="doc-table"] tbody tr')[1]!.findAll('td')[1]!
      for (const modifier of ['metaKey', 'ctrlKey', 'shiftKey', 'altKey'] as const) {
        await cell.trigger('click', { [modifier]: true })
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe('/')
      }
    })

    /** jsdom has no layout, so drive the results area's ResizeObserver by hand. */
    function stubResizeObserver(): (w: VueWrapper, width: number) => void {
      const observers: { cb: ResizeObserverCallback; targets: Element[] }[] = []
      vi.stubGlobal(
        'ResizeObserver',
        class {
          private entry: { cb: ResizeObserverCallback; targets: Element[] }
          constructor(cb: ResizeObserverCallback) {
            this.entry = { cb, targets: [] }
            observers.push(this.entry)
          }
          observe(el: Element): void {
            this.entry.targets.push(el)
          }
          unobserve(): void {}
          disconnect(): void {
            this.entry.targets = []
          }
        },
      )
      // (afterEach unstubs it.)
      return (w: VueWrapper, width: number): void => {
        const el = w.find('[data-testid="dashboard-results"]').element
        for (const o of observers.filter((o) => o.targets.includes(el)))
          o.cb([{ contentRect: { width } } as ResizeObserverEntry], {} as ResizeObserver)
      }
    }

    it('keeps a narrow area on the list while new results load', async () => {
      const resize = stubResizeObserver()
      twoDocs()
      localStorage.setItem('library:doc-layout-v2', 'table')
      const w = await mountView()
      const shown = (): string | undefined =>
        w.find('[data-testid="dashboard-results"]').attributes('data-layout')
      resize(w, 400)
      await flushPromises()
      expect(shown()).toBe('list')

      // A new filter unmounts the results while it loads; the remounted area
      // has not been measured yet, and must not draw the table meanwhile.
      await router.push('/?tag=energie')
      await flushPromises()
      expect(w.find('[data-testid="dashboard-results"]').exists()).toBe(true)
      expect(shown()).toBe('list')

      resize(w, 1200)
      await flushPromises()
      expect(shown()).toBe('table')
    })

    it('does not flip between table and list inside a scrollbar of the minimum width', async () => {
      // #247: showing the table can add a classic scrollbar (about 17px), which
      // narrows the area, which used to switch back to the list, whose shorter
      // page dropped the scrollbar again.
      const resize = stubResizeObserver()
      seedPrefs(['kind', 'sender', 'tags', 'date', 'language', 'status'])
      twoDocs()
      localStorage.setItem('library:doc-layout-v2', 'table')
      const w = await mountView()
      const shown = (): string | undefined =>
        w.find('[data-testid="dashboard-results"]').attributes('data-layout')
      const min = tableMinWidth(6)
      const at = async (width: number): Promise<string | undefined> => {
        resize(w, width)
        await flushPromises()
        return shown()
      }

      expect(await at(min - 1)).toBe('list')
      // Widening by less than the margin leaves the list in place...
      expect(await at(min + 10)).toBe('list')
      expect(await at(min + TABLE_WIDTH_MARGIN - 1)).toBe('list')
      // ...and past it the table comes back and survives its own scrollbar.
      expect(await at(min + TABLE_WIDTH_MARGIN)).toBe('table')
      expect(await at(min + TABLE_WIDTH_MARGIN - 17)).toBe('table')
      expect(await at(min)).toBe('table')
      expect(await at(min - 1)).toBe('list')
    })

    it('draws the type colour as a band on rows and a dot in the list', async () => {
      twoDocs()
      localStorage.setItem('library:doc-layout-v2', 'rows')
      const w = await mountView()
      const [invoice, other] = w.findAll('[data-testid="doc-card"]')
      expect(invoice!.classes()).toContain('app-doc-row--accented')
      expect(invoice!.attributes('style') ?? '').toContain(`--card-accent: ${DEFAULT_KIND_COLORS.invoice}`)
      expect(other!.classes()).not.toContain('app-doc-row--accented')

      await w.find('[data-testid="layout-select"]').setValue('list')
      const dots = w.findAll('.app-doc-list__dot')
      expect(dots[0]!.classes()).toContain('app-doc-list__dot--accented')
      expect(dots[1]!.classes()).not.toContain('app-doc-list__dot--accented')
    })

    it('shows the search snippet in rows while searching', async () => {
      listResponse = () =>
        jsonResponse(listBody([makeItem({ snippet: 'uw <b>rekening</b>', rank: 0.3 })]))
      localStorage.setItem('library:doc-layout-v2', 'rows')
      await router.push('/?q=rekening')
      const w = await mountView()
      expect(w.find('.app-doc-card__snippet').html()).toContain('<b>rekening</b>')
    })
  })
})
