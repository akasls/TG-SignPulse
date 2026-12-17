<script setup lang="ts">
import { ref, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { Github, Globe, ShieldCheck, Eye, EyeOff } from 'lucide-vue-next'
import { login } from '../lib/api'
import { useAuthStore } from '../stores/auth'
import { useI18n } from '../composables/useI18n'
import BrandLogo from '../components/BrandLogo.vue'

const router = useRouter()
const authStore = useAuthStore()
const { locale, toggleLanguage, t } = useI18n()

const username = ref('')
const password = ref('')
const showPassword = ref(false)
const totpCode = ref('')
const showTotp = ref(false)
const totpInputRef = ref<HTMLInputElement | null>(null)
const errorMsg = ref('')
const loading = ref(false)

const revealTotpInput = async () => {
  showTotp.value = true
  await nextTick()
  totpInputRef.value?.focus()
}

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
      if (totpCode.value) {
        errorMsg.value = t('login.totpInvalid')
      } else {
        errorMsg.value = t('login.totpRequired')
      }
      totpCode.value = ''
      await revealTotpInput()
    } else {
      errorMsg.value = detail || t('login.failed')
    }
  } finally {
    loading.value = false
  }
}

const openGithub = () => {
  window.open('https://github.com/akasls/TG-SignPulse', '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <div class="min-h-screen canvas-grid flex flex-col items-center justify-center p-4">
    <div class="w-full max-w-sm px-7 py-8 rounded-lg tg-glass">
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
            class="w-full h-10 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-sm text-[var(--tg-text)] px-3.5 outline-none focus:border-[var(--tg-accent)] transition-colors"
          />
        </div>
        <div>
          <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">{{ t('login.password') }}</label>
          <div class="relative">
            <input
              v-model="password"
              :type="showPassword ? 'text' : 'password'"
              required
              autocomplete="current-password"
              :placeholder="t('login.passwordPlaceholder')"
              class="w-full h-10 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-sm text-[var(--tg-text)] pl-3.5 pr-10 outline-none focus:border-[var(--tg-accent)] transition-colors"
            />
            <button
              type="button"
              @click="showPassword = !showPassword"
              class="tg-dock-btn absolute right-1.5 top-1/2 -translate-y-1/2 w-7 h-7 rounded-md inline-flex items-center justify-center"
              :title="showPassword ? (locale === 'zh' ? '隐藏密码' : 'Hide password') : (locale === 'zh' ? '显示密码' : 'Show password')"
              :aria-label="showPassword ? (locale === 'zh' ? '隐藏密码' : 'Hide password') : (locale === 'zh' ? '显示密码' : 'Show password')"
            >
              <EyeOff v-if="showPassword" class="w-4 h-4" />
              <Eye v-else class="w-4 h-4" />
            </button>
          </div>
        </div>

        <div v-if="showTotp">
          <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">{{ t('login.totpCode') }}</label>
          <input
            ref="totpInputRef"
            v-model="totpCode"
            type="text"
            autocomplete="one-time-code"
            maxlength="12"
            :placeholder="locale === 'zh' ? '6 位动态码或一次性恢复码 (XXXX-XXXX)' : '6-digit code or recovery code (XXXX-XXXX)'"
            class="w-full h-10 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-sm text-[var(--tg-text)] px-3.5 outline-none focus:border-[var(--tg-accent)] transition-colors tracking-wider text-left font-mono"
          />
        </div>
        <div v-else class="flex justify-end">
          <button
            type="button"
            @click="revealTotpInput"
            class="inline-flex items-center gap-1 text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-accent)] transition-colors"
          >
            <ShieldCheck class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '输入两步验证码 (2FA)' : 'Enter 2FA code' }}</span>
          </button>
        </div>

        <div v-if="errorMsg" class="text-xs text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded-md px-3 py-2">
          {{ errorMsg }}
        </div>

        <button
          type="submit"
          :disabled="loading"
          class="w-full h-10 mt-2 rounded-md text-sm font-medium tg-accent-btn disabled:opacity-50"
        >
          {{ loading ? t('login.authenticating') : t('login.signIn') }}
        </button>
      </form>

      <!-- Footer icons -->
      <div class="flex items-center justify-center gap-2 mt-6 pt-4 border-t border-[var(--tg-border)]">
        <button type="button" @click="openGithub" class="w-8 h-8 rounded-md flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors" title="GitHub">
          <Github class="w-4 h-4" />
        </button>
        <button type="button" @click="toggleLanguage" class="w-8 h-8 rounded-md flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors" :title="locale === 'zh' ? 'English' : '中文'">
          <Globe class="w-4 h-4" />
        </button>
      </div>
    </div>
  </div>
</template>
