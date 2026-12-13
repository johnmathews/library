import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import type Sortable from 'sortablejs'
import DocumentDetailView from '../DocumentDetailView.vue'
import type { DocumentDetail, DocumentMarkdownResponse } from '@/api/documents'
import { listNoteVersions, restoreNoteVersion, updateNote } from '@/api/notes'
import { useJobsStore } from '@/stores/jobs'
import { useReviewQueueStore } from '@/stores/reviewQueue'
import {
  useDocumentLayout,
  DEFAULT_CARD_COLUMNS,
  METADATA_CARD_ID,
  COLLAPSED_SECTIONS_STORAGE_KEY,
} from '@/composables/useDocumentLayout'
import { useMetadataEditMode } from '@/composables/useMetadataEditMode'
import { useAuthStore, type HouseholdRole } from '@/stores/auth'

// pdfjs-dist can't run its worker/canvas in jsdom — mock the whole module
// so that DocumentPdfPreview (now imported by DocumentDetailView) can be loaded.
vi.mock('pdfjs-dist', () => ({
  GlobalWorkerOptions: { workerSrc: '' },
  getDocument: vi.fn(() => ({ promise: new Promise(() => {}), destroy: () => Promise.resolve() })),
}))

// sortablejs manipulates real DOM nodes on drag; in unit tests we exercise the
// reactive rendering + wiring (not the drag physics), so stub it out — but
// capture each Sortable.create(el, options) call so a test can invoke the
// component's real onEnd handler with a synthetic drag event (see
// `cardColumnOnEnd` below). `vi.hoisted` is required because `vi.mock` factories
// are hoisted above the top-level imports/consts they close over.
const { capturedSortables } = vi.hoisted(() => ({
  capturedSortables: [] as { el: HTMLElement; options: Sortable.Options }[],
}))
vi.mock('sortablejs', () => ({
  default: {
    create: vi.fn((el: HTMLElement, options: Sortable.Options) => {
      capturedSortables.push({ el, options })
      return { destroy: vi.fn() }
    }),
  },
}))

/** The shared `onEnd` handler wired to both section-card columns (they use one
 * function reference, so either captured column Sortable exposes it). Throws
 * if Arrange was never turned on (no Sortable instances were created). */
function cardColumnOnEnd(): NonNullable<Sortable.Options['onEnd']> {
  const found = capturedSortables.find(
    (s) => s.el.dataset.col === 'left' || s.el.dataset.col === 'right',
  )
  if (!found?.options.onEnd) {
    throw new Error('no section-card Sortable was captured — is Arrange on?')
  }
  return found.options.onEnd
}

// The notes API is exercised only by the note-specific controls; mock it so
// the existing document fetch mock stays focused on the document endpoints.
vi.mock('@/api/notes', () => ({
  updateNote: vi.fn(),
  listNoteVersions: vi.fn(),
  restoreNoteVersion: vi.fn(),
}))

const updateNoteMock = vi.mocked(updateNote)
const listNoteVersionsMock = vi.mocked(listNoteVersions)
const restoreNoteVersionMock = vi.mocked(restoreNoteVersion)

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/** Sign in with `role` in the household this session works in. */
function signInAs(role: HouseholdRole): void {
  useAuthStore().user = {
    id: 1,
    username: 'robin',
    display_name: 'Robin Example',
    is_operator: false,
    is_admin: false,
    active_household: { id: 1, name: 'Home', role },
    preferences: { dashboard_fields: [] },
  }
}

function makeDetail(overrides: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    id: 12,
    title: 'Energierekening mei 2026',
    summary: null,
    kind: { slug: 'invoice', name: 'Invoice' },
    sender: { id: 3, name: 'Eneco' },
    recipient: { id: 5, name: 'John' },
    tags: [{ slug: 'energie', name: 'Energie' }],
    projects: [],
    matters: [],
    topics: [],
    document_date: '2026-05-15',
    language: 'nld',
    status: 'indexed',
    mime_type: 'application/pdf',
    page_count: 2,
    created_at: '2026-06-10T12:00:00Z',
    updated_at: '2026-06-11T09:30:00Z',
    has_searchable_pdf: true,
    has_thumbnail: true,
    snippet: null,
    rank: null,
    deleted_at: null,
    ocr_text: 'Hierbij ontvangt u de rekeningen voor mei.',
    ocr_confidence: 91.4,
    amount_total: '123.45',
    currency: 'EUR',
    due_date: null,
    expiry_date: null,
    source: 'upload',
    original_filename: 'rekening.pdf',
    sha256: 'abc123',
    extraction: null,
    validation: null,
    review_status: 'unreviewed',
    review_findings: [],
    user_edited_fields: [],
    events: [],
    comments: [],
    ...overrides,
  }
}

const KINDS = [
  { slug: 'invoice', name: 'Invoice', document_count: 3 },
  { slug: 'receipt', name: 'Receipt', document_count: 0 },
]
const SENDERS = [{ id: 3, name: 'Eneco', document_count: 3 }]
const RECIPIENTS = [
  { id: 5, name: 'John', document_count: 7 },
  { id: 6, name: 'Wife', document_count: 2 },
]
const PROJECTS = [{ slug: 'house-purchase', name: 'House purchase', document_count: 4 }]

// The controlled facet vocabulary (docs/facets.md): one facet with values, one
// shipped empty (mirrors production's `vehicle`/`property`/`person`) so the
// disabled-select behaviour is exercised through the real mounted view.
const FACETS_VOCAB = [
  {
    key: 'category',
    label: 'Category',
    ordinal: 0,
    values: [{ key: 'utility', label: 'Utility', parent_id: null, aliases: [] }],
  },
  { key: 'vehicle', label: 'Vehicle', ordinal: 1, values: [] },
]

const Stub = { template: '<div />' }

/** Minimal IntersectionObserver stand-in: jsdom has none. Captures the
 * callback and observed element per instance so a test can synthesize an
 * intersection change via `trigger(isIntersecting)`. */
class FakeIntersectionObserver implements IntersectionObserver {
  static instances: FakeIntersectionObserver[] = []
  readonly root: Element | Document | null = null
  readonly rootMargin = ''
  readonly scrollMargin = ''
  readonly thresholds: ReadonlyArray<number> = []
  private callback: IntersectionObserverCallback
  private observed: Element[] = []

  constructor(callback: IntersectionObserverCallback) {
    this.callback = callback
    FakeIntersectionObserver.instances.push(this)
  }

  observe(target: Element): void {
    this.observed.push(target)
  }

  unobserve(target: Element): void {
    this.observed = this.observed.filter((el) => el !== target)
  }

  disconnect(): void {
    this.observed = []
  }

  takeRecords(): IntersectionObserverEntry[] {
    return []
  }

  /** Synthesize the observer reporting a new intersection state for the
   * (single) observed hero element. */
  trigger(isIntersecting: boolean): void {
    const entry = { isIntersecting, target: this.observed[0] } as IntersectionObserverEntry
    this.callback([entry], this)
  }
}

/** The most recently constructed fake observer — the view creates exactly one. */
function lastIntersectionObserver(): FakeIntersectionObserver {
  const instance = FakeIntersectionObserver.instances.at(-1)
  if (!instance) throw new Error('no IntersectionObserver was constructed')
  return instance
}

// jsdom lacks HTMLDialogElement.showModal/close (ConfirmDialog uses <dialog>).
if (typeof HTMLDialogElement.prototype.showModal !== 'function') {
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
  }
}
if (typeof HTMLDialogElement.prototype.close !== 'function') {
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.removeAttribute('open')
    this.dispatchEvent(new Event('close'))
  }
}

describe('DocumentDetailView', () => {
  const fetchMock = vi.fn()
  let router: Router
  let pinia: Pinia
  let wrapper: VueWrapper | undefined
  /** What GET /api/documents/12 currently returns; tests mutate this. */
  let detail: DocumentDetail
  /** What PATCH returns; defaults to echoing `detail`. A test may hold one
   * open by returning a promise. */
  let patchResponse: () => Response | Promise<Response>
  /** What POST /api/kinds returns; defaults to echoing the posted name as a
   * created kind. Tests override it to assert dedupe/near-duplicate handling. */
  let createKindResponse: (init?: RequestInit) => Response
  /** What GET /api/documents/12/markdown returns; tests may override. */
  let markdownResponse: () => Response
  /** Ordered ids the documents-list endpoint returns for prev/next; tests
   * mutate this. Default puts the current doc (12) between 8 and 20. */
  let neighborsList: { id: number }[]
  /** This document's current facet labels; tests mutate this, and the PUT
   * handler below mutates it too so a save round-trips like the real API. */
  let documentLabels: Record<string, string>
  /** What GET /api/documents/12/payment returns; defaults to just this
   * document (no collapse), so PaymentGroup renders nothing in every test
   * that doesn't opt into a payment group. The split handler above mutates
   * this so a split round-trips like the real API. */
  let paymentDocuments: {
    id: number
    title: string | null
    document_date: string | null
    amount_kind: string | null
    reference: string | null
  }[]

  beforeEach(async () => {
    // useDocumentLayout is a module singleton — reset its persisted state and
    // stop arranging so hero/card customisation tests don't leak into others.
    useDocumentLayout().resetLayout()
    // The Arrange singleton (once the one Edit mode) — reset it so a toggle in
    // one test never leaks into the next.
    useMetadataEditMode().setEditMode(false)
    detail = makeDetail()
    patchResponse = () => jsonResponse(detail)
    createKindResponse = (init?: RequestInit) => {
      const name = (JSON.parse(String(init?.body ?? '{}')) as { name?: string }).name ?? ''
      const slug = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
      return jsonResponse({ slug, name: name.trim() }, 201)
    }
    markdownResponse = () =>
      jsonResponse({ page_count: 1, pages: [{ page_number: 1, markdown: '# Invoice\n\nTotal: €123.45' }] } satisfies DocumentMarkdownResponse)
    neighborsList = [{ id: 8 }, { id: 12 }, { id: 20 }]
    documentLabels = {}
    paymentDocuments = [
      { id: 12, title: detail.title, document_date: detail.document_date, amount_kind: 'payment_due', reference: null },
    ]
    capturedSortables.length = 0
    FakeIntersectionObserver.instances = []
    vi.stubGlobal('IntersectionObserver', FakeIntersectionObserver)
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    updateNoteMock.mockReset()
    listNoteVersionsMock.mockReset()
    restoreNoteVersionMock.mockReset()
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/kinds' && method === 'POST') return Promise.resolve(createKindResponse(init))
      if (url === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
      if (url === '/api/senders') return Promise.resolve(jsonResponse(SENDERS))
      if (url === '/api/recipients') return Promise.resolve(jsonResponse(RECIPIENTS))
      if (url === '/api/tags') return Promise.resolve(jsonResponse([]))
      if (url === '/api/projects') return Promise.resolve(jsonResponse(PROJECTS))
      if (url === '/api/documents/12/extract' && method === 'POST') {
        return Promise.resolve(jsonResponse({ queued: true, job_id: 1 }, 202))
      }
      // The detail fetch carries ?include_deleted=true (so trashed docs open
      // read-only), so match on the path, not the exact query string.
      const path = url.split('?')[0]
      // Documents list — used by useDocumentNeighbors to compute prev/next.
      if (path === '/api/documents' && method === 'GET') {
        return Promise.resolve(
          jsonResponse({ items: neighborsList, total: neighborsList.length, limit: 100, offset: 0 }),
        )
      }
      if (url === '/api/documents/12/permanent' && method === 'DELETE') {
        return Promise.resolve(new Response(null, { status: 204 }))
      }
      if (url === '/api/documents/12/restore' && method === 'POST') {
        return Promise.resolve(jsonResponse({ ...detail, deleted_at: null }))
      }
      if (path === '/api/documents/12' && method === 'GET') {
        return Promise.resolve(jsonResponse(detail))
      }
      if (path === '/api/documents/12' && method === 'PATCH') {
        return Promise.resolve(patchResponse())
      }
      if (url === '/api/documents/12/verify' && method === 'POST') {
        return Promise.resolve(jsonResponse({ ...detail, review_status: 'verified' }))
      }
      if (path === '/api/documents/12/markdown' && method === 'GET') {
        return Promise.resolve(markdownResponse())
      }
      if (path === '/api/facets' && method === 'GET') {
        return Promise.resolve(jsonResponse({ facets: FACETS_VOCAB }))
      }
      if (path === '/api/documents/12/labels' && method === 'GET') {
        return Promise.resolve(jsonResponse({ labels: documentLabels }))
      }
      if (path === '/api/documents/12/labels' && method === 'PUT') {
        const putBody = JSON.parse(String(init?.body ?? '{}')) as {
          labels: Record<string, string | null>
        }
        for (const [key, value] of Object.entries(putBody.labels)) {
          if (value === null) delete documentLabels[key]
          else documentLabels[key] = value
        }
        return Promise.resolve(jsonResponse({ labels: documentLabels }))
      }
      if (path === '/api/documents/12/payment' && method === 'GET') {
        // As the real endpoint does: a soft-deleted document has no payment
        // group to return. The view must therefore not ask for one — see the
        // trash describe block below.
        if (detail.deleted_at) return Promise.resolve(jsonResponse({ detail: 'Not found' }, 404))
        return Promise.resolve(jsonResponse({ payment_id: 900, documents: paymentDocuments }))
      }
      if (url === '/api/payments/split' && method === 'POST') {
        const splitBody = JSON.parse(String(init?.body ?? '{}')) as { doc_a: number; doc_b: number }
        paymentDocuments = paymentDocuments.filter((doc) => doc.id === splitBody.doc_a)
        return Promise.resolve(jsonResponse({ payment_id: 900, documents: paymentDocuments }))
      }
      return Promise.resolve(jsonResponse({ detail: `unexpected ${method} ${url}` }, 500))
    })
    pinia = createPinia()
    setActivePinia(pinia)
    // An owner by default, who may do everything on this page (purge
    // included); the roles block below signs in as a viewer and a member.
    signInAs('owner')
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'documents', component: Stub },
        { path: '/documents/:id', name: 'document-detail', component: DocumentDetailView },
        { path: '/documents/:id/delete', name: 'document-delete', component: Stub },
        { path: '/deleted', name: 'documents-deleted', component: Stub },
        { path: '/jobs', name: 'jobs', component: Stub },
        { path: '/ask', name: 'ask', component: Stub },
      ],
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.unstubAllGlobals()
    // Restore any vi.spyOn (e.g. the disconnect spy below) so a later test's
    // fresh spy starts with empty call history instead of accumulating.
    vi.restoreAllMocks()
  })

  async function mountView(
    path = '/documents/12',
    props: Record<string, unknown> = {},
    /** Attach to the document, for tests where focus has to move. */
    attach = false,
  ): Promise<VueWrapper> {
    await router.push(path)
    wrapper = mount(DocumentDetailView, {
      props,
      global: { plugins: [router, pinia] },
      ...(attach ? { attachTo: document.body } : {}),
    })
    await flushPromises()
    return wrapper
  }

  /** Click a field's value to open its editor in place. */
  async function openField(w: VueWrapper, field: string): Promise<void> {
    await w.get(`[data-testid="edit-field-${field}"]`).trigger('click')
    await flushPromises()
  }

  function rowValue(w: VueWrapper, field: string): string {
    return w.find(`[data-testid="row-${field}"] [data-testid="row-value"]`).text()
  }

  function patchCalls(): { url: string; body: Record<string, unknown> }[] {
    return fetchMock.mock.calls
      .filter((call) => (call[1] as RequestInit | undefined)?.method === 'PATCH')
      .map((call) => ({
        url: String(call[0]),
        body: JSON.parse(String((call[1] as RequestInit).body)) as Record<string, unknown>,
      }))
  }

  it('renders rows with values; value-less rows show an em-dash placeholder in read mode', async () => {
    detail = makeDetail({ title: null, summary: null, due_date: null, ocr_confidence: null })
    const w = await mountView()

    // Valued fields render their value.
    expect(rowValue(w, 'kind')).toBe('Invoice')
    expect(rowValue(w, 'sender')).toBe('Eneco')
    expect(rowValue(w, 'document_date')).toBe('15 May 2026')
    expect(rowValue(w, 'language')).toBe('Dutch')
    expect(rowValue(w, 'tags')).toBe('Energie')
    expect(rowValue(w, 'amount')).toBe('123.45 EUR')
    // A value-less field still has its row, with a "Not set" button to fill
    // it in (a viewer sees an em-dash: see the roles block).
    expect(rowValue(w, 'due_date')).toBe('Not set')
    // `title` is the <h1> and has no row anywhere. `summary` is hero-owned:
    // empty, it shows under the title as "Not set" for someone who may write it.
    expect(w.find('[data-testid="row-title"]').exists()).toBe(false)
    expect(
      w.find('[data-testid="hero-summary"] [data-testid="row-summary"] [data-testid="row-value"]').text(),
    ).toBe('Not set')
    // Read-only system rows still render: status, source, and OCR confidence —
    // which for a born-digital doc (null confidence) reads "Not applicable".
    const text = w.text()
    expect(text).toContain('indexed')
    expect(text).toContain('Upload')
    expect(w.find('[data-testid="ocr-confidence"]').text()).toContain('Not applicable')
    expect(w.find('h1').text()).toBe('Untitled document')
  })

  it('renders the system status as plain text, not a coloured pill', async () => {
    detail = makeDetail({ status: 'indexed' })
    const w = await mountView()
    const status = w.find('[data-testid="status-value"]')
    expect(status.exists()).toBe(true)
    expect(status.element.tagName).toBe('DD')
    expect(status.text()).toBe('indexed')
    // Plain text — no pill (rounded-full / inline-flex / coloured background).
    expect(status.classes()).not.toContain('rounded-full')
    expect(status.classes()).not.toContain('inline-flex')
  })

  it('shows the OCR confidence percentage when a value is present', async () => {
    detail = makeDetail({ ocr_confidence: 91.4 })
    const w = await mountView()
    expect(w.find('[data-testid="ocr-confidence"]').text()).toContain('91%')
  })

  it('labels null OCR confidence on a Paperless import as imported, not born-digital', async () => {
    detail = makeDetail({ ocr_confidence: null, source: 'import' })
    const w = await mountView()
    const ocr = w.find('[data-testid="ocr-confidence"]').text()
    expect(ocr).toContain('Imported (Paperless)')
    expect(ocr).toContain('reused from Paperless')
    expect(ocr).not.toContain('born-digital')
  })

  it('labels null OCR confidence on an upload as born-digital', async () => {
    detail = makeDetail({ ocr_confidence: null, source: 'upload' })
    const w = await mountView()
    const ocr = w.find('[data-testid="ocr-confidence"]').text()
    expect(ocr).toContain('Not applicable')
    expect(ocr).toContain('born-digital')
    expect(ocr).not.toContain('Paperless')
  })

  describe('editing in place', () => {
    /** Type into the heading's title field as a browser reports it. */
    async function typeTitle(w: VueWrapper, text: string): Promise<void> {
      const el = w.get('#edit-title').element as HTMLElement
      el.focus()
      el.textContent = text
      await w.get('#edit-title').trigger('input')
    }

    it('clicking the title, typing and pressing Enter saves it once and the heading shows it', async () => {
      const w = await mountView('/documents/12', {}, true)
      patchResponse = () => jsonResponse(makeDetail({ title: 'Nieuwe titel' }))

      // The title is the heading's own field: no mode to enter first.
      const title = w.get('h1#document-title #edit-title')
      expect(title.attributes('role')).toBe('textbox')
      await title.trigger('click')
      await typeTitle(w, 'Nieuwe titel')
      await title.trigger('keydown', { key: 'Enter' })
      await flushPromises()

      const calls = patchCalls()
      expect(calls).toHaveLength(1)
      expect(calls[0]!.url).toBe('/api/documents/12')
      expect(calls[0]!.body).toEqual({ title: 'Nieuwe titel' })
      expect(w.get('h1#document-title').text()).toBe('Nieuwe titel')
      // The new title reaches the rest of the page too (it is the page's doc).
      const ask = new URL(w.get('[data-testid="ask-about-document"]').attributes('href') ?? '', 'http://localhost')
      expect(ask.searchParams.get('q')).toContain('Nieuwe titel')
    })

    it('Escape restores the old title and sends nothing', async () => {
      const w = await mountView('/documents/12', {}, true)
      await typeTitle(w, 'Iets anders')
      await w.get('#edit-title').trigger('keydown', { key: 'Escape' })
      await flushPromises()

      expect(patchCalls()).toHaveLength(0)
      expect(w.get('h1#document-title').text()).toBe('Energierekening mei 2026')
    })

    it('a title saved while the last save is still on its way is saved after it, not dropped', async () => {
      const w = await mountView('/documents/12', {}, true)
      let release: () => void = () => {}
      patchResponse = () =>
        new Promise<Response>((resolve) => {
          release = () => resolve(jsonResponse(makeDetail({ title: 'Eerste' })))
        })
      await typeTitle(w, 'Eerste')
      await w.get('#edit-title').trigger('keydown', { key: 'Enter' })
      await flushPromises()
      // The first save is slow; the title is edited again and left meanwhile.
      await typeTitle(w, 'Tweede')
      await w.get('#edit-title').trigger('blur')
      await flushPromises()
      expect(patchCalls()).toHaveLength(1)

      patchResponse = () => jsonResponse(makeDetail({ title: 'Tweede' }))
      release()
      await flushPromises()

      expect(patchCalls().map((call) => call.body)).toEqual([{ title: 'Eerste' }, { title: 'Tweede' }])
      expect(w.get('h1#document-title').text()).toBe('Tweede')
    })

    it('says under the heading why a title could not be saved', async () => {
      const w = await mountView('/documents/12', {}, true)
      patchResponse = () => jsonResponse({ detail: 'title must be at most 500 characters' }, 422)
      await typeTitle(w, 'Nieuwe titel')
      await w.get('#edit-title').trigger('keydown', { key: 'Enter' })
      await flushPromises()

      expect(w.get('#edit-title-error').text()).toBe(
        "Couldn't save the title: title must be at most 500 characters",
      )
      expect(w.get('#edit-title').attributes('aria-describedby')).toBe('edit-title-error')
      // What was typed stays, so it can be fixed rather than retyped.
      expect(w.get('h1#document-title').text()).toBe('Nieuwe titel')
    })

    it('renders exactly one #edit-title: the heading\'s, never a second copy in a panel', async () => {
      const w = await mountView()
      expect(w.findAll('#edit-title')).toHaveLength(1)
      expect(w.find('[data-testid="row-title"]').exists()).toBe(false)
      await w.get('[data-testid="edit-field-kind"]').trigger('click')
      await flushPromises()
      expect(w.findAll('#edit-title')).toHaveLength(1)
    })

    it('clicking a value opens only that field\'s editor', async () => {
      const w = await mountView('/documents/12', {}, true)
      expect(w.find('[data-testid="metadata-panel"] input').exists()).toBe(false)
      expect(w.find('[data-testid="hero-fields"] select').exists()).toBe(false)

      await w.get('[data-testid="edit-field-kind"]').trigger('click')
      await flushPromises()

      expect(document.activeElement).toBe(w.get('#edit-kind').element)
      expect(w.find('#edit-sender').exists()).toBe(false)
      expect(w.find('#edit-tags').exists()).toBe(false)
      expect(w.find('#edit-amount').exists()).toBe(false)
    })

    it('has no Edit mode button: the page-wide control is Arrange', async () => {
      const w = await mountView()
      expect(w.find('[data-testid="edit-toggle"]').exists()).toBe(false)
      expect(w.text()).not.toContain('Edit mode')
      const arrange = w.get('[data-testid="arrange-toggle"]')
      expect(arrange.text()).toBe('Arrange')
      expect(arrange.attributes('aria-pressed')).toBe('false')
    })

    it('Arrange shows the drag handles, the hero field chooser and Reset layout, and opens no editor', async () => {
      const w = await mountView()
      await w.get('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      expect(w.get('[data-testid="arrange-toggle"]').text()).toBe('Done')
      expect(w.get('[data-testid="arrange-toggle"]').attributes('aria-pressed')).toBe('true')
      expect(w.find('[data-testid="hero-fields-editor"]').exists()).toBe(true)
      expect(w.find('[data-testid="hero-field-toggle-kind"]').exists()).toBe(true)
      expect(w.find('[data-testid="card-drag-handle-metadata"]').exists()).toBe(true)
      expect(w.find('[data-testid="reset-layout"]').exists()).toBe(true)
      // Arranging is not editing: no field editor opens with it. (The facet
      // selects are always live for a writer, so they are not counted.)
      expect(w.find('[data-editing]').exists()).toBe(false)
      expect(w.find('#edit-kind').exists()).toBe(false)
      expect(w.find('#edit-sender').exists()).toBe(false)
      expect(w.find('[data-testid="hero-fields"] input').exists()).toBe(false)
    })

    it('a viewer\'s title is plain text, and the page offers no editor and no Arrange', async () => {
      signInAs('viewer')
      const w = await mountView()
      expect(w.get('h1#document-title').text()).toBe('Energierekening mei 2026')
      expect(w.find('#edit-title').exists()).toBe(false)
      expect(w.find('[role="textbox"]').exists()).toBe(false)
      expect(w.findAll('[data-testid^="edit-field-"]')).toHaveLength(0)
      expect(w.find('[data-testid="arrange-toggle"]').exists()).toBe(false)
    })

    it('drops a title save that lands after the page moved to another document', async () => {
      const detailB = makeDetail({ id: 13, title: 'Doc B' })
      let resolvePatch: (r: Response) => void = () => {}
      const base = fetchMock.getMockImplementation()!
      fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
        const url = String(input).split('?')[0]
        const method = init?.method ?? 'GET'
        if (url === '/api/documents/12' && method === 'PATCH')
          return new Promise<Response>((resolve) => (resolvePatch = resolve))
        if (url === '/api/documents/13' && method === 'GET') return Promise.resolve(jsonResponse(detailB))
        if (url === '/api/documents/13/markdown') return Promise.resolve(markdownResponse())
        if (url === '/api/documents/13/labels') return Promise.resolve(jsonResponse({ labels: {} }))
        if (url === '/api/documents/13/payment') return Promise.resolve(jsonResponse({ payment_id: 1, documents: [] }))
        return base(input, init)
      })
      const w = await mountView('/documents/12', {}, true)
      await typeTitle(w, 'Titel voor 12')
      await w.get('#edit-title').trigger('keydown', { key: 'Enter' })
      await router.push('/documents/13')
      await flushPromises()

      resolvePatch(jsonResponse(makeDetail({ title: 'Titel voor 12' })))
      await flushPromises()

      // Document 13 stays on the page: the late answer for 12 is not applied.
      expect(w.get('h1#document-title').text()).toBe('Doc B')
      expect(w.find('#edit-title-error').exists()).toBe(false)
    })
  })

  it('edits the amount in one field: the number, with the currency as its suffix', async () => {
    // Mockup 261213-review-in-place, option A: no two boxes and no labels over
    // them. The number and the currency sit in one in-place field, named for
    // screen readers by aria-label, with no hint lines.
    const w = await mountView()
    await openField(w, 'amount')

    const field = w.find('[data-testid="row-amount"] .inplace-field')
    expect(field.find('#edit-amount').attributes('aria-label')).toBe('Amount')
    expect(field.find('#edit-currency').attributes('aria-label')).toBe('Currency')
    expect(w.find('label[for="edit-amount"]').exists()).toBe(false)
    expect(w.find('#edit-currency-hint').exists()).toBe(false)
    expect(w.find('#edit-amount-hint').exists()).toBe(false)
  })

  it('does not duplicate the field label in an open editor', async () => {
    const w = await mountView()
    await openField(w, 'kind')
    // The <dt> label stays the one visible label; the menu's search box is
    // named by aria-label.
    expect(w.find('label[for="edit-kind"]').exists()).toBe(false)
    expect(w.find('#edit-kind').attributes('aria-label')).toBe('Search kind')
  })

  it('autosaves a text field on change, PATCHing only that field', async () => {
    const w = await mountView()
    patchResponse = () => jsonResponse(makeDetail({ sender: { id: 9, name: 'Example B.V.' } }))

    await openField(w, 'sender')
    await w.find('#edit-sender').setValue('Example B.V.')
    await w.find('#edit-sender').trigger('change')
    await flushPromises()

    const calls = patchCalls()
    expect(calls).toHaveLength(1)
    expect(calls[0]!.url).toBe('/api/documents/12')
    expect(calls[0]!.body).toEqual({ sender: 'Example B.V.' }) // exactly one field
    expect(w.find('[data-testid="saved-sender"]').exists()).toBe(true)
  })

  it('does not PATCH a field that was focused but left unchanged', async () => {
    const w = await mountView()
    await openField(w, 'sender')
    await w.find('#edit-sender').trigger('change') // no edit
    await flushPromises()
    expect(patchCalls()).toHaveLength(0)
  })

  it('kind editor offers the fetched kinds in a menu, the current one ticked, and autosaves kind_slug', async () => {
    const w = await mountView()
    patchResponse = () =>
      jsonResponse(makeDetail({ kind: { slug: 'receipt', name: 'Receipt' } }))

    await openField(w, 'kind')
    const options = w.findAll('[data-testid="combo-option"]')
    expect(options.map((option) => option.text())).toEqual(['Not set', 'Invoice', 'Receipt'])
    expect(options[1]!.attributes('aria-selected')).toBe('true')

    await options[2]!.trigger('click')
    await flushPromises()

    expect(patchCalls()[0]!.body).toEqual({ kind_slug: 'receipt' })
  })

  it('the kind menu narrows as you type, and Enter picks the first match', async () => {
    const w = await mountView()
    patchResponse = () =>
      jsonResponse(makeDetail({ kind: { slug: 'receipt', name: 'Receipt' } }))

    await openField(w, 'kind')
    await w.find('#edit-kind').setValue('rec')
    expect(w.findAll('[data-testid="combo-option"]').map((option) => option.text())).toEqual([
      'Receipt',
    ])
    await w.find('#edit-kind').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(patchCalls()[0]!.body).toEqual({ kind_slug: 'receipt' })
    expect(w.find('#edit-kind').exists()).toBe(false)
  })

  it('adds a new kind from the menu, POSTs it, then PATCHes the slug', async () => {
    const w = await mountView()
    patchResponse = () => jsonResponse(makeDetail({ kind: { slug: 'quote', name: 'Quote' } }))

    await openField(w, 'kind')
    await w.find('#edit-kind').setValue('Quote')
    const add = w.find('[data-testid="combo-add"]')
    expect(add.text()).toBe('Add "Quote" as a kind')
    await add.trigger('click')
    await flushPromises()

    // The new kind was created on the backend, then the slug was autosaved.
    const postCall = fetchMock.mock.calls.find(
      ([url, init]) => String(url) === '/api/kinds' && (init as RequestInit | undefined)?.method === 'POST',
    )
    expect(postCall).toBeDefined()
    expect(JSON.parse(String((postCall![1] as RequestInit).body))).toEqual({ name: 'Quote' })
    expect(patchCalls()[0]!.body).toEqual({ kind_slug: 'quote' })

    // The editor closes on the saved kind, and the row shows it.
    expect(w.find('#edit-kind').exists()).toBe(false)
    expect(rowValue(w, 'kind')).toBe('Quote')
  })

  it('keeps the kind menu open and shows the conflict on a near-duplicate (409)', async () => {
    const w = await mountView()
    createKindResponse = () =>
      jsonResponse(
        {
          detail: "a similar kind named 'Quote' already exists; select it instead",
          existing_slug: 'quote',
          existing_name: 'Quote',
        },
        409,
      )

    await openField(w, 'kind')
    await w.find('#edit-kind').setValue('Quotes')
    await w.find('[data-testid="combo-add"]').trigger('click')
    await flushPromises()

    // No PATCH ran, the menu stays open, and the conflict message is shown.
    expect(patchCalls()).toHaveLength(0)
    expect(w.find('#edit-kind').exists()).toBe(true)
    expect(w.find('#edit-kind-error').text()).toContain('Quote')
  })

  it('sender editor suggests the senders fed by /api/senders', async () => {
    const w = await mountView()
    await openField(w, 'sender')
    const input = w.find('#edit-sender')
    ;(input.element as HTMLInputElement).value = 'en'
    await input.trigger('input')
    expect(w.findAll('[data-testid="combo-option"]').map((option) => option.text())).toEqual([
      'Eneco',
    ])
  })

  it('shows the recipient value in read mode', async () => {
    detail = makeDetail({ recipient: { id: 5, name: 'John' } })
    const w = await mountView()
    expect(rowValue(w, 'recipient')).toBe('John')
  })

  it('recipient editor offers the fetched recipients and autosaves the chosen name', async () => {
    const w = await mountView()
    patchResponse = () => jsonResponse(makeDetail({ recipient: { id: 6, name: 'Wife' } }))

    await openField(w, 'recipient')
    const options = w.findAll('[data-testid="combo-option"]')
    expect(options.map((option) => option.text())).toEqual(['Not set', 'John', 'Wife'])

    await options[2]!.trigger('click')
    await flushPromises()

    expect(patchCalls()[0]!.body).toEqual({ recipient: 'Wife' })
    // Choosing closes the editor: the row shows the new value, saved.
    expect(w.find('#edit-recipient').exists()).toBe(false)
    expect(rowValue(w, 'recipient')).toBe('Wife')
    expect(w.find('[data-testid="saved-recipient"]').exists()).toBe(true)
  })

  it('adds a new recipient from the menu and PATCHes the typed name', async () => {
    const w = await mountView()
    patchResponse = () => jsonResponse(makeDetail({ recipient: { id: 7, name: 'Landlord' } }))

    await openField(w, 'recipient')
    await w.find('#edit-recipient').setValue('Landlord')
    const add = w.find('[data-testid="combo-add"]')
    expect(add.text()).toBe('Add "Landlord" as a recipient')
    await add.trigger('click')
    await flushPromises()

    expect(patchCalls()[0]!.body).toEqual({ recipient: 'Landlord' })
    // The editor closes on the saved name, and the row shows it.
    expect(w.find('#edit-recipient').exists()).toBe(false)
    expect(rowValue(w, 'recipient')).toBe('Landlord')
  })

  it('tags multiselect adds a tag via Enter and PATCHes a full-replacement slug list', async () => {
    // The doc starts with the `energie` chip; typing a new slug and pressing
    // Enter adds it, PATCHing the whole slug set (the backend upserts unknowns).
    const w = await mountView()
    await openField(w, 'tags')
    expect(w.findAll('[data-testid="edit-tags-chip"]')).toHaveLength(1)
    await w.find('#edit-tags').setValue('wonen')
    await w.find('#edit-tags').trigger('keydown.enter')
    await flushPromises()
    expect(patchCalls()[0]!.body).toEqual({ tags: ['energie', 'wonen'] })
  })

  it('tags multiselect removes a tag and PATCHes the reduced slug list', async () => {
    const w = await mountView()
    await openField(w, 'tags')
    await w.find('[data-testid="edit-tags-remove"]').trigger('click')
    await flushPromises()
    expect(patchCalls()[0]!.body).toEqual({ tags: [] })
  })

  it('projects multiselect adds an existing project from the menu', async () => {
    const w = await mountView()
    await openField(w, 'projects')
    await w.find('#edit-projects').trigger('focus')
    // The existing project (from GET /api/projects) is offered in the menu.
    const option = w.find('[data-testid="edit-projects-option"]')
    expect(option.text()).toBe('House purchase')
    await option.trigger('mousedown')
    await flushPromises()
    expect(patchCalls()[0]!.body).toEqual({ projects: ['House purchase'] })
  })

  it('projects multiselect creates a new project inline via Enter', async () => {
    const w = await mountView()
    await openField(w, 'projects')
    await w.find('#edit-projects').setValue('Taxes')
    await w.find('#edit-projects').trigger('focus')
    // A name that matches no existing option offers a "Create" affordance.
    expect(w.find('[data-testid="edit-projects-create"]').exists()).toBe(true)
    await w.find('#edit-projects').trigger('keydown.enter')
    await flushPromises()
    expect(patchCalls()[0]!.body).toEqual({ projects: ['Taxes'] })
  })

  it('projects multiselect removes a project and PATCHes the reduced list', async () => {
    detail = makeDetail({ projects: [{ slug: 'taxes', name: 'Taxes' }] })
    const w = await mountView()
    await openField(w, 'projects')
    await w.find('[data-testid="edit-projects-remove"]').trigger('click')
    await flushPromises()
    expect(patchCalls()[0]!.body).toEqual({ projects: [] })
  })

  it('treats a project name containing a comma as a single project', async () => {
    // Project names are free text (may contain commas), so the draft must not
    // round-trip through a comma-joined string.
    detail = makeDetail({ projects: [{ slug: 'smith-jones', name: 'Smith, Jones' }] })
    const w = await mountView()
    await openField(w, 'projects')
    // One chip, not two — the comma is part of the name, not a separator.
    expect(w.findAll('[data-testid="edit-projects-chip"]')).toHaveLength(1)
    // Adding another project PATCHes both names intact (the comma name unsplit).
    await w.find('#edit-projects').setValue('Taxes')
    await w.find('#edit-projects').trigger('keydown.enter')
    await flushPromises()
    expect(patchCalls()[0]!.body).toEqual({ projects: ['Smith, Jones', 'Taxes'] })
  })

  it('has no topics editor (topics are read-only)', async () => {
    detail = makeDetail({ topics: ['thermostat installation', 'boiler maintenance'] })
    const w = await mountView()
    expect(w.find('[data-testid="edit-field-topics"]').exists()).toBe(false)
    expect(w.find('#edit-topics').exists()).toBe(false)
  })

  it('read mode renders each topic as a badge, in the panel and only there', async () => {
    detail = makeDetail({ topics: ['thermostat installation', 'boiler maintenance'] })
    const w = await mountView()
    expect(rowValue(w, 'topics')).toContain('thermostat installation')
    // Exactly once: the hero reuses this component, and the Topics block is
    // gated on the panel variant so it cannot render in both.
    expect(w.findAll('[data-testid="row-topics"]')).toHaveLength(1)
    expect(
      w.find('[data-testid="metadata-panel"]').find('[data-testid="row-topics"]').exists(),
    ).toBe(true)
    const badges = w.findAll('[data-testid="topic-badge"]')
    expect(badges).toHaveLength(2)
    expect(badges[0]!.text()).toBe('thermostat installation')
    expect(badges[1]!.text()).toBe('boiler maintenance')
  })

  it('hides the topics row in read mode when there are none', async () => {
    detail = makeDetail({ topics: [] })
    const w = await mountView()
    expect(w.find('[data-testid="row-topics"]').exists()).toBe(false)
  })

  it('read mode renders each project as a badge link to the project-filtered dashboard', async () => {
    detail = makeDetail({
      projects: [
        { slug: 'house-purchase', name: 'House purchase' },
        { slug: 'taxes', name: 'Taxes' },
      ],
    })
    const w = await mountView()
    expect(rowValue(w, 'projects')).toContain('House purchase')
    const badges = w.findAll('[data-testid="project-badge"]')
    expect(badges).toHaveLength(2)
    expect(badges[0]!.attributes('href')).toBe('/?project=house-purchase')
    expect(badges[1]!.attributes('href')).toBe('/?project=taxes')
  })

  it('shows the projects row as Not set when there are none', async () => {
    detail = makeDetail({ projects: [] })
    const w = await mountView()
    expect(w.find('[data-testid="row-projects"]').exists()).toBe(true)
    expect(rowValue(w, 'projects')).toBe('Not set')
  })

  it('shows an inline field error and keeps editing on a 422', async () => {
    const w = await mountView()
    patchResponse = () => jsonResponse({ detail: "unknown kind slug: 'bogus'" }, 422)

    await openField(w, 'kind')
    const receipt = w
      .findAll('[data-testid="combo-option"]')
      .find((option) => option.text() === 'Receipt')
    await receipt!.trigger('click')
    await flushPromises()

    expect(w.find('#edit-kind-error').text()).toBe("Couldn't save the kind: unknown kind slug: 'bogus'")
    expect(w.find('#edit-kind').exists()).toBe(true) // still editing
    expect(w.find('[data-testid="detail-banner"]').exists()).toBe(false)
  })

  it('validates the amount locally and does not PATCH a non-numeric value', async () => {
    const w = await mountView()
    await openField(w, 'amount')
    await w.find('#edit-amount').setValue('not-a-number')
    await flushPromises()
    expect(patchCalls()).toHaveLength(0)
    expect(w.find('#edit-amount-error').text()).toContain('number')
    expect(w.find('#edit-amount').exists()).toBe(true) // still editing
  })

  it('reads a Dutch amount and saves it with the chosen currency', async () => {
    const w = await mountView()
    patchResponse = () => jsonResponse(makeDetail({ amount_total: '1250.00', currency: 'EUR' }))
    await openField(w, 'amount')
    await w.find('#edit-amount').setValue('1.250,00')
    await flushPromises()
    expect(patchCalls()[0]!.body).toEqual({ amount_total: '1250.00', currency: 'EUR' })

    patchResponse = () => jsonResponse(makeDetail({ amount_total: '1250.00', currency: 'USD' }))

    await w.find('#edit-currency').setValue('USD')
    await flushPromises()
    expect(patchCalls()[1]!.body).toEqual({ amount_total: '1250.00', currency: 'USD' })
  })

  it('reads a typed date day before month, says how it read it, and saves on Enter', async () => {
    const w = await mountView()
    patchResponse = () => jsonResponse(makeDetail({ document_date: '2026-05-06' }))
    await openField(w, 'document_date')

    const input = w.find('#edit-document-date')
    ;(input.element as HTMLInputElement).value = '6-5-2026'
    await input.trigger('input')
    expect(w.find('[data-testid="date-reading"]').text()).toBe('Saves as 6 May 2026')
    expect(patchCalls()).toHaveLength(0) // typing saves nothing yet

    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(patchCalls()).toHaveLength(1)
    expect(patchCalls()[0]!.body).toEqual({ document_date: '2026-05-06' })
    expect(w.find('#edit-document-date').exists()).toBe(false)
  })

  it('keeps an unreadable date open with what to write, and saves nothing', async () => {
    const w = await mountView()
    await openField(w, 'document_date')

    const input = w.find('#edit-document-date')
    ;(input.element as HTMLInputElement).value = 'next tuesday'
    await input.trigger('input')
    await input.trigger('keydown', { key: 'Enter' })
    await w.find('[data-testid="row-document_date"]').trigger('focusout', {
      relatedTarget: document.body,
    })
    await flushPromises()

    expect(patchCalls()).toHaveLength(0)
    expect(w.find('#edit-document-date').exists()).toBe(true)
    expect(w.find('[data-testid="date-reading"]').text()).toContain('Write a date')
  })

  it('a day picked on the calendar is saved at once', async () => {
    const w = await mountView()
    patchResponse = () => jsonResponse(makeDetail({ document_date: '2026-05-20' }))
    await openField(w, 'document_date')

    // The calendar opens on the stored date's month.
    expect(w.find('[data-testid="date-calendar-month"]').text()).toBe('May 2026')
    const day20 = w.findAll('[data-testid="date-calendar-day"]').find((day) => day.text() === '20')
    await day20!.trigger('click')
    await flushPromises()

    expect(patchCalls()[0]!.body).toEqual({ document_date: '2026-05-20' })
    expect(w.find('#edit-document-date').exists()).toBe(false)
  })

  it('renders the pdf.js preview component for a PDF document', async () => {
    detail = makeDetail({ mime_type: 'application/pdf', has_thumbnail: true })
    const DocumentPdfPreviewStub = { template: '<div />', props: ['src', 'poster', 'openHref', 'downloadHref', 'initialPage'] }
    await router.push('/documents/12')
    wrapper = mount(DocumentDetailView, {
      global: {
        plugins: [router, pinia],
        stubs: { DocumentPdfPreview: DocumentPdfPreviewStub },
      },
    })
    await flushPromises()
    const preview = wrapper.findComponent(DocumentPdfPreviewStub)
    expect(preview.exists()).toBe(true)
    expect(preview.props('src')).toContain('disposition=inline')
    // The legacy native iframe must be gone.
    expect(wrapper.find('iframe').exists()).toBe(false)
  })

  it('preview header opens the inline PDF in a new tab and downloads the searchable PDF', async () => {
    const w = await mountView()
    const open = w.find('[data-testid="preview-open"]')
    expect(open.attributes('href')).toBe('/api/documents/12/searchable.pdf?disposition=inline')
    expect(open.attributes('target')).toBe('_blank')
    // Download is an attachment (no disposition param), preferring the searchable PDF.
    expect(w.find('[data-testid="preview-download"]').attributes('href')).toBe(
      '/api/documents/12/searchable.pdf',
    )
  })

  it('preview header download falls back to the original when there is no searchable PDF', async () => {
    detail = makeDetail({ has_searchable_pdf: false })
    const w = await mountView()
    expect(w.find('[data-testid="preview-download"]').attributes('href')).toBe(
      '/api/documents/12/original',
    )
  })

  it('hero header shows the key stats and the title falls back to a placeholder', async () => {
    detail = makeDetail({ title: null, amount_total: null, currency: null })
    signInAs('viewer')
    const w = await mountView()
    expect(w.find('h1').text()).toBe('Untitled document')
    const stats = w.find('[data-testid="hero-fields"]').text()
    expect(stats).toContain('Invoice') // kind
    expect(stats).toContain('Eneco') // sender
    expect(stats).toContain('15 May 2026') // document date
    // When it was added and last edited are the stamp line's (D4), not stats.
    expect(stats).not.toContain('Date added to library')
    expect(stats).not.toContain('Last edited')
    expect(w.get('[data-testid="document-stamp"]').text()).toContain('Added 10 Jun 2026')
    // For a viewer a null amount is dropped from the hero entirely — no
    // em-dash placeholder. (Someone who may write sees it as "Not set": see
    // the reachability test below.)
    expect(stats).not.toContain('Amount')
    expect(stats).not.toContain('—')
  })

  it('keeps an empty hero-owned field reachable: a Not set button that opens its editor', async () => {
    // THE reachability contract, and the one thing a naive de-duplication gets
    // wrong. The panel omits whatever the hero owns, so if the hero also
    // dropped an EMPTY field, a document with no amount would offer nowhere at
    // all to enter one. Edit mode used to reveal it; with no mode, the hero
    // shows it to a writer as a "Not set" button instead.
    detail = makeDetail({
      title: 'Brief van de gemeente',
      kind: { slug: 'letter', name: 'Letter' },
      sender: null,
      amount_total: null,
      currency: null,
      tags: [],
    })
    const w = await mountView('/documents/12', {}, true)

    // Both are hero-owned, so neither appears in the panel.
    const panel = w.find('[data-testid="metadata-panel"]')
    expect(panel.find('[data-testid="row-sender"]').exists()).toBe(false)
    expect(panel.find('[data-testid="row-amount"]').exists()).toBe(false)

    // The hero shows them, empty, as buttons…
    const hero = w.find('[data-testid="hero-fields"]')
    expect(hero.get('[data-testid="edit-field-sender"]').text()).toBe('Not set')
    expect(hero.get('[data-testid="edit-field-amount"]').text()).toBe('Not set')

    // …that open the field's editor, focused.
    await openField(w, 'amount')
    expect(document.activeElement).toBe(w.get('#edit-amount').element)
  })

  it('gives the panel a title and one collapsible section per group', async () => {
    const w = await mountView()
    const panel = w.find('[data-testid="metadata-panel"]')
    // The panel names itself, so the first subsection heading no longer reads
    // as the whole panel's title — which is what "Content" looked like.
    expect(panel.text()).toContain('Metadata')

    // Sender/recipient and dates are separate sections now: one heading used
    // to cover two unrelated kinds of fact and buried the dates.
    //
    // `parties` is absent HERE and that is correct, not a gap: it holds only
    // sender + recipient, both of which the hero owns by default, so the group
    // is empty and gets dropped rather than left as a heading over nothing.
    // The next assertion brings it back by hiding sender from the hero.
    for (const key of ['classification', 'dates', 'facets', 'system']) {
      expect(panel.find(`[data-testid="metadata-section-${key}"]`).exists()).toBe(true)
      expect(panel.find(`[data-testid="section-toggle-${key}"]`).exists()).toBe(true)
    }
    expect(panel.find('[data-testid="metadata-section-content"]').exists()).toBe(false)

    // Every section carries the SAME spacing rule, so the panel has one
    // vertical rhythm. Before this each section was a bare `min-w-0` div with
    // no gap and no rule, so a heading butted straight onto the previous
    // group's last field and the structure was invisible.
    //
    // This asserts the shared class is applied, not how it LOOKS — jsdom
    // computes no layout. The visual result is only established in a browser.
    const sections = panel.findAll('[data-testid^="metadata-section-"]')
    expect(sections.length).toBeGreaterThan(2)
    for (const s of sections) {
      expect(s.classes()).toContain('border-t')
      expect(s.classes()).toContain('pt-5')
      expect(s.classes()).toContain('mt-5')
      // …and the leading section drops both, so it sits flush under the title.
      expect(s.classes()).toContain('first:border-t-0')
    }
  })

  it('shows the Sender & recipient section once the hero gives those fields up', async () => {
    useDocumentLayout().setHeroFieldVisible('sender', false)
    useDocumentLayout().setHeroFieldVisible('recipient', false)
    const w = await mountView()
    const panel = w.find('[data-testid="metadata-panel"]')
    expect(panel.find('[data-testid="metadata-section-parties"]').exists()).toBe(true)
    expect(panel.find('[data-testid="section-toggle-parties"]').exists()).toBe(true)
    expect(panel.find('[data-testid="row-sender"]').exists()).toBe(true)
    expect(panel.find('[data-testid="row-recipient"]').exists()).toBe(true)
    // Dates stayed its own section rather than being absorbed back.
    expect(panel.find('[data-testid="metadata-section-dates"]').exists()).toBe(true)
  })

  it('collapses a subsection on click, hides its fields, and persists the choice', async () => {
    const w = await mountView()
    const toggle = () => w.find('[data-testid="section-toggle-dates"]')
    const body = () =>
      w.find('[data-testid="metadata-section-dates"] [data-testid="row-due_date"]')

    // Expanded by default, and the button says so.
    expect(toggle().attributes('aria-expanded')).toBe('true')
    expect(body().exists()).toBe(true)

    await toggle().trigger('click')
    await flushPromises()

    // The observable outcome is the fields going away, not just a flag moving.
    // Asserted with `exists()` rather than `isVisible()`: the body is removed
    // with `v-if`, and `isVisible()` against a `v-show` ancestor is unreliable
    // in jsdom — it reported the row visible here while `aria-expanded` had
    // already flipped to false.
    expect(toggle().attributes('aria-expanded')).toBe('false')
    expect(body().exists()).toBe(false)
    // The heading itself stays, or you could not unfold it again.
    expect(toggle().exists()).toBe(true)

    // Persisted per-machine, like every other layout preference here.
    expect(useDocumentLayout().collapsedSections.value).toContain('dates')
    expect(localStorage.getItem(COLLAPSED_SECTIONS_STORAGE_KEY)).toContain('dates')

    await toggle().trigger('click')
    await flushPromises()
    expect(body().exists()).toBe(true)
    expect(useDocumentLayout().collapsedSections.value).not.toContain('dates')
  })

  it('collapsing one section leaves the others alone', async () => {
    const w = await mountView()
    await w.find('[data-testid="section-toggle-facets"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="section-toggle-facets"]').attributes('aria-expanded')).toBe(
      'false',
    )
    expect(w.find('[data-testid="section-toggle-system"]').attributes('aria-expanded')).toBe('true')
    expect(
      w.find('[data-testid="metadata-section-system"]').text(),
    ).toContain('Status')
  })

  it('reset layout expands every collapsed section again', async () => {
    const w = await mountView()
    await w.find('[data-testid="section-toggle-facets"]').trigger('click')
    await flushPromises()
    expect(useDocumentLayout().collapsedSections.value).toEqual(['facets'])

    useDocumentLayout().resetLayout()
    await flushPromises()
    expect(useDocumentLayout().collapsedSections.value).toEqual([])
  })

  it('renders the amount at the same size as every other field', async () => {
    // It was `text-2xl font-semibold` — right when Financial was its own card
    // showing one big number, jarring in the hero's stat grid beside Kind and
    // Sender. The Financial group is gone, so that branch only ever fired here.
    // In the property list (option E) every value is `type-body`, 14px.
    const w = await mountView()
    const amount = w.find('[data-testid="row-amount"] [data-testid="row-value"]')
    expect(amount.exists()).toBe(true)
    expect(amount.classes()).toContain('text-sm')
    expect(amount.classes()).not.toContain('text-2xl')

    const kind = w.find('[data-testid="row-kind"] [data-testid="row-value"]')
    expect(amount.classes().filter((c) => c.startsWith('text-'))).toEqual(
      kind.classes().filter((c) => c.startsWith('text-')),
    )
  })

  it('renders no field in both the hero and the panel, for any picker state', async () => {
    // The invariant the whole change exists to establish. Before this, 8 of the
    // 10 picker keys also rendered in a metadata card, because two unrelated
    // field lists had nothing relating them.
    const fieldsIn = (w: VueWrapper, testid: string) =>
      new Set(
        w
          .find(`[data-testid="${testid}"]`)
          .findAll('[data-testid^="row-"]')
          .map((el) => el.attributes('data-testid') ?? '')
          .filter((id) => id !== 'row-value'),
      )

    // State 1: the shipped defaults, with a field open in the hero.
    let w = await mountView()
    await openField(w, 'kind')
    let overlap = [...fieldsIn(w, 'hero-fields')].filter((f) =>
      fieldsIn(w, 'metadata-panel').has(f),
    )
    expect(overlap).toEqual([])
    // …and the hero is actually showing something, so this is not vacuous.
    expect(fieldsIn(w, 'hero-fields').size).toBeGreaterThan(3)

    // State 2: a field toggled OFF must move to the panel, not disappear.
    // Unmount first: a second live view would leave an extra SortableJS
    // instance registered on the shared mock, and the drag tests read the most
    // recent one — a stale instance there fails them for a reason that has
    // nothing to do with dragging.
    w.unmount()
    useDocumentLayout().setHeroFieldVisible('kind', false)
    w = await mountView()
    await openField(w, 'kind')
    expect(fieldsIn(w, 'hero-fields').has('row-kind')).toBe(false)
    expect(fieldsIn(w, 'metadata-panel').has('row-kind')).toBe(true)
    overlap = [...fieldsIn(w, 'hero-fields')].filter((f) => fieldsIn(w, 'metadata-panel').has(f))
    expect(overlap).toEqual([])
  })

  it('renders ONE metadata panel holding every group, including facets and system', async () => {
    detail = makeDetail({ topics: ['energy', 'utilities'] })
    const w = await mountView()

    // One card, one drag handle, one place a field lives. The four tiles this
    // replaced (2026-07-09 to 2026-09-06) put the same fields on screen twice.
    expect(w.findAll('[data-testid="metadata-panel"]')).toHaveLength(1)
    expect(w.findAll('[data-testid="section-card-metadata"]')).toHaveLength(1)
    for (const retired of [
      'section-card-metadata-content',
      'section-card-metadata-parties',
      'section-card-metadata-financial',
      'section-card-metadata-system',
      'section-card-facets',
    ]) {
      expect(w.find(`[data-testid="${retired}"]`).exists()).toBe(false)
    }

    // Every group is a titled section INSIDE that one card.
    const panel = w.find('[data-testid="metadata-panel"]')
    for (const group of ['classification', 'dates', 'facets', 'system']) {
      expect(panel.find(`[data-testid="metadata-section-${group}"]`).exists()).toBe(true)
    }
    // `financial` held one field, `amount`, which the hero now owns — so the
    // group is empty and dropped rather than left as a heading over nothing.
    // `parties` is dropped for the same reason (sender + recipient are both
    // hero-owned by default).
    expect(panel.find('[data-testid="metadata-section-financial"]').exists()).toBe(false)
    expect(panel.find('[data-testid="metadata-section-parties"]').exists()).toBe(false)

    // Topics live in Content. `kind` does NOT: it is visible in the hero by
    // default, and the panel omits whatever the hero owns — that subtraction is
    // the de-duplication rule, asserted directly in its own test below.
    const content = w.find('[data-testid="metadata-section-classification"]')
    expect(content.find('[data-testid="row-topics"]').exists()).toBe(true)
    expect(content.text()).toContain('energy')
    expect(content.find('[data-testid="row-kind"]').exists()).toBe(false)
    expect(content.find('[data-testid="row-tags"]').exists()).toBe(true)

    // The facet editor is embedded flat — one instance, no card-in-card.
    expect(w.findAll('[data-testid="facet-editor"]')).toHaveLength(1)
    expect(w.find('[data-testid="facet-editor"]').classes()).not.toContain('card')
  })

  it('renders tags in the metadata panel, not the hero', async () => {
    detail = makeDetail({
      tags: [
        { slug: 'energie', name: 'Energie' },
        { slug: 'wonen', name: 'Wonen' },
      ],
    })
    const w = await mountView()
    // Tags are metadata, so they live in the panel with the rest of it. The
    // hero used to carry a duplicate pill row below its stats.
    expect(w.find('[data-testid="hero-tags"]').exists()).toBe(false)
    const tagRow = w.find('[data-testid="metadata-panel"]').find('[data-testid="row-tags"]')
    expect(tagRow.exists()).toBe(true)
    expect(tagRow.text()).toContain('Energie')
    expect(tagRow.text()).toContain('Wonen')
  })

  it('passes the thumbnail as poster to DocumentPdfPreview when has_thumbnail is true', async () => {
    detail = makeDetail({ has_thumbnail: true })
    const DocumentPdfPreviewStub = { template: '<div />', props: ['src', 'poster', 'openHref', 'downloadHref', 'initialPage'] }
    await router.push('/documents/12')
    wrapper = mount(DocumentDetailView, {
      global: {
        plugins: [router, pinia],
        stubs: { DocumentPdfPreview: DocumentPdfPreviewStub },
      },
    })
    await flushPromises()
    const preview = wrapper.findComponent(DocumentPdfPreviewStub)
    expect(preview.exists()).toBe(true)
    expect(preview.props('poster')).toBe('/api/documents/12/thumbnail')
    expect(wrapper.find('[data-testid="preview-pdf-image-link"]').exists()).toBe(false)
    expect(wrapper.find('iframe').exists()).toBe(false)
  })

  it('passes undefined poster to DocumentPdfPreview when has_thumbnail is false', async () => {
    detail = makeDetail({ has_thumbnail: false, has_searchable_pdf: false })
    const DocumentPdfPreviewStub = { template: '<div />', props: ['src', 'poster', 'openHref', 'downloadHref', 'initialPage'] }
    await router.push('/documents/12')
    wrapper = mount(DocumentDetailView, {
      global: {
        plugins: [router, pinia],
        stubs: { DocumentPdfPreview: DocumentPdfPreviewStub },
      },
    })
    await flushPromises()
    const preview = wrapper.findComponent(DocumentPdfPreviewStub)
    expect(preview.exists()).toBe(true)
    expect(preview.props('poster')).toBeUndefined()
    expect(wrapper.find('[data-testid="preview-pdf-locked"]').exists()).toBe(false)
    expect(wrapper.find('iframe').exists()).toBe(false)
  })

  it('falls back to the original PDF (no searchable PDF) and then to a no-preview panel', async () => {
    const DocumentPdfPreviewStub = { template: '<div />', props: ['src', 'poster', 'openHref', 'downloadHref', 'initialPage'] }

    detail = makeDetail({ has_searchable_pdf: false })
    await router.push('/documents/12')
    wrapper = mount(DocumentDetailView, {
      global: {
        plugins: [router, pinia],
        stubs: { DocumentPdfPreview: DocumentPdfPreviewStub },
      },
    })
    await flushPromises()
    const preview = wrapper.findComponent(DocumentPdfPreviewStub)
    expect(preview.exists()).toBe(true)
    expect(preview.props('src')).toBe('/api/documents/12/original?disposition=inline')
    wrapper.unmount()

    // Empty markdown too: with no readable text and no preview, the no-preview
    // panel is the only fallback left.
    markdownResponse = () => jsonResponse({ page_count: 0, pages: [] } satisfies DocumentMarkdownResponse)
    detail = makeDetail({ mime_type: 'text/plain', has_searchable_pdf: false })
    wrapper = mount(DocumentDetailView, {
      global: { plugins: [router, pinia] },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="preview-fallback"]').exists()).toBe(true)
    // The fallback's download link keeps the attachment default.
    expect(wrapper.find('[data-testid="preview-fallback"] a').attributes('href')).toBe(
      '/api/documents/12/original',
    )
    wrapper.unmount()

    detail = makeDetail({ mime_type: 'image/jpeg', has_searchable_pdf: false })
    wrapper = mount(DocumentDetailView, {
      global: { plugins: [router, pinia] },
    })
    await flushPromises()
    // Inline: Firefox refuses to render <img> sources served as attachment.
    expect(wrapper.find('[data-testid="preview-image"]').attributes('src')).toBe(
      '/api/documents/12/original?disposition=inline',
    )
  })

  it('re-run extraction polls until the provenance changes, then stops', async () => {
    detail = makeDetail({ extraction: null, events: [] })
    const w = await mountView('/documents/12', { pollIntervalMs: 0, extractTimeoutMs: 5000 })

    await w.find('[data-testid="rerun-extraction"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="detail-banner"]').text()).toContain('Extraction queued')

    // The worker "finishes": the next GET carries new provenance.
    detail = makeDetail({
      extraction: { model: 'claude-haiku-4-5', prompt_version: 2 },
      events: [{ event: 'extraction_completed', detail: {}, created_at: '2026-06-10T13:00:00Z' }],
    })

    await vi.waitFor(() => {
      expect(w.find('[data-testid="detail-banner"]').text()).toContain('Extraction finished')
    })
    const callsAfterSuccess = fetchMock.mock.calls.length
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(fetchMock.mock.calls.length).toBe(callsAfterSuccess) // polling stopped
    expect(w.find('[data-testid="extraction-details"]').text()).toContain('claude-haiku-4-5')
  })

  it('does not refetch the document from a comment change while a re-extraction poll is in flight', async () => {
    // A comment mutation while re-extraction is polling would race the poll's
    // own getDocument call and could overwrite fresh data with stale — the
    // comments card's `changed` handler (reloadDocument) must defer to the
    // in-flight poll, exactly like the SSE watcher does.
    const originalImpl = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/documents/12/comments' && method === 'POST') {
        return Promise.resolve(
          jsonResponse({ id: 99, body: 'hi', created_at: '2026-06-10T13:00:00Z' }, 201),
        )
      }
      return originalImpl(input, init)
    })

    // A very long poll interval keeps `extracting` true for the rest of the
    // test without needing fake timers.
    const w = await mountView('/documents/12', { pollIntervalMs: 100_000, extractTimeoutMs: 500_000 })

    await w.find('[data-testid="rerun-extraction"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="detail-banner"]').text()).toContain('Extraction queued')

    const getDocumentCalls = () =>
      fetchMock.mock.calls.filter(
        (call) => String(call[0]) === '/api/documents/12' && (call[1] as RequestInit | undefined)?.method === undefined,
      ).length
    const callsBefore = getDocumentCalls()

    await w.find('[data-testid="comment-add-body"]').setValue('hi')
    await w.find('[data-testid="comment-add-submit"]').trigger('click')
    await flushPromises()

    // The comment mutation happened...
    expect(
      fetchMock.mock.calls.some(
        (call) => String(call[0]) === '/api/documents/12/comments' && (call[1] as RequestInit)?.method === 'POST',
      ),
    ).toBe(true)
    // ...but the guarded reloadDocument did not issue another GET while extracting.
    expect(getDocumentCalls()).toBe(callsBefore)
  })

  it('shows downloads and the delete link routing to the confirmation page', async () => {
    const w = await mountView()
    // Download links keep the attachment default — no disposition param.
    expect(w.find('[data-testid="download-original"]').attributes('href')).toBe(
      '/api/documents/12/original',
    )
    expect(w.find('[data-testid="download-searchable"]').attributes('href')).toBe(
      '/api/documents/12/searchable.pdf',
    )
    expect(w.find('[data-testid="delete-link"]').attributes('href')).toBe('/documents/12/delete')
  })

  it('shows the not-found state for a 404', async () => {
    fetchMock.mockImplementation(() =>
      Promise.resolve(jsonResponse({ detail: 'document not found' }, 404)),
    )
    const w = await mountView('/documents/999')
    expect(w.text()).toContain('Document not found')
  })

  it('shows a warning badge for a flagged field', async () => {
    detail = makeDetail({
      validation: {
        findings: [
          {
            rule: 'amount_grounding',
            field: 'amount_total',
            severity: 'warn',
            message: 'Amount could not be verified against source text',
          },
        ],
      },
    })
    const w = await mountView()
    // The amount row should contain a warning badge with the finding message as title
    const amountRow = w.find('[data-testid="row-amount"]')
    expect(amountRow.exists()).toBe(true)
    const badge = amountRow.find('[data-testid="validation-badge"]')
    expect(badge.exists()).toBe(true)
    expect(badge.attributes('title')).toContain('Amount could not be verified')
  })

  it('renders document-level findings (field: null) in the validation-findings banner', async () => {
    detail = makeDetail({
      review_status: 'needs_review',
      validation: {
        findings: [
          {
            rule: 'empty_extraction',
            field: null,
            severity: 'warn',
            message: 'extraction produced no useful metadata',
          },
        ],
      },
    })
    const w = await mountView()
    // Document-level findings must appear in the distinct validation-findings section.
    const banner = w.find('[data-testid="validation-findings"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('extraction produced no useful metadata')
    // Field-level badge section must NOT be triggered for this finding.
    expect(w.findAll('[data-testid="validation-badge"]')).toHaveLength(0)
    // The action-notice banner (detail-banner) must not be affected.
    expect(w.find('[data-testid="detail-banner"]').exists()).toBe(false)
  })

  it('surfaces a field-mapped finding (implausible date) in the top panel too', async () => {
    detail = makeDetail({
      review_status: 'needs_review',
      validation: {
        findings: [
          {
            rule: 'date_plausibility',
            field: 'document_date',
            severity: 'warn',
            message: 'document_date is in the future',
          },
        ],
      },
    })
    const w = await mountView()
    const banner = w.find('[data-testid="validation-findings"]')
    expect(banner.exists()).toBe(true)
    // Plain-language title + the underlying reason, both in the top panel — no
    // longer hidden behind only a per-field ⚠ badge.
    expect(banner.text()).toContain('Unlikely date')
    expect(banner.text()).toContain('document_date is in the future')
    // The affected attribute is named explicitly with a friendly label chip, so
    // the reader knows *which* field to check — not just the raw storage name.
    const fieldChip = banner.find('[data-testid="reason-field"]')
    expect(fieldChip.exists()).toBe(true)
    expect(fieldChip.text()).toBe('Date on document')
    // The per-field badge still appears beside the date row (secondary signal).
    expect(w.findAll('[data-testid="validation-badge"]').length).toBeGreaterThan(0)
  })

  it('hides the why-panel once the document is no longer needs_review', async () => {
    detail = makeDetail({
      review_status: 'verified',
      validation: {
        findings: [
          { rule: 'date_plausibility', field: 'document_date', severity: 'warn', message: 'x' },
        ],
      },
    })
    const w = await mountView()
    expect(w.find('[data-testid="validation-findings"]').exists()).toBe(false)
  })

  // --- Review queue (queue mode) ---------------------------------------------

  function seedQueue(ids: number[], index = 0): ReturnType<typeof useReviewQueueStore> {
    const q = useReviewQueueStore()
    q.ids = ids
    q.index = index
    return q
  }

  it('shows the queue bar with position and controls in queue mode', async () => {
    seedQueue([12, 13])
    detail = makeDetail({ review_status: 'needs_review' })
    const w = await mountView('/documents/12?queue=1')

    expect(w.find('[data-testid="review-queue-bar"]').exists()).toBe(true)
    expect(w.find('[data-testid="review-queue-position"]').text()).toContain('1 of 2')
    // First document: Prev disabled; Verify & Next available (not yet verified).
    expect(w.find('[data-testid="queue-prev"]').attributes('aria-disabled')).toBe('true')
    expect(w.find('[data-testid="queue-verify-next"]').exists()).toBe(true)
    expect(w.find('[data-testid="queue-next"]').exists()).toBe(true)
  })

  it('is not in queue mode without ?queue=1', async () => {
    seedQueue([12, 13])
    detail = makeDetail({ review_status: 'needs_review' })
    const w = await mountView('/documents/12')
    expect(w.find('[data-testid="review-queue-bar"]').exists()).toBe(false)
  })

  it('Next advances the cursor and navigates to the next queued document', async () => {
    const q = seedQueue([12, 13])
    detail = makeDetail({ review_status: 'needs_review' }) // still flagged -> keep in queue
    const w = await mountView('/documents/12?queue=1')
    const push = vi.spyOn(router, 'push').mockResolvedValue()

    await w.find('[data-testid="queue-next"]').trigger('click')

    expect(q.index).toBe(1) // stepped, not dropped (still needs_review)
    expect(q.total).toBe(2)
    expect(push).toHaveBeenCalledWith({
      name: 'document-detail',
      params: { id: 13 },
      query: { queue: '1' },
    })
  })

  it('Verify & next marks verified, drops the doc from the queue, and advances', async () => {
    const q = seedQueue([12, 13])
    detail = makeDetail({ review_status: 'needs_review' })
    const w = await mountView('/documents/12?queue=1')
    const push = vi.spyOn(router, 'push').mockResolvedValue()

    await w.find('[data-testid="queue-verify-next"]').trigger('click')
    await flushPromises()

    expect(q.total).toBe(1) // #12 verified -> removed
    expect(q.ids).toEqual([13])
    expect(push).toHaveBeenCalledWith({
      name: 'document-detail',
      params: { id: 13 },
      query: { queue: '1' },
    })
  })

  it('Exit clears the queue and returns to the dashboard', async () => {
    const q = seedQueue([12, 13])
    detail = makeDetail({ review_status: 'needs_review' })
    const w = await mountView('/documents/12?queue=1')
    const push = vi.spyOn(router, 'push').mockResolvedValue()

    await w.find('[data-testid="queue-exit"]').trigger('click')

    expect(q.isActive).toBe(false)
    expect(push).toHaveBeenCalledWith('/')
  })

  it('finishing the last queued document exits to the dashboard', async () => {
    const q = seedQueue([12]) // only one left
    detail = makeDetail({ review_status: 'verified' }) // already resolved -> Next drops it
    const w = await mountView('/documents/12?queue=1')
    const push = vi.spyOn(router, 'push').mockResolvedValue()

    await w.find('[data-testid="queue-next"]').trigger('click')

    expect(q.isActive).toBe(false)
    expect(push).toHaveBeenCalledWith('/')
  })

  describe('previous/next document links', () => {
    it('renders prev and next links targeting the neighbouring documents', async () => {
      neighborsList = [{ id: 8 }, { id: 12 }, { id: 20 }]
      const w = await mountView('/documents/12')
      await flushPromises()
      const bar = w.find('[data-testid="doc-neighbors"]')
      expect(bar.exists()).toBe(true)
      const prev = w.get('[data-testid="doc-prev"]')
      const next = w.get('[data-testid="doc-next"]')
      // Icon buttons since 2026-12-11: the name is the aria-label.
      expect(prev.attributes('aria-label')).toBe('Previous document')
      expect(next.attributes('aria-label')).toBe('Next document')
      // router-link resolves the target route to /documents/<id>.
      expect(prev.attributes('href')).toBe('/documents/8')
      expect(next.attributes('href')).toBe('/documents/20')
    })

    // --- Following the active filter (#140) ---------------------------------

    it('shows the position within a filtered set, so scoped navigation is visible', async () => {
      // Without this the two modes are indistinguishable and the failure is a
      // silent one — which is the specific thing #140 asks to avoid.
      neighborsList = [{ id: 8 }, { id: 12 }, { id: 20 }]
      const w = await mountView('/documents/12?q=rekening')
      await flushPromises()
      expect(w.get('[data-testid="doc-neighbors-scope"]').text()).toBe('2 of 3')
    })

    it('says nothing about scope when no filter is active', async () => {
      // "2 of 263" for the whole archive is noise, not orientation.
      neighborsList = [{ id: 8 }, { id: 12 }, { id: 20 }]
      const w = await mountView('/documents/12')
      await flushPromises()
      expect(w.find('[data-testid="doc-neighbors-scope"]').exists()).toBe(false)
    })

    it('carries the filter onto both neighbour links, so stepping keeps following it', async () => {
      // The set has to survive each hop; dropping the query on the first step
      // would silently revert to whole-archive navigation mid-walk.
      neighborsList = [{ id: 8 }, { id: 12 }, { id: 20 }]
      const w = await mountView('/documents/12?q=rekening')
      await flushPromises()
      expect(w.get('[data-testid="doc-prev"]').attributes('href')).toContain('q=rekening')
      expect(w.get('[data-testid="doc-next"]').attributes('href')).toContain('q=rekening')
    })

    it('says the document no longer matches, rather than claiming a false position', async () => {
      // Relabelling from this page is the workflow filtered navigation exists
      // for, so dropping out of your own filter set is expected. Navigation
      // continues; the claim of a position does not.
      neighborsList = [{ id: 8 }, { id: 20 }] // 12 is absent from the set
      const w = await mountView('/documents/12?facet=category%3Asoftware')
      await flushPromises()
      expect(w.get('[data-testid="doc-neighbors-scope"]').text()).toBe(
        'No longer matches this filter',
      )
      // Still navigable — it must not strand the reader.
      expect(w.get('[data-testid="doc-prev"]').attributes('href')).toContain('/documents/8')
      expect(w.get('[data-testid="doc-next"]').attributes('href')).toContain('/documents/20')
    })

    it('omits the previous link for the first document', async () => {
      neighborsList = [{ id: 12 }, { id: 20 }]
      const w = await mountView('/documents/12')
      await flushPromises()
      expect(w.find('[data-testid="doc-prev"]').exists()).toBe(false)
      expect(w.get('[data-testid="doc-next"]').attributes('href')).toBe('/documents/20')
    })

    it('omits the next link for the last document', async () => {
      neighborsList = [{ id: 8 }, { id: 12 }]
      const w = await mountView('/documents/12')
      await flushPromises()
      expect(w.get('[data-testid="doc-prev"]').attributes('href')).toBe('/documents/8')
      expect(w.find('[data-testid="doc-next"]').exists()).toBe(false)
    })

    it('hides the bar entirely when the document has no neighbours', async () => {
      neighborsList = [{ id: 12 }]
      const w = await mountView('/documents/12')
      await flushPromises()
      expect(w.find('[data-testid="doc-neighbors"]').exists()).toBe(false)
    })

    it('hides the bar in review-queue mode (the queue bar owns navigation)', async () => {
      seedQueue([12, 13])
      neighborsList = [{ id: 8 }, { id: 12 }, { id: 20 }]
      detail = makeDetail({ review_status: 'needs_review' })
      const w = await mountView('/documents/12?queue=1')
      await flushPromises()
      expect(w.find('[data-testid="doc-neighbors"]').exists()).toBe(false)
    })

    it('hides the bar for a trashed document', async () => {
      neighborsList = [{ id: 8 }, { id: 12 }, { id: 20 }]
      detail = makeDetail({ deleted_at: '2026-07-01T00:00:00Z' })
      const w = await mountView('/documents/12')
      await flushPromises()
      expect(w.find('[data-testid="doc-neighbors"]').exists()).toBe(false)
    })
  })

  it('passes the page query param as initialPage to DocumentPdfPreview', async () => {
    const DocumentPdfPreviewStub = { template: '<div />', props: ['src', 'poster', 'openHref', 'downloadHref', 'initialPage'] }
    await router.push('/documents/12?page=2')
    wrapper = mount(DocumentDetailView, {
      global: {
        plugins: [router, pinia],
        stubs: { DocumentPdfPreview: DocumentPdfPreviewStub },
      },
    })
    await flushPromises()
    const preview = wrapper.findComponent(DocumentPdfPreviewStub)
    expect(preview.exists()).toBe(true)
    expect(preview.props('initialPage')).toBe(2)
    expect(wrapper.find('iframe').exists()).toBe(false)
  })

  // --- The review strip (mockup 261213-review-in-place) ----------------------

  const AMOUNT_FINDING = {
    rule: 'amount_grounding',
    field: 'amount_total',
    message: '123.45 does not appear anywhere in the document\'s text',
    severity: 'warn' as const,
  }
  const DATE_FINDING = {
    rule: 'date_plausibility',
    field: 'document_date',
    message: 'The date is after the document arrived',
    severity: 'warn' as const,
  }

  /** The detail fetch, plus resolve and reopen answered from `answers`. */
  function mockReview(answers: {
    resolve?: (body: { rule: string; field: string | null }) => DocumentDetail
    reopen?: () => DocumentDetail
    patch?: () => DocumentDetail
  }): void {
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      const url = String(input)
      const path = url.split('?')[0]
      const method = init?.method ?? 'GET'
      if (url === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
      if (url === '/api/senders') return Promise.resolve(jsonResponse(SENDERS))
      if (url === '/api/recipients') return Promise.resolve(jsonResponse(RECIPIENTS))
      if (path === '/api/documents/12' && method === 'GET') return Promise.resolve(jsonResponse(detail))
      if (path === '/api/documents/12' && method === 'PATCH' && answers.patch)
        return Promise.resolve(jsonResponse(answers.patch()))
      if (url === '/api/documents/12/findings/resolve' && method === 'POST' && answers.resolve)
        return Promise.resolve(jsonResponse(answers.resolve(JSON.parse(String(init?.body)))))
      if (url === '/api/documents/12/findings/reopen' && method === 'POST' && answers.reopen)
        return Promise.resolve(jsonResponse(answers.reopen()))
      if (url === '/api/documents/12/verify' && method === 'POST')
        return Promise.resolve(jsonResponse({ ...detail, review_status: 'verified' }))
      return Promise.resolve(jsonResponse({ detail: `unexpected ${method} ${url}` }, 404))
    })
  }

  const callsTo = (suffix: string) =>
    fetchMock.mock.calls.filter(
      ([url, init]) => String(url).endsWith(suffix) && (init as RequestInit | undefined)?.method === 'POST',
    )

  it('a reason shows its field as it is: highlighted, focused, not opened', async () => {
    detail = makeDetail({ review_status: 'needs_review', validation: { findings: [AMOUNT_FINDING] } })
    mockReview({})
    const w = await mountView('/documents/12', {}, true)

    const reason = w.get('[data-testid="reason-go"]')
    expect(reason.element.tagName).toBe('BUTTON')
    expect(reason.text()).toContain('Amount')
    await reason.trigger('click')
    await flushPromises()

    // The value stays on screen to be checked: no editor opens over it.
    expect(w.find('#edit-amount').exists()).toBe(false)
    const row = w.get('[data-testid="row-amount"]')
    expect(row.attributes('data-highlighted')).toBe('true')
    expect(row.get('[data-testid="row-value"]').text()).toContain('123.45 EUR')
    const value = w.get('[data-testid="edit-field-amount"]')
    expect(document.activeElement).toBe(value.element)

    // Enter (a click) on the focused value opens it; the highlight goes.
    await value.trigger('click')
    await flushPromises()
    expect(w.find('#edit-amount').exists()).toBe(true)
    expect(w.get('[data-testid="row-amount"]').attributes('data-highlighted')).toBeUndefined()
  })

  it('a refused Resolve leaves the reason open and says why', async () => {
    detail = makeDetail({
      review_status: 'needs_review',
      validation: { findings: [AMOUNT_FINDING, DATE_FINDING] },
    })
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url.split('?')[0] === '/api/documents/12' && method === 'GET')
        return Promise.resolve(jsonResponse(detail))
      if (url === '/api/documents/12/findings/resolve')
        return Promise.resolve(jsonResponse({ detail: 'finding not open' }, 404))
      return Promise.resolve(jsonResponse([]))
    })
    const w = await mountView()
    await w.findAll('[data-testid="resolve-reason"]')[0]!.trigger('click')
    await flushPromises()

    expect(w.find('[data-testid="reason-done"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="resolve-reason"]')).toHaveLength(2)
    expect(w.get('[data-testid="error-summary"]').text()).toContain("Couldn't resolve it")
  })

  it('an amount row with a currency and no amount says so instead of Not set', async () => {
    detail = makeDetail({ amount_total: null, currency: 'EUR' })
    const w = await mountView()
    expect(w.get('[data-testid="row-amount"] [data-testid="row-value"]').text()).toBe('No amount, EUR')
  })

  it('Resolve on the last reason verifies the document; Undo puts it back in review', async () => {
    detail = makeDetail({ review_status: 'needs_review', validation: { findings: [AMOUNT_FINDING] } })
    mockReview({
      resolve: () =>
        makeDetail({
          review_status: 'verified',
          validation: {
            findings: [],
            resolved: [{ rule: AMOUNT_FINDING.rule, field: 'amount_total', value: '123.45', resolved_at: '2026-12-13T10:00:00Z', resolved_by: 1 }],
          },
        }),
      reopen: () => makeDetail({ review_status: 'needs_review', validation: { findings: [AMOUNT_FINDING] } }),
    })
    const w = await mountView()

    // One reason: no Resolve all.
    expect(w.find('[data-testid="resolve-all"]').exists()).toBe(false)
    const resolve = w.get('[data-testid="resolve-reason"]')
    expect(resolve.attributes('aria-label')).toBe('Resolve Amount')
    await resolve.trigger('click')
    await flushPromises()

    expect(JSON.parse(String((callsTo('/findings/resolve')[0]![1] as RequestInit).body))).toEqual({
      rule: 'amount_grounding',
      field: 'amount_total',
    })
    expect(w.find('[data-testid="validation-findings"]').exists()).toBe(false)
    expect(w.get('[data-testid="review-verified"]').text()).toContain('Verified')
    // The flagged row's ⚠ is now a green tick.
    expect(w.find('[data-testid="row-amount"] [data-testid="validation-badge"]').exists()).toBe(false)
    expect(w.find('[data-testid="row-amount"] [data-testid="resolved-badge"]').exists()).toBe(true)

    await w.get('[data-testid="review-undo"]').trigger('click')
    await flushPromises()
    expect(callsTo('/findings/reopen')).toHaveLength(1)
    expect(w.find('[data-testid="review-verified"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="resolve-reason"]')).toHaveLength(1)
  })

  it('with two reasons, one resolved stays on the strip marked Resolved, and Resolve all goes', async () => {
    detail = makeDetail({
      review_status: 'needs_review',
      validation: { findings: [AMOUNT_FINDING, DATE_FINDING] },
    })
    mockReview({
      resolve: () => makeDetail({ review_status: 'needs_review', validation: { findings: [DATE_FINDING] } }),
    })
    const w = await mountView()
    expect(w.find('[data-testid="resolve-all"]').exists()).toBe(true)

    await w.findAll('[data-testid="resolve-reason"]')[0]!.trigger('click')
    await flushPromises()

    const reasons = w.findAll('[data-testid="review-reason"]')
    expect(reasons).toHaveLength(2)
    expect(reasons[0]!.attributes('data-done')).toBe('true')
    expect(reasons[0]!.get('[data-testid="reason-done"]').text()).toBe('Resolved')
    expect(reasons[1]!.find('[data-testid="resolve-reason"]').exists()).toBe(true)
    expect(w.find('[data-testid="resolve-all"]').exists()).toBe(false)
  })

  it('a reason with no field (the whole document) can be resolved too', async () => {
    const DOC_FINDING = {
      rule: 'empty_extraction',
      field: null,
      message: 'extraction produced no useful metadata',
      severity: 'warn' as const,
    }
    detail = makeDetail({ review_status: 'needs_review', validation: { findings: [DOC_FINDING] } })
    mockReview({ resolve: () => makeDetail({ review_status: 'verified', validation: { findings: [] } }) })
    const w = await mountView()

    const resolve = w.get('[data-testid="resolve-reason"]')
    expect(resolve.attributes('aria-busy')).toBeUndefined()
    await resolve.trigger('click')
    await flushPromises()

    expect(JSON.parse(String((callsTo('/findings/resolve')[0]![1] as RequestInit).body))).toEqual({
      rule: 'empty_extraction',
      field: null,
    })
    expect(w.find('[data-testid="review-verified"]').exists()).toBe(true)
  })

  it('a reason that stops firing on its own says No longer flagged, not Changed', async () => {
    const STALE = {
      rule: 'no_text_extracted',
      field: null,
      message: 'no text could be extracted from this document',
      severity: 'warn' as const,
    }
    detail = makeDetail({
      review_status: 'needs_review',
      validation: { findings: [AMOUNT_FINDING, STALE, DATE_FINDING] },
    })
    // Resolving the amount re-runs validation, which no longer finds the stale one.
    mockReview({
      resolve: () => makeDetail({ review_status: 'needs_review', validation: { findings: [DATE_FINDING] } }),
    })
    const w = await mountView()
    await w.findAll('[data-testid="resolve-reason"]')[0]!.trigger('click')
    await flushPromises()

    const done = w.findAll('[data-testid="reason-done"]').map((note) => note.text())
    expect(done).toEqual(['Resolved', 'No longer flagged'])
  })

  it('Resolve all resolves every open reason', async () => {
    detail = makeDetail({
      review_status: 'needs_review',
      validation: { findings: [AMOUNT_FINDING, DATE_FINDING] },
    })
    let left = [AMOUNT_FINDING, DATE_FINDING]
    mockReview({
      resolve: (body) => {
        left = left.filter((f) => f.rule !== body.rule)
        return makeDetail({
          review_status: left.length ? 'needs_review' : 'verified',
          validation: { findings: left },
        })
      },
    })
    const w = await mountView()
    await w.get('[data-testid="resolve-all"]').trigger('click')
    await flushPromises()

    expect(callsTo('/findings/resolve')).toHaveLength(2)
    expect(w.find('[data-testid="review-verified"]').exists()).toBe(true)
  })

  it('the flagged row has its own tick Resolve, named for the field', async () => {
    detail = makeDetail({
      review_status: 'needs_review',
      validation: { findings: [AMOUNT_FINDING, DATE_FINDING] },
    })
    mockReview({
      resolve: () => makeDetail({ review_status: 'needs_review', validation: { findings: [DATE_FINDING] } }),
    })
    const w = await mountView()

    // The row's button says Resolve, like the strip's (decision 8); below
    // 640px its word hides (max-sm:hidden) and the tick stands alone. It is
    // named for its field either way.
    const tick = w.get('[data-testid="resolve-field-amount"]')
    expect(tick.attributes('aria-label')).toBe('Resolve Amount')
    const label = tick.get('[data-testid="resolve-row-label"]')
    expect(label.text()).toBe('Resolve')
    expect(label.classes()).toContain('max-sm:hidden')
    await tick.trigger('click')
    await flushPromises()

    expect(JSON.parse(String((callsTo('/findings/resolve')[0]![1] as RequestInit).body))).toEqual({
      rule: 'amount_grounding',
      field: 'amount_total',
    })
    expect(w.find('[data-testid="resolve-field-amount"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="review-reason"]')[0]!.text()).toContain('Resolved')
  })

  it('saving an edit to a flagged field does not resolve it: only Resolve does', async () => {
    detail = makeDetail({
      review_status: 'needs_review',
      validation: { findings: [AMOUNT_FINDING, DATE_FINDING] },
    })
    // The edit saves and the finding still fires on the new value.
    mockReview({
      patch: () =>
        makeDetail({
          amount_total: '99.00',
          review_status: 'needs_review',
          validation: { findings: [AMOUNT_FINDING, DATE_FINDING] },
        }),
    })
    const w = await mountView()
    await w.get('[data-testid="edit-field-amount"]').trigger('click')
    await flushPromises()
    await w.get('#edit-amount').setValue('99')
    await flushPromises()

    // Nothing is resolved behind the person's back: the reason stays open,
    // with its Resolve button, and the row keeps its warning and its tick.
    expect(callsTo('/findings/resolve')).toHaveLength(0)
    expect(w.find('[data-testid="reason-done"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="resolve-reason"]')).toHaveLength(2)
    await w.get('#edit-amount').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(w.find('#edit-amount').exists()).toBe(false)
    expect(w.find('[data-testid="resolve-field-amount"]').exists()).toBe(true)
    expect(w.find('[data-testid="resolved-badge"]').exists()).toBe(false)
  })

  it('an edit that clears the last finding neither verifies nor marks it resolved', async () => {
    detail = makeDetail({ review_status: 'needs_review', validation: { findings: [AMOUNT_FINDING] } })
    mockReview({
      patch: () => makeDetail({ amount_total: '99.00', review_status: 'unreviewed', validation: { findings: [] } }),
    })
    const w = await mountView()
    await w.get('[data-testid="edit-field-amount"]').trigger('click')
    await flushPromises()
    await w.get('#edit-amount').setValue('99')
    await flushPromises()

    expect(callsTo('/verify')).toHaveLength(0)
    expect(callsTo('/findings/resolve')).toHaveLength(0)
    expect(w.find('[data-testid="review-verified"]').exists()).toBe(false)
    expect(w.find('[data-testid="resolved-badge"]').exists()).toBe(false)
  })

  it('a document that is not in review shows no strip and no Resolve', async () => {
    detail = makeDetail({ review_status: 'unreviewed' })
    const w = await mountView()
    expect(w.find('[data-testid="validation-findings"]').exists()).toBe(false)
    expect(w.find('[data-testid="resolve-reason"]').exists()).toBe(false)
    expect(w.find('[data-testid="mark-verified"]').exists()).toBe(false)
  })

  it('fetches markdown eagerly on load and renders the document-text reader', async () => {
    const markdownCalls = () =>
      fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/markdown'))
    const w = await mountView()

    // Fetched once on document load — no disclosure to open.
    expect(markdownCalls()).toHaveLength(1)
    expect(w.find('[data-testid="markdown-content"]').exists()).toBe(true)
    expect(w.find('[data-testid="markdown-content"]').html()).toContain('Invoice')
  })

  it('collapses the document text behind a toggle (mobile reachability fix)', async () => {
    const w = await mountView()
    const toggle = w.find('[data-testid="markdown-toggle"]')
    const bodyStyle = () => w.find('#document-markdown-body').attributes('style') ?? ''

    // jsdom has no matchMedia → defaults to expanded; the body is shown.
    expect(toggle.exists()).toBe(true)
    expect(bodyStyle()).not.toContain('display: none')
    expect(toggle.text()).toBe('Hide')

    // Collapsing hides the body (v-show) but keeps it in the DOM.
    await toggle.trigger('click')
    expect(bodyStyle()).toContain('display: none')
    expect(w.find('[data-testid="markdown-content"]').exists()).toBe(true)
    expect(toggle.text()).toBe('Show')

    // …and it expands again.
    await toggle.trigger('click')
    expect(bodyStyle()).not.toContain('display: none')
    expect(toggle.text()).toBe('Hide')
  })

  it('shows the empty state when page_count is 0', async () => {
    markdownResponse = () => jsonResponse({ page_count: 0, pages: [] } satisfies DocumentMarkdownResponse)
    const w = await mountView()
    expect(w.find('[data-testid="markdown-empty"]').exists()).toBe(true)
    expect(w.find('[data-testid="markdown-content"]').exists()).toBe(false)
  })

  it('shows the document-text reader (not the no-preview fallback) for a text document', async () => {
    detail = makeDetail({ mime_type: 'text/plain', has_searchable_pdf: false })
    markdownResponse = () =>
      jsonResponse({
        page_count: 1,
        pages: [{ page_number: 1, markdown: '# Letter\n\nDear sir' }],
      } satisfies DocumentMarkdownResponse)
    const w = await mountView()
    // The reader is the primary content for a no-PDF text doc.
    expect(w.find('[data-testid="markdown-content"]').exists()).toBe(true)
    expect(w.find('[data-testid="markdown-content"]').html()).toContain('Letter')
    // The no-preview fallback must not appear when there is readable text.
    expect(w.find('[data-testid="preview-fallback"]').exists()).toBe(false)
  })

  function detailGetCount(): number {
    return fetchMock.mock.calls.filter(
      (call) => String(call[0]) === '/api/documents/12' && ((call[1] as RequestInit | undefined)?.method ?? 'GET') === 'GET',
    ).length
  }

  it('refetches and refreshes status when the jobs store reports an event for this document', async () => {
    detail = makeDetail({ status: 'ocr' })
    const w = await mountView()
    expect(w.text()).toContain('ocr') // the System-panel status badge

    // The pipeline finishes in the background: the next fetch returns 'indexed'.
    detail = makeDetail({ status: 'indexed' })
    const store = useJobsStore()
    store.handle({ document_id: 12, event: 'status_changed', status: 'indexed', title: null })
    await flushPromises()

    expect(w.text()).toContain('indexed')
  })

  it('ignores jobs-store events for a different document', async () => {
    const w = await mountView()
    const before = detailGetCount()
    const store = useJobsStore()
    store.handle({ document_id: 999, event: 'status_changed', status: 'failed', title: null })
    await flushPromises()
    expect(detailGetCount()).toBe(before) // no refetch for an unrelated document
    expect(w.exists()).toBe(true)
  })

  it('links to the document-filtered jobs history', async () => {
    const w = await mountView()
    const link = w.find('[data-testid="view-job-history"]')
    expect(link.exists()).toBe(true)
    expect(link.attributes('href')).toBe('/jobs?document_id=12')
  })

  it('links "Ask about this document" to /ask in a new tab, seeding the title', async () => {
    const w = await mountView()
    const button = w.find('[data-testid="ask-about-document"]')
    expect(button.exists()).toBe(true)
    expect(button.attributes('target')).toBe('_blank')
    // Guard against tab-napping regressing.
    expect(button.attributes('rel')).toContain('noopener')
    const href = button.attributes('href') ?? ''
    const url = new URL(href, 'http://localhost')
    expect(url.pathname).toBe('/ask')
    expect(url.searchParams.get('q') ?? '').toContain('Energierekening mei 2026')
  })

  it('places the "Ask about this document" button in the hero, not the Actions panel', async () => {
    const w = await mountView()
    const hero = w.find('#document-hero')
    expect(hero.find('[data-testid="ask-about-document"]').exists()).toBe(true)
    // Exactly one — it was moved out of the Actions panel, not duplicated.
    expect(w.findAll('[data-testid="ask-about-document"]')).toHaveLength(1)
  })

  it('omits the parenthetical entirely when kind/sender/date are all missing', async () => {
    detail = makeDetail({ kind: null, sender: null, document_date: null })
    const w = await mountView()
    const href = w.find('[data-testid="ask-about-document"]').attributes('href') ?? ''
    const q = new URL(href, 'http://localhost').searchParams.get('q') ?? ''
    // No empty parenthetical and no dangling open-paren at all.
    expect(q).not.toContain('()')
    expect(q).not.toContain('(')
  })

  describe('the hero (option E) and the stamp line (D4)', () => {
    it('leads with the title, the summary, Ask and the stamp line, with the property list beside them', async () => {
      detail = makeDetail({ summary: 'An energy bill for May, due in June.' })
      const w = await mountView()
      const main = w.get('#document-hero [data-testid="hero-main"]')

      // The left column, in reading order.
      const order = ['#document-title', '[data-testid="hero-summary"]', '[data-testid="ask-about-document"]', '[data-testid="document-stamp"]']
      const nodes = order.map((selector) => main.get(selector).element)
      for (let i = 1; i < nodes.length; i++) {
        expect(
          nodes[i - 1]!.compareDocumentPosition(nodes[i]!) & Node.DOCUMENT_POSITION_FOLLOWING,
          `${order[i - 1]} comes before ${order[i]}`,
        ).toBeTruthy()
      }
      expect(main.get('[data-testid="hero-summary"]').text()).toContain('An energy bill for May, due in June.')

      // The property list is the hero's other column, not part of the first.
      const list = w.get('#document-hero [data-testid="hero-fields"]')
      expect(main.find('[data-testid="hero-fields"]').exists()).toBe(false)
      expect(list.get('[data-testid="row-kind"] [data-testid="row-value"]').text()).toBe('Invoice')
      expect(list.get('[data-testid="row-sender"] [data-testid="row-value"]').text()).toBe('Eneco')
      expect(list.get('[data-testid="row-amount"] [data-testid="row-value"]').text()).toBe('123.45 EUR')
    })

    it('says when the document was added and last edited, on the stamp line', async () => {
      const w = await mountView()
      const stamp = w.get('[data-testid="document-stamp"]')
      // created_at 2026-06-10T12:00Z, updated_at 2026-06-11T09:30Z: the day
      // holds in any zone from UTC−9 to UTC+11, the clock time does not.
      expect(stamp.text()).toMatch(/^Added 10 Jun 2026, \d{2}:\d{2} · Edited 11 Jun, \d{2}:\d{2}$/)
    })

    it('renders Added and Edited once each: in the stamp line, never as property rows', async () => {
      const w = await mountView()
      for (const surface of ['hero-fields', 'metadata-panel']) {
        const text = w.get(`[data-testid="${surface}"]`).text()
        expect(text, surface).not.toContain('Date added to library')
        expect(text, surface).not.toContain('Last edited')
      }
      expect(w.find('[data-testid="row-created_at"]').exists()).toBe(false)
      expect(w.find('[data-testid="row-updated_at"]').exists()).toBe(false)
      expect(w.findAll('time[datetime="2026-06-10T12:00:00Z"]')).toHaveLength(1)
      expect(w.findAll('time[datetime="2026-06-11T09:30:00Z"]')).toHaveLength(1)

      // …and Arrange no longer offers them as fields to show.
      await w.get('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()
      expect(w.find('[data-testid="hero-field-toggle-created_at"]').exists()).toBe(false)
      expect(w.find('[data-testid="hero-field-toggle-updated_at"]').exists()).toBe(false)
      expect(w.find('[data-testid="hero-field-toggle-kind"]').exists()).toBe(true)
    })

    it('a viewer sees the summary and the stamp line too, as plain text', async () => {
      signInAs('viewer')
      detail = makeDetail({ summary: 'An energy bill for May.' })
      const w = await mountView()
      expect(w.get('[data-testid="hero-summary"]').text()).toContain('An energy bill for May.')
      expect(w.find('[data-testid="edit-field-summary"]').exists()).toBe(false)
      expect(w.get('[data-testid="document-stamp"]').text()).toContain('Added 10 Jun 2026')
    })
  })

  describe('the top row', () => {
    it('holds Documents, Previous, Next and Arrange in one row', async () => {
      neighborsList = [{ id: 8 }, { id: 12 }, { id: 20 }]
      const w = await mountView()
      const row = w.get('[data-testid="doc-toprow"]')

      const back = row.get('a[href="/"]')
      expect(back.text()).toBe('Documents')
      // Icon buttons: the name is the aria-label, the arrow is decoration.
      expect(row.get('[data-testid="doc-prev"]').attributes('aria-label')).toBe('Previous document')
      expect(row.get('[data-testid="doc-next"]').attributes('aria-label')).toBe('Next document')
      expect(row.get('[data-testid="doc-prev"] svg').attributes('aria-hidden')).toBe('true')
      expect(row.find('[data-testid="arrange-toggle"]').exists()).toBe(true)
      // One back link on the page: the old "Back to documents" line is gone.
      expect(w.text()).not.toContain('Back to documents')
    })

    it('keeps the queue bar, not Previous and Next, in review-queue mode', async () => {
      seedQueue([12, 13])
      detail = makeDetail({ review_status: 'needs_review' })
      const w = await mountView('/documents/12?queue=1')
      const row = w.get('[data-testid="doc-toprow"]')
      expect(row.find('[data-testid="doc-neighbors"]').exists()).toBe(false)
      expect(row.find('[data-testid="arrange-toggle"]').exists()).toBe(true)
      expect(w.find('[data-testid="review-queue-bar"]').exists()).toBe(true)
    })
  })

  describe('the Actions card (option B)', () => {
    /** The caption a button names as its description. */
    function captionOf(w: VueWrapper, testid: string): string {
      const id = w.get(`[data-testid="${testid}"]`).attributes('aria-describedby') ?? ''
      expect(id, `${testid} has a caption`).not.toBe('')
      return w.get(`#${id}`).text()
    }

    it('gives Re-run extraction the caution button and Delete the danger button, each with its caption', async () => {
      const w = await mountView()
      const rerun = w.get('[data-testid="rerun-extraction"]')
      expect(rerun.classes()).toEqual(expect.arrayContaining(['bg-caution-tint', 'text-caution']))
      expect(rerun.text()).toBe('Re-run extraction')
      expect(captionOf(w, 'rerun-extraction')).toBe('Reads the document again and fills in its details.')

      const remove = w.get('[data-testid="delete-link"]')
      expect(remove.classes()).toEqual(expect.arrayContaining(['bg-deficit-tint', 'text-error-ink']))
      expect(remove.text()).toBe('Delete document')
      expect(remove.attributes('href')).toBe('/documents/12/delete')
      expect(captionOf(w, 'delete-link')).toBe('Moves it to Recently deleted. It can be restored from there.')
    })

    it('offers the downloads as outline buttons and job history as a link', async () => {
      const w = await mountView()
      const card = w.get('#document-actions-card')
      expect(card.get('[data-testid="download-original"]').text()).toBe('Download original')
      expect(card.get('[data-testid="download-searchable"]').text()).toBe('Download searchable PDF')
      expect(card.get('[data-testid="download-original"]').classes()).toContain('border-control-border')
      expect(card.get('[data-testid="view-job-history"]').classes()).toContain('text-brand')
    })

    it('keeps Re-run in full colour and busy while extraction runs', async () => {
      const w = await mountView('/documents/12', { pollIntervalMs: 100_000, extractTimeoutMs: 500_000 })
      await w.get('[data-testid="rerun-extraction"]').trigger('click')
      await flushPromises()

      const rerun = w.get('[data-testid="rerun-extraction"]')
      expect(rerun.text()).toBe('Extraction running…')
      expect(rerun.attributes('aria-busy')).toBe('true')
      // Working is not unavailable: no fade, and it keeps its focus.
      expect(rerun.attributes('disabled')).toBeUndefined()
      expect(rerun.classes().filter((c) => c.startsWith('opacity-'))).toEqual([])

      // A second press while it runs queues nothing more.
      await rerun.trigger('click')
      await flushPromises()
      const extracts = fetchMock.mock.calls.filter(
        (call) => String(call[0]) === '/api/documents/12/extract',
      )
      expect(extracts).toHaveLength(1)
    })

    it('a viewer sees neither Re-run nor Delete, nor their captions', async () => {
      signInAs('viewer')
      const w = await mountView()
      expect(w.find('[data-testid="rerun-extraction"]').exists()).toBe(false)
      expect(w.find('[data-testid="delete-link"]').exists()).toBe(false)
      expect(w.text()).not.toContain('Reads the document again')
      expect(w.text()).not.toContain('Moves it to Recently deleted')
    })
  })

  describe('note editing and version history', () => {
    function noteDetail(overrides: Partial<DocumentDetail> = {}): DocumentDetail {
      return makeDetail({
        source: 'note',
        mime_type: 'text/markdown',
        has_searchable_pdf: false,
        has_thumbnail: false,
        title: 'My note',
        ...overrides,
      })
    }

    it('shows the note-only controls for a note document', async () => {
      detail = noteDetail()
      const w = await mountView()
      expect(w.find('[data-testid="note-edit-button"]').exists()).toBe(true)
      expect(w.find('[data-testid="note-versions"]').exists()).toBe(true)
    })

    it('hides the note-only controls for a non-note document', async () => {
      detail = makeDetail({ source: 'upload' })
      const w = await mountView()
      expect(w.find('[data-testid="note-edit-button"]').exists()).toBe(false)
      expect(w.find('[data-testid="note-versions"]').exists()).toBe(false)
    })

    it('edits the note title and body, calling updateNote', async () => {
      detail = noteDetail()
      markdownResponse = () =>
        jsonResponse({
          page_count: 1,
          pages: [{ page_number: 1, markdown: 'original body' }],
        } satisfies DocumentMarkdownResponse)
      updateNoteMock.mockResolvedValue(noteDetail({ title: 'Updated note' }))
      const w = await mountView()

      await w.find('[data-testid="note-edit-button"]').trigger('click')
      await flushPromises()
      // The body editor is pre-filled with the current markdown body, and there
      // is no separate title input — the title is the first line of the body.
      expect((w.find('#note-edit-body').element as HTMLTextAreaElement).value).toBe('original body')
      expect(w.find('#note-edit-title').exists()).toBe(false)

      await w.find('#note-edit-body').setValue('Updated note\nupdated body')
      await w.find('[data-testid="note-edit-save"]').trigger('click')
      await flushPromises()

      expect(updateNoteMock).toHaveBeenCalledWith(12, {
        title: 'Updated note',
        body_markdown: 'Updated note\nupdated body',
      })
      expect(w.find('h1').text()).toBe('Updated note')
    })

    it('toggles the editor view mode, showing/hiding the editor and preview panes', async () => {
      localStorage.clear() // default mode is 'split'
      detail = noteDetail()
      markdownResponse = () =>
        jsonResponse({
          page_count: 1,
          pages: [{ page_number: 1, markdown: '# Heading\n\nbody' }],
        } satisfies DocumentMarkdownResponse)
      const w = await mountView()

      await w.find('[data-testid="note-edit-button"]').trigger('click')
      await flushPromises()

      // Split (default): both panes present, preview reflects the draft body.
      expect(w.find('[data-testid="note-edit-editor-pane"]').exists()).toBe(true)
      expect(w.find('[data-testid="note-edit-preview-pane"]').exists()).toBe(true)
      expect(w.find('[data-testid="note-edit-preview"]').html()).toContain('<h1')

      // Edit-only: textarea shown, preview hidden.
      await w.get('[data-testid="note-edit-mode-edit"]').trigger('click')
      expect(w.find('[data-testid="note-edit-editor-pane"]').exists()).toBe(true)
      expect(w.find('[data-testid="note-edit-preview-pane"]').exists()).toBe(false)

      // Preview-only: preview shown, textarea hidden.
      await w.get('[data-testid="note-edit-mode-preview"]').trigger('click')
      expect(w.find('[data-testid="note-edit-editor-pane"]').exists()).toBe(false)
      expect(w.find('[data-testid="note-edit-preview-pane"]').exists()).toBe(true)

      // Back to split: both panes again.
      await w.get('[data-testid="note-edit-mode-split"]').trigger('click')
      expect(w.find('[data-testid="note-edit-editor-pane"]').exists()).toBe(true)
      expect(w.find('[data-testid="note-edit-preview-pane"]').exists()).toBe(true)
    })

    it('reflects live edits to the draft body in the preview pane', async () => {
      localStorage.clear()
      detail = noteDetail()
      const w = await mountView()

      await w.find('[data-testid="note-edit-button"]').trigger('click')
      await flushPromises()
      await w.find('#note-edit-body').setValue('# Live heading\n\nedited')
      await flushPromises()

      const preview = w.find('[data-testid="note-edit-preview"]')
      expect(preview.html()).toContain('<h1')
      expect(preview.text()).toContain('Live heading')
    })

    it('opens the version history, calling listNoteVersions', async () => {
      detail = noteDetail()
      listNoteVersionsMock.mockResolvedValue([
        { version_no: 2, title: 'v2', body: 'b2', created_at: '2026-06-02T00:00:00Z' },
        { version_no: 1, title: 'v1', body: 'b1', created_at: '2026-06-01T00:00:00Z' },
      ])
      const w = await mountView()

      await w.find('[data-testid="note-versions-toggle"]').trigger('click')
      await flushPromises()

      expect(listNoteVersionsMock).toHaveBeenCalledWith(12)
      expect(w.find('[data-testid="note-restore-2"]').exists()).toBe(true)
      expect(w.find('[data-testid="note-restore-1"]').exists()).toBe(true)
    })

    it('restores a version, calling restoreNoteVersion', async () => {
      detail = noteDetail()
      listNoteVersionsMock.mockResolvedValue([
        { version_no: 1, title: 'v1', body: 'b1', created_at: '2026-06-01T00:00:00Z' },
      ])
      restoreNoteVersionMock.mockResolvedValue(noteDetail({ title: 'Restored note' }))
      const w = await mountView()

      await w.find('[data-testid="note-versions-toggle"]').trigger('click')
      await flushPromises()
      await w.find('[data-testid="note-restore-1"]').trigger('click')
      await flushPromises()

      expect(restoreNoteVersionMock).toHaveBeenCalledWith(12, 1)
      expect(w.find('h1').text()).toBe('Restored note')
    })
  })

  // --- Layout customisation: hero fields + section cards --------------------

  describe('layout customisation (Arrange)', () => {
    /** Ordered hero-field testids currently in the hero. */
    // The hero's fields are drawn by the shared metadata editor, so its rows
    // carry `row-<field>` like the panel's. `hero-field-<key>` belongs to the
    // Arrange CHOOSER (checkbox + drag handle), which is a different list —
    // scope to `hero-fields` to read what the hero actually displays.
    function heroFieldOrder(w: VueWrapper): string[] {
      return w
        .find('[data-testid="hero-fields"]')
        .findAll('[data-testid^="row-"]')
        .map((el) => el.attributes('data-testid') ?? '')
        .filter((id) => id !== 'row-value')
    }

    it('renders the recipient field in the hero when present', async () => {
      detail = makeDetail({ recipient: { id: 5, name: 'John' } })
      const w = await mountView()
      const field = w.find('[data-testid="hero-fields"] [data-testid="row-recipient"]')
      expect(field.exists()).toBe(true)
      expect(field.text()).toContain('John')
    })

    it('omits a hero field hidden in the saved layout (read mode)', async () => {
      useDocumentLayout().setHeroFieldVisible('sender', false)
      const w = await mountView()
      expect(w.find('[data-testid="hero-fields"] [data-testid="row-sender"]').exists()).toBe(false)
      // Other visible fields still render.
      expect(w.find('[data-testid="hero-fields"] [data-testid="row-kind"]').exists()).toBe(true)
      // …and the hidden one moved to the panel rather than vanishing from the
      // page. This is the de-duplication rule seen from the other side: a
      // field the hero gives up must be picked up below, or hiding it in the
      // hero would silently make it uneditable.
      expect(
        w.find('[data-testid="metadata-panel"]').find('[data-testid="row-sender"]').exists(),
      ).toBe(true)
    })

    it('drops a visible-but-empty field from a viewer\'s hero', async () => {
      // due_date is hidden by default; make it visible but leave it null.
      useDocumentLayout().setHeroFieldVisible('due_date', true)
      detail = makeDetail({ due_date: null })
      signInAs('viewer')
      const w = await mountView()
      expect(w.find('[data-testid="hero-fields"] [data-testid="row-due_date"]').exists()).toBe(
        false,
      )
    })

    it('renders hero fields in the saved order', async () => {
      useDocumentLayout().setHeroFieldOrder(['sender', 'kind'])
      const w = await mountView()
      const order = heroFieldOrder(w)
      expect(order.indexOf('row-sender')).toBeLessThan(order.indexOf('row-kind'))
    })

    it('shows no arrange-only controls until Arrange is on', async () => {
      const w = await mountView()
      expect(w.find('[data-testid="hero-fields-editor"]').exists()).toBe(false)
      expect(w.findAll('[data-testid^="hero-field-toggle-"]')).toHaveLength(0)
      expect(w.findAll('[data-testid^="card-drag-handle-"]')).toHaveLength(0)
      expect(w.find('[data-testid="reset-layout"]').exists()).toBe(false)
      expect(w.find('[data-testid="arrange-toggle"]').text()).toBe('Arrange')
    })

    it('reveals hero field toggles and card drag handles while arranging', async () => {
      const w = await mountView()
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      // Every known field is listed for toggling — including ones hidden by
      // default (language) and ones with no value (due_date).
      expect(w.find('[data-testid="hero-field-toggle-kind"]').exists()).toBe(true)
      expect(w.find('[data-testid="hero-field-toggle-recipient"]').exists()).toBe(true)
      expect(w.find('[data-testid="hero-field-toggle-language"]').exists()).toBe(true)
      // Section cards expose a drag handle in both columns.
      expect(w.find('[data-testid="card-drag-handle-preview"]').exists()).toBe(true)
      expect(w.find('[data-testid="card-drag-handle-metadata"]').exists()).toBe(true)
      // Reset appears only while arranging, and the toggle now reads "Done".
      expect(w.find('[data-testid="reset-layout"]').exists()).toBe(true)
      expect(w.find('[data-testid="arrange-toggle"]').text()).toBe('Done')
    })

    it('hiding a field via its toggle persists and removes it from the read-mode hero', async () => {
      const w = await mountView()
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      await w.find('[data-testid="hero-field-toggle-kind"]').setValue(false)
      await w.find('[data-testid="arrange-toggle"]').trigger('click') // Done
      await flushPromises()

      expect(w.find('#document-hero [data-testid="hero-field-kind"]').exists()).toBe(false)
      expect(
        useDocumentLayout().heroFields.value.find((f) => f.key === 'kind')?.visible,
      ).toBe(false)
    })

    it('renders section cards in the saved order within a column', async () => {
      useDocumentLayout().setColumn('right', ['markdown', 'preview'])
      const w = await mountView()
      const ids = w
        .find('#document-preview-column')
        .findAll('[data-testid^="section-card-"]')
        .map((el) => el.attributes('data-testid') ?? '')
      expect(ids.indexOf('section-card-markdown')).toBeLessThan(ids.indexOf('section-card-preview'))
    })

    it('reorders the metadata column independently of the preview column', async () => {
      useDocumentLayout().setColumn('left', [
        'notes',
        'history',
        'metadata-content',
        'comments',
        'actions',
      ])
      const w = await mountView()
      const ids = w
        .find('#document-metadata-column')
        .findAll('[data-testid^="section-card-"]')
        .map((el) => el.attributes('data-testid') ?? '')
      // notes is absent (not a note doc), so the metadata column is history,
      // metadata-content, comments, actions in that saved order.
      expect(ids).toEqual([
        'section-card-history',
        'section-card-metadata-content',
        'section-card-comments',
        'section-card-actions',
      ])
    })

    it('moves a card across columns via the shared-group onEnd handler', async () => {
      // A note document so 'notes' renders (present === full for both
      // columns) — isolates the cross-column move itself from the separate
      // present/full index-mapping concern (covered below).
      detail = makeDetail({ source: 'note' })
      const layout = useDocumentLayout()
      layout.resetLayout()
      const w = await mountView()
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      // Both column Sortables share one onEnd (group: 'doc-cards'); grab it
      // from whichever card-column Sortable.create call was captured.
      const onEnd = cardColumnOnEnd()
      // Simulate SortableJS dropping "comments" into the right column at index 0.
      // For this (note) document every card is present, so the rendered left
      // column is: notes, metadata, comments (index 2), actions, history.
      const evt = {
        from: { dataset: { col: 'left' }, insertBefore: vi.fn(), children: [] },
        to: { dataset: { col: 'right' } },
        item: {},
        oldIndex: 2,
        newIndex: 0,
      } as unknown as Sortable.SortableEvent
      onEnd(evt)
      await flushPromises()

      expect(layout.cardColumns.value.right[0]).toBe('comments')
      expect(layout.cardColumns.value.left).not.toContain('comments')
      // The manual DOM-revert ran (insertBefore is called with the dragged
      // item back at its original position in the source list).
      expect((evt.from as unknown as { insertBefore: ReturnType<typeof vi.fn> }).insertBefore).toHaveBeenCalled()
    })

    it('renders a card body in whichever column holds it (cross-column render)', async () => {
      // Regression: the two columns must share one card renderer. A card
      // dragged into the *other* column has to render its body there — not
      // vanish because that column's template lacked a branch for its id.
      const layout = useDocumentLayout()
      layout.resetLayout()
      layout.moveCard('comments', 'right', 0) // comments now lives in the right column
      const w = await mountView()
      // The comments card body renders inside the RIGHT (preview) column…
      expect(
        w.find('#document-preview-column [data-testid="document-comments"]').exists(),
      ).toBe(true)
      // …and no longer in the left column it used to be pinned to.
      expect(
        w.find('#document-metadata-column [data-testid="document-comments"]').exists(),
      ).toBe(false)
    })

    it('does not render an empty preview card for a text-only note', async () => {
      // Regression: a note has no image/PDF preview and its original is text,
      // so the preview card would render an empty `.card` (a stray thin line)
      // and, while arranging, a drag handle detached from any visible panel.
      detail = makeDetail({ source: 'note', mime_type: 'text/markdown', has_searchable_pdf: false })
      const w = await mountView()
      expect(w.find('[data-testid="section-card-preview"]').exists()).toBe(false)
      expect(w.find('#document-preview-card').exists()).toBe(false)

      // …and no stray drag handle for it while arranging.
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()
      expect(w.find('[data-testid="card-drag-handle-preview"]').exists()).toBe(false)
    })

    it('maps a rendered-index drop target to the correct full-column index around a hidden card', async () => {
      // Default document is NOT a note, so 'notes' (always first in the
      // default left column) renders no drag handle and is absent from
      // SortableJS's rendered list. evt.newIndex is relative to that rendered
      // list, so dropping at rendered index 0 of the left column must land
      // the moved card right after the hidden 'notes' in the FULL column
      // array — not literally at full index 0 (which would incorrectly sit
      // ahead of 'notes').
      const layout = useDocumentLayout()
      layout.resetLayout()
      const w = await mountView() // detail defaults to source: 'upload' (not a note)
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      const onEnd = cardColumnOnEnd()
      const evt = {
        from: { dataset: { col: 'right' }, insertBefore: vi.fn(), children: [] },
        to: { dataset: { col: 'left' } },
        item: {},
        oldIndex: 0, // 'preview' — first rendered card in the right column
        newIndex: 0, // top of the *rendered* left column (before 'metadata', since 'notes' is hidden)
      } as unknown as Sortable.SortableEvent
      onEnd(evt)
      await flushPromises()

      expect(layout.cardColumns.value.left[0]).toBe('notes')
      expect(layout.cardColumns.value.left[1]).toBe('preview')
      expect(layout.cardColumns.value.left[2]).toBe(METADATA_CARD_ID)
      expect(layout.cardColumns.value.right).not.toContain('preview')
    })

    it('reset layout restores the default hero order and card order', async () => {
      const layout = useDocumentLayout()
      layout.setHeroFieldOrder(['amount', 'kind'])
      layout.setColumn('left', [...DEFAULT_CARD_COLUMNS.left].reverse())
      layout.setColumn('right', [...DEFAULT_CARD_COLUMNS.right].reverse())
      const w = await mountView()
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()
      await w.find('[data-testid="reset-layout"]').trigger('click')
      await flushPromises()

      expect(layout.heroFields.value[0]!.key).toBe('kind')
      expect(layout.cardColumns.value).toEqual(DEFAULT_CARD_COLUMNS)
    })

    it('stops arranging when the view unmounts so it never persists across navigation', async () => {
      const mode = useMetadataEditMode()
      const w = await mountView()
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()
      expect(mode.editMode.value).toBe(true)

      // Leaving the view (SPA navigation) must clear the singleton flag, otherwise
      // returning would show drag handles with no Sortable instances attached.
      w.unmount()
      expect(mode.editMode.value).toBe(false)
    })

    it('stops arranging and closes an open editor when in-view navigation changes route.params.id without unmounting', async () => {
      // Prev/Next in the review queue changes route.params.id while the same
      // DocumentDetailView instance stays mounted (App.vue's RouterView is
      // unkeyed). Neither arranging nor a field editor open on the old
      // document may carry over into the new one.
      const detailB = makeDetail({ id: 13, title: 'Doc B' })
      fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method ?? 'GET'
        if (url === '/api/kinds' && method === 'POST') return Promise.resolve(createKindResponse(init))
        if (url === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
        if (url === '/api/senders') return Promise.resolve(jsonResponse(SENDERS))
        if (url === '/api/recipients') return Promise.resolve(jsonResponse(RECIPIENTS))
        if (url === '/api/tags') return Promise.resolve(jsonResponse([]))
        if (url === '/api/projects') return Promise.resolve(jsonResponse(PROJECTS))
        if (url.split('?')[0] === '/api/documents/12' && method === 'GET')
          return Promise.resolve(jsonResponse(detail))
        if (url.split('?')[0] === '/api/documents/13' && method === 'GET')
          return Promise.resolve(jsonResponse(detailB))
        if (url === '/api/documents/12/markdown' && method === 'GET') return Promise.resolve(markdownResponse())
        if (url === '/api/documents/13/markdown' && method === 'GET') return Promise.resolve(markdownResponse())
        return Promise.resolve(jsonResponse({ detail: `unexpected ${method} ${url}` }, 500))
      })

      const w = await mountView('/documents/12')
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()
      expect(useMetadataEditMode().editMode.value).toBe(true)
      await openField(w, 'sender')
      expect(w.find('#edit-sender').exists()).toBe(true)

      // Simulate queue Prev/Next: the route changes but the view is not
      // remounted (same as an unkeyed <RouterView>).
      await router.push('/documents/13')
      await flushPromises()

      expect(useMetadataEditMode().editMode.value).toBe(false)
      expect(w.find('[data-testid="reset-layout"]').exists()).toBe(false)
      expect(w.find('#edit-sender').exists()).toBe(false)
      expect(w.find('h1#document-title').text()).toBe('Doc B')
    })

    it('a drop landing past the real cards degrades safely, even though the non-draggable PaymentGroup sibling inflates the DOM index Sortable would report', async () => {
      // PaymentGroup renders as a real DOM child of #document-metadata-column,
      // the same element the metadata-column Sortable instance is bound to
      // (see the comment at its mount point in DocumentDetailView.vue). It
      // has no [data-card-drag-handle], so Sortable never lets it be the
      // *dragged* item — but Sortable still counts it as an ordinary sibling
      // when computing evt.newIndex for an actual card drag.
      //
      // FacetEditor used to be a second such sibling, then an ordinary card
      // (#139), and is now a section inside the metadata panel — so PaymentGroup
      // is the last remaining inflator, and because it sits after every card the
      // only index it can inflate is one already past the end.
      //
      // For this (non-note) document the rendered/present left column is:
      // metadata, comments, actions, history (4 cards) — plus the PaymentGroup
      // sibling. `newIndex` below must stay past the END of that list, or this
      // stops exercising the out-of-range branch it is named for and silently
      // becomes an ordinary in-range move.
      const layout = useDocumentLayout()
      layout.resetLayout()
      const w = await mountView() // default (non-note) doc
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      const onEnd = cardColumnOnEnd()
      const evt = {
        from: { dataset: { col: 'left' }, insertBefore: vi.fn(), children: [] },
        to: { dataset: { col: 'left' } },
        item: {},
        oldIndex: 1, // 'comments' — 2nd present card (0-based index 1)
        newIndex: 5, // past all 4 cards, inflated by the uncounted PaymentGroup sibling
      } as unknown as Sortable.SortableEvent
      onEnd(evt)
      await flushPromises()

      // Safe degradation: presentIndexToFullIndex's out-of-range branch
      // (presentIndex >= present.length) treats any overshoot — 4 or 5 or
      // 99 — identically, as "append at the very end". No crash, no
      // duplicate, no dropped card; 'comments' simply lands at the end.
      expect(layout.cardColumns.value.left.filter((id) => id === 'comments')).toHaveLength(1)
      expect(layout.cardColumns.value.left.at(-1)).toBe('comments')
      expect(new Set(layout.cardColumns.value.left)).toEqual(new Set(DEFAULT_CARD_COLUMNS.left))
      expect(layout.cardColumns.value.right).toEqual(DEFAULT_CARD_COLUMNS.right)
    })

    // --- Facets is a section of the metadata panel, not a card ------------
    //
    // It was a fixed sibling until #139, an ordinary card until 2026-09-06, and
    // is now one group inside the single metadata panel. What survives from the
    // card era is the "exactly once" guard: the failure mode of moving a mount
    // site is leaving the old one in place, giving two writable editors that
    // silently disagree.

    it('renders the facet editor exactly once, inside the metadata panel', async () => {
      const w = await mountView()
      expect(w.findAll('[data-testid="facet-editor"]')).toHaveLength(1)
      expect(
        w.find('[data-testid="metadata-panel"]').find('[data-testid="facet-editor"]').exists(),
      ).toBe(true)
      // No card of its own any more — neither a wrapper nor a drag handle.
      expect(w.find('[data-testid="section-card-facets"]').exists()).toBe(false)
      expect(w.find('[data-testid="card-drag-handle-facets"]').exists()).toBe(false)
    })

    it('has exactly one page-wide control, and it only arranges', async () => {
      // Until 2026-09-06 "Edit details" and "Edit layout" were separate
      // adjacent buttons; until 2026-12-11 the merged "Edit mode" opened every
      // field editor as well. Fields now edit in place, so the one control
      // left only arranges.
      const layout = useDocumentLayout()
      layout.resetLayout()
      const w = await mountView()

      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      expect(w.find('[data-testid="hero-field-toggle-kind"]').exists()).toBe(true)
      expect(w.find('[data-testid="card-drag-handle-metadata"]').exists()).toBe(true)
      expect(w.find('[data-editing]').exists()).toBe(false)
      for (const retired of ['edit-toggle', 'edit-layout-toggle', 'action-dock-edit-toggle']) {
        expect(w.find(`[data-testid="${retired}"]`).exists(), retired).toBe(false)
      }
    })

    it('gives the metadata panel a drag handle while arranging, like every other card', async () => {
      const layout = useDocumentLayout()
      layout.resetLayout()
      const w = await mountView()
      expect(w.find('[data-testid="card-drag-handle-metadata"]').exists()).toBe(false)

      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()
      expect(w.find('[data-testid="card-drag-handle-metadata"]').exists()).toBe(true)
    })

    it('drags the metadata panel to the top of the column, carrying facets with it', async () => {
      // 'notes' is hidden on this (non-note) document, so the panel is already
      // rendered index 0; move it from the right column instead to prove the
      // facets section travels inside the card rather than being left behind.
      const layout = useDocumentLayout()
      layout.resetLayout()
      layout.setColumn('left', ['notes', 'comments', 'actions', 'history'])
      layout.setColumn('right', ['preview', METADATA_CARD_ID, 'markdown'])
      const w = await mountView()
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      const onEnd = cardColumnOnEnd()
      const evt = {
        from: { dataset: { col: 'right' }, insertBefore: vi.fn(), children: [] },
        to: { dataset: { col: 'left' } },
        item: {},
        oldIndex: 1, // the panel, in the right column
        newIndex: 0, // top of the rendered left column
      } as unknown as Sortable.SortableEvent
      onEnd(evt)
      await flushPromises()

      expect(layout.cardColumns.value.left[0]).toBe('notes') // hidden, still first
      expect(layout.cardColumns.value.left[1]).toBe(METADATA_CARD_ID)
      expect(layout.cardColumns.value.right).not.toContain(METADATA_CARD_ID)

      // Observable outcome: the panel renders at the top of the metadata
      // column, and its facet editor came along inside it — exactly once.
      const rendered = w
        .find('#document-metadata-column')
        .findAll('[data-testid^="section-card-"]')
        .map((el) => el.attributes('data-testid'))
      expect(rendered[0]).toBe('section-card-metadata')
      expect(
        w.find('#document-metadata-column').find('[data-testid="facet-editor"]').exists(),
      ).toBe(true)
      expect(w.findAll('[data-testid="facet-editor"]')).toHaveLength(1)
    })

    it('carries the metadata panel into the preview column when dragged across', async () => {
      // It shares the 'doc-cards' group like every other card, so it must
      // render its body in whichever column holds it — the cross-column drop
      // that silently lost a card before the shared card template existed.
      const layout = useDocumentLayout()
      layout.resetLayout()
      const w = await mountView()
      await w.find('[data-testid="arrange-toggle"]').trigger('click')
      await flushPromises()

      const onEnd = cardColumnOnEnd()
      const evt = {
        from: { dataset: { col: 'left' }, insertBefore: vi.fn(), children: [] },
        to: { dataset: { col: 'right' } },
        item: {},
        oldIndex: 0, // the panel — first present card ('notes' is hidden)
        newIndex: 0,
      } as unknown as Sortable.SortableEvent
      onEnd(evt)
      await flushPromises()

      expect(layout.cardColumns.value.right).toContain(METADATA_CARD_ID)
      expect(layout.cardColumns.value.left).not.toContain(METADATA_CARD_ID)
      expect(w.find('#document-preview-column').find('[data-testid="facet-editor"]').exists()).toBe(
        true,
      )
      expect(w.findAll('[data-testid="facet-editor"]')).toHaveLength(1)
    })
  })

  // --- ActionDock (Ask) -----------------------------------------------------------

  describe('ActionDock', () => {
    it('is absent while the hero still intersects the viewport', async () => {
      const w = await mountView()
      expect(w.find('[data-testid="action-dock"]').exists()).toBe(false)
    })

    it('appears once the IntersectionObserver reports the hero as not intersecting, and hides again when it returns', async () => {
      const w = await mountView()
      lastIntersectionObserver().trigger(false)
      await flushPromises()
      expect(w.find('[data-testid="action-dock"]').exists()).toBe(true)

      lastIntersectionObserver().trigger(true)
      await flushPromises()
      expect(w.find('[data-testid="action-dock"]').exists()).toBe(false)
    })

    it('disconnects the observer on unmount', async () => {
      const w = await mountView()
      const observer = lastIntersectionObserver()
      const disconnectSpy = vi.spyOn(observer, 'disconnect')
      w.unmount()
      expect(disconnectSpy).toHaveBeenCalled()
    })

    it('holds Ask and no Edit button: a click on a field does that job now', async () => {
      const w = await mountView()
      lastIntersectionObserver().trigger(false)
      await flushPromises()

      expect(w.find('[data-testid="action-dock-ask"]').exists()).toBe(true)
      expect(w.find('[data-testid="action-dock-edit-toggle"]').exists()).toBe(false)
      expect(w.find('[data-testid="action-dock"]').findAll('button')).toHaveLength(0)
    })

    it('action-dock-ask links to the same shared /ask href as the hero button', async () => {
      const w = await mountView()
      lastIntersectionObserver().trigger(false)
      await flushPromises()

      const dockAsk = w.find('[data-testid="action-dock-ask"]')
      const heroAsk = w.find('[data-testid="ask-about-document"]')
      expect(dockAsk.attributes('target')).toBe('_blank')
      expect(dockAsk.attributes('rel')).toContain('noopener')
      // Both anchors share the same computed href — one code path, two renders.
      expect(dockAsk.attributes('href')).toBe(heroAsk.attributes('href'))
      const url = new URL(dockAsk.attributes('href') ?? '', 'http://localhost')
      expect(url.pathname).toBe('/ask')
      expect(url.searchParams.get('q') ?? '').toContain('Energierekening mei 2026')
    })
  })

  describe('soft-deleted (trash) documents', () => {
    it('fetches the detail with include_deleted so a trashed doc opens read-only', async () => {
      detail = makeDetail({ deleted_at: '2026-07-01T09:00:00Z' })
      await mountView()
      const getUrls = fetchMock.mock.calls
        .filter((call) => ((call[1] as RequestInit | undefined)?.method ?? 'GET') === 'GET')
        .map((call) => String(call[0]))
      expect(getUrls).toContain('/api/documents/12?include_deleted=true')
    })

    it('renders the document and a trash banner instead of "Document not found"', async () => {
      // Regression: Recently Deleted links each title here; a soft-deleted doc
      // must render (with the banner), not the not-found error page.
      detail = makeDetail({ deleted_at: '2026-07-01T09:00:00Z' })
      const w = await mountView()

      expect(w.find('[data-testid="trash-banner"]').exists()).toBe(true)
      expect(w.find('h1').text()).toBe('Energierekening mei 2026')
      expect(w.text()).not.toContain('Document not found')
      // The soft-delete link is hidden (it would 404 on an already-deleted doc).
      expect(w.find('[data-testid="delete-link"]').exists()).toBe(false)
    })

    it('shows no payment panel or payment error on a trashed document', async () => {
      // Regression: the metadata column mounted PaymentGroup unconditionally,
      // but /api/documents/{id}/payment 404s a deleted document — so every
      // document opened from Recently Deleted carried a red "Could not load
      // this payment" alert. The fix is to not ask, not to soften the error.
      detail = makeDetail({ deleted_at: '2026-07-01T09:00:00Z' })
      const w = await mountView()

      expect(w.find('[data-testid="payment-error"]').exists()).toBe(false)
      expect(w.find('[data-testid="payment-group"]').exists()).toBe(false)
      const paymentCalls = fetchMock.mock.calls.filter((call) =>
        String(call[0]).startsWith('/api/documents/12/payment'),
      )
      expect(paymentCalls).toHaveLength(0)
    })

    it('has no trash banner for a live document', async () => {
      const w = await mountView()
      expect(w.find('[data-testid="trash-banner"]').exists()).toBe(false)
    })

    it('threads include_deleted through the preview/download URLs', async () => {
      // Otherwise a trashed PDF/image opens read-only but its file 404s.
      detail = makeDetail({ deleted_at: '2026-07-01T09:00:00Z' })
      const w = await mountView()
      const href = w.find('[data-testid="download-original"]').attributes('href')
      expect(href).toContain('include_deleted=true')
    })

    it('restores from the banner: clears deleted_at and hides the banner', async () => {
      detail = makeDetail({ deleted_at: '2026-07-01T09:00:00Z' })
      const w = await mountView()

      await w.find('[data-testid="trash-restore"]').trigger('click')
      await flushPromises()

      const restoreCalls = fetchMock.mock.calls.filter(
        (call) => String(call[0]) === '/api/documents/12/restore',
      )
      expect(restoreCalls).toHaveLength(1)
      expect(w.find('[data-testid="trash-banner"]').exists()).toBe(false)
    })

    it('permanently deletes after confirmation and navigates to Recently Deleted', async () => {
      detail = makeDetail({ deleted_at: '2026-07-01T09:00:00Z' })
      const w = await mountView()
      const pushSpy = vi.spyOn(router, 'push')

      // Opening the dialog does not delete anything yet.
      await w.find('[data-testid="trash-purge"]').trigger('click')
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]) === '/api/documents/12/permanent' &&
            (call[1] as RequestInit).method === 'DELETE',
        ),
      ).toBe(false)

      await w.find('[data-testid="confirm-accept"]').trigger('click')
      await flushPromises()

      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]) === '/api/documents/12/permanent' &&
            (call[1] as RequestInit).method === 'DELETE',
        ),
      ).toBe(true)
      expect(pushSpy).toHaveBeenCalledWith({ name: 'documents-deleted' })
    })
  })

  describe('binary original download (e.g. .docx)', () => {
    const DOCX_MIME =
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

    it('offers a download link for a .docx original shown as converted text', async () => {
      // A .docx has no image/pdf preview but its converted Markdown is readable;
      // the stored original must still be downloadable.
      detail = makeDetail({
        mime_type: DOCX_MIME,
        has_searchable_pdf: false,
        has_thumbnail: false,
      })
      const w = await mountView()

      const affordance = w.find('[data-testid="preview-download-original"]')
      expect(affordance.exists()).toBe(true)
      const link = w.find('[data-testid="download-original"]')
      expect(link.attributes('href')).toContain('/api/documents/12/original')
      // Not treated as an image/pdf preview.
      expect(w.find('[data-testid="preview-image"]').exists()).toBe(false)
      expect(w.find('[data-testid="preview-pdf"]').exists()).toBe(false)
    })

    it('does not show the download affordance for a text/markdown original', async () => {
      // A text original is shown verbatim in the reader; no separate download.
      detail = makeDetail({
        mime_type: 'text/markdown',
        has_searchable_pdf: false,
        has_thumbnail: false,
      })
      const w = await mountView()

      expect(w.find('[data-testid="preview-download-original"]').exists()).toBe(false)
    })
  })

  describe('facet editor (docs/facets.md)', () => {
    it('mounts inside the metadata panel, fetches the vocabulary + this document\'s labels, and autosaves an edit end-to-end', async () => {
      documentLabels = { category: 'utility' }
      const w = await mountView()

      // Mounted for real inside the metadata PANEL (not merely somewhere in
      // the column), and not just in isolation.
      const panel = w.find('[data-testid="metadata-panel"]')
      expect(panel.exists()).toBe(true)
      const editor = panel.find('[data-testid="facet-editor"]')
      expect(editor.exists()).toBe(true)

      // The GET /api/documents/12/labels response hydrated the select with
      // this document's current label.
      const categorySelect = editor.get('[data-testid="facet-edit-category"]')
      expect((categorySelect.element as HTMLSelectElement).value).toBe('utility')
      // The empty `vehicle` facet still renders, disabled, with its hint —
      // proving the view really is fetching the full vocabulary (not just
      // whichever facets this document happens to have labels for).
      const vehicleSelect = editor.get('[data-testid="facet-edit-vehicle"]')
      expect(vehicleSelect.attributes('disabled')).toBeDefined()
      expect(editor.text()).toContain('No values yet')

      // Clearing the label autosaves: the PUT carries an explicit null and the
      // select re-renders from the server's response (dropping back to "—").
      // No Save button since 2026-09-06 — this section of the metadata panel
      // commits on change like every other field in it.
      await categorySelect.setValue('')
      await flushPromises()

      const putCall = fetchMock.mock.calls.find(
        (call) =>
          String(call[0]) === '/api/documents/12/labels' &&
          (call[1] as RequestInit | undefined)?.method === 'PUT',
      )
      expect(putCall).toBeTruthy()
      expect(JSON.parse(String((putCall![1] as RequestInit).body))).toEqual({
        labels: { category: null },
      })
      expect((categorySelect.element as HTMLSelectElement).value).toBe('')
      expect(editor.find('[data-testid="facet-error"]').exists()).toBe(false)
    })
  })

  describe('payment group (docs/money-facts.md)', () => {
    it('renders nothing in the metadata column when this document is alone in its payment', async () => {
      const w = await mountView()
      const metadataColumn = w.find('#document-metadata-column')
      expect(metadataColumn.find('[data-testid="payment-group"]').exists()).toBe(false)
      expect(metadataColumn.find('[data-testid="payment-error"]').exists()).toBe(false)
    })

    it('mounts in the metadata column and lists both documents when this one was collapsed with another', async () => {
      paymentDocuments = [
        { id: 12, title: detail.title, document_date: detail.document_date, amount_kind: 'payment_due', reference: null },
        { id: 20, title: 'Betaalbevestiging', document_date: '2026-05-16', amount_kind: 'payment_made', reference: null },
      ]
      const w = await mountView()

      // Mounted for real inside the metadata column, not just in isolation.
      const metadataColumn = w.find('#document-metadata-column')
      const group = metadataColumn.find('[data-testid="payment-group"]')
      expect(group.exists()).toBe(true)
      expect(group.findAll('[data-testid="payment-group-row"]')).toHaveLength(2)
      expect(group.text()).toContain('Betaalbevestiging')

      // Splitting posts doc_a/doc_b to the real endpoint and re-renders from
      // the response — the panel disappears once only one document remains.
      await group.get('[data-testid="payment-split"]').trigger('click')
      await flushPromises()

      const splitCall = fetchMock.mock.calls.find(
        (call) =>
          String(call[0]) === '/api/payments/split' &&
          (call[1] as RequestInit | undefined)?.method === 'POST',
      )
      expect(splitCall).toBeTruthy()
      expect(JSON.parse(String((splitCall![1] as RequestInit).body))).toEqual({
        doc_a: 12,
        doc_b: 20,
      })
      expect(metadataColumn.find('[data-testid="payment-group"]').exists()).toBe(false)
    })
  })

  // #267: a viewer may read and download but the server refuses every write, so
  // the page hides each write control instead of offering a button that can
  // only fail. "Delete permanently" is a household admin's.
  describe('roles (#267)', () => {
    const WRITE_CONTROLS = [
      'arrange-toggle',
      'edit-field-kind',
      'edit-field-tags',
      'resolve-reason',
      'rerun-extraction',
      'delete-link',
      'comment-add-body',
      'comment-add-submit',
      'comment-edit-1',
      'comment-delete-1',
      'facet-edit-category',
      'payment-split',
    ]

    function collapsedPaymentAndComment(): void {
      detail = makeDetail({
        review_status: 'needs_review',
        validation: {
          findings: [{ rule: 'amount_grounding', field: 'amount_total', message: 'Not in the text', severity: 'warn' }],
        },
        comments: [{ id: 1, document_id: 12, author_id: 1, body: 'Paid by transfer', created_at: '2026-06-12T10:00:00Z' }],
      })
      documentLabels = { category: 'utility' }
      paymentDocuments = [
        { id: 12, title: detail.title, document_date: detail.document_date, amount_kind: 'payment_due', reference: null },
        { id: 20, title: 'Betaalbevestiging', document_date: '2026-05-16', amount_kind: 'payment_made', reference: null },
      ]
    }

    it('a viewer sees no write control, and still every read and download', async () => {
      signInAs('viewer')
      collapsedPaymentAndComment()
      const w = await mountView()

      for (const id of WRITE_CONTROLS) {
        expect(w.find(`[data-testid="${id}"]`).exists(), id).toBe(false)
      }
      // The title is plain text: no textbox in the heading.
      expect(w.find('#edit-title').exists()).toBe(false)
      expect(w.find('[data-testid="document-readonly-note"]').text()).toBe(
        'Only a member, an admin or an owner can change this document.',
      )
      // Reads stay: Ask, the preview's Open and download, both downloads, job
      // history, the comment itself, the facet's value and the payment group.
      for (const id of [
        'ask-about-document',
        'preview-open',
        'download-original',
        'download-searchable',
        'view-job-history',
        'comment-item-1',
        'payment-group',
      ]) {
        expect(w.find(`[data-testid="${id}"]`).exists(), id).toBe(true)
      }
      expect(w.find('[data-testid="facet-value-category"]').text()).toBe('Utility')
    })

    it('a member sees every write control and no read-only note', async () => {
      signInAs('member')
      collapsedPaymentAndComment()
      const w = await mountView()

      for (const id of WRITE_CONTROLS) {
        expect(w.find(`[data-testid="${id}"]`).exists(), id).toBe(true)
      }
      expect(w.find('#edit-title').attributes('role')).toBe('textbox')
      expect(w.find('[data-testid="document-readonly-note"]').exists()).toBe(false)
    })

    it('a viewer gets no Arrange controls and no editors, even with the shared flag left on', async () => {
      signInAs('viewer')
      useMetadataEditMode().setEditMode(true)
      const w = await mountView()
      useMetadataEditMode().setEditMode(true)
      await flushPromises()

      expect(w.find('[data-testid="hero-fields-editor"]').exists()).toBe(false)
      expect(w.find('[data-testid="reset-layout"]').exists()).toBe(false)
      expect(w.find('#edit-title').exists()).toBe(false)
      expect(w.findAll('[data-testid^="edit-field-"]')).toHaveLength(0)
    })

    it('stops arranging when the role drops to viewer while the page is open', async () => {
      signInAs('member')
      const w = await mountView()
      await w.get('[data-testid="arrange-toggle"]').trigger('click')
      expect(useMetadataEditMode().editMode.value).toBe(true)

      signInAs('viewer')
      await flushPromises()

      expect(useMetadataEditMode().editMode.value).toBe(false)
    })

    it('a viewer in the review queue gets Prev and Next, not Verify & next', async () => {
      signInAs('viewer')
      seedQueue([12, 13])
      detail = makeDetail({ review_status: 'needs_review' })
      const w = await mountView('/documents/12?queue=1')

      expect(w.find('[data-testid="queue-next"]').exists()).toBe(true)
      expect(w.find('[data-testid="queue-verify-next"]').exists()).toBe(false)
    })

    it('a viewer reads a note and its versions but gets no Edit note', async () => {
      signInAs('viewer')
      detail = makeDetail({ source: 'note', mime_type: 'text/markdown', has_searchable_pdf: false })
      const w = await mountView()

      expect(w.find('[data-testid="note-versions"]').exists()).toBe(true)
      expect(w.find('[data-testid="note-edit-button"]').exists()).toBe(false)
    })

    it.each([
      ['viewer', false, false],
      ['member', true, false],
      ['admin', true, true],
      ['owner', true, true],
    ] as const)('in the trash, a %s gets Restore=%s and Delete permanently=%s', async (role, restore, purge) => {
      signInAs(role)
      detail = makeDetail({ deleted_at: '2026-07-01T09:00:00Z' })
      const w = await mountView()

      expect(w.find('[data-testid="trash-banner"]').exists()).toBe(true)
      expect(w.find('[data-testid="trash-restore"]').exists()).toBe(restore)
      expect(w.find('[data-testid="trash-purge"]').exists()).toBe(purge)
    })
  })
})
