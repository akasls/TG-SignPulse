<script setup lang="ts">
import { getAuthToken } from '../../lib/jwt'
import { ref, computed, watch, nextTick, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { Loader2, RefreshCw, Square, CheckCircle2, XCircle, Clock, AlertCircle, ArrowUpRight, Copy } from 'lucide-vue-next'
import { redactDiagnosticText } from '../../lib/redact'
import Modal from '../Modal.vue'
import {
  getWorkflowHistory,
  getWorkflowRunStatus,
  stopWorkflowRun,
  type WorkflowAccountResult,
  type WorkflowHistoryItem,
  type WorkflowItem,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const router = useRouter()
const { t, locale } = useI18n()
const toast = useToast()

const props = defineProps<{
  isOpen: boolean
  workflow: WorkflowItem | null
  liveMode?: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'updated'): void
}>()

const copyRunDiagnostic = async (item: WorkflowHistoryItem) => {
  const lines = [
    `[TG-SignPulse Run Diagnostic]`,
    `Workflow: ${props.workflow?.name || ''} (${props.workflow?.id || ''})`,
    `Run: #${item.run_id} | State: ${item.state} | Success: ${item.success_count}/${item.total_accounts}`,
    `Started: ${item.started_at || ''}`,
  ]
  if (item.account_results?.length) {
    for (const ar of item.account_results) {
      lines.push(`- ${ar.account_name}: ${ar.status}${ar.error ? ` (${ar.error})` : ''}`)
    }
  }
  if (item.logs?.length) {
    lines.push('--- Logs Tail ---', ...item.logs.slice(-30))
  }
  try {
    await navigator.clipboard.writeText(redactDiagnosticText(lines.join('\n')))
    toast.success(locale.value === 'zh' ? '已复制脱敏排错摘要' : 'Copied redacted run summary')
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败' : 'Copy failed')
  }
}

const isRunning = ref(false)
const runState = ref('idle')
const totalAccounts = ref(0)
const successCount = ref(0)
const failedCount = ref(0)
const accountResults = ref<WorkflowAccountResult[]>([])
const realtimeLogs = ref<string[]>([])
const history = ref<WorkflowHistoryItem[]>([])
const loadingHistory = ref(false)
const stopping = ref(false)
const logContainer = ref<HTMLElement | null>(null)

let ws: WebSocket | null = null
let pollTimer: ReturnType<typeof setInterval> | null = null
let disposed = false

const scrollLogsToBottom = () => {
  nextTick(() => {
    if (logContainer.value) {
      logContainer.value.scrollTop = logContainer.value.scrollHeight
    }
  })
}

const loadHistory = async () => {
  if (!props.workflow) return
  loadingHistory.value = true
  const token = getAuthToken()
  try {
    history.value = await getWorkflowHistory(token, props.workflow.id, 20)
  } catch {
    history.value = []
  } finally {
    loadingHistory.value = false
  }
}

const applyStatus = (data: any, appendLogs = false) => {
  runState.value = data.state || 'idle'
  isRunning.value = data.state === 'running' || data.state === 'queued' || data.is_running === true
  totalAccounts.value = data.total_accounts || 0
  successCount.value = data.success_count || 0
  failedCount.value = data.failed_count || 0
  if (Array.isArray(data.account_results)) {
    accountResults.value = data.account_results
  }
  if (Array.isArray(data.logs)) {
    if (appendLogs) {
      realtimeLogs.value.push(...data.logs)
    } else {
      realtimeLogs.value = data.logs
    }
    scrollLogsToBottom()
  }
}

const disconnect = () => {
  if (ws) {
    ws.onopen = null
    ws.onmessage = null
    ws.onerror = null
    ws.onclose = null
    try {
      ws.close()
    } catch {}
    ws = null
  }
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const startPolling = () => {
  if (disposed || !props.isOpen || pollTimer || !props.workflow) return
  pollTimer = setInterval(async () => {
    if (disposed || !props.isOpen || !props.workflow) {
      disconnect()
      return
    }
    const token = getAuthToken()
    try {
      const status = await getWorkflowRunStatus(token, props.workflow.id)
      if (disposed || !props.isOpen) return
      applyStatus(status, false)
      if (status.state !== 'running' && status.state !== 'queued') {
        if (pollTimer) {
          clearInterval(pollTimer)
          pollTimer = null
        }
        await loadHistory()
        emit('updated')
      }
    } catch {}
  }, 1200)
}

const connectLive = () => {
  if (disposed || !props.workflow) return
  disconnect()
  realtimeLogs.value = []
  accountResults.value = []
  isRunning.value = true

  const token = getAuthToken()
  const wfId = encodeURIComponent(props.workflow.id)
  const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const wsUrl = `${wsProtocol}//${window.location.host}/api/workflows/ws/${wfId}`

  try {
    ws = new WebSocket(wsUrl)
  } catch {
    startPolling()
    return
  }

  ws.onopen = () => {
    if (disposed || !ws) return
    try {
      ws.send(JSON.stringify({ type: 'auth', token }))
    } catch {
      startPolling()
    }
  }

  ws.onmessage = (event) => {
    if (disposed) return
    try {
      const msg = JSON.parse(event.data)
      if (msg.type === 'update') {
        applyStatus(msg, true)
      } else if (msg.type === 'done') {
        isRunning.value = false
        runState.value = msg.state || 'finished'
        loadHistory()
        emit('updated')
      }
    } catch {}
  }

  ws.onerror = () => {
    if (!disposed && props.isOpen) {
      startPolling()
    }
  }

  ws.onclose = () => {
    ws = null
    if (!disposed && props.isOpen && isRunning.value) {
      startPolling()
    }
  }
}

const handleStop = async () => {
  if (!props.workflow || stopping.value) return
  const token = getAuthToken()
  stopping.value = true
  try {
    await stopWorkflowRun(token, props.workflow.id)
    toast.info(t('workflows.stopped'))
  } catch (e: any) {
    toast.error(e.message || 'Stop failed')
  } finally {
    stopping.value = false
  }
}

watch(
  () => props.isOpen,
  async (open) => {
    if (open && props.workflow) {
      await loadHistory()
      if (props.liveMode || props.workflow.is_running) {
        connectLive()
      } else {
        const token = getAuthToken()
        try {
          const st = await getWorkflowRunStatus(token, props.workflow.id)
          if (st.state === 'running' || st.state === 'queued') {
            connectLive()
          } else {
            realtimeLogs.value = []
            accountResults.value = []
            isRunning.value = false
          }
        } catch {}
      }
    } else {
      disconnect()
      realtimeLogs.value = []
      accountResults.value = []
      isRunning.value = false
    }
  }
)

onUnmounted(() => {
  disposed = true
  isRunning.value = false
  disconnect()
})

const formatDate = (dateStr?: string | null) => {
  if (!dateStr) return '-'
  try {
    const d = new Date(dateStr)
    const mo = String(d.getMonth() + 1).padStart(2, '0')
    const da = String(d.getDate()).padStart(2, '0')
    const ho = String(d.getHours()).padStart(2, '0')
    const mi = String(d.getMinutes()).padStart(2, '0')
    const se = String(d.getSeconds()).padStart(2, '0')
    return `${mo}/${da} ${ho}:${mi}:${se}`
  } catch {
    return dateStr
  }
}

interface FailureDiagnosis {
  summary: string
  advice: string
  route?: string
  routeLabel?: string
}

const diagnoseFailure = (results?: WorkflowAccountResult[], logs?: string[]): FailureDiagnosis | null => {
  const failedErrors = (results || [])
    .filter((r) => r.status === 'failed' && r.error)
    .map((r) => String(r.error))
  const combined = [...failedErrors, ...(logs || []).slice(-30)].join('\n')
  if (!failedErrors.length && !/失败|error|exception/i.test(combined)) return null

  const zh = locale.value === 'zh'
  if (/AUTH_KEY|SESSION_REVOKED|USER_DEACTIVATED|未登录|Session|登录已失效|UNAUTHORIZED/i.test(combined)) {
    return {
      summary: zh ? '账号登录态已失效或 Session 异常' : 'Telegram session expired or invalid',
      advice: zh ? '请前往账号管理页重新扫码或导入 Session 登录该账号。' : 'Re-login the account in Accounts page.',
      route: '/accounts',
      routeLabel: zh ? '去账号管理' : 'Accounts',
    }
  }
  if (/未找到.*按钮|button.*not found|找不到.*按钮/i.test(combined)) {
    return {
      summary: zh ? '未匹配到目标按钮文字' : 'Button text not found',
      advice: zh
        ? '建议编辑该任务的「点击按钮」节点，点击右上角「读取最新按钮」直接点选机器人真实按钮文字，或开启「自动 /start」。'
        : 'Open Click Button step and use "Inspect Buttons" to pick the exact button text.',
    }
  }
  if (/FLOOD_WAIT|FloodWait|频率限制/i.test(combined)) {
    return {
      summary: zh ? '触发 Telegram 接口频率限制 (FloodWait)' : 'Telegram rate limit (FloodWait)',
      advice: zh
        ? '建议调大步骤「执行后等待」和多账号「账号间随机间隔」（例如 5-12 秒）。'
        : 'Increase step post-delay and multi-account random interval.',
    }
  }
  if (/API Key|OpenAI|AI.*未配置|LLM|模型/i.test(combined)) {
    return {
      summary: zh ? 'AI 模型配置缺失或调用失败' : 'AI configuration missing or call failed',
      advice: zh ? '请前往系统设置检查 AI Base URL、API Key 与模型名称是否正确。' : 'Check AI settings in System Settings.',
      route: '/settings',
      routeLabel: zh ? '去系统设置' : 'Settings',
    }
  }
  if (/推送|Webhook|Bark|Bot Token|chat_id|push/i.test(combined) && /未配置|失败|错误|401|403|404/i.test(combined)) {
    return {
      summary: zh ? '推送通知渠道配置有误' : 'Notification channel error',
      advice: zh ? '请前往系统设置 → 通知推送，检查对应渠道参数并先点一次测试推送。' : 'Verify push settings in System Settings.',
      route: '/settings',
      routeLabel: zh ? '去检查推送' : 'Settings',
    }
  }
  if (/PeerIdInvalid|UsernameNotOccupied|USERNAME_INVALID|无法解析|找不到.*会话/i.test(combined)) {
    return {
      summary: zh ? '目标机器人或群组地址无法识别' : 'Target bot or chat could not be resolved',
      advice: zh
        ? '建议使用编辑器里的「选会话」按钮直接从已加入对话中点选，或先让账号和该机器人对话一次。'
        : 'Use the Chat Picker in the editor or message the bot once first.',
    }
  }
  if (failedErrors.length > 0) {
    return {
      summary: zh ? `执行出现异常：${failedErrors[0]}` : `Run failed: ${failedErrors[0]}`,
      advice: zh ? '可展开下方详细日志定位具体出错步骤，并在该步骤开启「失败重试」。' : 'Expand logs below to inspect the failed step.',
    }
  }
  return null
}

const liveDiagnosis = computed(() => {
  if (isRunning.value) return null
  if (failedCount.value <= 0) return null
  return diagnoseFailure(accountResults.value, realtimeLogs.value)
})

const historyWithDiagnosis = computed(() =>
  history.value.map((item) => ({
    item,
    diagnosis: !item.success && item.state !== 'cancelled'
      ? diagnoseFailure(item.account_results, item.logs)
      : null,
  }))
)

const jumpToRoute = (path?: string) => {
  if (!path) return
  emit('close')
  router.push(path)
}

interface StepAvgBar {
  stepId: string
  label: string
  avgMs: number
  failCount: number
  pct: number
  isSlowest: boolean
}

const stepLabelById = computed(() => {
  const map = new Map<string, string>()
  ;(props.workflow?.steps || []).forEach((s, idx) => {
    const num = `#${String(idx + 1).padStart(2, '0')}`
    map.set(s.id, `${num} ${t(`workflows.step.${s.type}`)}`)
  })
  return map
})

const buildMatrixData = (results?: WorkflowAccountResult[]) => {
  const list = results || []
  const stepOrder: string[] = []
  const seen = new Set<string>()
  const byStep = new Map<string, { sum: number; count: number; fails: number }>()
  for (const ar of list) {
    for (const tm of ar.step_timings || []) {
      if (!seen.has(tm.step_id)) {
        seen.add(tm.step_id)
        stepOrder.push(tm.step_id)
      }
      const bucket = byStep.get(tm.step_id) || { sum: 0, count: 0, fails: 0 }
      bucket.sum += Math.max(0, Number(tm.duration_ms || 0))
      bucket.count += 1
      if (tm.status === 'failed') bucket.fails += 1
      byStep.set(tm.step_id, bucket)
    }
  }
  if (stepOrder.length === 0) return null
  const avgItems = stepOrder.map((sid) => {
    const b = byStep.get(sid)!
    return {
      stepId: sid,
      label: stepLabelById.value.get(sid) || sid,
      avgMs: Math.round(b.sum / Math.max(1, b.count)),
      failCount: b.fails,
    }
  })
  const maxMs = Math.max(1, ...avgItems.map((x) => x.avgMs))
  const bars: StepAvgBar[] = avgItems.map((x) => ({
    ...x,
    pct: Math.max(6, Math.round((x.avgMs / maxMs) * 100)),
    isSlowest: x.avgMs === maxMs && avgItems.length > 1,
  }))
  const rows = list.map((ar) => {
    const cells = new Map<string, { status: string; duration_ms: number }>()
    for (const tm of ar.step_timings || []) {
      cells.set(tm.step_id, { status: tm.status, duration_ms: tm.duration_ms })
    }
    return { account_name: ar.account_name, status: ar.status, cells }
  })
  return { stepOrder, bars, rows }
}

const liveMatrix = computed(() => buildMatrixData(accountResults.value))

const formatMs = (ms: number) => (ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`)
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="workflow ? `${t('workflows.logsTitle')} · ${workflow.name}` : t('workflows.logsTitle')"
    maxWidthClass="max-w-4xl"
  >
    <template #header-extra>
      <div class="flex items-center gap-2">
        <span v-if="isRunning" class="flex items-center gap-1.5 text-xs text-emerald-400">
          <span class="relative flex h-2 w-2">
            <span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-600 opacity-75"></span>
            <span class="relative inline-flex rounded-full h-2 w-2 bg-emerald-600"></span>
          </span>
          {{ t('workflows.running') }} ({{ successCount + failedCount }}/{{ totalAccounts }})
        </span>
        <button
          v-if="isRunning"
          type="button"
          @click="handleStop"
          :disabled="stopping"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded text-xs text-rose-400 border border-rose-500/30 bg-rose-500/10 hover:bg-rose-500/20 transition-colors disabled:opacity-50"
        >
          <Square class="w-3 h-3" />
          {{ t('workflows.stop') }}
        </button>
        <button
          type="button"
          @click="loadHistory"
          :disabled="loadingHistory"
          :aria-label="locale === 'zh' ? '刷新历史记录' : 'Refresh history'"
          :title="locale === 'zh' ? '刷新历史记录' : 'Refresh history'"
          class="p-1.5 rounded text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors disabled:opacity-50"
        >
          <RefreshCw class="w-4 h-4" :class="{ 'animate-spin': loadingHistory }" />
        </button>
      </div>
    </template>

    <div class="space-y-4 min-h-[360px]">
      <!-- Live Per-Account Progress -->
      <div v-if="accountResults.length > 0" class="space-y-2">
        <div class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.progress') }}</div>
        <div class="flex flex-wrap gap-2">
          <div
            v-for="item in accountResults"
            :key="item.account_name"
            class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs border"
            :class="{
              'bg-emerald-500/10 text-emerald-300 border-emerald-500/25': item.status === 'success',
              'bg-rose-500/10 text-rose-300 border-rose-500/25': item.status === 'failed',
              'bg-emerald-500/15 text-emerald-400 border-emerald-500/35': item.status === 'running',
              'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]': item.status === 'pending' || item.status === 'cancelled',
            }"
            :title="item.error || ''"
          >
            <CheckCircle2 v-if="item.status === 'success'" class="w-3.5 h-3.5" />
            <XCircle v-else-if="item.status === 'failed'" class="w-3.5 h-3.5" />
            <Loader2 v-else-if="item.status === 'running'" class="w-3.5 h-3.5 animate-spin" />
            <Clock v-else class="w-3.5 h-3.5" />
            <span class="font-mono">{{ item.account_name }}</span>
            <span class="text-[10px] opacity-75">({{ item.steps_completed }}/{{ item.steps_total }})</span>
          </div>
        </div>

        <!-- Account × Step Status Matrix & Avg Duration Bars -->
        <div v-if="liveMatrix" class="p-3 rounded bg-[var(--tg-subtle)]/60 border border-[var(--tg-border)] space-y-2.5">
          <div class="space-y-1.5">
            <div class="text-[11px] font-medium text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '单步平均耗时' : 'Step Avg Duration' }}
            </div>
            <div v-for="bar in liveMatrix.bars" :key="`lbar_${bar.stepId}`" class="flex items-center gap-2 text-[11px]">
              <span class="w-32 truncate text-[var(--tg-text)] shrink-0">{{ bar.label }}</span>
              <div class="flex-1 h-2 rounded-sm bg-[var(--tg-border)]/50 overflow-hidden">
                <div
                  class="h-full rounded-sm"
                  :class="bar.failCount > 0 ? 'bg-rose-500' : bar.isSlowest ? 'bg-amber-500' : 'bg-emerald-500'"
                  :style="{ width: `${bar.pct}%` }"
                ></div>
              </div>
              <span class="w-12 text-right font-mono text-[10px] text-[var(--tg-muted)] shrink-0">{{ formatMs(bar.avgMs) }}</span>
            </div>
          </div>
          <div class="overflow-x-auto no-scrollbar pt-1 border-t border-[var(--tg-divider)]">
            <div class="inline-flex flex-col gap-1 min-w-full">
              <div class="flex items-center gap-1 text-[10px] font-mono text-[var(--tg-muted)]">
                <span class="w-24 shrink-0 truncate">{{ locale === 'zh' ? '账号 \\ 步骤' : 'Acct \\ Step' }}</span>
                <span
                  v-for="(sid, sIdx) in liveMatrix.stepOrder"
                  :key="`lmh_${sid}`"
                  class="w-7 text-center shrink-0"
                  :title="stepLabelById.get(sid) || sid"
                >
                  #{{ sIdx + 1 }}
                </span>
              </div>
              <div
                v-for="row in liveMatrix.rows"
                :key="`lmr_${row.account_name}`"
                class="flex items-center gap-1 text-[10px]"
              >
                <span class="w-24 shrink-0 truncate font-mono text-[var(--tg-text)]">{{ row.account_name }}</span>
                <span
                  v-for="sid in liveMatrix.stepOrder"
                  :key="`lmc_${row.account_name}_${sid}`"
                  class="w-7 h-5 rounded-sm shrink-0 inline-flex items-center justify-center font-mono text-[9px]"
                  :class="
                    row.cells.get(sid)?.status === 'success'
                      ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/30'
                      : row.cells.get(sid)?.status === 'failed'
                        ? 'bg-rose-500/20 text-rose-400 border border-rose-500/30'
                        : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border border-[var(--tg-border)]'
                  "
                  :title="`${stepLabelById.get(sid) || sid}: ${row.cells.get(sid) ? `${row.cells.get(sid)!.status} (${formatMs(row.cells.get(sid)!.duration_ms)})` : '—'}`"
                >
                  {{ row.cells.get(sid)?.status === 'success' ? '✓' : row.cells.get(sid)?.status === 'failed' ? '✗' : '·' }}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- Live Failure Diagnosis Guide -->
      <div
        v-if="liveDiagnosis"
        class="p-3 rounded bg-[var(--tg-subtle)] border border-rose-500/30 flex items-start justify-between gap-3"
      >
        <div class="flex items-start gap-2 min-w-0">
          <AlertCircle class="w-4 h-4 text-rose-500 shrink-0 mt-0.5" />
          <div class="space-y-0.5 min-w-0">
            <div class="text-xs font-medium text-[var(--tg-text)]">{{ liveDiagnosis.summary }}</div>
            <div class="text-[11px] text-[var(--tg-muted)] leading-relaxed">{{ liveDiagnosis.advice }}</div>
          </div>
        </div>
        <button
          v-if="liveDiagnosis.route"
          type="button"
          @click="jumpToRoute(liveDiagnosis.route)"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded text-[11px] font-medium border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-emerald-500/60 shrink-0"
        >
          <span>{{ liveDiagnosis.routeLabel }}</span>
          <ArrowUpRight class="w-3 h-3" />
        </button>
      </div>

      <!-- Realtime Terminal -->
      <div v-if="realtimeLogs.length > 0 || isRunning">
        <div class="text-xs font-medium text-[var(--tg-muted)] mb-1.5">{{ t('workflows.realtimeLogs') }}</div>
        <div
          ref="logContainer"
          class="p-3 rounded bg-[var(--tg-code-bg)] text-emerald-400 border border-[var(--tg-border)] text-xs font-mono whitespace-pre-wrap break-all max-h-64 overflow-y-auto"
        >
          <div v-for="(line, i) in realtimeLogs" :key="i" class="leading-relaxed">{{ line }}</div>
          <div v-if="isRunning && realtimeLogs.length === 0" class="text-[var(--tg-muted)] flex items-center gap-2">
            <Loader2 class="w-3 h-3 animate-spin" /> {{ t('workflows.waitingOutput') }}
          </div>
        </div>
      </div>

      <!-- History -->
      <div class="space-y-2.5">
        <div class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.history') }}</div>
        <div v-if="loadingHistory && history.length === 0" class="flex items-center justify-center py-10">
          <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
        </div>
        <div v-else-if="history.length === 0 && !isRunning" class="text-center py-10 text-xs text-[var(--tg-muted)]">
          {{ t('workflows.noHistory') }}
        </div>
        <div
          v-for="{ item, diagnosis } in historyWithDiagnosis"
          :key="item.run_id"
          class="p-3.5 rounded bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] space-y-2"
        >
          <div class="flex items-center justify-between gap-2 text-xs">
            <div class="flex items-center gap-2">
              <span
                class="px-2 py-0.5 rounded border text-[11px]"
                :class="
                  item.state === 'cancelled'
                    ? 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border-[var(--tg-border)]'
                    : item.success
                      ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25'
                      : 'bg-rose-500/10 text-rose-300 border-rose-500/25'
                "
              >
                {{
                  item.state === 'cancelled'
                    ? t('workflows.statusCancelled')
                    : item.success
                      ? t('workflows.statusSuccess')
                      : t('workflows.statusFailed')
                }}
                {{ item.success_count }}/{{ item.total_accounts }}
              </span>
              <span class="font-mono text-[11px] text-[var(--tg-muted)]">#{{ item.run_id }}</span>
              <span
                v-if="item.duration_ms && item.duration_ms > 0"
                class="font-mono text-[10px] px-1.5 py-0.5 rounded bg-[var(--tg-surface)] text-[var(--tg-muted)] border border-[var(--tg-border)]"
              >{{ item.duration_ms < 1000 ? `${item.duration_ms}ms` : `${(item.duration_ms / 1000).toFixed(1)}s` }}</span>
            </div>
            <div class="flex items-center gap-2">
              <button
                type="button"
                @click="copyRunDiagnostic(item)"
                class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] text-[var(--tg-muted)] hover:text-emerald-400 hover:bg-[var(--tg-hover)] transition-colors"
                :title="locale === 'zh' ? '复制脱敏排错摘要' : 'Copy redacted diagnostic'"
              >
                <Copy class="w-3 h-3" />
                <span>{{ locale === 'zh' ? '复制摘要' : 'Copy' }}</span>
              </button>
              <span class="text-[11px] text-[var(--tg-muted)] font-mono">{{ formatDate(item.started_at) }}</span>
            </div>
          </div>

          <!-- Account outcomes -->
          <div v-if="item.account_results?.length" class="flex flex-wrap gap-1.5">
            <span
              v-for="acc in item.account_results"
              :key="acc.account_name"
              class="px-2 py-0.5 rounded text-[11px] font-mono border"
              :class="
                acc.status === 'success'
                  ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25'
                  : 'bg-rose-500/10 text-rose-300 border-rose-500/25'
              "
              :title="acc.error || ''"
            >
              {{ acc.account_name }}: {{ acc.status === 'success' ? (acc.extracted ? `✓ ${acc.extracted}` : '✓') : acc.error || acc.status }}
            </span>
          </div>

          <!-- Historical Failure Diagnosis -->
          <div
            v-if="diagnosis"
            class="p-2.5 rounded bg-[var(--tg-surface)] border border-rose-500/25 flex items-start justify-between gap-2.5"
          >
            <div class="flex items-start gap-1.5 min-w-0">
              <AlertCircle class="w-3.5 h-3.5 text-rose-500 shrink-0 mt-0.5" />
              <div class="space-y-0.5 min-w-0">
                <div class="text-[11px] font-medium text-[var(--tg-text)]">
                  {{ diagnosis.summary }}
                </div>
                <div class="text-[11px] text-[var(--tg-muted)] leading-relaxed">
                  {{ diagnosis.advice }}
                </div>
              </div>
            </div>
            <button
              v-if="diagnosis.route"
              type="button"
              @click="jumpToRoute(diagnosis.route)"
              class="inline-flex items-center gap-0.5 px-2.5 py-1 rounded text-[11px] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-emerald-500/60 shrink-0"
            >
              <span>{{ diagnosis.routeLabel }}</span>
              <ArrowUpRight class="w-3 h-3" />
            </button>
          </div>

          <!-- Per-Run Compact Step Matrix (when step_timings recorded) -->
          <div
            v-if="buildMatrixData(item.account_results)"
            class="p-2.5 rounded bg-[var(--tg-surface)]/80 border border-[var(--tg-border)] space-y-2"
          >
            <div class="space-y-1">
              <div
                v-for="bar in buildMatrixData(item.account_results)!.bars"
                :key="`hbar_${item.run_id}_${bar.stepId}`"
                class="flex items-center gap-2 text-[10px]"
              >
                <span class="w-28 truncate text-[var(--tg-muted)] shrink-0">{{ bar.label }}</span>
                <div class="flex-1 h-1.5 rounded-sm bg-[var(--tg-border)]/50 overflow-hidden">
                  <div
                    class="h-full rounded-sm"
                    :class="bar.failCount > 0 ? 'bg-rose-500' : bar.isSlowest ? 'bg-amber-500' : 'bg-emerald-500'"
                    :style="{ width: `${bar.pct}%` }"
                  ></div>
                </div>
                <span class="w-11 text-right font-mono text-[var(--tg-muted)] shrink-0">{{ formatMs(bar.avgMs) }}</span>
              </div>
            </div>
          </div>

          <details v-if="item.logs?.length" class="text-xs">
            <summary class="cursor-pointer text-[var(--tg-muted)] hover:text-[var(--tg-text)] select-none">
              {{ t('taskLogs.logDetail') }} ({{ item.logs.length }})
            </summary>
            <div class="mt-2 p-3 rounded bg-[var(--tg-code-bg)] text-[var(--tg-text)] border border-[var(--tg-border)] text-[11px] font-mono whitespace-pre-wrap break-all max-h-48 overflow-y-auto">
              <div v-for="(line, i) in item.logs" :key="i">{{ line }}</div>
            </div>
          </details>
        </div>
      </div>
    </div>
  </Modal>
</template>
