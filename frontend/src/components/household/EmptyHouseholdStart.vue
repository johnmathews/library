<script setup lang="ts">
/**
 * The dashboard of a household with no documents yet (W35; mockup
 * 261203-household-settings, decided 2A): the ways in, as cards. Each card
 * shows only to a role that may use it: Upload for a member and above,
 * Invite someone for an admin and above. A viewer, who can do neither, gets
 * the sentence only. Forward mail sits between them for a member and above,
 * once the server has mail-in on (docs/api.md §1.26): it leads to the
 * household page's Email-in tab. Until that answer comes, or if it fails,
 * the card stays out.
 */
import { computed, onMounted, ref } from 'vue'
import { AppButton } from '@/components/app'
import { getHouseholdEmail } from '@/api/householdEmail'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()

const mailIn = ref(false)

onMounted(async () => {
  if (!auth.canWrite) return
  try {
    mailIn.value = (await getHouseholdEmail()).enabled
  } catch {
    mailIn.value = false
  }
})

interface Start {
  id: string
  title: string
  text: string
  action: string
  to: string
  primary: boolean
  icon: string
}

const householdName = computed(() => auth.user?.active_household?.name ?? 'your household')

const starts = computed<Start[]>(() => {
  const list: Start[] = []
  if (auth.canWrite) {
    list.push({
      id: 'upload',
      title: 'Upload',
      text: 'Add scans, PDFs and photos from this device.',
      action: 'Upload documents',
      to: '/upload',
      primary: true,
      icon: 'M8 1a1 1 0 0 1 .7.3l3.5 3.5a1 1 0 1 1-1.4 1.4L9 4.4V10a1 1 0 1 1-2 0V4.4L5.2 6.2a1 1 0 0 1-1.4-1.4L7.3 1.3A1 1 0 0 1 8 1ZM2 10a1 1 0 0 1 1 1v2h10v-2a1 1 0 1 1 2 0v3a1 1 0 0 1-1 1H2a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1Z',
    })
  }
  if (auth.canWrite && mailIn.value) {
    list.push({
      id: 'forward',
      title: 'Forward mail',
      text: `Send letters and bills to ${householdName.value}’s own address. They file themselves.`,
      action: 'Get the address',
      to: '/household?tab=email-in',
      primary: false,
      icon: 'M2 3h12a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H2a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm.6 1.6v.2L8 8.3l5.4-3.5v-.2H2.6Zm10.8 2.1L8.5 9.9a1 1 0 0 1-1 0L2.6 6.7v4.7h10.8V6.7Z',
    })
  }
  if (auth.isHouseholdAdmin) {
    list.push({
      id: 'invite',
      title: 'Invite someone',
      text: `Share ${householdName.value} with the people you live with.`,
      action: 'Invite someone',
      to: '/household?tab=invites',
      primary: false,
      icon: 'M8 1a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7Zm0 8c3.3 0 6 1.8 6 4v1a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-1c0-2.2 2.7-4 6-4Z',
    })
  }
  return list
})

const lead = computed(() =>
  starts.value.length > 1 ? `No documents yet. Here are ${starts.value.length === 2 ? 'two' : 'three'} ways to start.` : 'No documents yet. Here is how to start.',
)
</script>

<template>
  <div data-testid="empty-library">
    <p v-if="!starts.length" class="card p-8 text-center text-ink-secondary">
      There are no documents in this household yet.
    </p>
    <template v-else>
      <p class="mb-4 text-sm text-ink-secondary">{{ lead }}</p>
      <div class="grid gap-3 sm:grid-cols-2 sm:gap-4 lg:grid-cols-3">
        <section
          v-for="s in starts"
          :key="s.id"
          class="card flex flex-col items-start gap-2 p-5"
          :aria-labelledby="`start-${s.id}-title`"
          :data-testid="`start-${s.id}`"
        >
          <span class="grid h-8 w-8 place-items-center rounded-sm bg-brand-tint text-brand-on-tint" aria-hidden="true">
            <svg class="h-4 w-4 fill-current" viewBox="0 0 16 16"><path :d="s.icon" /></svg>
          </span>
          <h2 :id="`start-${s.id}-title`" class="text-base font-[650] text-ink">{{ s.title }}</h2>
          <p class="text-sm text-ink-secondary">{{ s.text }}</p>
          <AppButton :to="s.to" :variant="s.primary ? 'primary' : 'secondary'" class="mt-1">{{ s.action }}</AppButton>
        </section>
      </div>
    </template>
  </div>
</template>
