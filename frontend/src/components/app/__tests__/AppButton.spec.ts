import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import AppButton from '../AppButton.vue'

// vitest.config.ts pins the root to frontend/.
const ASSETS = join(process.cwd(), 'src', 'assets')

/** The colour roles a button's classes paint with: `bg-x`, `text-x`, `border-x`, `hover:border-x`. */
function colourRoles(classes: string[]): string[] {
  return classes
    .map((c) => c.replace(/^hover:/, ''))
    .filter((c) => /^(bg|text|border)-/.test(c))
    .map((c) => c.replace(/^(bg|text|border)-/, ''))
}

describe('AppButton', () => {
  it('renders a <button> with the brand-fill primary styling and emits click', async () => {
    const wrapper = mount(AppButton, { slots: { default: 'Save' } })
    const btn = wrapper.get('button')
    expect(btn.classes()).toContain('btn')
    expect(btn.classes().join(' ')).toContain('bg-brand-fill')
    await btn.trigger('click')
    expect(wrapper.emitted('click')).toBeTruthy()
  })
  it('renders a RouterLink when "to" is provided', () => {
    const wrapper = mount(AppButton, {
      props: { to: '/upload' },
      slots: { default: 'Go' },
      global: { stubs: { RouterLink: { template: '<a><slot/></a>' } } },
    })
    expect(wrapper.find('a').exists()).toBe(true)
  })
  it('renders an <a> when "href" is provided', () => {
    const wrapper = mount(AppButton, { props: { href: 'https://x' }, slots: { default: 'Go' } })
    expect(wrapper.find('a').attributes('href')).toBe('https://x')
  })
  it('passes target through and pairs _blank with rel="noopener" on the <a> branch', () => {
    const wrapper = mount(AppButton, {
      props: { href: 'https://x', target: '_blank' },
      slots: { default: 'Go' },
    })
    const a = wrapper.get('a')
    expect(a.attributes('target')).toBe('_blank')
    expect(a.attributes('rel')).toBe('noopener')
  })
  it('does not add rel when target is not _blank', () => {
    const wrapper = mount(AppButton, {
      props: { href: 'https://x', target: '_self' },
      slots: { default: 'Go' },
    })
    const a = wrapper.get('a')
    expect(a.attributes('target')).toBe('_self')
    expect(a.attributes('rel')).toBeUndefined()
  })
  it('renders the base .btn class by default (no size prop)', () => {
    const wrapper = mount(AppButton, { slots: { default: 'X' } })
    const cls = wrapper.get('button').classes()
    expect(cls).toContain('btn')
    expect(cls).not.toContain('btn-sm')
    expect(cls).not.toContain('btn-lg')
  })
  it('swaps the base class for .btn-sm when size="sm"', () => {
    const wrapper = mount(AppButton, { props: { size: 'sm' }, slots: { default: 'X' } })
    const cls = wrapper.get('button').classes()
    expect(cls).toContain('btn-sm')
    expect(cls).not.toContain('btn')
  })
  it('swaps the base class for .btn-lg when size="lg"', () => {
    const wrapper = mount(AppButton, { props: { size: 'lg' }, slots: { default: 'X' } })
    const cls = wrapper.get('button').classes()
    expect(cls).toContain('btn-lg')
    expect(cls).not.toContain('btn')
  })
  it('maps the secondary variant to the outline button (control-border edge)', () => {
    const wrapper = mount(AppButton, { props: { variant: 'secondary' }, slots: { default: 'X' } })
    expect(wrapper.get('button').classes().join(' ')).toContain('border-control-border')
  })
  // Design system: Button, Danger. Red also means "this destroys something"
  // (docs/brand.md §6.2): error-ink on deficit-tint, the edge the same as the
  // fill, and on hover the edge takes the label's colour.
  it('paints the danger variant as the red tint: error-ink on deficit-tint', () => {
    const wrapper = mount(AppButton, { props: { variant: 'danger' }, slots: { default: 'Delete document' } })
    const cls = wrapper.get('button').classes()
    expect(cls).toEqual(
      expect.arrayContaining(['btn', 'bg-deficit-tint', 'border-deficit-tint', 'text-error-ink', 'hover:border-error-ink']),
    )
    expect(cls).not.toContain('border-control-border')
  })
  // Design system: Button, Caution. Orange: an action that redoes work and can
  // change the document's details (Re-run extraction), never the to-do yellow.
  it('paints the caution variant as the orange tint: caution on caution-tint', () => {
    const wrapper = mount(AppButton, { props: { variant: 'caution' }, slots: { default: 'Re-run extraction' } })
    const cls = wrapper.get('button').classes()
    expect(cls).toEqual(
      expect.arrayContaining(['btn', 'bg-caution-tint', 'border-caution-tint', 'text-caution', 'hover:border-caution']),
    )
    expect(cls.join(' ')).not.toContain('attention')
  })
  it('keeps warning as the outline button, so its existing call sites do not turn red', () => {
    const wrapper = mount(AppButton, { props: { variant: 'warning' }, slots: { default: 'Delete' } })
    const cls = wrapper.get('button').classes()
    expect(cls).toEqual(expect.arrayContaining(['bg-panel', 'border-control-border', 'text-ink']))
    expect(cls.join(' ')).not.toContain('deficit')
  })
  // Tailwind drops a utility whose colour is not in the theme without a word,
  // so a class assertion alone would pass on an unpainted button. Every role
  // the two tinted variants use must be mapped in main.css and declared by
  // tokens.css in both themes.
  it.each(['danger', 'caution'] as const)('paints %s only with roles the theme maps in both themes', (variant) => {
    const mainCss = readFileSync(join(ASSETS, 'main.css'), 'utf8')
    const tokensCss = readFileSync(join(ASSETS, 'tokens.css'), 'utf8')
    const [light, dark] = tokensCss.split(/^\.dark\s*\{/m)
    const wrapper = mount(AppButton, { props: { variant }, slots: { default: 'X' } })
    const roles = colourRoles(wrapper.get('button').classes())
    expect(roles.length).toBeGreaterThan(0)
    for (const role of roles) {
      expect(mainCss, `main.css maps --color-${role}`).toContain(`--color-${role}: var(--${role});`)
      expect(light, `tokens.css declares --${role} in light`).toMatch(new RegExp(`--${role}: #[0-9a-f]{6};`))
      expect(dark, `tokens.css declares --${role} in dark`).toMatch(new RegExp(`--${role}: #[0-9a-f]{6};`))
    }
  })
  it('forwards disabled to the button', () => {
    const wrapper = mount(AppButton, { props: { disabled: true }, slots: { default: 'X' } })
    expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  })
  it('preventDoubleClick swallows a second click within 1000ms', async () => {
    const wrapper = mount(AppButton, {
      props: { preventDoubleClick: true },
      slots: { default: 'Save' },
    })
    const btn = wrapper.get('button')
    await btn.trigger('click')
    await btn.trigger('click')
    expect(wrapper.emitted('click')).toHaveLength(1)
  })
  it('honors disabled on the <a> branch (aria-disabled + inert styling)', async () => {
    const wrapper = mount(AppButton, {
      props: { href: 'https://x', disabled: true },
      slots: { default: 'Go' },
    })
    const a = wrapper.get('a')
    expect(a.attributes('aria-disabled')).toBe('true')
    expect(a.classes().join(' ')).toContain('pointer-events-none')
    await a.trigger('click')
    expect(wrapper.emitted('click')).toBeFalsy()
  })
})
