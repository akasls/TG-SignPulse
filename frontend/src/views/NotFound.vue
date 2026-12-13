<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { FileQuestion, ArrowLeft, Github, Globe, Moon, Sun } from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'
import { useTheme } from '../composables/useTheme'

const router = useRouter()
const { locale, toggleLanguage, t } = useI18n()
const { isDark, toggleTheme } = useTheme()

const isAuthed = computed(() => {
  const token = localStorage.getItem('tg-signer-token')
  if (!token) return false
  try {
    const payload = JSON.parse(atob(token.split('.')[1]))
    return !payload.exp || payload.exp * 1000 >= Date.now()
  } catch {
    return false
  }
})

const handleRedirect = () => {
  if (isAuthed.value) {
    router.push('/dashboard')
  } else {
    router.push('/login')
  }
}

const openGithub = () => {
  window.open('https://github.com/akasls/TG-SignPulse', '_blank')
}
</script>

<template>
  <div class="min-h-screen bg-[var(--tg-bg)] flex flex-col items-center justify-center font-sans px-4">
    <div class="w-full max-w-md p-8 rounded-2xl tg-panel text-center">
      <div class="w-14 h-14 bg-[#e5f3fb] dark:bg-[#233245] border border-[var(--tg-border)] mx-auto flex items-center justify-center text-[#0088cc] dark:text-[#5eb5f7] mb-6 rounded-2xl">
        <FileQuestion class="w-8 h-8 stroke-[1.5]" />
      </div>

      <div class="text-5xl font-mono font-bold text-[var(--tg-text)] tracking-wider mb-2">404</div>
      <h1 class="text-lg font-semibold text-[var(--tg-text)] mb-2">{{ t('notFound.title') }}</h1>
      <p class="text-sm text-[var(--tg-muted)] mb-8 leading-relaxed">{{ t('notFound.desc') }}</p>

      <button
        @click="handleRedirect"
        class="w-full inline-flex items-center justify-center gap-2 rounded-xl tg-accent-btn py-2.5 px-4 text-sm font-medium"
      >
        <ArrowLeft class="w-4 h-4" />
        <span>{{ isAuthed ? t('notFound.backHome') : t('notFound.goToLogin') }}</span>
      </button>

      <!-- Footer icons -->
      <div class="flex items-center justify-center gap-3 mt-8 pt-6 border-t border-[var(--tg-border)]">
        <button @click="openGithub" class="w-8 h-8 flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors rounded-xl" title="GitHub">
          <Github class="w-4 h-4" />
        </button>
        <button @click="toggleLanguage" class="w-8 h-8 flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors rounded-xl" :title="locale === 'zh' ? 'English' : '中文'">
          <Globe class="w-4 h-4" />
        </button>
        <button @click="toggleTheme" class="w-8 h-8 flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors rounded-xl" :title="isDark ? t('common.lightMode') : t('common.darkMode')">
          <Moon v-if="!isDark" class="w-4 h-4" />
          <Sun v-else class="w-4 h-4" />
        </button>
      </div>
    </div>
  </div>
</template>
