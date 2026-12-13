import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, RouterLinkStub, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { useAuthStore, type HouseholdRole } from '@/stores/auth'

// Keep DOCUMENT_LANGUAGES (and the rest) real; stub only the write endpoint.
vi.mock('@/api/documents', async () => {
  const actual = await vi.importActual<typeof import('@/api/documents')>('@/api/documents')
  return { ...actual, updateDocument: vi.fn() }
})

// Taxonomy lists feed the kind/recipient selects + sender datalist.
vi.mock('@/api/taxonomy', () => ({
  listKinds: vi.fn(),
  createKind: vi.fn(),
  listSenders: vi.fn(),
  listRecipients: vi.fn(),
}))

// The shared taxonomy cache (projects/tags multiselects + refresh-after-inline-add).
vi.mock('@/composables/taxonomyOptions', () => ({
  refreshTaxonomyOptions: vi.fn().mockResolvedValue(undefined),
  useTaxonomyOptions: () => ({
    tags: ref([
      { slug: 'energie', name: 'Energie', document_count: 4 },
      { slug: 'wonen', name: 'Wonen', document_count: 2 },
    ]),
    projects: ref([]),
    matters: ref([]),
    ensureLoaded: vi.fn().mockResolvedValue(undefined),
  }),
}))

import { ref, type Component } from 'vue'
import { updateDocument, type DocumentDetail } from '@/api/documents'
import { listKinds, listRecipients, listSenders } from '@/api/taxonomy'
import { refreshTaxonomyOptions } from '@/composables/taxonomyOptions'
import { ApiError } from '@/api/client'
import { useMetadataEditMode } from '@/composables/useMetadataEditMode'
import DocumentMetadataEditor from '../DocumentMetadataEditor.vue'

const KINDS = [
  { slug: 'invoice', name: 'Invoice', document_count: 3, hint: null },
  { slug: 'receipt', name: 'Receipt', document_count: 0, hint: null },
]
const SENDERS = [{ id: 3, name: 'Eneco', document_count: 3, colour: null }]
const RECIPIENTS = [
  { id: 5, name: 'John', document_count: 7 },
  { id: 6, name: 'Wife', document_count: 2 },
]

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

/** The panel renders every group at once, so there is no longer a section to
 * select — it took a `section` prop from 2026-07-09 until 2026-09-06, when the
 * four tiles were consolidated back into one card. Facets are passed through to
 * the embedded editor; most tests here do not exercise them and pass empties.
 *
 * Attached to the document so focus moves as in a browser: opening a field
 * focuses its editor, and closing one puts focus back on the value. */
let mounted: VueWrapper | undefined
function mountEditor(
  doc: DocumentDetail = makeDetail(),
  extraProps: Record<string, unknown> = {},
  stubs: Record<string, Component | boolean> = { RouterLink: true },
) {
  // Bound like the page binds it (`v-model:doc`): a save's fresh document
  // comes back down as the prop.
  const wrapper: VueWrapper = mount(DocumentMetadataEditor, {
    props: {
      doc,
      facets: [],
      facetLabels: {},
      'onUpdate:doc': (fresh: DocumentDetail) => wrapper.setProps({ doc: fresh }),
      ...extraProps,
    },
    global: { stubs },
    attachTo: document.body,
  })
  mounted = wrapper
  return { wrapper, doc }
}

/** Click a field's value to edit it in place (the only way in since the page's
 * Edit mode became Arrange, 2026-12-11). */
async function openField(wrapper: VueWrapper, field: string): Promise<void> {
  await wrapper.get(`[data-testid="edit-field-${field}"]`).trigger('click')
  await flushPromises()
}

/** Type into an input the way a browser reports a keystroke: `input` only,
 * no `change` (which a browser fires when the field is left). */
async function typeInto(wrapper: VueWrapper, selector: string, value: string): Promise<void> {
  const input = wrapper.get(selector)
  ;(input.element as HTMLInputElement).value = value
  await input.trigger('input')
}

/** Sign in with `role` in the household this session works in (#267: the
 * component hides its writes from a viewer). */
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

// A member by default: the role that may change a document. Viewer cases sign
// in again inside the test.
beforeEach(() => {
  setActivePinia(createPinia())
  signInAs('member')
})

afterEach(() => {
  mounted?.unmount()
  mounted = undefined
})

describe('DocumentMetadataEditor', () => {
  beforeEach(() => {
    // The Arrange flag is a module singleton — reset it so one test never
    // leaks "arranging" into the next.
    useMetadataEditMode().setEditMode(false)
    vi.clearAllMocks()
    vi.mocked(updateDocument).mockReset()
    vi.mocked(listKinds).mockResolvedValue(structuredClone(KINDS))
    vi.mocked(listSenders).mockResolvedValue(structuredClone(SENDERS))
    vi.mocked(listRecipients).mockResolvedValue(structuredClone(RECIPIENTS))
  })

  // --- Editing in place -------------------------------------------------------

  it('shows values, not editors, until one is clicked', async () => {
    const { wrapper } = mountEditor()
    await flushPromises()
    expect(wrapper.find('input').exists()).toBe(false)
    expect(wrapper.find('select').exists()).toBe(false)
    expect(wrapper.find('textarea').exists()).toBe(false)
  })

  it('clicking a value opens exactly that field\'s editor, focused', async () => {
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')

    const input = wrapper.get('#edit-sender')
    expect((input.element as HTMLInputElement).value).toBe('Eneco')
    expect(document.activeElement).toBe(input.element)
    // One field at a time: nothing else opened with it.
    expect(wrapper.find('#edit-kind').exists()).toBe(false)
    expect(wrapper.find('#edit-recipient').exists()).toBe(false)
    expect(wrapper.find('#edit-amount').exists()).toBe(false)
    expect(wrapper.findAll('input, select, textarea')).toHaveLength(1)
  })

  it('names each value button after its field and value', async () => {
    const { wrapper } = mountEditor(makeDetail({ due_date: null }))
    await flushPromises()
    const sender = wrapper.get('[data-testid="edit-field-sender"]')
    expect(sender.element.tagName).toBe('BUTTON')
    expect(sender.attributes('type')).toBe('button')
    expect(sender.attributes('aria-label')).toBe('Change Sender, Eneco')
    const due = wrapper.get('[data-testid="edit-field-due_date"]')
    expect(due.attributes('aria-label')).toBe('Change Due date, not set')
    expect(due.text()).toBe('Not set')
  })

  it('Enter saves the field once, closes the editor and puts focus back on the value', async () => {
    const fresh = makeDetail({ sender: { id: 9, name: 'Example B.V.' } })
    vi.mocked(updateDocument).mockResolvedValue(fresh)
    const { wrapper, doc } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    // A browser fires `change` on Enter as well as the keyup: both commit, and
    // the second must not send a second PATCH.
    await wrapper.get('#edit-sender').setValue('Example B.V.')
    await wrapper.get('#edit-sender').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledTimes(1)
    expect(updateDocument).toHaveBeenCalledWith(doc.id, { sender: 'Example B.V.' })
    expect(wrapper.emitted('update:doc')).toEqual([[fresh]])
    expect(wrapper.find('#edit-sender').exists()).toBe(false)
    expect(document.activeElement).toBe(
      wrapper.get('[data-testid="edit-field-sender"]').element,
    )
  })

  it('Escape puts the value back and closes the editor without a PATCH', async () => {
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    await typeInto(wrapper, '#edit-sender', 'Half typed')
    await wrapper.get('#edit-sender').trigger('keydown', { key: 'Escape' })
    await flushPromises()

    expect(wrapper.find('#edit-sender').exists()).toBe(false)
    expect(updateDocument).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(
      wrapper.get('[data-testid="edit-field-sender"]').element,
    )
    // Opening it again starts from the stored value, not the abandoned typing.
    await openField(wrapper, 'sender')
    expect((wrapper.get('#edit-sender').element as HTMLInputElement).value).toBe('Eneco')
  })

  it('closes the editor when focus leaves the row, and keeps it open when focus moves inside it', async () => {
    const { wrapper } = mountEditor()
    await flushPromises()

    // Kind's menu holds a search box and the list in the same row: focus
    // moving between them must not close the editor.
    await openField(wrapper, 'kind')
    const search = wrapper.get('#edit-kind')
    expect(document.activeElement).toBe(search.element)
    await search.trigger('focusout', {
      relatedTarget: wrapper.get('[data-testid="combo-current"]').element,
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="combo-menu"]').exists()).toBe(true)

    // Focus going to another row's value closes it, saving nothing.
    await search.trigger('focusout', {
      relatedTarget: wrapper.get('[data-testid="edit-field-language"]').element,
    })
    await flushPromises()
    expect(wrapper.find('#edit-kind').exists()).toBe(false)
    expect(updateDocument).not.toHaveBeenCalled()
  })

  it('closes the editor on a click outside its row', async () => {
    const { wrapper } = mountEditor()
    await flushPromises()
    await openField(wrapper, 'sender')

    // A click inside the row (WebKit gives a clicked button no focus, so the
    // pointer, not focus, says where the user went) keeps it open…
    wrapper.get('#edit-sender').element.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(wrapper.find('#edit-sender').exists()).toBe(true)

    // …one anywhere else closes it.
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(wrapper.find('#edit-sender').exists()).toBe(false)
  })

  it('a menu saves on choosing and closes', async () => {
    vi.mocked(updateDocument).mockResolvedValue(makeDetail({ language: 'eng' }))
    const { wrapper, doc } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'language')
    const english = wrapper
      .findAll('[data-testid="combo-option"]')
      .find((option) => option.text() === 'English')
    await english!.trigger('click')
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledTimes(1)
    expect(updateDocument).toHaveBeenCalledWith(doc.id, { language: 'eng' })
    expect(wrapper.find('#edit-language').exists()).toBe(false)
  })

  it('a failed save keeps the editor open and says which field failed and why', async () => {
    vi.mocked(updateDocument).mockRejectedValue(new ApiError(422, 'sender name is too long'))
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    await wrapper.get('#edit-sender').setValue('Example B.V.')
    await wrapper.get('#edit-sender').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(wrapper.find('#edit-sender').exists()).toBe(true)
    expect((wrapper.get('#edit-sender').element as HTMLInputElement).value).toBe('Example B.V.')
    expect(wrapper.get('#edit-sender-error').text()).toBe(
      "Couldn't save the sender: sender name is too long",
    )
  })

  it('an unreachable server is reported as that, with what to do', async () => {
    vi.mocked(updateDocument).mockRejectedValue(new ApiError(0, 'Failed to fetch'))
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    await wrapper.get('#edit-sender').setValue('Example B.V.')
    await flushPromises()

    expect(wrapper.get('#edit-sender-error').text()).toBe(
      "Couldn't save the sender: the server could not be reached. Check your connection and try again.",
    )
  })

  it('guards against a concurrent second save of the same field while one is in flight', async () => {
    // Hold the PATCH open so the field stays "saving" across the second commit.
    let resolveUpdate: (doc: DocumentDetail) => void = () => {}
    vi.mocked(updateDocument).mockImplementation(
      () => new Promise((resolve) => (resolveUpdate = resolve)),
    )
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    await wrapper.get('#edit-sender').setValue('Example B.V.') // first save — now pending
    await wrapper.get('#edit-sender').trigger('change') // second save — must no-op
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledTimes(1)

    resolveUpdate(makeDetail({ sender: { id: 9, name: 'Example B.V.' } }))
    await flushPromises()
  })

  it('a different value committed while the field is saving is saved after it, and kept on screen', async () => {
    let resolveFirst: (doc: DocumentDetail) => void = () => {}
    vi.mocked(updateDocument)
      .mockImplementationOnce(() => new Promise((resolve) => (resolveFirst = resolve)))
      .mockImplementation(async () => makeDetail({ sender: { id: 10, name: 'Example C.V.' } }))
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    await wrapper.get('#edit-sender').setValue('Example B.V.') // first save — now pending
    await wrapper.get('#edit-sender').setValue('Example C.V.') // a second, different value
    await flushPromises()
    expect(updateDocument).toHaveBeenCalledTimes(1)

    // The first answer lands: it must not overwrite the newer typing…
    resolveFirst(makeDetail({ sender: { id: 9, name: 'Example B.V.' } }))
    await flushPromises()

    // …and the newer value is saved too.
    expect(vi.mocked(updateDocument).mock.calls.map((call) => call[1])).toEqual([
      { sender: 'Example B.V.' },
      { sender: 'Example C.V.' },
    ])
    expect((wrapper.get('#edit-sender').element as HTMLInputElement).value).toBe('Example C.V.')
  })

  it('does not clobber an in-progress draft when the same document is refreshed mid-edit', async () => {
    // Drafts hydrate when a field OPENS, never on a prop change — an SSE
    // refresh replacing `doc` must not overwrite the user's typing.
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    await typeInto(wrapper, '#edit-sender', 'Half-typed edit')

    // An outside update of the SAME document lands while the field is open.
    await wrapper.setProps({ doc: makeDetail({ sender: { id: 4, name: 'Server-pushed' } }) })
    await flushPromises()

    expect((wrapper.get('#edit-sender').element as HTMLInputElement).value).toBe('Half-typed edit')
  })

  it('closes the open editor when the document changes to another one', async () => {
    // The detail view is reused across documents (prev/next and the review
    // queue only change props), so an editor open on one document must not
    // survive into the next — with the first one's typing in it.
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    await typeInto(wrapper, '#edit-sender', 'Typed for document 12')
    await wrapper.setProps({ doc: makeDetail({ id: 13, sender: { id: 4, name: 'Other' } }) })
    await flushPromises()

    expect(wrapper.find('#edit-sender').exists()).toBe(false)
    expect(wrapper.get('[data-testid="row-sender"] [data-testid="row-value"]').text()).toBe('Other')
    expect(updateDocument).not.toHaveBeenCalled()
  })

  it('discards a save that lands after the document changed', async () => {
    let resolveUpdate: (doc: DocumentDetail) => void = () => {}
    vi.mocked(updateDocument).mockImplementation(
      () => new Promise((resolve) => (resolveUpdate = resolve)),
    )
    const { wrapper } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'sender')
    await wrapper.get('#edit-sender').setValue('Example B.V.')
    await wrapper.setProps({ doc: makeDetail({ id: 13 }) })
    resolveUpdate(makeDetail({ sender: { id: 9, name: 'Example B.V.' } }))
    await flushPromises()

    // Emitting it would replace document 13 with document 12 on the page.
    expect(wrapper.emitted('update:doc')).toBeUndefined()
  })

  it('opens no editor when the page is arranging (Edit mode became Arrange)', async () => {
    const { wrapper } = mountEditor()
    await flushPromises()
    useMetadataEditMode().setEditMode(true)
    await flushPromises()
    expect(wrapper.find('input').exists()).toBe(false)
    expect(wrapper.find('select').exists()).toBe(false)
  })

  it('a viewer sees plain values: no value buttons and no editors (#267)', async () => {
    signInAs('viewer')
    const { wrapper } = mountEditor(makeDetail({ due_date: null }))
    await flushPromises()

    expect(wrapper.findAll('[data-testid^="edit-field-"]')).toHaveLength(0)
    expect(wrapper.get('[data-testid="row-sender"] [data-testid="row-value"]').text()).toBe('Eneco')
    expect(wrapper.get('[data-testid="row-due_date"] [data-testid="row-value"]').text()).toBe('—')
    expect(wrapper.find('input').exists()).toBe(false)
  })

  it('the summary variant draws the summary as the hero\'s lead: no visible label, and it still edits in place', async () => {
    // Option E of the 2026-12-11 mockup: the summary sits under the title as
    // a paragraph, not as a labelled row of the property list beside it.
    vi.mocked(updateDocument).mockResolvedValue(makeDetail({ summary: 'A new summary.' }))
    const { wrapper, doc } = mountEditor(makeDetail({ summary: 'An old summary.' }), {
      variant: 'summary',
    })
    await flushPromises()

    // Its own id and hook: the hero's property list is a second instance on
    // the same page, so sharing `document-hero-fields` would duplicate an id.
    expect(wrapper.get('#document-hero-summary').attributes('data-testid')).toBe('hero-summary')
    // The label is there for a screen reader, not on screen.
    expect(wrapper.get('[data-testid="row-summary"] dt').classes()).toContain('sr-only')
    // It holds only the summary, and needs none of the option lists.
    expect(wrapper.findAll('[data-testid^="row-"]').map((r) => r.attributes('data-testid'))).toEqual([
      'row-summary',
      'row-value',
    ])
    expect(listKinds).not.toHaveBeenCalled()
    expect(listSenders).not.toHaveBeenCalled()
    expect(listRecipients).not.toHaveBeenCalled()

    await openField(wrapper, 'summary')
    const textarea = wrapper.get('#edit-summary')
    expect(document.activeElement).toBe(textarea.element)
    await textarea.setValue('A new summary.')
    await flushPromises()
    expect(updateDocument).toHaveBeenCalledWith(doc.id, { summary: 'A new summary.' })
  })

  it('shows a flagged summary\'s label, so its warning badge can be seen', async () => {
    const { wrapper } = mountEditor(
      makeDetail({
        summary: 'A summary.',
        validation: {
          findings: [{ rule: 'summary_empty', field: 'summary', severity: 'warn', message: 'Check the summary' }],
        },
      }),
      { variant: 'summary' },
    )
    await flushPromises()
    const label = wrapper.get('[data-testid="row-summary"] dt')
    expect(label.classes()).not.toContain('sr-only')
    expect(label.find('[data-testid="validation-badge"]').exists()).toBe(true)
  })

  it('shows an empty hero field to a writer as a Not set button, and leaves it out for a viewer', async () => {
    const doc = makeDetail({ amount_total: null, currency: null })
    const { wrapper } = mountEditor(doc, { variant: 'hero', fields: ['kind', 'amount'] })
    await flushPromises()
    const amount = wrapper.get('[data-testid="edit-field-amount"]')
    expect(amount.text()).toBe('Not set')
    await amount.trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(wrapper.get('#edit-amount').element)
    wrapper.unmount()

    signInAs('viewer')
    const viewer = mountEditor(doc, { variant: 'hero', fields: ['kind', 'amount'] })
    await flushPromises()
    expect(viewer.wrapper.find('[data-testid="row-amount"]').exists()).toBe(false)
  })

  it('opens a click-to-edit summary', async () => {
    vi.mocked(updateDocument).mockResolvedValue(makeDetail({ summary: 'A short summary.' }))
    const { wrapper, doc } = mountEditor(makeDetail({ summary: 'Old summary.' }))
    await flushPromises()

    await openField(wrapper, 'summary')
    const textarea = wrapper.get('#edit-summary')
    expect(document.activeElement).toBe(textarea.element)
    await textarea.setValue('A short summary.')
    await flushPromises()
    expect(updateDocument).toHaveBeenCalledWith(doc.id, { summary: 'A short summary.' })
  })

  // --- Chip fields: tags, projects, matters ----------------------------------

  it('keeps tag badges as links, with a separate button to edit the tags', async () => {
    const { wrapper } = mountEditor(makeDetail(), {}, { RouterLink: RouterLinkStub })
    await flushPromises()

    expect(
      wrapper.getComponent<typeof RouterLinkStub>('[data-testid="tag-badge"]').props('to'),
    ).toEqual({ path: '/', query: { tag: 'energie' } })
    // Clicking the badge navigates; it does not open the editor.
    await wrapper.get('[data-testid="tag-badge"]').trigger('click')
    expect(wrapper.find('#edit-tags').exists()).toBe(false)

    const edit = wrapper.get('[data-testid="edit-field-tags"]')
    expect(edit.attributes('aria-label')).toBe('Edit tags')
    await edit.trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(wrapper.get('#edit-tags').element)
    const chips = wrapper.findAll('[data-testid="edit-tags-chip"]')
    expect(chips.map((chip) => chip.text().replace('×', '').trim())).toEqual(['energie'])
  })

  it('an empty chip field opens from its Not set button', async () => {
    const { wrapper } = mountEditor(makeDetail({ projects: [] }))
    await flushPromises()
    const edit = wrapper.get('[data-testid="edit-field-projects"]')
    expect(edit.text()).toBe('Not set')
    expect(edit.attributes('aria-label')).toBe('Change Projects, not set')
    await edit.trigger('click')
    await flushPromises()
    expect(wrapper.find('#edit-projects').exists()).toBe(true)
  })

  it('adds a tag and PATCHes tags as a full-replacement slug list, staying open for more', async () => {
    const fresh = makeDetail({
      tags: [
        { slug: 'energie', name: 'Energie' },
        { slug: 'wonen', name: 'Wonen' },
      ],
    })
    vi.mocked(updateDocument).mockResolvedValue(fresh)
    const { wrapper, doc } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'tags')
    // Type an existing tag slug and commit it with Enter (AppMultiSelect emits change).
    await wrapper.get('#edit-tags').setValue('wonen')
    await wrapper.get('#edit-tags').trigger('keydown.enter')
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledWith(doc.id, { tags: ['energie', 'wonen'] })
    // A chip editor stays open after each chip, so several can be added.
    expect(wrapper.find('#edit-tags').exists()).toBe(true)
    expect(wrapper.find('[data-testid="saved-tags"]').exists()).toBe(true)
  })

  it('creates a brand-new tag inline and refreshes the shared taxonomy cache', async () => {
    const fresh = makeDetail({
      tags: [
        { slug: 'energie', name: 'Energie' },
        { slug: 'verzekering', name: 'Verzekering' },
      ],
    })
    vi.mocked(updateDocument).mockResolvedValue(fresh)
    const { wrapper, doc } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'tags')
    await wrapper.get('#edit-tags').setValue('verzekering')
    await wrapper.get('#edit-tags').trigger('keydown.enter')
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledWith(doc.id, { tags: ['energie', 'verzekering'] })
    expect(refreshTaxonomyOptions).toHaveBeenCalled()
  })

  it('removes a tag and PATCHes the reduced slug list (clears with [])', async () => {
    vi.mocked(updateDocument).mockResolvedValue(makeDetail({ tags: [] }))
    const { wrapper, doc } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'tags')
    await wrapper.get('[data-testid="edit-tags-remove"]').trigger('click')
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledWith(doc.id, { tags: [] })
  })

  it('assigns a matter and PATCHes matters as a full-replacement name list', async () => {
    const fresh = makeDetail({ matters: [{ slug: 'acme-merger', name: 'Acme merger' }] })
    vi.mocked(updateDocument).mockResolvedValue(fresh)
    const { wrapper, doc } = mountEditor()
    await flushPromises()

    await openField(wrapper, 'matters')
    await wrapper.get('#edit-matters').setValue('Acme merger')
    await wrapper.get('#edit-matters').trigger('keydown.enter')
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledWith(doc.id, { matters: ['Acme merger'] })
  })

  it('replaces an existing matter set when removing all pins (clears with [])', async () => {
    const doc = makeDetail({ matters: [{ slug: 'acme-merger', name: 'Acme merger' }] })
    vi.mocked(updateDocument).mockResolvedValue(makeDetail({ matters: [] }))
    const { wrapper } = mountEditor(doc)
    await flushPromises()

    await openField(wrapper, 'matters')
    await wrapper.get('[data-testid="edit-matters-remove"]').trigger('click')
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledWith(doc.id, { matters: [] })
  })

  it('renders matter badges linking to the matter-filtered dashboard', async () => {
    const doc = makeDetail({ matters: [{ slug: 'acme-merger', name: 'Acme merger' }] })
    const { wrapper } = mountEditor(doc, {}, { RouterLink: RouterLinkStub })
    await flushPromises()

    const badge = wrapper.find('[data-testid="matter-badge"]')
    expect(badge.exists()).toBe(true)
    // Scope to the matter badge's own link: the doc also carries a tag, whose
    // badge renders a RouterLink too, so `findComponent` (first match) would
    // pick that up instead.
    expect(
      wrapper.getComponent<typeof RouterLinkStub>('[data-testid="matter-badge"]').props('to'),
    ).toEqual({ path: '/', query: { matter: 'acme-merger' } })
    expect(badge.text()).toContain('Acme merger')
    expect(wrapper.get('[data-testid="edit-field-matters"]').attributes('aria-label')).toBe(
      'Edit matters',
    )
  })

  it('suggests known senders as you type, and saves the one chosen', async () => {
    vi.mocked(updateDocument).mockResolvedValue(makeDetail())
    const { wrapper, doc } = mountEditor(makeDetail({ sender: null }))
    await flushPromises()

    await openField(wrapper, 'sender')
    // No menu until the person types.
    expect(wrapper.find('[data-testid="combo-menu"]').exists()).toBe(false)
    await typeInto(wrapper, '#edit-sender', 'ene')
    const options = wrapper.findAll('[data-testid="combo-option"]')
    expect(options.map((option) => option.text())).toEqual(['Eneco'])

    // Nothing is highlighted until an arrow key moves into the list.
    expect(wrapper.get('#edit-sender').attributes('aria-activedescendant')).toBeUndefined()
    await wrapper.get('#edit-sender').trigger('keydown', { key: 'ArrowDown' })
    await wrapper.get('#edit-sender').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledTimes(1)
    expect(updateDocument).toHaveBeenCalledWith(doc.id, { sender: 'Eneco' })
    expect(wrapper.find('#edit-sender').exists()).toBe(false)
  })

  it('Enter in Sender saves what was typed, not a suggestion nobody chose', async () => {
    vi.mocked(updateDocument).mockResolvedValue(makeDetail())
    const { wrapper, doc } = mountEditor(makeDetail({ sender: null }))
    await flushPromises()

    await openField(wrapper, 'sender')
    await typeInto(wrapper, '#edit-sender', 'Ene')
    await wrapper.get('#edit-sender').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(updateDocument).toHaveBeenCalledWith(doc.id, { sender: 'Ene' })
  })

  it('has no title row: the page heading is the title\'s one editor', async () => {
    const { wrapper } = mountEditor()
    await flushPromises()
    expect(wrapper.find('[data-testid="row-title"]').exists()).toBe(false)
    expect(wrapper.find('#edit-title').exists()).toBe(false)
  })
})
