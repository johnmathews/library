<script setup lang="ts">
/**
 * The terms or the privacy notice, as the server holds them
 * (`GET /api/legal/{kind}`: a version and markdown). Public, linked from the
 * signup form. The markdown is shown with raw HTML off, then sanitised.
 * Until the operator publishes the text the server answers 404, and the page
 * says so.
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import AccountCard from '@/components/account/AccountCard.vue'
import { getLegal, type LegalText } from '@/api/account'
import { ApiError } from '@/api/client'
import { legalHtml } from '@/components/account/legalHtml'

const props = defineProps<{ kind: 'terms' | 'privacy' }>()
const router = useRouter()

const title = computed(() => (props.kind === 'terms' ? 'Terms' : 'Privacy notice'))
const text = ref<LegalText | null>(null)
const failed = ref(false)
const unpublished = ref(false)
const html = computed(() => (text.value ? legalHtml(text.value.markdown) : ''))

async function load(): Promise<void> {
  failed.value = false
  try {
    text.value = await getLegal(props.kind)
  } catch (error: unknown) {
    if (error instanceof ApiError && error.status === 404) unpublished.value = true
    else failed.value = true
  }
}

onMounted(load)

function goBack(): void {
  if (window.history.length > 1) router.back()
  else void router.push('/login')
}
</script>

<template>
  <AccountCard wide>
    <h1 class="text-2xl font-[650] text-ink">{{ title }}</h1>
    <p v-if="text" class="mt-1 text-sm text-ink-secondary">Version {{ text.version }}</p>
    <p v-if="unpublished" class="mt-4 text-ink-secondary" data-testid="legal-unpublished">
      The {{ title.toLowerCase() }} {{ kind === 'terms' ? 'are' : 'is' }} not published yet.
    </p>
    <p v-if="failed" class="mt-4 text-sm" role="alert">
      <span class="text-error-ink">The {{ title.toLowerCase() }} didn't load.</span>
      <button type="button" class="ml-2 cursor-pointer font-[650] text-brand hover:underline" data-testid="legal-retry" @click="load">
        Try again
      </button>
    </p>
    <!-- eslint-disable-next-line vue/no-v-html -- raw HTML escaped and the result sanitised in legalHtml -->
    <div v-if="text" class="doc-markdown mt-6 text-ink" data-testid="legal-text" v-html="html" />
    <p class="mt-8 text-sm">
      <button type="button" class="cursor-pointer font-medium text-brand hover:underline" @click="goBack">Back</button>
    </p>
  </AccountCard>
</template>
