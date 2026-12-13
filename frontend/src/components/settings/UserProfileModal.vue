<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import Modal from '../Modal.vue'
import { changePassword, changeUsername, getTOTPStatus, setupTOTP, fetchTOTPQRCode, enableTOTP, disableTOTP } from '../../lib/api'
import { useI18n } from '../../composables/useI18n'

const { t } = useI18n()

const props = defineProps<{ isOpen: boolean }>()
const emit = defineEmits<{ (e: 'close'): void }>()
const router = useRouter()

const activeTab = ref('username')
const form = ref({
  old_password: '',
  new_password: ''
})

const usernameForm = ref({
  new_username: '',
  password: ''
})

const loading = ref(false)
const error = ref('')
const successMessage = ref('')

const handleUsernameChange = async () => {
  const token = localStorage.getItem('tg-signer-token')
  if (!token) return

  loading.value = true
  error.value = ''
  successMessage.value = ''
  try {
    const res = await changeUsername(token, usernameForm.value.new_username, usernameForm.value.password)
    successMessage.value = t('profile.usernameChanged')
    usernameForm.value.new_username = ''
    usernameForm.value.password = ''
    // If a new token is returned, update it
    if (res.access_token) {
      localStorage.setItem('tg-signer-token', res.access_token)
    }
  } catch (e: any) {
    error.value = e.message || t('profile.changeFailed')
  } finally {
    loading.value = false
  }
}

const handlePasswordChange = async () => {
  const token = localStorage.getItem('tg-signer-token')
  if (!token) return

  loading.value = true
  error.value = ''
  successMessage.value = ''
  try {
    const res = await changePassword(token, form.value.old_password, form.value.new_password)
    successMessage.value = t('profile.passwordChanged')
    form.value.old_password = ''
    form.value.new_password = ''
    if (res.access_token) {
      localStorage.setItem('tg-signer-token', res.access_token)
    }
  } catch (e: any) {
    error.value = e.message || t('profile.changeFailed')
  } finally {
    loading.value = false
  }
}

// TOTP logic
const totpEnabled = ref(false)
const qrUrl = ref('')
const totpCode = ref('')
const totpSecret = ref('')

const checkTOTP = async () => {
  const token = localStorage.getItem('tg-signer-token')
  if (!token) return
  try {
    const res = await getTOTPStatus(token)
    totpEnabled.value = res.enabled
    if (!res.enabled) {
      // Must call setup first to generate a pending secret, then fetch QR
      const setupRes = await setupTOTP(token)
      totpSecret.value = setupRes.secret || ''
      qrUrl.value = await fetchTOTPQRCode(token)
    }
  } catch (e) {
    console.error('Failed to get TOTP status', e)
  }
}

watch(() => props.isOpen, (val) => {
  if (val) {
    checkTOTP()
  } else {
    // reset state
    qrUrl.value = ''
    totpCode.value = ''
    totpSecret.value = ''
    activeTab.value = 'username'
    error.value = ''
    successMessage.value = ''
  }
})

const handleEnableTOTP = async () => {
  if (!totpCode.value) return
  const token = localStorage.getItem('tg-signer-token')
  if (!token) return

  loading.value = true
  error.value = ''
  try {
    await enableTOTP(token, totpCode.value)
    successMessage.value = t('profile.totpEnableSuccess')
    totpCode.value = ''
    await checkTOTP()
  } catch (e: any) {
    error.value = e.message || t('profile.verifyFailed')
  } finally {
    loading.value = false
  }
}

const handleDisableTOTP = async () => {
  if (!totpCode.value) return
  const token = localStorage.getItem('tg-signer-token')
  if (!token) return

  loading.value = true
  error.value = ''
  try {
    await disableTOTP(token, totpCode.value)
    successMessage.value = t('profile.totpDisableSuccess')
    totpCode.value = ''
    await checkTOTP()
  } catch (e: any) {
    error.value = e.message || t('profile.disableFailed')
  } finally {
    loading.value = false
  }
}

const handleLogout = () => {
  localStorage.removeItem('tg-signer-token')
  router.push('/login')
}
</script>

<template>
  <Modal :isOpen="isOpen" @close="$emit('close')" :title="t('profile.title')">
    <div class="inline-flex items-center p-1 mb-5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] gap-1 overflow-x-auto max-w-full">
      <button 
        @click="activeTab = 'username'; error = ''; successMessage = ''"
        class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors whitespace-nowrap"
        :class="activeTab === 'username' ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
      >{{ t('profile.changeUsername') }}</button>
      <button 
        @click="activeTab = 'password'; error = ''; successMessage = ''"
        class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors whitespace-nowrap"
        :class="activeTab === 'password' ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
      >{{ t('profile.changePassword') }}</button>
      <button 
        @click="activeTab = 'totp'; error = ''; successMessage = ''"
        class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors whitespace-nowrap"
        :class="activeTab === 'totp' ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
      >{{ t('profile.totp') }}</button>
    </div>

    <!-- Messages -->
    <div v-if="error" class="text-xs text-rose-600 dark:text-rose-400 bg-rose-500/10 p-2.5 rounded-xl border border-rose-500/25 mb-4">
      {{ error }}
    </div>
    <div v-if="successMessage" class="text-xs text-emerald-700 dark:text-emerald-400 bg-emerald-500/10 p-2.5 rounded-xl border border-emerald-500/25 mb-4">
      {{ successMessage }}
    </div>

    <!-- Username Tab -->
    <div v-if="activeTab === 'username'" class="space-y-4">
      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.newUsername') }}</label>
        <input v-model="usernameForm.new_username" type="text" :placeholder="t('profile.newUsernamePlaceholder')" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
      </div>
      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.currentPassword') }}</label>
        <input v-model="usernameForm.password" type="password" :placeholder="t('profile.currentPasswordPlaceholder')" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
      </div>
      <button 
        @click="handleUsernameChange"
        :disabled="loading || !usernameForm.new_username || !usernameForm.password"
        class="w-full mt-2 px-4 py-2 rounded-xl text-sm font-medium tg-accent-btn disabled:opacity-50"
      >
        {{ loading ? t('profile.changing') : t('profile.confirmChangeUsername') }}
      </button>
    </div>

    <!-- Password Tab -->
    <div v-else-if="activeTab === 'password'" class="space-y-4">
      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.oldPassword') }}</label>
        <input v-model="form.old_password" type="password" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
      </div>
      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.newPassword') }}</label>
        <input v-model="form.new_password" type="password" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
      </div>
      <button 
        @click="handlePasswordChange"
        :disabled="loading || !form.old_password || !form.new_password"
        class="w-full mt-2 px-4 py-2 rounded-xl text-sm font-medium tg-accent-btn disabled:opacity-50"
      >
        {{ loading ? t('profile.changing') : t('profile.confirmChangePassword') }}
      </button>
    </div>

    <!-- TOTP Tab -->
    <div v-else class="space-y-4">
      <div v-if="totpEnabled" class="space-y-4">
        <div class="flex items-center gap-2 p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/25">
          <div class="w-2 h-2 rounded-full bg-emerald-500 shrink-0"></div>
          <p class="text-sm text-emerald-700 dark:text-emerald-400 font-medium">{{ t('profile.totpEnabled') }}</p>
        </div>
        <p class="text-xs text-[var(--tg-muted)]">{{ t('profile.totpDisableHint') }}</p>
        <input v-model="totpCode" type="text" :placeholder="t('profile.totpCodePlaceholder')" maxlength="6" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm text-center font-mono tracking-widest outline-none transition-colors focus:border-[#0088cc]">
        <button 
          @click="handleDisableTOTP"
          :disabled="loading || !totpCode"
          class="w-full px-4 py-2 rounded-xl text-sm font-medium text-rose-600 dark:text-rose-400 bg-rose-500/10 border border-rose-500/25 hover:bg-rose-500/20 transition-colors disabled:opacity-50"
        >
          {{ loading ? t('settings.processing') : t('profile.disableTotp') }}
        </button>
      </div>

      <div v-else class="space-y-4">
        <div class="flex items-center gap-2 p-3 rounded-xl bg-amber-500/10 border border-amber-500/25">
          <div class="w-2 h-2 rounded-full bg-amber-500 shrink-0"></div>
          <p class="text-sm text-amber-700 dark:text-amber-300 font-medium">{{ t('profile.totpDisabled') }}</p>
        </div>
        <p class="text-xs text-[var(--tg-muted)]">{{ t('profile.totpScanHint') }}</p>
        <div v-if="qrUrl" class="flex justify-center p-4 rounded-2xl bg-white mx-auto w-max border border-[var(--tg-border)]">
          <img :src="qrUrl" alt="TOTP QR Code" class="w-36 h-36" />
        </div>
        <p v-else class="text-xs text-[var(--tg-muted)] text-center py-4">{{ t('profile.loadingQr') }}</p>
        <div v-if="totpSecret" class="mt-2 p-2.5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-center">
          <p class="text-[10px] text-[var(--tg-muted)] mb-1">{{ t('profile.manualEntry') }}</p>
          <code class="text-xs font-mono text-[var(--tg-text)] select-all break-all">{{ totpSecret }}</code>
        </div>
        <p class="text-xs text-[var(--tg-muted)]">{{ t('profile.totpVerifyHint') }}</p>
        <input v-model="totpCode" type="text" :placeholder="t('profile.totpCodePlaceholder')" maxlength="6" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm text-center font-mono tracking-widest outline-none transition-colors focus:border-[#0088cc]">
        <button 
          @click="handleEnableTOTP"
          :disabled="loading || !totpCode"
          class="w-full px-4 py-2 rounded-xl text-sm font-medium tg-accent-btn disabled:opacity-50"
        >
          {{ loading ? t('profile.verifying') : t('profile.enableTotp') }}
        </button>
      </div>
    </div>

    <template #footer>
      <button 
        @click="handleLogout"
        class="px-4 py-2 rounded-xl text-sm text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 transition-colors"
      >
        {{ t('profile.logout') }}
      </button>
      <button 
        @click="$emit('close')"
        class="px-4 py-2 rounded-xl text-sm text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
      >
        {{ t('profile.close') }}
      </button>
    </template>
  </Modal>
</template>
