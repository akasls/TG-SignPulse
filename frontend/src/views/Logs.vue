<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, onMounted, onUnmounted, watch, computed, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Trash2, ArrowUpRight, Flame, Coins, FileText, ShieldCheck, Copy, Gift, PauseCircle, UserMinus, Radar } from 'lucide-vue-next'
import { redactDiagnosticText } from '../lib/redact'
import {
  getTaskHistoryLogs,
  getTaskHistoryLogDetail,
  clearTaskHistoryLogs,
  deleteTaskHistoryLog,
  getLoginAuditLogs,
  clearLoginAuditLogs,
  deleteLoginAuditLog,
  getPointsLedger,
  getDailyTaskStats,
  listAccounts,
  updateWorkflow,
  type PointsLedgerItem,
  type DailyLogStatItem,
  type LootSummary,
  type EphemeralJoinSummary,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import Modal from '../components/Modal.vue'
import CustomSelect from '../components/CustomSelect.vue'
import DatePicker from '../components/DatePicker.vue'
import AsyncChunkFallback from '../components/AsyncChunkFallback.vue'

const LogsVaultTab = defineAsyncComponent({
  loader: () => import('../components/logs/LogsVaultTab.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})
const LogsHygieneTab = defineAsyncComponent({
  loader: () => import('../components/logs/LogsHygieneTab.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})
const LogsAlphaTab = defineAsyncComponent({
  loader: () => import('../components/logs/LogsAlphaTab.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})

const { locale, t } = useI18n()
const route = useRoute()
const router = useRouter()
const toast = useToast()
const { ask } = useConfirm()

const translateLoginDetail = (detail: string | null | undefined, success: boolean): string => {
  if (!detail) return success ? t('logs.loginSuccess') : t('logs.loginFailed')
  const key = `logs.detail.${detail}`
  const translated = t(key)
  if (translated !== key) return translated
  return detail
}

const activeTab = ref<'tasks' | 'ledger' | 'vault' | 'hygiene' | 'alpha' | 'login'>('tasks')
const trendDays = ref<7 | 14>(7)
const dailyStats = ref<DailyLogStatItem[]>([])

const loadDailyStats = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    dailyStats.value = await getDailyTaskStats(token, trendDays.value)
  } catch {
    dailyStats.value = []
  }
}

const trendSummary = computed(() => {
  const total = dailyStats.value.reduce((acc, d) => acc + d.total, 0)
  const ok = dailyStats.value.reduce((acc, d) => acc + d.success, 0)
  const maxDay = Math.max(1, ...dailyStats.value.map((d) => d.total))
  const rate = total > 0 ? Math.round((ok / total) * 100) : null
  return { total, ok, maxDay, rate }
})

const topGainers = computed(() =>
  [...ledgerItems.value]
    .filter((x) => (x.delta ?? 0) > 0 || (x.avg_daily_delta ?? 0) > 0)
    .sort((a, b) => (b.avg_daily_delta ?? b.delta ?? 0) - (a.avg_daily_delta ?? a.delta ?? 0))
    .slice(0, 5)
)

const zombieAlerts = computed(() =>
  ledgerItems.value.filter((x) => x.health_status === 'zombie').slice(0, 5)
)

watch(trendDays, () => {
  loadDailyStats()
})

const filterTask = ref('')
const filterAccount = ref('')
const filterDate = ref('')
const filterStatus = ref<'' | 'success' | 'error'>('')

const PAGE_SIZE = 100
const rawTaskLogs = ref<any[]>([])
const taskLogsOffset = ref(0)
const hasMoreTaskLogs = ref(false)
const loadingMoreTasks = ref(false)
const ledgerItems = ref<PointsLedgerItem[]>([])
const ledgerHealthFilter = ref<'all' | 'healthy' | 'stagnant' | 'zombie'>('all')
const hygieneSummary = ref<EphemeralJoinSummary>({ total: 0, active: 0, due: 0, left: 0, kept: 0 })
const lootSummary = ref<LootSummary>({ total: 0, unused: 0, used: 0, expired: 0, expiring_soon: 0 })
const vaultTabRef = ref<{ refresh: (silent?: boolean) => Promise<void> } | null>(null)
const hygieneTabRef = ref<{ refresh: (silent?: boolean) => Promise<void> } | null>(null)
const alphaTabRef = ref<{ refresh: (silent?: boolean) => Promise<void> } | null>(null)
const pageLoading = ref(true)
const accountsList = ref<string[]>([])
const selectedLog = ref<any>(null)
const logDetail = ref<any>(null)
const detailLoading = ref(false)

const accountOptions = computed(() => [
  { label: t('logs.allAccounts'), value: '' },
  { label: locale.value === 'zh' ? '本地脚本引擎 (local)' : 'Local Script (local)', value: 'local' },
  ...accountsList.value.map(a => ({ label: a, value: a }))
])

const statusOptions = computed(() => [
  { label: t('logs.allStatus'), value: '' },
  { label: t('logs.success'), value: 'success' },
  { label: t('logs.failed'), value: 'error' }
])

const loadAccounts = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    const res = await listAccounts(token)
    accountsList.value = res.accounts.map((a: any) => a.name)
  } catch (e) {
    console.error('Failed to load accounts for filter', e)
  }
}

const dateFormatters = new Map<string, Intl.DateTimeFormat>()
const getDateFormatter = (loc: string) => {
  let fmt = dateFormatters.get(loc)
  if (!fmt) {
    fmt = new Intl.DateTimeFormat(loc, {
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    })
    dateFormatters.set(loc, fmt)
  }
  return fmt
}

const formatTime = (isoString: string) => {
  if (!isoString) return ''
  const d = new Date(isoString)
  if (Number.isNaN(d.getTime())) return isoString
  const loc = locale.value === 'zh' ? 'zh-CN' : 'en-US'
  return getDateFormatter(loc).format(d)
}

let logsAbortController: AbortController | null = null
let detailAbortController: AbortController | null = null
let activeLoadSeq = 0
let detailLoadSeq = 0
let lastLogsRefreshAt = 0
let logsLoadingInFlight = false

const logs = computed(() => {
  let filtered = rawTaskLogs.value
  if (filterTask.value.trim()) {
    const needle = filterTask.value.trim().toLowerCase()
    filtered = filtered.filter((l: any) => String(l.task_name || '').toLowerCase().includes(needle))
  }
  if (filterStatus.value) {
    filtered = filtered.filter((l: any) =>
      filterStatus.value === 'success' ? l.success : !l.success
    )
  }
  return filtered.map((l: any) => ({
    id: l.id,
    time: formatTime(l.created_at),
    created_at: l.created_at,
    account: l.account_name,
    task: l.task_name,
    status: l.success ? 'success' : 'error',
    text: l.bot_message || (l.message && l.message !== 'Task succeeded' && l.message !== 'Task failed' ? l.message : (l.success ? `${t('logs.taskPrefix')}${l.task_name} ${t('logs.success')}` : `${t('logs.taskPrefix')}${l.task_name} ${t('logs.failed')}`)),
    flow_line_count: l.flow_line_count || 0
  }))
})

const loadTaskLogs = async (append = false, signal?: AbortSignal, seq?: number) => {
  const token = getAuthToken()
  if (!token) return

  if (append) {
    loadingMoreTasks.value = true
  } else {
    taskLogsOffset.value = 0
  }

  try {
    const res = await getTaskHistoryLogs(token, {
      limit: PAGE_SIZE,
      offset: append ? taskLogsOffset.value : 0,
      account_name: filterAccount.value || undefined,
      date: filterDate.value || undefined,
      signal,
    })
    if (seq !== undefined && seq !== activeLoadSeq) return

    if (append) {
      rawTaskLogs.value = [...rawTaskLogs.value, ...res]
    } else {
      rawTaskLogs.value = res
    }
    taskLogsOffset.value = (append ? taskLogsOffset.value : 0) + res.length
    hasMoreTaskLogs.value = res.length >= PAGE_SIZE
  } catch (e: any) {
    if (e?.name === 'AbortError') return
    console.error('Failed to fetch logs', e)
  } finally {
    loadingMoreTasks.value = false
  }
}

const copyDiagnosticSummary = async () => {
  if (!selectedLog.value) return
  const lines = [
    `[TG-SignPulse Diagnostic]`,
    `Task: ${selectedLog.value.task}`,
    `Account: ${selectedLog.value.account}`,
    `Time: ${selectedLog.value.time}`,
    `Status: ${selectedLog.value.status}`,
    `Summary: ${logDetail.value?.message || selectedLog.value.text || ''}`,
  ]
  if (logDetail.value?.last_target_message) {
    lines.push(`Last Reply: ${logDetail.value.last_target_message}`)
  }
  if (Array.isArray(logDetail.value?.flow_logs) && logDetail.value.flow_logs.length > 0) {
    lines.push('--- Flow Tail ---', ...logDetail.value.flow_logs.slice(-30))
  }
  try {
    await navigator.clipboard.writeText(redactDiagnosticText(lines.join('\n')))
    toast.success(locale.value === 'zh' ? '已复制脱敏排错摘要' : 'Copied redacted diagnostic summary')
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败' : 'Copy failed')
  }
}

const rawLoginLogs = ref<any[]>([])
const loginLogsOffset = ref(0)
const hasMoreLoginLogs = ref(false)
const loadingMoreLogins = ref(false)

const loginLogs = computed(() =>
  rawLoginLogs.value.map((l: any) => ({
    id: l.id,
    time: formatTime(l.created_at),
    username: l.username,
    ip: l.ip_address || '-',
    status: l.success ? 'success' : 'error',
    text: translateLoginDetail(l.detail, l.success)
  }))
)

const loadLoginLogs = async (append = false, signal?: AbortSignal, seq?: number) => {
  const token = getAuthToken()
  if (!token) return

  if (append) {
    loadingMoreLogins.value = true
  } else {
    loginLogsOffset.value = 0
  }

  try {
    const res = await getLoginAuditLogs(token, {
      limit: PAGE_SIZE,
      offset: append ? loginLogsOffset.value : 0,
      date: filterDate.value || undefined,
      signal,
    })
    if (seq !== undefined && seq !== activeLoadSeq) return

    rawLoginLogs.value = append ? [...rawLoginLogs.value, ...res] : res
    loginLogsOffset.value = (append ? loginLogsOffset.value : 0) + res.length
    hasMoreLoginLogs.value = res.length >= PAGE_SIZE
  } catch (e: any) {
    if (e?.name === 'AbortError') return
    console.error('Failed to fetch login logs', e)
  } finally {
    loadingMoreLogins.value = false
  }
}

const loadLedger = async (signal?: AbortSignal, seq?: number) => {
  const token = getAuthToken()
  if (!token) return
  try {
    const res = await getPointsLedger(token, filterAccount.value || undefined, signal)
    if (seq !== undefined && seq !== activeLoadSeq) return
    ledgerItems.value = Array.isArray(res) ? res : []
  } catch (e: any) {
    if (e?.name === 'AbortError') return
    console.error('Failed to load points ledger', e)
  }
}

const ledgerCards = computed(() =>
  ledgerItems.value
    .filter((item) => {
      if (ledgerHealthFilter.value === 'all') return true
      return (item.health_status || 'healthy') === ledgerHealthFilter.value
    })
    .map((item) => {
      const pts = item.recent_points || []
      let maxAbs = 1
      for (const p of pts) {
        const v = Math.abs(p.num ?? 1)
        if (v > maxAbs) maxAbs = v
      }
      return {
        ...item,
        healthStatus: item.health_status || 'healthy',
        formattedLastUpdated: formatTime(item.last_updated),
        bars: pts.map((pt) => ({
          date: pt.date,
          raw: pt.raw,
          heightPct: Math.max(20, Math.round(((pt.num ?? 1) / maxAbs) * 100)),
        })),
      }
    })
)

const ledgerSummary = computed(() => {
  let totalSuccess = 0
  let maxStreak = 0
  let withValue = 0
  let zombies = 0
  for (const row of ledgerItems.value) {
    totalSuccess += row.success_runs
    if (row.streak_days > maxStreak) maxStreak = row.streak_days
    if (row.latest_raw) withValue += 1
    if (row.health_status === 'zombie') zombies += 1
  }
  return { count: ledgerItems.value.length, totalSuccess, maxStreak, withValue, zombies }
})

const handlePauseZombieWorkflow = async (item: PointsLedgerItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await updateWorkflow(token, item.workflow_id, { enabled: false })
    toast.success(locale.value === 'zh' ? `已暂停任务「${item.workflow_name}」` : `Paused "${item.workflow_name}"`)
    await loadLedger()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '暂停失败' : 'Failed to pause'))
  }
}

const loadLogs = async (silent = false) => {
  if (activeTab.value === 'vault') {
    lastLogsRefreshAt = Date.now()
    await vaultTabRef.value?.refresh(silent)
    if (!silent) pageLoading.value = false
    return
  }
  if (activeTab.value === 'hygiene') {
    lastLogsRefreshAt = Date.now()
    await hygieneTabRef.value?.refresh(silent)
    if (!silent) pageLoading.value = false
    return
  }
  if (activeTab.value === 'alpha') {
    lastLogsRefreshAt = Date.now()
    await alphaTabRef.value?.refresh(silent)
    if (!silent) pageLoading.value = false
    return
  }
  if (silent && logsLoadingInFlight) return
  if (logsAbortController) {
    logsAbortController.abort()
  }
  const controller = new AbortController()
  logsAbortController = controller
  const seq = ++activeLoadSeq
  logsLoadingInFlight = true
  lastLogsRefreshAt = Date.now()

  if (!silent) pageLoading.value = true
  try {
    if (activeTab.value === 'tasks') {
      await loadTaskLogs(false, controller.signal, seq)
    } else if (activeTab.value === 'ledger') {
      await loadLedger(controller.signal, seq)
    } else {
      await loadLoginLogs(false, controller.signal, seq)
    }
  } finally {
    if (seq === activeLoadSeq) {
      logsLoadingInFlight = false
      if (!silent) pageLoading.value = false
    }
  }
}

const closeLogDetail = () => {
  if (detailAbortController) {
    detailAbortController.abort()
    detailAbortController = null
  }
  selectedLog.value = null
  logDetail.value = null
  detailLoading.value = false
}

const openLogDetail = async (log: any) => {
  if (detailAbortController) {
    detailAbortController.abort()
  }
  selectedLog.value = log
  logDetail.value = null

  // Fetch full detail with flow_logs
  const token = getAuthToken()
  if (!token || !log.account || !log.task || !log.created_at) return

  const controller = new AbortController()
  detailAbortController = controller
  const seq = ++detailLoadSeq
  detailLoading.value = true
  try {
    const detail = await getTaskHistoryLogDetail(token, {
      account_name: log.account,
      task_name: log.task,
      created_at: log.created_at,
      signal: controller.signal,
    })
    if (seq === detailLoadSeq) {
      logDetail.value = detail
    }
  } catch (e: any) {
    if (e?.name === 'AbortError') return
    console.error('Failed to fetch log detail', e)
  } finally {
    if (seq === detailLoadSeq) {
      detailLoading.value = false
    }
  }
}

const handleClearLogs = async () => {
  const isTasks = activeTab.value === 'tasks'
  const msg = isTasks
    ? (locale.value === 'zh' ? '确定要清空全部任务执行日志吗？此操作不可恢复。' : 'Clear all task history logs?')
    : (locale.value === 'zh' ? '确定要清空全部登录审计日志吗？此操作不可恢复。' : 'Clear all login audit logs?')
  if (!(await ask({ message: msg, danger: true }))) return
  const token = getAuthToken()
  try {
    const res = isTasks ? await clearTaskHistoryLogs(token) : await clearLoginAuditLogs(token)
    toast.success(
      locale.value === 'zh'
        ? `已清理 ${res.cleared ?? 0} 条日志`
        : `Cleared ${res.cleared ?? 0} log entries`
    )
    await loadLogs()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '清理失败' : 'Clear failed'))
  }
}

const handleDeleteTaskLog = async (log: any, e: MouseEvent) => {
  e.stopPropagation()
  const token = getAuthToken()
  try {
    await deleteTaskHistoryLog(token, {
      account_name: log.account,
      task_name: log.task,
      created_at: log.created_at,
    })
    toast.success(locale.value === 'zh' ? '已删除该条日志' : 'Log deleted')
    await loadLogs()
  } catch (err: any) {
    toast.error(err.message || (locale.value === 'zh' ? '删除失败' : 'Delete failed'))
  }
}

const handleDeleteLoginLog = async (logId: number) => {
  const token = getAuthToken()
  try {
    await deleteLoginAuditLog(token, logId)
    toast.success(locale.value === 'zh' ? '已删除该条日志' : 'Log deleted')
    await loadLogs()
  } catch (err: any) {
    toast.error(err.message || (locale.value === 'zh' ? '删除失败' : 'Delete failed'))
  }
}

const goToTaskPage = () => {
  selectedLog.value = null
  logDetail.value = null
  router.push('/tasks')
}

let initialized = false
let applyingRouteQuery = false

watch([activeTab, filterAccount, filterDate], () => {
  if (initialized && !applyingRouteQuery) {
    loadLogs()
  }
})

const applyRouteQuery = () => {
  let changed = false
  applyingRouteQuery = true
  try {
    const qTab = route.query.tab as string | undefined
    if ((qTab === 'tasks' || qTab === 'ledger' || qTab === 'vault' || qTab === 'hygiene' || qTab === 'alpha' || qTab === 'login') && activeTab.value !== qTab) {
      activeTab.value = qTab
      changed = true
    }
    const qDate = route.query.date as string | undefined
    if (qDate && /^\d{4}-\d{2}-\d{2}$/.test(qDate) && filterDate.value !== qDate) {
      filterDate.value = qDate
      changed = true
    }
    const qAccount = route.query.account as string | undefined
    if (qAccount !== undefined && filterAccount.value !== qAccount) {
      filterAccount.value = qAccount
      changed = true
    }
  } finally {
    applyingRouteQuery = false
  }
  return changed
}

watch(
  () => [route.query.tab, route.query.date, route.query.account],
  () => {
    if (applyRouteQuery() && initialized) {
      loadLogs()
    }
  }
)

let autoRefreshTimer: ReturnType<typeof setTimeout> | null = null
let logsUnmounted = false

const stopAutoRefresh = () => {
  if (autoRefreshTimer) {
    clearTimeout(autoRefreshTimer)
    autoRefreshTimer = null
  }
}

const canSilentAutoRefresh = () => {
  if (document.visibilityState !== 'visible' || selectedLog.value || logsLoadingInFlight) {
    return false
  }
  // Do not overwrite user-paginated views (> first page) during background polling
  if (activeTab.value === 'tasks' && (loadingMoreTasks.value || taskLogsOffset.value > PAGE_SIZE)) {
    return false
  }
  if (activeTab.value === 'login' && (loadingMoreLogins.value || loginLogsOffset.value > PAGE_SIZE)) {
    return false
  }
  return true
}

const scheduleAutoRefresh = () => {
  if (logsUnmounted) return
  stopAutoRefresh()
  if (document.visibilityState !== 'visible') return
  autoRefreshTimer = setTimeout(async () => {
    autoRefreshTimer = null
    if (logsUnmounted || document.visibilityState !== 'visible') return
    if (canSilentAutoRefresh()) {
      await loadLogs(true)
    }
    scheduleAutoRefresh()
  }, 15_000)
}

const handleVisibilityRefresh = () => {
  if (document.visibilityState === 'visible') {
    if (canSilentAutoRefresh() && Date.now() - lastLogsRefreshAt >= 5_000) {
      loadLogs(true).finally(() => scheduleAutoRefresh())
    } else {
      scheduleAutoRefresh()
    }
  } else {
    stopAutoRefresh()
  }
}

onMounted(() => {
  logsUnmounted = false
  applyRouteQuery()
  initialized = true
  loadAccounts()
  loadDailyStats()
  loadLogs().finally(() => {
    scheduleAutoRefresh()
  })
  document.addEventListener('visibilitychange', handleVisibilityRefresh)
})

onUnmounted(() => {
  logsUnmounted = true
  document.removeEventListener('visibilitychange', handleVisibilityRefresh)
  stopAutoRefresh()
  if (logsAbortController) {
    logsAbortController.abort()
    logsAbortController = null
  }
  if (detailAbortController) {
    detailAbortController.abort()
    detailAbortController = null
  }
})
</script>

<template>
  <div class="w-full space-y-3.5">
    <!-- Single Integrated Panel: Top Tabs + Actions inside the Logs component -->
    <div class="rounded tg-panel overflow-hidden">
      <div class="px-2.5 sm:px-3.5 py-1.5 sm:py-2 border-b border-[var(--tg-border)] flex items-center justify-between gap-2">
        <div class="relative flex-1 min-w-0">
        <div class="flex items-center gap-1 overflow-x-auto no-scrollbar pr-4">
          <button
            type="button"
            @click="activeTab = 'tasks'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'tasks' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <FileText class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'tasks' ? 'text-[var(--tg-accent)]' : ''" />
            <span>{{ t('logs.taskLogs') }}</span>
            <span v-if="logs.length > 0" class="font-mono tabular-nums text-[11px] opacity-65">{{ logs.length }}</span>
            <span v-if="activeTab === 'tasks'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            @click="activeTab = 'ledger'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'ledger' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <Coins class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'ledger' ? 'text-amber-500' : ''" />
            <span>{{ locale === 'zh' ? '积分账本' : 'Ledger' }}</span>
            <span v-if="ledgerItems.length > 0" class="font-mono tabular-nums text-[11px] opacity-65">{{ ledgerItems.length }}</span>
            <span v-if="activeTab === 'ledger'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            @click="activeTab = 'vault'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'vault' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <Gift class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'vault' ? 'text-emerald-400' : ''" />
            <span>{{ t('logs.lootVault') }}</span>
            <span v-if="lootSummary.unused > 0" class="font-mono tabular-nums text-[11px] opacity-65">{{ lootSummary.unused }}</span>
            <span v-if="activeTab === 'vault'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            @click="activeTab = 'hygiene'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'hygiene' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <UserMinus class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'hygiene' ? 'text-sky-400' : ''" />
            <span>{{ t('logs.joinHygiene') }}</span>
            <span v-if="hygieneSummary.due > 0" class="font-mono tabular-nums text-[11px] text-amber-400">{{ hygieneSummary.due }}</span>
            <span v-if="activeTab === 'hygiene'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            @click="activeTab = 'alpha'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'alpha' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <Radar class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'alpha' ? 'text-violet-400' : ''" />
            <span>{{ t('logs.alphaRadar') }}</span>
            <span v-if="activeTab === 'alpha'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
          <button
            type="button"
            @click="activeTab = 'login'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'login' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <ShieldCheck class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'login' ? 'text-[var(--tg-accent)]' : ''" />
            <span>{{ t('logs.auditLogs') }}</span>
            <span v-if="loginLogs.length > 0" class="font-mono tabular-nums text-[11px] opacity-65">{{ loginLogs.length }}</span>
            <span v-if="activeTab === 'login'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-[var(--tg-accent)]"></span>
          </button>
        </div>
        <div class="pointer-events-none absolute inset-y-0 right-0 w-5 bg-gradient-to-l from-[var(--tg-surface)] to-transparent sm:hidden"></div>
        </div>

        <div class="flex items-center gap-1.5 shrink-0">
          <div v-if="activeTab === 'ledger'" class="w-28 sm:w-40">
            <CustomSelect v-model="filterAccount" size="xs" :options="accountOptions" />
          </div>
          <button
            v-if="activeTab !== 'ledger' && activeTab !== 'vault' && activeTab !== 'hygiene' && activeTab !== 'alpha'"
            type="button"
            @click="handleClearLogs"
            :disabled="activeTab === 'tasks' ? logs.length === 0 : loginLogs.length === 0"
            class="inline-flex items-center gap-1 px-2.5 h-8 rounded text-xs tg-btn-secondary !text-[var(--tg-muted)] hover:!border-rose-500/40 hover:!text-rose-400 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Trash2 class="w-3.5 h-3.5 shrink-0" />
            <span class="hidden sm:inline">{{ locale === 'zh' ? '清空' : 'Clear' }}</span>
          </button>
        </div>
      </div>

      <!-- Slim 7/14-Day Execution Trend Strip -->
      <div
        v-if="activeTab === 'tasks' && dailyStats.length > 0 && trendSummary.total > 0"
        class="px-2.5 sm:px-3.5 py-2 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/35 space-y-1.5"
      >
        <div class="flex items-center justify-between gap-2 text-[11px]">
          <div class="flex items-center gap-2 min-w-0">
            <span class="font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '执行趋势' : 'Run Trend' }}</span>
            <span class="font-mono text-[var(--tg-muted)]">
              {{ trendSummary.ok }}/{{ trendSummary.total }}
              <template v-if="trendSummary.rate !== null"> · <span :class="trendSummary.rate >= 80 ? 'text-emerald-400' : 'text-amber-400'">{{ trendSummary.rate }}%</span></template>
            </span>
          </div>
          <div class="flex items-center gap-1 shrink-0">
            <button
              v-for="dOpt in ([7, 14] as const)"
              :key="`tr_${dOpt}`"
              type="button"
              @click="trendDays = dOpt"
              class="px-1.5 py-0.5 rounded text-[10px] font-mono border cursor-pointer"
              :class="trendDays === dOpt ? 'border-[var(--tg-accent)] bg-[var(--tg-accent-soft)] text-[var(--tg-accent)]' : 'border-[var(--tg-border)] text-[var(--tg-muted)]'"
            >
              {{ dOpt }}d
            </button>
          </div>
        </div>
        <div class="grid gap-1 items-end h-10" :style="{ gridTemplateColumns: `repeat(${dailyStats.length}, minmax(0, 1fr))` }">
          <div
            v-for="day in dailyStats"
            :key="`ds_${day.date}`"
            class="h-full flex flex-col items-center justify-end gap-0.5 min-w-0"
            :title="`${day.date}: ${day.success}✓ / ${day.failed}✗`"
          >
            <div v-if="day.total > 0" class="w-full flex flex-col justify-end overflow-hidden rounded-t-sm" :style="{ height: `${Math.max(4, Math.round((day.total / trendSummary.maxDay) * 26))}px` }">
              <div v-if="day.failed > 0" class="w-full bg-rose-500/80" :style="{ height: `${Math.max(2, Math.round((day.failed / day.total) * 100))}%` }"></div>
              <div v-if="day.success > 0" class="w-full bg-emerald-500/80 flex-1"></div>
            </div>
            <div v-else class="w-full h-0.5 bg-[var(--tg-border)]/60"></div>
            <span class="text-[8px] sm:text-[9px] font-mono text-[var(--tg-muted)] truncate w-full text-center leading-none">
              {{ day.label }}
            </span>
          </div>
        </div>
      </div>

      <!-- Integrated Filter Row for Task Logs (compact 2x2 grid on mobile) -->
      <div v-if="activeTab === 'tasks'" class="px-2.5 sm:px-3.5 py-2 sm:py-2.5 border-b border-[var(--tg-border)] grid grid-cols-2 lg:grid-cols-4 gap-1.5 sm:gap-2 items-center">
        <input
          v-model="filterTask"
          type="text"
          :placeholder="t('logs.taskName')"
          class="tg-input h-9 rounded px-3 text-xs w-full placeholder:text-[var(--tg-muted)]"
        >
        <CustomSelect v-model="filterAccount" size="sm" :options="accountOptions" />
        <CustomSelect v-model="filterStatus" size="sm" :options="statusOptions" />
        <DatePicker v-model="filterDate" size="sm" />
      </div>

      <!-- Integrated Summary Row for Points Ledger (1 compact horizontal row on mobile) -->
      <div v-if="activeTab === 'ledger'" class="px-2.5 sm:px-3.5 py-2.5 sm:py-3 border-b border-[var(--tg-border)] space-y-2 sm:space-y-2.5">
        <div class="grid grid-cols-4 gap-1.5 sm:gap-2.5">
          <div class="px-2 py-1.5 sm:px-3.5 sm:py-2.5 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
            <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '追踪账本' : 'Tracked' }}</div>
            <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-[var(--tg-text)] mt-0.5">{{ ledgerSummary.count }}</div>
          </div>
          <div class="px-2 py-1.5 sm:px-3.5 sm:py-2.5 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
            <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '累计打卡' : 'Success' }}</div>
            <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-emerald-400 mt-0.5">{{ ledgerSummary.totalSuccess }}</div>
          </div>
          <div class="px-2 py-1.5 sm:px-3.5 sm:py-2.5 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
            <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '最高连签' : 'Streak' }}</div>
            <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-amber-400 flex items-center gap-0.5 sm:gap-1 mt-0.5">
              <Flame class="w-3 h-3 sm:w-3.5 sm:h-3.5 shrink-0" />
              <span class="truncate">{{ ledgerSummary.maxStreak }}{{ locale === 'zh' ? '天' : 'd' }}</span>
            </div>
          </div>
          <div class="px-2 py-1.5 sm:px-3.5 sm:py-2.5 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
            <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '僵尸/异常' : 'Zombie' }}</div>
            <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-rose-400 mt-0.5">{{ ledgerSummary.zombies }}</div>
          </div>
        </div>
        <div v-if="topGainers.length > 0 || zombieAlerts.length > 0" class="grid grid-cols-1 md:grid-cols-2 gap-2 pt-0.5">
          <div v-if="topGainers.length > 0" class="p-2 rounded border border-emerald-500/20 bg-emerald-500/[0.04] flex flex-wrap items-center gap-1.5 text-[11px]">
            <span class="text-emerald-400 font-medium shrink-0">{{ locale === 'zh' ? '收益榜:' : 'Top Gainers:' }}</span>
            <span
              v-for="g in topGainers"
              :key="`tg_${g.account_name}_${g.workflow_id}`"
              class="px-1.5 py-0.5 rounded font-mono text-[10px] bg-[var(--tg-surface)] border border-emerald-500/25 text-[var(--tg-text)]"
            >
              {{ g.workflow_name }} <span class="text-emerald-400">+{{ (g.avg_daily_delta ?? g.delta ?? 0).toFixed(1).replace(/\.0$/, '') }}{{ g.unit }}</span>
            </span>
          </div>
          <div v-if="zombieAlerts.length > 0" class="p-2 rounded border border-rose-500/20 bg-rose-500/[0.04] flex flex-wrap items-center gap-1.5 text-[11px]">
            <span class="text-rose-400 font-medium shrink-0">{{ locale === 'zh' ? '掉队/僵尸:' : 'Zombies:' }}</span>
            <span
              v-for="z in zombieAlerts"
              :key="`zb_${z.account_name}_${z.workflow_id}`"
              class="px-1.5 py-0.5 rounded font-mono text-[10px] bg-[var(--tg-surface)] border border-rose-500/25 text-rose-300"
            >
              {{ z.workflow_name }} ({{ z.account_name }})
            </span>
          </div>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          <button
            v-for="pill in ([
              { id: 'all', label: locale === 'zh' ? '全部' : 'All' },
              { id: 'healthy', label: locale === 'zh' ? '健康' : 'Healthy' },
              { id: 'stagnant', label: locale === 'zh' ? '无增长' : 'Stagnant' },
              { id: 'zombie', label: locale === 'zh' ? '僵尸/异常' : 'Zombie' },
            ] as const)"
            :key="pill.id"
            type="button"
            @click="ledgerHealthFilter = pill.id"
            class="h-6 px-2.5 rounded text-[11px] font-medium transition-colors cursor-pointer"
            :class="ledgerHealthFilter === pill.id ? 'tg-chip-active' : 'tg-chip'"
          >
            {{ pill.label }}
          </button>
        </div>
      </div>

      <!-- Page Loading -->
      <div v-if="pageLoading" class="flex items-center justify-center py-20">
        <svg class="animate-spin w-6 h-6 text-emerald-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
      </div>

      <!-- TAB 1: TASK EXECUTION LOGS (Desktop structured table + Mobile stacked cards, zero horizontal scroll) -->
      <div v-else-if="activeTab === 'tasks'">
        <div v-if="logs.length === 0" class="px-6 py-16 text-center">
          <p class="text-sm text-[var(--tg-text)] font-medium">{{ t('logs.empty') }}</p>
        </div>

        <template v-else>
          <!-- Desktop Table Header (md+) -->
          <div class="hidden md:grid md:grid-cols-12 gap-3 px-4 py-2.5 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/65 text-[11px] font-medium text-[var(--tg-muted)]">
            <div class="col-span-2">{{ locale === 'zh' ? '时间' : 'Time' }}</div>
            <div class="col-span-2">{{ locale === 'zh' ? '账号' : 'Account' }}</div>
            <div class="col-span-2">{{ locale === 'zh' ? '工作流' : 'Workflow' }}</div>
            <div class="col-span-5">{{ locale === 'zh' ? '执行结果' : 'Result' }}</div>
            <div class="col-span-1 text-right">{{ locale === 'zh' ? '操作' : 'Actions' }}</div>
          </div>

          <div class="divide-y divide-[var(--tg-divider)]">
            <div
              v-for="log in logs"
              :key="log.id"
              @click="openLogDetail(log)"
              class="group px-3 sm:px-4 py-2 sm:py-2.5 hover:bg-[var(--tg-hover)] transition-colors cursor-pointer"
            >
              <!-- Desktop Row (md+) -->
              <div class="hidden md:grid md:grid-cols-12 gap-3 items-center text-xs">
                <div class="col-span-2 font-mono text-[11px] text-[var(--tg-muted)] truncate">{{ log.time }}</div>
                <div class="col-span-2 min-w-0">
                  <span class="font-mono text-[var(--tg-text)]/85 truncate block">{{ log.account }}</span>
                </div>
                <div class="col-span-2 text-[var(--tg-text)] font-medium truncate">{{ log.task }}</div>
                <div class="col-span-5 flex items-center gap-2 min-w-0">
                  <span
                    class="w-1.5 h-1.5 rounded-full shrink-0"
                    :class="log.status === 'success' ? 'bg-emerald-400' : 'bg-rose-400'"
                  ></span>
                  <span
                    class="truncate font-mono text-[11px]"
                    :class="log.status === 'error' ? 'text-rose-400/90' : 'text-[var(--tg-text)]/85'"
                  >
                    {{ log.text }}
                  </span>
                </div>
                <div class="col-span-1 flex justify-end">
                  <button
                    type="button"
                    @click="handleDeleteTaskLog(log, $event)"
                    class="opacity-0 group-hover:opacity-100 focus-visible:opacity-100 p-1 rounded text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/10 transition-all cursor-pointer"
                    :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
                    :aria-label="locale === 'zh' ? '删除该条记录' : 'Delete'"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <!-- Mobile Card Row (< md, zero horizontal scroll) -->
              <div class="md:hidden space-y-1">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-2 min-w-0">
                    <span
                      class="w-1.5 h-1.5 rounded-full shrink-0"
                      :class="log.status === 'success' ? 'bg-emerald-400' : 'bg-rose-400'"
                    ></span>
                    <span class="text-xs font-medium text-[var(--tg-text)] truncate">{{ log.task }}</span>
                  </div>
                  <div class="flex items-center gap-1.5 shrink-0">
                    <span class="text-[10px] font-mono text-[var(--tg-muted)]">{{ log.time }}</span>
                    <button
                      type="button"
                      @click="handleDeleteTaskLog(log, $event)"
                      class="p-1 rounded text-[var(--tg-muted)] hover:text-rose-400 cursor-pointer"
                      :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
                      :aria-label="locale === 'zh' ? '删除该条记录' : 'Delete'"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
                <div class="flex items-start justify-between gap-2 pl-3.5">
                  <p
                    class="text-[11px] font-mono leading-relaxed break-all line-clamp-2 flex-1"
                    :class="log.status === 'error' ? 'text-rose-400/90' : 'text-[var(--tg-muted)]'"
                  >
                    {{ log.text }}
                  </p>
                  <span class="px-1.5 py-0.5 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[10px] font-mono text-[var(--tg-muted)] shrink-0">
                    {{ log.account }}
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div v-if="hasMoreTaskLogs" class="p-3 border-t border-[var(--tg-border)] flex justify-center">
            <button
              type="button"
              :disabled="loadingMoreTasks"
              @click="loadTaskLogs(true)"
              class="h-8 px-4 rounded text-xs tg-btn-secondary disabled:opacity-50"
            >
              {{ loadingMoreTasks ? (locale === 'zh' ? '加载中...' : 'Loading...') : (locale === 'zh' ? '加载更多' : 'Load More') }}
            </button>
          </div>
        </template>
      </div>

      <!-- TAB 2: POINTS LEDGER -->
      <div v-else-if="activeTab === 'ledger'" class="p-3.5 sm:p-4">
        <div v-if="ledgerItems.length === 0" class="py-14 text-center">
          <p class="text-sm font-medium text-[var(--tg-text)]">
            {{ locale === 'zh' ? '暂无账本记录' : 'No ledger entries' }}
          </p>
        </div>

        <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          <div
            v-for="item in ledgerCards"
            :key="`${item.account_name}_${item.workflow_id}`"
            class="p-4 rounded bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] flex flex-col justify-between gap-3"
          >
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ item.workflow_name }}</span>
                  <span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] shrink-0">
                    {{ item.account_name }}
                  </span>
                </div>
                <div class="text-[11px] font-mono text-[var(--tg-muted)] mt-1">
                  {{ locale === 'zh' ? '成功' : 'OK' }} {{ item.success_runs }}/{{ item.total_runs }}
                  <template v-if="item.success_rate !== undefined"> ({{ item.success_rate }}%)</template>
                  · {{ item.formattedLastUpdated }}
                </div>
                <div class="flex flex-wrap items-center gap-1.5 mt-1.5">
                  <span
                    class="px-1.5 py-0.5 rounded text-[10px] font-medium"
                    :class="item.healthStatus === 'zombie' ? 'bg-rose-500/15 text-rose-400' : item.healthStatus === 'stagnant' ? 'bg-amber-500/15 text-amber-300' : 'bg-emerald-500/12 text-emerald-400'"
                  >
                    {{ item.healthStatus === 'zombie' ? (locale === 'zh' ? '僵尸/异常' : 'Zombie') : item.healthStatus === 'stagnant' ? (locale === 'zh' ? '零增长' : 'Stagnant') : (locale === 'zh' ? '健康' : 'Healthy') }}
                  </span>
                  <span v-if="item.avg_daily_delta !== null && item.avg_daily_delta !== undefined" class="text-[10px] font-mono text-[var(--tg-muted)]">
                    {{ locale === 'zh' ? '均值' : 'Avg' }} {{ item.avg_daily_delta > 0 ? `+${item.avg_daily_delta}` : item.avg_daily_delta }}
                  </span>
                  <button
                    v-if="item.healthStatus === 'zombie' && item.workflow_enabled !== false"
                    type="button"
                    @click="handlePauseZombieWorkflow(item)"
                    class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-rose-500/15 text-rose-300 hover:bg-rose-500/25 transition-colors"
                  >
                    <PauseCircle class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '暂停任务' : 'Pause' }}</span>
                  </button>
                </div>
              </div>
              <span
                v-if="item.streak_days > 0"
                class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] font-mono bg-amber-500/12 text-amber-300 shrink-0"
              >
                <Flame class="w-3 h-3" />
                {{ item.streak_days }}{{ locale === 'zh' ? '天' : 'd' }}
              </span>
            </div>

            <div class="flex items-end justify-between gap-3 pt-2 border-t border-[var(--tg-divider)]">
              <div class="flex items-baseline gap-2 min-w-0">
                <span class="text-lg font-semibold font-mono text-[var(--tg-text)] truncate">
                  {{ item.latest_raw || (locale === 'zh' ? '已打卡' : 'Checked-in') }}
                </span>
                <span
                  v-if="item.delta !== null && item.delta !== undefined && item.delta !== 0"
                  class="text-xs font-mono font-medium shrink-0"
                  :class="item.delta > 0 ? 'text-emerald-400' : 'text-rose-400'"
                >
                  {{ item.delta > 0 ? `+${item.delta}` : item.delta }}
                </span>
              </div>

              <!-- Mini 7-sample sparkline -->
              <div v-if="item.bars.length" class="flex items-end gap-1 h-7 shrink-0">
                <div
                  v-for="(bar, pIdx) in item.bars"
                  :key="pIdx"
                  :title="`${bar.date}: ${bar.raw}`"
                  class="w-2 rounded-t bg-emerald-500/75"
                  :style="{ height: `${bar.heightPct}%` }"
                ></div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- TAB 3: LOOT / VOUCHER VAULT (Lazy Chunk) -->
      <LogsVaultTab
        v-else-if="activeTab === 'vault'"
        ref="vaultTabRef"
        v-model:filterAccount="filterAccount"
        :accountOptions="accountOptions"
        :formatTime="formatTime"
        @summary-change="(s) => (lootSummary = s)"
      />

      <!-- TAB 6: ALPHA / DROP DISCOVERY RADAR (Lazy Chunk) -->
      <LogsAlphaTab
        v-else-if="activeTab === 'alpha'"
        ref="alphaTabRef"
      />

      <!-- TAB 5: EPHEMERAL JOIN HYGIENE (Lazy Chunk) -->
      <LogsHygieneTab
        v-else-if="activeTab === 'hygiene'"
        ref="hygieneTabRef"
        :filterAccount="filterAccount"
        :formatTime="formatTime"
        @summary-change="(s) => (hygieneSummary = s)"
      />

      <!-- TAB 4: LOGIN AUDIT LOGS (Desktop table + Mobile stacked cards) -->
      <div v-else>
        <div v-if="loginLogs.length === 0" class="px-6 py-16 text-center">
          <p class="text-sm text-[var(--tg-text)] font-medium">{{ locale === 'zh' ? '暂无登录审计记录' : 'No login audit logs yet' }}</p>
        </div>
        <template v-else>
          <div class="hidden md:grid md:grid-cols-12 gap-3 px-4 py-2.5 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/65 text-[11px] font-medium text-[var(--tg-muted)]">
            <div class="col-span-3">{{ locale === 'zh' ? '时间' : 'Time' }}</div>
            <div class="col-span-2">{{ locale === 'zh' ? '用户' : 'User' }}</div>
            <div class="col-span-2">IP</div>
            <div class="col-span-4">{{ locale === 'zh' ? '结果' : 'Detail' }}</div>
            <div class="col-span-1 text-right">{{ locale === 'zh' ? '操作' : 'Actions' }}</div>
          </div>
          <div class="divide-y divide-[var(--tg-divider)]">
            <div
              v-for="log in loginLogs"
              :key="log.id"
              class="group px-3.5 sm:px-4 py-2.5 hover:bg-[var(--tg-hover)] transition-colors"
            >
              <!-- Desktop Row -->
              <div class="hidden md:grid md:grid-cols-12 gap-3 items-center text-xs">
                <div class="col-span-3 font-mono text-[11px] text-[var(--tg-muted)] truncate">{{ log.time }}</div>
                <div class="col-span-2 font-mono text-[var(--tg-text)]/85 truncate">{{ log.username }}</div>
                <div class="col-span-2 font-mono text-[11px] text-[var(--tg-muted)] truncate">{{ log.ip }}</div>
                <div class="col-span-4 flex items-center gap-2 min-w-0">
                  <span class="w-1.5 h-1.5 rounded-full shrink-0" :class="log.status === 'success' ? 'bg-emerald-400' : 'bg-rose-400'"></span>
                  <span class="truncate text-xs" :class="log.status === 'error' ? 'text-rose-400/90' : 'text-[var(--tg-text)]/85'">{{ log.text }}</span>
                </div>
                <div class="col-span-1 flex justify-end">
                  <button
                    type="button"
                    @click="handleDeleteLoginLog(log.id)"
                    class="opacity-0 group-hover:opacity-100 focus-visible:opacity-100 p-1 rounded text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/10 transition-all cursor-pointer"
                    :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
                    :aria-label="locale === 'zh' ? '删除该条记录' : 'Delete'"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <!-- Mobile Card Row -->
              <div class="md:hidden space-y-1">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-2 min-w-0">
                    <span class="w-1.5 h-1.5 rounded-full shrink-0" :class="log.status === 'success' ? 'bg-emerald-400' : 'bg-rose-400'"></span>
                    <span class="text-xs font-medium font-mono text-[var(--tg-text)] truncate">{{ log.username }}</span>
                    <span class="text-[10px] font-mono text-[var(--tg-muted)] truncate">{{ log.ip }}</span>
                  </div>
                  <div class="flex items-center gap-1.5 shrink-0">
                    <span class="text-[10px] font-mono text-[var(--tg-muted)]">{{ log.time }}</span>
                    <button
                      type="button"
                      @click="handleDeleteLoginLog(log.id)"
                      class="p-1 rounded text-[var(--tg-muted)] hover:text-rose-400 cursor-pointer"
                      :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
                      :aria-label="locale === 'zh' ? '删除该条记录' : 'Delete'"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
                <div class="pl-3.5 text-xs" :class="log.status === 'error' ? 'text-rose-400/90' : 'text-[var(--tg-muted)]'">
                  {{ log.text }}
                </div>
              </div>
            </div>
          </div>
          <div v-if="hasMoreLoginLogs" class="p-3 border-t border-[var(--tg-border)] flex justify-center">
            <button
              type="button"
              :disabled="loadingMoreLogins"
              @click="loadLoginLogs(true)"
              class="h-8 px-4 rounded text-xs tg-btn-secondary disabled:opacity-50"
            >
              {{ loadingMoreLogins ? (locale === 'zh' ? '加载中...' : 'Loading...') : (locale === 'zh' ? '加载更多' : 'Load More') }}
            </button>
          </div>
        </template>
      </div>
    </div>

    <!-- Log Detail Modal -->
    <Modal :isOpen="!!selectedLog" @close="closeLogDetail" :title="t('logs.detailTitle')">
      <div v-if="selectedLog" class="space-y-3 text-sm">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2.5">
            <div class="w-2 h-2 rounded-full" :class="selectedLog.status === 'success' ? 'bg-emerald-500' : 'bg-rose-500'"></div>
            <span class="font-medium text-[var(--tg-text)]">{{ selectedLog.status === 'success' ? t('logs.execSuccess') : t('logs.execFailed') }}</span>
          </div>
          <div class="flex items-center gap-1.5">
            <button
              type="button"
              @click="copyDiagnosticSummary"
              class="inline-flex items-center gap-1 h-7 px-2.5 rounded text-xs tg-btn-secondary"
              :title="locale === 'zh' ? '自动脱敏后复制排错摘要' : 'Copy redacted diagnostic summary'"
            >
              <Copy class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '复制脱敏摘要' : 'Copy Summary' }}</span>
            </button>
            <button
              v-if="selectedLog.status === 'error'"
              type="button"
              @click="goToTaskPage"
              class="inline-flex items-center gap-1 h-7 px-2.5 rounded text-xs tg-btn-secondary"
            >
              <span>{{ locale === 'zh' ? '去任务页排查' : 'Open Tasks' }}</span>
              <ArrowUpRight class="w-3 h-3" />
            </button>
          </div>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
          <div><span class="text-[var(--tg-muted)]">{{ t('logs.time') }} </span><span class="font-mono text-[var(--tg-text)]">{{ selectedLog.time }}</span></div>
          <div><span class="text-[var(--tg-muted)]">{{ t('logs.account') }} </span><span class="font-mono text-[var(--tg-text)]">{{ selectedLog.account }}</span></div>
          <div class="sm:col-span-2"><span class="text-[var(--tg-muted)]">{{ t('logs.task') }} </span><span class="text-[var(--tg-text)]">{{ selectedLog.task }}</span></div>
        </div>

        <!-- Detailed log content -->
        <div class="pt-2 border-t border-[var(--tg-border)]">
          <!-- Loading state -->
          <div v-if="detailLoading" class="flex items-center gap-2 text-xs text-[var(--tg-muted)] py-4 justify-center">
            <svg class="animate-spin w-4 h-4 text-emerald-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
            {{ t('common.loading') }}
          </div>

          <!-- Last target message -->
          <div v-if="logDetail?.last_target_message" class="mb-3">
            <div class="text-xs text-[var(--tg-muted)] mb-1 font-semibold">{{ t('taskLogs.lastResponse') }}</div>
            <div class="p-2.5 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-xs whitespace-pre-wrap break-all max-h-40 overflow-y-auto text-[var(--tg-text)]">{{ logDetail.last_target_message }}</div>
          </div>

          <!-- Flow logs (detailed execution log) -->
          <div v-if="logDetail?.flow_logs && logDetail.flow_logs.length > 0" class="mb-3">
            <div class="text-xs text-[var(--tg-muted)] mb-1 font-semibold">{{ t('taskLogs.logDetail') }}</div>
            <div class="p-3 rounded bg-[var(--tg-code-bg)] text-[var(--tg-text)] border border-[var(--tg-border)] text-xs font-mono whitespace-pre-wrap break-all max-h-60 overflow-y-auto">
              <div v-for="(line, i) in logDetail.flow_logs" :key="i">{{ line }}</div>
              <div v-if="logDetail.flow_truncated" class="text-[var(--tg-muted)] italic mt-1">{{ t('taskLogs.truncated') }}</div>
            </div>
          </div>

          <!-- Summary / fallback message -->
          <div v-else-if="!detailLoading">
            <div class="text-xs text-[var(--tg-muted)] mb-1">{{ t('logs.execInfo') }}</div>
            <div class="p-2.5 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-xs font-mono whitespace-pre-wrap break-all max-h-60 overflow-y-auto text-[var(--tg-text)]">{{ logDetail?.message || selectedLog.text || t('logs.noDetail') }}</div>
          </div>
        </div>
      </div>
    </Modal>
  </div>
</template>
