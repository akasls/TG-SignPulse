<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ChevronRight } from 'lucide-vue-next'
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import {
  getGlobalSettings,
  saveGlobalSettings,
  getGlobalVars,
  saveGlobalVars,
  testCaptchaProvider,
  detectTelegramBotChatId,
  testPushNotification,
  testProxyConnectivity,
  triggerDailyDigest,
  triggerDailyCatchup,
  triggerAccountWarmup,
  getTelegramConfig,
  saveTelegramConfig,
  resetTelegramConfig,
  getAIConfig,
  saveAIConfig,
  testAIConnection,
} from '../lib/api'
import CustomSelect from '../components/CustomSelect.vue'
import AsyncChunkFallback from '../components/AsyncChunkFallback.vue'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'

const SettingsAgentApiSection = defineAsyncComponent({
  loader: () => import('../components/settings/SettingsAgentApiSection.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})
const SettingsBackupSection = defineAsyncComponent({
  loader: () => import('../components/settings/SettingsBackupSection.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})
const SettingsProxyPoolSection = defineAsyncComponent({
  loader: () => import('../components/settings/SettingsProxyPoolSection.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})

const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const settings = ref({
  checkInterval: '',
  logDays: 7,
  dataDir: '',
  proxy: '',
  concurrency: 1,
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
  telegramLoginEnabled: false,
  telegramLoginTempMinutes: 120,
  preferredLoginMethod: 'password' as 'password' | 'passkey' | 'telegram',
  botToken: '',
  botChatId: '',
  botThreadId: '',
  dailyDigestEnabled: false,
  dailyDigestTime: '22:00',
  accountHealthCheckEnabled: false,
  accountHealthCheckTime: '07:30',
  dailyCatchupEnabled: false,
  dailyCatchupTime: '21:30',
  proxyStrictNoDirect: false,
  proxyAutoFailover: true,
  proxyHealthCheckEnabled: false,
  proxyHealthCheckIntervalHours: 6,
  spambotCheckEnabled: false,
  humanizeTyping: false,
  dailyAccountActionBudget: 0,
  alphaRadarEnabled: false,
  alphaRadarChats: '',
  alphaRadarMinScore: 5,
  alphaRadarPushMinScore: 8,
  warmupEnabled: false,
  warmupChannels: '@telegram',
  warmupIntervalHours: 24,
  warmupReactEnabled: true,
  accountBreakerThreshold: 3,
  accountBreakerCooldownHours: 12,
  lootAutoRedeemRetryEnabled: true,
  captchaProvider: '',
  captchaApiKey: '',
  captchaProxy: '',
  captchaBaseUrl: '',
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
const pushTesting = ref(false)
const detectingChatId = ref(false)
const proxyTesting = ref(false)
const digestSending = ref(false)
const catchupRunning = ref(false)
const warmupRunning = ref(false)
const aiConfigured = ref(false)
const activeTab = ref<'basic' | 'ai' | 'security' | 'developer'>('basic')

const globalVarRows = ref<Array<{ key: string; value: string; show?: boolean }>>([])
const globalVarsSaving = ref(false)
const addGlobalVarRow = () => {
  globalVarRows.value.push({ key: '', value: '', show: true })
}
const removeGlobalVarRow = (idx: number) => {
  globalVarRows.value.splice(idx, 1)
}
const handleSaveGlobalVars = async () => {
  const token = getAuthToken()
  if (!token) return
  const payload: Record<string, string> = {}
  for (const row of globalVarRows.value) {
    const k = row.key.trim()
    if (!k) continue
    payload[k] = row.value
  }
  globalVarsSaving.value = true
  try {
    const res = await saveGlobalVars(token, payload)
    globalVarRows.value = Object.entries(res.vars || {}).map(([key, value]) => ({
      key,
      value: String(value ?? ''),
      show: false,
    }))
    showToast(locale.value === 'zh' ? `已加密保存 ${res.count} 个全局变量` : `Saved ${res.count} encrypted global vars`)
  } catch (e: any) {
    showToast(e?.message || (locale.value === 'zh' ? '保存全局变量失败' : 'Failed to save global vars'), true)
  } finally {
    globalVarsSaving.value = false
  }
}

const settingsTabs = computed(() => {
  const zh = locale.value === 'zh'
  return [
    {
      id: 'basic' as const,
      label: zh ? '常用设置' : 'General',
    },
    {
      id: 'ai' as const,
      label: zh ? 'AI 与 TG API' : 'AI & TG API',
    },
    {
      id: 'security' as const,
      label: zh ? '数据备份' : 'Backup',
    },
    {
      id: 'developer' as const,
      label: zh ? '开发者 (MCP)' : 'Developer',
    },
  ]
})

const hasAdvancedGeneralConfig = computed(() =>
  Boolean(
    (settings.value.dataDir || '').trim() ||
      Number(settings.value.concurrency || 1) > 1 ||
      Number(settings.value.logDays || 7) !== 7
  )
)

const hasAdvancedPushConfig = computed(() =>
  Boolean(
    settings.value.botThreadId.trim() ||
      settings.value.notifyChannels.length > 0 ||
      Number(settings.value.notifyCooldownMinutes || 0) > 0 ||
      settings.value.controlBotEnabled ||
      settings.value.telegramLoginEnabled ||
      settings.value.dailyDigestEnabled ||
      settings.value.accountHealthCheckEnabled ||
      settings.value.dailyCatchupEnabled ||
      settings.value.notifyTitlePrefix.trim() ||
      settings.value.notifyQuietHours.trim()
  )
)

const showToast = (msg: string, isError = false) => {
  if (isError) toast.error(msg)
  else toast.success(msg)
}

const settingsSnapshot = () =>
  JSON.stringify({
    settings: settings.value,
    tgConfig: tgConfig.value,
    aiConfig: aiConfig.value,
  })
let lastLoadedSnapshot = ''
let lastSettingsLoadedAt = 0
let settingsLoadInFlight: Promise<void> | null = null
const SETTINGS_REFRESH_COOLDOWN_MS = 15_000

const hasUnsavedChanges = () =>
  Boolean(lastLoadedSnapshot) && settingsSnapshot() !== lastLoadedSnapshot

const loadAllSettings = async (force = false) => {
  if (!force) {
    if (Date.now() - lastSettingsLoadedAt < SETTINGS_REFRESH_COOLDOWN_MS) return
    if (hasUnsavedChanges()) return
  }
  if (settingsLoadInFlight && !force) return settingsLoadInFlight
  const token = getAuthToken()
  if (!token) return

  const run = (async () => {
    try {
      const [res, tgRes, aiRes, gvRes] = await Promise.all([
        getGlobalSettings(token),
        getTelegramConfig(token).catch(() => null),
        getAIConfig(token).catch(() => null),
        getGlobalVars(token).catch(() => null),
      ])
      settings.value.checkInterval = res.sign_interval ? String(res.sign_interval) : ''
      settings.value.logDays = res.log_retention_days || 7
      settings.value.dataDir = res.data_dir || ''
      settings.value.proxy = res.global_proxy || ''
      settings.value.concurrency = res.tg_global_concurrency || 1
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
      settings.value.telegramLoginEnabled = Boolean(res.telegram_login_enabled)
      settings.value.telegramLoginTempMinutes = Number(res.telegram_login_temp_minutes || 120)
      settings.value.preferredLoginMethod =
        res.preferred_login_method === 'telegram' || res.preferred_login_method === 'passkey'
          ? res.preferred_login_method
          : 'password'
      settings.value.botToken = res.telegram_bot_token || ''
      settings.value.botChatId = res.telegram_bot_chat_id || ''
      settings.value.botThreadId = res.telegram_bot_message_thread_id ? String(res.telegram_bot_message_thread_id) : ''
      settings.value.dailyDigestEnabled = Boolean(res.daily_digest_enabled)
      settings.value.dailyDigestTime = res.daily_digest_time || '22:00'
      settings.value.accountHealthCheckEnabled = Boolean(res.account_health_check_enabled)
      settings.value.accountHealthCheckTime = res.account_health_check_time || '07:30'
      settings.value.dailyCatchupEnabled = Boolean(res.daily_catchup_enabled)
      settings.value.dailyCatchupTime = res.daily_catchup_time || '21:30'
      settings.value.proxyStrictNoDirect = Boolean(res.proxy_strict_no_direct)
      settings.value.proxyAutoFailover = res.proxy_auto_failover !== false
      settings.value.proxyHealthCheckEnabled = Boolean(res.proxy_health_check_enabled)
      settings.value.proxyHealthCheckIntervalHours = Math.max(1, Math.min(168, Number(res.proxy_health_check_interval_hours || 6)))
      settings.value.spambotCheckEnabled = Boolean(res.spambot_check_enabled)
      settings.value.humanizeTyping = Boolean(res.humanize_typing)
      settings.value.dailyAccountActionBudget = Number(res.daily_account_action_budget || 0)
      settings.value.alphaRadarEnabled = Boolean(res.alpha_radar_enabled)
      settings.value.alphaRadarChats = res.alpha_radar_chats || ''
      settings.value.alphaRadarMinScore = Number(res.alpha_radar_min_score || 5)
      settings.value.alphaRadarPushMinScore = Number(res.alpha_radar_push_min_score || 8)
      settings.value.warmupEnabled = Boolean(res.warmup_enabled)
      settings.value.warmupChannels = res.warmup_channels || '@telegram'
      settings.value.warmupIntervalHours = Number(res.warmup_interval_hours || 24)
      settings.value.warmupReactEnabled = res.warmup_react_enabled !== false
      settings.value.accountBreakerThreshold = Number(res.account_breaker_threshold ?? 3)
      settings.value.accountBreakerCooldownHours = Number(res.account_breaker_cooldown_hours || 12)
      settings.value.lootAutoRedeemRetryEnabled = res.loot_auto_redeem_retry_enabled !== false
      settings.value.captchaProvider = res.captcha_provider || ''
      settings.value.captchaApiKey = res.captcha_api_key || ''
      settings.value.captchaProxy = res.captcha_proxy || ''
      settings.value.captchaBaseUrl = res.captcha_base_url || ''

      if (tgRes && tgRes.is_custom) {
        tgConfig.value.api_id = tgRes.api_id
        tgConfig.value.api_hash = tgRes.api_hash
      } else if (tgRes) {
        tgConfig.value.api_id = ''
        tgConfig.value.api_hash = ''
      }

      if (aiRes && aiRes.has_config) {
        aiConfigured.value = true
        aiConfig.value.base_url = aiRes.base_url || ''
        aiConfig.value.model = aiRes.model || ''
      } else if (aiRes) {
        aiConfigured.value = false
        aiConfig.value.base_url = ''
        aiConfig.value.model = ''
      }

      if (gvRes && gvRes.vars) {
        globalVarRows.value = Object.entries(gvRes.vars).map(([key, value]) => ({
          key,
          value: String(value ?? ''),
          show: false,
        }))
      }

      lastLoadedSnapshot = settingsSnapshot()
      lastSettingsLoadedAt = Date.now()
    } catch (e) {
      console.error('Failed to load settings', e)
    }
  })()

  settingsLoadInFlight = run
  try {
    await run
  } finally {
    if (settingsLoadInFlight === run) {
      settingsLoadInFlight = null
    }
  }
}

const handleSettingsVisibility = () => {
  if (document.visibilityState === 'visible' && !loading.value && !botLoading.value && !captchaLoading.value && !tgLoading.value && !aiLoading.value) {
    loadAllSettings(false)
  }
}

watch(activeTab, (tab) => {
  if (tab === 'basic' || tab === 'ai') {
    loadAllSettings(false)
  }
})

onMounted(async () => {
  await loadAllSettings(true)
  document.addEventListener('visibilitychange', handleSettingsVisibility)
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', handleSettingsVisibility)
})

const saveSettings = async () => {
  const token = getAuthToken()
  if (!token) return

  loading.value = true
  try {
    await saveGlobalSettings(token, {
      sign_interval: settings.value.checkInterval ? parseInt(settings.value.checkInterval) : null,
      log_retention_days: Math.max(1, Number(settings.value.logDays || 7)),
      data_dir: settings.value.dataDir.trim() || null,
      global_proxy: settings.value.proxy.trim() || null,
      tg_global_concurrency: Math.max(1, Math.min(10, Number(settings.value.concurrency || 1))),
      proxy_strict_no_direct: settings.value.proxyStrictNoDirect,
      proxy_auto_failover: settings.value.proxyAutoFailover,
      proxy_health_check_enabled: settings.value.proxyHealthCheckEnabled,
      proxy_health_check_interval_hours: Math.max(1, Math.min(168, Number(settings.value.proxyHealthCheckIntervalHours || 6))),
      spambot_check_enabled: settings.value.spambotCheckEnabled,
      humanize_typing: settings.value.humanizeTyping,
      daily_account_action_budget: Math.max(0, Number(settings.value.dailyAccountActionBudget || 0)),
      alpha_radar_enabled: settings.value.alphaRadarEnabled,
      alpha_radar_chats: settings.value.alphaRadarChats.trim(),
      alpha_radar_min_score: Math.max(1, Math.min(10, Number(settings.value.alphaRadarMinScore || 5))),
      alpha_radar_push_min_score: Math.max(1, Math.min(10, Number(settings.value.alphaRadarPushMinScore || 8))),
      warmup_enabled: settings.value.warmupEnabled,
      warmup_channels: settings.value.warmupChannels.trim() || '@telegram',
      warmup_interval_hours: Math.max(6, Math.min(168, Number(settings.value.warmupIntervalHours || 24))),
      warmup_react_enabled: settings.value.warmupReactEnabled,
      account_breaker_threshold: Math.max(0, Math.min(20, Number(settings.value.accountBreakerThreshold ?? 3))),
      account_breaker_cooldown_hours: Math.max(1, Math.min(168, Number(settings.value.accountBreakerCooldownHours || 12))),
      loot_auto_redeem_retry_enabled: settings.value.lootAutoRedeemRetryEnabled,
    })
    lastLoadedSnapshot = settingsSnapshot()
    showToast(t('settings.saveSuccess'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    loading.value = false
  }
}

const botLoading = ref(false)

const saveBotSettings = async () => {
  const token = getAuthToken()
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
      telegram_login_enabled: settings.value.telegramLoginEnabled,
      telegram_login_temp_minutes: Math.max(5, Math.min(Number(settings.value.telegramLoginTempMinutes || 120), 10080)),
      preferred_login_method:
        settings.value.preferredLoginMethod === 'telegram' && !settings.value.telegramLoginEnabled
          ? 'password'
          : settings.value.preferredLoginMethod,
      telegram_bot_token: settings.value.botToken || null,
      telegram_bot_chat_id: settings.value.botChatId || null,
      telegram_bot_message_thread_id: settings.value.botThreadId ? parseInt(settings.value.botThreadId) : null,
      daily_digest_enabled: settings.value.dailyDigestEnabled,
      daily_digest_time: settings.value.dailyDigestTime || '22:00',
      account_health_check_enabled: settings.value.accountHealthCheckEnabled,
      account_health_check_time: settings.value.accountHealthCheckTime || '07:30',
      daily_catchup_enabled: settings.value.dailyCatchupEnabled,
      daily_catchup_time: settings.value.dailyCatchupTime || '21:30',
    })
    lastLoadedSnapshot = settingsSnapshot()
    showToast(t('settings.saveSuccess'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    botLoading.value = false
  }
}

const captchaLoading = ref(false)
const captchaTesting = ref(false)

const captchaBaseUrlPresets = computed(() => {
  switch (settings.value.captchaProvider) {
    case 'yescaptcha':
      return [
        { label: locale.value === 'zh' ? '国际节点 (默认)' : 'Global (default)', url: '' },
        { label: locale.value === 'zh' ? '国内节点 (cn.yescaptcha.com)' : 'China (cn.yescaptcha.com)', url: 'https://cn.yescaptcha.com' },
      ]
    case 'captcharun':
      return [
        { label: locale.value === 'zh' ? '全球节点 (默认)' : 'Global (default)', url: '' },
        { label: 'Cloudflare (apicf)', url: 'https://apicf.captcha-run.com' },
        { label: 'AWS (apihw)', url: 'https://apihw.captcha-run.com' },
      ]
    default:
      return []
  }
})

const captchaProviderOptions = computed(() => [
  { value: '', label: locale.value === 'zh' ? '关闭（不启用打码平台）' : 'Off (CAPTCHA solver disabled)' },
  { value: 'capsolver', label: 'CapSolver' },
  { value: '2captcha', label: '2Captcha' },
  { value: 'capmonster', label: 'CapMonster Cloud' },
  { value: 'captcharun', label: 'Captcha.run' },
  { value: 'yescaptcha', label: 'YesCaptcha' },
])

const captchaApiKeyPlaceholder = computed(() => {
  const isZh = locale.value === 'zh'
  switch (settings.value.captchaProvider) {
    case 'capmonster':
      return isZh ? '填写 CapMonster Cloud Client Key' : 'Enter CapMonster Cloud Client Key'
    case 'captcharun':
      return isZh ? '填写 Captcha.run API Token (Bearer)' : 'Enter Captcha.run API Token (Bearer)'
    case 'yescaptcha':
      return isZh ? '填写 YesCaptcha ClientKey' : 'Enter YesCaptcha ClientKey'
    case 'capsolver':
      return isZh ? '填写 CapSolver API Key' : 'Enter CapSolver API Key'
    case '2captcha':
      return isZh ? '填写 2Captcha API Key' : 'Enter 2Captcha API Key'
    default:
      return isZh ? '选择平台后填写 API Key' : 'Enter API key for selected provider'
  }
})

const captchaProviderHint = computed(() => {
  const isZh = locale.value === 'zh'
  switch (settings.value.captchaProvider) {
    case 'capmonster':
      return isZh
        ? 'CapMonster Cloud (capmonster.cloud)：支持 Turnstile / reCAPTCHA v2 / hCaptcha 与 CF 托管挑战（托管挑战需配置固定出口代理）。'
        : 'CapMonster Cloud (capmonster.cloud): supports Turnstile / reCAPTCHA v2 / hCaptcha and CF managed challenges (fixed proxy required).'
    case 'captcharun':
      return isZh
        ? 'Captcha.run (captcha.run)：使用 Bearer Token 鉴权，支持 Turnstile / reCAPTCHA v2 / hCaptcha 与 CloudFlare 5 秒盾（5 秒盾需配置固定出口代理）。'
        : 'Captcha.run (captcha.run): uses Bearer Token auth; supports Turnstile / reCAPTCHA v2 / hCaptcha and CloudFlare 5s shield (proxy required).'
    case 'yescaptcha':
      return isZh
        ? 'YesCaptcha (yescaptcha.com)：支持 Turnstile / reCAPTCHA v2 / hCaptcha 与 CF 5 秒盾 (CloudFlareTaskS2，需配置代理)；国内网络可切换 cn.yescaptcha.com。'
        : 'YesCaptcha (yescaptcha.com): supports Turnstile / reCAPTCHA v2 / hCaptcha and CF challenge (CloudFlareTaskS2, proxy required).'
    case 'capsolver':
      return isZh
        ? 'CapSolver (capsolver.com)：支持 Turnstile / reCAPTCHA v2 / hCaptcha 与 AntiCloudflareTask 托管挑战（托管挑战需配置代理）。'
        : 'CapSolver (capsolver.com): supports Turnstile / reCAPTCHA v2 / hCaptcha and AntiCloudflareTask managed challenges (proxy required).'
    case '2captcha':
      return isZh
        ? '2Captcha (2captcha.com)：支持 Turnstile / reCAPTCHA v2 / hCaptcha（含挑战页 Token 模式）。'
        : '2Captcha (2captcha.com): supports Turnstile / reCAPTCHA v2 / hCaptcha (including challenge token mode).'
    default:
      return ''
  }
})

const saveCaptchaSettings = async () => {
  const token = getAuthToken()
  if (!token) return
  captchaLoading.value = true
  try {
    await saveGlobalSettings(token, {
      captcha_provider: settings.value.captchaProvider || null,
      captcha_api_key: settings.value.captchaApiKey.trim() || null,
      captcha_proxy: settings.value.captchaProxy.trim() || null,
      captcha_base_url: settings.value.captchaBaseUrl.trim() || null,
    })
    lastLoadedSnapshot = settingsSnapshot()
    showToast(t('settings.saveSuccess'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    captchaLoading.value = false
  }
}

const handleTestCaptcha = async () => {
  const token = getAuthToken()
  if (!token) return
  if (!settings.value.captchaProvider) {
    showToast(locale.value === 'zh' ? '请先选择打码平台' : 'Select a CAPTCHA provider first', true)
    return
  }
  captchaTesting.value = true
  try {
    const res = await testCaptchaProvider(token, {
      captcha_provider: settings.value.captchaProvider || null,
      captcha_api_key: settings.value.captchaApiKey.trim() || null,
      captcha_base_url: settings.value.captchaBaseUrl.trim() || null,
    })
    showToast(res.message, !res.ok)
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '打码平台连接测试失败' : 'CAPTCHA provider test failed'), true)
  } finally {
    captchaTesting.value = false
  }
}

const handleTestProxy = async () => {
  const token = getAuthToken()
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
  const token = getAuthToken()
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

const handleTriggerCatchup = async () => {
  const token = getAuthToken()
  if (!token) return
  catchupRunning.value = true
  try {
    const res = await triggerDailyCatchup(token)
    showToast(
      locale.value === 'zh'
        ? `漏签检查完成：发现 ${res.checked} 个待补跑任务，已触发 ${res.triggered} 个`
        : `Catch-up sweep done: ${res.checked} found, ${res.triggered} triggered`
    )
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '漏签补跑失败' : 'Catch-up failed'), true)
  } finally {
    catchupRunning.value = false
  }
}

const handleTriggerWarmup = async () => {
  const token = getAuthToken()
  if (!token) return
  warmupRunning.value = true
  try {
    const res = await triggerAccountWarmup(token)
    showToast(
      locale.value === 'zh'
        ? `轻保活完成：检查 ${res.checked} 号，成功 ${res.warmed}，跳过 ${res.skipped}，失败 ${res.failed}`
        : `Warmup done: ${res.warmed} warmed, ${res.skipped} skipped, ${res.failed} failed`
    )
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '轻保活失败' : 'Warmup failed'), true)
  } finally {
    warmupRunning.value = false
  }
}

const handleTestPush = async () => {
  const token = getAuthToken()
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
      notify_webhook_preset: settings.value.notifyWebhookPreset || 'custom',
    })
    showToast(res.message || (locale.value === 'zh' ? '测试推送已发送' : 'Test push sent'))
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '测试推送失败' : 'Test push failed'), true)
  } finally {
    pushTesting.value = false
  }
}

const handleDetectBotChatId = async () => {
  const token = getAuthToken()
  if (!token) return
  detectingChatId.value = true
  try {
    const res = await detectTelegramBotChatId(token, settings.value.botToken || null)
    if (res.ok && res.chat_id) {
      settings.value.botChatId = res.chat_id
      if (res.message_thread_id) {
        settings.value.botThreadId = String(res.message_thread_id)
      }
      showToast(res.message)
    } else {
      showToast(res.message || (locale.value === 'zh' ? '未获取到 Chat ID' : 'Failed to detect Chat ID'), true)
    }
  } catch (e: any) {
    showToast(e.message || (locale.value === 'zh' ? '自动获取失败' : 'Auto-detect failed'), true)
  } finally {
    detectingChatId.value = false
  }
}

const saveTgConfig = async () => {
  const token = getAuthToken()
  tgLoading.value = true
  try {
    await saveTelegramConfig(token, { api_id: tgConfig.value.api_id, api_hash: tgConfig.value.api_hash })
    lastLoadedSnapshot = settingsSnapshot()
    showToast(t('settings.tgConfigSaved'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    tgLoading.value = false
  }
}

const resetTgConfig = async () => {
  const token = getAuthToken()
  if (!(await ask({ message: t('settings.resetConfirm'), danger: true }))) return
  tgLoading.value = true
  try {
    await resetTelegramConfig(token)
    tgConfig.value.api_id = ''
    tgConfig.value.api_hash = ''
    lastLoadedSnapshot = settingsSnapshot()
    showToast(t('settings.resetSuccess'))
  } catch (e: any) {
    showToast(e.message || t('settings.resetFailed'), true)
  } finally {
    tgLoading.value = false
  }
}

const saveAiConfig = async () => {
  const token = getAuthToken()
  aiLoading.value = true
  try {
    await saveAIConfig(token, {
      base_url: aiConfig.value.base_url || undefined,
      model: aiConfig.value.model || undefined,
      api_key: aiConfig.value.api_key || undefined
    })
    aiConfigured.value = true
    lastLoadedSnapshot = settingsSnapshot()
    showToast(t('settings.aiConfigSaved'))
  } catch (e: any) {
    showToast(e.message || t('settings.saveFailed'), true)
  } finally {
    aiLoading.value = false
  }
}

const testAi = async () => {
  const token = getAuthToken()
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
</script>

<template>
  <div class="w-full pb-4 space-y-3.5">
    <!-- Unified Full-Width Top Tab Bar (identical layout grammar to Workflows / Accounts / Logs) -->
    <div class="rounded tg-panel px-3.5 py-2 flex items-center justify-between gap-2">
      <div class="flex items-center gap-1 overflow-x-auto no-scrollbar min-w-0" role="tablist">
        <button
          v-for="tab in settingsTabs"
          :key="tab.id"
          type="button"
          role="tab"
          :aria-selected="activeTab === tab.id"
          @click="activeTab = tab.id"
          class="relative inline-flex items-center gap-1.5 h-8 px-2.5 text-xs whitespace-nowrap shrink-0 transition-colors cursor-pointer"
          :class="
            activeTab === tab.id
              ? 'text-[var(--tg-text)] font-medium'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
          "
        >
          <span>{{ tab.label }}</span>
          <span v-if="activeTab === tab.id" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
        </button>
      </div>
    </div>

    <!-- ==================== TAB 1: 常用设置（代理 + 小程序打码 + 推送通知） ==================== -->
    <template v-if="activeTab === 'basic'">
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
    <!-- 网络代理与常规 -->
    <section id="sec-general" class="rounded tg-panel p-3 sm:p-5 flex flex-col scroll-mt-4">
          <div class="mb-3 sm:mb-4 border-b border-[var(--tg-border)] pb-2.5 sm:pb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 class="text-xs sm:text-sm font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '网络代理' : t('settings.general') }}</h2>
            <button
              type="button"
              @click="handleTestProxy"
              :disabled="proxyTesting || !settings.proxy.trim()"
              class="tg-btn-secondary h-7.5 px-3 rounded text-[11px] disabled:opacity-40 shrink-0"
            >
              {{ proxyTesting ? (locale === 'zh' ? '测试中...' : 'Testing...') : (locale === 'zh' ? '测试连通性' : 'Test Proxy') }}
            </button>
          </div>
          <div class="space-y-2.5 sm:space-y-3.5 flex-1 flex flex-col">
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '全局代理地址（直连可留空）' : 'Global Proxy URL (optional)' }}</label>
              <input v-model="settings.proxy" type="text" placeholder="socks5://127.0.0.1:1080" class="tg-input w-full h-9 rounded px-3 text-xs font-mono placeholder:text-[var(--tg-muted)]">
            </div>
            <div class="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-[var(--tg-text)]">
              <label class="flex items-center gap-2 cursor-pointer select-none">
                <input v-model="settings.proxyStrictNoDirect" type="checkbox" class="accent-emerald-500" />
                <span>{{ locale === 'zh' ? '防裸奔熔断（无可用代理禁直连）' : 'Strict No-Direct Breaker' }}</span>
              </label>
              <label class="flex items-center gap-2 cursor-pointer select-none">
                <input v-model="settings.proxyAutoFailover" type="checkbox" class="accent-emerald-500" />
                <span>{{ locale === 'zh' ? '代理失效自动切池内健康节点' : 'Auto Failover from Pool' }}</span>
              </label>
              <label class="flex items-center gap-1.5 cursor-pointer select-none">
                <input v-model="settings.proxyHealthCheckEnabled" type="checkbox" class="accent-emerald-500" />
                <span>{{ locale === 'zh' ? '定时静默测活，每' : 'Silent patrol every' }}</span>
                <input
                  v-model.number="settings.proxyHealthCheckIntervalHours"
                  type="number"
                  min="1"
                  max="168"
                  @click.stop
                  class="tg-input w-12 h-6 px-1.5 rounded text-[11px] font-mono text-center"
                />
                <span>h</span>
              </label>
            </div>
            <SettingsProxyPoolSection />
            <details class="group rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] p-3">
              <summary class="text-[11px] font-medium text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none flex items-center justify-between gap-2 list-none">
                <span class="inline-flex items-center gap-1.5">
                  <ChevronRight class="w-3.5 h-3.5 shrink-0 transition-transform group-open:rotate-90" />
                  <span>{{ locale === 'zh' ? '全局共享变量（{全局变量.键名}，加密存储）' : 'Global Shared Variables ({global.key}, encrypted)' }}</span>
                </span>
                <span class="font-mono text-[10px]">{{ globalVarRows.length }}</span>
              </summary>
              <div class="mt-3 space-y-2">
                <div v-if="globalVarRows.length === 0" class="text-[11px] text-[var(--tg-muted)]">
                  {{ locale === 'zh' ? '暂无全局变量。保存后可在任意工作流中用 {全局变量.键名} 引用（也兼容 {global.键名}）。' : 'No global variables yet. Reference them in workflows via {global.key}.' }}
                </div>
                <div v-for="(row, idx) in globalVarRows" :key="idx" class="flex items-center gap-2">
                  <input
                    v-model="row.key"
                    type="text"
                    placeholder="api_token"
                    class="tg-input w-28 sm:w-36 h-8 px-2 rounded text-xs font-mono shrink-0"
                  />
                  <input
                    v-model="row.value"
                    :type="row.show ? 'text' : 'password'"
                    :placeholder="locale === 'zh' ? '变量值（加密落盘）' : 'Value (encrypted)'"
                    class="tg-input flex-1 min-w-0 h-8 px-2 rounded text-xs font-mono"
                  />
                  <button
                    type="button"
                    @click="row.show = !row.show"
                    class="tg-btn-secondary h-8 px-2 rounded text-[11px] shrink-0"
                  >
                    {{ row.show ? (locale === 'zh' ? '隐' : 'Hide') : (locale === 'zh' ? '显' : 'Show') }}
                  </button>
                  <button
                    type="button"
                    @click="removeGlobalVarRow(idx)"
                    class="h-8 px-2 rounded text-[11px] text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/10 shrink-0"
                  >
                    {{ locale === 'zh' ? '删' : 'Del' }}
                  </button>
                </div>
                <div class="flex items-center justify-between gap-2 pt-1">
                  <button
                    type="button"
                    @click="addGlobalVarRow"
                    class="tg-btn-secondary h-7.5 px-2.5 rounded text-[11px]"
                  >
                    + {{ locale === 'zh' ? '添加变量' : 'Add Variable' }}
                  </button>
                  <button
                    type="button"
                    @click="handleSaveGlobalVars"
                    :disabled="globalVarsSaving"
                    class="h-7.5 px-3 rounded text-[11px] tg-accent-btn disabled:opacity-50"
                  >
                    {{ globalVarsSaving ? t('settings.saving') : (locale === 'zh' ? '保存全局变量' : 'Save Global Vars') }}
                  </button>
                </div>
              </div>
            </details>
            <details :open="hasAdvancedGeneralConfig" class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] p-3">
              <summary class="text-[11px] font-medium text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none">
                {{ locale === 'zh' ? '日志天数、并发数与数据目录（选填）' : 'Log retention, concurrency & data dir (optional)' }}
              </summary>
              <div class="mt-3 space-y-3">
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div class="space-y-1.5">
                    <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.logRetention') }}</label>
                    <input v-model.number="settings.logDays" type="number" min="1" max="365" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
                  </div>
                  <div class="space-y-1.5">
                    <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.concurrency') }}</label>
                    <input v-model.number="settings.concurrency" type="number" min="1" max="10" :placeholder="t('settings.concurrencyPlaceholder')" class="tg-input w-full h-9 rounded px-3 text-xs font-mono placeholder:text-[var(--tg-muted)]">
                  </div>
                </div>
                <div class="space-y-1.5">
                  <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.dataDir') }}</label>
                  <input v-model="settings.dataDir" type="text" placeholder="/data" class="tg-input w-full h-9 rounded px-3 text-xs font-mono placeholder:text-[var(--tg-muted)]">
                </div>
              </div>
            </details>
            <div class="pt-3 mt-auto border-t border-[var(--tg-divider)] flex justify-end">
              <button @click="saveSettings" :disabled="loading" class="h-8.5 px-4 rounded text-xs tg-accent-btn disabled:opacity-50">{{ loading ? t('settings.saving') : (locale === 'zh' ? '保存代理设置' : t('common.save')) }}</button>
            </div>
          </div>
        </section>

        <!-- 小程序人机验证自动过 -->
        <section id="sec-captcha" class="rounded tg-panel p-3 sm:p-5 flex flex-col scroll-mt-4">
          <div class="mb-3 sm:mb-4 border-b border-[var(--tg-border)] pb-2.5 sm:pb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 class="text-xs sm:text-sm font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '小程序人机验证' : 'Mini App CAPTCHA' }}</h2>
            <button
              type="button"
              @click="handleTestCaptcha"
              :disabled="captchaTesting || !settings.captchaProvider"
              class="tg-btn-secondary h-7.5 px-3 rounded text-[11px] disabled:opacity-40 shrink-0"
            >
              {{ captchaTesting ? (locale === 'zh' ? '检测中...' : 'Testing...') : (locale === 'zh' ? '测试连接 & 查余额' : 'Test & Balance') }}
            </button>
          </div>
          <div class="space-y-3.5 flex-1 flex flex-col">
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '打码平台' : 'CAPTCHA Provider' }}</label>
                <CustomSelect
                  v-model="settings.captchaProvider"
                  size="sm"
                  :options="captchaProviderOptions"
                />
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? 'API Key / Token' : 'API Key / Token' }}</label>
                <input v-model="settings.captchaApiKey" type="password" :placeholder="captchaApiKeyPlaceholder" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
              </div>
            </div>
            <div v-if="captchaProviderHint" class="p-2.5 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[11px] text-[var(--tg-muted)] leading-relaxed">
              {{ captchaProviderHint }}
            </div>
            <details :open="Boolean(settings.captchaProxy || settings.captchaBaseUrl)" class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] p-3">
              <summary class="text-[11px] font-medium text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none">
                {{ locale === 'zh' ? '高级网络选项（留空自动复用全局代理与官方默认节点）' : 'Advanced network options (optional, reuses global proxy)' }}
              </summary>
              <div class="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div class="space-y-1.5">
                  <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '独立出口代理（留空自动复用全局代理）' : 'Override proxy (blank = reuse global proxy)' }}</label>
                  <input v-model="settings.captchaProxy" type="text" placeholder="socks5://127.0.0.1:1080" class="tg-input w-full h-9 rounded px-3 text-xs font-mono placeholder:text-[var(--tg-muted)]">
                </div>
                <div class="space-y-1.5">
                  <div class="flex flex-wrap items-center justify-between gap-1">
                    <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '自定义 API 接入点（留空使用默认）' : 'Custom API Base URL (optional)' }}</label>
                    <div v-if="captchaBaseUrlPresets.length" class="flex flex-wrap gap-1">
                      <button
                        v-for="preset in captchaBaseUrlPresets"
                        :key="preset.label"
                        type="button"
                        @click="settings.captchaBaseUrl = preset.url"
                        class="tg-chip px-1.5 py-0.5 rounded text-[10px]"
                      >
                        {{ preset.label }}
                      </button>
                    </div>
                  </div>
                  <input v-model="settings.captchaBaseUrl" type="text" :placeholder="locale === 'zh' ? '留空使用官方默认地址' : 'Leave blank for default endpoint'" class="tg-input w-full h-9 rounded px-3 text-xs font-mono placeholder:text-[var(--tg-muted)]">
                </div>
              </div>
            </details>
            <div class="pt-3 mt-auto border-t border-[var(--tg-divider)] flex justify-end">
              <button @click="saveCaptchaSettings" :disabled="captchaLoading" class="h-8.5 px-4 rounded text-xs tg-accent-btn disabled:opacity-50">{{ captchaLoading ? t('settings.saving') : (locale === 'zh' ? '保存人机验证设置' : 'Save CAPTCHA Settings') }}</button>
            </div>
          </div>
        </section>
    </div>

        <!-- 系统推送通知（Telegram Bot / Bark / Webhook） -->
        <section id="sec-push" class="rounded tg-panel p-3 sm:p-5 flex-1 scroll-mt-4">
          <div class="mb-3 sm:mb-4 border-b border-[var(--tg-border)] pb-2.5 sm:pb-3 flex flex-wrap items-center justify-between gap-2.5">
            <h2 class="text-xs sm:text-sm font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '通知推送' : 'Notifications' }}</h2>
            <div class="flex items-center gap-2.5 shrink-0">
              <button
                type="button"
                @click="handleTestPush"
                :disabled="pushTesting"
                class="tg-btn-secondary h-7.5 px-3 rounded text-[11px] disabled:opacity-50"
              >
                {{ pushTesting ? (locale === 'zh' ? '发送中...' : 'Sending...') : (locale === 'zh' ? '测试推送' : 'Test Push') }}
              </button>
              <button
                type="button"
                role="switch"
                :aria-checked="settings.botEnabled"
                :data-checked="settings.botEnabled ? 'true' : 'false'"
                @click="settings.botEnabled = !settings.botEnabled"
                :aria-label="locale === 'zh' ? '启用或关闭通知推送' : 'Toggle push notifications'"
                class="tg-switch"
              ></button>
            </div>
          </div>

          <div class="space-y-2.5 sm:space-y-3.5">
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '推送渠道' : 'Push Channel' }}</label>
              <div class="flex items-center gap-1 border-b border-[var(--tg-border)]">
                <button
                  v-for="ch in [
                    { id: 'telegram', label: 'Telegram Bot' },
                    { id: 'bark', label: 'Bark' },
                    { id: 'webhook', label: 'Webhook' },
                  ]"
                  :key="ch.id"
                  type="button"
                  @click="settings.notifyChannel = ch.id"
                  class="relative h-8 px-3 text-xs whitespace-nowrap transition-colors cursor-pointer"
                  :class="
                    settings.notifyChannel === ch.id
                      ? 'text-[var(--tg-text)] font-medium'
                      : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                  "
                >
                  <span>{{ ch.label }}</span>
                  <span
                    v-if="settings.notifyChannel === ch.id"
                    class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"
                  ></span>
                </button>
              </div>
            </div>

            <template v-if="settings.notifyChannel === 'telegram'">
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div class="space-y-1.5">
                  <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.botToken') }}</label>
                  <input v-model="settings.botToken" type="password" placeholder="123456:ABC-DEF..." class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
                </div>
                <div class="space-y-1.5">
                  <div class="flex items-center justify-between gap-2">
                    <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.targetChatId') }}</label>
                    <button
                      type="button"
                      @click="handleDetectBotChatId"
                      :disabled="detectingChatId || !settings.botToken.trim()"
                      class="tg-btn-soft h-5.5 px-2 rounded text-[10px] disabled:opacity-40"
                    >
                      {{ detectingChatId ? (locale === 'zh' ? '获取中...' : 'Detecting...') : (locale === 'zh' ? '自动获取' : 'Auto-Detect') }}
                    </button>
                  </div>
                  <input v-model="settings.botChatId" type="text" placeholder="-1001234567890" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
                </div>
              </div>
            </template>

            <div v-else-if="settings.notifyChannel === 'bark'" class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">Bark URL</label>
              <input v-model="settings.notifyBarkUrl" type="text" placeholder="https://api.day.app/your_key/" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
            </div>

            <div v-else class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">Webhook URL</label>
              <input v-model="settings.notifyWebhookUrl" type="text" placeholder="https://example.com/hook?title={title}&body={body}" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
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

            <details :open="hasAdvancedPushConfig" class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 p-3">
              <summary class="text-[11px] font-medium text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none">
                {{ locale === 'zh' ? '高级推送、远程微控与定时汇总（选填）' : 'Advanced Push, Remote Control & Daily Digest (Optional)' }}
              </summary>
              <div class="mt-3 space-y-3.5">
                <div v-if="settings.notifyChannel === 'telegram'" class="space-y-1.5">
                  <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.threadId') }}</label>
                  <input v-model="settings.botThreadId" type="text" :placeholder="t('settings.threadIdPlaceholder')" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
                </div>

                <!-- Multi-Channel Simultaneous Dispatch & Cooldown -->
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 items-end">
                  <div class="space-y-1.5">
                    <label class="text-xs text-[var(--tg-muted)] block">
                      {{ locale === 'zh' ? '多渠道同时推送（选填，留空仅用主渠道）' : 'Multi-Channel Fan-out (Optional)' }}
                    </label>
                    <div class="flex flex-wrap gap-3 text-xs text-[var(--tg-text)] py-1.5">
                      <label v-for="ch in [{ id: 'telegram', label: 'Telegram' }, { id: 'bark', label: 'Bark' }, { id: 'webhook', label: 'Webhook' }]" :key="ch.id" class="inline-flex items-center gap-1.5 cursor-pointer">
                        <input type="checkbox" :value="ch.id" v-model="settings.notifyChannels" class="w-3.5 h-3.5 accent-emerald-500" />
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
                      class="tg-input w-full h-9 rounded px-3 text-xs font-mono"
                    />
                  </div>
                </div>

                <!-- Optional Lightweight Telegram Control Bot -->
                <div class="p-3 rounded bg-[var(--tg-subtle)]/75 border border-[var(--tg-border)] space-y-1.5">
                  <label class="flex items-center justify-between gap-2 cursor-pointer">
                    <span class="text-xs font-medium text-[var(--tg-text)]">
                      {{ locale === 'zh' ? '启用 Telegram Bot 远程微控（仅响应上方 Chat ID 白名单）' : 'Enable Telegram Control Bot (Whitelisted Chat ID Only)' }}
                    </span>
                    <input v-model="settings.controlBotEnabled" type="checkbox" class="w-4 h-4 accent-emerald-500 rounded" />
                  </label>
                  <p class="text-[11px] text-[var(--tg-muted)] font-mono">
                    {{ locale === 'zh' ? '支持指令：/status · /brief · /tasks · /run 任务名 · /ok · /pause · /resume · /ram（关闭时零内存占用）' : 'Commands: /status · /brief · /tasks · /run · /ok · /pause · /resume · /ram (0 RAM when off)' }}
                  </p>
                </div>

                <!-- Optional Telegram Number-Matching Approval Login -->
                <div class="p-3 rounded bg-[var(--tg-subtle)]/75 border border-[var(--tg-border)] space-y-2">
                  <label class="flex items-center justify-between gap-2 cursor-pointer">
                    <span class="text-xs font-medium text-[var(--tg-text)]">
                      {{ locale === 'zh' ? '启用 Telegram 数字匹配审批登录（免输密码，在 TG 点 2 位数字放行）' : 'Enable Telegram Approval Login (2-digit number matching)' }}
                    </span>
                    <input v-model="settings.telegramLoginEnabled" type="checkbox" class="w-4 h-4 accent-emerald-500 rounded" />
                  </label>
                  <p class="text-[11px] text-[var(--tg-muted)]">
                    {{ locale === 'zh' ? '需先配置上方 Telegram Bot Token 与 Chat ID；开启后登录页将显示「Telegram 数字审批登录」入口。' : 'Requires Telegram Bot Token and Chat ID above; adds approval login button to the sign-in screen.' }}
                  </p>
                  <div v-if="settings.telegramLoginEnabled" class="flex items-center justify-between gap-3 pt-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">
                      {{ locale === 'zh' ? '临时会话有效期（分钟，5-10080）' : 'Temporary session TTL (min, 5-10080)' }}
                    </label>
                    <input
                      v-model.number="settings.telegramLoginTempMinutes"
                      type="number"
                      min="5"
                      max="10080"
                      class="tg-input h-7.5 w-24 rounded px-2 text-xs font-mono text-right"
                    />
                  </div>
                  <div class="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-[var(--tg-border)]/70">
                    <span class="text-[11px] text-[var(--tg-muted)]">
                      {{ locale === 'zh' ? '默认登录方式' : 'Default sign-in method' }}
                    </span>
                    <div class="inline-flex rounded border border-[var(--tg-border)] overflow-hidden">
                      <button
                        type="button"
                        @click="settings.preferredLoginMethod = 'password'"
                        class="h-7 px-2.5 text-[11px] transition-colors cursor-pointer"
                        :class="
                          settings.preferredLoginMethod === 'password'
                            ? 'bg-[var(--tg-accent)] text-white font-medium'
                            : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                        "
                      >
                        {{ locale === 'zh' ? '账号密码' : 'Password' }}
                      </button>
                      <button
                        type="button"
                        @click="settings.preferredLoginMethod = 'passkey'"
                        class="h-7 px-2.5 text-[11px] border-l border-[var(--tg-border)] transition-colors cursor-pointer"
                        :class="
                          settings.preferredLoginMethod === 'passkey'
                            ? 'bg-[var(--tg-accent)] text-white font-medium'
                            : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                        "
                      >
                        Passkey
                      </button>
                      <button
                        v-if="settings.telegramLoginEnabled"
                        type="button"
                        @click="settings.preferredLoginMethod = 'telegram'"
                        class="h-7 px-2.5 text-[11px] border-l border-[var(--tg-border)] transition-colors cursor-pointer"
                        :class="
                          settings.preferredLoginMethod === 'telegram'
                            ? 'bg-[var(--tg-accent)] text-white font-medium'
                            : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                        "
                      >
                        {{ locale === 'zh' ? 'TG 审批' : 'TG Approval' }}
                      </button>
                    </div>
                  </div>
                </div>

                <div class="flex flex-wrap gap-x-5 gap-y-2.5 pt-1">
                  <label class="flex items-center gap-2 cursor-pointer group">
                    <input v-model="settings.botLoginNotify" type="checkbox" class="w-3.5 h-3.5 accent-emerald-500 rounded">
                    <span class="text-xs text-[var(--tg-text)]">{{ t('settings.loginFailNotify') }}</span>
                  </label>
                  <label class="flex items-center gap-2 cursor-pointer group">
                    <input v-model="settings.botTaskFailure" type="checkbox" class="w-3.5 h-3.5 accent-emerald-500 rounded">
                    <span class="text-xs text-[var(--tg-text)]">{{ t('settings.taskFailNotify') }}</span>
                  </label>
                </div>

                <!-- Scheduled Daily Digest & Account Health Check (aligned time inputs) -->
                <div class="pt-3 border-t border-[var(--tg-border)] space-y-2.5">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <label class="flex items-center gap-2 cursor-pointer min-w-0 flex-1">
                      <input v-model="settings.dailyDigestEnabled" type="checkbox" class="w-3.5 h-3.5 accent-emerald-500 rounded shrink-0">
                      <span class="text-xs font-medium text-[var(--tg-text)]">
                        {{ locale === 'zh' ? '每日签到汇总日报（总结当日成功/失败与积分）' : 'Daily Digest Summary' }}
                      </span>
                    </label>
                    <div class="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        @click="handleTriggerDigest"
                        :disabled="digestSending"
                        class="h-7 px-2.5 rounded text-[11px] tg-btn-secondary disabled:opacity-50"
                      >
                        {{ digestSending ? (locale === 'zh' ? '发送中...' : 'Sending...') : (locale === 'zh' ? '立即发一次' : 'Send Now') }}
                      </button>
                      <input
                        v-model="settings.dailyDigestTime"
                        type="time"
                        :aria-label="locale === 'zh' ? '每日汇总发送时间' : 'Daily digest time'"
                        class="h-7 w-[90px] px-2 rounded text-xs font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                      />
                    </div>
                  </div>

                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <label class="flex items-center gap-2 cursor-pointer min-w-0 flex-1">
                      <input v-model="settings.accountHealthCheckEnabled" type="checkbox" class="w-3.5 h-3.5 accent-emerald-500 rounded shrink-0">
                      <span class="text-xs font-medium text-[var(--tg-text)]">
                        {{ locale === 'zh' ? '账号 Session 每日轻巡检（掉线立即推送告警）' : 'Daily Account Session Health Check' }}
                      </span>
                    </label>
                    <input
                      v-model="settings.accountHealthCheckTime"
                      type="time"
                      :aria-label="locale === 'zh' ? '账号轻巡检时间' : 'Health check time'"
                      class="h-7 w-[90px] px-2 rounded text-xs font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none shrink-0"
                    />
                  </div>

                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <label class="flex items-center gap-2 cursor-pointer min-w-0 flex-1">
                      <input v-model="settings.dailyCatchupEnabled" type="checkbox" class="w-3.5 h-3.5 accent-emerald-500 rounded shrink-0">
                      <span class="text-xs font-medium text-[var(--tg-text)]">
                        {{ locale === 'zh' ? '每日漏签自动补跑（仅重试今日未成功账号）' : 'Daily Missed Check-in Auto-Catchup' }}
                      </span>
                    </label>
                    <div class="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        @click="handleTriggerCatchup"
                        :disabled="catchupRunning"
                        class="h-7 px-2.5 rounded text-[11px] tg-btn-secondary disabled:opacity-50"
                      >
                        {{ catchupRunning ? (locale === 'zh' ? '检查中...' : 'Running...') : (locale === 'zh' ? '立即补跑' : 'Run Now') }}
                      </button>
                      <input
                        v-model="settings.dailyCatchupTime"
                        type="time"
                        :aria-label="locale === 'zh' ? '漏签补跑时间' : 'Daily catch-up time'"
                        class="h-7 w-[90px] px-2 rounded text-xs font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                      />
                    </div>
                  </div>
                </div>

                <!-- Anti-Ban & Alpha Radar Controls -->
                <div class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] p-3 space-y-2.5">
                  <div class="text-[11px] font-medium text-[var(--tg-text)]">{{ t('settings.antiBan') }}</div>
                  <div class="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-[var(--tg-text)]">
                    <label class="flex items-center gap-2 cursor-pointer select-none">
                      <input v-model="settings.spambotCheckEnabled" type="checkbox" class="accent-emerald-500" />
                      <span>{{ locale === 'zh' ? '巡检时附带 @SpamBot 探测' : 'Probe @SpamBot during health check' }}</span>
                    </label>
                    <label class="flex items-center gap-2 cursor-pointer select-none">
                      <input v-model="settings.humanizeTyping" type="checkbox" class="accent-emerald-500" />
                      <span>{{ locale === 'zh' ? '发消息前模拟 typing 抖动' : 'Simulate typing jitter' }}</span>
                    </label>
                  </div>
                  <div class="flex items-center gap-2 text-xs">
                    <label class="text-[var(--tg-muted)] shrink-0">{{ locale === 'zh' ? '单号每日动作配额（0=不限）' : 'Daily action budget/acc (0=unlimited)' }}</label>
                    <input v-model.number="settings.dailyAccountActionBudget" type="number" min="0" max="5000" class="tg-input h-7.5 w-24 px-2 rounded text-xs font-mono" />
                  </div>
                  <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1 text-xs">
                    <div class="flex items-center gap-2">
                      <label class="text-[var(--tg-muted)] shrink-0">{{ t('settings.breaker') }}</label>
                      <input v-model.number="settings.accountBreakerThreshold" type="number" min="0" max="20" class="tg-input h-7.5 w-16 px-2 rounded text-xs font-mono" />
                      <span class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '次' : 'fails' }}</span>
                    </div>
                    <div class="flex items-center gap-2">
                      <label class="text-[var(--tg-muted)] shrink-0">{{ locale === 'zh' ? '隔离冷却' : 'Cooldown' }}</label>
                      <input v-model.number="settings.accountBreakerCooldownHours" type="number" min="1" max="168" class="tg-input h-7.5 w-16 px-2 rounded text-xs font-mono" />
                      <span class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '小时' : 'h' }}</span>
                    </div>
                  </div>
                  <label class="flex items-center gap-2 text-xs cursor-pointer select-none">
                    <input v-model="settings.lootAutoRedeemRetryEnabled" type="checkbox" class="accent-emerald-500" />
                    <span>{{ locale === 'zh' ? '每小时自动补试未核销卡密（≤3次）' : 'Hourly retry for unredeemed loot (≤3 attempts)' }}</span>
                  </label>
                </div>

                <div class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] p-3 space-y-2.5">
                  <div class="flex items-center justify-between gap-2">
                    <label class="flex items-center gap-2 text-[11px] font-medium text-[var(--tg-text)] cursor-pointer select-none">
                      <input v-model="settings.warmupEnabled" type="checkbox" class="accent-emerald-500" />
                      <span>{{ t('settings.warmup') }}</span>
                    </label>
                    <button
                      type="button"
                      :disabled="warmupRunning"
                      @click="handleTriggerWarmup"
                      class="tg-btn-secondary h-7 px-2.5 rounded text-[11px] disabled:opacity-50"
                    >
                      {{ warmupRunning ? (locale === 'zh' ? '执行中...' : 'Running...') : (locale === 'zh' ? '立即保活' : 'Run Now') }}
                    </button>
                  </div>
                  <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    <input v-model="settings.warmupChannels" :placeholder="locale === 'zh' ? '公开频道 @telegram, @durov' : 'Public channels @telegram'" class="tg-input h-8 px-2.5 rounded text-xs font-mono" />
                    <div class="flex items-center gap-1.5 text-[11px]">
                      <span class="text-[var(--tg-muted)] shrink-0">{{ locale === 'zh' ? '间隔' : 'Every' }}</span>
                      <input v-model.number="settings.warmupIntervalHours" type="number" min="6" max="168" class="tg-input h-8 w-16 px-2 rounded text-xs font-mono" />
                      <span class="text-[var(--tg-muted)]">h</span>
                    </div>
                    <label class="flex items-center gap-1.5 text-[11px] cursor-pointer select-none">
                      <input v-model="settings.warmupReactEnabled" type="checkbox" class="accent-emerald-500" />
                      <span>{{ locale === 'zh' ? '随机点赞帖子' : 'Random reaction' }}</span>
                    </label>
                  </div>
                </div>

                <div class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] p-3 space-y-2.5">
                  <label class="flex items-center gap-2 text-[11px] font-medium text-[var(--tg-text)] cursor-pointer select-none">
                    <input v-model="settings.alphaRadarEnabled" type="checkbox" class="accent-emerald-500" />
                    <span>{{ t('settings.alphaRadar') }}</span>
                  </label>
                  <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    <input v-model="settings.alphaRadarChats" :placeholder="locale === 'zh' ? '监控频道 @ch1, @ch2' : 'Channels @ch1, @ch2'" class="tg-input sm:col-span-1 h-8 px-2.5 rounded text-xs font-mono" />
                    <div class="flex items-center gap-1.5 text-[11px]">
                      <span class="text-[var(--tg-muted)] shrink-0">{{ locale === 'zh' ? '入库≥' : 'Save≥' }}</span>
                      <input v-model.number="settings.alphaRadarMinScore" type="number" min="1" max="10" class="tg-input h-8 w-16 px-2 rounded text-xs font-mono" />
                    </div>
                    <div class="flex items-center gap-1.5 text-[11px]">
                      <span class="text-[var(--tg-muted)] shrink-0">{{ locale === 'zh' ? '推送≥' : 'Push≥' }}</span>
                      <input v-model.number="settings.alphaRadarPushMinScore" type="number" min="1" max="10" class="tg-input h-8 w-16 px-2 rounded text-xs font-mono" />
                    </div>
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
                      class="tg-input w-full h-9 rounded px-3 text-xs font-mono"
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
                          class="tg-chip px-1.5 py-0.5 rounded text-[10px] font-mono"
                        >
                          23-07
                        </button>
                        <button
                          type="button"
                          @click="settings.notifyQuietHours = ''"
                          class="tg-chip px-1.5 py-0.5 rounded text-[10px]"
                        >
                          {{ locale === 'zh' ? '关' : 'Off' }}
                        </button>
                      </div>
                    </div>
                    <input
                      v-model="settings.notifyQuietHours"
                      type="text"
                      placeholder="23:00-07:00"
                      class="tg-input w-full h-9 rounded px-3 text-xs font-mono"
                    />
                  </div>
                </div>
              </div>
            </details>

            <div class="pt-2 border-t border-[var(--tg-divider)] flex justify-end">
              <button @click="saveBotSettings" :disabled="botLoading" class="h-8.5 px-4 rounded text-xs tg-accent-btn disabled:opacity-50">{{ botLoading ? t('settings.saving') : t('settings.saveChanges') }}</button>
            </div>
          </div>
        </section>
    </template>

    <!-- ==================== TAB 2: AI 与 Telegram API ==================== -->
    <template v-else-if="activeTab === 'ai'">
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-3.5 sm:gap-4">
        <!-- AI 模型配置 -->
        <section id="sec-ai" class="rounded tg-panel p-3 sm:p-5 flex flex-col scroll-mt-4">
          <div class="mb-3 sm:mb-4 border-b border-[var(--tg-border)] pb-2.5 sm:pb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 class="text-xs sm:text-sm font-semibold text-[var(--tg-text)]">{{ t('settings.aiConfig') }}</h2>
            <button @click="testAi" :disabled="aiLoading" class="tg-btn-secondary h-7.5 px-3 rounded text-[11px] disabled:opacity-50">{{ t('settings.testConnection') }}</button>
          </div>
          <div class="space-y-3.5 flex-1 flex flex-col">
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.apiBaseUrl') }}</label>
              <input v-model="aiConfig.base_url" type="text" placeholder="https://api.openai.com/v1" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.model') }}</label>
              <input v-model="aiConfig.model" type="text" placeholder="gpt-4o-mini" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">{{ t('settings.apiKey') }}</label>
              <input
                v-model="aiConfig.api_key"
                type="password"
                :placeholder="aiConfigured ? (locale === 'zh' ? '已保存，留空保持不变' : 'Saved (leave blank to keep)') : 'sk-...'"
                class="tg-input w-full h-9 rounded px-3 text-xs font-mono placeholder:text-[var(--tg-muted)]"
              >
            </div>
            <div class="pt-3 mt-auto border-t border-[var(--tg-divider)] flex justify-end">
              <button @click="saveAiConfig" :disabled="aiLoading" class="h-8.5 px-4 rounded text-xs tg-accent-btn disabled:opacity-50">{{ aiLoading ? t('settings.saving') : t('settings.saveAiConfig') }}</button>
            </div>
          </div>
        </section>

        <!-- Telegram API（选填） -->
        <section class="rounded tg-panel p-3 sm:p-5 flex flex-col">
          <div class="mb-3 sm:mb-4 border-b border-[var(--tg-border)] pb-2.5 sm:pb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 class="text-xs sm:text-sm font-semibold text-[var(--tg-text)]">{{ t('settings.tgApi') }}</h2>
            <button @click="resetTgConfig" :disabled="tgLoading" class="tg-btn-secondary h-7.5 px-3 rounded text-[11px] disabled:opacity-50">{{ t('settings.resetDefault') }}</button>
          </div>
          <div class="space-y-3.5 flex-1 flex flex-col">
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">API ID</label>
              <input v-model="tgConfig.api_id" type="password" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-[var(--tg-muted)] block">API Hash</label>
              <input v-model="tgConfig.api_hash" type="password" class="tg-input w-full h-9 rounded px-3 text-xs font-mono">
            </div>
            <div class="text-[11px] text-[var(--tg-muted)]">
              <a href="https://my.telegram.org/auth" target="_blank" rel="noopener noreferrer" class="text-emerald-400 hover:underline font-mono">my.telegram.org/auth</a>
            </div>
            <div class="pt-3 mt-auto border-t border-[var(--tg-divider)] flex justify-end">
              <button @click="saveTgConfig" :disabled="tgLoading || !tgConfig.api_id || !tgConfig.api_hash" class="h-8.5 px-4 rounded text-xs tg-accent-btn disabled:opacity-50">{{ tgLoading ? t('settings.saving') : t('settings.saveTgConfig') }}</button>
            </div>
          </div>
        </section>
      </div>
    </template>

    <!-- ==================== TAB 3: 数据备份 ==================== -->
    <template v-else-if="activeTab === 'security'">
      <SettingsBackupSection :logDays="settings.logDays" @restored="loadAllSettings(true)" />
    </template>

    <!-- ==================== TAB 4: 开发者 (API / MCP) ==================== -->
    <template v-else>
      <SettingsAgentApiSection />
    </template>
  </div>
</template>
