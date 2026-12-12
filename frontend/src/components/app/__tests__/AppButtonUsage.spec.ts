import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

import { describe, expect, it } from 'vitest'

// vitest.config.ts pins the root to frontend/.
const SRC = join(process.cwd(), 'src')

function vueFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return vueFiles(path)
    return name.endsWith('.vue') ? [path] : []
  })
}

interface ButtonUse {
  where: string
  attrs: string
  body: string
}

/** Every `<AppButton …>…</AppButton>` in the app's templates. */
function buttonUses(): ButtonUse[] {
  const uses: ButtonUse[] = []
  for (const file of vueFiles(SRC)) {
    const source = readFileSync(file, 'utf8')
    for (const match of source.matchAll(/<AppButton\b((?:"[^"]*"|[^>"])*)>([\s\S]*?)<\/AppButton>/g)) {
      const line = source.slice(0, match.index).split('\n').length
      uses.push({ where: `${relative(SRC, file)}:${line}`, attrs: match[1]!, body: match[2]! })
    }
  }
  return uses
}

const busyExpression = (attrs: string): string | null =>
  /(?:^|\s):busy="([^"]*)"/.exec(attrs)?.[1] ?? null

describe('AppButton call sites (design system: Button, States)', () => {
  const uses = buttonUses()

  it('finds the app\'s buttons', () => {
    // A floor, so a broken scan cannot pass the checks below on nothing.
    expect(uses.length).toBeGreaterThan(100)
    expect(uses.filter((use) => busyExpression(use.attrs)).length).toBeGreaterThan(40)
  })

  it('a working button says what is happening: a busy-label, or a label that changes', () => {
    const silent = uses
      .filter((use) => busyExpression(use.attrs) !== null)
      .filter((use) => !/(?:^|\s):?busy-label=/.test(use.attrs))
      // No busy-label: the slot itself must switch on a state ("Saving…" : "Save").
      .filter((use) => !/\{\{[^}]*\?[^}]*…[^}]*\}\}/.test(use.body))
      .map((use) => use.where)
    expect(silent).toEqual([])
  })

  it('every working label ends in an ellipsis, the mark of work in progress', () => {
    const wrong = uses
      .map((use) => ({ use, label: /(?:^|\s)busy-label="([^"]*)"/.exec(use.attrs)?.[1] }))
      .filter(({ label }) => label !== undefined && !label.endsWith('…'))
      .map(({ use }) => use.where)
    expect(wrong).toEqual([])
  })
})
