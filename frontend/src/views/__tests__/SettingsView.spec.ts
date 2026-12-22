import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import SettingsView from '../SettingsView.vue'
import { useAuthStore } from '@/stores/auth'
import { DEFAULT_KIND_COLORS, NEUTRAL_KIND_COLOR } from '@/api/settings'
import { usePageTitle } from '@/composables/usePageTitle'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

// Kinds are loaded on mount for the "Document type colours" editor. Routing this
// URL separately keeps the mount fetch from consuming a test's single mutation
// response (a Response body can only be read once).
const KINDS = [
  { slug: 'invoice', name: 'Invoice', document_count: 3 },
  { slug: 'receipt', name: 'Receipt', document_count: 1 },
  { slug: 'other', name: 'Other', document_count: 5 },
]

describe('SettingsView', () => {
  const fetchMock = vi.fn()

  /** Route GET /api/kinds to a fresh array; every other call to a fresh `body`. */
  function stubFetch(body: unknown, status = 200): void {
    fetchMock.mockImplementation((input: unknown) => {
      if (String(input) === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
      return Promise.resolve(jsonResponse(body, status))
    })
  }
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })

  it('claims the page title for the app bar', () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    stubFetch({ dashboard_fields: ['kind'] })
    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    // The page title is claimed for the app bar rather than rendered in the
    // view — see composables/usePageTitle.ts.
    expect(wrapper.find('h1').exists()).toBe(false)
    expect(usePageTitle().pageTitle.value).toBe('Settings')
  })

  describe('for a demo account', () => {
    const TABS = [
      'tab-account-btn',
      'tab-dashboard-btn',
      'tab-appearance-btn',
      'tab-ask-btn',
      'tab-notifications-btn',
      'tab-connected-apps-btn',
    ]
    const tabIds = (w: ReturnType<typeof mount>) =>
      w.findAll('[role="tab"]').map((t) => t.attributes('data-testid'))

    function mountFor(isDemo: boolean, role: 'viewer' | 'member' = 'viewer') {
      useAuthStore().user = {
        id: 1,
        username: 'a',
        display_name: 'A',
        is_admin: false,
        is_demo: isDemo,
        active_household: { id: 1, name: 'Home', role },
        preferences: { dashboard_fields: ['kind'] },
      }
      stubFetch({ dashboard_fields: ['kind'] })
      return mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    }

    it('shows no Notifications or Connected apps tab, nor their panels', () => {
      const w = mountFor(true)
      expect(tabIds(w)).toEqual(['tab-account-btn', 'tab-dashboard-btn', 'tab-appearance-btn', 'tab-ask-btn'])
      expect(w.find('#settings-panel-notifications').exists()).toBe(false)
      expect(w.find('#settings-panel-connected-apps').exists()).toBe(false)
    })

    it('still shows a viewer who is not a demo account every tab', () => {
      const w = mountFor(false)
      expect(tabIds(w)).toEqual(TABS)
      expect(w.find('#settings-panel-notifications').exists()).toBe(true)
      expect(w.find('#settings-panel-connected-apps').exists()).toBe(true)
    })
  })

  it('uses the shared PageHeader, which renders no band of its own for a bare title', () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    stubFetch({ dashboard_fields: ['kind'] })
    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    // Settings passes a title and nothing else, so PageHeader renders nothing
    // — an empty mb-6 band above the tabs is exactly what moving the title out
    // was meant to reclaim.
    expect(wrapper.find('[data-testid="page-header"]').exists()).toBe(false)
    expect(usePageTitle().pageTitle.value).toBe('Settings')
  })

  it('does not cap the page width on the view root', () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    stubFetch({ dashboard_fields: ['kind'] })
    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    const root = wrapper.find('#settings-page')
    expect(root.exists()).toBe(true)
    const rootClasses = root.classes()
    expect(rootClasses.some((cls) => cls.startsWith('max-w-'))).toBe(false)
  })

  it('does not cap the settings cards width (shell owns width)', () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    stubFetch({ dashboard_fields: ['kind'] })
    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    for (const id of ['#settings-card-dashboard-fields', '#settings-card-notifications']) {
      const card = wrapper.find(id)
      expect(card.exists()).toBe(true)
      expect(card.classes().some((cls) => cls.startsWith('max-w-'))).toBe(false)
    }
  })

  it('switches between tabs', async () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    stubFetch({ dashboard_fields: ['kind'] })
    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })

    // Account is the first tab and opens by default (mockup 261203-account-pages, 3A).
    const tabs = wrapper.findAll('[role="tab"]').map((t) => t.text())
    expect(tabs).toEqual(['Account', 'Dashboard', 'Appearance', 'Ask', 'Notifications', 'Connected apps'])
    expect(wrapper.find('[data-testid="tab-account-btn"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.find('[data-testid="tab-account"]').isVisible()).toBe(true)
    expect(wrapper.find('[data-testid="tab-dashboard"]').isVisible()).toBe(false)

    await wrapper.find('[data-testid="tab-dashboard-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="tab-dashboard-btn"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.find('[data-testid="tab-account-btn"]').attributes('aria-selected')).toBe('false')

    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="tab-appearance-btn"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.find('[data-testid="tab-dashboard-btn"]').attributes('aria-selected')).toBe('false')

    await wrapper.find('[data-testid="tab-notifications-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="tab-notifications-btn"]').attributes('aria-selected')).toBe('true')
  })

  it('saves the selected fields and shows a confirmation', async () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    stubFetch({ dashboard_fields: ['kind', 'tags'] })

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    // Loads current prefs: 'kind' arrives pre-checked from the store.
    expect(
      (wrapper.find('input.form-checkbox[value="kind"]').element as HTMLInputElement).checked,
    ).toBe(true)
    await wrapper.find('input.form-checkbox[value="tags"]').setValue(true)
    await wrapper.find('[data-testid="dashboard-fields-form"]').trigger('submit.prevent')
    await flushPromises()

    const [url, init] = fetchMock.mock.calls.at(-1)!
    expect(String(url)).toBe('/api/settings')
    expect(init.method).toBe('PUT')
    expect(wrapper.find('[data-testid="settings-saved"]').exists()).toBe(true)
    expect(auth.dashboardFields).toEqual(['kind', 'tags'])
  })

  it('shows an error and leaves prefs unchanged on save failure', async () => {
    const auth = useAuthStore()
    auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
    stubFetch({ detail: 'boom' }, 500)

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="dashboard-fields-form"]').trigger('submit.prevent')
    await flushPromises()

    expect(wrapper.find('[data-testid="settings-error"]').exists()).toBe(true)
    expect(auth.dashboardFields).toEqual(['kind'])
  })

  it('selecting a background tone in the Appearance tab saves and applies it', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: { dashboard_fields: ['kind'], background_tone: 'neutral' },
    }
    stubFetch({ dashboard_fields: ['kind'], background_tone: 'slate' })

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    // Default tone is selected to start.
    expect(wrapper.find('[data-testid="tone-neutral"]').attributes('aria-checked')).toBe('true')

    await wrapper.find('[data-testid="tone-slate"]').trigger('click')
    await flushPromises()

    const [url, init] = fetchMock.mock.calls.at(-1)!
    expect(String(url)).toBe('/api/settings/appearance')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body)).toEqual({
      background_tone: 'slate',
      tile_preview: 'full_width',
      dock_position: 'top-right',
      phone_columns: 2,
      hide_summary_mobile: false,
    })
    expect(wrapper.find('[data-testid="tone-slate"]').attributes('aria-checked')).toBe('true')
    expect(auth.backgroundTone).toBe('slate')
  })

  it('selecting a tile preview in the Appearance tab saves and applies it', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: { dashboard_fields: ['kind'], background_tone: 'neutral', tile_preview: 'full_width' },
    }
    stubFetch({ dashboard_fields: ['kind'], background_tone: 'neutral', tile_preview: 'whole_page' })

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="tile-full_width"]').attributes('aria-checked')).toBe('true')

    await wrapper.find('[data-testid="tile-whole_page"]').trigger('click')
    await flushPromises()

    const [url, init] = fetchMock.mock.calls.at(-1)!
    expect(String(url)).toBe('/api/settings/appearance')
    expect(JSON.parse(init.body)).toEqual({
      background_tone: 'neutral',
      tile_preview: 'whole_page',
      dock_position: 'top-right',
      phone_columns: 2,
      hide_summary_mobile: false,
    })
    expect(wrapper.find('[data-testid="tile-whole_page"]').attributes('aria-checked')).toBe('true')
    expect(auth.tilePreview).toBe('whole_page')
  })

  it('reverts the tone and shows an error when the appearance save fails', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: { dashboard_fields: ['kind'], background_tone: 'neutral' },
    }
    stubFetch({ detail: 'boom' }, 500)

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    await wrapper.find('[data-testid="tone-mist"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="appearance-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="tone-neutral"]').attributes('aria-checked')).toBe('true')
    expect(auth.backgroundTone).toBe('neutral')
  })

  it('saves the chosen dock position optimistically', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: {
        dashboard_fields: ['kind'],
        background_tone: 'neutral',
        tile_preview: 'full_width',
        dock_position: 'top-right',
      },
    }
    stubFetch({
      dashboard_fields: ['kind'],
      background_tone: 'neutral',
      tile_preview: 'full_width',
      dock_position: 'bottom-left',
    })

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="dock-position-top-right"]').attributes('aria-checked')).toBe('true')

    await wrapper.find('[data-testid="dock-position-bottom-left"]').trigger('click')
    // Optimistic: the store updates before the round-trip resolves.
    expect(auth.dockPosition).toBe('bottom-left')
    await flushPromises()

    const [url, init] = fetchMock.mock.calls.at(-1)!
    expect(String(url)).toBe('/api/settings/appearance')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body)).toEqual({
      background_tone: 'neutral',
      tile_preview: 'full_width',
      dock_position: 'bottom-left',
      phone_columns: 2,
      hide_summary_mobile: false,
    })
    expect(wrapper.find('[data-testid="dock-position-bottom-left"]').attributes('aria-checked')).toBe('true')
    expect(auth.dockPosition).toBe('bottom-left')
  })

  it('reverts the dock position and shows an error when the appearance save fails', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: {
        dashboard_fields: ['kind'],
        background_tone: 'neutral',
        tile_preview: 'full_width',
        dock_position: 'top-right',
      },
    }
    stubFetch({ detail: 'boom' }, 500)

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    await wrapper.find('[data-testid="dock-position-bottom-right"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="appearance-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="dock-position-top-right"]').attributes('aria-checked')).toBe('true')
    expect(auth.dockPosition).toBe('top-right')
  })

  it('persists a phone-columns choice via the appearance endpoint', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: {
        dashboard_fields: ['kind'],
        background_tone: 'neutral',
        tile_preview: 'full_width',
        dock_position: 'top-right',
        phone_columns: 2,
      },
    }
    stubFetch({
      dashboard_fields: ['kind'],
      background_tone: 'neutral',
      tile_preview: 'full_width',
      dock_position: 'top-right',
      phone_columns: 3,
    })

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="phone-columns-2"]').attributes('aria-checked')).toBe('true')

    await wrapper.find('[data-testid="phone-columns-3"]').trigger('click')
    // Optimistic: the store updates before the round-trip resolves.
    expect(auth.phoneColumns).toBe(3)
    await flushPromises()

    const [url, init] = fetchMock.mock.calls.at(-1)!
    expect(String(url)).toBe('/api/settings/appearance')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body)).toEqual({
      background_tone: 'neutral',
      tile_preview: 'full_width',
      dock_position: 'top-right',
      phone_columns: 3,
      hide_summary_mobile: false,
    })
    expect(wrapper.find('[data-testid="phone-columns-3"]').attributes('aria-checked')).toBe('true')
    expect(auth.phoneColumns).toBe(3)
  })

  it('reverts the phone-columns choice and shows an error when the appearance save fails', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: {
        dashboard_fields: ['kind'],
        background_tone: 'neutral',
        tile_preview: 'full_width',
        dock_position: 'top-right',
        phone_columns: 2,
      },
    }
    stubFetch({ detail: 'boom' }, 500)

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    await wrapper.find('[data-testid="phone-columns-3"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="appearance-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="phone-columns-2"]').attributes('aria-checked')).toBe('true')
    expect(auth.phoneColumns).toBe(2)
  })

  it('persists the hide-tile-description-on-mobile toggle via the appearance endpoint', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: {
        dashboard_fields: ['kind'],
        background_tone: 'neutral',
        tile_preview: 'full_width',
        dock_position: 'top-right',
        phone_columns: 2,
        hide_summary_mobile: false,
      },
    }
    stubFetch({
      dashboard_fields: ['kind'],
      background_tone: 'neutral',
      tile_preview: 'full_width',
      dock_position: 'top-right',
      phone_columns: 2,
      hide_summary_mobile: true,
    })

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    const toggle = wrapper.find('[data-testid="hide-summary-mobile"]')
    expect((toggle.element as HTMLInputElement).checked).toBe(false)

    await toggle.setValue(true)
    // Optimistic: the store updates before the round-trip resolves.
    expect(auth.hideSummaryMobile).toBe(true)
    await flushPromises()

    const [url, init] = fetchMock.mock.calls.at(-1)!
    expect(String(url)).toBe('/api/settings/appearance')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body)).toEqual({
      background_tone: 'neutral',
      tile_preview: 'full_width',
      dock_position: 'top-right',
      phone_columns: 2,
      hide_summary_mobile: true,
    })
    expect(auth.hideSummaryMobile).toBe(true)
  })

  it('reverts the hide-summary-mobile toggle and shows an error when the appearance save fails', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'a',
      display_name: 'A',
      is_admin: false,
      preferences: {
        dashboard_fields: ['kind'],
        background_tone: 'neutral',
        tile_preview: 'full_width',
        dock_position: 'top-right',
        phone_columns: 2,
        hide_summary_mobile: false,
      },
    }
    stubFetch({ detail: 'boom' }, 500)

    const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
    await wrapper.find('[data-testid="tab-appearance-btn"]').trigger('click')
    await wrapper.find('[data-testid="hide-summary-mobile"]').setValue(true)
    await flushPromises()

    expect(wrapper.find('[data-testid="appearance-error"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="hide-summary-mobile"]').element as HTMLInputElement).checked).toBe(false)
    expect(auth.hideSummaryMobile).toBe(false)
  })

  describe('Ask tab (About you)', () => {
    function mountWithProfile(profile: string) {
      const auth = useAuthStore()
      auth.user = {
        id: 1,
        username: 'a',
        display_name: 'A',
        is_admin: false,
        preferences: { dashboard_fields: ['kind'], ask_profile: profile },
      }
      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      return { auth, wrapper }
    }

    it('prefills the About-you text from the stored profile and saves it with an explicit Save', async () => {
      stubFetch({ dashboard_fields: ['kind'], ask_profile: 'The Volvo is the family car.' })
      const { auth, wrapper } = mountWithProfile('Old notes')
      await wrapper.find('[data-testid="tab-ask-btn"]').trigger('click')

      const textarea = wrapper.find('[data-testid="ask-profile"]')
      expect((textarea.element as HTMLTextAreaElement).value).toBe('Old notes')

      await textarea.setValue('The Volvo is the family car.')
      // Typing alone must not save: this is free text, not a toggle.
      expect(fetchMock.mock.calls.some(([url]) => String(url) === '/api/settings/ask-profile')).toBe(false)

      await wrapper.find('[data-testid="ask-profile-form"]').trigger('submit')
      await flushPromises()

      const [url, init] = fetchMock.mock.calls.at(-1)!
      expect(String(url)).toBe('/api/settings/ask-profile')
      expect(init.method).toBe('PUT')
      expect(JSON.parse(init.body)).toEqual({ ask_profile: 'The Volvo is the family car.' })
      expect(wrapper.find('[data-testid="ask-profile-saved"]').exists()).toBe(true)
      expect(auth.askProfile).toBe('The Volvo is the family car.')
    })

    it('shows an error and keeps the typed text when the save fails', async () => {
      stubFetch({ detail: 'boom' }, 500)
      const { auth, wrapper } = mountWithProfile('Old notes')
      await wrapper.find('[data-testid="tab-ask-btn"]').trigger('click')

      await wrapper.find('[data-testid="ask-profile"]').setValue('Typed but unsaved')
      await wrapper.find('[data-testid="ask-profile-form"]').trigger('submit')
      await flushPromises()

      expect(wrapper.find('[data-testid="ask-profile-error"]').exists()).toBe(true)
      expect((wrapper.find('[data-testid="ask-profile"]').element as HTMLTextAreaElement).value).toBe(
        'Typed but unsaved',
      )
      expect(auth.askProfile).toBe('Old notes')
    })
  })

  describe('Notifications tab', () => {
    const emptyNotifications = {
      enabled: false,
      pushover_app_token_set: false,
      pushover_user_key_set: false,
      pushover_device: null,
      events: [],
      include_image: false,
      email_forward_addresses: [],
    }

    it('saves notification settings and shows the success banner', async () => {
      const auth = useAuthStore()
      auth.user = {
        id: 1,
        username: 'a',
        display_name: 'A',
        is_admin: false,
        preferences: { dashboard_fields: ['kind'], notifications: { ...emptyNotifications } },
      }
      stubFetch({
          dashboard_fields: ['kind'],
          notifications: {
            ...emptyNotifications,
            enabled: true,
            pushover_app_token_set: true,
            pushover_user_key_set: true,
            events: ['document_success'],
            email_forward_addresses: ['me@example.com'],
          },
        })

      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await wrapper.find('[data-testid="tab-notifications-btn"]').trigger('click')

      await wrapper.find('[data-testid="notifications-enabled"]').setValue(true)
      await wrapper.find('#pushover-app-token').setValue('token-123')
      await wrapper.find('#pushover-user-key').setValue('user-456')
      await wrapper.find('input.form-checkbox[value="document_success"]').setValue(true)
      await wrapper.find('#email-forward-addresses').setValue('Me@Example.com\n\n')
      await wrapper.find('#settings-card-notifications form').trigger('submit.prevent')
      await flushPromises()

      const [url, init] = fetchMock.mock.calls.at(-1)!
      expect(String(url)).toBe('/api/settings/notifications')
      expect(init.method).toBe('PUT')
      const body = JSON.parse(init.body)
      expect(body.enabled).toBe(true)
      expect(body.pushover_app_token).toBe('token-123')
      expect(body.pushover_user_key).toBe('user-456')
      expect(body.events).toEqual(['document_success'])
      // Empty lines are trimmed client-side; lowercasing is left to the server.
      expect(body.email_forward_addresses).toEqual(['Me@Example.com'])

      expect(wrapper.find('[data-testid="notifications-saved"]').exists()).toBe(true)
      expect(auth.notificationSettings.enabled).toBe(true)
    })

    it('leaves the first-page picture off until ticked, then saves it', async () => {
      const auth = useAuthStore()
      auth.user = {
        id: 1,
        username: 'a',
        display_name: 'A',
        is_admin: false,
        preferences: { dashboard_fields: ['kind'], notifications: { ...emptyNotifications } },
      }
      stubFetch({
        dashboard_fields: ['kind'],
        notifications: { ...emptyNotifications, include_image: true },
      })
      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await wrapper.find('[data-testid="tab-notifications-btn"]').trigger('click')
      const checkbox = wrapper.find('[data-testid="notifications-include-image"]')
      expect((checkbox.element as HTMLInputElement).checked).toBe(false)

      await checkbox.setValue(true)
      await wrapper.find('#settings-card-notifications form').trigger('submit.prevent')
      await flushPromises()

      const [, init] = fetchMock.mock.calls.at(-1)!
      expect(JSON.parse(init.body).include_image).toBe(true)
      expect((checkbox.element as HTMLInputElement).checked).toBe(true)
    })

    it('surfaces the 422 detail message on save failure', async () => {
      const auth = useAuthStore()
      auth.user = {
        id: 1,
        username: 'a',
        display_name: 'A',
        is_admin: false,
        preferences: { dashboard_fields: ['kind'], notifications: { ...emptyNotifications } },
      }
      stubFetch({ detail: 'Pushover rejected the credentials' }, 422)

      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await wrapper.find('[data-testid="tab-notifications-btn"]').trigger('click')
      await wrapper.find('[data-testid="notifications-enabled"]').setValue(true)
      await wrapper.find('#settings-card-notifications form').trigger('submit.prevent')
      await flushPromises()

      const errorEl = wrapper.find('[data-testid="notifications-error"]')
      expect(errorEl.exists()).toBe(true)
      expect(errorEl.text()).toContain('Pushover rejected the credentials')
    })

    it('shows stored credentials as configured without exposing the value', async () => {
      const auth = useAuthStore()
      auth.user = {
        id: 1,
        username: 'a',
        display_name: 'A',
        is_admin: false,
        preferences: {
          dashboard_fields: ['kind'],
          notifications: {
            ...emptyNotifications,
            enabled: true,
            pushover_app_token_set: true,
            pushover_user_key_set: true,
          },
        },
      }
      stubFetch({ dashboard_fields: ['kind'] })

      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await wrapper.find('[data-testid="tab-notifications-btn"]').trigger('click')

      const tokenInput = wrapper.find('#pushover-app-token').element as HTMLInputElement
      const keyInput = wrapper.find('#pushover-user-key').element as HTMLInputElement
      // The secret is never returned, so the entry fields stay blank...
      expect(tokenInput.value).toBe('')
      expect(keyInput.value).toBe('')
      // ...but a masked placeholder shows a value is already stored (instead
      // of an empty box), and the hint explains how to replace/keep it.
      expect(tokenInput.placeholder).toContain('•')
      expect(keyInput.placeholder).toContain('•')
      expect(wrapper.find('#pushover-app-token-hint').text()).toContain('leave blank to keep')
      expect(wrapper.find('#pushover-user-key-hint').text()).toContain('leave blank to keep')
    })

    it('eye toggle reveals what the user types in the secret fields', async () => {
      const auth = useAuthStore()
      auth.user = {
        id: 1,
        username: 'a',
        display_name: 'A',
        is_admin: false,
        preferences: {
          dashboard_fields: ['kind'],
          notifications: { ...emptyNotifications, pushover_app_token_set: true },
        },
      }
      stubFetch({ dashboard_fields: ['kind'] })

      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await wrapper.find('[data-testid="tab-notifications-btn"]').trigger('click')

      const tokenInput = wrapper.find('#pushover-app-token').element as HTMLInputElement
      // Starts hidden (password), toggles to visible (text) and back.
      expect(tokenInput.type).toBe('password')
      await wrapper.find('[data-testid="pushover-app-token-reveal"]').trigger('click')
      expect(tokenInput.type).toBe('text')
      await wrapper.find('[data-testid="pushover-app-token-reveal"]').trigger('click')
      expect(tokenInput.type).toBe('password')
    })
  })

  describe('Connected apps tab', () => {
    const GRANTS = [
      {
        id: 11,
        client_id: 'client-claude',
        client_name: 'Claude',
        created_at: '2026-11-01T09:30:00Z',
        last_used_at: '2026-11-03T18:05:00Z',
      },
      {
        id: 12,
        client_id: 'client-unnamed',
        client_name: null,
        created_at: '2026-11-02T10:00:00Z',
        last_used_at: null,
      },
    ]

    type Handler = () => Promise<Response> | Response

    /** Route by method + path; kinds and anything else answer as on mount. */
    function stubGrants(handlers: Record<string, Handler>): void {
      fetchMock.mockImplementation((input: unknown, init?: RequestInit) => {
        const url = String(input)
        if (url === '/api/kinds') return Promise.resolve(jsonResponse(KINDS))
        const handler = handlers[`${init?.method ?? 'GET'} ${url}`]
        if (handler) return Promise.resolve(handler())
        return Promise.resolve(jsonResponse({ dashboard_fields: ['kind'] }))
      })
    }

    function callsTo(key: string): number {
      return fetchMock.mock.calls.filter(
        ([url, init]) => `${(init as RequestInit | undefined)?.method ?? 'GET'} ${String(url)}` === key,
      ).length
    }

    async function mountAndOpen(handlers: Record<string, Handler>) {
      const auth = useAuthStore()
      auth.user = { id: 1, username: 'a', display_name: 'A', is_admin: false, preferences: { dashboard_fields: ['kind'] } }
      stubGrants(handlers)
      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      // Nothing is fetched until the tab is opened.
      expect(callsTo('GET /api/oauth/grants')).toBe(0)
      await wrapper.find('[data-testid="tab-connected-apps-btn"]').trigger('click')
      await flushPromises()
      return wrapper
    }

    it('lists connected apps with when they connected and were last used', async () => {
      const wrapper = await mountAndOpen({ 'GET /api/oauth/grants': () => jsonResponse(GRANTS) })

      expect(callsTo('GET /api/oauth/grants')).toBe(1)
      const first = wrapper.find('[data-testid="connected-app-11"]')
      expect(first.text()).toContain('Claude')
      expect(first.text()).toContain('1 November 2026')
      expect(first.text()).toContain('3 November 2026')
      const second = wrapper.find('[data-testid="connected-app-12"]')
      expect(second.text()).toContain('Unnamed app')
      expect(second.text()).toContain('Not used yet')
    })

    it('shows an empty state when no app is connected', async () => {
      const wrapper = await mountAndOpen({ 'GET /api/oauth/grants': () => jsonResponse([]) })
      expect(wrapper.find('[data-testid="connected-apps-empty"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="connected-apps-list"]').exists()).toBe(false)
    })

    it('revokes an app after an inline confirmation, without a browser dialog', async () => {
      const confirmSpy = vi.spyOn(window, 'confirm')
      const wrapper = await mountAndOpen({
        'GET /api/oauth/grants': () => jsonResponse(GRANTS),
        'DELETE /api/oauth/grants/11': () => new Response(null, { status: 204 }),
      })

      await wrapper.find('[data-testid="connected-app-revoke-11"]').trigger('click')
      // First click only asks; nothing is deleted yet.
      expect(callsTo('DELETE /api/oauth/grants/11')).toBe(0)
      const confirmRow = wrapper.find('[data-testid="connected-app-confirm-11"]')
      expect(confirmRow.text()).toContain('Claude')

      await wrapper.find('[data-testid="connected-app-confirm-revoke-11"]').trigger('click')
      await flushPromises()

      expect(confirmSpy).not.toHaveBeenCalled()
      expect(callsTo('DELETE /api/oauth/grants/11')).toBe(1)
      const [, init] = fetchMock.mock.calls.find(([url, i]) =>
        String(url) === '/api/oauth/grants/11' && (i as RequestInit).method === 'DELETE',
      )!
      expect((init as RequestInit).method).toBe('DELETE')
      expect(wrapper.find('[data-testid="connected-app-11"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="connected-app-12"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="connected-apps-revoked"]').text()).toContain('Claude')
    })

    it('cancelling the confirmation keeps the app and sends nothing', async () => {
      const wrapper = await mountAndOpen({ 'GET /api/oauth/grants': () => jsonResponse(GRANTS) })

      await wrapper.find('[data-testid="connected-app-revoke-11"]').trigger('click')
      await wrapper.find('[data-testid="connected-app-cancel-11"]').trigger('click')

      expect(wrapper.find('[data-testid="connected-app-confirm-11"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="connected-app-11"]').exists()).toBe(true)
      expect(callsTo('DELETE /api/oauth/grants/11')).toBe(0)
    })

    it('a failed revoke keeps the app listed and says so', async () => {
      const wrapper = await mountAndOpen({
        'GET /api/oauth/grants': () => jsonResponse(GRANTS),
        'DELETE /api/oauth/grants/11': () => jsonResponse({ detail: 'boom' }, 500),
      })

      await wrapper.find('[data-testid="connected-app-revoke-11"]').trigger('click')
      await wrapper.find('[data-testid="connected-app-confirm-revoke-11"]').trigger('click')
      await flushPromises()

      expect(wrapper.find('[data-testid="connected-app-11"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="connected-apps-error"]').exists()).toBe(true)
    })

    it('explains, instead of listing, when OAuth is off on the server (404)', async () => {
      const wrapper = await mountAndOpen({
        'GET /api/oauth/grants': () => jsonResponse({ detail: 'OAuth is not enabled' }, 404),
      })
      expect(wrapper.find('[data-testid="connected-apps-off"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="connected-apps-error"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="connected-apps-empty"]').exists()).toBe(false)
    })

    it('shows a load error with a retry for any other failure', async () => {
      let fail = true
      const wrapper = await mountAndOpen({
        'GET /api/oauth/grants': () => (fail ? jsonResponse({ detail: 'boom' }, 500) : jsonResponse(GRANTS)),
      })
      expect(wrapper.find('[data-testid="connected-apps-error"]').exists()).toBe(true)

      fail = false
      await wrapper.find('[data-testid="connected-apps-retry"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="connected-app-11"]').exists()).toBe(true)
    })
  })

  describe('Document type colours', () => {
    function seedUser(kindColors: Record<string, string> = {}): ReturnType<typeof useAuthStore> {
      const auth = useAuthStore()
      auth.user = {
        id: 1,
        username: 'a',
        display_name: 'A',
        is_admin: false,
        preferences: { dashboard_fields: ['kind'], kind_colors: kindColors },
      }
      return auth
    }

    it('lists kinds most-used first, seeded with default/neutral colours', async () => {
      seedUser()
      stubFetch({ dashboard_fields: ['kind'] })
      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await flushPromises() // let the kinds load resolve

      const rows = wrapper.findAll('[data-testid^="kind-color-row-"]')
      expect(rows.map((r) => r.attributes('data-testid'))).toEqual([
        'kind-color-row-other', // 5 docs
        'kind-color-row-invoice', // 3 docs
        'kind-color-row-receipt', // 1 doc
      ])
      // invoice picker seeded to its built-in default; 'other' is neutral.
      const invoiceInput = wrapper.find('[data-testid="kind-color-input-invoice"]')
        .element as HTMLInputElement
      const otherInput = wrapper.find('[data-testid="kind-color-input-other"]')
        .element as HTMLInputElement
      expect(invoiceInput.value).toBe(DEFAULT_KIND_COLORS.invoice)
      expect(otherInput.value).toBe(NEUTRAL_KIND_COLOR)
      // Nothing customised yet: the per-kind Default + Reset all are disabled.
      expect(
        wrapper.find('[data-testid="kind-color-reset-invoice"]').attributes('disabled'),
      ).toBeDefined()
      expect(
        wrapper.find('[data-testid="kind-colors-reset-all"]').attributes('disabled'),
      ).toBeDefined()
    })

    it('saves a picked suggested colour and enables the reset controls', async () => {
      const auth = seedUser()
      stubFetch({ dashboard_fields: ['kind'], kind_colors: { invoice: '#9333ea' } })
      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await flushPromises()

      const invoiceRow = wrapper.find('[data-testid="kind-color-row-invoice"]')
      await invoiceRow.find('button[title="Purple"]').trigger('click')
      await flushPromises()

      const [url, init] = fetchMock.mock.calls.at(-1)!
      expect(String(url)).toBe('/api/settings/kind-colors')
      expect(init.method).toBe('PUT')
      expect(JSON.parse(init.body)).toEqual({ kind_colors: { invoice: '#9333ea' } })
      expect(auth.kindColors).toEqual({ invoice: '#9333ea' })
      expect(
        wrapper.find('[data-testid="kind-colors-reset-all"]').attributes('disabled'),
      ).toBeUndefined()
    })

    it('resets a single kind back to its default', async () => {
      const auth = seedUser({ invoice: '#755ff8' })
      stubFetch({ dashboard_fields: ['kind'], kind_colors: {} })
      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await flushPromises()

      const resetBtn = wrapper.find('[data-testid="kind-color-reset-invoice"]')
      expect(resetBtn.attributes('disabled')).toBeUndefined() // customised → enabled
      await resetBtn.trigger('click')
      await flushPromises()

      const [url, init] = fetchMock.mock.calls.at(-1)!
      expect(String(url)).toBe('/api/settings/kind-colors')
      expect(JSON.parse(init.body)).toEqual({ kind_colors: {} })
      expect(auth.kindColors).toEqual({})
    })

    it('reset all clears every override', async () => {
      const auth = seedUser({ invoice: '#755ff8', receipt: '#34bd68' })
      stubFetch({ dashboard_fields: ['kind'], kind_colors: {} })
      const wrapper = mount(SettingsView, { global: { stubs: { RouterLink: true } } })
      await flushPromises()

      await wrapper.find('[data-testid="kind-colors-reset-all"]').trigger('click')
      await flushPromises()

      const [url, init] = fetchMock.mock.calls.at(-1)!
      expect(String(url)).toBe('/api/settings/kind-colors')
      expect(JSON.parse(init.body)).toEqual({ kind_colors: {} })
      expect(auth.kindColors).toEqual({})
    })
  })
})
