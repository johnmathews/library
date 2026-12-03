import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import LegalView from '../LegalView.vue'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('LegalView', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
  })

  afterEach(() => {
    wrapper?.unmount()
    vi.unstubAllGlobals()
  })

  async function open(kind: 'terms' | 'privacy'): Promise<VueWrapper> {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)', component: { template: '<div/>' } }] })
    wrapper = mount(LegalView, { props: { kind }, global: { plugins: [router] } })
    await flushPromises()
    return wrapper
  }

  it.each([
    ['terms', 'Terms'],
    ['privacy', 'Privacy notice'],
  ] as const)('shows the server\'s %s with its version', async (kind, title) => {
    fetchMock.mockResolvedValue(jsonResponse({ version: '2026-12-01', markdown: '## 1. What Library is\n\nA household archive.' }))
    const w = await open(kind)

    expect((fetchMock.mock.calls[0] as [string])[0]).toBe(`/api/legal/${kind}`)
    expect(w.find('h1').text()).toBe(title)
    expect(w.text()).toContain('Version 2026-12-01')
    expect(w.find('[data-testid="legal-text"] h2').text()).toBe('1. What Library is')
  })

  it('keeps markup the text should not carry out of the page', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ version: '1', markdown: 'Hi <img src=x onerror="alert(1)">' }))
    const w = await open('terms')
    expect(w.find('[data-testid="legal-text"]').html()).not.toContain('onerror')
  })

  it('says the text did not load, and offers to try again', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500))
      .mockResolvedValueOnce(jsonResponse({ version: '1', markdown: 'Text' }))
    const w = await open('privacy')
    expect(w.text()).toContain("The privacy notice didn't load.")

    await w.get('[data-testid="legal-retry"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="legal-text"]').text()).toBe('Text')
  })
})
