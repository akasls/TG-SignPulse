<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { Copy, Fingerprint, KeyRound, LogOut, MonitorSmartphone, RefreshCw, ShieldCheck, Trash2, User } from 'lucide-vue-next'
import { decodeJwtPayload, getAuthToken } from '../lib/jwt'
import { formatWebAuthnError, isWebAuthnSupported, runPasskeyRegistration } from '../lib/webauthn'
import {
  changePassword,
  changeUsername,
  logoutSession,
  clearReadCache,
  listAuthSessions,
  revokeAuthSession,
  listPasskeys,
  getPasskeyRegisterOptions,
  verifyPasskeyRegister,
  deletePasskey,
  getTOTPStatus,
  setupTOTP,
  fetchTOTPQRCode,
  enableTOTP,
  disableTOTP,
  regenerateTOTPRecoveryCodes,
  type ActiveSessionItem,
  type PasskeyItem,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import { useAuthStore } from '../stores/auth'

const { t, locale } = useI18n()
const router = useRouter()
const toast = useToast()
const { ask } = useConfirm()
const authStore = useAuthStore()

const currentUsername = ref('')
const profileTab = ref<'username' | 'password' | 'totp' | 'passkeys' | 'sessions'>('username')
const profileLoading = ref(false)
const passkeys = ref<PasskeyItem[]>([])
const passkeysLoading = ref(false)
const passkeyRegistering = ref(false)
const newPasskeyName = ref('')
const passkeySupported = computed(() => isWebAuthnSupported())
const sessions = ref<ActiveSessionItem[]>([])
const sessionsLoading = ref(false)
const revokingJti = ref('')
const usernameForm = ref({ new_username: '', password: '' })
const passwordForm = ref({ old_password: '', new_password: '' })
const totpEnabled = ref(false)
const totpRecoveryRemaining = ref(0)
const newlyIssuedRecoveryCodes = ref<string[]>([])
const recoveryRegenPassword = ref('')
const totpQrUrl = ref('')
const totpSecret = ref('')
const totpCode = ref('')
const totpLoaded = ref(false)
let unmounted = false

const syncUsernameFromToken = () => {
  const payload = decodeJwtPayload(getAuthToken())
  currentUsername.value = String(payload?.sub || 'admin')
}

const userInitials = computed(() => {
  const raw = (currentUsername.value || 'AD').trim()
  return raw.slice(0, 2).toUpperCase()
})

const revokeTotpQrUrl = () => {
  if (totpQrUrl.value && totpQrUrl.value.startsWith('blob:')) {
    URL.revokeObjectURL(totpQrUrl.value)
  }
  totpQrUrl.value = ''
}

const loadTotpStatus = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    const res = await getTOTPStatus(token)
    if (unmounted) return
    totpEnabled.value = Boolean(res.enabled)
    totpRecoveryRemaining.value = Number(res.recovery_codes_remaining || 0)
    totpLoaded.value = true
    if (!res.enabled && profileTab.value === 'totp' && !totpQrUrl.value) {
      const setupRes = await setupTOTP(token)
      if (unmounted) return
      totpSecret.value = setupRes.secret || ''
      const nextUrl = await fetchTOTPQRCode(token)
      if (unmounted) {
        if (nextUrl.startsWith('blob:')) URL.revokeObjectURL(nextUrl)
        return
      }
      revokeTotpQrUrl()
      totpQrUrl.value = nextUrl
    }
  } catch (e: any) {
    if (!unmounted) {
      toast.error(e?.message || t('settings.loadFailed'))
    }
  }
}

onMounted(() => {
  syncUsernameFromToken()
  loadTotpStatus()
})

onUnmounted(() => {
  unmounted = true
  revokeTotpQrUrl()
})

const loadSessions = async () => {
  const token = getAuthToken()
  if (!token) return
  sessionsLoading.value = true
  try {
    const res = await listAuthSessions(token)
    if (!unmounted) {
      sessions.value = Array.isArray(res?.sessions) ? res.sessions : []
    }
  } catch (e: any) {
    if (!unmounted) {
      toast.error(e?.message || (locale.value === 'zh' ? '读取活跃设备失败' : 'Failed to load sessions'))
    }
  } finally {
    if (!unmounted) sessionsLoading.value = false
  }
}

const formatEpoch = (sec: number) => {
  if (!sec) return '-'
  const d = new Date(sec * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

const handleRevokeSingleSession = async (s: ActiveSessionItem) => {
  const ok = await ask({
    title: s.is_current
      ? (locale.value === 'zh' ? '踢下线当前设备？' : 'Sign out current device?')
      : (locale.value === 'zh' ? '强制踢下线该设备？' : 'Revoke this device session?'),
    message: s.is_current
      ? (locale.value === 'zh' ? '将注销本机登录状态并返回登录页。' : 'You will be signed out of this device.')
      : (locale.value === 'zh' ? `将立即吊销 ${s.device_name}（${s.ip_address}）的登录凭据。` : `Revokes access for ${s.device_name} (${s.ip_address}).`),
    danger: true,
    confirmText: locale.value === 'zh' ? '确认踢下线' : 'Revoke',
  })
  if (!ok) return
  const token = getAuthToken()
  if (!token) return
  revokingJti.value = s.jti
  try {
    await revokeAuthSession(token, s.jti)
    if (s.is_current) {
      clearReadCache()
      authStore.clearToken()
      router.push('/login')
      return
    }
    toast.success(locale.value === 'zh' ? '已强制踢下线该设备' : 'Device session revoked')
    await loadSessions()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '操作失败' : 'Revoke failed'))
  } finally {
    revokingJti.value = ''
  }
}

const loadPasskeys = async () => {
  const token = getAuthToken()
  if (!token) return
  passkeysLoading.value = true
  try {
    const res = await listPasskeys(token)
    if (!unmounted) passkeys.value = Array.isArray(res?.passkeys) ? res.passkeys : []
  } catch (e: any) {
    if (!unmounted) {
      toast.error(e?.message || (locale.value === 'zh' ? '读取 Passkey 失败' : 'Failed to load passkeys'))
    }
  } finally {
    if (!unmounted) passkeysLoading.value = false
  }
}

const handleRegisterPasskey = async () => {
  const token = getAuthToken()
  if (!token || passkeyRegistering.value) return
  passkeyRegistering.value = true
  try {
    const opts = await getPasskeyRegisterOptions(token)
    const attest = await runPasskeyRegistration(opts.publicKey)
    await verifyPasskeyRegister(token, {
      challenge_id: opts.challenge_id,
      name: newPasskeyName.value.trim() || undefined,
      ...attest,
    })
    newPasskeyName.value = ''
    toast.success(locale.value === 'zh' ? 'Passkey 已绑定' : 'Passkey added')
    await loadPasskeys()
  } catch (e: any) {
    toast.error(formatWebAuthnError(e, locale.value === 'zh' ? 'zh' : 'en'))
  } finally {
    passkeyRegistering.value = false
  }
}

const handleDeletePasskey = async (pk: PasskeyItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '删除 Passkey？' : 'Delete Passkey?',
    message:
      locale.value === 'zh'
        ? `删除「${pk.name}」后将无法再使用该密钥免密登录。`
        : `Remove "${pk.name}" from your account?`,
    danger: true,
    confirmText: locale.value === 'zh' ? '确认删除' : 'Delete',
  })
  if (!ok) return
  const token = getAuthToken()
  if (!token) return
  try {
    await deletePasskey(token, pk.id)
    toast.success(locale.value === 'zh' ? 'Passkey 已删除' : 'Passkey removed')
    await loadPasskeys()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '删除失败' : 'Delete failed'))
  }
}

const formatIsoTime = (iso?: string | null) => {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

const switchProfileTab = async (tab: 'username' | 'password' | 'totp' | 'passkeys' | 'sessions') => {
  profileTab.value = tab
  if (tab === 'totp') {
    await loadTotpStatus()
  } else if (tab === 'passkeys') {
    await loadPasskeys()
  } else if (tab === 'sessions') {
    await loadSessions()
  }
}

const handleUsernameChange = async () => {
  const token = getAuthToken()
  const nextName = usernameForm.value.new_username.trim()
  if (!token || !nextName || !usernameForm.value.password) return
  profileLoading.value = true
  try {
    const res = await changeUsername(token, nextName, usernameForm.value.password)
    if (res.access_token) authStore.setToken(res.access_token)
    syncUsernameFromToken()
    usernameForm.value = { new_username: '', password: '' }
    toast.success(t('profile.usernameChanged'))
  } catch (e: any) {
    toast.error(e.message || t('profile.changeFailed'))
  } finally {
    profileLoading.value = false
  }
}

const handlePasswordChange = async () => {
  const token = getAuthToken()
  if (!token || !passwordForm.value.old_password || !passwordForm.value.new_password) return
  profileLoading.value = true
  try {
    const res = await changePassword(token, passwordForm.value.old_password, passwordForm.value.new_password)
    if (res.access_token) authStore.setToken(res.access_token)
    passwordForm.value = { old_password: '', new_password: '' }
    toast.success(t('profile.passwordChanged'))
  } catch (e: any) {
    toast.error(e.message || t('profile.changeFailed'))
  } finally {
    profileLoading.value = false
  }
}

const handleEnableTOTP = async () => {
  const token = getAuthToken()
  if (!token || !totpCode.value.trim()) return
  profileLoading.value = true
  try {
    const res = await enableTOTP(token, totpCode.value.trim())
    if (res.access_token) authStore.setToken(res.access_token)
    totpCode.value = ''
    revokeTotpQrUrl()
    totpSecret.value = ''
    newlyIssuedRecoveryCodes.value = Array.isArray(res.recovery_codes) ? res.recovery_codes : []
    toast.success(t('profile.totpEnableSuccess'))
    await loadTotpStatus()
  } catch (e: any) {
    toast.error(e.message || t('profile.verifyFailed'))
  } finally {
    profileLoading.value = false
  }
}

const handleDisableTOTP = async () => {
  const token = getAuthToken()
  if (!token || !totpCode.value.trim()) return
  profileLoading.value = true
  try {
    const res = await disableTOTP(token, totpCode.value.trim())
    if (res.access_token) authStore.setToken(res.access_token)
    totpCode.value = ''
    newlyIssuedRecoveryCodes.value = []
    toast.success(t('profile.totpDisableSuccess'))
    await loadTotpStatus()
  } catch (e: any) {
    toast.error(e.message || t('profile.disableFailed'))
  } finally {
    profileLoading.value = false
  }
}

const handleRegenerateRecoveryCodes = async () => {
  const token = getAuthToken()
  if (!token || !recoveryRegenPassword.value) return
  profileLoading.value = true
  try {
    const res = await regenerateTOTPRecoveryCodes(token, recoveryRegenPassword.value)
    recoveryRegenPassword.value = ''
    newlyIssuedRecoveryCodes.value = Array.isArray(res.recovery_codes) ? res.recovery_codes : []
    toast.success(locale.value === 'zh' ? '已生成新的 8 组一次性恢复码，请妥善保存' : 'Generated 8 new one-time recovery codes')
    await loadTotpStatus()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '生成恢复码失败' : 'Failed to regenerate codes'))
  } finally {
    profileLoading.value = false
  }
}

const copyRecoveryCodes = async () => {
  if (!newlyIssuedRecoveryCodes.value.length) return
  try {
    await navigator.clipboard.writeText(newlyIssuedRecoveryCodes.value.join('\n'))
    toast.success(locale.value === 'zh' ? '已复制一次性恢复码' : 'Recovery codes copied')
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败' : 'Copy failed')
  }
}

const handleLogout = async (allSessions = false) => {
  const ok = await ask({
    title: allSessions
      ? (locale.value === 'zh' ? '注销全部登录会话？' : 'Sign out all sessions?')
      : (locale.value === 'zh' ? '退出登录？' : 'Log out?'),
    message: allSessions
      ? (locale.value === 'zh' ? '将立即吊销所有设备已签发的登录凭据，本机与其它终端均需重新登录。' : 'Immediately revokes all active JWT sessions across every device.')
      : (locale.value === 'zh' ? '将立即吊销当前会话凭据，退出后需要重新输入管理账号密码登录。' : 'Immediately revokes your current session token.'),
    confirmText: allSessions
      ? (locale.value === 'zh' ? '注销全部' : 'Sign out all')
      : t('profile.logout'),
    danger: true,
  })
  if (!ok) return
  const token = getAuthToken()
  if (token) {
    await logoutSession(token, allSessions).catch(() => {})
  }
  clearReadCache()
  authStore.clearToken()
  router.push('/login')
}
</script>

<template>
  <div class="w-full pb-4 space-y-2.5 sm:space-y-3.5">
    <!-- Compact Identity & Session Control Bar -->
    <section class="rounded tg-panel px-3 sm:px-5 py-2.5 sm:py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 sm:gap-3">
      <div class="flex items-center gap-2.5 sm:gap-3 min-w-0">
        <div class="w-9 h-9 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-center text-xs font-mono font-semibold text-[var(--tg-text)] shrink-0">
          {{ userInitials }}
        </div>
        <div class="min-w-0">
          <div class="flex items-center gap-2 min-w-0">
            <span class="text-sm font-semibold text-[var(--tg-text)] truncate">{{ currentUsername || 'admin' }}</span>
            <span
              v-if="totpLoaded"
              class="px-1.5 py-0.5 rounded text-[10px] font-medium border shrink-0"
              :class="
                totpEnabled
                  ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/25'
                  : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
              "
            >
              {{ totpEnabled ? (locale === 'zh' ? '2FA 已开启' : '2FA On') : (locale === 'zh' ? '2FA 未开启' : '2FA Off') }}
            </span>
          </div>
          <div class="text-[11px] text-[var(--tg-muted)] flex items-center gap-1.5 mt-0.5 min-w-0">
            <User class="w-3 h-3 shrink-0" />
            <span class="truncate">{{ locale === 'zh' ? '个人中心 · 管理员凭据与会话安全' : 'Profile · Admin Credentials & Sessions' }}</span>
          </div>
        </div>
      </div>

      <div class="flex items-center gap-2 shrink-0">
        <button
          type="button"
          @click="handleLogout(true)"
          class="flex-1 sm:flex-none tg-btn-secondary h-8 px-3 rounded text-xs inline-flex items-center justify-center gap-1.5 cursor-pointer"
          :title="locale === 'zh' ? '立即吊销所有设备的登录会话' : 'Revoke all sessions across devices'"
        >
          <span>{{ locale === 'zh' ? '注销全部设备' : 'Sign out all' }}</span>
        </button>
        <button
          type="button"
          @click="handleLogout(false)"
          class="flex-1 sm:flex-none h-8 px-3 rounded text-xs font-medium text-rose-400 bg-rose-500/10 border border-rose-500/25 hover:bg-rose-500/20 inline-flex items-center justify-center gap-1.5 transition-colors cursor-pointer"
        >
          <LogOut class="w-3.5 h-3.5 shrink-0" />
          <span>{{ t('profile.logout') }}</span>
        </button>
      </div>
    </section>

    <!-- Security Settings Card -->
    <section class="rounded tg-panel overflow-hidden">
      <div class="px-3.5 sm:px-5 pt-2 border-b border-[var(--tg-border)] flex items-center justify-between gap-2">
        <div class="flex items-center gap-1 overflow-x-auto no-scrollbar" role="tablist">
          <button
            type="button"
            role="tab"
            :aria-selected="profileTab === 'username'"
            @click="switchProfileTab('username')"
            class="relative h-8 sm:h-9 px-2.5 sm:px-3 text-xs whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="profileTab === 'username' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <span>{{ t('profile.changeUsername') }}</span>
            <span v-if="profileTab === 'username'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="profileTab === 'password'"
            @click="switchProfileTab('password')"
            class="relative h-8 sm:h-9 px-2.5 sm:px-3 text-xs whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="profileTab === 'password' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <span>{{ t('profile.changePassword') }}</span>
            <span v-if="profileTab === 'password'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="profileTab === 'totp'"
            @click="switchProfileTab('totp')"
            class="relative h-8 sm:h-9 px-2.5 sm:px-3 text-xs whitespace-nowrap shrink-0 transition-colors inline-flex items-center gap-1.5 cursor-pointer"
            :class="profileTab === 'totp' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <ShieldCheck class="w-3.5 h-3.5 shrink-0" :class="profileTab === 'totp' ? 'text-[var(--tg-accent)]' : ''" />
            <span>{{ t('profile.totp') }}</span>
            <span v-if="profileTab === 'totp'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="profileTab === 'passkeys'"
            @click="switchProfileTab('passkeys')"
            class="relative h-8 sm:h-9 px-2.5 sm:px-3 text-xs whitespace-nowrap shrink-0 transition-colors inline-flex items-center gap-1.5 cursor-pointer"
            :class="profileTab === 'passkeys' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <Fingerprint class="w-3.5 h-3.5 shrink-0" :class="profileTab === 'passkeys' ? 'text-[var(--tg-accent)]' : ''" />
            <span>Passkey</span>
            <span v-if="profileTab === 'passkeys'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="profileTab === 'sessions'"
            @click="switchProfileTab('sessions')"
            class="relative h-8 sm:h-9 px-2.5 sm:px-3 text-xs whitespace-nowrap shrink-0 transition-colors inline-flex items-center gap-1.5 cursor-pointer"
            :class="profileTab === 'sessions' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <MonitorSmartphone class="w-3.5 h-3.5 shrink-0" :class="profileTab === 'sessions' ? 'text-[var(--tg-accent)]' : ''" />
            <span>{{ locale === 'zh' ? '活跃设备' : 'Sessions' }}</span>
            <span v-if="profileTab === 'sessions'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
        </div>
      </div>

      <div class="p-4 sm:p-5">
        <!-- Change Username -->
        <div v-if="profileTab === 'username'" class="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
          <div class="space-y-1.5">
            <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.newUsername') }}</label>
            <input
              v-model="usernameForm.new_username"
              type="text"
              :placeholder="t('profile.newUsernamePlaceholder')"
              class="tg-input w-full h-9 rounded px-3 text-xs"
            />
          </div>
          <div class="space-y-1.5">
            <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.currentPassword') }}</label>
            <input
              v-model="usernameForm.password"
              type="password"
              :placeholder="t('profile.currentPasswordPlaceholder')"
              class="tg-input w-full h-9 rounded px-3 text-xs"
            />
          </div>
          <button
            type="button"
            @click="handleUsernameChange"
            :disabled="profileLoading || !usernameForm.new_username.trim() || !usernameForm.password"
            class="h-9 px-4 rounded text-xs font-medium tg-accent-btn disabled:opacity-50"
          >
            {{ profileLoading ? t('profile.changing') : t('profile.confirmChangeUsername') }}
          </button>
        </div>

        <!-- Change Password -->
        <div v-else-if="profileTab === 'password'" class="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
          <div class="space-y-1.5">
            <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.oldPassword') }}</label>
            <input
              v-model="passwordForm.old_password"
              type="password"
              class="tg-input w-full h-9 rounded px-3 text-xs"
            />
          </div>
          <div class="space-y-1.5">
            <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.newPassword') }}</label>
            <input
              v-model="passwordForm.new_password"
              type="password"
              class="tg-input w-full h-9 rounded px-3 text-xs"
            />
          </div>
          <button
            type="button"
            @click="handlePasswordChange"
            :disabled="profileLoading || !passwordForm.old_password || !passwordForm.new_password"
            class="h-9 px-4 rounded text-xs font-medium tg-accent-btn disabled:opacity-50"
          >
            {{ profileLoading ? t('profile.changing') : t('profile.confirmChangePassword') }}
          </button>
        </div>

        <!-- Passkey (WebAuthn) -->
        <div v-else-if="profileTab === 'passkeys'" class="space-y-3.5 max-w-2xl">
          <div
            v-if="!passkeySupported"
            class="p-2.5 rounded border border-amber-500/30 bg-amber-500/10 text-xs text-amber-300 leading-relaxed"
          >
            {{
              locale === 'zh'
                ? '当前浏览器或非 HTTPS 访问环境不支持 Passkey（请通过 HTTPS 域名或 localhost 访问）。'
                : 'Passkey requires a supported browser over HTTPS or localhost.'
            }}
          </div>

          <div class="flex flex-col sm:flex-row gap-2">
            <input
              v-model="newPasskeyName"
              type="text"
              maxlength="80"
              :placeholder="locale === 'zh' ? '密钥备注（如：MacBook Touch ID / iPhone）' : 'Key label (e.g. MacBook Touch ID)'"
              class="tg-input flex-1 h-9 rounded px-3 text-xs"
            />
            <button
              type="button"
              @click="handleRegisterPasskey"
              :disabled="!passkeySupported || passkeyRegistering"
              class="h-9 px-4 rounded text-xs font-medium tg-accent-btn inline-flex items-center justify-center gap-1.5 shrink-0 disabled:opacity-50"
            >
              <Fingerprint class="w-3.5 h-3.5" />
              <span>{{ passkeyRegistering ? (locale === 'zh' ? '等待验证...' : 'Waiting...') : (locale === 'zh' ? '添加 Passkey' : 'Add Passkey') }}</span>
            </button>
          </div>

          <div v-if="passkeysLoading && passkeys.length === 0" class="py-8 text-center text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '正在加载已绑定密钥...' : 'Loading passkeys...' }}
          </div>
          <div v-else-if="passkeys.length === 0" class="py-8 text-center text-xs text-[var(--tg-muted)] rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40">
            {{ locale === 'zh' ? '暂未绑定 Passkey。绑定后可在登录页使用指纹 / 面容 / Windows Hello 免密登录。' : 'No passkeys registered yet.' }}
          </div>
          <div v-else class="space-y-2">
            <div
              v-for="pk in passkeys"
              :key="pk.id"
              class="p-3 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 flex items-center justify-between gap-3"
            >
              <div class="min-w-0 space-y-0.5">
                <div class="text-xs font-medium text-[var(--tg-text)] truncate">{{ pk.name }}</div>
                <div class="text-[11px] text-[var(--tg-muted)] font-mono flex flex-wrap gap-x-3 gap-y-0.5">
                  <span>{{ pk.device_name }}</span>
                  <span>{{ locale === 'zh' ? '绑定' : 'Added' }}: {{ formatIsoTime(pk.created_at) }}</span>
                  <span v-if="pk.last_used_at">{{ locale === 'zh' ? '上次使用' : 'Used' }}: {{ formatIsoTime(pk.last_used_at) }}</span>
                </div>
              </div>
              <button
                type="button"
                @click="handleDeletePasskey(pk)"
                class="h-7.5 px-2.5 rounded text-[11px] text-rose-400 bg-rose-500/10 border border-rose-500/25 hover:bg-rose-500/20 inline-flex items-center gap-1 shrink-0 cursor-pointer"
              >
                <Trash2 class="w-3 h-3" />
                <span>{{ locale === 'zh' ? '删除' : 'Delete' }}</span>
              </button>
            </div>
          </div>
        </div>

        <!-- Active Device Sessions -->
        <div v-else-if="profileTab === 'sessions'" class="space-y-3">
          <div class="flex items-center justify-between gap-2">
            <p class="text-xs text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '查看当前已登录的 Web 会话，可按单台设备强制踢下线。' : 'Inspect active web sessions and revoke individual devices.' }}
            </p>
            <button
              type="button"
              @click="loadSessions"
              :disabled="sessionsLoading"
              class="tg-btn-secondary h-7.5 px-2.5 rounded text-[11px] inline-flex items-center gap-1 shrink-0 cursor-pointer disabled:opacity-50"
            >
              <RefreshCw class="w-3 h-3" :class="sessionsLoading ? 'animate-spin' : ''" />
              <span>{{ locale === 'zh' ? '刷新' : 'Refresh' }}</span>
            </button>
          </div>

          <div v-if="sessionsLoading && sessions.length === 0" class="py-8 text-center text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '正在加载活跃设备...' : 'Loading sessions...' }}
          </div>
          <div v-else-if="sessions.length === 0" class="py-8 text-center text-xs text-[var(--tg-muted)] rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40">
            {{ locale === 'zh' ? '暂无已记录的活跃会话（重新登录后自动记录）。' : 'No tracked sessions yet. Sign in again to record devices.' }}
          </div>
          <div v-else class="space-y-2">
            <div
              v-for="s in sessions"
              :key="s.jti"
              class="p-3 rounded border bg-[var(--tg-subtle)]/50 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5"
              :class="s.is_current ? 'border-emerald-500/40' : 'border-[var(--tg-border)]'"
            >
              <div class="min-w-0 space-y-1">
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="text-xs font-medium text-[var(--tg-text)]">{{ s.device_name }}</span>
                  <span
                    v-if="s.is_current"
                    class="px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-500/12 text-emerald-400 border border-emerald-500/25"
                  >
                    {{ locale === 'zh' ? '当前设备' : 'Current' }}
                  </span>
                  <span class="px-1.5 py-0.5 rounded text-[10px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-muted)]">
                    {{
                      s.login_method === 'telegram'
                        ? (locale === 'zh' ? 'TG 审批' : 'TG Approval')
                        : s.login_method === 'passkey'
                          ? 'Passkey'
                          : (locale === 'zh' ? '密码' : 'Password')
                    }}
                  </span>
                  <span
                    v-if="s.is_temporary"
                    class="px-1.5 py-0.5 rounded text-[10px] border border-amber-500/30 bg-amber-500/10 text-amber-400"
                  >
                    {{ locale === 'zh' ? '临时会话' : 'Temp' }}
                  </span>
                </div>
                <div class="text-[11px] text-[var(--tg-muted)] font-mono flex flex-wrap gap-x-3 gap-y-0.5">
                  <span>IP: {{ s.ip_address }}</span>
                  <span>{{ locale === 'zh' ? '登录' : 'In' }}: {{ formatEpoch(s.created_at) }}</span>
                  <span>{{ locale === 'zh' ? '到期' : 'Exp' }}: {{ formatEpoch(s.expires_at) }}</span>
                </div>
              </div>
              <button
                type="button"
                @click="handleRevokeSingleSession(s)"
                :disabled="revokingJti === s.jti"
                class="h-7.5 px-3 rounded text-[11px] font-medium text-rose-400 bg-rose-500/10 border border-rose-500/25 hover:bg-rose-500/20 disabled:opacity-50 shrink-0 cursor-pointer self-start sm:self-center"
              >
                {{ revokingJti === s.jti ? '...' : (locale === 'zh' ? '踢下线' : 'Revoke') }}
              </button>
            </div>
          </div>
        </div>

        <!-- TOTP 2FA -->
        <div v-else class="space-y-3.5 max-w-lg">
          <div v-if="newlyIssuedRecoveryCodes.length > 0" class="p-3 rounded bg-emerald-500/10 border border-emerald-500/30 space-y-2">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 text-xs font-medium text-emerald-400">
                <KeyRound class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '一次性 2FA 恢复码（仅展示这一次，请离线保存）' : 'One-Time 2FA Recovery Codes (Shown Once)' }}</span>
              </div>
              <button
                type="button"
                @click="copyRecoveryCodes"
                class="tg-btn-soft inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px]"
              >
                <Copy class="w-3 h-3" />
                <span>{{ locale === 'zh' ? '复制全部' : 'Copy All' }}</span>
              </button>
            </div>
            <div class="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
              <code
                v-for="code in newlyIssuedRecoveryCodes"
                :key="code"
                class="px-2 py-1 rounded bg-[var(--tg-surface)] border border-[var(--tg-border)] text-center text-xs font-mono text-[var(--tg-text)] select-all"
              >{{ code }}</code>
            </div>
          </div>

          <div v-if="totpEnabled" class="space-y-3">
            <div class="flex items-center justify-between gap-2 p-2.5 rounded bg-emerald-500/10 border border-emerald-500/25">
              <div class="flex items-center gap-2">
                <span class="w-2 h-2 rounded-full bg-emerald-500 shrink-0"></span>
                <span class="text-xs text-emerald-400 font-medium">{{ t('profile.totpEnabled') }}</span>
              </div>
              <span class="text-[11px] font-mono text-[var(--tg-muted)]">
                {{ locale === 'zh' ? `剩余恢复码：${totpRecoveryRemaining}` : `Recovery codes: ${totpRecoveryRemaining}` }}
              </span>
            </div>

            <details class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] px-3 py-2">
              <summary class="text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none">
                {{ locale === 'zh' ? '重新生成一次性恢复码' : 'Regenerate Recovery Codes' }}
              </summary>
              <div class="mt-2.5 flex gap-2">
                <input
                  v-model="recoveryRegenPassword"
                  type="password"
                  :placeholder="t('profile.currentPasswordPlaceholder')"
                  class="tg-input flex-1 h-8 rounded px-2.5 text-xs"
                />
                <button
                  type="button"
                  @click="handleRegenerateRecoveryCodes"
                  :disabled="profileLoading || !recoveryRegenPassword"
                  class="h-8 px-3 rounded text-xs font-medium tg-accent-btn disabled:opacity-50"
                >
                  {{ locale === 'zh' ? '重新生成' : 'Regenerate' }}
                </button>
              </div>
            </details>

            <p class="text-xs text-[var(--tg-muted)]">{{ t('profile.totpDisableHint') }}</p>
            <div class="flex gap-2">
              <input
                v-model="totpCode"
                type="text"
                :placeholder="t('profile.totpCodePlaceholder')"
                maxlength="6"
                class="tg-input flex-1 h-9 rounded px-3 text-xs font-mono tracking-widest"
              />
              <button
                type="button"
                @click="handleDisableTOTP"
                :disabled="profileLoading || !totpCode.trim()"
                class="h-9 px-4 rounded text-xs font-medium text-rose-400 bg-rose-500/10 border border-rose-500/25 hover:bg-rose-500/20 disabled:opacity-50"
              >
                {{ profileLoading ? t('settings.processing') : t('profile.disableTotp') }}
              </button>
            </div>
          </div>

          <div v-else class="space-y-3">
            <div class="flex items-center gap-2 p-2.5 rounded bg-amber-500/10 border border-amber-500/25">
              <span class="w-2 h-2 rounded-full bg-amber-500 shrink-0"></span>
              <span class="text-xs text-amber-400 font-medium">{{ t('profile.totpDisabled') }}</span>
            </div>
            <p class="text-xs text-[var(--tg-muted)]">{{ t('profile.totpScanHint') }}</p>
            <div class="flex flex-col sm:flex-row sm:items-center gap-3">
              <div v-if="totpQrUrl" class="p-2 rounded bg-white border border-[var(--tg-border)] shrink-0 self-start">
                <img :src="totpQrUrl" :alt="locale === 'zh' ? '两步验证二维码' : 'TOTP QR Code'" class="w-28 h-28" />
              </div>
              <div v-if="totpSecret" class="flex-1 min-w-0 p-3 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
                <p class="text-[10px] text-[var(--tg-muted)] mb-1">{{ t('profile.manualEntry') }}</p>
                <code class="text-xs font-mono text-[var(--tg-text)] select-all break-all">{{ totpSecret }}</code>
              </div>
            </div>
            <div class="flex flex-col sm:flex-row gap-2">
              <input
                v-model="totpCode"
                type="text"
                :placeholder="t('profile.totpCodePlaceholder')"
                maxlength="6"
                class="tg-input flex-1 min-w-0 h-9 rounded px-3 text-xs font-mono tracking-widest"
              />
              <button
                type="button"
                @click="handleEnableTOTP"
                :disabled="profileLoading || !totpCode.trim()"
                class="h-9 px-4 rounded text-xs font-medium tg-accent-btn disabled:opacity-50 shrink-0"
              >
                {{ profileLoading ? t('profile.verifying') : t('profile.enableTotp') }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
