/**
 * No shadow token is `none`, in any theme (design system: shadow roles).
 *
 * Tailwind writes a shadow utility and a ring utility into ONE `box-shadow`
 * list: `.shadow-card` sets `--tw-shadow: var(--shadow-card)` and paints
 * `box-shadow: …, var(--tw-ring-shadow), var(--tw-shadow)`. `none` is not a
 * valid item in a list, so a token of `none` makes the whole declaration
 * invalid and the element loses its ring with its shadow: a card with a focus
 * ring would show no ring in dark mode. A role with nothing to draw uses a
 * transparent shadow (`0 0 #0000`, Tailwind's own empty value) instead.
 *
 * `tokens.css` is generated from `brand/design-system/project/tokens.json`
 * (docs/brand.md §3), so a failure here is fixed in tokens.json.
 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { compile } from 'tailwindcss'
import { describe, expect, it } from 'vitest'

// vitest.config.ts pins the root to frontend/.
const TOKENS_CSS = readFileSync(join(process.cwd(), 'src/assets/tokens.css'), 'utf8')

interface ShadowToken {
  selector: string
  name: string
  value: string
}

/** Every `--shadow-*` declaration in tokens.css, with the block it sits in. */
function shadowTokens(css: string): ShadowToken[] {
  const tokens: ShadowToken[] = []
  for (const block of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selector = block[1]!.trim()
    for (const decl of block[2]!.matchAll(/(--shadow-[\w-]+)\s*:\s*([^;]+);/g)) {
      tokens.push({ selector, name: decl[1]!, value: decl[2]!.trim() })
    }
  }
  return tokens
}

describe('shadow tokens', () => {
  it('share one box-shadow list with the ring utilities, which is why none breaks them', async () => {
    const compiler = await compile('@theme { --shadow-card: var(--shadow-card); } @tailwind utilities;')
    const css = compiler.build(['shadow-card'])
    const rule = /\.shadow-card\s*\{([^}]*)\}/.exec(css)?.[1] ?? ''
    expect(rule).toContain('--tw-shadow: var(--shadow-card)')
    const list = /box-shadow:\s*([^;]+);/.exec(rule)?.[1]?.split(',').map((s) => s.trim())
    expect(list).toContain('var(--tw-ring-shadow)')
    expect(list).toContain('var(--tw-shadow)')
  })

  it('are never none, in light or dark', () => {
    const tokens = shadowTokens(TOKENS_CSS)
    // Both roles in both themes: a parser that found nothing would pass vacuously.
    expect(tokens.filter((t) => t.selector.includes('dark')).map((t) => t.name).sort()).toEqual([
      '--shadow-card',
      '--shadow-pop',
    ])
    const none = tokens.filter((t) => t.value.split(',').some((item) => item.trim() === 'none'))
    expect(none.map((t) => `${t.selector} ${t.name}`)).toEqual([])
  })
})
