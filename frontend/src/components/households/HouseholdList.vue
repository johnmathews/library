<script setup lang="ts">
/**
 * The households a person belongs to, as rows to switch between: the user
 * menu in AppHeader and the Choose a household page draw the same list
 * (docs/brand.md §4, mockup 261203-household-switcher, option A).
 *
 * Each row is the name and the role. The household in use has the sidebar's
 * active look and a check, and is not a button; any other row asks to switch
 * (`choose`). The parent switches, which reloads the page (D13).
 */
import { roleLabel, type Membership } from '@/api/households'

const props = withDefaults(
  defineProps<{
    households: Membership[]
    /** Show the "Create household" row (emits `create`). */
    canCreate?: boolean
    /** A switch or create is under way: every button is disabled. */
    busy?: boolean
    /** Taller rows, straight in a card (the Choose a household page). */
    roomy?: boolean
  }>(),
  { canCreate: false, busy: false, roomy: false },
)

const emit = defineEmits<{ choose: [id: number]; create: [] }>()

const rowClass = [
  'flex w-full items-center gap-2 rounded-sm text-left text-sm font-medium',
]
</script>

<template>
  <ul class="household-list" :class="props.roomy ? 'space-y-0.5' : 'px-1.5'">
    <li v-for="household in props.households" :key="household.id">
      <span
        v-if="household.active"
        data-household-row
        data-testid="household-current"
        aria-current="true"
        :class="[rowClass, props.roomy ? 'min-h-10 px-2.5 py-2' : 'min-h-9 p-1.5']"
        class="bg-brand-tint font-[650] text-brand-on-tint"
      >
        <svg class="h-4 w-4 shrink-0" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path d="M3.5 8.5 6.5 11.5 12.5 4.5" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <span class="min-w-0 truncate">{{ household.name }}</span><span class="sr-only">, </span>
        <span class="ml-auto shrink-0 pl-3 font-normal">{{ roleLabel(household.role) }}</span>
      </span>
      <button
        v-else
        type="button"
        data-household-row
        :data-testid="`household-option-${household.id}`"
        :class="[rowClass, props.roomy ? 'min-h-10 px-2.5 py-2' : 'min-h-9 p-1.5']"
        class="household-option cursor-pointer text-ink hover:bg-tile disabled:cursor-default"
        :disabled="props.busy"
        @click="emit('choose', household.id)"
      >
        <span class="h-4 w-4 shrink-0" aria-hidden="true" />
        <span class="min-w-0 truncate">{{ household.name }}</span><span class="sr-only">, </span>
        <span class="ml-auto shrink-0 pl-3 font-normal text-ink-secondary">{{ roleLabel(household.role) }}</span>
      </button>
    </li>
    <li v-if="props.canCreate">
      <button
        type="button"
        data-testid="household-create"
        :class="[rowClass, props.roomy ? 'min-h-10 px-2.5 py-2' : 'min-h-9 p-1.5']"
        class="cursor-pointer text-brand hover:bg-tile disabled:cursor-default"
        :disabled="props.busy"
        @click="emit('create')"
      >
        <svg class="h-4 w-4 shrink-0" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path d="M8 3.5v9M3.5 8h9" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" />
        </svg>
        <span>Create household</span>
      </button>
    </li>
  </ul>
</template>
