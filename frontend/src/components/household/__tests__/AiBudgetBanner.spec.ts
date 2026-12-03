import { beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import AiBudgetBanner from '../AiBudgetBanner.vue'
import { useAuthStore, type HouseholdRole } from '@/stores/auth'

const MESSAGE = 'This household has used its AI budget for this month ($5.02 of $5.00). It starts again on the 1st; the operator can raise it.'

describe('AiBudgetBanner', () => {
  beforeEach(() => setActivePinia(createPinia()))

  async function mountAs(role: HouseholdRole) {
    useAuthStore().user = {
      id: 1,
      username: 'sam',
      display_name: 'Sam Example',
      is_operator: false,
      is_admin: false,
      active_household: { id: 1, name: 'Home', role },
      preferences: { dashboard_fields: [] },
    }
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/household', name: 'household', component: { template: '<div />' } },
      ],
    })
    await router.push('/')
    return mount(AiBudgetBanner, { props: { message: MESSAGE }, global: { plugins: [router] } })
  }

  it('says the budget is used, in the server\'s own words', async () => {
    const w = await mountAs('member')
    expect(w.text()).toContain('AI budget used')
    expect(w.text()).toContain(MESSAGE)
  })

  it('links a member to the household\'s AI usage', async () => {
    const w = await mountAs('member')
    expect(w.find('[data-testid="ai-budget-usage-link"]').attributes('href')).toBe('/household?tab=ai-usage')
  })

  it('gives a viewer no link to a tab they cannot open', async () => {
    const w = await mountAs('viewer')
    expect(w.find('[data-testid="ai-budget-usage-link"]').exists()).toBe(false)
  })
})
