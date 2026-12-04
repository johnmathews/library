import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import EmailTriagePanel from '../EmailTriagePanel.vue'
import { useAuthStore } from '@/stores/auth'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const KINDS = [{ slug: 'invoice', name: 'Invoice', document_count: 3 }]

describe('EmailTriagePanel (Household, Email triage tab)', () => {
const fetchMock = vi.fn()

beforeEach(() => {
  setActivePinia(createPinia())
  vi.stubGlobal('fetch', fetchMock)
  fetchMock.mockReset()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

  const baseTriage = {
    email_in_configured: true,
    poll_minutes: 10,
    held_folder: 'Library/Held',
    processed_folder: 'Library/Processed',
    hold: { enabled: true, below_substance: true, unknown_senders: true },
    allowlist: { configured: false, count: 0 },
    noise_filter: {
      enabled: true,
      tiny_image_max_bytes: 4096,
      tiny_image_max_edge_px: 64,
      decoration_max_bytes: 65536,
      decoration_max_edge_px: 384,
    },
    label: {
      enabled: true,
      active: true,
      model: 'claude-haiku-4-5',
      daily_budget_usd: 2,
      body_snippet_chars: 1000,
      prompt_version: 'email-label-v2',
    },
    body_substance: { min_words: 40, min_chars: 240 },
    imap_timeout_seconds: 60,
  }

  /** Route the triage endpoints to `triage`/`skips`; kinds and everything else as usual. */
  function stubTriageFetch(triage: unknown, skips: unknown = { recent_skips: [] }): void {
    fetchMock.mockImplementation((input: unknown) => {
      if (String(input) === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
      if (String(input) === '/api/settings/email-triage/recent-skips')
        return Promise.resolve(jsonResponse(skips))
      if (String(input) === '/api/settings/email-triage')
        return Promise.resolve(jsonResponse(triage))
      return Promise.resolve(jsonResponse({ dashboard_fields: ['kind'] }))
    })
  }

  async function mountAndOpenTab(triage: unknown, skips?: unknown) {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    stubTriageFetch(triage, skips)
    const wrapper = mount(EmailTriagePanel, { props: { active: true }, global: { stubs: { RouterLink: true } } })
    await flushPromises()
    return wrapper
  }

  it('loads the config lazily when the tab is first shown', async () => {
    const wrapper = await mountAndOpenTab(baseTriage)
    const triageCalls = fetchMock.mock.calls.filter(
      ([url]) => String(url) === '/api/settings/email-triage',
    )
    expect(triageCalls).toHaveLength(1)
    expect(wrapper.find('[data-testid="email-triage-config"]').exists()).toBe(true)
    // Showing the tab again does not refetch.
    await wrapper.setProps({ active: false })
    await wrapper.setProps({ active: true })
    await flushPromises()
    expect(
      fetchMock.mock.calls.filter(([url]) => String(url) === '/api/settings/email-triage'),
    ).toHaveLength(1)
  })

  it('renders the pipeline values, badges, and the held-emails link', async () => {
    const wrapper = await mountAndOpenTab(baseTriage)

    expect(wrapper.find('[data-testid="email-triage-hold-master"]').text()).toBe('Hold pipeline on')
    expect(wrapper.find('[data-testid="view-held-emails"]').attributes('to')).toBe('/held-emails')
    expect(wrapper.find('[data-testid="triage-poll-minutes"]').text()).toContain('10 min')
    expect(wrapper.find('[data-testid="triage-held-folder"]').text()).toBe('Library/Held')
    expect(wrapper.find('[data-testid="triage-processed-folder"]').text()).toBe('Library/Processed')
    expect(wrapper.find('[data-testid="triage-imap-timeout"]').text()).toContain('60 s')

    // Step 1: accept-all variant (no allowlist configured), hold badge ON.
    expect(wrapper.find('[data-testid="triage-allowlist-mode"]').text()).toContain('Accept all senders')
    expect(wrapper.find('[data-testid="triage-allowlist-hold-badge"]').text()).toBe('Unknown-sender hold on')
    // Step 2: noise gate ON with its tiny-image and decoration thresholds.
    expect(wrapper.find('[data-testid="triage-noise-badge"]').text()).toBe('On')
    expect(wrapper.find('[data-testid="triage-noise-thresholds"]').text()).toContain('4096 bytes')
    expect(wrapper.find('[data-testid="triage-noise-thresholds"]').text()).toContain('64 px')
    expect(wrapper.find('[data-testid="triage-decoration-thresholds"]').text()).toContain(
      '65536 bytes',
    )
    expect(wrapper.find('[data-testid="triage-decoration-thresholds"]').text()).toContain(
      '384 px',
    )
    expect(wrapper.find('[data-testid="triage-decoration-thresholds"]').text()).toContain(
      'at least two signals',
    )
    // Step 3: label pass active, with model / budget / prompt version + fail-open.
    expect(wrapper.find('[data-testid="triage-label-badge"]').text()).toBe('Active')
    expect(wrapper.find('[data-testid="triage-label-state"]').text()).toBe('Active')
    expect(wrapper.find('[data-testid="triage-label-model"]').text()).toBe('claude-haiku-4-5')
    expect(wrapper.find('[data-testid="triage-label-budget"]').text()).toBe('$2')
    expect(wrapper.find('[data-testid="triage-label-prompt-version"]').text()).toBe('email-label-v2')
    expect(wrapper.find('[data-testid="triage-label-failopen"]').text()).toContain('Fail-open')
    // Step 4: substance thresholds + hold badge.
    expect(wrapper.find('[data-testid="triage-substance-thresholds"]').text()).toContain('40 words')
    expect(wrapper.find('[data-testid="triage-substance-thresholds"]').text()).toContain('240 characters')
    expect(wrapper.find('[data-testid="triage-substance-badge"]').text()).toBe('Below-substance hold on')
    // Step 5 + footnote.
    expect(wrapper.find('[data-testid="triage-step-nothing"]').text()).toContain('held for review')
    expect(wrapper.find('[data-testid="email-triage-footnote"]').text()).toContain('email-triage.md')
  })

  it('shows the allowlist count and OFF badges when switches are disabled', async () => {
    const wrapper = await mountAndOpenTab({
      ...baseTriage,
      hold: { enabled: false, below_substance: false, unknown_senders: false },
      allowlist: { configured: true, count: 3 },
      noise_filter: { ...baseTriage.noise_filter, enabled: false },
    })

    expect(wrapper.find('[data-testid="email-triage-hold-master"]').text()).toBe('Hold pipeline off')
    expect(wrapper.find('[data-testid="triage-allowlist-mode"]').text()).toContain('3 allowed senders')
    expect(wrapper.find('[data-testid="triage-allowlist-hold-badge"]').text()).toBe('Unknown-sender hold off')
    expect(wrapper.find('[data-testid="triage-noise-badge"]').text()).toBe('Off')
    expect(wrapper.find('[data-testid="triage-substance-badge"]').text()).toBe('Below-substance hold off')
  })

  it('distinguishes label inactive-without-key from disabled-by-flag', async () => {
    const noKey = await mountAndOpenTab({
      ...baseTriage,
      label: { ...baseTriage.label, enabled: true, active: false },
    })
    expect(noKey.find('[data-testid="triage-label-badge"]').text()).toBe('Inactive')
    expect(noKey.find('[data-testid="triage-label-state"]').text()).toContain('no API key')

    const disabled = await mountAndOpenTab({
      ...baseTriage,
      label: { ...baseTriage.label, enabled: false, active: false },
    })
    expect(disabled.find('[data-testid="triage-label-state"]').text()).toContain('disabled by configuration')
  })

  it('shows the unconfigured empty state instead of the flow', async () => {
    const wrapper = await mountAndOpenTab({ ...baseTriage, email_in_configured: false })
    const empty = wrapper.find('[data-testid="email-triage-unconfigured"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('Email-in is not configured on this server')
    expect(wrapper.find('[data-testid="email-triage-config"]').exists()).toBe(false)
    // No email-in, no skip audit either.
    expect(wrapper.find('[data-testid="triage-recent-skips"]').exists()).toBe(false)
  })

  it('renders the recent skips with filename, reason, detail, and date', async () => {
    const wrapper = await mountAndOpenTab(baseTriage, {
      recent_skips: [
        {
          id: 7,
          message_id: '<m1@example.com>',
          subject: 'Fwd: invoice 42',
          from_address: 'alice@example.com',
          created_at: '2026-07-14T10:00:00Z',
          decisions: [
            {
              kind: 'attachment',
              filename: 'image001.png',
              reason: 'decoration_image',
              detail: 'filename, size and shape signals fired',
            },
          ],
        },
        {
          id: 6,
          message_id: null,
          subject: null,
          from_address: null,
          created_at: '2026-07-13T09:00:00Z',
          decisions: [
            { kind: 'attachment', filename: null, reason: 'tiny_image', detail: null },
          ],
        },
      ],
    })

    const card = wrapper.find('[data-testid="triage-recent-skips"]')
    expect(card.exists()).toBe(true)
    expect(wrapper.find('[data-testid="triage-recent-skips-empty"]').exists()).toBe(false)
    const row = wrapper.find('[data-testid="triage-skip-row-7"]')
    expect(row.text()).toContain('Fwd: invoice 42')
    expect(row.text()).toContain('alice@example.com')
    expect(row.text()).toContain('image001.png')
    expect(row.text()).toContain('decoration_image')
    expect(row.text()).toContain('filename, size and shape signals fired')
    expect(row.text()).toContain('2026') // the date renders
    // Null-safe fallbacks for a subject-less body skip.
    const fallback = wrapper.find('[data-testid="triage-skip-row-6"]')
    expect(fallback.text()).toContain('(no subject)')
    expect(fallback.text()).toContain('unknown sender')
    expect(fallback.text()).toContain('(attachment)') // unnamed part falls back to its kind
  })

  it('shows the recent-skips empty state when none are recorded', async () => {
    const wrapper = await mountAndOpenTab(baseTriage) // default stub: no skips
    const empty = wrapper.find('[data-testid="triage-recent-skips-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('No skipped items have been recorded yet')
    expect(wrapper.find('[data-testid="triage-recent-skips-list"]').exists()).toBe(false)
  })

  it('keeps the config visible when the recent skips fail to load', async () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    fetchMock.mockImplementation((input: unknown) => {
      if (String(input) === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
      if (String(input) === '/api/settings/email-triage/recent-skips')
        return Promise.resolve(jsonResponse({ detail: 'boom' }, 500))
      if (String(input) === '/api/settings/email-triage')
        return Promise.resolve(jsonResponse(baseTriage))
      return Promise.resolve(jsonResponse({ dashboard_fields: ['kind'] }))
    })
    const wrapper = mount(EmailTriagePanel, { props: { active: true }, global: { stubs: { RouterLink: true } } })
    await flushPromises()

    expect(wrapper.find('[data-testid="email-triage-config"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="triage-recent-skips-error"]').text()).toContain(
      'could not be loaded',
    )
  })

  it('shows an error when the config cannot be loaded', async () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    fetchMock.mockImplementation((input: unknown) => {
      if (String(input) === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
      if (String(input) === '/api/settings/email-triage')
        return Promise.resolve(jsonResponse({ detail: 'boom' }, 500))
      return Promise.resolve(jsonResponse({ dashboard_fields: ['kind'] }))
    })
    const wrapper = mount(EmailTriagePanel, { props: { active: true }, global: { stubs: { RouterLink: true } } })
    await flushPromises()
    expect(wrapper.find('[data-testid="email-triage-error"]').exists()).toBe(true)
  })
})
