/**
 * The app paints only with the design system's roles (docs/brand.md).
 *
 * Colour comes from role utilities (bg-panel, text-ink, border-control-border,
 * ...) that flip under .dark by themselves, or from var(--role) in CSS. A
 * Tailwind palette class (text-gray-500, bg-violet-500), a white or black
 * utility, or a literal colour (#fff, #1f2937, #11223344, rgb(), hsl(),
 * oklch(), ...) bypasses the system and its contrast gate: two AA failures
 * shipped that way before the restyle. A literal is allowed only where it is
 * data (a colour the owner picked, stored ids) or generated from tokens.json,
 * in the files listed below.
 *
 * A named colour (`color: white`, `ctx.fillStyle = 'black'`, `fill="red"`)
 * bypasses the system the same way. It is caught only right after a colour
 * property and `:` or `=`, so a word like "white" in copy, or a variable such
 * as `color: band.colour`, does not count. `transparent`, `currentColor`,
 * `inherit`, `initial`, `unset` and `none` are not colours to the guard.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

import { describe, expect, it } from 'vitest'

// vitest.config.ts pins the root to frontend/.
const SRC = join(process.cwd(), 'src')

const UTILITY =
  '(?:bg|text|border(?:-[trblxyse])?|divide|ring|ring-offset|inset-ring|outline|placeholder|fill|stroke|from|via|to|accent|decoration|caret|shadow|inset-shadow|drop-shadow|text-shadow)'
const PALETTE = new RegExp(
  `(?<![\\w-])(?:[a-z0-9-]+:)*${UTILITY}-(?:gray|slate|zinc|neutral|stone|violet|purple|indigo|blue|sky|cyan|teal|emerald|green|lime|yellow|amber|orange|red|rose|pink|fuchsia)-\\d{2,3}\\b`,
  'g',
)
const WHITE_BLACK = new RegExp(`(?<![\\w-])(?:[a-z0-9-]+:)*${UTILITY}-(?:white|black)(?![\\w-])`, 'g')
// 3, 4, 6 or 8 hex digits, not part of a longer word or an id selector
// (#add-note). Issue references (#140) live in comments, stripped below.
const HEX = /(?<![\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])/g
const FUNCTIONAL = /(?<![\w-])(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(/gi

// The 148 CSS Color 4 named colours, without `transparent` (checked against
// Chromium's CSS.supports when written).
const COLOUR_NAMES = [
  'aliceblue', 'antiquewhite', 'aqua', 'aquamarine', 'azure', 'beige', 'bisque', 'black', 'blanchedalmond',
  'blue', 'blueviolet', 'brown', 'burlywood', 'cadetblue', 'chartreuse', 'chocolate', 'coral',
  'cornflowerblue', 'cornsilk', 'crimson', 'cyan', 'darkblue', 'darkcyan', 'darkgoldenrod', 'darkgray',
  'darkgreen', 'darkgrey', 'darkkhaki', 'darkmagenta', 'darkolivegreen', 'darkorange', 'darkorchid',
  'darkred', 'darksalmon', 'darkseagreen', 'darkslateblue', 'darkslategray', 'darkslategrey',
  'darkturquoise', 'darkviolet', 'deeppink', 'deepskyblue', 'dimgray', 'dimgrey', 'dodgerblue', 'firebrick',
  'floralwhite', 'forestgreen', 'fuchsia', 'gainsboro', 'ghostwhite', 'gold', 'goldenrod', 'gray', 'green',
  'greenyellow', 'grey', 'honeydew', 'hotpink', 'indianred', 'indigo', 'ivory', 'khaki', 'lavender',
  'lavenderblush', 'lawngreen', 'lemonchiffon', 'lightblue', 'lightcoral', 'lightcyan',
  'lightgoldenrodyellow', 'lightgray', 'lightgreen', 'lightgrey', 'lightpink', 'lightsalmon',
  'lightseagreen', 'lightskyblue', 'lightslategray', 'lightslategrey', 'lightsteelblue', 'lightyellow',
  'lime', 'limegreen', 'linen', 'magenta', 'maroon', 'mediumaquamarine', 'mediumblue', 'mediumorchid',
  'mediumpurple', 'mediumseagreen', 'mediumslateblue', 'mediumspringgreen', 'mediumturquoise',
  'mediumvioletred', 'midnightblue', 'mintcream', 'mistyrose', 'moccasin', 'navajowhite', 'navy', 'oldlace',
  'olive', 'olivedrab', 'orange', 'orangered', 'orchid', 'palegoldenrod', 'palegreen', 'paleturquoise',
  'palevioletred', 'papayawhip', 'peachpuff', 'peru', 'pink', 'plum', 'powderblue', 'purple',
  'rebeccapurple', 'red', 'rosybrown', 'royalblue', 'saddlebrown', 'salmon', 'sandybrown', 'seagreen',
  'seashell', 'sienna', 'silver', 'skyblue', 'slateblue', 'slategray', 'slategrey', 'snow', 'springgreen',
  'steelblue', 'tan', 'teal', 'thistle', 'tomato', 'turquoise', 'violet', 'wheat', 'white', 'whitesmoke',
  'yellow', 'yellowgreen',
]
// A colour property in CSS, an SVG attribute, a Vue style object or canvas
// code, then `:` or `=` and an optional quote. `===` cannot match: the
// character after `=` must be a quote, a space or the name itself.
const COLOUR_PROPERTY =
  '(?:color|background(?:-color)?|fill|stroke|outline-color|border(?:-[a-z]+)*-color|backgroundColor|borderColor|outlineColor|fillStyle|strokeStyle)'
const NAMED = new RegExp(
  `(?<![\\w-])${COLOUR_PROPERTY}\\s*[:=]\\s*['"\`]?(?:${COLOUR_NAMES.join('|')})(?![\\w-])`,
  'gi',
)

/** Files where a literal colour is data or generated, with the reason. */
const LITERAL_ALLOWED: Record<string, string> = {
  'assets/tokens.css': 'generated from tokens.json',
  'assets/main.css': 'the page tones, values of the canvas role (canvas-tones.spec.ts)',
  'api/settings.ts': 'default and suggested document-type colours, and tone swatches: data the owner can pick',
  'utils/splitPalette.ts': 'stored slot identities written to the database',
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === '__tests__' ? [] : sourceFiles(path)
    return /\.(vue|ts|css)$/.test(name) && !name.endsWith('.spec.ts') ? [path] : []
  })
}

/**
 * Strip comments so a sentence about the old palette, or an issue number, does
 * not count. A block comment starts only at the beginning or after whitespace
 * or a CSS delimiter, so `accept="image/*"` or a glob does not hide what follows.
 */
function code(text: string): string {
  return text
    .replace(/(^|[\s;{}])\/\*[\s\S]*?\*\//g, '$1')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/(^|[^:'"`])\/\/.*$/gm, '$1')
}

function classHits(text: string): string[] {
  return [...(text.match(PALETTE) ?? []), ...(text.match(WHITE_BLACK) ?? [])]
}

function literalHits(text: string): string[] {
  return [...(text.match(HEX) ?? []), ...(text.match(FUNCTIONAL) ?? []), ...(text.match(NAMED) ?? [])]
}

describe('the patterns catch each raw colour form the guard covers', () => {
  it.each([
    'class="text-gray-500"',
    'class="dark:hover:bg-violet-600"',
    'class="ring-offset-gray-100"',
    'class="shadow-black"',
    'class="fill-white"',
    'class="stroke-black"',
    'class="ring-offset-white"',
    'class="bg-white"',
    'class="border-s-gray-200"',
    'class="inset-ring-black"',
    'class="drop-shadow-black"',
  ])('flags the class in %s', (sample) => {
    expect(classHits(code(sample))).not.toEqual([])
  })

  it.each([
    'color: #fff;',
    'color: #ffff;',
    'color: #1f2937;',
    'color: #11223344;',
    'color: rgb(1 2 3);',
    'background: rgba(0, 0, 0, 0.5);',
    'color: hsl(0 0% 50%);',
    'color: oklch(70% 0.1 250);',
    'class="bg-[#abc]"',
    'class="bg-[rgb(0_0_0)]"',
    'color: RGB(1 2 3);',
    'color: color(display-p3 1 0 0);',
    // A `/*` inside a string is not a comment, so the colour after it counts.
    '<input accept="image/*" /> <i style="color: #fff" /> */',
    'color: white;',
    "ctx.fillStyle = 'black'",
    'ctx.strokeStyle="red"',
    'background: White url(x.png);',
    'background-color: rebeccapurple;',
    'border-left-color: navy;',
    'outline-color: gray;',
    '<rect fill="white" />',
    '<path stroke="black" />',
    ":style=\"{ backgroundColor: 'white' }\"",
  ])('flags the literal in %s', (sample) => {
    expect(literalHits(code(sample))).not.toEqual([])
  })

  it.each([
    '// walks the active filter (#140)',
    '/* fixed in #144 */',
    "querySelector('#add-note')",
    'background: var(--tile);',
    'class="bg-panel text-ink-secondary border-line"',
    'class="text-white-ish"',
    'const value = props.rgbValue(x)',
    'color: var(--ink);',
    'background: transparent;',
    'fill: currentColor;',
    'stroke="currentColor"',
    'color: inherit; background: initial; border-color: unset; outline-color: none;',
    'background: none;',
    ':style="{ color: band.colour }"',
    'const white = 1; label.textContent = "white"',
    "if (color === 'red') return",
    '--tw-ring-color: white;',
    'color: redwood;',
    '<p>Black and white scans are fine</p>',
  ])('leaves %s alone', (sample) => {
    const text = code(sample)
    expect([...classHits(text), ...literalHits(text)]).toEqual([])
  })
})

describe('colours come from the design system', () => {
  const files = sourceFiles(SRC).map((path) => ({ rel: relative(SRC, path), text: code(readFileSync(path, 'utf8')) }))

  it('finds the source files', () => {
    expect(files.length).toBeGreaterThan(80)
  })

  it('uses no Tailwind palette, white or black colour classes', () => {
    const hits = files.flatMap(({ rel, text }) => classHits(text).map((m) => `${rel}: ${m}`))
    expect(hits).toEqual([])
  })

  it('keeps literal colours (hex, rgb(), hsl(), oklch(), named, ...) to the files where they are data', () => {
    const hits = files
      .filter(({ rel }) => !(rel in LITERAL_ALLOWED))
      .flatMap(({ rel, text }) => literalHits(text).map((m) => `${rel}: ${m}`))
    expect(hits).toEqual([])
  })
})
