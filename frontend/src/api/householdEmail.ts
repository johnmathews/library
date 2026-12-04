/**
 * Mail-in for the household this session works in: its own address to
 * forward mail to, and the senders it accepts mail from (docs/api.md §1.26).
 * Every call to these routes lives here, so a change to them touches this
 * one file.
 *
 * Reading is for any member; rotating the address and changing the senders
 * are for the household's admins and owners. Both writes answer with the
 * same body as the read.
 */
import { apiFetch } from './client'

export interface MailIn {
  /** Whether mail-in works on this server at all. False: no address, and nothing to rotate. */
  enabled: boolean
  /** The household's own address, e.g. `dropbox+…@example.com`; null while not enabled. */
  address: string | null
  /** After a rotation, until when the old address still delivers (ISO 8601, UTC); else null. */
  previous_address_until: string | null
  /**
   * Who may send mail in, lowercased and sorted. The confirmed addresses of the
   * household's people who can add documents (not viewers) pass too, without
   * being listed; mail from anyone else is held for review.
   */
  senders: string[]
}

/** The most senders a household may list. */
export const MAX_SENDERS = 100

export function getHouseholdEmail(): Promise<MailIn> {
  return apiFetch<MailIn>('/api/household/email')
}

/** A new address. The old one keeps delivering for a grace period (`previous_address_until`). `503` while not enabled. */
export function rotateHouseholdEmail(): Promise<MailIn> {
  return apiFetch<MailIn>('/api/household/email/rotate', { method: 'POST' })
}

/** Replace the whole list. The server folds case and duplicates; `422` on a bad address or over `MAX_SENDERS`. */
export function setHouseholdSenders(senders: string[]): Promise<MailIn> {
  return apiFetch<MailIn>('/api/household/email/senders', { method: 'PUT', body: { senders } })
}
