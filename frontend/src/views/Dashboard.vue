<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { AlertTriangle, CalendarClock, Cpu, Radio, RefreshCw, Trash2 } from 'lucide-vue-next'
import {
  listAccounts,
  listSignTasks,
  listWorkflows,
  getTaskHistoryLogs,
  getRecentAccountLogs,
  getRuntimeStatus,
  releaseRuntimeResources,
  type RuntimeStatus,
  type WorkflowItem,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import Modal from '../components/Modal.vue'

const router = useRouter()
const { t, locale } = useI18n()
const toast = useToast()

let refreshTimer: ReturnType<typeof setInterval> | null = null
const selectedLog = ref<any>(null)
const releasingMemory = ref(false)

const stats = ref([
  { key: 'dashboard.activeAccounts', value: '...' },
  { key: 'dashboard.totalTasks', value: '...' },
  { key: 'dashboard.recentSuccess', value: '...' },
  { key: 'dashboard.recentFailure', value: '...' },
])

const logs = ref<any[]>([])
const expiredAccounts = ref<string[]>([])
const upcomingWorkflows = ref<WorkflowItem[]>([])
const runtimeStatus = ref<RuntimeStatus | null>(null)
const pageLoading = ref(true)

const formatTime = (isoString: string) => {
  if (!isoString) return ''
  const d = new Date(isoString)
  return Number.isNaN(d.getTime()) ? isoString : d.toLocaleTimeString('en-US', { hour12: false })
}

const getTodayLocalDate = () => {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

onMounted(async () => {
  await loadDashboardData()
  pageLoading.value = false
  refreshTimer = setInterval(loadDashboardData, 30000)
})

onUnmounted(() => {
  if (refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
})

const loadDashboardData = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return

  const todayLocal = getTodayLocalDate()

  const [accRes, tasksRes, workflowsRes, todayLogsRes, recentLogsRes, rtRes] = await Promise.all([
    listAccounts(token).catch(() => ({ accounts: [], total: 0 })),
    listSignTasks(token).catch(() => []),
    listWorkflows(token).catch(() => []),
    getTaskHistoryLogs(token, { date: todayLocal, limit: 500 }).catch(() => []),
    getRecentAccountLogs(token, 20).catch(() => []),
    getRuntimeStatus(token).catch(() => null),
  ])

  const accList = accRes.accounts || []
  const activeAccs = accList.filter((a: any) => a.status === 'connected' || a.status === 'checking').length
  expiredAccounts.value = accList
    .filter((a: any) => a.needs_relogin || a.status === 'invalid')
    .map((a: any) => a.name)

  let todaySuccess = 0
  let todayFail = 0
  if (Array.isArray(todayLogsRes)) {
    for (const l of todayLogsRes) {
      if (l.success) todaySuccess++
      else todayFail++
    }
  }

  const wfList = Array.isArray(workflowsRes) ? workflowsRes : []
  upcomingWorkflows.value = wfList
    .filter((w) => w.enabled !== false && Boolean(w.next_run_at))
    .sort((a, b) => String(a.next_run_at || '').localeCompare(String(b.next_run_at || '')))
    .slice(0, 5)

  const totalTaskCount = (Array.isArray(tasksRes) ? tasksRes.length : 0) + wfList.length
  stats.value = [
    { key: 'dashboard.activeAccounts', value: `${activeAccs}/${accRes.total || 0}` },
    { key: 'dashboard.totalTasks', value: `${totalTaskCount}` },
    { key: 'dashboard.recentSuccess', value: `${todaySuccess}` },
    { key: 'dashboard.recentFailure', value: `${todayFail}` },
  ]

  runtimeStatus.value = rtRes

  if (Array.isArray(recentLogsRes)) {
    logs.value = recentLogsRes.map((l: any) => ({
      time: formatTime(l.created_at),
      account: l.account_name,
      task: l.task_name,
      status: l.success ? 'success' : 'error',
      text: l.bot_message || l.message,
      rawMessage: l.message,
    }))
  }
}

const handleReleaseMemory = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || releasingMemory.value) return
  releasingMemory.value = true
  try {
    const res = await releaseRuntimeResources(token)
    runtimeStatus.value = res.status
    toast.success(
      locale.value === 'zh'
        ? `已释放空闲会话与内存（${res.before_rss_mb}MB → ${res.after_rss_mb}MB）`
        : `Released idle resources (${res.before_rss_mb}MB → ${res.after_rss_mb}MB)`
    )
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '释放失败' : 'Release failed'))
  } finally {
    releasingMemory.value = false
  }
}

const hasWidgets = computed(() => upcomingWorkflows.value.length > 0 || Boolean(runtimeStatus.value))
</script>

<template>
  <div class="space-y-6">
    <!-- Page Loading -->
    <div v-if="pageLoading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-gray-400" viewBox="0 0 24 24" fill="none">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" />
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
      </svg>
    </div>

    <template v-else>
      <!-- Expired Account Alert -->
      <div
        v-if="expiredAccounts.length > 0"
        class="p-3.5 bg-white dark:bg-gray-900 border border-rose-200 dark:border-rose-800/60 flex flex-wrap items-center justify-between gap-3"
      >
        <div class="flex items-center gap-2 text-xs text-rose-600 dark:text-rose-400">
          <AlertTriangle class="w-4 h-4 shrink-0" />
          <span>
            {{
              locale === 'zh'
                ? `检测到 ${expiredAccounts.length} 个账号登录态已失效：${expiredAccounts.join('、')}`
                : `${expiredAccounts.length} expired account(s): ${expiredAccounts.join(', ')}`
            }}
          </span>
        </div>
        <button
          type="button"
          @click="router.push('/accounts')"
          class="px-2.5 py-1 text-xs font-medium border border-gray-300 dark:border-gray-700 text-gray-900 dark:text-gray-100 hover:border-gray-500"
        >
          {{ locale === 'zh' ? '前往重新登录' : 'Fix in Accounts' }}
        </button>
      </div>

      <!-- Core Stats -->
      <div class="grid grid-cols-2 md:grid-cols-4 gap-4">
        <div
          v-for="stat in stats"
          :key="stat.key"
          class="p-5 bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 flex flex-col justify-between"
        >
          <span class="text-xs text-gray-500 font-medium tracking-wide">{{ t(stat.key) }}</span>
          <span class="text-2xl font-mono text-gray-900 dark:text-gray-100 mt-2">{{ stat.value }}</span>
        </div>
      </div>

      <!-- VPS Lightweight Runtime Bar + Upcoming Schedule -->
      <div v-if="hasWidgets" class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <!-- VPS Runtime Resource Strip -->
        <div
          v-if="runtimeStatus"
          class="p-4 bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 flex flex-col justify-between gap-3"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5 text-xs font-medium text-gray-600 dark:text-gray-300">
              <Cpu class="w-3.5 h-3.5 text-gray-500" />
              <span>{{ locale === 'zh' ? 'VPS 轻量运行状态' : 'VPS Runtime Status' }}</span>
            </div>
            <button
              type="button"
              @click="handleReleaseMemory"
              :disabled="releasingMemory"
              class="inline-flex items-center gap-1 px-2 py-1 text-[11px] border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:border-gray-500 disabled:opacity-50"
            >
              <Trash2 class="w-3 h-3" />
              <span>{{ releasingMemory ? (locale === 'zh' ? '释放中...' : 'Releasing...') : (locale === 'zh' ? '释放空闲内存' : 'Release RAM') }}</span>
            </button>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono">
            <div class="p-2.5 bg-gray-50 dark:bg-gray-950 border border-gray-200/70 dark:border-gray-800">
              <div class="text-[10px] text-gray-400 font-sans">{{ locale === 'zh' ? '进程内存' : 'RSS RAM' }}</div>
              <div class="text-sm font-medium text-gray-900 dark:text-gray-100 mt-0.5">{{ runtimeStatus.rss_mb }} MB</div>
            </div>
            <div class="p-2.5 bg-gray-50 dark:bg-gray-950 border border-gray-200/70 dark:border-gray-800">
              <div class="text-[10px] text-gray-400 font-sans">{{ locale === 'zh' ? '实时监控' : 'Monitors' }}</div>
              <div class="text-sm font-medium text-gray-900 dark:text-gray-100 mt-0.5 flex items-center gap-1">
                <Radio class="w-3.5 h-3.5 text-gray-400" />
                <span>{{ runtimeStatus.active_monitor_workflows }}</span>
              </div>
            </div>
            <div class="p-2.5 bg-gray-50 dark:bg-gray-950 border border-gray-200/70 dark:border-gray-800">
              <div class="text-[10px] text-gray-400 font-sans">{{ locale === 'zh' ? '定时排程' : 'Jobs' }}</div>
              <div class="text-sm font-medium text-gray-900 dark:text-gray-100 mt-0.5">{{ runtimeStatus.scheduled_jobs }}</div>
            </div>
            <div class="p-2.5 bg-gray-50 dark:bg-gray-950 border border-gray-200/70 dark:border-gray-800">
              <div class="text-[10px] text-gray-400 font-sans">WebChat</div>
              <div class="text-sm font-medium text-gray-900 dark:text-gray-100 mt-0.5 truncate">
                {{ runtimeStatus.web_chat_connected ? runtimeStatus.web_chat_active_account : (locale === 'zh' ? '已休眠' : 'Idle') }}
              </div>
            </div>
          </div>
        </div>

        <!-- Upcoming Scheduled Tasks -->
        <div class="p-4 bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 space-y-2.5">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5 text-xs font-medium text-gray-600 dark:text-gray-300">
              <CalendarClock class="w-3.5 h-3.5 text-gray-500" />
              <span>{{ locale === 'zh' ? '即将执行的定时任务' : 'Upcoming Scheduled Runs' }}</span>
            </div>
            <button
              type="button"
              @click="router.push('/tasks')"
              class="text-[11px] text-gray-500 hover:text-gray-900 dark:hover:text-gray-100 underline"
            >
              {{ locale === 'zh' ? '全部任务' : 'All Tasks' }}
            </button>
          </div>
          <div v-if="upcomingWorkflows.length === 0" class="text-xs text-gray-400 py-3">
            {{ locale === 'zh' ? '暂无已启用的定时排程' : 'No enabled scheduled tasks' }}
          </div>
          <div v-else class="space-y-1.5">
            <div
              v-for="wf in upcomingWorkflows"
              :key="wf.id"
              @click="router.push('/tasks')"
              class="flex items-center justify-between gap-2 px-2.5 py-1.5 text-xs bg-gray-50 dark:bg-gray-950 border border-gray-200/70 dark:border-gray-800 hover:border-gray-400 cursor-pointer transition-colors"
            >
              <span class="text-gray-800 dark:text-gray-200 truncate">{{ wf.name }}</span>
              <span class="font-mono text-[11px] text-gray-500 shrink-0">{{ wf.next_run_at }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- Terminal Logs -->
      <div class="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 p-5 min-h-[360px]">
        <div class="flex items-center justify-between gap-2 mb-4">
          <div class="text-xs text-gray-500 font-medium tracking-wide">{{ t('dashboard.recentLogs') }}</div>
          <button
            type="button"
            @click="loadDashboardData"
            class="inline-flex items-center gap-1 text-[11px] text-gray-500 hover:text-gray-900 dark:hover:text-gray-100"
          >
            <RefreshCw class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '刷新' : 'Refresh' }}</span>
          </button>
        </div>
        <div v-if="logs.length === 0" class="py-12 text-center text-xs text-gray-400">
          {{ t('logs.empty') }}
        </div>
        <div v-else class="font-mono text-xs overflow-x-auto">
          <div
            v-for="(log, idx) in logs"
            :key="idx"
            @click="selectedLog = log"
            class="flex items-center gap-4 hover:bg-gray-50 dark:hover:bg-gray-800/30 px-2 py-1.5 transition-colors cursor-pointer whitespace-nowrap min-w-max"
          >
            <span class="text-gray-500 dark:text-gray-600 shrink-0">{{ log.time }}</span>
            <span class="text-gray-700 dark:text-gray-400 shrink-0 w-24 truncate">{{ log.account }}</span>
            <span class="text-gray-600 dark:text-gray-500 shrink-0 w-28 truncate">{{ log.task }}</span>
            <div class="shrink-0 w-4 flex items-center justify-center">
              <div v-if="log.status === 'success'" class="w-1.5 h-1.5 rounded-full bg-emerald-500"></div>
              <div v-else-if="log.status === 'error'" class="w-1.5 h-1.5 rounded-full bg-rose-500"></div>
            </div>
            <span
              class="truncate max-w-[360px]"
              :class="{
                'text-gray-800 dark:text-gray-300': log.status === 'success',
                'text-rose-600 dark:text-rose-400/90': log.status === 'error',
              }"
            >
              {{ log.text }}
            </span>
          </div>
        </div>
      </div>

      <!-- Log Detail Modal -->
      <Modal :isOpen="!!selectedLog" @close="selectedLog = null" :title="t('logs.detailTitle')">
        <div v-if="selectedLog" class="space-y-3 text-sm">
          <div class="flex items-center gap-3">
            <div class="w-2 h-2 rounded-full" :class="selectedLog.status === 'success' ? 'bg-emerald-500' : 'bg-rose-500'"></div>
            <span class="font-medium text-gray-900 dark:text-gray-100">{{ selectedLog.status === 'success' ? t('logs.execSuccess') : t('logs.execFailed') }}</span>
          </div>
          <div class="grid grid-cols-2 gap-3 text-xs">
            <div><span class="text-gray-500">{{ t('logs.time') }}</span><span class="text-gray-900 dark:text-gray-200">{{ selectedLog.time }}</span></div>
            <div><span class="text-gray-500">{{ t('logs.account') }}</span><span class="text-gray-900 dark:text-gray-200">{{ selectedLog.account }}</span></div>
            <div class="col-span-2"><span class="text-gray-500">{{ t('logs.task') }}</span><span class="text-gray-900 dark:text-gray-200">{{ selectedLog.task }}</span></div>
          </div>
          <div class="pt-2 border-t border-gray-200 dark:border-gray-800/60">
            <div class="text-xs text-gray-500 mb-1">{{ t('logs.execInfo') }}</div>
            <div class="p-2 bg-gray-50 dark:bg-gray-950 border border-gray-200 dark:border-gray-800/60 text-xs font-mono whitespace-pre-wrap break-all max-h-60 overflow-y-auto text-gray-800 dark:text-gray-300">{{ selectedLog.text || selectedLog.rawMessage || t('logs.noDetail') }}</div>
          </div>
        </div>
      </Modal>
    </template>
  </div>
</template>
