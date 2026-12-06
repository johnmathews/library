import { beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import DemoBanner from '../DemoBanner.vue'
import { routes } from '@/router'
import { signedIn } from '@/stores/__tests__/signedIn'

const Stub = { template: '<div />' }

function makeRouter(): Router {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'documents', component: Stub },
      // The real Ask route's meta, so the test follows what ships.
      { path: '/ask', name: 'ask', component: Stub, meta: routes.find((r) => r.name === 'ask')?.meta },
    ],
  })
}

async function mountAt(path: string) {
  const router = makeRouter()
  await router.push(path)
  return mount(DemoBanner, { global: { plugins: [router] } })
}

describe('DemoBanner', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('tells a demo visitor that the library is a demo, and that it resets', async () => {
    signedIn('viewer', { isDemo: true })
    const w = await mountAt('/')
    const banner = w.get('[data-testid="demo-banner"]')
    expect(banner.attributes('role')).toBe('note')
    expect(banner.text()).toBe('Demo library. The documents are made up, and everything resets every night.')
    expect(banner.get('strong').text()).toBe('Demo library.')
    // The information kind: an info icon, hidden from assistive technology.
    expect(banner.get('svg').attributes('aria-hidden')).toBe('true')
    // No default heading ("Important"): the Banner card forbids it, and a
    // heading here would sit above the page's own h1.
    expect(banner.find('h1, h2, h3').exists()).toBe(false)
    expect(banner.text()).not.toContain('Important')
  })

  it('shows nothing to anyone who is not a demo visitor, a viewer included', async () => {
    signedIn('viewer')
    const w = await mountAt('/')
    expect(w.find('[data-testid="demo-banner"]').exists()).toBe(false)
  })

  it('stays off the Ask page, whose layout fills the screen under the header', async () => {
    signedIn('viewer', { isDemo: true })
    const w = await mountAt('/ask')
    expect(w.find('[data-testid="demo-banner"]').exists()).toBe(false)
  })

  it('marks every Ask route as filling the screen, and no other', () => {
    const fullHeight = routes.filter((r) => r.meta?.fullHeight).map((r) => r.name)
    expect(fullHeight).toEqual(['ask', 'ask-new', 'ask-thread'])
  })
})
