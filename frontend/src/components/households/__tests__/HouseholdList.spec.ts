import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import HouseholdList from '../HouseholdList.vue'
import type { Membership } from '@/api/households'

const HOUSEHOLDS: Membership[] = [
  { id: 3, name: 'Garden club', role: 'admin', active: false },
  { id: 1, name: 'Home', role: 'owner', active: true },
  { id: 2, name: "Parents' flat", role: 'member', active: false },
]

describe('HouseholdList', () => {
  it('lists every household with its role, in the order given', () => {
    const w = mount(HouseholdList, { props: { households: HOUSEHOLDS } })

    // A hidden comma keeps the name and role apart for a screen reader.
    const rows = w.findAll('[data-household-row]')
    expect(rows.map((r) => r.text().replace(/\s+/g, ' '))).toEqual(['Garden club, Admin', 'Home, Owner', "Parents' flat, Member"])
  })

  it('marks the household in use as current, not as something to press', () => {
    const w = mount(HouseholdList, { props: { households: HOUSEHOLDS } })

    const current = w.find('[aria-current="true"]')
    expect(current.text()).toContain('Home')
    expect(current.element.tagName).not.toBe('BUTTON')
    expect(w.find('[data-testid="household-option-1"]').exists()).toBe(false)
  })

  it('pressing another household asks to switch to it', async () => {
    const w = mount(HouseholdList, { props: { households: HOUSEHOLDS } })

    await w.find('[data-testid="household-option-2"]').trigger('click')

    expect(w.emitted('choose')).toEqual([[2]])
  })

  it('with nothing chosen yet, every household is a button', () => {
    const none = HOUSEHOLDS.map((h) => ({ ...h, active: false }))
    const w = mount(HouseholdList, { props: { households: none } })

    expect(w.findAll('button[data-testid^="household-option-"]')).toHaveLength(3)
    expect(w.find('[aria-current]').exists()).toBe(false)
  })

  it('offers Create household only when asked to, and reports the press', async () => {
    const without = mount(HouseholdList, { props: { households: HOUSEHOLDS } })
    expect(without.find('[data-testid="household-create"]').exists()).toBe(false)

    const w = mount(HouseholdList, { props: { households: HOUSEHOLDS, canCreate: true } })
    await w.find('[data-testid="household-create"]').trigger('click')
    expect(w.emitted('create')).toHaveLength(1)
  })

  it('disables every button while a switch is under way', () => {
    const w = mount(HouseholdList, { props: { households: HOUSEHOLDS, canCreate: true, busy: true } })

    for (const button of w.findAll('button')) {
      expect(button.attributes('disabled')).toBeDefined()
    }
  })
})
