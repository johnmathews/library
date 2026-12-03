/**
 * The terms and the privacy notice are the operator's own Markdown, shown
 * with raw HTML off (docs/api.md §1.9): an HTML tag in the text appears as
 * written, never as markup. A separate `Marked` instance, so the document
 * reader's rendering is unchanged. DOMPurify still runs over the result.
 */
import { Marked } from 'marked'
import DOMPurify from 'dompurify'

function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

const legal = new Marked({
  renderer: {
    html({ text, block }) {
      const escaped = escapeHtml(text)
      return block ? `<p>${escaped}</p>\n` : escaped
    },
  },
})

export function legalHtml(markdown: string): string {
  return DOMPurify.sanitize(legal.parse(markdown, { async: false }) as string)
}
