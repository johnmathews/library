import { afterEach, beforeEach, describe, expect, it } from 'vitest'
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

/** A parent that owns the model, as a real caller does, so what the user sees
    after a press is what the parent's state now says. */
function mountPicker(initial: string[], items: ChoiceItem[] = ITEMS) {
  const values = ref<string[]>([...initial])
  const Host = defineComponent({
    setup: () => () =>
      h(AppChipPicker, {
        id: 'values',
        label: 'Values',
        items,
        dialogTitle: 'Choose values for Category',
        modelValue: values.value,
        'onUpdate:modelValue': (next: string[]) => (values.value = next),
      }),
  })
  const wrapper = mount(Host, { attachTo: document.body })
  return { wrapper, values }
}

function chipNames(wrapper: VueWrapper): string[] {
  return wrapper.findAll('[data-testid="chip-picker-chip-text"]').map((chip) => chip.text())
}

function listed(wrapper: VueWrapper): { value: string; checked: boolean }[] {
  return wrapper.findAll('[data-testid="chip-picker-list"] input[type="checkbox"]').map((box) => {
    const input = box.element as HTMLInputElement
    return { value: input.value, checked: input.checked }
  })
}

async function openDialog(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('[data-testid="chip-picker-add"]').trigger('click')
  await flushPromises()
}

async function tick(wrapper: VueWrapper, value: string, checked: boolean): Promise<void> {
  const box = wrapper
    .findAll('[data-testid="chip-picker-list"] input[type="checkbox"]')
    .find((candidate) => (candidate.element as HTMLInputElement).value === value)!
  await box.setValue(checked)
}

describe('AppChipPicker', () => {
  let wrapper: VueWrapper | undefined
  beforeEach(() => {
    // jsdom has no showModal/close; model them on the open attribute.
    HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    }
    HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    }
  })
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

  it('opens a dialog from + Add, titled, with the chosen values ticked and the search focused', async () => {
    ;({ wrapper } = mountPicker(['healthcare']))
    const dialog = wrapper.get('[data-testid="chip-picker-dialog"]')
    expect(dialog.attributes('open')).toBeUndefined()

    await openDialog(wrapper)
    expect(dialog.attributes('open')).toBeDefined()
    expect(dialog.text()).toContain('Choose values for Category')
    expect(listed(wrapper)).toEqual([
      { value: 'software', checked: false },
      { value: 'healthcare', checked: true },
      { value: 'travel', checked: false },
    ])
    expect(document.activeElement).toBe(wrapper.get('[data-testid="chip-picker-search"]').element)
    expect(wrapper.get('[data-testid="chip-picker-count"]').text()).toBe('1 chosen')
  })

  // On a phone, focusing the search raises the keyboard over the list before
  // anyone asked to type, so the title takes focus there instead.
  it('focuses the title rather than the search on a touch screen', async () => {
    const original = window.matchMedia
    window.matchMedia = ((query: string) =>
      ({ matches: query === '(pointer: coarse)', media: query }) as MediaQueryList) as typeof window.matchMedia
    try {
      ;({ wrapper } = mountPicker([]))
      await openDialog(wrapper)
      expect(document.activeElement?.textContent?.trim()).toBe('Choose values for Category')
      expect(document.activeElement).not.toBe(
        wrapper.get('[data-testid="chip-picker-search"]').element,
      )
    } finally {
      window.matchMedia = original
    }
  })

  it('adds several ticked values at once when Done is pressed', async () => {
    const mounted = mountPicker(['healthcare'])
    wrapper = mounted.wrapper
    await openDialog(wrapper)
    await tick(wrapper, 'software', true)
    await tick(wrapper, 'travel', true)
    expect(mounted.values.value, 'ticks wait for Done').toEqual(['healthcare'])
    expect(wrapper.get('[data-testid="chip-picker-count"]').text()).toBe('3 chosen')

    await wrapper.get('[data-testid="chip-picker-done"]').trigger('click')
    await flushPromises()
    expect(mounted.values.value).toEqual(['healthcare', 'software', 'travel'])
    expect(chipNames(wrapper)).toEqual(['Healthcare', 'Software', 'Travel'])
    expect(wrapper.get('[data-testid="chip-picker-dialog"]').attributes('open')).toBeUndefined()
    expect(document.activeElement).toBe(wrapper.get('[data-testid="chip-picker-add"]').element)
  })

  it('drops the ticks when Cancel is pressed', async () => {
    const mounted = mountPicker(['healthcare'])
    wrapper = mounted.wrapper
    await openDialog(wrapper)
    await tick(wrapper, 'healthcare', false)
    await tick(wrapper, 'travel', true)
    await wrapper.get('[data-testid="chip-picker-cancel"]').trigger('click')
    await flushPromises()
    expect(mounted.values.value).toEqual(['healthcare'])
    expect(chipNames(wrapper)).toEqual(['Healthcare'])
  })

  it('drops the ticks when Escape closes the dialog', async () => {
    const mounted = mountPicker([])
    wrapper = mounted.wrapper
    await openDialog(wrapper)
    await tick(wrapper, 'travel', true)
    await wrapper.get('[data-testid="chip-picker-dialog"]').trigger('cancel')
    await flushPromises()
    expect(mounted.values.value).toEqual([])
    expect(wrapper.get('[data-testid="chip-picker-dialog"]').attributes('open')).toBeUndefined()
  })

  it('narrows the list to names matching the search, keeping ticks made before it', async () => {
    const mounted = mountPicker([])
    wrapper = mounted.wrapper
    await openDialog(wrapper)
    await tick(wrapper, 'travel', true)
    await wrapper.get('[data-testid="chip-picker-search"]').setValue('SOFT')
    expect(listed(wrapper)).toEqual([{ value: 'software', checked: false }])
    await tick(wrapper, 'software', true)

    await wrapper.get('[data-testid="chip-picker-done"]').trigger('click')
    expect(mounted.values.value).toEqual(['travel', 'software'])
  })

  // The search filters a closed list: a word that matches nothing says so and
  // offers nothing to create.
  it('says when nothing matches, and offers no way to create the word', async () => {
    const mounted = mountPicker([])
    wrapper = mounted.wrapper
    await openDialog(wrapper)
    await wrapper.get('[data-testid="chip-picker-search"]').setValue('gardening')
    expect(listed(wrapper)).toEqual([])
    expect(wrapper.get('[data-testid="chip-picker-no-match"]').text()).toBe(
      'No value matches “gardening”.',
    )
    await wrapper.get('[data-testid="chip-picker-search"]').trigger('keydown', { key: 'Enter' })
    await wrapper.get('[data-testid="chip-picker-done"]').trigger('click')
    expect(mounted.values.value).toEqual([])
  })

  // A press on the box itself opens the dialog, so the whole field is the
  // target; a press on a chip's × only removes that value.
  it('opens on a press on the box, but not on a chip ×', async () => {
    ;({ wrapper } = mountPicker(['software', 'travel']))
    const dialog = wrapper.get('[data-testid="chip-picker-dialog"]')
    await wrapper.get('[aria-label="Remove Software"]').trigger('click')
    await flushPromises()
    expect(dialog.attributes('open')).toBeUndefined()

    await wrapper.get('[data-testid="chip-picker"]').trigger('click')
    await flushPromises()
    expect(dialog.attributes('open')).toBeDefined()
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

    await openDialog(wrapper)
    expect(listed(wrapper).at(-1), 'the lost value is listed last, ticked').toEqual({
      value: 'retired',
      checked: true,
    })
    await tick(wrapper, 'retired', false)
    await wrapper.get('[data-testid="chip-picker-done"]').trigger('click')
    expect(mounted.values.value).toEqual(['software'])
  })

  it('says there is nothing to choose when there are no items', async () => {
    ;({ wrapper } = mountPicker([], []))
    await openDialog(wrapper)
    expect(wrapper.get('[data-testid="chip-picker-list"]').text()).toContain(
      'Nothing to choose from.',
    )
  })
})
