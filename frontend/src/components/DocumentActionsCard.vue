<script setup lang="ts">
/**
 * The document page's Actions card (option B of the 2026-12-11 mockup,
 * `brand/design-system/mockups/261211-document-detail/`).
 *
 * The files first: the downloads as outline buttons and the job history as a
 * link, for everyone who can open the document. Then, apart under a `line`
 * rule, the two actions that cost something, each with one line saying what
 * it does: Re-run extraction on the caution (orange) button, because it redoes
 * work and can change the document's details, and Delete document on the
 * danger (red) button, because it removes the document from the library. A
 * viewer gets neither, and a line saying who can change the document instead.
 *
 * Presentational: the page owns the document, the extraction poll and the
 * verify call, and this card only says what was pressed.
 */
import { computed } from 'vue'
import { AppButton } from '@/components/app'
import DownloadLink from '@/components/DownloadLink.vue'
import { originalUrl, searchablePdfUrl, type DocumentDetail } from '@/api/documents'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{
  doc: DocumentDetail
  /** The document is in Recently deleted: it cannot be deleted again. */
  isDeleted: boolean
  /** A re-extraction is queued or running: Re-run says so and is busy. */
  extracting: boolean
  /** Mark verified is saving. */
  verifying: boolean
}>()

const emit = defineEmits<{
  (e: 'rerun'): void
  (e: 'verify'): void
}>()

// Writes are a member's and up (#267); a viewer reads and downloads.
const auth = useAuthStore()
const canWrite = computed(() => auth.canWrite)

/** An icon drawn the system's way: a 24px grid, 2px round strokes in
 * `currentColor`, shown at 16px beside its label and hidden from screen
 * readers (the label says it). */
const ICON = {
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  'stroke-width': 2,
  'stroke-linecap': 'round',
  'stroke-linejoin': 'round',
  'aria-hidden': 'true',
  class: 'h-4 w-4 shrink-0',
} as const

/** The outline button, on a download link. */
const OUTLINE = 'btn gap-1.5 border-control-border bg-panel text-ink hover:bg-tile'

/** A costly action's row: the button, then its caption beside it once the
 * card is wide enough, under it when not (a container query on the card, which
 * can sit in either column of the page). */
const ZONE_ROW = 'grid items-center gap-x-3.5 gap-y-1.5 @sm:grid-cols-[12rem_minmax(0,1fr)]'
</script>

<template>
  <div id="document-actions-card" class="card p-5 @container">
    <h2 class="mb-3 text-base font-[650] text-ink">Actions</h2>

    <div class="flex flex-wrap items-center gap-2">
      <AppButton
        v-if="canWrite && props.doc.review_status === 'needs_review'"
        type="button"
        variant="secondary"
        :disabled="props.verifying"
        data-testid="mark-verified"
        @click="emit('verify')"
      >
        {{ props.verifying ? 'Saving…' : 'Mark verified' }}
      </AppButton>
      <DownloadLink
        :class="OUTLINE"
        :href="originalUrl(props.doc.id, { includeDeleted: props.isDeleted })"
        data-testid="download-original"
      >
        <svg v-bind="ICON"><path d="M12 4v11M7 10l5 5 5-5M5 20h14" /></svg>
        Download original
      </DownloadLink>
      <DownloadLink
        v-if="props.doc.has_searchable_pdf"
        :class="OUTLINE"
        :href="searchablePdfUrl(props.doc.id, { includeDeleted: props.isDeleted })"
        data-testid="download-searchable"
      >
        <svg v-bind="ICON"><path d="M12 4v11M7 10l5 5 5-5M5 20h14" /></svg>
        Download searchable PDF
      </DownloadLink>
      <RouterLink
        class="ml-1 text-sm font-semibold text-brand hover:underline"
        :to="`/jobs?document_id=${props.doc.id}`"
        data-testid="view-job-history"
      >
        View job history
      </RouterLink>
    </div>

    <p
      v-if="!canWrite"
      class="mt-4 text-sm text-ink-secondary"
      data-testid="document-readonly-note"
    >
      Only a member, an admin or an owner can change this document.
    </p>
    <div v-else class="mt-4 grid gap-3 border-t border-line pt-4" data-testid="actions-zone">
      <!-- Working keeps full colour and says so (design system: Button,
           States): no `disabled`, which would fade it and drop its focus. A
           press while it runs does nothing (the page guards the call). -->
      <div :class="ZONE_ROW">
        <AppButton
          type="button"
          variant="caution"
          class="gap-1.5 justify-self-start"
          :aria-busy="props.extracting ? 'true' : undefined"
          aria-describedby="rerun-extraction-caption"
          data-testid="rerun-extraction"
          @click="emit('rerun')"
        >
          <svg v-bind="ICON"><path d="M20 12a8 8 0 1 1-2.3-5.7M20 4v5h-5" /></svg>
          {{ props.extracting ? 'Extraction running…' : 'Re-run extraction' }}
        </AppButton>
        <p id="rerun-extraction-caption" class="type-caption text-ink-secondary">
          Reads the document again and fills in its details.
        </p>
      </div>
      <!-- Delete opens the confirmation page; deleting moves the document to
           Recently deleted, where Restore brings it back until it is purged. -->
      <div v-if="!props.isDeleted" :class="ZONE_ROW">
        <AppButton
          variant="danger"
          :to="`/documents/${props.doc.id}/delete`"
          class="gap-1.5 justify-self-start"
          aria-describedby="delete-document-caption"
          data-testid="delete-link"
        >
          <svg v-bind="ICON"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" /></svg>
          Delete document
        </AppButton>
        <p id="delete-document-caption" class="type-caption text-ink-secondary">
          Moves it to Recently deleted. It can be restored from there.
        </p>
      </div>
    </div>
  </div>
</template>
