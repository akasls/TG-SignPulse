<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { ArrowLeft, Clock, Loader2, Send, ShieldCheck } from 'lucide-vue-next'
import { cancelTelegramLogin, pollTelegramLogin, requestTelegramLogin } from '../lib/api'
import { useAuthStore } from '../stores/auth'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'

const props = defineProps<{
  initialUsername?: string
}>()

const emit = defineEmits<{
  (e: 'back'): void
  (e: 'success'): void
}>()

const authStore = useAuthStore()
const { locale } = useI18n()
const toast = useToast()

const username = ref(props.initialUsername || '')
const temporary = ref(true)
const requesting = ref(false)
const errorMsg = ref('')

const pending = ref<{
  requestId: string
  pollSecret: string
  verifyCode: string
  remainingSeconds: number
} | null>(null)

let pollTimer: ReturnType<typeof setInterval> | null = null
let countdownTimer: ReturnType<typeof setInterval> | null = null
let isPollingNow = false

const stopTimers = () => {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  if (countdownTimer) {
    clearInterval(countdownTimer)
    countdownTimer = null
  }
}

const cancelPending = async (silent = false) => {
  const cur = pending.value
  stopTimers()
  pending.value = null
  if (cur) {
    await cancelTelegramLogin({ request_id: cur.requestId, poll_secret: cur.pollSecret }).catch(() => {})
    if (!silent) {
      toast.info(locale.value === 'zh' ? '已取消本次 Telegram 登录审批' : 'Telegram login request cancelled')
    }
  }
}

const pollOnce = async () => {
  if (!pending.value || isPollingNow) return
  isPollingNow = true
  const cur = pending.value
  try {
    const data = await pollTelegramLogin({
      request_id: cur.requestId,
      poll_secret: cur.pollSecret,
    })
    if (!pending.value || pending.value.requestId !== cur.requestId) return

    if (data.status === 'approved' && data.access_token) {
      stopTimers()
      pending.value = null
      authStore.setToken(data.access_token)
      toast.success(locale.value === 'zh' ? 'Telegram 审批通过，登录成功' : 'Approved via Telegram')
      emit('success')
      return
    }

    if (data.status === 'rejected') {
      stopTimers()
      pending.value = null
      errorMsg.value =
        locale.value === 'zh'
          ? '登录请求已被拒绝或数字不匹配，请确认后重试'
          : 'Request rejected or wrong code selected'
      toast.error(errorMsg.value)
      return
    }

    if (data.status === 'expired') {
      stopTimers()
      pending.value = null
      errorMsg.value =
        locale.value === 'zh' ? '审批已超时，请重新发起请求' : 'Approval timed out, please retry'
      toast.info(errorMsg.value)
      return
    }

    if (typeof data.remaining_seconds === 'number') {
      pending.value.remainingSeconds = data.remaining_seconds
    }
  } catch (err: any) {
    const msg = String(err?.message || '')
    if (msg.includes('404') || msg.includes('不存在') || msg.includes('失效')) {
      stopTimers()
      pending.value = null
      errorMsg.value =
        locale.value === 'zh' ? '审批已失效，请重新发起' : 'Approval expired, please retry'
    }
  } finally {
    isPollingNow = false
  }
}

const handleRequest = async () => {
  if (requesting.value) return
  const cleanUser = username.value.trim()
  if (!cleanUser) {
    errorMsg.value = locale.value === 'zh' ? '请输入管理员用户名' : 'Please enter username'
    return
  }

  errorMsg.value = ''
  requesting.value = true
  try {
    const data = await requestTelegramLogin({
      username: cleanUser,
      temporary: temporary.value,
    })
    pending.value = {
      requestId: data.request_id,
      pollSecret: data.poll_secret,
      verifyCode: data.verify_code,
      remainingSeconds: data.expires_in || 120,
    }

    stopTimers()
    countdownTimer = setInterval(() => {
      if (!pending.value) {
        stopTimers()
        return
      }
      if (pending.value.remainingSeconds > 1) {
        pending.value.remainingSeconds -= 1
      } else {
        pending.value.remainingSeconds = 0
        if (countdownTimer) {
          clearInterval(countdownTimer)
          countdownTimer = null
        }
        pollOnce()
      }
    }, 1000)

    pollTimer = setInterval(() => {
      if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return
      pollOnce()
    }, 2000)
  } catch (err: any) {
    errorMsg.value =
      err?.message || (locale.value === 'zh' ? '发起 Telegram 审批失败' : 'Failed to send approval request')
    toast.error(errorMsg.value)
  } finally {
    requesting.value = false
  }
}

const handleBack = async () => {
  await cancelPending(true)
  emit('back')
}

onUnmounted(() => {
  cancelPending(true)
})
</script>

<template>
  <div class="space-y-3.5">
    <div
      v-if="errorMsg"
      class="text-xs text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded px-3 py-2 leading-snug"
    >
      {{ errorMsg }}
    </div>

    <!-- Step 1: Request approval -->
    <form v-if="!pending" class="space-y-3.5" @submit.prevent="handleRequest">
      <div>
        <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">
          {{ locale === 'zh' ? '管理员用户名' : 'Admin Username' }}
        </label>
        <input
          v-model="username"
          type="text"
          required
          autofocus
          autocomplete="username"
          :placeholder="locale === 'zh' ? '请输入用户名' : 'Enter username'"
          class="tg-input w-full h-9.5 rounded text-sm px-3"
          @input="errorMsg = ''"
        />
      </div>

      <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer select-none">
        <input v-model="temporary" type="checkbox" class="h-3.5 w-3.5 accent-emerald-500 rounded cursor-pointer" />
        <span>
          {{ locale === 'zh' ? '临时会话登录（短期自动失效，适合陌生或公用设备）' : 'Temporary session (auto-expires quickly)' }}
        </span>
      </label>

      <button
        type="submit"
        :disabled="requesting"
        class="w-full h-10 rounded text-sm font-medium tg-accent-btn inline-flex items-center justify-center gap-2 disabled:opacity-50"
      >
        <Loader2 v-if="requesting" class="w-4 h-4 animate-spin" />
        <Send v-else class="w-4 h-4" />
        <span>
          {{
            requesting
              ? (locale === 'zh' ? '正在发送审批...' : 'Sending request...')
              : (locale === 'zh' ? '发送 Telegram 审批请求' : 'Send Telegram Approval')
          }}
        </span>
      </button>

      <button
        type="button"
        @click="handleBack"
        class="w-full h-9 rounded text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-hover)] inline-flex items-center justify-center gap-1.5 transition-colors cursor-pointer"
      >
        <ArrowLeft class="w-3.5 h-3.5" />
        <span>{{ locale === 'zh' ? '返回密码登录' : 'Back to password login' }}</span>
      </button>
    </form>

    <!-- Step 2: Display 2-digit verify code -->
    <div v-else class="space-y-3.5">
      <div class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 p-4 text-center space-y-2.5">
        <div class="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--tg-text)]">
          <ShieldCheck class="w-4 h-4 text-[var(--tg-accent)]" />
          <span>{{ locale === 'zh' ? '请在 Telegram 中点击下方对应数字' : 'Tap the matching number in Telegram' }}</span>
        </div>

        <div class="text-4xl font-bold font-mono tracking-[0.2em] text-[var(--tg-text)] py-1.5 select-none">
          {{ pending.verifyCode }}
        </div>

        <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">
          {{
            locale === 'zh'
              ? '若账号匹配且已开启 Telegram 审批登录，消息已发送至您的 Telegram。请核对设备与 IP 后点击对应数字，点错或拒绝将立即拦截。'
              : 'If the account is valid and TG login is enabled, check Telegram, verify the device/IP, and tap the matching code.'
          }}
        </p>

        <div class="inline-flex items-center gap-1.5 text-[11px] text-[var(--tg-muted)] pt-0.5">
          <Loader2 class="w-3 h-3 animate-spin" />
          <span>
            {{
              locale === 'zh'
                ? `等待审批中 · 剩余 ${pending.remainingSeconds} 秒`
                : `Waiting · ${pending.remainingSeconds}s left`
            }}
          </span>
          <span v-if="temporary" class="inline-flex items-center gap-0.5 text-[var(--tg-text)]/80">
            · <Clock class="w-3 h-3" /> {{ locale === 'zh' ? '临时会话' : 'Temp' }}
          </span>
        </div>
      </div>

      <div class="grid grid-cols-2 gap-2">
        <button
          type="button"
          @click="cancelPending(false)"
          class="h-9 rounded text-xs tg-btn-secondary cursor-pointer"
        >
          {{ locale === 'zh' ? '取消审批' : 'Cancel' }}
        </button>
        <button
          type="button"
          @click="handleBack"
          class="h-9 rounded text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-hover)] transition-colors cursor-pointer"
        >
          {{ locale === 'zh' ? '返回密码登录' : 'Back' }}
        </button>
      </div>
    </div>
  </div>
</template>
