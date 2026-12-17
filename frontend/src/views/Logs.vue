<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, onMounted, watch, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { RefreshCw, Trash2, ArrowUpRight, Download, Flame, Coins, TrendingUp, FileText, ShieldCheck, Copy, AlertTriangle } from 'lucide-vue-next'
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
  exportPointsLedgerCsv,
  exportTaskLogsCsv,
  listAccounts,
  type PointsLedgerItem,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import Modal from '../components/Modal.vue'
import CustomSelect from '../components/CustomSelect.vue'
import DatePicker from '../components/DatePicker.vue'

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

const activeTab = ref<'tasks' | 'ledger' | 'login'>('tasks')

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
const exportingCsv = ref(false)
const pageLoading = ref(true)
const accountsList = ref<string[]>([])
const selectedLog = ref<any>(null)
const logDetail = ref<any>(null)
const detailLoading = ref(false)

const accountOptions = computed(() => [
  { label: t('logs.allAccounts'), value: '' },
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

const formatTime = (isoString: string) => {
  if (!isoString) return ''
  const d = new Date(isoString)
  const loc = locale.value === 'zh' ? 'zh-CN' : 'en-US'
  return d.toLocaleString(loc, { hour12: false })
}

const failedTaskLogsCount = computed(() => rawTaskLogs.value.filter((l: any) => !l.success).length)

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

const loadTaskLogs = async (append = false) => {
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
      date: filterDate.value || undefined
    })

    if (append) {
      rawTaskLogs.value = [...rawTaskLogs.value, ...res]
    } else {
      rawTaskLogs.value = res
    }
    taskLogsOffset.value = (append ? taskLogsOffset.value : 0) + res.length
    hasMoreTaskLogs.value = res.length >= PAGE_SIZE
  } catch (e) {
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

const loginLogs = ref<any[]>([])
const loginLogsOffset = ref(0)
const hasMoreLoginLogs = ref(false)
const loadingMoreLogins = ref(false)
const loadLoginLogs = async (append = false) => {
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
      date: filterDate.value || undefined
    })

    const mapped = res.map((l: any) => ({
      id: l.id,
      time: formatTime(l.created_at),
      username: l.username,
      ip: l.ip_address || '-',
      status: l.success ? 'success' : 'error',
      text: translateLoginDetail(l.detail, l.success)
    }))
    loginLogs.value = append ? [...loginLogs.value, ...mapped] : mapped
    loginLogsOffset.value = (append ? loginLogsOffset.value : 0) + res.length
    hasMoreLoginLogs.value = res.length >= PAGE_SIZE
  } catch (e) {
    console.error('Failed to fetch login logs', e)
  } finally {
    loadingMoreLogins.value = false
  }
}

const loadLedger = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    const res = await getPointsLedger(token, filterAccount.value || undefined)
    ledgerItems.value = Array.isArray(res) ? res : []
  } catch (e) {
    console.error('Failed to load points ledger', e)
  }
}

const handleExportLedgerCsv = async () => {
  const token = getAuthToken()
  if (!token || exportingCsv.value) return
  exportingCsv.value = true
  try {
    const blob = await exportPointsLedgerCsv(token, filterAccount.value || undefined)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `tg-signpulse-ledger-${new Date().toISOString().slice(0, 10)}.csv`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    toast.success(locale.value === 'zh' ? '已导出积分账本 CSV' : 'Exported ledger CSV')
  } catch (e: any) {
    toast.error(e?.message || '导出失败')
  } finally {
    exportingCsv.value = false
  }
}

const handleExportTaskLogsCsv = async () => {
  const token = getAuthToken()
  if (!token || exportingCsv.value) return
  exportingCsv.value = true
  try {
    const blob = await exportTaskLogsCsv(token, {
      account_name: filterAccount.value || undefined,
      date: filterDate.value || undefined,
      task_name: filterTask.value.trim() || undefined,
      status_filter: filterStatus.value || undefined,
      limit: 500,
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `tg-signpulse-task-logs-${new Date().toISOString().slice(0, 10)}.csv`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    toast.success(locale.value === 'zh' ? '已导出任务执行日志 CSV' : 'Exported task logs CSV')
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '导出失败' : 'Export failed'))
  } finally {
    exportingCsv.value = false
  }
}

const ledgerSummary = computed(() => {
  let totalSuccess = 0
  let maxStreak = 0
  let withValue = 0
  for (const row of ledgerItems.value) {
    totalSuccess += row.success_runs
    if (row.streak_days > maxStreak) maxStreak = row.streak_days
    if (row.latest_raw) withValue += 1
  }
  return { count: ledgerItems.value.length, totalSuccess, maxStreak, withValue }
})

const loadLogs = async () => {
  pageLoading.value = true
  try {
    if (activeTab.value === 'tasks') {
      await loadTaskLogs()
    } else if (activeTab.value === 'ledger') {
      await loadLedger()
    } else {
      await loadLoginLogs()
    }
  } finally {
    pageLoading.value = false
  }
}

const openLogDetail = async (log: any) => {
  selectedLog.value = log
  logDetail.value = null

  // Fetch full detail with flow_logs
  const token = getAuthToken()
  if (!token || !log.account || !log.task || !log.created_at) return

  detailLoading.value = true
  try {
    const detail = await getTaskHistoryLogDetail(token, {
      account_name: log.account,
      task_name: log.task,
      created_at: log.created_at
    })
    logDetail.value = detail
  } catch (e) {
    console.error('Failed to fetch log detail', e)
  } finally {
    detailLoading.value = false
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

watch(activeTab, () => {
  if (initialized) loadLogs()
})

watch([filterAccount, filterDate], () => {
  if (initialized) loadLogs()
})

const applyRouteQuery = () => {
  const qTab = route.query.tab as string | undefined
  if (qTab === 'tasks' || qTab === 'ledger' || qTab === 'login') {
    activeTab.value = qTab
  }
  const qDate = route.query.date as string | undefined
  if (qDate && /^\d{4}-\d{2}-\d{2}$/.test(qDate)) {
    filterDate.value = qDate
  }
  const qAccount = route.query.account as string | undefined
  if (qAccount !== undefined) {
    filterAccount.value = qAccount
  }
}

watch(
  () => [route.query.tab, route.query.date, route.query.account],
  () => {
    applyRouteQuery()
  }
)

onMounted(() => {
  applyRouteQuery()
  initialized = true
  loadAccounts()
  loadLogs()
})
</script>

<template>
  <div class="flex flex-col h-full">
    <!-- Tabs + Actions -->
    <div class="flex flex-wrap items-center justify-between gap-2.5 mb-4 pb-2.5 border-b border-[var(--tg-border)]">
      <div class="inline-flex items-center max-w-full overflow-x-auto no-scrollbar p-1 rounded-lg bg-[var(--tg-subtle)] border border-[var(--tg-border)] gap-0.5">
        <button
          @click="activeTab = 'tasks'"
          class="px-3 h-7 rounded-md text-xs font-medium inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors"
          :class="activeTab === 'tasks' ? 'bg-white/[0.1] text-[var(--tg-text)] shadow-xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-white/[0.04]'"
        >
          <FileText class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'tasks' ? 'text-blue-400' : ''" />
          <span>{{ t('logs.taskLogs') }}</span>
        </button>
        <button
          @click="activeTab = 'ledger'"
          class="px-3 h-7 rounded-md text-xs font-medium inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors"
          :class="activeTab === 'ledger' ? 'bg-white/[0.1] text-[var(--tg-text)] shadow-xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-white/[0.04]'"
        >
          <Coins class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'ledger' ? 'text-amber-400' : ''" />
          <span>{{ locale === 'zh' ? '积分与收益账本' : 'Points Ledger' }}</span>
        </button>
        <button
          @click="activeTab = 'login'"
          class="px-3 h-7 rounded-md text-xs font-medium inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors"
          :class="activeTab === 'login' ? 'bg-white/[0.1] text-[var(--tg-text)] shadow-xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-white/[0.04]'"
        >
          <ShieldCheck class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'login' ? 'text-emerald-400' : ''" />
          <span>{{ t('logs.auditLogs') }}</span>
        </button>
      </div>
      <div class="flex flex-wrap items-center gap-1.5">
        <button
          v-if="activeTab === 'tasks'"
          type="button"
          @click="filterStatus = filterStatus === 'error' ? '' : 'error'"
          class="inline-flex items-center gap-1 px-2.5 h-8 rounded-md text-xs border whitespace-nowrap shrink-0 transition-colors"
          :class="
            filterStatus === 'error'
              ? 'border-rose-500/45 bg-rose-500/20 text-rose-300 font-medium'
              : failedTaskLogsCount > 0
                ? 'border-rose-500/30 bg-rose-500/10 text-rose-300 hover:bg-rose-500/15'
                : 'tg-btn-secondary !text-[var(--tg-muted)] hover:!text-[var(--tg-text)]'
          "
        >
          <AlertTriangle class="w-3.5 h-3.5 shrink-0" />
          <span>{{ locale === 'zh' ? '仅看失败' : 'Failed Only' }}<template v-if="failedTaskLogsCount > 0"> ({{ failedTaskLogsCount }})</template></span>
        </button>
        <button
          v-if="activeTab === 'tasks'"
          type="button"
          @click="handleExportTaskLogsCsv"
          :disabled="exportingCsv || logs.length === 0"
          class="inline-flex items-center gap-1 px-3 h-8 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-45 disabled:cursor-not-allowed"
        >
          <Download class="w-3.5 h-3.5 shrink-0" />
          <span>{{ locale === 'zh' ? '导出 CSV' : 'Export CSV' }}</span>
        </button>
        <button
          v-if="activeTab === 'ledger'"
          type="button"
          @click="handleExportLedgerCsv"
          :disabled="exportingCsv || ledgerItems.length === 0"
          class="inline-flex items-center gap-1 px-3 h-8 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-45 disabled:cursor-not-allowed"
        >
          <Download class="w-3.5 h-3.5 shrink-0" />
          <span>{{ locale === 'zh' ? '导出 CSV' : 'Export CSV' }}</span>
        </button>
        <button
          type="button"
          @click="loadLogs"
          class="inline-flex items-center gap-1 px-3 h-8 rounded-md text-xs tg-btn-secondary"
        >
          <RefreshCw class="w-3.5 h-3.5 shrink-0" :class="{ 'animate-spin': pageLoading }" />
          <span>{{ locale === 'zh' ? '刷新' : 'Refresh' }}</span>
        </button>
        <button
          v-if="activeTab !== 'ledger'"
          type="button"
          @click="handleClearLogs"
          :disabled="activeTab === 'tasks' ? logs.length === 0 : loginLogs.length === 0"
          class="inline-flex items-center gap-1 px-3 h-8 rounded-md text-xs tg-btn-secondary !text-[var(--tg-muted)] hover:!border-rose-500/40 hover:!text-rose-400 disabled:opacity-40 disabled:cursor-not-allowed"
        >
          <Trash2 class="w-3.5 h-3.5 shrink-0" />
          <span>{{ locale === 'zh' ? '清空日志' : 'Clear' }}</span>
        </button>
      </div>
    </div>

    <!-- Filters -->
    <div v-if="activeTab === 'tasks'" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 mb-4">
      <input
        v-model="filterTask"
        type="text"
        :placeholder="t('logs.taskName')"
        class="rounded-md bg-[var(--tg-surface)] text-xs text-[var(--tg-text)] px-3 py-2 outline-none border border-[var(--tg-border)] focus:border-blue-500 transition-colors w-full placeholder:text-[var(--tg-muted)]"
      >
      <CustomSelect v-model="filterAccount" :options="accountOptions" />
      <CustomSelect v-model="filterStatus" :options="statusOptions" />
      <DatePicker v-model="filterDate" />
    </div>

    <!-- Ledger Filter Strip -->
    <div v-if="activeTab === 'ledger'" class="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4">
      <div class="p-3 rounded-lg tg-panel">
        <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '追踪账本项' : 'Tracked Items' }}</div>
        <div class="text-lg font-semibold font-mono text-[var(--tg-text)] mt-0.5">{{ ledgerSummary.count }}</div>
      </div>
      <div class="p-3 rounded-lg tg-panel">
        <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '累计成功打卡' : 'Success Runs' }}</div>
        <div class="text-lg font-semibold font-mono text-emerald-400 mt-0.5">{{ ledgerSummary.totalSuccess }}</div>
      </div>
      <div class="p-3 rounded-lg tg-panel">
        <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '最高连签天数' : 'Best Streak' }}</div>
        <div class="text-lg font-semibold font-mono text-amber-400 mt-0.5 flex items-center gap-1">
          <Flame class="w-4 h-4" />
          <span>{{ ledgerSummary.maxStreak }} {{ locale === 'zh' ? '天' : 'd' }}</span>
        </div>
      </div>
      <div class="flex items-center">
        <CustomSelect v-model="filterAccount" :options="accountOptions" />
      </div>
    </div>

    <!-- Logs List -->
    <div class="rounded-lg tg-panel p-3 sm:p-5 flex-1 min-h-[500px] overflow-y-auto">
      <!-- Page Loading -->
      <div v-if="pageLoading" class="flex items-center justify-center py-20">
        <svg class="animate-spin w-6 h-6 text-blue-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
      </div>
      <div v-else-if="activeTab === 'tasks'" class="font-mono text-xs space-y-0">
        <!-- Empty state -->
        <div v-if="logs.length === 0" class="flex flex-col items-center justify-center py-16 text-center font-sans">
          <div class="w-11 h-11 rounded-lg bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-center mb-3 text-[var(--tg-muted)]">
            <FileText class="w-5 h-5" />
          </div>
          <p class="text-sm text-[var(--tg-text)] font-medium">{{ t('logs.empty') }}</p>
          <p class="text-xs text-[var(--tg-muted)] mt-1">{{ t('logs.emptyHint') }}</p>
        </div>
        <div class="overflow-x-auto">
          <div v-for="log in logs" :key="log.id" 
            @click="openLogDetail(log)"
            class="group flex items-center gap-4 rounded-lg hover:bg-[var(--tg-subtle)] px-2.5 py-1.5 transition-colors cursor-pointer whitespace-nowrap min-w-max">
            <span class="text-[var(--tg-muted)] shrink-0 w-[140px]">{{ log.time }}</span>
            <span class="text-[var(--tg-text)]/80 shrink-0 w-24 truncate">{{ log.account }}</span>
            <span class="text-[var(--tg-muted)] shrink-0 w-28 truncate">{{ log.task }}</span>
            <div class="shrink-0 w-4 flex items-center justify-center">
              <div v-if="log.status === 'success'" class="w-1.5 h-1.5 rounded-full bg-emerald-500"></div>
              <div v-else-if="log.status === 'error'" class="w-1.5 h-1.5 rounded-full bg-rose-500"></div>
            </div>
            <span 
              class="truncate max-w-[360px] flex-1"
              :class="{
                'text-[var(--tg-text)]': log.status === 'success',
                'text-rose-400/90': log.status === 'error',
              }"
            >
              {{ log.text }}
            </span>
            <button
              type="button"
              @click="handleDeleteTaskLog(log, $event)"
              class="sm:opacity-0 sm:group-hover:opacity-100 p-1 text-[var(--tg-muted)] hover:text-rose-500 transition-opacity shrink-0"
              :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
        <div v-if="hasMoreTaskLogs" class="pt-3 flex justify-center font-sans">
          <button
            type="button"
            :disabled="loadingMoreTasks"
            @click="loadTaskLogs(true)"
            class="px-3.5 py-1.5 rounded-md text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-blue-500 disabled:opacity-50 transition-colors"
          >
            {{ loadingMoreTasks ? (locale === 'zh' ? '加载中...' : 'Loading...') : (locale === 'zh' ? '加载更多' : 'Load More') }}
          </button>
        </div>
      </div>
      
      <div v-else-if="activeTab === 'ledger'" class="space-y-2.5">
        <div v-if="ledgerItems.length === 0" class="flex flex-col items-center justify-center py-16 text-center space-y-2">
          <div class="w-11 h-11 rounded-lg bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-center text-[var(--tg-muted)]">
            <TrendingUp class="w-5 h-5" />
          </div>
          <p class="text-sm font-medium text-[var(--tg-text)]">
            {{ locale === 'zh' ? '暂无账本记录' : 'No ledger entries yet' }}
          </p>
        </div>

        <div v-else class="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div
            v-for="item in ledgerItems"
            :key="`${item.account_name}_${item.workflow_id}`"
            class="p-4 rounded-lg bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] flex flex-col justify-between gap-3"
          >
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ item.workflow_name }}</span>
                  <span class="px-2 py-0.5 rounded-full text-[10px] font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] shrink-0">
                    {{ item.account_name }}
                  </span>
                </div>
                <div class="text-[11px] font-mono text-[var(--tg-muted)] mt-1">
                  {{ locale === 'zh' ? '成功' : 'OK' }} {{ item.success_runs }}/{{ item.total_runs }} · {{ formatTime(item.last_updated) }}
                </div>
              </div>
              <span
                v-if="item.streak_days > 0"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-mono bg-amber-500/12 text-amber-300 shrink-0"
              >
                <Flame class="w-3 h-3" />
                {{ item.streak_days }}{{ locale === 'zh' ? '天' : 'd' }}
              </span>
            </div>

            <div class="flex items-end justify-between gap-3 pt-1 border-t border-[var(--tg-border)]/70">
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
              <div v-if="item.recent_points?.length" class="flex items-end gap-1 h-7 shrink-0">
                <div
                  v-for="(pt, pIdx) in item.recent_points"
                  :key="pIdx"
                  :title="`${pt.date}: ${pt.raw}`"
                  class="w-2 rounded-t bg-blue-500/80"
                  :style="{
                    height: `${Math.max(20, Math.round(((pt.num ?? 1) / Math.max(...item.recent_points.map(p => Math.abs(p.num ?? 1)), 1)) * 100))}%`
                  }"
                ></div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div v-else class="font-mono text-xs space-y-1.5">
        <div v-if="loginLogs.length === 0" class="flex flex-col items-center justify-center py-16 text-center font-sans">
          <div class="w-11 h-11 rounded-lg bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-center mb-3 text-[var(--tg-muted)]">
            <ShieldCheck class="w-5 h-5" />
          </div>
          <p class="text-sm text-[var(--tg-text)] font-medium">{{ locale === 'zh' ? '暂无登录审计记录' : 'No login audit logs yet' }}</p>
        </div>
        <div v-else class="overflow-x-auto">
          <div v-for="log in loginLogs" :key="log.id" class="group flex items-start gap-4 rounded-lg hover:bg-[var(--tg-subtle)] px-2.5 py-1.5 transition-colors whitespace-nowrap min-w-max">
            <span class="text-[var(--tg-muted)] shrink-0">{{ log.time }}</span>
            <span class="text-[var(--tg-text)]/80 shrink-0 w-24 truncate">{{ log.username }}</span>
            <span class="text-[var(--tg-muted)] shrink-0 w-32 truncate">{{ log.ip }}</span>
            
            <div class="shrink-0 w-4 flex items-center justify-center mt-0.5">
              <div v-if="log.status === 'success'" class="w-1.5 h-1.5 rounded-full bg-emerald-500"></div>
              <div v-else class="w-1.5 h-1.5 rounded-full bg-rose-500"></div>
            </div>

            <span 
              class="truncate max-w-[360px] flex-1"
              :class="{
                'text-[var(--tg-text)]': log.status === 'success',
                'text-rose-400/90': log.status === 'error'
              }"
            >
              {{ log.text }}
            </span>
            <button
              type="button"
              @click="handleDeleteLoginLog(log.id)"
              class="sm:opacity-0 sm:group-hover:opacity-100 p-1 text-[var(--tg-muted)] hover:text-rose-500 transition-opacity shrink-0"
              :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
        <div v-if="hasMoreLoginLogs" class="pt-3 flex justify-center font-sans">
          <button
            type="button"
            :disabled="loadingMoreLogins"
            @click="loadLoginLogs(true)"
            class="px-3.5 py-1.5 rounded-md text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-blue-500 disabled:opacity-50 transition-colors"
          >
            {{ loadingMoreLogins ? (locale === 'zh' ? '加载中...' : 'Loading...') : (locale === 'zh' ? '加载更多' : 'Load More') }}
          </button>
        </div>
      </div>
    </div>

    <!-- Log Detail Modal -->
    <Modal :isOpen="!!selectedLog" @close="selectedLog = null; logDetail = null" :title="t('logs.detailTitle')">
      <div v-if="selectedLog" class="space-y-3 text-sm">
        <div class="flex items-center justify-between gap-3">
          <div class="flex items-center gap-3">
            <div class="w-2 h-2 rounded-full" :class="selectedLog.status === 'success' ? 'bg-emerald-500' : 'bg-rose-500'"></div>
            <span class="font-medium text-[var(--tg-text)]">{{ selectedLog.status === 'success' ? t('logs.execSuccess') : t('logs.execFailed') }}</span>
          </div>
          <div class="flex items-center gap-1.5">
            <button
              type="button"
              @click="copyDiagnosticSummary"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-blue-500 transition-colors"
              :title="locale === 'zh' ? '自动脱敏后复制排错摘要' : 'Copy redacted diagnostic summary'"
            >
              <Copy class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '复制脱敏摘要' : 'Copy Summary' }}</span>
            </button>
            <button
              v-if="selectedLog.status === 'error'"
              type="button"
              @click="goToTaskPage"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-blue-500"
            >
              <span>{{ locale === 'zh' ? '去任务页排查' : 'Open Tasks' }}</span>
              <ArrowUpRight class="w-3 h-3" />
            </button>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-3 text-xs">
          <div><span class="text-[var(--tg-muted)]">{{ t('logs.time') }} </span><span class="text-[var(--tg-text)]">{{ selectedLog.time }}</span></div>
          <div><span class="text-[var(--tg-muted)]">{{ t('logs.account') }} </span><span class="text-[var(--tg-text)]">{{ selectedLog.account }}</span></div>
          <div class="col-span-2"><span class="text-[var(--tg-muted)]">{{ t('logs.task') }} </span><span class="text-[var(--tg-text)]">{{ selectedLog.task }}</span></div>
        </div>

        <!-- Detailed log content -->
        <div class="pt-2 border-t border-[var(--tg-border)]">
          <!-- Loading state -->
          <div v-if="detailLoading" class="flex items-center gap-2 text-xs text-[var(--tg-muted)] py-4 justify-center">
            <svg class="animate-spin w-4 h-4" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
            {{ t('common.loading') }}
          </div>

          <!-- Last target message -->
          <div v-if="logDetail?.last_target_message" class="mb-3">
            <div class="text-xs text-[var(--tg-muted)] mb-1 font-semibold">{{ t('taskLogs.lastResponse') }}</div>
            <div class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-xs whitespace-pre-wrap break-all max-h-40 overflow-y-auto text-[var(--tg-text)]">{{ logDetail.last_target_message }}</div>
          </div>

          <!-- Flow logs (detailed execution log) -->
          <div v-if="logDetail?.flow_logs && logDetail.flow_logs.length > 0" class="mb-3">
            <div class="text-xs text-[var(--tg-muted)] mb-1 font-semibold">{{ t('taskLogs.logDetail') }}</div>
            <div class="p-3 rounded-md bg-[#0e1621] text-slate-200 border border-[#243447] text-xs font-mono whitespace-pre-wrap break-all max-h-60 overflow-y-auto">
              <div v-for="(line, i) in logDetail.flow_logs" :key="i">{{ line }}</div>
              <div v-if="logDetail.flow_truncated" class="text-slate-400 italic mt-1">{{ t('taskLogs.truncated') }}</div>
            </div>
          </div>

          <!-- Summary / fallback message -->
          <div v-else-if="!detailLoading">
            <div class="text-xs text-[var(--tg-muted)] mb-1">{{ t('logs.execInfo') }}</div>
            <div class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-xs font-mono whitespace-pre-wrap break-all max-h-60 overflow-y-auto text-[var(--tg-text)]">{{ logDetail?.message || selectedLog.text || t('logs.noDetail') }}</div>
          </div>
        </div>
      </div>
    </Modal>
  </div>
</template>
