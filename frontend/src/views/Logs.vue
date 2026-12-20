<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, onMounted, onUnmounted, watch, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Trash2, ArrowUpRight, Download, Flame, Coins, FileText, ShieldCheck, Copy, AlertTriangle } from 'lucide-vue-next'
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

const loadLogs = async (silent = false) => {
  if (!silent) pageLoading.value = true
  try {
    if (activeTab.value === 'tasks') {
      await loadTaskLogs()
    } else if (activeTab.value === 'ledger') {
      await loadLedger()
    } else {
      await loadLoginLogs()
    }
  } finally {
    if (!silent) pageLoading.value = false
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

let autoRefreshTimer: ReturnType<typeof setInterval> | null = null

const handleVisibilityRefresh = () => {
  if (document.visibilityState === 'visible') {
    loadLogs(true)
  }
}

onMounted(() => {
  applyRouteQuery()
  initialized = true
  loadAccounts()
  loadLogs()
  document.addEventListener('visibilitychange', handleVisibilityRefresh)
  autoRefreshTimer = setInterval(() => {
    if (document.visibilityState === 'visible' && !selectedLog.value) {
      loadLogs(true)
    }
  }, 15_000)
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', handleVisibilityRefresh)
  if (autoRefreshTimer) {
    clearInterval(autoRefreshTimer)
    autoRefreshTimer = null
  }
})
</script>

<template>
  <div class="w-full space-y-3.5">
    <!-- Single Integrated Panel: Top Tabs + Actions inside the Logs component -->
    <div class="rounded-md tg-panel overflow-hidden">
      <div class="px-3.5 py-2 border-b border-[var(--tg-border)] bg-white/[0.015] flex flex-col md:flex-row md:items-center justify-between gap-2.5">
        <div class="flex items-center gap-1 overflow-x-auto no-scrollbar">
          <button
            type="button"
            @click="activeTab = 'tasks'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'tasks' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <FileText class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'tasks' ? 'text-emerald-400' : ''" />
            <span>{{ t('logs.taskLogs') }}</span>
            <span v-if="logs.length > 0" class="font-mono text-[11px] opacity-65">{{ logs.length }}</span>
            <span v-if="activeTab === 'tasks'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-emerald-400"></span>
          </button>
          <button
            type="button"
            @click="activeTab = 'ledger'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'ledger' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <Coins class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'ledger' ? 'text-amber-400' : ''" />
            <span>{{ locale === 'zh' ? '积分账本' : 'Ledger' }}</span>
            <span v-if="ledgerItems.length > 0" class="font-mono text-[11px] opacity-65">{{ ledgerItems.length }}</span>
            <span v-if="activeTab === 'ledger'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-emerald-400"></span>
          </button>
          <button
            type="button"
            @click="activeTab = 'login'"
            class="relative h-8 px-2.5 text-xs inline-flex items-center gap-1.5 whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="activeTab === 'login' ? 'text-[var(--tg-text)] font-medium' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
          >
            <ShieldCheck class="w-3.5 h-3.5 shrink-0" :class="activeTab === 'login' ? 'text-emerald-400' : ''" />
            <span>{{ t('logs.auditLogs') }}</span>
            <span v-if="loginLogs.length > 0" class="font-mono text-[11px] opacity-65">{{ loginLogs.length }}</span>
            <span v-if="activeTab === 'login'" class="absolute bottom-0 inset-x-1.5 h-[2px] bg-emerald-400"></span>
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-1.5 shrink-0">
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
            <span>{{ locale === 'zh' ? '仅看失败' : 'Failed' }}<template v-if="failedTaskLogsCount > 0"> ({{ failedTaskLogsCount }})</template></span>
          </button>
          <button
            v-if="activeTab === 'tasks'"
            type="button"
            @click="handleExportTaskLogsCsv"
            :disabled="exportingCsv || logs.length === 0"
            class="inline-flex items-center gap-1 px-3 h-8 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-45 disabled:cursor-not-allowed"
          >
            <Download class="w-3.5 h-3.5 shrink-0" />
            <span>{{ locale === 'zh' ? '导出 CSV' : 'Export' }}</span>
          </button>
          <button
            v-if="activeTab === 'ledger'"
            type="button"
            @click="handleExportLedgerCsv"
            :disabled="exportingCsv || ledgerItems.length === 0"
            class="inline-flex items-center gap-1 px-3 h-8 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-45 disabled:cursor-not-allowed"
          >
            <Download class="w-3.5 h-3.5 shrink-0" />
            <span>{{ locale === 'zh' ? '导出 CSV' : 'Export' }}</span>
          </button>
          <button
            v-if="activeTab !== 'ledger'"
            type="button"
            @click="handleClearLogs"
            :disabled="activeTab === 'tasks' ? logs.length === 0 : loginLogs.length === 0"
            class="inline-flex items-center gap-1 px-2.5 h-8 rounded-md text-xs tg-btn-secondary !text-[var(--tg-muted)] hover:!border-rose-500/40 hover:!text-rose-400 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Trash2 class="w-3.5 h-3.5 shrink-0" />
            <span class="hidden sm:inline">{{ locale === 'zh' ? '清空' : 'Clear' }}</span>
          </button>
        </div>
      </div>

      <!-- Integrated Filter Row for Task Logs -->
      <div v-if="activeTab === 'tasks'" class="px-3.5 py-2.5 border-b border-[var(--tg-border)] grid grid-cols-2 lg:grid-cols-4 gap-2">
        <input
          v-model="filterTask"
          type="text"
          :placeholder="t('logs.taskName')"
          class="col-span-2 lg:col-span-1 tg-input h-8.5 rounded-md px-3 text-xs w-full placeholder:text-[var(--tg-muted)]"
        >
        <CustomSelect v-model="filterAccount" size="sm" :options="accountOptions" />
        <CustomSelect v-model="filterStatus" size="sm" :options="statusOptions" />
        <div class="col-span-2 lg:col-span-1">
          <DatePicker v-model="filterDate" />
        </div>
      </div>

      <!-- Integrated Summary Row for Points Ledger -->
      <div v-if="activeTab === 'ledger'" class="px-3.5 py-3 border-b border-[var(--tg-border)] grid grid-cols-2 lg:grid-cols-4 gap-2.5 items-center">
        <div class="px-3 py-2 rounded-md bg-white/[0.025] border border-white/[0.06]">
          <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '追踪账本项' : 'Tracked' }}</div>
          <div class="text-base font-semibold font-mono text-[var(--tg-text)]">{{ ledgerSummary.count }}</div>
        </div>
        <div class="px-3 py-2 rounded-md bg-white/[0.025] border border-white/[0.06]">
          <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '累计成功打卡' : 'Success' }}</div>
          <div class="text-base font-semibold font-mono text-emerald-400">{{ ledgerSummary.totalSuccess }}</div>
        </div>
        <div class="px-3 py-2 rounded-md bg-white/[0.025] border border-white/[0.06]">
          <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '最高连签天数' : 'Best Streak' }}</div>
          <div class="text-base font-semibold font-mono text-amber-400 flex items-center gap-1">
            <Flame class="w-3.5 h-3.5" />
            <span>{{ ledgerSummary.maxStreak }} {{ locale === 'zh' ? '天' : 'd' }}</span>
          </div>
        </div>
        <div>
          <CustomSelect v-model="filterAccount" size="sm" :options="accountOptions" />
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
          <div class="hidden md:grid md:grid-cols-12 gap-3 px-4 py-2.5 border-b border-[var(--tg-border)] bg-white/[0.02] text-[11px] font-medium text-[var(--tg-muted)]">
            <div class="col-span-2">{{ locale === 'zh' ? '时间' : 'Time' }}</div>
            <div class="col-span-2">{{ locale === 'zh' ? '账号' : 'Account' }}</div>
            <div class="col-span-2">{{ locale === 'zh' ? '工作流' : 'Workflow' }}</div>
            <div class="col-span-5">{{ locale === 'zh' ? '执行结果' : 'Result' }}</div>
            <div class="col-span-1 text-right">{{ locale === 'zh' ? '操作' : 'Act' }}</div>
          </div>

          <div class="divide-y divide-white/[0.06]">
            <div
              v-for="log in logs"
              :key="log.id"
              @click="openLogDetail(log)"
              class="group px-3.5 sm:px-4 py-2.5 hover:bg-white/[0.025] transition-colors cursor-pointer"
            >
              <!-- Desktop Row (md+) -->
              <div class="hidden md:grid md:grid-cols-12 gap-3 items-center text-xs">
                <div class="col-span-2 font-mono text-[11px] text-[var(--tg-muted)] truncate">{{ log.time }}</div>
                <div class="col-span-2 font-mono text-[var(--tg-text)]/85 truncate">{{ log.account }}</div>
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
                    class="opacity-0 group-hover:opacity-100 p-1 rounded text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/10 transition-all"
                    :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <!-- Mobile Card Row (< md, zero horizontal scroll) -->
              <div class="md:hidden space-y-1.5">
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
                      class="p-1 rounded text-[var(--tg-muted)] hover:text-rose-400"
                      :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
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
                  <span class="px-1.5 py-0.5 rounded bg-white/[0.04] border border-white/[0.07] text-[10px] font-mono text-[var(--tg-muted)] shrink-0">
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
              class="h-8 px-4 rounded-md text-xs tg-btn-secondary disabled:opacity-50"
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
            v-for="item in ledgerItems"
            :key="`${item.account_name}_${item.workflow_id}`"
            class="p-4 rounded-md bg-white/[0.025] border border-[var(--tg-border)] flex flex-col justify-between gap-3"
          >
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ item.workflow_name }}</span>
                  <span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-white/[0.04] border border-white/[0.08] text-[var(--tg-muted)] shrink-0">
                    {{ item.account_name }}
                  </span>
                </div>
                <div class="text-[11px] font-mono text-[var(--tg-muted)] mt-1">
                  {{ locale === 'zh' ? '成功' : 'OK' }} {{ item.success_runs }}/{{ item.total_runs }} · {{ formatTime(item.last_updated) }}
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

            <div class="flex items-end justify-between gap-3 pt-2 border-t border-white/[0.06]">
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
                  class="w-2 rounded-t bg-emerald-500/75"
                  :style="{
                    height: `${Math.max(20, Math.round(((pt.num ?? 1) / Math.max(...item.recent_points.map(p => Math.abs(p.num ?? 1)), 1)) * 100))}%`
                  }"
                ></div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- TAB 3: LOGIN AUDIT LOGS (Desktop table + Mobile stacked cards) -->
      <div v-else>
        <div v-if="loginLogs.length === 0" class="px-6 py-16 text-center">
          <p class="text-sm text-[var(--tg-text)] font-medium">{{ locale === 'zh' ? '暂无登录审计记录' : 'No login audit logs yet' }}</p>
        </div>
        <template v-else>
          <div class="hidden md:grid md:grid-cols-12 gap-3 px-4 py-2.5 border-b border-[var(--tg-border)] bg-white/[0.02] text-[11px] font-medium text-[var(--tg-muted)]">
            <div class="col-span-3">{{ locale === 'zh' ? '时间' : 'Time' }}</div>
            <div class="col-span-2">{{ locale === 'zh' ? '用户' : 'User' }}</div>
            <div class="col-span-2">IP</div>
            <div class="col-span-4">{{ locale === 'zh' ? '结果' : 'Detail' }}</div>
            <div class="col-span-1 text-right">{{ locale === 'zh' ? '操作' : 'Act' }}</div>
          </div>
          <div class="divide-y divide-white/[0.06]">
            <div
              v-for="log in loginLogs"
              :key="log.id"
              class="group px-3.5 sm:px-4 py-2.5 hover:bg-white/[0.025] transition-colors"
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
                    class="opacity-0 group-hover:opacity-100 p-1 rounded text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/10 transition-all"
                    :title="locale === 'zh' ? '删除该条记录' : 'Delete'"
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
                      class="p-1 rounded text-[var(--tg-muted)] hover:text-rose-400"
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
              class="h-8 px-4 rounded-md text-xs tg-btn-secondary disabled:opacity-50"
            >
              {{ loadingMoreLogins ? (locale === 'zh' ? '加载中...' : 'Loading...') : (locale === 'zh' ? '加载更多' : 'Load More') }}
            </button>
          </div>
        </template>
      </div>
    </div>

    <!-- Log Detail Modal -->
    <Modal :isOpen="!!selectedLog" @close="selectedLog = null; logDetail = null" :title="t('logs.detailTitle')">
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
              class="inline-flex items-center gap-1 h-7 px-2.5 rounded-md text-xs tg-btn-secondary"
              :title="locale === 'zh' ? '自动脱敏后复制排错摘要' : 'Copy redacted diagnostic summary'"
            >
              <Copy class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '复制脱敏摘要' : 'Copy Summary' }}</span>
            </button>
            <button
              v-if="selectedLog.status === 'error'"
              type="button"
              @click="goToTaskPage"
              class="inline-flex items-center gap-1 h-7 px-2.5 rounded-md text-xs tg-btn-secondary"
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
            <div class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-xs whitespace-pre-wrap break-all max-h-40 overflow-y-auto text-[var(--tg-text)]">{{ logDetail.last_target_message }}</div>
          </div>

          <!-- Flow logs (detailed execution log) -->
          <div v-if="logDetail?.flow_logs && logDetail.flow_logs.length > 0" class="mb-3">
            <div class="text-xs text-[var(--tg-muted)] mb-1 font-semibold">{{ t('taskLogs.logDetail') }}</div>
            <div class="p-3 rounded-md bg-[#0a0c11] text-slate-200 border border-white/[0.08] text-xs font-mono whitespace-pre-wrap break-all max-h-60 overflow-y-auto">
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
