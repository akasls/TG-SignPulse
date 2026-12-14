<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  CheckCircle2,
  Clock,
  Play,
  Square,
  Plus,
  Search,
  Send,
  MousePointerClick,
  Trash2,
  Copy,
  SlidersHorizontal,
  ArrowLeft,
  ChevronDown,
  ChevronUp,
  Loader2,
  ScrollText,
  Radio,
  MessageSquare,
  Workflow,
  Layers,
} from 'lucide-vue-next'
import {
  listWorkflows,
  createWorkflow,
  updateWorkflow,
  deleteWorkflow,
  duplicateWorkflow,
  startWorkflowRun,
  stopWorkflowRun,
  getWorkflowRunStatus,
  getWorkflowHistory,
  listAccounts,
  type WorkflowCategory,
  type WorkflowHistoryItem,
  type WorkflowItem,
  type WorkflowRunStatus,
  type WorkflowStep,
  type WorkflowTriggerMode,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import { cleanTargetDisplay, collectWorkflowTargets } from '../composables/useWorkflowMeta'
import { useAutomationHandoffStore } from '../stores/automationHandoff'
import CustomSelect from '../components/CustomSelect.vue'
import AsyncChunkFallback from '../components/AsyncChunkFallback.vue'

const WorkflowCanvasEditor = defineAsyncComponent({
  loader: () => import('../components/workflows/WorkflowCanvasEditor.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})
const WorkflowLogsModal = defineAsyncComponent({
  loader: () => import('../components/workflows/WorkflowLogsModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})
const TemplateGalleryModal = defineAsyncComponent({
  loader: () => import('../components/workflows/TemplateGalleryModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()
const handoffStore = useAutomationHandoffStore()

// Core data
const workflows = ref<WorkflowItem[]>([])
const allAccounts = ref<string[]>([])
const pageLoading = ref(true)
const searchQuery = ref('')

// Master-Detail Selection
const selectedId = ref<string | null>(null)
const isCreatingNew = ref(false)
const mobileEditorOpen = ref(false)

// Full-Workspace Canvas Editor Mode
const showCanvasEditor = ref(false)
const canvasWorkflow = ref<WorkflowItem | null>(null)
const canvasCategory = ref<WorkflowCategory>('scheduled')

// Modals
const showLogsModal = ref(false)
const logsWorkflow = ref<WorkflowItem | null>(null)
const logsLiveMode = ref(false)
const showTemplateGallery = ref(false)

// Inline Form State (Scheme 2 Direct Edit)
const formName = ref('')
const formTarget = ref('')
const formActionMode = ref<'send_message' | 'click_button'>('send_message')
const formActionValue = ref('/checkin')
const formTriggerMode = ref<'daily' | 'range' | 'manual'>('daily')
const formScheduleTime = ref('08:00')
const formRangeStart = ref('08:00')
const formRangeEnd = ref('09:30')
const formAllAccounts = ref(true)
const formSelectedAccounts = ref<string[]>([])
const formEnabled = ref(true)
const formAutoStart = ref(false)
const formSuccessKeywords = ref('')
const formRetryMinutes = ref(0)
const formAccountInterval = ref('2-5')
const showMoreOptions = ref(false)
const saving = ref(false)
const isDirty = ref(false)
const hydratingForm = ref(false)

// Live inline run status & latest history
const runStatus = ref<WorkflowRunStatus | null>(null)
const latestHistory = ref<WorkflowHistoryItem | null>(null)
const runningIds = ref<Record<string, boolean>>({})
let pollTimer: ReturnType<typeof setInterval> | null = null

const selectedWorkflow = computed<WorkflowItem | null>(() => {
  if (isCreatingNew.value || !selectedId.value) return null
  return workflows.value.find((w) => w.id === selectedId.value) || null
})

// Check whether the workflow can be directly edited via the 1-action simple form
const isSimpleEditable = computed(() => {
  if (isCreatingNew.value) return true
  const wf = selectedWorkflow.value
  if (!wf) return true
  if (wf.trigger_mode === 'monitor') return false
  const steps = (wf.steps || []).filter((s) => s.enabled !== false)
  if (steps.length === 0) return true
  if (steps.length === 1) {
    return steps[0].type === 'send_message' || steps[0].type === 'click_button'
  }
  if (steps.length === 2) {
    const firstOk = steps[0].type === 'send_message' || steps[0].type === 'click_button'
    return firstOk && steps[1].type === 'check_result'
  }
  return false
})

const filteredWorkflows = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  const list = workflows.value.filter((wf) => {
    if (!q) return true
    const targets = collectWorkflowTargets(wf).join(' ').toLowerCase()
    return (
      (wf.name || '').toLowerCase().includes(q) ||
      targets.includes(q) ||
      (wf.monitor_config?.keywords || '').toLowerCase().includes(q)
    )
  })
  return [...list].sort((a, b) => {
    if (Boolean(a.pinned) !== Boolean(b.pinned)) return a.pinned ? -1 : 1
    return (b.updated_at || '').localeCompare(a.updated_at || '')
  })
})

const triggerModeOptions = computed(() => [
  { value: 'daily', label: locale.value === 'zh' ? '每天固定时间' : 'Daily Fixed Time' },
  { value: 'range', label: locale.value === 'zh' ? '每天随机时段' : 'Daily Random Range' },
  { value: 'manual', label: locale.value === 'zh' ? '仅手动执行' : 'Manual Only' },
])

const accountSelectOptions = computed(() => [
  {
    value: '*',
    label:
      locale.value === 'zh'
        ? `全部账号 (${allAccounts.value.length})`
        : `All Accounts (${allAccounts.value.length})`,
  },
  ...allAccounts.value.map((a) => ({ value: a, label: a })),
])

const singleAccountValue = computed({
  get: () => {
    if (formAllAccounts.value || formSelectedAccounts.value.length === 0) return '*'
    if (formSelectedAccounts.value.length === 1) return formSelectedAccounts.value[0]
    return formSelectedAccounts.value[0]
  },
  set: (val: string) => {
    if (val === '*') {
      formAllAccounts.value = true
      formSelectedAccounts.value = []
    } else {
      formAllAccounts.value = false
      formSelectedAccounts.value = [val]
    }
    if (!hydratingForm.value) isDirty.value = true
  },
})

const parseTargetsInput = (raw: string): string[] => {
  const seen = new Set<string>()
  const out: string[] = []
  for (const part of raw.split(/[\n,;，]+/)) {
    const clean = part.trim()
    if (!clean) continue
    const key = clean.toLowerCase()
    if (!seen.has(key)) {
      seen.add(key)
      out.push(clean)
    }
  }
  return out
}

const formatListTime = (wf: WorkflowItem): string => {
  if (wf.trigger_mode === 'monitor') return locale.value === 'zh' ? '监控' : 'Mon'
  if (wf.trigger_mode === 'daily') return wf.schedule_time || '08:00'
  if (wf.trigger_mode === 'range') return wf.range_start || '08:00'
  if (wf.trigger_mode === 'interval') return `${wf.interval_minutes || 60}m`
  return locale.value === 'zh' ? '手动' : 'Man'
}

const getStatusMeta = (wf: WorkflowItem) => {
  const isRun = Boolean(runningIds.value[wf.id] || wf.is_running || wf.last_run?.state === 'running')
  if (isRun) {
    return {
      dot: 'bg-[#0088cc] animate-pulse',
      short: locale.value === 'zh' ? '运行中' : 'Running',
      badge: 'bg-[#0088cc]/12 text-[#0088cc] dark:text-[#5eb5f7]',
      label: locale.value === 'zh' ? '执行中...' : 'Running...',
    }
  }
  if (wf.enabled === false && wf.trigger_mode !== 'manual') {
    return {
      dot: 'bg-slate-400',
      short: locale.value === 'zh' ? '暂停' : 'Paused',
      badge: 'bg-[var(--tg-subtle)] text-[var(--tg-muted)]',
      label: locale.value === 'zh' ? '已暂停' : 'Paused',
    }
  }
  if (wf.last_run) {
    if (wf.last_run.success) {
      return {
        dot: 'bg-emerald-500',
        short: locale.value === 'zh' ? '已签' : 'OK',
        badge: 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400',
        label: locale.value === 'zh' ? '最近成功' : 'Success',
      }
    }
    if (wf.last_run.state !== 'cancelled') {
      return {
        dot: 'bg-rose-500',
        short: locale.value === 'zh' ? '失败' : 'Failed',
        badge: 'bg-rose-500/12 text-rose-600 dark:text-rose-400',
        label: locale.value === 'zh' ? '执行失败' : 'Failed',
      }
    }
  }
  return {
    dot: 'bg-amber-500',
    short: wf.trigger_mode === 'monitor' ? (locale.value === 'zh' ? '监听中' : 'Live') : (locale.value === 'zh' ? '待签' : 'Ready'),
    badge: 'bg-amber-500/12 text-amber-600 dark:text-amber-400',
    label: wf.trigger_mode === 'monitor' ? (locale.value === 'zh' ? '实时监听中' : 'Watching') : (locale.value === 'zh' ? '等待执行' : 'Scheduled'),
  }
}

const getPrimaryTargetLabel = (wf: WorkflowItem): string => {
  const targets = collectWorkflowTargets(wf)
  if (targets.length === 0) {
    if (wf.monitor_config?.listen_chats) return wf.monitor_config.listen_chats.split(/[\n,]+/)[0].trim()
    return locale.value === 'zh' ? '未设置目标' : 'No target'
  }
  if (targets.length === 1) return cleanTargetDisplay(targets[0])
  return `${cleanTargetDisplay(targets[0])} +${targets.length - 1}`
}

const hydrateFormFromWorkflow = (wf: WorkflowItem | null) => {
  hydratingForm.value = true
  showMoreOptions.value = false
  if (!wf) {
    formName.value = ''
    formTarget.value = ''
    formActionMode.value = 'send_message'
    formActionValue.value = '/checkin'
    formTriggerMode.value = 'daily'
    formScheduleTime.value = '08:00'
    formRangeStart.value = '08:00'
    formRangeEnd.value = '09:30'
    formAllAccounts.value = true
    formSelectedAccounts.value = []
    formEnabled.value = true
    formAutoStart.value = false
    formSuccessKeywords.value = ''
    formRetryMinutes.value = 0
    formAccountInterval.value = '2-5'
  } else {
    formName.value = wf.name || ''
    const targets = collectWorkflowTargets(wf)
    formTarget.value = targets.join(', ')
    const steps = (wf.steps || []).filter((s) => s.enabled !== false)
    const first = steps[0]
    if (first?.type === 'click_button') {
      formActionMode.value = 'click_button'
      formActionValue.value = first.button_text || ''
    } else if (first?.type === 'send_message') {
      formActionMode.value = 'send_message'
      formActionValue.value = first.text || ''
    } else {
      formActionMode.value = 'send_message'
      formActionValue.value = '/checkin'
    }
    const checkStep = steps.find((s) => s.type === 'check_result')
    formSuccessKeywords.value = checkStep?.success_keywords || ''

    const tm = wf.trigger_mode || 'daily'
    formTriggerMode.value = tm === 'range' || tm === 'manual' ? tm : 'daily'
    formScheduleTime.value = wf.schedule_time || '08:00'
    formRangeStart.value = wf.range_start || '08:00'
    formRangeEnd.value = wf.range_end || '09:30'

    const accs = wf.account_names || []
    if (accs.length === 0 || accs.includes('*')) {
      formAllAccounts.value = true
      formSelectedAccounts.value = []
    } else {
      formAllAccounts.value = false
      formSelectedAccounts.value = [...accs]
    }
    formEnabled.value = wf.enabled !== false
    formAutoStart.value = Boolean(wf.auto_start_target)
    formRetryMinutes.value = Number(wf.retry_failed_after_minutes || 0)
    formAccountInterval.value = wf.account_interval || '2-5'
  }
  isDirty.value = false
  setTimeout(() => {
    hydratingForm.value = false
  }, 0)
}

watch(
  [
    formName,
    formTarget,
    formActionMode,
    formActionValue,
    formTriggerMode,
    formScheduleTime,
    formRangeStart,
    formRangeEnd,
    formAutoStart,
    formSuccessKeywords,
    formRetryMinutes,
    formAccountInterval,
  ],
  () => {
    if (!hydratingForm.value) isDirty.value = true
  }
)

const stopPolling = () => {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const loadRunInfo = async (wfId: string) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !wfId) return
  try {
    const [st, hist] = await Promise.all([
      getWorkflowRunStatus(token, wfId).catch(() => null),
      getWorkflowHistory(token, wfId, 1).catch(() => []),
    ])
    if (selectedId.value !== wfId) return
    runStatus.value = st
    latestHistory.value = Array.isArray(hist) && hist.length > 0 ? hist[0] : null
    if (st && st.state === 'running') {
      runningIds.value = { ...runningIds.value, [wfId]: true }
      if (!pollTimer) {
        pollTimer = setInterval(() => pollActiveRun(wfId), 1500)
      }
    } else {
      const next = { ...runningIds.value }
      delete next[wfId]
      runningIds.value = next
    }
  } catch {}
}

const pollActiveRun = async (wfId: string) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || selectedId.value !== wfId) {
    stopPolling()
    return
  }
  try {
    const st = await getWorkflowRunStatus(token, wfId)
    runStatus.value = st
    if (st.state !== 'running') {
      stopPolling()
      const next = { ...runningIds.value }
      delete next[wfId]
      runningIds.value = next
      await loadAll(false)
      await loadRunInfo(wfId)
    }
  } catch {
    stopPolling()
  }
}

const selectWorkflow = (wf: WorkflowItem) => {
  stopPolling()
  isCreatingNew.value = false
  selectedId.value = wf.id
  mobileEditorOpen.value = true
  runStatus.value = null
  latestHistory.value = null
  hydrateFormFromWorkflow(wf)
  loadRunInfo(wf.id)
}

const startNewInlineTask = () => {
  stopPolling()
  isCreatingNew.value = true
  selectedId.value = null
  mobileEditorOpen.value = true
  runStatus.value = null
  latestHistory.value = null
  hydrateFormFromWorkflow(null)
}

const toggleAccountChip = (acc: string) => {
  if (formAllAccounts.value) {
    formAllAccounts.value = false
    formSelectedAccounts.value = [acc]
  } else {
    const idx = formSelectedAccounts.value.indexOf(acc)
    if (idx >= 0) {
      formSelectedAccounts.value.splice(idx, 1)
      if (formSelectedAccounts.value.length === 0) formAllAccounts.value = true
    } else {
      formSelectedAccounts.value.push(acc)
    }
  }
  isDirty.value = true
}

const handleSaveInline = async () => {
  if (saving.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return

  const targets = parseTargetsInput(formTarget.value)
  const existing = selectedWorkflow.value

  if (isSimpleEditable.value && targets.length === 0) {
    toast.info(locale.value === 'zh' ? '请填写目标机器人（如 @EmbySignBot）或群组 ID' : 'Please enter target bot or chat ID')
    return
  }
  if (isSimpleEditable.value && !formActionValue.value.trim()) {
    toast.info(
      formActionMode.value === 'send_message'
        ? locale.value === 'zh' ? '请填写要发送的签到指令' : 'Please enter check-in command'
        : locale.value === 'zh' ? '请填写要点击的按钮文字' : 'Please enter button text'
    )
    return
  }

  const finalName =
    formName.value.trim() ||
    (targets[0] ? `${targets[0].replace(/^@/, '')} 签到` : locale.value === 'zh' ? '自动签到' : 'Check-in')

  const accountNames =
    formAllAccounts.value || formSelectedAccounts.value.length === 0
      ? ['*']
      : [...formSelectedAccounts.value]

  saving.value = true
  try {
    if (isCreatingNew.value || !existing) {
      const steps: WorkflowStep[] = [
        formActionMode.value === 'click_button'
          ? {
              id: `step_1_${Date.now().toString(36)}`,
              type: 'click_button',
              enabled: true,
              button_text: formActionValue.value.trim(),
              wait_timeout: 15,
              optional: false,
              x: 296,
              y: 140,
            }
          : {
              id: `step_1_${Date.now().toString(36)}`,
              type: 'send_message',
              enabled: true,
              text: formActionValue.value.trim(),
              wait_reply_seconds: 2,
              x: 296,
              y: 140,
            },
      ]
      if (formSuccessKeywords.value.trim()) {
        steps.push({
          id: `step_2_${Date.now().toString(36)}`,
          type: 'check_result',
          enabled: true,
          success_keywords: formSuccessKeywords.value.trim(),
          failure_keywords: '失败, 错误',
          wait_timeout: 8,
          x: 552,
          y: 140,
        })
      }
      const edges = steps.map((s, idx) => ({
        id: `e_${idx === 0 ? 'trigger' : steps[idx - 1].id}_${s.id}`,
        source: idx === 0 ? 'trigger' : steps[idx - 1].id,
        target: s.id,
      }))
      const created = await createWorkflow(token, {
        name: finalName,
        description: '',
        category: formTriggerMode.value === 'manual' ? 'workflow' : 'scheduled',
        target_bot: targets[0] || '',
        target_bots: targets,
        target_interval: '2-5',
        continue_on_target_error: true,
        auto_start_target: formAutoStart.value,
        account_names: accountNames,
        account_interval: formAccountInterval.value || '2-5',
        trigger_mode: formTriggerMode.value,
        schedule_time: formScheduleTime.value || '08:00',
        range_start: formRangeStart.value || '08:00',
        range_end: formRangeEnd.value || '09:30',
        schedule_days: [],
        retry_failed_after_minutes: formRetryMinutes.value || 0,
        enabled: formEnabled.value,
        steps,
        edges,
      })
      toast.success(locale.value === 'zh' ? `已创建「${created.name}」` : `Created "${created.name}"`)
      isCreatingNew.value = false
      selectedId.value = created.id
      isDirty.value = false
      await loadAll(false)
      const fresh = workflows.value.find((w) => w.id === created.id) || created
      hydrateFormFromWorkflow(fresh)
      loadRunInfo(fresh.id)
    } else {
      const payload: Partial<WorkflowItem> = {
        name: finalName,
        account_names: accountNames,
        account_interval: formAccountInterval.value || '2-5',
        enabled: formEnabled.value,
        retry_failed_after_minutes: formRetryMinutes.value || 0,
      }
      if (existing.trigger_mode !== 'monitor') {
        payload.target_bot = targets[0] || ''
        payload.target_bots = targets
        payload.auto_start_target = formAutoStart.value
        payload.trigger_mode = formTriggerMode.value as WorkflowTriggerMode
        payload.schedule_time = formScheduleTime.value || '08:00'
        payload.range_start = formRangeStart.value || '08:00'
        payload.range_end = formRangeEnd.value || '09:30'
      }
      if (isSimpleEditable.value) {
        const firstId = existing.steps?.[0]?.id || `step_1_${Date.now().toString(36)}`
        const nextSteps: WorkflowStep[] = [
          formActionMode.value === 'click_button'
            ? {
                ...(existing.steps?.[0] || {}),
                id: firstId,
                type: 'click_button',
                enabled: true,
                button_text: formActionValue.value.trim(),
                wait_timeout: existing.steps?.[0]?.wait_timeout || 15,
                optional: false,
              }
            : {
                ...(existing.steps?.[0] || {}),
                id: firstId,
                type: 'send_message',
                enabled: true,
                text: formActionValue.value.trim(),
                wait_reply_seconds: existing.steps?.[0]?.wait_reply_seconds ?? 2,
              },
        ]
        if (formSuccessKeywords.value.trim()) {
          const prevCheck = existing.steps?.find((s) => s.type === 'check_result')
          nextSteps.push({
            ...(prevCheck || {}),
            id: prevCheck?.id || `step_2_${Date.now().toString(36)}`,
            type: 'check_result',
            enabled: true,
            success_keywords: formSuccessKeywords.value.trim(),
            failure_keywords: prevCheck?.failure_keywords || '失败, 错误',
            wait_timeout: prevCheck?.wait_timeout || 8,
          })
        }
        payload.steps = nextSteps
        payload.edges = nextSteps.map((s, idx) => ({
          id: `e_${idx === 0 ? 'trigger' : nextSteps[idx - 1].id}_${s.id}`,
          source: idx === 0 ? 'trigger' : nextSteps[idx - 1].id,
          target: s.id,
        }))
      }
      const updated = await updateWorkflow(token, existing.id, payload)
      toast.success(locale.value === 'zh' ? `已保存「${updated.name}」` : `Saved "${updated.name}"`)
      isDirty.value = false
      await loadAll(false)
      const fresh = workflows.value.find((w) => w.id === updated.id) || updated
      hydrateFormFromWorkflow(fresh)
    }
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '保存失败' : 'Save failed'))
  } finally {
    saving.value = false
  }
}

const handleToggleEnabled = async () => {
  if (isCreatingNew.value || !selectedWorkflow.value) {
    formEnabled.value = !formEnabled.value
    return
  }
  const wf = selectedWorkflow.value
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  const nextEnabled = !formEnabled.value
  formEnabled.value = nextEnabled
  try {
    await updateWorkflow(token, wf.id, { enabled: nextEnabled })
    wf.enabled = nextEnabled
    toast.success(
      nextEnabled
        ? locale.value === 'zh' ? '已启用自动执行' : 'Enabled'
        : locale.value === 'zh' ? '已暂停自动执行' : 'Paused'
    )
  } catch (e: any) {
    formEnabled.value = !nextEnabled
    toast.error(e?.message || 'Update failed')
  }
}

const handleTestRun = async () => {
  const wf = selectedWorkflow.value
  if (!wf) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  if (runningIds.value[wf.id] || runStatus.value?.state === 'running') {
    try {
      await stopWorkflowRun(token, wf.id)
      toast.info(locale.value === 'zh' ? '已发送停止指令' : 'Stop requested')
    } catch (e: any) {
      toast.error(e?.message || 'Stop failed')
    }
    return
  }
  if (isDirty.value) {
    await handleSaveInline()
  }
  runningIds.value = { ...runningIds.value, [wf.id]: true }
  try {
    await startWorkflowRun(token, wf.id)
    toast.success(locale.value === 'zh' ? `已开始执行「${wf.name}」` : `Started "${wf.name}"`)
    await loadRunInfo(wf.id)
    if (!pollTimer) {
      pollTimer = setInterval(() => pollActiveRun(wf.id), 1500)
    }
  } catch (e: any) {
    const next = { ...runningIds.value }
    delete next[wf.id]
    runningIds.value = next
    toast.error(e?.message || (locale.value === 'zh' ? '触发执行失败' : 'Run failed'))
  }
}

const handleDeleteCurrent = async () => {
  const wf = selectedWorkflow.value
  if (!wf) return
  const ok = await ask({
    title: locale.value === 'zh' ? `删除「${wf.name}」？` : `Delete "${wf.name}"?`,
    message: locale.value === 'zh' ? '删除后将停止定时调度，历史日志仍可查看。' : 'This stops future scheduled runs.',
    confirmText: locale.value === 'zh' ? '确认删除' : 'Delete',
    danger: true,
  })
  if (!ok) return
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await deleteWorkflow(token, wf.id)
    toast.success(locale.value === 'zh' ? `已删除「${wf.name}」` : `Deleted "${wf.name}"`)
    selectedId.value = null
    mobileEditorOpen.value = false
    await loadAll(true)
  } catch (e: any) {
    toast.error(e?.message || 'Delete failed')
  }
}

const handleDuplicateCurrent = async () => {
  const wf = selectedWorkflow.value
  if (!wf) return
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const dup = await duplicateWorkflow(token, wf.id)
    toast.success(locale.value === 'zh' ? `已复制为「${dup.name}」` : `Duplicated as "${dup.name}"`)
    await loadAll(false)
    selectWorkflow(dup)
  } catch (e: any) {
    toast.error(e?.message || 'Duplicate failed')
  }
}

const openInCanvas = (wf: WorkflowItem | null = selectedWorkflow.value, cat: WorkflowCategory = 'scheduled') => {
  canvasWorkflow.value = wf ? JSON.parse(JSON.stringify(wf)) : null
  canvasCategory.value = cat
  showCanvasEditor.value = true
}

const handleCanvasSaved = async (saved: WorkflowItem, runAfter: boolean, testAccounts?: string[]) => {
  showCanvasEditor.value = false
  isCreatingNew.value = false
  selectedId.value = saved.id
  await loadAll(false)
  const fresh = workflows.value.find((w) => w.id === saved.id) || saved
  hydrateFormFromWorkflow(fresh)
  if (runAfter) {
    const token = localStorage.getItem('tg-signer-token') || ''
    if (token) {
      startWorkflowRun(token, saved.id, testAccounts).catch(() => {})
    }
  }
  loadRunInfo(saved.id)
}

const handleTemplateApplied = (wf: WorkflowItem) => {
  showTemplateGallery.value = false
  openInCanvas(wf, (wf.category as WorkflowCategory) || 'scheduled')
}

const openLogsForCurrent = () => {
  const wf = selectedWorkflow.value
  if (!wf) return
  logsWorkflow.value = wf
  logsLiveMode.value = Boolean(runningIds.value[wf.id] || runStatus.value?.state === 'running')
  showLogsModal.value = true
}

const openTargetInChat = () => {
  const first = parseTargetsInput(formTarget.value)[0]
  if (!first) return
  handoffStore.openTargetInWebChat(first)
  router.push('/chat')
}

const formatIsoShort = (iso?: string | null) => {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    return d.toLocaleString([], { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  } catch {
    return iso
  }
}

const summarizeStepBrief = (s: WorkflowStep): string => {
  if (s.type === 'send_message') return s.text ? `「${s.text.slice(0, 24)}」` : ''
  if (s.type === 'click_button') return s.button_text ? `「${s.button_text}」` : ''
  if (s.type === 'check_result') return s.success_keywords || ''
  if (s.type === 'forward_message') return s.target_chat || 'me'
  if (s.type === 'switch_target') return s.target || ''
  return ''
}

const loadAll = async (autoSelectFirst = true) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const [wfRes, accRes] = await Promise.all([
      listWorkflows(token).catch(() => []),
      listAccounts(token).catch(() => ({ accounts: [] })),
    ])
    workflows.value = Array.isArray(wfRes) ? wfRes : []
    allAccounts.value = (accRes?.accounts || []).map((a: any) => a.name).filter(Boolean)

    const qWf = typeof route.query.wf === 'string' ? route.query.wf : ''
    if (qWf && workflows.value.some((w) => w.id === qWf)) {
      const target = workflows.value.find((w) => w.id === qWf)!
      selectWorkflow(target)
      router.replace({ path: '/tasks', query: { ...route.query, wf: undefined } })
      return
    }

    if (autoSelectFirst && !isCreatingNew.value) {
      if (selectedId.value && workflows.value.some((w) => w.id === selectedId.value)) {
        const cur = workflows.value.find((w) => w.id === selectedId.value)!
        hydrateFormFromWorkflow(cur)
        loadRunInfo(cur.id)
      } else if (workflows.value.length > 0) {
        selectWorkflow(workflows.value[0])
      } else {
        selectedId.value = null
      }
    }
  } finally {
    pageLoading.value = false
  }
}

onMounted(async () => {
  await loadAll(true)
  const handoff = handoffStore.consumeDraftForTasks()
  if (handoff?.draft) {
    if (handoff.notice) toast.success(handoff.notice)
    openInCanvas(handoff.draft, (handoff.draft.category as WorkflowCategory) || 'scheduled')
  }
})

onUnmounted(() => {
  stopPolling()
})
</script>

<template>
  <div class="relative h-full bg-[var(--tg-bg)]">
    <!-- Full-Workspace Visual Canvas Editor (Opened on-demand via "高级画布") -->
    <WorkflowCanvasEditor
      v-if="showCanvasEditor"
      :workflow="canvasWorkflow"
      :initialCategory="canvasCategory"
      initialViewMode="canvas"
      @back="showCanvasEditor = false"
      @saved="handleCanvasSaved"
    />

    <!-- ==================== SCHEME 2: ULTRA-CLEAN SPLIT CHECK-IN WORKBENCH ==================== -->
    <div v-else class="flex h-full overflow-hidden">
      <!-- LEFT PANE: Clean Task List -->
      <aside
        class="w-full md:w-[300px] lg:w-[316px] shrink-0 flex flex-col border-r border-[var(--tg-border)] bg-[var(--tg-surface)] min-h-0"
        :class="mobileEditorOpen ? 'hidden md:flex' : 'flex'"
      >
        <!-- Top Search + Single Primary "+ 新建" -->
        <div class="p-3 border-b border-[var(--tg-border)] flex items-center gap-2 shrink-0">
          <div class="relative flex-1 min-w-0">
            <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              v-model="searchQuery"
              :placeholder="locale === 'zh' ? '搜签到任务...' : 'Search tasks...'"
              class="w-full h-8 pl-8 pr-3 rounded-lg text-xs bg-[var(--tg-subtle)] border border-transparent focus:border-[#0088cc] dark:focus:border-[#5eb5f7] text-[var(--tg-text)] outline-none transition-colors"
            />
          </div>
          <button
            type="button"
            @click="startNewInlineTask"
            class="h-8 px-3 rounded-lg text-xs font-medium bg-[#0088cc] hover:bg-[#0077b5] text-white inline-flex items-center gap-1 shrink-0 transition-colors"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '新建' : 'New' }}</span>
          </button>
        </div>

        <!-- Task Items -->
        <div class="flex-1 overflow-y-auto custom-scrollbar p-2 space-y-1">
          <div v-if="pageLoading" class="py-16 flex items-center justify-center">
            <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
          </div>

          <div
            v-else-if="filteredWorkflows.length === 0"
            class="px-4 py-14 text-center space-y-2"
          >
            <p class="text-xs font-medium text-[var(--tg-text)]">
              {{ searchQuery ? (locale === 'zh' ? '没有匹配的任务' : 'No matching tasks') : (locale === 'zh' ? '还没有签到任务' : 'No check-in tasks yet') }}
            </p>
            <p class="text-[11px] text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '点上方「新建」添加第一个自动签到' : 'Click "New" above to add your first task' }}
            </p>
          </div>

          <button
            v-for="wf in filteredWorkflows"
            :key="wf.id"
            type="button"
            @click="selectWorkflow(wf)"
            class="w-full text-left px-3 py-2.5 rounded-xl border transition-all"
            :class="
              !isCreatingNew && selectedId === wf.id
                ? 'bg-[#e5f3fb]/90 dark:bg-[#2b5278]/55 border-[#0088cc]/30'
                : 'border-transparent hover:bg-[var(--tg-subtle)]'
            "
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-2 min-w-0">
                <span class="w-2 h-2 rounded-full shrink-0" :class="getStatusMeta(wf).dot"></span>
                <span class="text-[13px] font-semibold text-[var(--tg-text)] truncate">{{ wf.name }}</span>
              </div>
              <span class="text-[11px] font-mono text-[var(--tg-muted)] shrink-0">{{ formatListTime(wf) }}</span>
            </div>
            <div class="mt-1 pl-4 flex items-center justify-between gap-2 text-[11px] text-[var(--tg-muted)]">
              <span class="font-mono truncate">{{ getPrimaryTargetLabel(wf) }}</span>
              <span class="shrink-0">{{ getStatusMeta(wf).short }}</span>
            </div>
          </button>
        </div>

        <!-- Subtle Bottom Bar: Canvas & All Logs Shortcuts -->
        <div class="px-3 py-2 border-t border-[var(--tg-border)] flex items-center justify-between text-[11px] text-[var(--tg-muted)] shrink-0">
          <button
            type="button"
            @click="openInCanvas(null, 'scheduled')"
            class="inline-flex items-center gap-1.5 hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
            :title="locale === 'zh' ? '打开可视化画布新建复杂多步骤或关键词监控任务' : 'Create complex workflow in canvas'"
          >
            <Workflow class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '高级画布' : 'Canvas' }}</span>
          </button>
          <router-link
            to="/logs"
            class="inline-flex items-center gap-1.5 hover:text-[var(--tg-text)] transition-colors"
          >
            <ScrollText class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '全部日志' : 'All Logs' }}</span>
          </router-link>
        </div>
      </aside>

      <!-- RIGHT PANE: Direct Inline Editor (Zero Page Jump!) -->
      <section
        class="flex-1 min-w-0 min-h-0 overflow-y-auto custom-scrollbar bg-[var(--tg-bg)] p-4 sm:p-6 lg:p-8"
        :class="mobileEditorOpen ? 'block' : 'hidden md:block'"
      >
        <!-- Empty State (0 tasks & not creating) -->
        <div
          v-if="!selectedWorkflow && !isCreatingNew"
          class="h-full min-h-[380px] flex flex-col items-center justify-center text-center max-w-md mx-auto space-y-4"
        >
          <div class="w-12 h-12 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center text-[#0088cc] dark:text-[#5eb5f7] shadow-sm">
            <CheckCircle2 class="w-6 h-6" />
          </div>
          <div class="space-y-1">
            <h2 class="text-base font-semibold text-[var(--tg-text)]">
              {{ locale === 'zh' ? '开始你的第一个自动签到' : 'Create Your First Auto Check-in' }}
            </h2>
            <p class="text-xs text-[var(--tg-muted)] leading-relaxed">
              {{ locale === 'zh' ? '填上机器人用户名、签到指令和每天时间即可自动执行；复杂多步骤或关键词监控也可随时切换高级画布。' : 'Enter bot username, command, and daily schedule. Switch to Canvas anytime for complex flows.' }}
            </p>
          </div>
          <button
            type="button"
            @click="startNewInlineTask"
            class="h-9 px-5 rounded-xl text-xs font-medium bg-[#0088cc] hover:bg-[#0077b5] text-white inline-flex items-center gap-1.5 transition-colors shadow-sm"
          >
            <Plus class="w-4 h-4" />
            <span>{{ locale === 'zh' ? '新建自动签到' : 'New Check-in Task' }}</span>
          </button>
          <div class="flex items-center gap-4 pt-1 text-xs text-[var(--tg-muted)]">
            <button
              type="button"
              @click="openInCanvas(null, 'scheduled')"
              class="inline-flex items-center gap-1 hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
            >
              <Workflow class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '打开高级画布' : 'Open Canvas' }}</span>
            </button>
            <span class="opacity-30">|</span>
            <button
              type="button"
              @click="showTemplateGallery = true"
              class="inline-flex items-center gap-1 hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
            >
              <Layers class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '常用模板' : 'Templates' }}</span>
            </button>
          </div>
        </div>

        <!-- Direct Inline Check-In Card -->
        <div v-else class="max-w-[680px] mx-auto">
          <!-- Mobile Back -->
          <button
            type="button"
            @click="mobileEditorOpen = false"
            class="md:hidden mb-3 inline-flex items-center gap-1 text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
          >
            <ArrowLeft class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '返回任务列表' : 'Back to list' }}</span>
          </button>

          <div class="rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-sm p-5 sm:p-6 space-y-5">
            <!-- Card Header -->
            <div class="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-[var(--tg-border)]">
              <div class="flex items-center gap-2.5 min-w-0">
                <h1 class="text-base font-semibold text-[var(--tg-text)] truncate">
                  {{ isCreatingNew ? (locale === 'zh' ? '新建自动签到' : 'New Auto Check-in') : (selectedWorkflow?.name || formName) }}
                </h1>
                <span
                  v-if="selectedWorkflow"
                  class="px-2 py-0.5 rounded-full text-[11px] font-medium shrink-0"
                  :class="getStatusMeta(selectedWorkflow).badge"
                >
                  {{ getStatusMeta(selectedWorkflow).label }}
                </span>
              </div>

              <div class="flex items-center gap-2 shrink-0">
                <!-- Clean Toggle Switch -->
                <button
                  type="button"
                  role="switch"
                  :aria-checked="formEnabled"
                  @click="handleToggleEnabled"
                  :title="formEnabled ? (locale === 'zh' ? '已启用定时执行' : 'Enabled') : (locale === 'zh' ? '已暂停' : 'Paused')"
                  class="relative w-9 h-5 rounded-full transition-colors"
                  :class="formEnabled ? 'bg-[#0088cc]' : 'bg-slate-300 dark:bg-slate-600'"
                >
                  <span
                    class="block w-4 h-4 rounded-full bg-white shadow transition-transform translate-y-0"
                    :class="formEnabled ? 'translate-x-[18px]' : 'translate-x-[2px]'"
                  ></span>
                </button>

                <!-- Immediate Test Run -->
                <button
                  v-if="selectedWorkflow && selectedWorkflow.trigger_mode !== 'monitor'"
                  type="button"
                  @click="handleTestRun"
                  class="h-8 px-3 rounded-lg text-xs font-medium border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:bg-[var(--tg-subtle)] text-[var(--tg-text)] inline-flex items-center gap-1.5 transition-colors"
                >
                  <Square
                    v-if="runningIds[selectedWorkflow.id] || runStatus?.state === 'running'"
                    class="w-3.5 h-3.5 text-rose-500 fill-rose-500"
                  />
                  <Play v-else class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
                  <span>
                    {{
                      runningIds[selectedWorkflow.id] || runStatus?.state === 'running'
                        ? (locale === 'zh' ? '停止' : 'Stop')
                        : (locale === 'zh' ? '立即测试' : 'Test Run')
                    }}
                  </span>
                </button>

                <!-- Switch to Full Visual Canvas -->
                <button
                  type="button"
                  @click="openInCanvas(selectedWorkflow, (selectedWorkflow?.category as WorkflowCategory) || 'scheduled')"
                  class="h-8 px-3 rounded-lg text-xs font-medium border border-[var(--tg-border)] bg-[var(--tg-subtle)] hover:border-[#0088cc] text-[var(--tg-text)] inline-flex items-center gap-1.5 transition-colors"
                  :title="locale === 'zh' ? '在可视化节点画布中编排多步骤、分支或关键词监控' : 'Edit in visual node canvas'"
                >
                  <SlidersHorizontal class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                  <span>{{ locale === 'zh' ? '高级画布' : 'Canvas' }}</span>
                </button>
              </div>
            </div>

            <!-- Row 1: Name & Target Bot -->
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">
                  {{ locale === 'zh' ? '任务名称' : 'Task Name' }}
                </label>
                <input
                  v-model="formName"
                  :placeholder="locale === 'zh' ? '例如 Emby 每日签到（可留空）' : 'e.g. Daily Emby Check-in'"
                  class="w-full h-9 px-3 rounded-lg text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] focus:border-[#0088cc] dark:focus:border-[#5eb5f7] text-[var(--tg-text)] outline-none transition-colors"
                />
              </div>

              <div v-if="!selectedWorkflow || selectedWorkflow.trigger_mode !== 'monitor'">
                <div class="flex items-center justify-between mb-1.5">
                  <label class="text-xs font-medium text-[var(--tg-muted)]">
                    {{ locale === 'zh' ? '目标机器人 / 群组' : 'Target Bot / Group' }}
                  </label>
                  <button
                    v-if="formTarget.trim()"
                    type="button"
                    @click="openTargetInChat"
                    class="inline-flex items-center gap-1 text-[11px] text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
                  >
                    <MessageSquare class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '在聊天打开' : 'Open chat' }}</span>
                  </button>
                </div>
                <input
                  v-model="formTarget"
                  :placeholder="locale === 'zh' ? '@EmbySignBot（多个用逗号分隔）' : '@BotName (comma-separated)'"
                  class="w-full h-9 px-3 rounded-lg text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] focus:border-[#0088cc] dark:focus:border-[#5eb5f7] text-[var(--tg-text)] outline-none transition-colors"
                />
              </div>

              <div v-else>
                <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">
                  {{ locale === 'zh' ? '监控关键词' : 'Monitor Keywords' }}
                </label>
                <div class="h-9 px-3 rounded-lg text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] flex items-center gap-1.5 truncate">
                  <Radio class="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                  <span class="truncate">{{ selectedWorkflow.monitor_config?.keywords || '-' }}</span>
                </div>
              </div>
            </div>

            <!-- Row 2: Simple Check-in Action OR Multi-Step Preview -->
            <div v-if="isSimpleEditable">
              <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">
                {{ locale === 'zh' ? '签到动作（发消息 或 点按钮）' : 'Check-in Action' }}
              </label>
              <div class="flex flex-col sm:flex-row gap-2">
                <div class="inline-flex p-0.5 rounded-lg bg-[var(--tg-subtle)] border border-[var(--tg-border)] shrink-0">
                  <button
                    type="button"
                    @click="formActionMode = 'send_message'"
                    class="h-8 px-3 rounded-md text-xs font-medium inline-flex items-center gap-1.5 transition-all"
                    :class="
                      formActionMode === 'send_message'
                        ? 'bg-[var(--tg-surface)] text-[var(--tg-text)] shadow-sm'
                        : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                    "
                  >
                    <Send class="w-3.5 h-3.5" />
                    <span>{{ locale === 'zh' ? '发消息' : 'Send' }}</span>
                  </button>
                  <button
                    type="button"
                    @click="formActionMode = 'click_button'"
                    class="h-8 px-3 rounded-md text-xs font-medium inline-flex items-center gap-1.5 transition-all"
                    :class="
                      formActionMode === 'click_button'
                        ? 'bg-[var(--tg-surface)] text-[var(--tg-text)] shadow-sm'
                        : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                    "
                  >
                    <MousePointerClick class="w-3.5 h-3.5" />
                    <span>{{ locale === 'zh' ? '点按钮' : 'Click' }}</span>
                  </button>
                </div>

                <input
                  v-model="formActionValue"
                  :placeholder="
                    formActionMode === 'send_message'
                      ? (locale === 'zh' ? '例如 /checkin 或 签到' : 'e.g. /checkin')
                      : (locale === 'zh' ? '例如 每日签到（按钮上的文字）' : 'e.g. Check In')
                  "
                  class="flex-1 h-9 px-3 rounded-lg text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] focus:border-[#0088cc] dark:focus:border-[#5eb5f7] text-[var(--tg-text)] outline-none transition-colors"
                />
              </div>
            </div>

            <!-- Multi-Step / Monitor Summary Box -->
            <div
              v-else-if="selectedWorkflow"
              class="rounded-xl bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] p-3.5 space-y-2.5"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-medium text-[var(--tg-text)]">
                  {{
                    selectedWorkflow.trigger_mode === 'monitor'
                      ? (locale === 'zh' ? `实时监控流程（共 ${(selectedWorkflow.steps || []).length} 步）` : `Monitor Flow (${(selectedWorkflow.steps || []).length} steps)`)
                      : (locale === 'zh' ? `多步骤编排流程（共 ${(selectedWorkflow.steps || []).length} 步）` : `Multi-step Workflow (${(selectedWorkflow.steps || []).length} steps)`)
                  }}
                </span>
                <button
                  type="button"
                  @click="openInCanvas(selectedWorkflow, (selectedWorkflow.category as WorkflowCategory) || 'workflow')"
                  class="text-xs font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:underline inline-flex items-center gap-1"
                >
                  <Workflow class="w-3.5 h-3.5" />
                  <span>{{ locale === 'zh' ? '在高级画布中编辑步骤' : 'Edit steps in Canvas' }}</span>
                </button>
              </div>
              <div class="flex flex-wrap gap-1.5">
                <span
                  v-for="(step, idx) in (selectedWorkflow.steps || []).filter((s) => s.enabled !== false)"
                  :key="step.id || idx"
                  class="px-2 py-1 rounded-lg text-[11px] bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)]"
                >
                  {{ idx + 1 }}. {{ t(`workflows.step.${step.type}`) }}
                  <span v-if="summarizeStepBrief(step)" class="text-[var(--tg-muted)]"> {{ summarizeStepBrief(step) }}</span>
                </span>
              </div>
            </div>

            <!-- Row 3: Schedule & Execution Account -->
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div v-if="!selectedWorkflow || selectedWorkflow.trigger_mode !== 'monitor'">
                <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">
                  {{ locale === 'zh' ? '执行时间' : 'Schedule' }}
                </label>
                <div class="flex items-center gap-2">
                  <CustomSelect
                    v-model="formTriggerMode"
                    size="sm"
                    className="w-[138px] shrink-0"
                    :options="triggerModeOptions"
                  />
                  <input
                    v-if="formTriggerMode === 'daily'"
                    v-model="formScheduleTime"
                    type="time"
                    class="flex-1 h-9 px-2.5 rounded-lg text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] focus:border-[#0088cc] text-[var(--tg-text)] outline-none"
                  />
                  <div v-else-if="formTriggerMode === 'range'" class="flex-1 flex items-center gap-1 min-w-0">
                    <input
                      v-model="formRangeStart"
                      type="time"
                      class="w-full h-9 px-2 rounded-lg text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none"
                    />
                    <span class="text-xs text-[var(--tg-muted)]">-</span>
                    <input
                      v-model="formRangeEnd"
                      type="time"
                      class="w-full h-9 px-2 rounded-lg text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none"
                    />
                  </div>
                  <div
                    v-else
                    class="flex-1 h-9 px-3 rounded-lg text-xs bg-[var(--tg-subtle)]/60 border border-dashed border-[var(--tg-border)] text-[var(--tg-muted)] flex items-center"
                  >
                    {{ locale === 'zh' ? '点上方「立即测试」触发' : 'Run manually' }}
                  </div>
                </div>
              </div>

              <div>
                <label class="block text-xs font-medium text-[var(--tg-muted)] mb-1.5">
                  {{ locale === 'zh' ? '执行账号' : 'Account' }}
                </label>
                <CustomSelect
                  v-model="singleAccountValue"
                  size="sm"
                  :options="accountSelectOptions"
                />
                <div v-if="allAccounts.length > 1 && !formAllAccounts" class="flex flex-wrap gap-1 mt-1.5">
                  <button
                    v-for="acc in allAccounts"
                    :key="acc"
                    type="button"
                    @click="toggleAccountChip(acc)"
                    class="px-2 py-0.5 rounded-md text-[10px] font-mono border transition-colors"
                    :class="
                      formSelectedAccounts.includes(acc)
                        ? 'bg-[#0088cc]/12 text-[#0088cc] dark:text-[#5eb5f7] border-[#0088cc]/40'
                        : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
                    "
                  >
                    {{ acc }}
                  </button>
                </div>
              </div>
            </div>

            <!-- Collapsible Advanced Options (Hidden by default to stay ultra-clean) -->
            <div>
              <button
                type="button"
                @click="showMoreOptions = !showMoreOptions"
                class="inline-flex items-center gap-1 text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] transition-colors"
              >
                <ChevronUp v-if="showMoreOptions" class="w-3.5 h-3.5" />
                <ChevronDown v-else class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '更多签到选项（可选）' : 'More options (optional)' }}</span>
              </button>

              <div
                v-if="showMoreOptions"
                class="mt-3 p-3.5 rounded-xl bg-[var(--tg-subtle)]/60 border border-[var(--tg-border)] grid grid-cols-1 sm:grid-cols-2 gap-3"
              >
                <div v-if="isSimpleEditable">
                  <label class="block text-[11px] font-medium text-[var(--tg-muted)] mb-1">
                    {{ locale === 'zh' ? '成功判断关键词（选填）' : 'Success Keywords (optional)' }}
                  </label>
                  <input
                    v-model="formSuccessKeywords"
                    :placeholder="locale === 'zh' ? '如：签到成功, 已签到, 积分' : 'e.g. success, checked in'"
                    class="w-full h-8 px-2.5 rounded-lg text-xs bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>
                <div>
                  <label class="block text-[11px] font-medium text-[var(--tg-muted)] mb-1">
                    {{ locale === 'zh' ? '账号执行间隔（秒）' : 'Account Delay (sec)' }}
                  </label>
                  <input
                    v-model="formAccountInterval"
                    placeholder="2-5"
                    class="w-full h-8 px-2.5 rounded-lg text-xs font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>
                <div>
                  <label class="block text-[11px] font-medium text-[var(--tg-muted)] mb-1">
                    {{ locale === 'zh' ? '失败自动重试（分钟，0 为不重试）' : 'Retry on failure (min, 0=off)' }}
                  </label>
                  <input
                    v-model.number="formRetryMinutes"
                    type="number"
                    min="0"
                    max="180"
                    class="w-full h-8 px-2.5 rounded-lg text-xs font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>
                <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer self-end h-8">
                  <input
                    v-model="formAutoStart"
                    type="checkbox"
                    class="rounded border-[var(--tg-border)] accent-[#0088cc]"
                  />
                  <span>{{ locale === 'zh' ? '签到前自动发送 /start' : 'Send /start before check-in' }}</span>
                </label>
              </div>
            </div>

            <!-- Latest Run Result Box (Directly visible inside card) -->
            <div
              v-if="selectedWorkflow"
              class="rounded-xl bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)]/80 p-3.5 space-y-2"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-[11px] font-semibold uppercase tracking-wider text-[var(--tg-muted)]">
                  {{ locale === 'zh' ? '最近一次结果' : 'Latest Run' }}
                </span>
                <button
                  type="button"
                  @click="openLogsForCurrent"
                  class="text-[11px] text-[#0088cc] dark:text-[#5eb5f7] hover:underline inline-flex items-center gap-1"
                >
                  <ScrollText class="w-3 h-3" />
                  <span>{{ locale === 'zh' ? '查看完整日志' : 'View full logs' }}</span>
                </button>
              </div>

              <!-- Live Running Progress -->
              <div
                v-if="runStatus?.state === 'running'"
                class="flex items-center gap-2 text-xs text-[#0088cc] dark:text-[#5eb5f7]"
              >
                <Loader2 class="w-3.5 h-3.5 animate-spin shrink-0" />
                <span>
                  {{ locale === 'zh' ? `正在执行中 (${(runStatus.success_count || 0) + (runStatus.failed_count || 0)}/${runStatus.total_accounts || 0})...` : `Running...` }}
                </span>
              </div>

              <!-- Last History Summary -->
              <div v-else-if="latestHistory" class="space-y-1 text-xs text-[var(--tg-text)]">
                <div class="flex flex-wrap items-center gap-2">
                  <span
                    class="font-medium"
                    :class="latestHistory.success ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-500'"
                  >
                    {{ latestHistory.success ? (locale === 'zh' ? '执行成功' : 'Success') : (locale === 'zh' ? '执行失败' : 'Failed') }}
                  </span>
                  <span class="text-[var(--tg-muted)]">·</span>
                  <span class="font-mono text-[11px] text-[var(--tg-muted)]">{{ formatIsoShort(latestHistory.finished_at || latestHistory.started_at) }}</span>
                  <span class="text-[var(--tg-muted)]">·</span>
                  <span class="text-[11px] text-[var(--tg-muted)]">
                    {{ latestHistory.success_count }}/{{ latestHistory.total_accounts }} {{ locale === 'zh' ? '成功' : 'ok' }}
                  </span>
                </div>
                <div
                  v-if="latestHistory.account_results?.length"
                  class="text-[11px] text-[var(--tg-muted)] truncate"
                >
                  {{
                    latestHistory.account_results
                      .map((r) => `${r.account_name}: ${r.extracted || r.error || (r.status === 'success' ? 'OK' : r.status)}`)
                      .join(' · ')
                  }}
                </div>
              </div>

              <div v-else class="text-xs text-[var(--tg-muted)] flex items-center gap-1.5">
                <Clock class="w-3.5 h-3.5 shrink-0" />
                <span>
                  {{
                    selectedWorkflow.next_run_at
                      ? (locale === 'zh' ? `暂无记录 · 下次预计 ${selectedWorkflow.next_run_at}` : `No runs yet · Next: ${selectedWorkflow.next_run_at}`)
                      : (locale === 'zh' ? '暂无执行记录，可点右上角「立即测试」试跑一次' : 'No runs yet — click "Test Run" above')
                  }}
                </span>
              </div>
            </div>

            <!-- Card Footer Actions -->
            <div class="flex items-center justify-between gap-3 pt-3 border-t border-[var(--tg-border)]">
              <div class="flex items-center gap-1.5">
                <button
                  v-if="selectedWorkflow"
                  type="button"
                  @click="handleDeleteCurrent"
                  class="h-8 px-2.5 rounded-lg text-xs text-rose-500 hover:bg-rose-500/10 inline-flex items-center gap-1 transition-colors"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                  <span>{{ locale === 'zh' ? '删除' : 'Delete' }}</span>
                </button>
                <button
                  v-if="selectedWorkflow"
                  type="button"
                  @click="handleDuplicateCurrent"
                  class="h-8 px-2.5 rounded-lg text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] inline-flex items-center gap-1 transition-colors"
                >
                  <Copy class="w-3.5 h-3.5" />
                  <span>{{ locale === 'zh' ? '复制' : 'Duplicate' }}</span>
                </button>
              </div>

              <div class="flex items-center gap-2">
                <button
                  v-if="isCreatingNew && workflows.length > 0"
                  type="button"
                  @click="selectWorkflow(workflows[0])"
                  class="h-9 px-3.5 rounded-lg text-xs text-[var(--tg-muted)] hover:bg-[var(--tg-subtle)] transition-colors"
                >
                  {{ locale === 'zh' ? '取消' : 'Cancel' }}
                </button>
                <button
                  type="button"
                  @click="handleSaveInline"
                  :disabled="saving"
                  class="h-9 px-5 rounded-lg text-xs font-medium bg-[#0088cc] hover:bg-[#0077b5] text-white inline-flex items-center gap-1.5 transition-colors disabled:opacity-50"
                >
                  <Loader2 v-if="saving" class="w-3.5 h-3.5 animate-spin" />
                  <span>
                    {{
                      isCreatingNew
                        ? (locale === 'zh' ? '保存并启用' : 'Create & Enable')
                        : isDirty
                          ? (locale === 'zh' ? '保存修改' : 'Save Changes')
                          : (locale === 'zh' ? '已保存' : 'Saved')
                    }}
                  </span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- Logs Modal -->
    <WorkflowLogsModal
      :isOpen="showLogsModal"
      :workflow="logsWorkflow"
      :liveMode="logsLiveMode"
      @close="showLogsModal = false"
      @updated="loadAll(false)"
    />

    <!-- Optional Starter Templates Modal -->
    <TemplateGalleryModal
      :isOpen="showTemplateGallery"
      @close="showTemplateGallery = false"
      @apply="handleTemplateApplied"
    />
  </div>
</template>
