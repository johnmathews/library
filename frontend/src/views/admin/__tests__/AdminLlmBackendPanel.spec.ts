import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AdminLlmBackendPanel from '../AdminLlmBackendPanel.vue'
import { useAuthStore } from '@/stores/auth'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const KINDS = [{ slug: 'invoice', name: 'Invoice', document_count: 3 }]

const BACKENDS = {
  surfaces: [
    {
      surface: 'ask',
      label: 'Ask',
      description: 'The question-answering tool loop.',
      backend: 'api',
      instance_backend: 'api',
      default: 'api',
      overridden: false,
      model: 'claude-opus-4-8',
    },
  ],
  credentials_status: 'healthy',
  credentials_detail: 'access token valid (5.0h), refresh token present',
  api_key_configured: true,
  editable: true,
  // The admin route answers the instance's view: no household, so null.
  subscription_allowed: null,
}

describe('AdminLlmBackendPanel (Admin, LLM backend tab)', () => {
  const fetchMock = vi.fn()

  /** Route each endpoint the tab touches; everything else falls through. */
  function routeFetch(overrides: Record<string, () => Response> = {}): void {
    fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      const key = `${method} ${url}`
      if (overrides[key]) return Promise.resolve(overrides[key]())
      if (url === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
      if (url === '/api/admin/llm-backends') return Promise.resolve(jsonResponse(BACKENDS))
      return Promise.resolve(jsonResponse({ dashboard_fields: ['kind'] }))
    })
  }

  async function openTab(isAdmin = true) {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: isAdmin,
      preferences: { dashboard_fields: ['kind'] },
    }
    const wrapper = mount(AdminLlmBackendPanel, { props: { active: true } })
    await flushPromises()
    return wrapper
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('does not fetch the backends until the tab is opened', async () => {
    routeFetch()
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: true,
      preferences: { dashboard_fields: ['kind'] },
    }
    mount(AdminLlmBackendPanel, { props: { active: false } })
    await flushPromises()

    // Instance config nobody looks at on most visits, and the payload runs a
    // credential check — so it must not ride along with every Settings visit.
    const urls = fetchMock.mock.calls.map((call) => String(call[0]))
    expect(urls).not.toContain('/api/admin/llm-backends')
  })

  it('reads the instance view from the operator\'s route, never the household\'s', async () => {
    routeFetch()
    await openTab()
    const urls = fetchMock.mock.calls.map((call) => String(call[0]))
    expect(urls).toContain('/api/admin/llm-backends')
    // The household's read blanks the host's credentials for everyone but the
    // operator, and answers a household's backend rather than the instance's.
    expect(urls).not.toContain('/api/settings/llm-backends')
  })

  it('shows the instance backend, not a household\'s, in each select', async () => {
    routeFetch({
      'GET /api/admin/llm-backends': () =>
        jsonResponse({ ...BACKENDS, surfaces: [{ ...BACKENDS.surfaces[0], backend: 'subscription', instance_backend: 'subscription' }] }),
    })
    const wrapper = await openTab()
    expect((wrapper.get('[data-testid="llm-backend-select-ask"]').element as HTMLSelectElement).value).toBe('subscription')
  })

  it('leaves the credential line out, without an error, when the answer has none', async () => {
    routeFetch({
      'GET /api/admin/llm-backends': () =>
        jsonResponse({ ...BACKENDS, credentials_status: null, credentials_detail: null }),
    })
    const wrapper = await openTab()
    expect(wrapper.find('[data-testid="llm-credentials-status"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-credentials-detail"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-backend-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-api-key-status"]').exists()).toBe(true)
  })

  it('renders a row per surface with its current backend', async () => {
    routeFetch()
    const wrapper = await openTab()

    const ask = wrapper.find('[data-testid="llm-surface-ask"]')
    expect(ask.exists()).toBe(true)
    expect(ask.text()).toContain('Ask')
    expect(
      (wrapper.find('[data-testid="llm-backend-select-ask"]').element as HTMLSelectElement).value,
    ).toBe('api')
  })

  it('shows credential status and never renders a key', async () => {
    routeFetch()
    const wrapper = await openTab()

    const badge = wrapper.find('[data-testid="llm-credentials-status"]')
    expect(badge.text()).toBe('Healthy')
    // The finished state is the whole point of a status badge — a bare grey
    // "Healthy" reads as "no information". A finished state is the neutral chip
    // with a check icon (brand spec §8 call 4). AppBadge takes `colour`, not
    // `variant`, and passing the wrong prop is silently ignored: that shipped,
    // and a text-only assertion did not catch it.
    expect(badge.find('svg').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-credentials-detail"]').text()).toContain('refresh token present')
    const keyBadge = wrapper.find('[data-testid="llm-api-key-status"]')
    expect(keyBadge.text()).toContain('Configured')
    expect(keyBadge.find('svg').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('sk-ant')
  })

  it('saves a backend change and reports it applied', async () => {
    const switched = {
      ...BACKENDS,
      surfaces: [{ ...BACKENDS.surfaces[0], backend: 'subscription', overridden: true }],
    }
    routeFetch({ 'PUT /api/settings/llm-backends/ask': () => jsonResponse(switched) })
    const wrapper = await openTab()

    const select = wrapper.find('[data-testid="llm-backend-select-ask"]')
    ;(select.element as HTMLSelectElement).value = 'subscription'
    await select.trigger('change')
    await flushPromises()

    expect(wrapper.find('[data-testid="llm-backend-saved"]').exists()).toBe(true)
    expect(
      (wrapper.find('[data-testid="llm-backend-select-ask"]').element as HTMLSelectElement).value,
    ).toBe('subscription')
    // Plain wording, and the reset button names the value it reverts to — the
    // old badge restated the same fact in jargon ("Overridden (deployed
    // default: api)") right next to the button that already implied it.
    expect(wrapper.find('[data-testid="llm-overridden-ask"]').text()).toBe('Changed here')
    expect(wrapper.find('[data-testid="llm-reset-ask"]').text()).toBe('Reset to Metered API')
  })

  it('surfaces the server reason when a change is refused', async () => {
    // A 409 carries the one actionable detail — what to run on the host. A
    // generic "could not be saved" would throw that away.
    routeFetch({
      'PUT /api/settings/llm-backends/ask': () =>
        jsonResponse(
          { detail: 'the Claude subscription is not usable: no credentials — run `claude auth login` on the host' },
          409,
        ),
    })
    const wrapper = await openTab()

    const select = wrapper.find('[data-testid="llm-backend-select-ask"]')
    ;(select.element as HTMLSelectElement).value = 'subscription'
    await select.trigger('change')
    await flushPromises()

    expect(wrapper.find('[data-testid="llm-backend-error"]').text()).toContain('claude auth login')
    expect(wrapper.find('[data-testid="llm-backend-saved"]').exists()).toBe(false)
  })

  it('reverts the control to the stored value after a refusal', async () => {
    // Otherwise the select keeps showing the rejected choice and the page lies
    // about what the server is doing.
    routeFetch({
      'PUT /api/settings/llm-backends/ask': () => jsonResponse({ detail: 'nope' }, 409),
    })
    const wrapper = await openTab()

    const select = wrapper.find('[data-testid="llm-backend-select-ask"]')
    ;(select.element as HTMLSelectElement).value = 'subscription'
    await select.trigger('change')
    await flushPromises()

    expect(
      (wrapper.find('[data-testid="llm-backend-select-ask"]').element as HTMLSelectElement).value,
    ).toBe('api')
  })

  it('is read-only for a non-admin', async () => {
    routeFetch({
      'GET /api/admin/llm-backends': () => jsonResponse({ ...BACKENDS, editable: false }),
    })
    const wrapper = await openTab(false)

    expect(
      (wrapper.find('[data-testid="llm-backend-select-ask"]').element as HTMLSelectElement).disabled,
    ).toBe(true)
    expect(wrapper.find('[data-testid="llm-readonly-note"]').exists()).toBe(true)
    // No reset affordance a non-admin could not actually use.
    expect(wrapper.find('[data-testid="llm-reset-ask"]').exists()).toBe(false)
  })

  it('offers a reset only for an overridden surface', async () => {
    const overridden = {
      ...BACKENDS,
      surfaces: [{ ...BACKENDS.surfaces[0], backend: 'subscription', overridden: true }],
    }
    routeFetch({
      'GET /api/admin/llm-backends': () => jsonResponse(overridden),
      'DELETE /api/settings/llm-backends/ask': () => jsonResponse(BACKENDS),
    })
    const wrapper = await openTab()

    await wrapper.find('[data-testid="llm-reset-ask"]').trigger('click')
    await flushPromises()

    expect(
      (wrapper.find('[data-testid="llm-backend-select-ask"]').element as HTMLSelectElement).value,
    ).toBe('api')
    expect(wrapper.find('[data-testid="llm-overridden-ask"]').exists()).toBe(false)
  })

  it('reports a load failure instead of rendering an empty tab', async () => {
    routeFetch({
      'GET /api/admin/llm-backends': () => jsonResponse({ detail: 'boom' }, 500),
    })
    const wrapper = await openTab()

    expect(wrapper.find('[data-testid="llm-backend-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-surfaces"]').exists()).toBe(false)
  })

  it('colours the credential badge by severity, not just by text', async () => {
    routeFetch({
      'GET /api/admin/llm-backends': () =>
        jsonResponse({
          ...BACKENDS,
          credentials_status: 'unhealthy',
          credentials_detail: 'refresh token rejected — run `claude auth login --claudeai`',
        }),
    })
    const wrapper = await openTab()

    const badge = wrapper.find('[data-testid="llm-credentials-status"]')
    expect(badge.text()).toBe('Unhealthy')
    expect(badge.classes().join(' ')).toMatch(/error-ink/)
    expect(badge.find('svg').exists()).toBe(false)
  })
})
