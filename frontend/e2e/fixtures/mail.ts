/**
 * The e2e stack's mail sink (Mailpit, compose.e2e.yml): the specs read the
 * links Library mails out of its HTTP API.
 */
import { expect } from '@playwright/test'

const MAILPIT_URL = process.env.E2E_MAILPIT_URL ?? 'http://localhost:8025'

interface Summary {
  ID: string
  Subject: string
  Created: string
}

/**
 * The newest mail to `to` with this subject, waiting for it to arrive, and
 * the path of the first link in it to `path` (`/verify-email#token=…`), made
 * relative so the page opens it on the stack under test.
 */
export async function linkFromMail(to: string, subject: string, path: string): Promise<string> {
  let link = ''
  await expect
    .poll(
      async () => {
        const query = encodeURIComponent(`to:"${to}" subject:"${subject}"`)
        const search = await fetch(`${MAILPIT_URL}/api/v1/search?query=${query}`)
        if (!search.ok) return `search answered ${search.status}`
        const { messages } = (await search.json()) as { messages: Summary[] }
        if (!messages.length) return 'no mail yet'
        const newest = [...messages].sort((a, b) => b.Created.localeCompare(a.Created))[0]!
        const message = await fetch(`${MAILPIT_URL}/api/v1/message/${newest.ID}`)
        const { Text } = (await message.json()) as { Text: string }
        const found = Text.match(new RegExp(`${path}#token=[A-Za-z0-9_.~-]+`))
        if (!found) return 'no link in the mail'
        link = found[0]
        return 'found'
      },
      { message: `a "${subject}" mail to ${to} with a ${path} link`, timeout: 20_000 },
    )
    .toBe('found')
  return link
}

/** How many mails with this subject went to `to`. */
export async function mailCount(to: string, subject: string): Promise<number> {
  const query = encodeURIComponent(`to:"${to}" subject:"${subject}"`)
  const search = await fetch(`${MAILPIT_URL}/api/v1/search?query=${query}`)
  return ((await search.json()) as { messages_count: number }).messages_count
}
