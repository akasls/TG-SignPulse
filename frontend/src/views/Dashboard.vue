<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { AlertTriangle, BarChart3, CalendarClock, Cpu, Layers, MessageSquare, Radio, RefreshCw, Sparkles, Stethoscope, Trash2, Users } from 'lucide-vue-next'
import {
  listAccounts,
  listSignTasks,
  listWorkflows,
  getTaskHistoryLogs,
  getRecentAccountLogs,
  getDailyTaskStats,
  getRuntimeStatus,
  releaseRuntimeResources,
  type DailyLogStatItem,
  type RuntimeStatus,
  type WorkflowItem,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { formatRelativeCountdown } from '../composables/useWorkflowMeta'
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
const dailyStats = ref<DailyLogStatItem[]>([])
const expiredAccounts = ref<string[]>([])
const failedWorkflows = ref<WorkflowItem[]>([])
const upcomingWorkflows = ref<WorkflowItem[]>([])
const runtimeStatus = ref<RuntimeStatus | null>(null)
const pageLoading = ref(true)

const trendSummary = computed(() => {
  let success = 0
  let failed = 0
  let maxDay = 0
  for (const item of dailyStats.value) {
    success += item.success
    failed += item.failed
    if (item.total > maxDay) maxDay = item.total
  }
  const total = success + failed
  const rate = total > 0 ? Math.round((success / total) * 100) : null
  return { success, failed, total, rate, maxDay: Math.max(maxDay, 1) }
})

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

  const [accRes, tasksRes, workflowsRes, todayLogsRes, recentLogsRes, rtRes, dailyRes] = await Promise.all([
    listAccounts(token).catch(() => ({ accounts: [], total: 0 })),
    listSignTasks(token).catch(() => []),
    listWorkflows(token).catch(() => []),
    getTaskHistoryLogs(token, { date: todayLocal, limit: 500 }).catch(() => []),
    getRecentAccountLogs(token, 20).catch(() => []),
    getRuntimeStatus(token).catch(() => null),
    getDailyTaskStats(token, 7).catch(() => []),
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
  failedWorkflows.value = wfList
    .filter((w) => {
      const lr = w.last_run
      if (!lr) return false
      if (lr.state === 'running' || lr.state === 'cancelled') return false
      return (lr.failed_count || 0) > 0 || lr.success === false
    })
    .slice(0, 4)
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
  dailyStats.value = Array.isArray(dailyRes) ? dailyRes : []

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

const formatUptime = (seconds?: number) => {
  const s = Math.max(0, Math.floor(seconds || 0))
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (d > 0) return locale.value === 'zh' ? `${d}天${h}小时` : `${d}d ${h}h`
  if (h > 0) return locale.value === 'zh' ? `${h}小时${m}分` : `${h}h ${m}m`
  return locale.value === 'zh' ? `${Math.max(1, m)}分钟` : `${Math.max(1, m)}m`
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
      <svg class="animate-spin w-6 h-6 text-[#0088cc] dark:text-[#5eb5f7]" viewBox="0 0 24 24" fill="none">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" />
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
      </svg>
    </div>

    <template v-else>
      <!-- Expired Account Alert -->
      <div
        v-if="expiredAccounts.length > 0"
        class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-rose-500/30 flex flex-wrap items-center justify-between gap-3"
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
          class="px-3 py-1.5 rounded-xl text-xs font-medium bg-rose-500/10 text-rose-600 dark:text-rose-400 hover:bg-rose-500/20 transition-colors"
        >
          {{ locale === 'zh' ? '前往重新登录' : 'Fix in Accounts' }}
        </button>
      </div>

      <!-- Failed Workflows Quick Triage Banner -->
      <div
        v-if="failedWorkflows.length > 0"
        class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-amber-500/35 flex flex-wrap items-center justify-between gap-3"
      >
        <div class="flex flex-wrap items-center gap-2 text-xs text-amber-700 dark:text-amber-300 min-w-0">
          <Stethoscope class="w-4 h-4 shrink-0 text-amber-500" />
          <span class="font-medium">
            {{
              locale === 'zh'
                ? `最近有 ${failedWorkflows.length} 条任务执行异常：`
                : `${failedWorkflows.length} workflow(s) reported recent failures:`
            }}
          </span>
          <div class="flex flex-wrap items-center gap-1.5">
            <button
              v-for="wf in failedWorkflows"
              :key="wf.id"
              type="button"
              @click="router.push({ path: '/tasks', query: { wf: wf.id, tab: 'logs' } })"
              class="px-2 py-0.5 rounded-full text-[11px] bg-amber-500/12 text-amber-700 dark:text-amber-300 border border-amber-500/25 hover:bg-amber-500/20 transition-colors"
            >
              {{ wf.name }}
            </button>
          </div>
        </div>
        <button
          type="button"
          @click="router.push({ path: '/tasks', query: { wf: failedWorkflows[0].id, tab: 'logs' } })"
          class="px-3 py-1.5 rounded-xl text-xs font-medium bg-amber-500/12 text-amber-700 dark:text-amber-300 hover:bg-amber-500/20 transition-colors shrink-0"
        >
          {{ locale === 'zh' ? '前往智能排障 →' : 'Open Triage →' }}
        </button>
      </div>

      <!-- Core Stats -->
      <div class="grid grid-cols-2 md:grid-cols-4 gap-3.5">
        <div
          v-for="(stat, sIdx) in stats"
          :key="stat.key"
          class="p-4 sm:p-5 rounded-2xl tg-panel flex flex-col justify-between"
        >
          <span class="text-xs text-[var(--tg-muted)] font-medium">{{ t(stat.key) }}</span>
          <span
            class="text-2xl font-semibold font-mono tabular-nums mt-2"
            :class="
              sIdx === 2
                ? 'text-emerald-600 dark:text-emerald-400'
                : sIdx === 3 && stat.value !== '0' && stat.value !== '...'
                  ? 'text-rose-600 dark:text-rose-400'
                  : 'text-[var(--tg-text)]'
            "
          >
            {{ stat.value }}
          </span>
        </div>
      </div>

      <!-- Quick Actions Strip -->
      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          @click="router.push({ path: '/tasks', query: { action: 'ai' } })"
          class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-medium tg-accent-btn"
        >
          <Sparkles class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '白话新建任务' : 'Create from Prompt' }}</span>
        </button>
        <button
          type="button"
          @click="router.push({ path: '/tasks', query: { action: 'templates' } })"
          class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-medium bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
        >
          <Layers class="w-3.5 h-3.5 text-amber-500" />
          <span>{{ locale === 'zh' ? '场景模板库' : 'Templates' }}</span>
        </button>
        <button
          type="button"
          @click="router.push('/chat')"
          class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-medium bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
        >
          <MessageSquare class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
          <span>{{ locale === 'zh' ? '网页聊天录制' : 'WebChat Recorder' }}</span>
        </button>
        <button
          type="button"
          @click="router.push('/accounts')"
          class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-medium bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
        >
          <Users class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
          <span>{{ locale === 'zh' ? '管理与检测账号' : 'Manage Accounts' }}</span>
        </button>
      </div>

      <!-- VPS Lightweight Runtime Bar + Upcoming Schedule -->
      <div v-if="hasWidgets" class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <!-- VPS Runtime Resource Strip -->
        <div
          v-if="runtimeStatus"
          class="p-4 sm:p-5 rounded-2xl tg-panel flex flex-col justify-between gap-3.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2 text-xs font-semibold text-[var(--tg-text)]">
              <Cpu class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
              <span>{{ locale === 'zh' ? 'VPS 轻量运行状态' : 'VPS Runtime Status' }}</span>
              <span
                v-if="runtimeStatus.uptime_seconds !== undefined"
                class="px-2 py-0.5 rounded-full text-[10px] font-mono font-normal bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)]"
              >
                {{ locale === 'zh' ? '已运行' : 'Up' }} {{ formatUptime(runtimeStatus.uptime_seconds) }}
              </span>
              <button
                v-if="runtimeStatus.storage_mb !== undefined"
                type="button"
                @click="router.push('/settings')"
                class="px-2 py-0.5 rounded-full text-[10px] font-mono font-normal bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                :title="locale === 'zh' ? '前往系统设置查看存储占用与瘦身清理' : 'Open storage analyzer in Settings'"
              >
                {{ locale === 'zh' ? '磁盘' : 'Disk' }} {{ runtimeStatus.storage_mb }} MB
              </button>
            </div>
            <button
              type="button"
              @click="handleReleaseMemory"
              :disabled="releasingMemory"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl text-[11px] font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] disabled:opacity-50 transition-colors"
            >
              <Trash2 class="w-3 h-3" />
              <span>{{ releasingMemory ? (locale === 'zh' ? '释放中...' : 'Releasing...') : (locale === 'zh' ? '释放空闲内存' : 'Release RAM') }}</span>
            </button>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-2.5 font-mono">
            <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
              <div class="text-[11px] text-[var(--tg-muted)] font-sans">{{ locale === 'zh' ? '进程内存' : 'RSS RAM' }}</div>
              <div class="text-sm font-semibold text-[var(--tg-text)] mt-0.5">{{ runtimeStatus.rss_mb }} MB</div>
            </div>
            <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
              <div class="text-[11px] text-[var(--tg-muted)] font-sans">{{ locale === 'zh' ? '实时监控' : 'Monitors' }}</div>
              <div class="text-sm font-semibold text-[var(--tg-text)] mt-0.5 flex items-center gap-1">
                <Radio class="w-3.5 h-3.5 text-emerald-500" />
                <span>{{ runtimeStatus.active_monitor_workflows }}</span>
              </div>
            </div>
            <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
              <div class="text-[11px] text-[var(--tg-muted)] font-sans">{{ locale === 'zh' ? '定时排程' : 'Jobs' }}</div>
              <div class="text-sm font-semibold text-[var(--tg-text)] mt-0.5">{{ runtimeStatus.scheduled_jobs }}</div>
            </div>
            <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
              <div class="text-[11px] text-[var(--tg-muted)] font-sans">WebChat</div>
              <div class="text-sm font-semibold text-[var(--tg-text)] mt-0.5 truncate">
                {{ runtimeStatus.web_chat_connected ? runtimeStatus.web_chat_active_account : (locale === 'zh' ? '已休眠' : 'Idle') }}
              </div>
            </div>
          </div>
        </div>

        <!-- Upcoming Scheduled Tasks -->
        <div class="p-4 sm:p-5 rounded-2xl tg-panel space-y-3">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2 text-xs font-semibold text-[var(--tg-text)]">
              <CalendarClock class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
              <span>{{ locale === 'zh' ? '即将执行的定时任务' : 'Upcoming Scheduled Runs' }}</span>
            </div>
            <div class="flex items-center gap-2.5">
              <button
                type="button"
                @click="router.push({ path: '/tasks', query: { action: 'schedule' } })"
                class="text-xs text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
              >
                {{ locale === 'zh' ? '24h 排程与错峰' : '24h Timeline' }}
              </button>
              <button
                type="button"
                @click="router.push('/tasks')"
                class="text-xs font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
              >
                {{ locale === 'zh' ? '全部任务 →' : 'All Tasks →' }}
              </button>
            </div>
          </div>
          <div v-if="upcomingWorkflows.length === 0" class="rounded-xl bg-[var(--tg-subtle)]/70 border border-dashed border-[var(--tg-border)] px-3.5 py-4 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--tg-muted)]">
            <span>{{ locale === 'zh' ? '暂无已启用的定时排程' : 'No enabled scheduled tasks' }}</span>
            <button
              type="button"
              @click="router.push({ path: '/tasks', query: { action: 'templates' } })"
              class="text-xs font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
            >
              {{ locale === 'zh' ? '从模板库一键创建 →' : 'Create from Template →' }}
            </button>
          </div>
          <div v-else class="space-y-1.5">
            <div
              v-for="wf in upcomingWorkflows"
              :key="wf.id"
              @click="router.push({ path: '/tasks', query: { wf: wf.id } })"
              class="flex items-center justify-between gap-2 px-3 py-2 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] cursor-pointer transition-colors"
            >
              <span class="text-[var(--tg-text)] font-medium truncate">{{ wf.name }}</span>
              <div class="flex items-center gap-1.5 shrink-0">
                <span
                  v-if="formatRelativeCountdown(wf.next_run_at, locale)"
                  class="px-1.5 py-0.5 rounded-full text-[10px] bg-[#e5f3fb] dark:bg-[#2b5278]/70 text-[#0077b5] dark:text-[#7dd3fc]"
                >
                  {{ formatRelativeCountdown(wf.next_run_at, locale) }}
                </span>
                <span class="font-mono text-[11px] text-[var(--tg-muted)]">{{ wf.next_run_at }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 7-Day Real Execution Trend -->
      <div v-if="dailyStats.length > 0" class="rounded-2xl tg-panel p-4 sm:p-5 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2 text-xs font-semibold text-[var(--tg-text)]">
            <BarChart3 class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
            <span>{{ locale === 'zh' ? '近 7 天执行趋势' : '7-Day Execution Trend' }}</span>
          </div>
          <div class="flex items-center gap-3 text-[11px] font-mono">
            <span class="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400">
              <span class="w-2 h-2 rounded-full bg-emerald-500"></span>
              {{ locale === 'zh' ? '成功' : 'OK' }} {{ trendSummary.success }}
            </span>
            <span class="inline-flex items-center gap-1 text-rose-600 dark:text-rose-400">
              <span class="w-2 h-2 rounded-full bg-rose-500"></span>
              {{ locale === 'zh' ? '失败' : 'Fail' }} {{ trendSummary.failed }}
            </span>
            <span
              v-if="trendSummary.rate !== null"
              class="px-2 py-0.5 rounded-full bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)]"
            >
              {{ trendSummary.rate }}%
            </span>
          </div>
        </div>

        <div class="grid grid-cols-7 gap-2 sm:gap-3 items-end h-28 pt-2">
          <button
            v-for="day in dailyStats"
            :key="day.date"
            type="button"
            @click="router.push({ path: '/logs', query: { date: day.date, tab: 'tasks' } })"
            class="flex flex-col items-center justify-end h-full gap-1.5 group cursor-pointer rounded-xl hover:bg-[var(--tg-subtle)]/70 py-1 transition-colors"
            :title="`${day.date}: ${locale === 'zh' ? '成功' : 'OK'} ${day.success} / ${locale === 'zh' ? '失败' : 'Fail'} ${day.failed} · ${locale === 'zh' ? '点击查看当日日志' : 'Click to inspect logs'}`"
          >
            <span class="text-[10px] font-mono text-[var(--tg-muted)] tabular-nums">
              {{ day.total > 0 ? day.total : '·' }}
            </span>
            <div class="w-full max-w-[36px] flex-1 flex flex-col justify-end items-center">
              <div
                v-if="day.total > 0"
                class="w-full rounded-t-lg overflow-hidden flex flex-col justify-end transition-all group-hover:opacity-90"
                :style="{ height: `${Math.max(12, Math.round((day.total / trendSummary.maxDay) * 100))}%` }"
              >
                <div
                  v-if="day.failed > 0"
                  class="w-full bg-rose-500/85"
                  :style="{ height: `${Math.round((day.failed / day.total) * 100)}%` }"
                ></div>
                <div
                  v-if="day.success > 0"
                  class="w-full bg-emerald-500/85 flex-1"
                ></div>
              </div>
              <div v-else class="w-full h-1 rounded-full bg-[var(--tg-border)]/80"></div>
            </div>
            <span class="text-[10px] font-mono text-[var(--tg-muted)] group-hover:text-[#0088cc] dark:group-hover:text-[#5eb5f7] transition-colors">{{ day.label }}</span>
          </button>
        </div>
      </div>

      <!-- Recent Execution Logs -->
      <div class="rounded-2xl tg-panel p-4 sm:p-5 min-h-[340px]">
        <div class="flex items-center justify-between gap-2 mb-3.5">
          <div class="text-xs font-semibold text-[var(--tg-text)]">{{ t('dashboard.recentLogs') }}</div>
          <div class="flex items-center gap-2">
            <button
              type="button"
              @click="router.push('/logs')"
              class="text-xs font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
            >
              {{ locale === 'zh' ? '日志中心 →' : 'Log Center →' }}
            </button>
            <button
              type="button"
              @click="loadDashboardData"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
            >
              <RefreshCw class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '刷新' : 'Refresh' }}</span>
            </button>
          </div>
        </div>
        <div v-if="logs.length === 0" class="py-12 text-center text-xs text-[var(--tg-muted)]">
          {{ t('logs.empty') }}
        </div>
        <div v-else class="font-mono text-xs overflow-x-auto divide-y divide-[var(--tg-border)]/50">
          <div
            v-for="(log, idx) in logs"
            :key="idx"
            @click="selectedLog = log"
            class="flex items-center gap-4 hover:bg-[var(--tg-subtle)] px-2.5 py-2 rounded-lg transition-colors cursor-pointer whitespace-nowrap min-w-max"
          >
            <span class="text-[var(--tg-muted)] shrink-0">{{ log.time }}</span>
            <span class="text-[var(--tg-text)] shrink-0 w-24 truncate">{{ log.account }}</span>
            <span class="text-[var(--tg-muted)] shrink-0 w-28 truncate">{{ log.task }}</span>
            <div class="shrink-0 w-4 flex items-center justify-center">
              <div v-if="log.status === 'success'" class="w-2 h-2 rounded-full bg-emerald-500"></div>
              <div v-else-if="log.status === 'error'" class="w-2 h-2 rounded-full bg-rose-500"></div>
            </div>
            <span
              class="truncate max-w-[360px]"
              :class="{
                'text-[var(--tg-text)]': log.status === 'success',
                'text-rose-600 dark:text-rose-400': log.status === 'error',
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
            <span class="font-medium text-[var(--tg-text)]">{{ selectedLog.status === 'success' ? t('logs.execSuccess') : t('logs.execFailed') }}</span>
          </div>
          <div class="grid grid-cols-2 gap-3 text-xs">
            <div><span class="text-[var(--tg-muted)]">{{ t('logs.time') }} </span><span class="text-[var(--tg-text)]">{{ selectedLog.time }}</span></div>
            <div><span class="text-[var(--tg-muted)]">{{ t('logs.account') }} </span><span class="text-[var(--tg-text)]">{{ selectedLog.account }}</span></div>
            <div class="col-span-2"><span class="text-[var(--tg-muted)]">{{ t('logs.task') }} </span><span class="text-[var(--tg-text)]">{{ selectedLog.task }}</span></div>
          </div>
          <div class="pt-2 border-t border-[var(--tg-border)]">
            <div class="text-xs text-[var(--tg-muted)] mb-1.5">{{ t('logs.execInfo') }}</div>
            <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-xs font-mono whitespace-pre-wrap break-all max-h-60 overflow-y-auto text-[var(--tg-text)]">{{ selectedLog.text || selectedLog.rawMessage || t('logs.noDetail') }}</div>
          </div>
        </div>
      </Modal>
    </template>
  </div>
</template>
