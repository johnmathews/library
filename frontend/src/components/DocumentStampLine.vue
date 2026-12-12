<script setup lang="ts">
/**
 * When a document entered the library and when it last changed: one quiet
 * line under the summary on the document page, "Added 11 Dec 2026, 21:25 ·
 * Edited 11 Dec, 21:26".
 *
 * Until 2026-12-11 these were two rows of the hero's property list ("Date
 * added to library", "Last edited"), weighing as much as the amount. They are
 * provenance, not properties, so they left the list (D4 of the
 * document-detail redesign) and render here and nowhere else.
 *
 * Dates follow the design system's short form ("14 Nov 2026", "14 Nov,
 * 09:12"): the year is said once, on Added, and again on Edited only when it
 * differs. Edited is left out when it reads the same as Added, so a document
 * nothing changed since does not say the same moment twice.
 */
import { computed } from 'vue'

const props = defineProps<{
  /** `created_at`, an ISO datetime. */
  createdAt: string
  /** `updated_at`, an ISO datetime. */
  updatedAt: string
  /** IANA zone to format in. The browser's own when omitted; tests pin one. */
  timeZone?: string
}>()

interface Moment {
  date: string
  year: string
  time: string
}

function moment(iso: string): Moment | null {
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return null
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-GB', {
      day: 'numeric',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
      timeZone: props.timeZone,
    })
      .formatToParts(parsed)
      .map((part) => [part.type, part.value]),
  ) as Partial<Record<Intl.DateTimeFormatPartTypes, string>>
  // en-GB abbreviates September as "Sept"; every month is three letters here.
  return {
    date: `${parts.day} ${(parts.month ?? '').slice(0, 3)}`,
    year: parts.year ?? '',
    time: `${parts.hour}:${parts.minute}`,
  }
}

const added = computed(() => moment(props.createdAt))
const edited = computed(() => moment(props.updatedAt))

const addedText = computed(() => {
  const a = added.value
  return a ? `${a.date} ${a.year}, ${a.time}` : props.createdAt
})

/** Null when Edited would say what Added already says. */
const editedText = computed<string | null>(() => {
  const a = added.value
  const e = edited.value
  if (!e) return props.updatedAt
  if (a && a.date === e.date && a.year === e.year && a.time === e.time) return null
  return a && a.year === e.year ? `${e.date}, ${e.time}` : `${e.date} ${e.year}, ${e.time}`
})
</script>

<template>
  <p class="type-small text-ink-secondary" data-testid="document-stamp">
    Added <time :datetime="createdAt">{{ addedText }}</time><template v-if="editedText"
      ><span aria-hidden="true"> · </span>Edited
      <time :datetime="updatedAt">{{ editedText }}</time></template
    >
  </p>
</template>
