import { afterEach, describe, expect, it } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import AppChipPicker from '../AppChipPicker.vue'
import type { ChoiceItem } from '../types'

// Invented values: this repository is public.
const ITEMS: ChoiceItem[] = [
  { value: 'software', text: 'Software' },
  { value: 'healthcare', text: 'Healthcare' },
  { value: 'travel', text: 'Travel' },
]

/** A parent that owns both models, as a real caller does, so what the user
    sees after a press is what the parent's state now says. */
function mountPicker(initial: string[], items: ChoiceItem[] = ITEMS) {
  const values = ref<string[]>([...initial])
  const open = ref(false)
  const Host = defineComponent({
    setup: () => () =>
      h(AppChipPicker, {
        id: 'values',
        label: 'Values',
        items,
        modelValue: values.value,
        'onUpdate:modelValue': (next: string[]) => (values.value = next),
        open: open.value,
        'onUpdate:open': (next: boolean) => (open.value = next),
      }),
  })
  const wrapper = mount(Host, { attachTo: document.body })
  return { wrapper, values, open }
}

function chipNames(wrapper: VueWrapper): string[] {
  return wrapper.findAll('[data-testid="chip-picker-chip-text"]').map((chip) => chip.text())
}

describe('AppChipPicker', () => {
  let wrapper: VueWrapper | undefined
  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    document.body.replaceChildren()
  })

  it('shows every chosen value by its name, in the order chosen', () => {
    ;({ wrapper } = mountPicker(['travel', 'software']))
    expect(chipNames(wrapper)).toEqual(['Travel', 'Software'])
    expect(wrapper.get('[data-testid="chip-picker"]').text()).not.toContain('+1')
  })

  it('removes the value whose × is pressed and keeps the others', async () => {
    const mounted = mountPicker(['software', 'healthcare', 'travel'])
    wrapper = mounted.wrapper
    await wrapper.get('[aria-label="Remove Healthcare"]').trigger('click')
    expect(mounted.values.value).toEqual(['software', 'travel'])
    expect(chipNames(wrapper)).toEqual(['Software', 'Travel'])
  })

  // The chip that held focus is gone after its × is pressed. Focus must land
  // somewhere in the field, not on the page body.
  it('moves focus to + Add after a value is removed', async () => {
    ;({ wrapper } = mountPicker(['software', 'healthcare']))
    const remove = wrapper.get('[aria-label="Remove Software"]')
    ;(remove.element as HTMLButtonElement).focus()
    await remove.trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(wrapper.get('[data-testid="chip-picker-add"]').element)
  })

  it('opens the checklist from + Add, with the chosen values ticked', async () => {
    const mounted = mountPicker(['healthcare'])
    wrapper = mounted.wrapper
    expect(wrapper.find('[data-testid="chip-picker-panel"]').exists()).toBe(false)

    await wrapper.get('[data-testid="chip-picker-add"]').trigger('click')
    const boxes = wrapper.findAll('input[type="checkbox"]')
    expect(boxes.map((box) => (box.element as HTMLInputElement).value)).toEqual([
      'software',
      'healthcare',
      'travel',
    ])
    expect(boxes.map((box) => (box.element as HTMLInputElement).checked)).toEqual([
      false,
      true,
      false,
    ])
    expect(wrapper.get('[data-testid="chip-picker-add"]').attributes('aria-expanded')).toBe('true')
  })

  it('adds a value ticked in the checklist as a chip', async () => {
    const mounted = mountPicker(['healthcare'])
    wrapper = mounted.wrapper
    await wrapper.get('[data-testid="chip-picker-add"]').trigger('click')
    const travel = wrapper
      .findAll('input[type="checkbox"]')
      .find((box) => (box.element as HTMLInputElement).value === 'travel')!
    await travel.setValue(true)
    expect(mounted.values.value).toEqual(['healthcare', 'travel'])
    expect(chipNames(wrapper)).toEqual(['Healthcare', 'Travel'])
  })

  // A press on the box itself opens the list, so the whole field is the target;
  // a press on a chip's × only removes that value.
  it('opens on a press on the box, but not on a chip ×', async () => {
    const mounted = mountPicker(['software', 'travel'])
    wrapper = mounted.wrapper
    await wrapper.get('[aria-label="Remove Software"]').trigger('click')
    expect(mounted.open.value).toBe(false)

    await wrapper.get('[data-testid="chip-picker"]').trigger('click')
    expect(mounted.open.value).toBe(true)
  })

  it('has no text input: the list is closed', async () => {
    ;({ wrapper } = mountPicker(['software']))
    await wrapper.get('[data-testid="chip-picker-add"]').trigger('click')
    expect(wrapper.findAll('input:not([type="checkbox"]), textarea')).toHaveLength(0)
  })

  // A value the list has lost after it was chosen must stay on screen, flagged
  // and removable: dropping it hides exactly what the person came to fix.
  it('flags a chosen value missing from the items, and still removes it', async () => {
    const mounted = mountPicker(['software', 'retired'])
    wrapper = mounted.wrapper
    const chips = wrapper.findAll('[data-testid="chip-picker-chip"]')
    expect(chips[0]!.attributes('data-missing')).toBeUndefined()
    expect(chips[1]!.attributes('data-missing')).toBe('true')
    expect(chips[1]!.text()).toContain('retired')
    expect(chips[1]!.text()).toContain('No longer in the vocabulary')

    await wrapper.get('[data-testid="chip-picker-add"]').trigger('click')
    const retired = wrapper
      .findAll('input[type="checkbox"]')
      .find((box) => (box.element as HTMLInputElement).value === 'retired')
    expect(retired, 'the lost value is listed, ticked').toBeTruthy()
    expect((retired!.element as HTMLInputElement).checked).toBe(true)

    await wrapper.get('[aria-label="Remove retired"]').trigger('click')
    expect(mounted.values.value).toEqual(['software'])
  })

  it('says there is nothing to choose when there are no items', async () => {
    ;({ wrapper } = mountPicker([], []))
    await wrapper.get('[data-testid="chip-picker-add"]').trigger('click')
    expect(wrapper.get('[data-testid="chip-picker-panel"]').text()).toContain(
      'Nothing to choose from.',
    )
  })
})
