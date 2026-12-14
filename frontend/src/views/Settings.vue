<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import {
  getGlobalSettings,
  saveGlobalSettings,
  testPushNotification,
  testProxyConnectivity,
  triggerDailyDigest,
  getTelegramConfig,
  saveTelegramConfig,
  resetTelegramConfig,
  getAIConfig,
  saveAIConfig,
  testAIConnection,
  exportAllConfigs,
  importAllConfigs,
  listConfigSnapshots,
  createConfigSnapshot,
  restoreConfigSnapshot,
  deleteConfigSnapshot,
  getStorageStats,
  runStorageCleanup,
  changePassword,
  changeUsername,
  getTOTPStatus,
  setupTOTP,
  fetchTOTPQRCode,
  enableTOTP,
  disableTOTP,
  type ConfigSnapshotItem,
  type StorageStatsResponse,
} from '../lib/api'
import { History, RotateCcw, Trash2, Archive, HardDrive, Sparkles, ShieldCheck, LogOut, SlidersHorizontal, Bell, KeyRound } from 'lucide-vue-next'
import CustomSelect from '../components/CustomSelect.vue'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'

const { t, locale } = useI18n()
const router = useRouter()
const toast = useToast()
const { ask } = useConfirm()

// Clean adaptive tabbed navigation for Settings (eliminates wall-of-cards overload)
type SettingsSection = 'account' | 'general' | 'notify' | 'api' | 'data'
const activeSection = ref<SettingsSection>('account')
const settingsNav = [
  { id: 'account' as const, icon: ShieldCheck, zh: '账号与安全', en: 'Account & Security' },
  { id: 'general' as const, icon: SlidersHorizontal, zh: '常规与网络', en: 'General & Network' },
  { id: 'notify' as const, icon: Bell, zh: '通知推送', en: 'Notifications' },
  { id: 'api' as const, icon: KeyRound, zh: 'AI 与 TG API', en: 'AI & TG API' },
  { id: 'data' as const, icon: HardDrive, zh: '备份与存储', en: 'Backup & Storage' },
]

// ===== Merged Personal Account & Security (formerly UserProfileModal) =====
const profileTab = ref<'username' | 'password' | 'totp'>('username')
const profileLoading = ref(false)
const usernameForm = ref({ new_username: '', password: '' })
const passwordForm = ref({ old_password: '', new_password: '' })
const totpEnabled = ref(false)
const totpQrUrl = ref('')
const totpSecret = ref('')
const totpCode = ref('')
const totpLoaded = ref(false)

const loadTotpStatus = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const res = await getTOTPStatus(token)
    totpEnabled.value = Boolean(res.enabled)
    totpLoaded.value = true
    if (!res.enabled && profileTab.value === 'totp' && !totpQrUrl.value) {
      const setupRes = await setupTOTP(token)
      totpSecret.value = setupRes.secret || ''
      totpQrUrl.value = await fetchTOTPQRCode(token)
    }
  } catch {}
}

const switchProfileTab = async (tab: 'username' | 'password' | 'totp') => {
  profileTab.value = tab
  if (tab === 'totp') {
    await loadTotpStatus()
  }
}

const handleUsernameChange = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !usernameForm.value.new_username || !usernameForm.value.password) return
  profileLoading.value = true
  try {
    const res = await changeUsername(token, usernameForm.value.new_username, usernameForm.value.password)
    if (res.access_token) localStorage.setItem('tg-signer-token', res.access_token)
    usernameForm.value = { new_username: '', password: '' }
    showToast(t('profile.usernameChanged'))
  } catch (e: any) {
    showToast(e.message || t('profile.changeFailed'), true)
  } finally {
    profileLoading.value = false
  }
}

const handlePasswordChange = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !passwordForm.value.old_password || !passwordForm.value.new_password) return
  profileLoading.value = true
  try {
    const res = await changePassword(token, passwordForm.value.old_password, passwordForm.value.new_password)
    if (res.access_token) localStorage.setItem('tg-signer-token', res.access_token)
    passwordForm.value = { old_password: '', new_password: '' }
    showToast(t('profile.passwordChanged'))
  } catch (e: any) {
    showToast(e.message || t('profile.changeFailed'), true)
  } finally {
    profileLoading.value = false
  }
}

const handleEnableTOTP = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !totpCode.value) return
  profileLoading.value = true
  try {
    await enableTOTP(token, totpCode.value)
    totpCode.value = ''
    totpQrUrl.value = ''
    totpSecret.value = ''
    showToast(t('profile.totpEnableSuccess'))
    await loadTotpStatus()
  } catch (e: any) {
    showToast(e.message || t('profile.verifyFailed'), true)
  } finally {
    profileLoading.value = false
  }
}

const handleDisableTOTP = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !totpCode.value) return
  profileLoading.value = true
  try {
    await disableTOTP(token, totpCode.value)
    totpCode.value = ''
    showToast(t('profile.totpDisableSuccess'))
    await loadTotpStatus()
  } catch (e: any) {
    showToast(e.message || t('profile.disableFailed'), true)
  } finally {
    profileLoading.value = false
  }
}

const handleLogout = async () => {
  const ok = await ask({
    title: locale.value === 'zh' ? '退出登录？' : 'Log out?',
    message: locale.value === 'zh' ? '退出后需要重新输入管理账号密码登录。' : 'You will need to log in again.',
    confirmText: t('profile.logout'),
    danger: true,
  })
  if (!ok) return
  localStorage.removeItem('tg-signer-token')
  router.push('/login')
}

const settings = ref({
  checkInterval: '',
  logDays: 7,
  dataDir: '',
  proxy: '',
  concurrency: 1,
  webChatDialogLimit: 25,
  webChatMessageLimit: 20,
  webChatIdleTtl: 90,
  botEnabled: false,
  botLoginNotify: false,
  botTaskFailure: false,
  notifyChannel: 'telegram',
  notifyChannels: [] as string[],
  notifyBarkUrl: '',
  notifyWebhookUrl: '',
  notifyWebhookPreset: 'custom',
  notifyCooldownMinutes: 0,
  notifyQuietHours: '',
  notifyTitlePrefix: '',
  controlBotEnabled: false,
  botToken: '',
  botChatId: '',
  botThreadId: '',
  dailyDigestEnabled: false,
  dailyDigestTime: '22:00',
  accountHealthCheckEnabled: false,
  accountHealthCheckTime: '07:30',
})

const tgConfig = ref({
  api_id: '',
  api_hash: ''
})

const aiConfig = ref({
  base_url: '',
  model: '',
  api_key: ''
})

const loading = ref(false)
const tgLoading = ref(false)
const aiLoading = ref(false)
const dataLoading = ref(false)
const pushTesting = ref(false)
const proxyTesting = ref(false)
const digestSending = ref(false)

const snapshots = ref<ConfigSnapshotItem[]>([])
const snapshotsLoading = ref(false)
const snapshotCreating = ref(false)
const snapshotRestoringId = ref<string | null>(null)
const snapshotLabel = ref('')

const storageStats = ref<StorageStatsResponse | null>(null)
const storageCleaning = ref(false)

const loadStorageStats = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    storageStats.value = await getStorageStats(token)
  } catch (e) {
    console.error('Failed to load storage stats', e)
  }
}

const handleStorageCleanup = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || storageCleaning.value) return
  storageCleaning.value = true
  try {
    const res = await runStorageCleanup(token, {
      clear_cache: true,
      trim_history_days: settings.value.logDays || 30,
      vacuum_db: true,
    })
    storageStats.value = res.stats
    const freedKb = (res.freed_bytes / 1024).toFixed(1)
    showToast(
      locale.value === 'zh'
        ? `瘦身完成：清理缓存 ${res.removed_files} 项、过期日志 ${res.pruned_entries} 条，释放 ${freedKb} KB`
        : `Cleanup done: ${res.removed_files} cache file(s), ${res.pruned_entries} log(s), freed ${freedKb} KB`
    )
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '存储瘦身失败' : 'Storage cleanup failed'), true)
  } finally {
    storageCleaning.value = false
  }
}

const storageBarColor = (key: string) => {
  switch (key) {
    case 'sessions':
      return 'bg-[#0088cc] dark:bg-[#5eb5f7]'
    case 'logs_history':
      return 'bg-emerald-500'
    case 'backups':
      return 'bg-amber-500'
    case 'cache':
      return 'bg-rose-400'
    default:
      return 'bg-slate-400 dark:bg-slate-500'
  }
}

const loadSnapshots = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  snapshotsLoading.value = true
  try {
    const rows = await listConfigSnapshots(token)
    snapshots.value = Array.isArray(rows) ? rows : []
  } catch (e) {
    console.error('Failed to load config snapshots', e)
  } finally {
    snapshotsLoading.value = false
  }
}

const formatSnapshotTime = (iso: string) => {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(locale.value === 'zh' ? 'zh-CN' : 'en-US', { hour12: false })
}

const formatBytes = (bytes: number) => {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`
  return `${(bytes / 1024).toFixed(1)} KB`
}

const handleCreateSnapshot = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || snapshotCreating.value) return
  snapshotCreating.value = true
  try {
    await createConfigSnapshot(token, snapshotLabel.value.trim())
    snapshotLabel.value = ''
    showToast(locale.value === 'zh' ? '已创建配置快照' : 'Configuration snapshot created')
    await loadSnapshots()
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '创建快照失败' : 'Failed to create snapshot'), true)
  } finally {
    snapshotCreating.value = false
  }
}

const handleRestoreSnapshot = async (snap: ConfigSnapshotItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '回滚配置快照' : 'Restore Snapshot',
    message:
      locale.value === 'zh'
        ? `确定要回滚到「${snap.label || snap.id}」（${formatSnapshotTime(snap.created_at)}）吗？当前同名工作流与全局设置将被覆盖。`
        : `Restore snapshot "${snap.label || snap.id}"? Matching workflows and global settings will be overwritten.`,
    danger: true,
  })
  if (!ok) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  snapshotRestoringId.value = snap.id
  try {
    const res = await restoreConfigSnapshot(token, snap.id)
    showToast(res.message || (locale.value === 'zh' ? '快照已回滚' : 'Snapshot restored'))
    await loadAllSettings()
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '回滚失败' : 'Restore failed'), true)
  } finally {
    snapshotRestoringId.value = null
  }
}

const handleDeleteSnapshot = async (snap: ConfigSnapshotItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '删除配置快照' : 'Delete Snapshot',
    message:
      locale.value === 'zh'
        ? `确定删除快照「${snap.label || snap.id}」吗？`
        : `Delete snapshot "${snap.label || snap.id}"?`,
    danger: true,
  })
  if (!ok) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    await deleteConfigSnapshot(token, snap.id)
    showToast(locale.value === 'zh' ? '已删除快照' : 'Snapshot deleted')
    await loadSnapshots()
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '删除快照失败' : 'Failed to delete snapshot'), true)
  }
}

const showToast = (msg: string, isError = false) => {
  if (isError) toast.error(msg)
  else toast.success(msg)
}

const loadAllSettings = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return

  try {
    const [res, tgRes, aiRes] = await Promise.all([
      getGlobalSettings(token),
      getTelegramConfig(token).catch(() => null),
      getAIConfig(token).catch(() => null)
    ])
    settings.value.checkInterval = res.sign_interval ? String(res.sign_interval) : ''
    settings.value.logDays = res.log_retention_days || 7
    settings.value.dataDir = res.data_dir || ''
    settings.value.proxy = res.global_proxy || ''
    settings.value.concurrency = res.tg_global_concurrency || 1
    settings.value.webChatDialogLimit = res.web_chat_dialog_limit || 25
    settings.value.webChatMessageLimit = res.web_chat_message_limit || 20
    settings.value.webChatIdleTtl = res.web_chat_idle_ttl_seconds || 90
    settings.value.botEnabled = res.telegram_bot_notify_enabled || false
    settings.value.botLoginNotify = res.telegram_bot_login_notify_enabled || false
    settings.value.botTaskFailure = res.telegram_bot_task_failure_enabled ?? true
    settings.value.notifyChannel = res.notify_channel || 'telegram'
    settings.value.notifyChannels = Array.isArray(res.notify_channels) ? res.notify_channels : []
    settings.value.notifyBarkUrl = res.notify_bark_url || ''
    settings.value.notifyWebhookUrl = res.notify_webhook_url || ''
    settings.value.notifyWebhookPreset = res.notify_webhook_preset || 'custom'
    settings.value.notifyCooldownMinutes = Number(res.notify_cooldown_minutes || 0)
    settings.value.notifyQuietHours = res.notify_quiet_hours || ''
    settings.value.notifyTitlePrefix = res.notify_title_prefix || ''
    settings.value.controlBotEnabled = Boolean(res.control_bot_enabled)
    settings.value.botToken = res.telegram_bot_token || ''
    settings.value.botChatId = res.telegram_bot_chat_id || ''
    settings.value.botThreadId = res.telegram_bot_message_thread_id ? String(res.telegram_bot_message_thread_id) : ''
    settings.value.dailyDigestEnabled = Boolean(res.daily_digest_enabled)
    settings.value.dailyDigestTime = res.daily_digest_time || '22:00'
    settings.value.accountHealthCheckEnabled = Boolean(res.account_health_check_enabled)
    settings.value.accountHealthCheckTime = res.account_health_check_time || '07:30'

    if (tgRes && tgRes.is_custom) {
      tgConfig.value.api_id = tgRes.api_id
      tgConfig.value.api_hash = tgRes.api_hash
    }

    if (aiRes && aiRes.has_config) {
      aiConfig.value.base_url = aiRes.base_url || ''
      aiConfig.value.model = aiRes.model || ''
    }

  } catch (e) {
    console.error('Failed to load settings', e)
  }
}

onMounted(async () => {
  await Promise.all([loadAllSettings(), loadSnapshots(), loadStorageStats(), loadTotpStatus()])
})

const saveSettings = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return

  loading.value = true
  try {
    await saveGlobalSettings(token, {
      sign_interval: settings.value.checkInterval ? parseInt(settings.value.checkInterval) : null,
      log_retention_days: settings.value.logDays,
      data_dir: settings.value.dataDir || null,
      global_proxy: settings.value.proxy || null,
      tg_global_concurrency: settings.value.concurrency || 1,
      web_chat_dialog_limit: settings.value.webChatDialogLimit || 25,
      web_chat_message_limit: settings.value.webChatMessageLimit || 20,
      web_chat_idle_ttl_seconds: settings.value.webChatIdleTtl || 90,
    })
    showToast(t('settings.saveSuccess'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    loading.value = false
  }
}

const botLoading = ref(false)

const saveBotSettings = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return

  botLoading.value = true
  try {
    await saveGlobalSettings(token, {
      telegram_bot_notify_enabled: settings.value.botEnabled,
      telegram_bot_login_notify_enabled: settings.value.botLoginNotify,
      telegram_bot_task_failure_enabled: settings.value.botTaskFailure,
      notify_channel: settings.value.notifyChannel || 'telegram',
      notify_channels: settings.value.notifyChannels,
      notify_bark_url: settings.value.notifyBarkUrl || null,
      notify_webhook_url: settings.value.notifyWebhookUrl || null,
      notify_webhook_preset: settings.value.notifyWebhookPreset || 'custom',
      notify_cooldown_minutes: Math.max(0, Math.min(Number(settings.value.notifyCooldownMinutes || 0), 1440)),
      notify_quiet_hours: settings.value.notifyQuietHours.trim(),
      notify_title_prefix: settings.value.notifyTitlePrefix.trim(),
      control_bot_enabled: settings.value.controlBotEnabled,
      telegram_bot_token: settings.value.botToken || null,
      telegram_bot_chat_id: settings.value.botChatId || null,
      telegram_bot_message_thread_id: settings.value.botThreadId ? parseInt(settings.value.botThreadId) : null,
      daily_digest_enabled: settings.value.dailyDigestEnabled,
      daily_digest_time: settings.value.dailyDigestTime || '22:00',
      account_health_check_enabled: settings.value.accountHealthCheckEnabled,
      account_health_check_time: settings.value.accountHealthCheckTime || '07:30',
    })
    showToast(t('settings.saveSuccess'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    botLoading.value = false
  }
}

const handleTestProxy = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  proxyTesting.value = true
  try {
    const res = await testProxyConnectivity(token, settings.value.proxy.trim() || null)
    showToast(res.message, !res.ok)
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '代理连通性测试失败' : 'Proxy test failed'), true)
  } finally {
    proxyTesting.value = false
  }
}

const handleTriggerDigest = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  digestSending.value = true
  try {
    const res = await triggerDailyDigest(token)
    showToast(res.message || (locale.value === 'zh' ? '今日汇总已推送' : 'Daily digest sent'))
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '推送每日汇总失败' : 'Failed to send digest'), true)
  } finally {
    digestSending.value = false
  }
}

const handleTestPush = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  pushTesting.value = true
  try {
    const res = await testPushNotification(token, {
      notify_channel: settings.value.notifyChannel || 'telegram',
      telegram_bot_token: settings.value.botToken || null,
      telegram_bot_chat_id: settings.value.botChatId || null,
      telegram_bot_message_thread_id: settings.value.botThreadId ? parseInt(settings.value.botThreadId) : null,
      notify_bark_url: settings.value.notifyBarkUrl || null,
      notify_webhook_url: settings.value.notifyWebhookUrl || null,
    })
    showToast(res.message || (locale.value === 'zh' ? '测试推送已发送' : 'Test push sent'))
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '测试推送失败' : 'Test push failed'), true)
  } finally {
    pushTesting.value = false
  }
}

const saveTgConfig = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  tgLoading.value = true
  try {
    await saveTelegramConfig(token, { api_id: tgConfig.value.api_id, api_hash: tgConfig.value.api_hash })
    showToast(t('settings.tgConfigSaved'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    tgLoading.value = false
  }
}

const resetTgConfig = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!(await ask({ message: t('settings.resetConfirm'), danger: true }))) return
  tgLoading.value = true
  try {
    await resetTelegramConfig(token)
    tgConfig.value.api_id = ''
    tgConfig.value.api_hash = ''
    showToast(t('settings.resetSuccess'))
  } catch (e: any) {
    showToast(e.message || t('settings.resetFailed'), true)
  } finally {
    tgLoading.value = false
  }
}

const saveAiConfig = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  aiLoading.value = true
  try {
    await saveAIConfig(token, {
      base_url: aiConfig.value.base_url || undefined,
      model: aiConfig.value.model || undefined,
      api_key: aiConfig.value.api_key || undefined
    })
    showToast(t('settings.aiConfigSaved'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    aiLoading.value = false
  }
}

const testAi = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  aiLoading.value = true
  try {
    const res = await testAIConnection(token)
    if (res && res.success === false) {
      showToast(res.message || t('settings.testFailed'), true)
    } else {
      showToast(res.message || t('settings.testSuccess'))
    }
  } catch (e: any) {
    showToast(e.message || t('settings.testFailed'), true)
  } finally {
    aiLoading.value = false
  }
}

const handleExport = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  dataLoading.value = true
  try {
    const jsonStr = await exportAllConfigs(token)
    const blob = new Blob([jsonStr], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `tg-signpulse-export-${new Date().toISOString().split('T')[0]}.json`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    showToast(t('settings.exportSuccess'))
  } catch (e: any) {
    showToast(e.message || t('settings.exportFailed'), true)
  } finally {
    dataLoading.value = false
  }
}

const handleImport = async (e: Event) => {
  const target = e.target as HTMLInputElement
  if (!target.files || !target.files[0]) return
  const file = target.files[0]
  const reader = new FileReader()
  reader.onload = async (ev) => {
    const jsonStr = ev.target?.result as string
    const token = localStorage.getItem('tg-signer-token') || ''
    dataLoading.value = true
    try {
      await importAllConfigs(token, jsonStr, true)
      showToast(t('settings.importSuccess'))
    } catch (err: any) {
      showToast(err.message || t('settings.importFailed'), true)
    } finally {
      dataLoading.value = false
    }
  }
  reader.readAsText(file)
}
</script>

<template>
  <div class="max-w-5xl mx-auto pb-12">
    <!-- Clean Editorial Page Header -->
    <div class="mb-6">
      <h1 class="text-lg font-semibold tracking-tight text-[var(--tg-text)]">
        {{ locale === 'zh' ? '系统设置' : 'Settings' }}
      </h1>
      <p class="text-xs text-[var(--tg-muted)] mt-1">
        {{ locale === 'zh' ? '按模块管理账号安全、运行网络、通知推送、API 与本地备份' : 'Manage security, runtime, notifications, APIs, and backups' }}
      </p>
    </div>

    <div class="flex flex-col md:flex-row gap-6 items-start">
      <!-- Adaptive Settings Nav: Horizontal Pills (< md) / Sticky Left Menu (>= md) -->
      <nav class="w-full md:w-[200px] shrink-0 flex md:flex-col gap-1 overflow-x-auto no-scrollbar pb-1 md:pb-0 md:sticky md:top-5">
        <button
          v-for="item in settingsNav"
          :key="item.id"
          type="button"
          @click="activeSection = item.id"
          class="inline-flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium whitespace-nowrap transition-colors shrink-0 md:w-full text-left"
          :class="
            activeSection === item.id
              ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] border border-[var(--tg-border)] shadow-2xs font-semibold'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-surface)]/60 border border-transparent'
          "
        >
          <component :is="item.icon" class="w-4 h-4 shrink-0" />
          <span>{{ locale === 'zh' ? item.zh : item.en }}</span>
        </button>
      </nav>

      <!-- Focused Single-Category Content Column -->
      <div class="flex-1 min-w-0 w-full space-y-6">
        <!-- 账号与安全（原个人中心合并至此） -->
        <section v-if="activeSection === 'account'" class="rounded-2xl tg-panel p-5 sm:p-6">
      <div class="mb-4 border-b border-[var(--tg-border)] pb-3 flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <ShieldCheck class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
          <div>
            <h2 class="text-sm font-semibold text-[var(--tg-text)]">{{ t('profile.title') }}</h2>
            <p class="text-[11px] text-[var(--tg-muted)] mt-0.5">
              {{ locale === 'zh' ? '管理后台登录用户名、密码、两步验证 (2FA) 与退出登录' : 'Manage admin username, password, 2FA, and sign out' }}
            </p>
          </div>
        </div>
        <button
          type="button"
          @click="handleLogout"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium text-rose-600 dark:text-rose-400 bg-rose-500/10 border border-rose-500/20 hover:bg-rose-500/20 transition-colors"
        >
          <LogOut class="w-3.5 h-3.5" />
          <span>{{ t('profile.logout') }}</span>
        </button>
      </div>

      <div class="inline-flex items-center p-1 mb-4 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] gap-1">
        <button
          type="button"
          @click="switchProfileTab('username')"
          class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors"
          :class="profileTab === 'username' ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
        >{{ t('profile.changeUsername') }}</button>
        <button
          type="button"
          @click="switchProfileTab('password')"
          class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors"
          :class="profileTab === 'password' ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
        >{{ t('profile.changePassword') }}</button>
        <button
          type="button"
          @click="switchProfileTab('totp')"
          class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors inline-flex items-center gap-1.5"
          :class="profileTab === 'totp' ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
        >
          <span>{{ t('profile.totp') }}</span>
          <span
            v-if="totpLoaded"
            class="w-1.5 h-1.5 rounded-full"
            :class="totpEnabled ? 'bg-emerald-500' : 'bg-amber-400'"
          ></span>
        </button>
      </div>

      <!-- Change Username -->
      <div v-if="profileTab === 'username'" class="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
        <div class="space-y-1">
          <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.newUsername') }}</label>
          <input v-model="usernameForm.new_username" type="text" :placeholder="t('profile.newUsernamePlaceholder')" class="w-full h-9 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 text-xs outline-none focus:border-[#0088cc]">
        </div>
        <div class="space-y-1">
          <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.currentPassword') }}</label>
          <input v-model="usernameForm.password" type="password" :placeholder="t('profile.currentPasswordPlaceholder')" class="w-full h-9 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 text-xs outline-none focus:border-[#0088cc]">
        </div>
        <button
          type="button"
          @click="handleUsernameChange"
          :disabled="profileLoading || !usernameForm.new_username || !usernameForm.password"
          class="h-9 px-4 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
        >
          {{ profileLoading ? t('profile.changing') : t('profile.confirmChangeUsername') }}
        </button>
      </div>

      <!-- Change Password -->
      <div v-else-if="profileTab === 'password'" class="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
        <div class="space-y-1">
          <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.oldPassword') }}</label>
          <input v-model="passwordForm.old_password" type="password" class="w-full h-9 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 text-xs outline-none focus:border-[#0088cc]">
        </div>
        <div class="space-y-1">
          <label class="text-xs text-[var(--tg-muted)] block">{{ t('profile.newPassword') }}</label>
          <input v-model="passwordForm.new_password" type="password" class="w-full h-9 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 text-xs outline-none focus:border-[#0088cc]">
        </div>
        <button
          type="button"
          @click="handlePasswordChange"
          :disabled="profileLoading || !passwordForm.old_password || !passwordForm.new_password"
          class="h-9 px-4 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
        >
          {{ profileLoading ? t('profile.changing') : t('profile.confirmChangePassword') }}
        </button>
      </div>

      <!-- TOTP 2FA -->
      <div v-else class="space-y-3 max-w-lg">
        <div v-if="totpEnabled" class="space-y-3">
          <div class="flex items-center gap-2 p-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/25">
            <span class="w-2 h-2 rounded-full bg-emerald-500 shrink-0"></span>
            <span class="text-xs text-emerald-700 dark:text-emerald-400 font-medium">{{ t('profile.totpEnabled') }}</span>
          </div>
          <p class="text-xs text-[var(--tg-muted)]">{{ t('profile.totpDisableHint') }}</p>
          <div class="flex gap-2">
            <input v-model="totpCode" type="text" :placeholder="t('profile.totpCodePlaceholder')" maxlength="6" class="flex-1 h-9 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 text-xs font-mono tracking-widest outline-none focus:border-[#0088cc]">
            <button
              type="button"
              @click="handleDisableTOTP"
              :disabled="profileLoading || !totpCode"
              class="h-9 px-4 rounded-xl text-xs font-medium text-rose-600 dark:text-rose-400 bg-rose-500/10 border border-rose-500/25 hover:bg-rose-500/20 disabled:opacity-50"
            >
              {{ profileLoading ? t('settings.processing') : t('profile.disableTotp') }}
            </button>
          </div>
        </div>

        <div v-else class="space-y-3">
          <div class="flex items-center gap-2 p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/25">
            <span class="w-2 h-2 rounded-full bg-amber-500 shrink-0"></span>
            <span class="text-xs text-amber-700 dark:text-amber-300 font-medium">{{ t('profile.totpDisabled') }}</span>
          </div>
          <p class="text-xs text-[var(--tg-muted)]">{{ t('profile.totpScanHint') }}</p>
          <div class="flex flex-wrap items-center gap-4">
            <div v-if="totpQrUrl" class="p-2.5 rounded-xl bg-white border border-[var(--tg-border)] shrink-0">
              <img :src="totpQrUrl" alt="TOTP QR Code" class="w-28 h-28" />
            </div>
            <div v-if="totpSecret" class="flex-1 min-w-[200px] p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
              <p class="text-[10px] text-[var(--tg-muted)] mb-1">{{ t('profile.manualEntry') }}</p>
              <code class="text-xs font-mono text-[var(--tg-text)] select-all break-all">{{ totpSecret }}</code>
            </div>
          </div>
          <div class="flex gap-2">
            <input v-model="totpCode" type="text" :placeholder="t('profile.totpCodePlaceholder')" maxlength="6" class="flex-1 h-9 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 text-xs font-mono tracking-widest outline-none focus:border-[#0088cc]">
            <button
              type="button"
              @click="handleEnableTOTP"
              :disabled="profileLoading || !totpCode"
              class="h-9 px-4 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
            >
              {{ profileLoading ? t('profile.verifying') : t('profile.enableTotp') }}
            </button>
          </div>
        </div>
      </div>
    </section>

    <!-- 常规与网络 -->
    <section v-else-if="activeSection === 'general'" class="rounded-2xl tg-panel p-5 sm:p-6">
          <div class="mb-5 border-b border-[var(--tg-border)] pb-3 flex items-center justify-between">
            <div>
              <h2 class="text-sm font-semibold text-[var(--tg-text)]">{{ t('settings.general') }}</h2>
              <p class="text-[11px] text-[var(--tg-muted)] mt-0.5">{{ t('settings.generalDesc') }}</p>
            </div>
            <span v-if="loading" class="text-xs text-[var(--tg-muted)]">{{ t('settings.saving') }}</span>
          </div>
          <div class="space-y-5">
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.logRetention') }}</label>
              <input v-model="settings.logDays" type="number" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.dataDir') }}</label>
              <input v-model="settings.dataDir" type="text" placeholder="/data" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc] placeholder:text-[var(--tg-muted)]">
            </div>
            <div class="space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.proxy') }}</label>
                <button
                  type="button"
                  @click="handleTestProxy"
                  :disabled="proxyTesting || !settings.proxy.trim()"
                  class="px-2.5 py-0.5 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[#0088cc] dark:text-[#5eb5f7] hover:border-[#0088cc] disabled:opacity-40"
                >
                  {{ proxyTesting ? (locale === 'zh' ? '测试中...' : 'Testing...') : (locale === 'zh' ? '测试连通性' : 'Test Proxy') }}
                </button>
              </div>
              <input v-model="settings.proxy" type="text" placeholder="socks5://127.0.0.1:1080" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm font-mono outline-none transition-colors focus:border-[#0088cc] placeholder:text-[var(--tg-muted)]">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.concurrency') }}</label>
              <input v-model.number="settings.concurrency" type="number" min="1" max="10" :placeholder="t('settings.concurrencyPlaceholder')" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc] placeholder:text-[var(--tg-muted)]">
            </div>
            <div class="pt-3 border-t border-[var(--tg-border)] grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.webChatDialogLimit') }}</label>
                <input v-model.number="settings.webChatDialogLimit" type="number" min="5" max="80" placeholder="25" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm font-mono outline-none transition-colors focus:border-[#0088cc]">
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.webChatMessageLimit') }}</label>
                <input v-model.number="settings.webChatMessageLimit" type="number" min="5" max="60" placeholder="20" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm font-mono outline-none transition-colors focus:border-[#0088cc]">
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.webChatIdleTtl') }}</label>
                <input v-model.number="settings.webChatIdleTtl" type="number" min="15" max="1800" placeholder="90" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm font-mono outline-none transition-colors focus:border-[#0088cc]">
              </div>
            </div>
            <div class="pt-2">
              <button @click="saveSettings" :disabled="loading" class="w-full py-2.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50">{{ loading ? t('settings.saving') : t('settings.saveGeneral') }}</button>
            </div>
          </div>
        </section>

        <!-- AI 与 Telegram API -->
        <div v-else-if="activeSection === 'api'" class="space-y-6">
        <!-- Telegram API -->
        <section class="rounded-2xl tg-panel p-5 sm:p-6 flex-1 flex flex-col">
          <div class="mb-5 border-b border-[var(--tg-border)] pb-3 flex items-center justify-between">
            <div>
              <h2 class="text-sm font-semibold text-[var(--tg-text)]">{{ t('settings.tgApi') }}</h2>
              <p class="text-[11px] text-[var(--tg-muted)] mt-0.5">{{ t('settings.tgApiDesc') }}</p>
            </div>
            <button @click="resetTgConfig" :disabled="tgLoading" class="px-3 py-1 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] transition-colors disabled:opacity-50">{{ t('settings.resetDefault') }}</button>
          </div>
          <div class="space-y-5 flex-1 flex flex-col">
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">API ID</label>
              <input v-model="tgConfig.api_id" type="password" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">API Hash</label>
              <input v-model="tgConfig.api_hash" type="password" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
            </div>
            <div class="p-3 rounded-xl bg-amber-500/10 border border-amber-500/25 text-xs text-amber-800 dark:text-amber-300 leading-relaxed">
              <p>由于默认 API 可能存在大量自动化操作，如果该 API 的请求账号出现多个被封可能影响整个 API 权重！为了你的账号安全，我强烈建议你申请一个自己的开发者 API，申请地址：<a href="https://my.telegram.org/auth" target="_blank" rel="noopener" class="underline hover:opacity-80 font-medium">https://my.telegram.org/auth</a></p>
            </div>
            <div class="pt-2 mt-auto">
              <button @click="saveTgConfig" :disabled="tgLoading || !tgConfig.api_id || !tgConfig.api_hash" class="w-full py-2.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50">{{ tgLoading ? t('settings.saving') : t('settings.saveTgConfig') }}</button>
            </div>
          </div>
        </section>
        <!-- AI 模型配置 -->
        <section class="rounded-2xl tg-panel p-5 sm:p-6">
          <div class="mb-5 border-b border-[var(--tg-border)] pb-3 flex items-center justify-between">
            <div>
              <h2 class="text-sm font-semibold text-[var(--tg-text)]">{{ t('settings.aiConfig') }}</h2>
              <p class="text-[11px] text-[var(--tg-muted)] mt-0.5">{{ t('settings.aiDesc') }}</p>
            </div>
            <button @click="testAi" :disabled="aiLoading" class="px-3 py-1 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] transition-colors disabled:opacity-50">{{ t('settings.testConnection') }}</button>
          </div>
          <div class="space-y-5">
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.apiBaseUrl') }}</label>
              <input v-model="aiConfig.base_url" type="text" placeholder="https://api.openai.com/v1" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.model') }}</label>
              <input v-model="aiConfig.model" type="text" placeholder="gpt-4o-mini" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.apiKey') }}</label>
              <input v-model="aiConfig.api_key" type="password" placeholder="sk-..." class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
            </div>
            <div class="pt-2">
              <button @click="saveAiConfig" :disabled="aiLoading" class="w-full py-2.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50">{{ aiLoading ? t('settings.saving') : t('settings.saveAiConfig') }}</button>
            </div>
          </div>
        </section>

        </div>

        <!-- 系统推送通知（Telegram Bot / Bark / Webhook） -->
        <section v-else-if="activeSection === 'notify'" class="rounded-2xl tg-panel p-5 sm:p-6 flex-1">
          <div class="mb-5 border-b border-[var(--tg-border)] pb-3 flex items-center justify-between gap-2">
            <div>
              <h2 class="text-sm font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '通知推送中心' : 'Push Notification Center' }}</h2>
              <p class="text-[11px] text-[var(--tg-muted)] mt-0.5">{{ locale === 'zh' ? '统一配置 Telegram Bot / Bark / Webhook 推送渠道与定时报告' : 'Configure Telegram Bot, Bark, or Webhook alerts and daily digests' }}</p>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <button
                type="button"
                @click="handleTestPush"
                :disabled="pushTesting"
                class="px-3 py-1 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] transition-colors disabled:opacity-50"
              >
                {{ pushTesting ? (locale === 'zh' ? '发送中...' : 'Sending...') : (locale === 'zh' ? '测试推送' : 'Test Push') }}
              </button>
              <button
                type="button"
                @click="settings.botEnabled = !settings.botEnabled"
                :aria-label="locale === 'zh' ? '启用或关闭通知推送' : 'Toggle push notifications'"
                class="relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors focus:outline-none"
                :class="settings.botEnabled ? 'bg-[#0088cc] dark:bg-[#5eb5f7]' : 'bg-slate-300 dark:bg-slate-700'"
              >
                <span class="inline-block h-3.5 w-3.5 transform rounded-full bg-white transition-transform" :class="settings.botEnabled ? 'translate-x-4' : 'translate-x-1'" />
              </button>
            </div>
          </div>

          <div class="space-y-4">
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '推送渠道' : 'Push Channel' }}</label>
              <div class="grid grid-cols-3 gap-1.5">
                <button
                  v-for="ch in [
                    { id: 'telegram', label: 'Telegram Bot' },
                    { id: 'bark', label: 'Bark' },
                    { id: 'webhook', label: 'Webhook' },
                  ]"
                  :key="ch.id"
                  type="button"
                  @click="settings.notifyChannel = ch.id"
                  class="py-1.5 rounded-xl text-xs border transition-colors"
                  :class="
                    settings.notifyChannel === ch.id
                      ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/40 font-medium'
                      : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:text-[var(--tg-text)]'
                  "
                >
                  {{ ch.label }}
                </button>
              </div>
            </div>

            <template v-if="settings.notifyChannel === 'telegram'">
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.botToken') }}</label>
                <input v-model="settings.botToken" type="password" placeholder="123456:ABC-DEF..." class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.targetChatId') }}</label>
                <input v-model="settings.botChatId" type="text" placeholder="-1001234567890" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.threadId') }}</label>
                <input v-model="settings.botThreadId" type="text" :placeholder="t('settings.threadIdPlaceholder')" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-[#0088cc]">
              </div>
            </template>

            <div v-else-if="settings.notifyChannel === 'bark'" class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">Bark URL</label>
              <input v-model="settings.notifyBarkUrl" type="text" placeholder="https://api.day.app/your_key/" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm font-mono outline-none transition-colors focus:border-[#0088cc]">
            </div>

            <div v-else class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">Webhook URL</label>
              <input v-model="settings.notifyWebhookUrl" type="text" placeholder="https://example.com/hook?title={title}&body={body}" class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm font-mono outline-none transition-colors focus:border-[#0088cc]">
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-1 items-end">
                <div class="space-y-1">
                  <label class="text-[11px] text-[var(--tg-muted)] block">{{ locale === 'zh' ? '平台报文预设' : 'Webhook Preset' }}</label>
                  <CustomSelect
                    v-model="settings.notifyWebhookPreset"
                    size="sm"
                    :options="[
                      { value: 'custom', label: locale === 'zh' ? '自定义 JSON ({title, body, url})' : 'Custom JSON' },
                      { value: 'serverchan', label: locale === 'zh' ? 'Server酱 (title / desp)' : 'ServerChan' },
                      { value: 'pushplus', label: 'PushPlus (title / content)' },
                      { value: 'ntfy', label: 'ntfy (HTTP Header + Text)' },
                      { value: 'wecom', label: locale === 'zh' ? '企业微信机器人 (Markdown)' : 'WeCom Bot' },
                      { value: 'feishu', label: locale === 'zh' ? '飞书群机器人 (Text)' : 'Feishu Bot' },
                      { value: 'dingtalk', label: locale === 'zh' ? '钉钉群机器人 (Text)' : 'DingTalk Bot' },
                    ]"
                  />
                </div>
                <p class="text-[10px] text-[var(--tg-muted)] pb-1">{{ locale === 'zh' ? '含 {title}/{body} 时发 GET，否则按所选平台格式发 POST。' : 'Uses GET for URL placeholders, otherwise formatted POST.' }}</p>
              </div>
            </div>

            <!-- Multi-Channel Simultaneous Dispatch & Cooldown -->
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 items-end">
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">
                  {{ locale === 'zh' ? '多渠道同时推送（选填，留空仅用主渠道）' : 'Multi-Channel Fan-out (Optional)' }}
                </label>
                <div class="flex flex-wrap gap-3 text-xs text-[var(--tg-text)] py-1.5">
                  <label v-for="ch in [{ id: 'telegram', label: 'Telegram' }, { id: 'bark', label: 'Bark' }, { id: 'webhook', label: 'Webhook' }]" :key="ch.id" class="inline-flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" :value="ch.id" v-model="settings.notifyChannels" class="w-3.5 h-3.5 accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ ch.label }}</span>
                  </label>
                </div>
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">
                  {{ locale === 'zh' ? '同任务失败告警冷却 (分钟，0=不去重)' : 'Failure Alert Cooldown (min, 0=off)' }}
                </label>
                <input
                  v-model.number="settings.notifyCooldownMinutes"
                  type="number"
                  min="0"
                  max="1440"
                  placeholder="0"
                  class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-xs font-mono outline-none focus:border-[#0088cc]"
                />
              </div>
            </div>

            <!-- Optional Lightweight Telegram Control Bot -->
            <div class="p-3 rounded-xl bg-[var(--tg-subtle)]/75 border border-[var(--tg-border)] space-y-1.5">
              <label class="flex items-center justify-between gap-2 cursor-pointer">
                <span class="text-xs font-medium text-[var(--tg-text)]">
                  {{ locale === 'zh' ? '启用 Telegram Bot 远程微控（仅响应上方 Chat ID 白名单）' : 'Enable Telegram Control Bot (Whitelisted Chat ID Only)' }}
                </span>
                <input v-model="settings.controlBotEnabled" type="checkbox" class="w-4 h-4 accent-[#0088cc] dark:accent-[#5eb5f7] rounded" />
              </label>
              <p class="text-[11px] text-[var(--tg-muted)] font-mono">
                {{ locale === 'zh' ? '支持指令：/status · /tasks · /run 任务名 · /pause · /resume · /ram（关闭时零内存占用）' : 'Commands: /status · /tasks · /run · /pause · /resume · /ram (0 RAM when off)' }}
              </p>
            </div>

            <div class="flex flex-wrap gap-x-6 gap-y-3 pt-2">
              <label class="flex items-center gap-2 cursor-pointer group">
                <input v-model="settings.botLoginNotify" type="checkbox" class="w-4 h-4 accent-[#0088cc] dark:accent-[#5eb5f7] rounded">
                <span class="text-sm text-[var(--tg-text)]">{{ t('settings.loginFailNotify') }}</span>
              </label>
              <label class="flex items-center gap-2 cursor-pointer group">
                <input v-model="settings.botTaskFailure" type="checkbox" class="w-4 h-4 accent-[#0088cc] dark:accent-[#5eb5f7] rounded">
                <span class="text-sm text-[var(--tg-text)]">{{ t('settings.taskFailNotify') }}</span>
              </label>
            </div>

            <!-- Scheduled Daily Digest & Account Health Check (aligned time inputs) -->
            <div class="pt-3 border-t border-[var(--tg-border)] space-y-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <label class="flex items-center gap-2 cursor-pointer">
                  <input v-model="settings.dailyDigestEnabled" type="checkbox" class="w-4 h-4 accent-[#0088cc] dark:accent-[#5eb5f7] rounded">
                  <span class="text-xs font-medium text-[var(--tg-text)]">
                    {{ locale === 'zh' ? '每日签到汇总日报（不刷屏总结当日成功/失败与积分）' : 'Daily Digest Summary' }}
                  </span>
                </label>
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    @click="handleTriggerDigest"
                    :disabled="digestSending"
                    class="h-7 px-2.5 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] disabled:opacity-50"
                  >
                    {{ digestSending ? (locale === 'zh' ? '发送中...' : 'Sending...') : (locale === 'zh' ? '立即发一次' : 'Send Now') }}
                  </button>
                  <input
                    v-model="settings.dailyDigestTime"
                    type="time"
                    :aria-label="locale === 'zh' ? '每日汇总发送时间' : 'Daily digest time'"
                    class="h-7 w-[92px] px-2 rounded-lg text-xs font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                  />
                </div>
              </div>

              <div class="flex flex-wrap items-center justify-between gap-2">
                <label class="flex items-center gap-2 cursor-pointer">
                  <input v-model="settings.accountHealthCheckEnabled" type="checkbox" class="w-4 h-4 accent-[#0088cc] dark:accent-[#5eb5f7] rounded">
                  <span class="text-xs font-medium text-[var(--tg-text)]">
                    {{ locale === 'zh' ? '账号 Session 每日轻巡检（检测到掉线立即推送告警）' : 'Daily Account Session Health Check' }}
                  </span>
                </label>
                <input
                  v-model="settings.accountHealthCheckTime"
                  type="time"
                  :aria-label="locale === 'zh' ? '账号轻巡检时间' : 'Health check time'"
                  class="h-7 w-[92px] px-2 rounded-lg text-xs font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                />
              </div>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 items-end">
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">
                  {{ locale === 'zh' ? '通知标题前缀（多机识别）' : 'Alert Title Prefix' }}
                </label>
                <input
                  v-model="settings.notifyTitlePrefix"
                  type="text"
                  maxlength="40"
                  placeholder="[VPS-SG]"
                  class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-xs font-mono outline-none focus:border-[#0088cc]"
                />
              </div>
              <div class="space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <label class="text-xs text-[var(--tg-muted)] block">
                    {{ locale === 'zh' ? '夜间免打扰时段' : 'Global Quiet Hours' }}
                  </label>
                  <div class="flex items-center gap-1">
                    <button
                      type="button"
                      @click="settings.notifyQuietHours = '23:00-07:00'"
                      class="px-1.5 py-0.5 rounded-md text-[10px] font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc]"
                    >
                      23-07
                    </button>
                    <button
                      type="button"
                      @click="settings.notifyQuietHours = ''"
                      class="px-1.5 py-0.5 rounded-md text-[10px] bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:border-[#0088cc]"
                    >
                      {{ locale === 'zh' ? '关' : 'Off' }}
                    </button>
                  </div>
                </div>
                <input
                  v-model="settings.notifyQuietHours"
                  type="text"
                  placeholder="23:00-07:00"
                  class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-xs font-mono outline-none focus:border-[#0088cc]"
                />
              </div>
            </div>

            <!-- Live Push Notification Preview Bubble -->
            <div class="p-3 rounded-xl bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] space-y-1">
              <div class="flex items-center justify-between gap-2 text-[10px] text-[var(--tg-muted)]">
                <span>{{ locale === 'zh' ? '推送样式实时预览' : 'Live Alert Preview' }}</span>
                <span class="font-mono">
                  {{ (settings.notifyChannels.length ? settings.notifyChannels.join(' + ') : settings.notifyChannel).toUpperCase() }}{{ settings.notifyQuietHours ? ` · 静默 ${settings.notifyQuietHours}` : '' }}{{ settings.notifyCooldownMinutes > 0 ? ` · 冷却 ${settings.notifyCooldownMinutes}m` : '' }}
                </span>
              </div>
              <div class="text-xs font-semibold text-[var(--tg-text)] truncate">
                {{ settings.notifyTitlePrefix.trim() ? `${settings.notifyTitlePrefix.trim()} ` : '' }}TG-SignPulse 工作流执行失败
              </div>
              <div class="text-[11px] text-[var(--tg-muted)] font-mono">
                工作流: Emby 每日签到 · 失败账号: 1/3
              </div>
            </div>

            <div class="pt-2">
              <button @click="saveBotSettings" :disabled="botLoading" class="w-full py-2.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50">{{ botLoading ? t('settings.saving') : t('settings.saveChanges') }}</button>
            </div>
          </div>
        </section>
      <!-- 数据管理与本地配置快照 -->
      <section v-else-if="activeSection === 'data'" class="rounded-2xl tg-panel p-5 sm:p-6 space-y-6">
        <div class="p-3 rounded-xl bg-emerald-500/8 border border-emerald-500/20 flex items-center gap-2 text-xs text-emerald-700 dark:text-emerald-300">
          <ShieldCheck class="w-4 h-4 shrink-0" />
          <span>{{ locale === 'zh' ? '安全保护：导出的配置 JSON 已自动脱敏，不包含账号 Session 凭据、API 密钥或代理密码。' : 'Security: Exported config JSON is scrubbed and never includes account sessions, API keys, or proxy passwords.' }}</span>
        </div>
        <div class="border-b border-[var(--tg-border)] pb-3 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 class="text-sm font-semibold text-[var(--tg-text)]">{{ t('settings.dataManagement') }}</h2>
            <p class="text-xs text-[var(--tg-muted)] mt-0.5">{{ t('settings.dataManagementDesc') }}</p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button
              @click="handleExport"
              :disabled="dataLoading"
              class="px-4 py-2 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
            >
              {{ dataLoading ? t('settings.processing') : t('settings.exportJson') }}
            </button>

            <label
              class="inline-flex items-center justify-center px-4 py-2 rounded-xl text-xs font-medium text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc] transition-colors cursor-pointer"
              :class="dataLoading ? 'opacity-50 pointer-events-none' : ''"
            >
              <span>{{ t('settings.importJson') }}</span>
              <input
                type="file"
                accept="application/json"
                @change="handleImport"
                class="hidden"
                :disabled="dataLoading"
              />
            </label>
          </div>
        </div>

        <!-- 本地配置快照与一键回滚 -->
        <div class="space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <History class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
              <div>
                <h3 class="text-xs font-semibold text-[var(--tg-text)]">
                  {{ locale === 'zh' ? '配置快照与一键回滚（最多保留 10 份）' : 'Configuration Snapshots & Rollback (Last 10)' }}
                </h3>
                <p class="text-[11px] text-[var(--tg-muted)]">
                  {{ locale === 'zh' ? '批量修改任务前留存一份快照，出问题可秒级恢复全部工作流与设置。' : 'Save a point-in-time snapshot before bulk edits for instant rollback.' }}
                </p>
              </div>
            </div>
            <div class="flex items-center gap-2 w-full sm:w-auto">
              <input
                v-model="snapshotLabel"
                type="text"
                maxlength="80"
                :placeholder="locale === 'zh' ? '快照备注（可选，如：批量修改前）' : 'Optional note (e.g. before edits)'"
                @keydown.enter.prevent="handleCreateSnapshot"
                class="flex-1 sm:w-64 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-1.5 text-xs outline-none focus:border-[#0088cc]"
              />
              <button
                type="button"
                @click="handleCreateSnapshot"
                :disabled="snapshotCreating"
                class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-medium tg-accent-btn shrink-0 disabled:opacity-50"
              >
                <Archive class="w-3.5 h-3.5" />
                <span>{{ snapshotCreating ? (locale === 'zh' ? '创建中...' : 'Saving...') : (locale === 'zh' ? '创建快照' : 'Create Snapshot') }}</span>
              </button>
            </div>
          </div>

          <div v-if="snapshotsLoading" class="py-6 text-center text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '正在加载本地快照...' : 'Loading snapshots...' }}
          </div>

          <div
            v-else-if="snapshots.length === 0"
            class="rounded-xl border border-dashed border-[var(--tg-border)] bg-[var(--tg-subtle)]/60 px-4 py-5 text-center text-xs text-[var(--tg-muted)]"
          >
            {{ locale === 'zh' ? '暂无本地配置快照，点击右上角「创建快照」即可备份当前全部工作流与系统设置。' : 'No snapshots yet. Click "Create Snapshot" to save a recovery point.' }}
          </div>

          <div v-else class="divide-y divide-[var(--tg-border)] rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 overflow-hidden">
            <div
              v-for="snap in snapshots"
              :key="snap.id"
              class="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 hover:bg-[var(--tg-subtle)] transition-colors"
            >
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-xs font-medium text-[var(--tg-text)] truncate">
                    {{ snap.label || (locale === 'zh' ? '手动配置快照' : 'Manual Snapshot') }}
                  </span>
                  <span class="text-[10px] font-mono px-1.5 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
                    {{ snap.id }}
                  </span>
                </div>
                <div class="flex flex-wrap items-center gap-2.5 mt-1 text-[11px] text-[var(--tg-muted)]">
                  <span class="font-mono">{{ formatSnapshotTime(snap.created_at) }}</span>
                  <span>·</span>
                  <span>{{ locale === 'zh' ? `工作流 ${snap.workflows_count}` : `${snap.workflows_count} workflows` }}</span>
                  <span v-if="snap.sign_tasks_count > 0">· {{ locale === 'zh' ? `旧签到 ${snap.sign_tasks_count}` : `${snap.sign_tasks_count} legacy` }}</span>
                  <span>· {{ formatBytes(snap.size_bytes) }}</span>
                </div>
              </div>
              <div class="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  @click="handleRestoreSnapshot(snap)"
                  :disabled="snapshotRestoringId === snap.id"
                  class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-medium bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors disabled:opacity-50"
                >
                  <RotateCcw class="w-3 h-3" />
                  <span>{{ snapshotRestoringId === snap.id ? (locale === 'zh' ? '回滚中...' : 'Restoring...') : (locale === 'zh' ? '一键回滚' : 'Restore') }}</span>
                </button>
                <button
                  type="button"
                  @click="handleDeleteSnapshot(snap)"
                  :aria-label="locale === 'zh' ? '删除快照' : 'Delete snapshot'"
                  class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-rose-500 hover:bg-rose-500/10 transition-colors"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- VPS 存储空间分析与一键瘦身 -->
        <div
          v-if="storageStats"
          class="pt-5 border-t border-[var(--tg-border)] space-y-3"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <HardDrive class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
              <div>
                <h3 class="text-xs font-semibold text-[var(--tg-text)]">
                  {{ locale === 'zh' ? 'VPS 存储空间占用与一键瘦身' : 'VPS Storage Footprint & Cleanup' }}
                </h3>
                <p class="text-[11px] text-[var(--tg-muted)] font-mono">
                  {{ locale === 'zh' ? `总计 ${storageStats.total_mb} MB（${storageStats.file_count} 个文件）` : `Total ${storageStats.total_mb} MB (${storageStats.file_count} files)` }}
                </p>
              </div>
            </div>
            <button
              type="button"
              @click="handleStorageCleanup"
              :disabled="storageCleaning"
              class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors disabled:opacity-50"
            >
              <Sparkles class="w-3.5 h-3.5" />
              <span>{{ storageCleaning ? (locale === 'zh' ? '瘦身中...' : 'Cleaning...') : (locale === 'zh' ? '清理缓存并压缩数据库' : 'Clean Cache & Vacuum DB') }}</span>
            </button>
          </div>

          <!-- Segmented Bar -->
          <div class="h-2.5 w-full rounded-full overflow-hidden bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex">
            <div
              v-for="cat in storageStats.categories"
              :key="cat.key"
              v-show="cat.bytes > 0"
              :title="`${cat.label}: ${formatBytes(cat.bytes)} (${cat.file_count})`"
              :class="storageBarColor(cat.key)"
              :style="{ width: `${Math.max(2, (cat.bytes / Math.max(storageStats.total_bytes, 1)) * 100)}%` }"
              class="h-full transition-all"
            />
          </div>

          <!-- Breakdown Chips -->
          <div class="grid grid-cols-2 sm:grid-cols-5 gap-2">
            <div
              v-for="cat in storageStats.categories"
              :key="cat.key"
              class="px-2.5 py-2 rounded-xl bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] flex flex-col gap-0.5"
            >
              <div class="flex items-center gap-1.5 text-[11px] text-[var(--tg-muted)]">
                <span class="w-2 h-2 rounded-full shrink-0" :class="storageBarColor(cat.key)" />
                <span class="truncate">{{ cat.label }}</span>
              </div>
              <div class="text-xs font-semibold font-mono text-[var(--tg-text)]">
                {{ formatBytes(cat.bytes) }}
                <span class="text-[10px] font-normal text-[var(--tg-muted)]">({{ cat.file_count }})</span>
              </div>
            </div>
          </div>
        </div>
      </section>
      </div>
    </div>
  </div>
</template>
