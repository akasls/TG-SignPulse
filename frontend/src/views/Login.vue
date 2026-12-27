<script setup lang="ts">
import { onMounted, ref, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { Github, Globe, ShieldCheck, Eye, EyeOff, Sun, Moon, Send, Fingerprint, Loader2 } from 'lucide-vue-next'
import { getLoginMethods, getPasskeyLoginOptions, login, verifyPasskeyLogin } from '../lib/api'
import { formatWebAuthnError, isWebAuthnSupported, runPasskeyAuthentication } from '../lib/webauthn'
import { useAuthStore } from '../stores/auth'
import { useI18n } from '../composables/useI18n'
import { useTheme } from '../composables/useTheme'
import BrandLogo from '../components/BrandLogo.vue'
import TelegramLoginForm from '../components/TelegramLoginForm.vue'

const router = useRouter()
const authStore = useAuthStore()
const { locale, toggleLanguage, t } = useI18n()
const { isDark, toggleTheme } = useTheme()

const username = ref('')
const password = ref('')
const showPassword = ref(false)
const totpCode = ref('')
const showTotp = ref(false)
const totpInputRef = ref<HTMLInputElement | null>(null)
const errorMsg = ref('')
const loading = ref(false)
const loginMode = ref<'password' | 'passkey' | 'telegram'>('password')
const tgLoginAvailable = ref(false)
const passkeyAvailable = ref(false)
const passkeyLoading = ref(false)
const temporary = ref(false)
const hasUserSwitchedMode = ref(false)

onMounted(() => {
  const webAuthnOk = isWebAuthnSupported()
  getLoginMethods()
    .then((res) => {
      tgLoginAvailable.value = Boolean(res?.telegram_login_enabled)
      passkeyAvailable.value = Boolean(res?.passkey_enabled) && webAuthnOk
      if (!hasUserSwitchedMode.value) {
        if (res?.preferred_login_method === 'telegram' && tgLoginAvailable.value) {
          loginMode.value = 'telegram'
        } else if (res?.preferred_login_method === 'passkey' && passkeyAvailable.value) {
          loginMode.value = 'passkey'
        }
      }
    })
    .catch(() => {})
})

const handlePasskeyLogin = async () => {
  if (passkeyLoading.value) return
  passkeyLoading.value = true
  errorMsg.value = ''
  try {
    const opts = await getPasskeyLoginOptions({
      username: username.value.trim() || undefined,
    })
    const assertion = await runPasskeyAuthentication(opts.publicKey)
    const res = await verifyPasskeyLogin({
      challenge_id: opts.challenge_id,
      ...assertion,
      temporary: temporary.value,
    })
    if (res.access_token) {
      authStore.setToken(res.access_token)
      router.push('/tasks')
    }
  } catch (e: any) {
    errorMsg.value = formatWebAuthnError(e, locale.value === 'zh' ? 'zh' : 'en')
  } finally {
    passkeyLoading.value = false
  }
}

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
    const payload: { username: string; password: string; totp_code?: string; temporary?: boolean } = {
      username: username.value,
      password: password.value,
      temporary: temporary.value,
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
  <div class="h-[100dvh] overflow-y-auto tg-starry-bg flex flex-col items-center justify-center p-4">
    <div class="w-full max-w-sm px-6 py-7 rounded tg-panel">
      <div class="mb-6 flex flex-col items-center">
        <BrandLogo size="lg" class="mb-3" />
        <h1 class="text-[17px] font-semibold tracking-[-0.025em] text-[var(--tg-text)] select-none">
          TG-SignPulse
        </h1>
      </div>

      <TelegramLoginForm
        v-if="loginMode === 'telegram'"
        :initial-username="username"
        @back="hasUserSwitchedMode = true; loginMode = 'password'"
        @success="router.push('/tasks')"
      />

      <div v-else-if="loginMode === 'passkey'" class="space-y-3.5">
        <div class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/65 p-5 text-center space-y-2">
          <div class="w-11 h-11 rounded bg-[var(--tg-accent)]/12 text-[var(--tg-accent)] border border-[var(--tg-accent)]/25 flex items-center justify-center mx-auto">
            <Fingerprint class="w-6 h-6" />
          </div>
          <div class="text-sm font-semibold text-[var(--tg-text)]">
            {{ locale === 'zh' ? 'Passkey 免密登录' : 'Passkey Sign In' }}
          </div>
          <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">
            {{ locale === 'zh' ? '使用指纹、面容 ID 或硬件安全密钥一键完成验证。' : 'Sign in with Face ID, Touch ID, Windows Hello, or a security key.' }}
          </p>
        </div>

        <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer select-none">
          <input v-model="temporary" type="checkbox" class="h-3.5 w-3.5 accent-emerald-500 rounded cursor-pointer" />
          <span>{{ locale === 'zh' ? '临时会话登录（短期自动失效）' : 'Temporary session (auto-expires quickly)' }}</span>
        </label>

        <div v-if="errorMsg" class="text-xs text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded px-3 py-2">
          {{ errorMsg }}
        </div>

        <button
          type="button"
          :disabled="passkeyLoading"
          @click="handlePasskeyLogin"
          class="w-full h-10 rounded text-sm font-medium tg-accent-btn inline-flex items-center justify-center gap-2 disabled:opacity-50"
        >
          <Loader2 v-if="passkeyLoading" class="w-4 h-4 animate-spin" />
          <Fingerprint v-else class="w-4 h-4" />
          <span>{{ passkeyLoading ? (locale === 'zh' ? '正在验证...' : 'Verifying...') : (locale === 'zh' ? '使用 Passkey 登录' : 'Continue with Passkey') }}</span>
        </button>

        <div class="grid gap-2" :class="tgLoginAvailable ? 'grid-cols-2' : 'grid-cols-1'">
          <button
            type="button"
            @click="hasUserSwitchedMode = true; loginMode = 'password'; errorMsg = ''"
            class="h-9 rounded text-xs font-medium tg-btn-secondary cursor-pointer"
          >
            {{ locale === 'zh' ? '账号密码' : 'Password' }}
          </button>
          <button
            v-if="tgLoginAvailable"
            type="button"
            @click="hasUserSwitchedMode = true; loginMode = 'telegram'; errorMsg = ''"
            class="h-9 rounded text-xs font-medium tg-btn-secondary inline-flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <Send class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? 'TG 审批' : 'TG Approval' }}</span>
          </button>
        </div>
      </div>

      <form v-else @submit.prevent="handleLogin" class="space-y-3.5">
        <div>
          <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">{{ t('login.username') }}</label>
          <input
            v-model="username"
            type="text"
            required
            autocomplete="username"
            :placeholder="t('login.usernamePlaceholder')"
            class="tg-input w-full h-9.5 rounded text-sm px-3"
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
              class="tg-input w-full h-9.5 rounded text-sm pl-3 pr-10"
            />
            <button
              type="button"
              @click="showPassword = !showPassword"
              class="tg-dock-btn absolute right-1.5 top-1/2 -translate-y-1/2 w-7 h-7 rounded inline-flex items-center justify-center"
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
            class="tg-input w-full h-9.5 rounded text-sm px-3 tracking-wider text-left font-mono"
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

        <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer select-none">
          <input v-model="temporary" type="checkbox" class="h-3.5 w-3.5 accent-emerald-500 rounded cursor-pointer" />
          <span>{{ locale === 'zh' ? '临时会话登录（短期自动失效）' : 'Temporary session (auto-expires quickly)' }}</span>
        </label>

        <div v-if="errorMsg" class="text-xs text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded px-3 py-2">
          {{ errorMsg }}
        </div>

        <button
          type="submit"
          :disabled="loading"
          class="w-full h-10 mt-2 rounded text-sm font-medium tg-accent-btn disabled:opacity-50"
        >
          {{ loading ? t('login.authenticating') : t('login.signIn') }}
        </button>

        <template v-if="passkeyAvailable || tgLoginAvailable">
          <div class="pt-1 flex items-center gap-2.5">
            <span class="h-px flex-1 bg-[var(--tg-border)]" />
            <span class="text-[11px] text-[var(--tg-muted)] shrink-0">
              {{ locale === 'zh' ? '或使用免密方式登录' : 'Or sign in passwordless' }}
            </span>
            <span class="h-px flex-1 bg-[var(--tg-border)]" />
          </div>
          <div class="grid gap-2" :class="passkeyAvailable && tgLoginAvailable ? 'grid-cols-2' : 'grid-cols-1'">
            <button
              v-if="passkeyAvailable"
              type="button"
              :disabled="passkeyLoading"
              @click="handlePasskeyLogin"
              class="h-9.5 rounded text-xs font-medium tg-btn-secondary inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50"
            >
              <Loader2 v-if="passkeyLoading" class="w-3.5 h-3.5 animate-spin" />
              <Fingerprint v-else class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? 'Passkey' : 'Passkey' }}</span>
            </button>
            <button
              v-if="tgLoginAvailable"
              type="button"
              @click="hasUserSwitchedMode = true; loginMode = 'telegram'; errorMsg = ''"
              class="h-9.5 rounded text-xs font-medium tg-btn-secondary inline-flex items-center justify-center gap-1.5 cursor-pointer"
            >
              <Send class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? 'TG 审批' : 'TG Approval' }}</span>
            </button>
          </div>
        </template>
      </form>

      <!-- Footer icons -->
      <div class="flex items-center justify-center gap-2 mt-6 pt-4 border-t border-[var(--tg-border)]">
        <button type="button" @click="toggleTheme" class="w-8 h-8 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-hover)] transition-colors" :title="isDark ? (locale === 'zh' ? '切换为亮色主题' : 'Switch to light theme') : (locale === 'zh' ? '切换为暗色主题' : 'Switch to dark theme')" :aria-label="isDark ? (locale === 'zh' ? '切换为亮色主题' : 'Switch to light theme') : (locale === 'zh' ? '切换为暗色主题' : 'Switch to dark theme')">
          <Sun v-if="isDark" class="w-4 h-4" />
          <Moon v-else class="w-4 h-4" />
        </button>
        <button type="button" @click="openGithub" class="w-8 h-8 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-hover)] transition-colors" title="GitHub" aria-label="GitHub">
          <Github class="w-4 h-4" />
        </button>
        <button type="button" @click="toggleLanguage" class="h-8 px-2 rounded inline-flex items-center justify-center gap-1 text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-hover)] transition-colors" :title="locale === 'zh' ? 'Switch to English' : '切换为中文'" :aria-label="locale === 'zh' ? 'Switch to English' : '切换为中文'">
          <Globe class="w-4 h-4" />
          <span class="text-[11px] font-mono font-medium leading-none">{{ locale === 'zh' ? '中' : 'EN' }}</span>
        </button>
      </div>
    </div>
  </div>
</template>
