/**
 * What an account page says when the server refuses: the summary's heading
 * and its line. The server's own sentence where it has one for the person
 * (a 4xx `detail`), its wait after too many tries (429), and otherwise a
 * plain "did not answer", never a server fault's own words.
 */
import { ApiError } from '@/api/client'

export interface Refusal {
  title?: string
  text: string
}

export function refusal(error: unknown): Refusal {
  if (error instanceof ApiError && error.status === 429) {
    return { title: 'Too many tries', text: error.detail || 'Wait a few minutes, then try again.' }
  }
  if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.detail) {
    return { text: error.detail }
  }
  return { text: 'The service did not answer. Try again.' }
}
