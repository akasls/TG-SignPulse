<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { FileQuestion, ArrowLeft, Github, Globe } from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'
import { getAuthToken, isJwtTokenValid } from '../lib/jwt'

const router = useRouter()
const { locale, toggleLanguage, t } = useI18n()

const isAuthed = computed(() => {
  return isJwtTokenValid(getAuthToken())
})

const handleRedirect = () => {
  if (isAuthed.value) {
    router.push('/tasks')
  } else {
    router.push('/login')
  }
}

const openGithub = () => {
  window.open('https://github.com/akasls/TG-SignPulse', '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <div class="h-[100dvh] overflow-y-auto overscroll-contain tg-starry-bg flex flex-col items-center justify-center font-sans px-4">
    <div class="w-full max-w-md p-8 rounded-lg tg-panel text-center">
      <div class="w-14 h-14 bg-[var(--tg-accent-soft)] border border-[var(--tg-accent)]/25 mx-auto flex items-center justify-center text-[var(--tg-accent)] mb-6 rounded-lg">
        <FileQuestion class="w-8 h-8 stroke-[1.5]" />
      </div>

      <div class="text-5xl font-mono font-bold text-[var(--tg-text)] tracking-wider mb-2">404</div>
      <h1 class="text-lg font-semibold text-[var(--tg-text)] mb-2">{{ t('notFound.title') }}</h1>
      <p class="text-sm text-[var(--tg-muted)] mb-8 leading-relaxed">{{ t('notFound.desc') }}</p>

      <button
        @click="handleRedirect"
        class="w-full inline-flex items-center justify-center gap-2 rounded-md tg-accent-btn py-2.5 px-4 text-sm font-medium"
      >
        <ArrowLeft class="w-4 h-4" />
        <span>{{ isAuthed ? t('notFound.backHome') : t('notFound.goToLogin') }}</span>
      </button>

      <!-- Footer icons -->
      <div class="flex items-center justify-center gap-3 mt-8 pt-6 border-t border-[var(--tg-border)]">
        <button @click="openGithub" class="w-8 h-8 flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors rounded-md" title="GitHub" aria-label="GitHub">
          <Github class="w-4 h-4" />
        </button>
        <button @click="toggleLanguage" class="h-8 px-2 inline-flex items-center justify-center gap-1 text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors rounded-md" :title="locale === 'zh' ? 'Switch to English' : '切换为中文'" :aria-label="locale === 'zh' ? 'Switch to English' : '切换为中文'">
          <Globe class="w-4 h-4" />
          <span class="text-[11px] font-mono font-medium leading-none">{{ locale === 'zh' ? '中' : 'EN' }}</span>
        </button>
      </div>
    </div>
  </div>
</template>
