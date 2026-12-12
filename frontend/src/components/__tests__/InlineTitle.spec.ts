import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import InlineTitle from '../InlineTitle.vue'

let wrapper: VueWrapper | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

/** Mount attached to the document, so focus and blur behave as in a browser. */
function mountTitle(value: string | null, editable = true): VueWrapper {
  wrapper = mount(InlineTitle, {
    props: { value, editable },
    attachTo: document.body,
  })
  return wrapper
}

function field(w: VueWrapper): HTMLElement {
  return w.get('[data-testid="inline-title"]').element as HTMLElement
}

/** Type into the field the way a browser reports it: new text, then `input`. */
async function type(w: VueWrapper, text: string): Promise<void> {
  const el = field(w)
  el.focus()
  el.textContent = text
  await w.get('[data-testid="inline-title"]').trigger('input')
}

async function press(w: VueWrapper, key: string, init: KeyboardEventInit = {}): Promise<void> {
  await w.get('[data-testid="inline-title"]').trigger('keydown', { key, ...init })
}

describe('InlineTitle', () => {
  it('is a labelled one-line textbox that shows the title', () => {
    const w = mountTitle('Energy bill May')
    const el = w.get('#edit-title')
    expect(el.attributes('role')).toBe('textbox')
    expect(el.attributes('aria-label')).toBe('Title')
    expect(el.attributes('contenteditable')).toBe('plaintext-only')
    expect(el.attributes('tabindex')).toBe('0')
    expect(el.text()).toBe('Energy bill May')
  })

  it('Enter saves the new title once and leaves the field', async () => {
    const w = mountTitle('Energy bill May')
    await type(w, 'Energy bill June')
    await press(w, 'Enter')

    expect(w.emitted('save')).toEqual([['Energy bill June']])
    // Enter leaves the field: focus is no longer in the title…
    expect(document.activeElement).not.toBe(field(w))
    // …and the blur that follows does not save a second time.
    expect(w.emitted('save')).toHaveLength(1)
    // What the user sees is what they typed, while the save is on its way.
    expect(field(w).textContent).toBe('Energy bill June')
  })

  it('saves the trimmed title, with spaces and line breaks run together', async () => {
    const w = mountTitle('Old')
    await type(w, '  Tax \n  assessment   2026 ')
    await press(w, 'Enter')
    expect(w.emitted('save')).toEqual([['Tax assessment 2026']])
  })

  it('Escape puts the old title back and saves nothing', async () => {
    const w = mountTitle('Energy bill May')
    await type(w, 'Something else')
    await press(w, 'Escape')

    expect(field(w).textContent).toBe('Energy bill May')
    expect(document.activeElement).not.toBe(field(w))
    expect(w.emitted('save')).toBeUndefined()
  })

  it('a click away saves a changed title', async () => {
    const w = mountTitle('Energy bill May')
    await type(w, 'Energy bill June')
    field(w).blur()
    await w.vm.$nextTick()
    expect(w.emitted('save')).toEqual([['Energy bill June']])
  })

  it('leaving an emptied title puts the old one back and saves nothing', async () => {
    const w = mountTitle('Energy bill May')
    await type(w, '   ')
    field(w).blur()
    await w.vm.$nextTick()
    expect(field(w).textContent).toBe('Energy bill May')
    expect(w.emitted('save')).toBeUndefined()
  })

  it('Enter on an unchanged title saves nothing', async () => {
    const w = mountTitle('Energy bill May')
    field(w).focus()
    await press(w, 'Enter')
    expect(w.emitted('save')).toBeUndefined()
  })

  it('Enter that finishes an input-method word does not save', async () => {
    const w = mountTitle('Old')
    await type(w, 'New')
    await press(w, 'Enter', { isComposing: true })
    expect(w.emitted('save')).toBeUndefined()
    expect(document.activeElement).toBe(field(w))
  })

  it('the Enter that WebKit sends just after an input-method word ends does not save', async () => {
    // Safari fires compositionend first, then a keydown with isComposing false
    // and keyCode 229: that Enter belongs to the input method, not the title.
    const w = mountTitle('Energy bill May')
    await type(w, 'Energy bill June')
    await press(w, 'Enter', { keyCode: 229 })
    expect(w.emitted('save')).toBeUndefined()
  })

  it('shows "Untitled document" for a document with no title, and clears it to type', async () => {
    const w = mountTitle(null)
    expect(field(w).textContent).toBe('Untitled document')
    field(w).focus()
    await w.vm.$nextTick()
    expect(field(w).textContent).toBe('')
    // Leaving it empty saves nothing and shows the placeholder again.
    field(w).blur()
    await w.vm.$nextTick()
    expect(w.emitted('save')).toBeUndefined()
    expect(field(w).textContent).toBe('Untitled document')
  })

  it('follows a new title from outside while it is not being edited', async () => {
    const w = mountTitle('Energy bill May')
    await w.setProps({ value: 'Renamed elsewhere' })
    expect(field(w).textContent).toBe('Renamed elsewhere')
  })

  it('keeps what is being typed when a new title arrives from outside', async () => {
    const w = mountTitle('Energy bill May')
    await type(w, 'Half typed')
    await w.setProps({ value: 'Server pushed' })
    expect(field(w).textContent).toBe('Half typed')
  })

  it('is plain text, not a textbox, when it cannot be edited', () => {
    const w = mountTitle('Energy bill May', false)
    expect(w.find('#edit-title').exists()).toBe(false)
    expect(w.find('[role="textbox"]').exists()).toBe(false)
    expect(w.find('[contenteditable]').exists()).toBe(false)
    expect(w.get('[data-testid="inline-title"]').text()).toBe('Energy bill May')
  })
})
