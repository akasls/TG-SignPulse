<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { Github, Globe, Moon, Sun, ShieldCheck } from 'lucide-vue-next'
import { login } from '../lib/api'
import { useAuthStore } from '../stores/auth'
import { useI18n } from '../composables/useI18n'
import { useTheme } from '../composables/useTheme'
import BrandLogo from '../components/BrandLogo.vue'

const router = useRouter()
const authStore = useAuthStore()
const { locale, toggleLanguage, t } = useI18n()
const { isDark, toggleTheme } = useTheme()

const username = ref('')
const password = ref('')
const totpCode = ref('')
const showTotp = ref(false)
const errorMsg = ref('')
const loading = ref(false)

const handleLogin = async () => {
  if (!username.value || !password.value) return
  try {
    loading.value = true
    errorMsg.value = ''
    const payload: { username: string; password: string; totp_code?: string } = {
      username: username.value,
      password: password.value,
    }
    if (totpCode.value.trim()) {
      payload.totp_code = totpCode.value.trim()
    }
    const res = await login(payload)
    if (res.access_token) {
      authStore.setToken(res.access_token)
      router.push('/tasks')
    }
  } catch (e: any) {
    const detail = e.message || ''
    if (detail === 'TOTP_REQUIRED_OR_INVALID' || detail.includes('TOTP')) {
      showTotp.value = true
      if (totpCode.value) {
        errorMsg.value = t('login.totpInvalid')
      } else {
        errorMsg.value = t('login.totpRequired')
      }
      totpCode.value = ''
    } else {
      errorMsg.value = detail || t('login.failed')
    }
  } finally {
    loading.value = false
  }
}

const openGithub = () => {
  window.open('https://github.com/akasls/TG-SignPulse', '_blank')
}
</script>

<template>
  <div class="min-h-screen canvas-grid flex flex-col items-center justify-center p-4">
    <div class="w-full max-w-sm px-7 py-8 rounded-2xl tg-glass">
      <div class="mb-7 text-center">
        <BrandLogo size="lg" class="mx-auto mb-3.5" />
        <h1 class="text-lg font-semibold text-[var(--tg-text)] tracking-tight">TG-SignPulse</h1>
        <p class="text-xs text-[var(--tg-muted)] mt-1">
          {{ locale === 'zh' ? 'Telegram 自动化任务编排控制台' : 'Telegram Automation Workflow Studio' }}
        </p>
      </div>

      <form @submit.prevent="handleLogin" class="space-y-3.5">
        <div>
          <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">{{ t('login.username') }}</label>
          <input
            v-model="username"
            type="text"
            required
            autocomplete="username"
            :placeholder="t('login.usernamePlaceholder')"
            class="w-full h-10 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-sm text-[var(--tg-text)] px-3.5 outline-none focus:border-[var(--tg-accent)] transition-colors"
          />
        </div>
        <div>
          <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">{{ t('login.password') }}</label>
          <input
            v-model="password"
            type="password"
            required
            autocomplete="current-password"
            :placeholder="t('login.passwordPlaceholder')"
            class="w-full h-10 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-sm text-[var(--tg-text)] px-3.5 outline-none focus:border-[var(--tg-accent)] transition-colors"
          />
        </div>

        <div v-if="showTotp">
          <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">{{ t('login.totpCode') }}</label>
          <input
            v-model="totpCode"
            type="text"
            inputmode="numeric"
            autocomplete="one-time-code"
            maxlength="6"
            :placeholder="t('login.totpPlaceholder')"
            class="w-full h-10 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-sm text-[var(--tg-text)] px-3.5 outline-none focus:border-[var(--tg-accent)] transition-colors tracking-wider text-left font-mono"
          />
        </div>
        <div v-else class="flex justify-end">
          <button
            type="button"
            @click="showTotp = true"
            class="inline-flex items-center gap-1 text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-accent)] transition-colors"
          >
            <ShieldCheck class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '输入两步验证码 (2FA)' : 'Enter 2FA code' }}</span>
          </button>
        </div>

        <div v-if="errorMsg" class="text-xs text-rose-600 dark:text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded-xl px-3 py-2">
          {{ errorMsg }}
        </div>

        <button
          type="submit"
          :disabled="loading"
          class="w-full h-10 mt-2 rounded-xl text-sm font-medium tg-accent-btn disabled:opacity-50"
        >
          {{ loading ? t('login.authenticating') : t('login.signIn') }}
        </button>
      </form>

      <!-- Footer icons -->
      <div class="flex items-center justify-center gap-2 mt-6 pt-4 border-t border-[var(--tg-border)]">
        <button type="button" @click="openGithub" class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors" title="GitHub">
          <Github class="w-4 h-4" />
        </button>
        <button type="button" @click="toggleLanguage" class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors" :title="locale === 'zh' ? 'English' : '中文'">
          <Globe class="w-4 h-4" />
        </button>
        <button type="button" @click="toggleTheme" class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors" :title="isDark ? t('common.lightMode') : t('common.darkMode')">
          <Moon v-if="!isDark" class="w-4 h-4" />
          <Sun v-else class="w-4 h-4" />
        </button>
      </div>
    </div>
  </div>
</template>
