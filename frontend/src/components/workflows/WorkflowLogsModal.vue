<script setup lang="ts">
import { ref, watch, nextTick, onUnmounted } from 'vue'
import { Loader2, RefreshCw, Square, CheckCircle2, XCircle, Clock } from 'lucide-vue-next'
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

const { t } = useI18n()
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
  const token = localStorage.getItem('tg-signer-token') || ''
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
  isRunning.value = data.state === 'running' || data.is_running === true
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
    ws.close()
    ws = null
  }
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const startPolling = () => {
  if (pollTimer || !props.workflow) return
  pollTimer = setInterval(async () => {
    if (!props.workflow) return
    const token = localStorage.getItem('tg-signer-token') || ''
    try {
      const status = await getWorkflowRunStatus(token, props.workflow.id)
      applyStatus(status, false)
      if (status.state !== 'running') {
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
  if (!props.workflow) return
  disconnect()
  realtimeLogs.value = []
  accountResults.value = []
  isRunning.value = true

  const token = localStorage.getItem('tg-signer-token') || ''
  const wfId = encodeURIComponent(props.workflow.id)
  const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const wsUrl = `${wsProtocol}//${window.location.host}/api/workflows/ws/${wfId}?token=${encodeURIComponent(token)}`

  try {
    ws = new WebSocket(wsUrl)
  } catch {
    startPolling()
    return
  }

  ws.onmessage = (event) => {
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
    startPolling()
  }

  ws.onclose = () => {
    ws = null
    if (isRunning.value) {
      startPolling()
    }
  }
}

const handleStop = async () => {
  if (!props.workflow || stopping.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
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
        const token = localStorage.getItem('tg-signer-token') || ''
        try {
          const st = await getWorkflowRunStatus(token, props.workflow.id)
          if (st.state === 'running') {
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

onUnmounted(() => disconnect())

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
        <span v-if="isRunning" class="flex items-center gap-1.5 text-xs text-blue-600 dark:text-blue-400">
          <span class="relative flex h-2 w-2">
            <span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-blue-500 opacity-75"></span>
            <span class="relative inline-flex rounded-full h-2 w-2 bg-blue-500"></span>
          </span>
          {{ t('workflows.running') }} ({{ successCount + failedCount }}/{{ totalAccounts }})
        </span>
        <button
          v-if="isRunning"
          type="button"
          @click="handleStop"
          :disabled="stopping"
          class="inline-flex items-center gap-1 px-2 py-1 text-xs text-rose-600 dark:text-rose-400 border border-rose-200 dark:border-rose-800/60 hover:bg-rose-50 dark:hover:bg-rose-900/20 transition-colors disabled:opacity-50"
        >
          <Square class="w-3 h-3" />
          {{ t('workflows.stop') }}
        </button>
        <button
          type="button"
          @click="loadHistory"
          :disabled="loadingHistory"
          class="p-1.5 text-gray-500 hover:text-gray-900 dark:hover:text-gray-100 transition-colors disabled:opacity-50"
        >
          <RefreshCw class="w-4 h-4" :class="{ 'animate-spin': loadingHistory }" />
        </button>
      </div>
    </template>

    <div class="space-y-4 min-h-[360px]">
      <!-- Live Per-Account Progress -->
      <div v-if="accountResults.length > 0" class="space-y-2">
        <div class="text-xs font-medium text-gray-500">{{ t('workflows.progress') }}</div>
        <div class="flex flex-wrap gap-2">
          <div
            v-for="item in accountResults"
            :key="item.account_name"
            class="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs border"
            :class="{
              'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-900/30 dark:text-emerald-300 dark:border-emerald-800/50': item.status === 'success',
              'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-900/30 dark:text-rose-300 dark:border-rose-800/50': item.status === 'failed',
              'bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-900/30 dark:text-blue-300 dark:border-blue-800/50': item.status === 'running',
              'bg-gray-50 text-gray-500 border-gray-200 dark:bg-gray-800 dark:text-gray-400 dark:border-gray-700': item.status === 'pending' || item.status === 'cancelled',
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
      </div>

      <!-- Realtime Terminal -->
      <div v-if="realtimeLogs.length > 0 || isRunning">
        <div class="text-xs font-medium text-gray-500 mb-1.5">{{ t('workflows.realtimeLogs') }}</div>
        <div
          ref="logContainer"
          class="p-3 bg-gray-950 text-emerald-400 border border-gray-800 text-xs font-mono whitespace-pre-wrap break-all max-h-64 overflow-y-auto"
        >
          <div v-for="(line, i) in realtimeLogs" :key="i" class="leading-relaxed">{{ line }}</div>
          <div v-if="isRunning && realtimeLogs.length === 0" class="text-gray-500 flex items-center gap-2">
            <Loader2 class="w-3 h-3 animate-spin" /> {{ t('workflows.waitingOutput') }}
          </div>
        </div>
      </div>

      <!-- History -->
      <div class="space-y-2.5">
        <div class="text-xs font-medium text-gray-500">{{ t('workflows.history') }}</div>
        <div v-if="loadingHistory && history.length === 0" class="flex items-center justify-center py-10">
          <Loader2 class="w-5 h-5 animate-spin text-gray-400" />
        </div>
        <div v-else-if="history.length === 0 && !isRunning" class="text-center py-10 text-xs text-gray-400">
          {{ t('workflows.noHistory') }}
        </div>
        <div
          v-for="item in history"
          :key="item.run_id"
          class="p-3 bg-gray-50 dark:bg-gray-950/60 border border-gray-200 dark:border-gray-800/60 space-y-2"
        >
          <div class="flex items-center justify-between gap-2 text-xs">
            <div class="flex items-center gap-2">
              <span
                class="px-2 py-0.5 border text-[11px]"
                :class="
                  item.state === 'cancelled'
                    ? 'bg-gray-100 text-gray-600 border-gray-200 dark:bg-gray-800 dark:text-gray-400 dark:border-gray-700'
                    : item.success
                      ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-900/30 dark:text-emerald-400 dark:border-emerald-800/50'
                      : 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-900/30 dark:text-rose-400 dark:border-rose-800/50'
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
              <span class="font-mono text-[11px] text-gray-400">#{{ item.run_id }}</span>
            </div>
            <span class="text-[11px] text-gray-500 font-mono">{{ formatDate(item.started_at) }}</span>
          </div>

          <!-- Account outcomes -->
          <div v-if="item.account_results?.length" class="flex flex-wrap gap-1.5">
            <span
              v-for="acc in item.account_results"
              :key="acc.account_name"
              class="px-2 py-0.5 text-[11px] font-mono border"
              :class="
                acc.status === 'success'
                  ? 'bg-emerald-50/70 text-emerald-700 border-emerald-200/80 dark:bg-emerald-900/20 dark:text-emerald-400 dark:border-emerald-800/40'
                  : 'bg-rose-50/70 text-rose-700 border-rose-200/80 dark:bg-rose-900/20 dark:text-rose-400 dark:border-rose-800/40'
              "
              :title="acc.error || ''"
            >
              {{ acc.account_name }}: {{ acc.status === 'success' ? (acc.extracted ? `✓ ${acc.extracted}` : '✓') : acc.error || acc.status }}
            </span>
          </div>

          <details v-if="item.logs?.length" class="text-xs">
            <summary class="cursor-pointer text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 select-none">
              {{ t('taskLogs.logDetail') }} ({{ item.logs.length }})
            </summary>
            <div class="mt-2 p-2.5 bg-gray-900 text-gray-300 border border-gray-800 text-[11px] font-mono whitespace-pre-wrap break-all max-h-48 overflow-y-auto">
              <div v-for="(line, i) in item.logs" :key="i">{{ line }}</div>
            </div>
          </details>
        </div>
      </div>
    </div>
  </Modal>
</template>
