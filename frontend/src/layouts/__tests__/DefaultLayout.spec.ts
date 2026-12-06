import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import DefaultLayout from '../DefaultLayout.vue'
import { useJobsStore } from '@/stores/jobs'
import { signedIn } from '@/stores/__tests__/signedIn'

describe('DefaultLayout', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('puts the demo banner first in the page content, above the page itself', async () => {
    signedIn('viewer', { isDemo: true })
    const jobs = useJobsStore()
    vi.spyOn(jobs, 'connect').mockImplementation(() => {})
    vi.spyOn(jobs, 'disconnect').mockImplementation(() => {})
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', name: 'documents', component: { template: '<div />' } }],
    })
    await router.push('/')
    const w = mount(DefaultLayout, {
      slots: { default: '<h1 id="page-title">Documents</h1>' },
      global: {
        plugins: [router],
        stubs: { AppSidebar: true, AppHeader: true, SearchModal: true, ToastContainer: true },
      },
    })
    const page = w.get('#app-page')
    const first = page.element.firstElementChild
    expect(first?.getAttribute('data-testid')).toBe('demo-banner')
    expect(first?.nextElementSibling?.id).toBe('page-title')
    w.unmount()
  })
})
