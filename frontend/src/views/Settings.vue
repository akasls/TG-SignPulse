<script setup lang="ts">
import { ref, onMounted } from 'vue'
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
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'

const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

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
  notifyBarkUrl: '',
  notifyWebhookUrl: '',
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

const showToast = (msg: string, isError = false) => {
  if (isError) toast.error(msg)
  else toast.success(msg)
}

onMounted(async () => {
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
    settings.value.notifyBarkUrl = res.notify_bark_url || ''
    settings.value.notifyWebhookUrl = res.notify_webhook_url || ''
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
      notify_bark_url: settings.value.notifyBarkUrl || null,
      notify_webhook_url: settings.value.notifyWebhookUrl || null,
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
  <div class="max-w-7xl pb-10">
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
      
      <!-- 通用设置 + Telegram API（左列） -->
      <div class="flex flex-col gap-6">
        <!-- 通用设置 -->
        <section class="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 p-6">
          <div class="mb-6 border-b border-gray-200 dark:border-gray-800/60 pb-3 flex items-center justify-between">
            <div>
              <h2 class="text-base font-medium text-gray-900 dark:text-gray-100">{{ t('settings.general') }}</h2>
              <p class="text-[10px] text-gray-500 mt-1">{{ t('settings.generalDesc') }}</p>
            </div>
            <span v-if="loading" class="text-xs text-gray-500">{{ t('settings.saving') }}</span>
          </div>
          <div class="space-y-5">
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">{{ t('settings.logRetention') }}</label>
              <input v-model="settings.logDays" type="number" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">{{ t('settings.dataDir') }}</label>
              <input v-model="settings.dataDir" type="text" placeholder="/data" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800 placeholder:text-gray-400">
            </div>
            <div class="space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <label class="text-xs text-gray-500 block">{{ t('settings.proxy') }}</label>
                <button
                  type="button"
                  @click="handleTestProxy"
                  :disabled="proxyTesting || !settings.proxy.trim()"
                  class="px-2 py-0.5 text-[11px] border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:border-gray-500 disabled:opacity-40"
                >
                  {{ proxyTesting ? (locale === 'zh' ? '测试中...' : 'Testing...') : (locale === 'zh' ? '测试连通性' : 'Test Proxy') }}
                </button>
              </div>
              <input v-model="settings.proxy" type="text" placeholder="socks5://127.0.0.1:1080" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800 placeholder:text-gray-400">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">{{ t('settings.concurrency') }}</label>
              <input v-model.number="settings.concurrency" type="number" min="1" max="10" :placeholder="t('settings.concurrencyPlaceholder')" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800 placeholder:text-gray-400">
            </div>
            <div class="pt-2 border-t border-gray-100 dark:border-gray-800/60 grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div class="space-y-1.5">
                <label class="text-xs text-gray-500 block">{{ t('settings.webChatDialogLimit') }}</label>
                <input v-model.number="settings.webChatDialogLimit" type="number" min="5" max="80" placeholder="25" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm font-mono outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-gray-500 block">{{ t('settings.webChatMessageLimit') }}</label>
                <input v-model.number="settings.webChatMessageLimit" type="number" min="5" max="60" placeholder="20" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm font-mono outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-gray-500 block">{{ t('settings.webChatIdleTtl') }}</label>
                <input v-model.number="settings.webChatIdleTtl" type="number" min="15" max="1800" placeholder="90" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm font-mono outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
              </div>
            </div>
            <div class="pt-2">
              <button @click="saveSettings" :disabled="loading" class="w-full py-2 text-sm bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors disabled:opacity-50">{{ loading ? t('settings.saving') : t('settings.saveGeneral') }}</button>
            </div>
          </div>
        </section>

        <!-- Telegram API -->
        <section class="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 p-6 flex-1">
          <div class="mb-6 border-b border-gray-200 dark:border-gray-800/60 pb-3 flex items-center justify-between">
            <div>
              <h2 class="text-base font-medium text-gray-900 dark:text-gray-100">{{ t('settings.tgApi') }}</h2>
              <p class="text-[10px] text-gray-500 mt-1">{{ t('settings.tgApiDesc') }}</p>
            </div>
            <button @click="resetTgConfig" :disabled="tgLoading" class="px-3 py-1 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-100 bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-gray-800/60 transition-colors disabled:opacity-50">{{ t('settings.resetDefault') }}</button>
          </div>
          <div class="space-y-5">
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">API ID</label>
              <input v-model="tgConfig.api_id" type="password" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">API Hash</label>
              <input v-model="tgConfig.api_hash" type="password" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
            </div>
            <div class="p-3 bg-amber-50 dark:bg-amber-500/10 border border-amber-200 dark:border-amber-800/50 text-xs text-amber-700 dark:text-amber-400 leading-relaxed">
              <p>由于默认 API 可能存在大量自动化操作，如果该 API 的请求账号出现多个被封可能影响整个 API 权重！为了你的账号安全，我强烈建议你申请一个自己的开发者 API，申请地址：<a href="https://my.telegram.org/auth" target="_blank" rel="noopener" class="underline hover:text-amber-900 dark:hover:text-amber-300 font-medium">https://my.telegram.org/auth</a></p>
            </div>
            <div class="pt-2">
              <button @click="saveTgConfig" :disabled="tgLoading || !tgConfig.api_id || !tgConfig.api_hash" class="w-full py-2 text-sm bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors disabled:opacity-50">{{ tgLoading ? t('settings.saving') : t('settings.saveTgConfig') }}</button>
            </div>
          </div>
        </section>
      </div>

      <!-- AI 配置 + Bot 通知（右列） -->
      <div class="flex flex-col gap-6">
        <!-- AI 模型配置 -->
        <section class="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 p-6">
          <div class="mb-6 border-b border-gray-200 dark:border-gray-800/60 pb-3 flex items-center justify-between">
            <div>
              <h2 class="text-base font-medium text-gray-900 dark:text-gray-100">{{ t('settings.aiConfig') }}</h2>
              <p class="text-[10px] text-gray-500 mt-1">{{ t('settings.aiDesc') }}</p>
            </div>
            <button @click="testAi" :disabled="aiLoading" class="px-3 py-1 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-100 bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-gray-800/60 transition-colors disabled:opacity-50">{{ t('settings.testConnection') }}</button>
          </div>
          <div class="space-y-5">
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">{{ t('settings.apiBaseUrl') }}</label>
              <input v-model="aiConfig.base_url" type="text" placeholder="https://api.openai.com/v1" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">{{ t('settings.model') }}</label>
              <input v-model="aiConfig.model" type="text" placeholder="gpt-4" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
            </div>
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">{{ t('settings.apiKey') }}</label>
              <input v-model="aiConfig.api_key" type="password" placeholder="sk-..." class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
            </div>
            <div class="pt-2">
              <button @click="saveAiConfig" :disabled="aiLoading" class="w-full py-2 text-sm bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors disabled:opacity-50">{{ aiLoading ? t('settings.saving') : t('settings.saveAiConfig') }}</button>
            </div>
          </div>
        </section>

        <!-- 系统推送通知（Telegram Bot / Bark / Webhook） -->
        <section class="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 p-6 flex-1">
          <div class="mb-6 border-b border-gray-200 dark:border-gray-800/60 pb-3 flex items-center justify-between gap-2">
            <div>
              <h2 class="text-base font-medium text-gray-900 dark:text-gray-100">{{ locale === 'zh' ? '通知推送中心' : 'Push Notification Center' }}</h2>
              <p class="text-[10px] text-gray-500 mt-1">{{ locale === 'zh' ? '统一配置 Telegram Bot / Bark / Webhook 推送渠道与定时报告' : 'Configure Telegram Bot, Bark, or Webhook alerts and daily digests' }}</p>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <button
                type="button"
                @click="handleTestPush"
                :disabled="pushTesting"
                class="px-3 py-1 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-100 bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-gray-800/60 transition-colors disabled:opacity-50"
              >
                {{ pushTesting ? (locale === 'zh' ? '发送中...' : 'Sending...') : (locale === 'zh' ? '测试推送' : 'Test Push') }}
              </button>
              <button 
                type="button"
                @click="settings.botEnabled = !settings.botEnabled"
                :aria-label="locale === 'zh' ? '启用或关闭通知推送' : 'Toggle push notifications'"
                class="relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors focus:outline-none"
                :class="settings.botEnabled ? 'bg-gray-900 dark:bg-gray-100' : 'bg-gray-300 dark:bg-gray-700'"
              >
                <span class="inline-block h-3.5 w-3.5 transform rounded-full bg-white dark:bg-gray-900 transition-transform" :class="settings.botEnabled ? 'translate-x-4' : 'translate-x-1'" />
              </button>
            </div>
          </div>

          <div class="space-y-4">
            <div class="space-y-1.5">
              <label class="text-xs text-gray-500 block">{{ locale === 'zh' ? '推送渠道' : 'Push Channel' }}</label>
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
                  class="py-1.5 text-xs border transition-colors"
                  :class="
                    settings.notifyChannel === ch.id
                      ? 'bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 border-gray-900 dark:border-gray-100 font-medium'
                      : 'bg-gray-50 dark:bg-gray-950 text-gray-600 dark:text-gray-400 border-gray-200 dark:border-gray-800 hover:border-gray-400'
                  "
                >
                  {{ ch.label }}
                </button>
              </div>
            </div>

            <template v-if="settings.notifyChannel === 'telegram'">
              <div class="space-y-1.5">
                <label class="text-xs text-gray-500 block">{{ t('settings.botToken') }}</label>
                <input v-model="settings.botToken" type="password" placeholder="123456:ABC-DEF..." class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-gray-500 block">{{ t('settings.targetChatId') }}</label>
                <input v-model="settings.botChatId" type="text" placeholder="-1001234567890" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
              </div>
              <div class="space-y-1.5">
                <label class="text-xs text-gray-500 block">{{ t('settings.threadId') }}</label>
                <input v-model="settings.botThreadId" type="text" :placeholder="t('settings.threadIdPlaceholder')" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
              </div>
            </template>

            <div v-else-if="settings.notifyChannel === 'bark'" class="space-y-1.5">
              <label class="text-xs text-gray-500 block">Bark URL</label>
              <input v-model="settings.notifyBarkUrl" type="text" placeholder="https://api.day.app/your_key/" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm font-mono outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
            </div>

            <div v-else class="space-y-1.5">
              <label class="text-xs text-gray-500 block">Webhook URL</label>
              <input v-model="settings.notifyWebhookUrl" type="text" placeholder="https://example.com/hook?title={title}&body={body}" class="w-full bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-transparent text-gray-900 dark:text-gray-200 px-3 py-2 text-sm font-mono outline-none transition-colors focus:bg-white dark:focus:bg-gray-800">
              <p class="text-[10px] text-gray-400">{{ locale === 'zh' ? '含 {title}/{body} 时发 GET 请求，否则发 JSON POST。' : 'Sends GET if {title}/{body} placeholders exist, otherwise JSON POST.' }}</p>
            </div>

            <div class="flex flex-wrap gap-x-6 gap-y-3 pt-2">
              <label class="flex items-center gap-2 cursor-pointer group">
                <input v-model="settings.botLoginNotify" type="checkbox" class="w-4 h-4 text-gray-900 dark:text-gray-100 bg-gray-100 border-gray-300 rounded focus:ring-0 dark:bg-gray-800 dark:border-gray-600">
                <span class="text-sm text-gray-700 dark:text-gray-300 group-hover:text-gray-900 dark:group-hover:text-gray-100 transition-colors">{{ t('settings.loginFailNotify') }}</span>
              </label>
              <label class="flex items-center gap-2 cursor-pointer group">
                <input v-model="settings.botTaskFailure" type="checkbox" class="w-4 h-4 text-gray-900 dark:text-gray-100 bg-gray-100 border-gray-300 rounded focus:ring-0 dark:bg-gray-800 dark:border-gray-600">
                <span class="text-sm text-gray-700 dark:text-gray-300 group-hover:text-gray-900 dark:group-hover:text-gray-100 transition-colors">{{ t('settings.taskFailNotify') }}</span>
              </label>
            </div>

            <!-- Scheduled Daily Digest & Account Health Check (aligned time inputs) -->
            <div class="pt-3 border-t border-gray-100 dark:border-gray-800/60 space-y-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <label class="flex items-center gap-2 cursor-pointer">
                  <input v-model="settings.dailyDigestEnabled" type="checkbox" class="w-4 h-4 accent-gray-900 dark:accent-gray-100">
                  <span class="text-xs font-medium text-gray-700 dark:text-gray-300">
                    {{ locale === 'zh' ? '每日签到汇总日报（不刷屏总结当日成功/失败与积分）' : 'Daily Digest Summary' }}
                  </span>
                </label>
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    @click="handleTriggerDigest"
                    :disabled="digestSending"
                    class="h-7 px-2 text-[11px] border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:border-gray-500 disabled:opacity-50"
                  >
                    {{ digestSending ? (locale === 'zh' ? '发送中...' : 'Sending...') : (locale === 'zh' ? '立即发一次' : 'Send Now') }}
                  </button>
                  <input
                    v-model="settings.dailyDigestTime"
                    type="time"
                    :aria-label="locale === 'zh' ? '每日汇总发送时间' : 'Daily digest time'"
                    class="h-7 w-[92px] px-2 text-xs font-mono border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-950 text-gray-900 dark:text-gray-100 outline-none"
                  />
                </div>
              </div>

              <div class="flex flex-wrap items-center justify-between gap-2">
                <label class="flex items-center gap-2 cursor-pointer">
                  <input v-model="settings.accountHealthCheckEnabled" type="checkbox" class="w-4 h-4 accent-gray-900 dark:accent-gray-100">
                  <span class="text-xs font-medium text-gray-700 dark:text-gray-300">
                    {{ locale === 'zh' ? '账号 Session 每日轻巡检（检测到掉线立即推送告警）' : 'Daily Account Session Health Check' }}
                  </span>
                </label>
                <input
                  v-model="settings.accountHealthCheckTime"
                  type="time"
                  :aria-label="locale === 'zh' ? '账号轻巡检时间' : 'Health check time'"
                  class="h-7 w-[92px] px-2 text-xs font-mono border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-950 text-gray-900 dark:text-gray-100 outline-none"
                />
              </div>
            </div>
            <div class="pt-2">
              <button @click="saveBotSettings" :disabled="botLoading" class="w-full py-2 text-sm bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors disabled:opacity-50">{{ botLoading ? t('settings.saving') : t('settings.saveChanges') }}</button>
            </div>
          </div>
        </section>
      </div>

      <!-- 数据管理（全宽） -->
      <section class="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 p-6 lg:col-span-2">
        <div class="mb-6 border-b border-gray-200 dark:border-gray-800/60 pb-3 flex items-center justify-between">
          <div>
            <h2 class="text-base font-medium text-gray-900 dark:text-gray-100">{{ t('settings.dataManagement') }}</h2>
            <p class="text-xs text-gray-500 mt-1">{{ t('settings.dataManagementDesc') }}</p>
          </div>
        </div>
        <div class="flex flex-col sm:flex-row gap-4 max-w-lg">
          <button 
            @click="handleExport"
            :disabled="dataLoading"
            class="flex-1 px-4 py-2 text-sm bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors disabled:opacity-50"
          >
            {{ dataLoading ? t('settings.processing') : t('settings.exportJson') }}
          </button>

          <label
            class="flex-1 flex items-center justify-center px-4 py-2 text-sm text-gray-700 dark:text-gray-200 bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-gray-800/60 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors cursor-pointer"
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
      </section>

    </div>
  </div>
</template>
