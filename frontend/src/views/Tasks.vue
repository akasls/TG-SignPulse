<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Plus,
  Search,
  Trash2,
  Power,
  Copy,
  Terminal,
  Square,
  Activity,
  CalendarClock,
  Check,
  CheckCircle2,
  Download,
  Upload,
  Play,
  SlidersHorizontal,
  X,
  Star,
  ArrowLeft,
  Sparkles,
  MoreHorizontal,
  Share2,
  ClipboardPaste,
  Wrench,
  BookOpen,
  History,
} from 'lucide-vue-next'
import {
  listWorkflows,
  updateWorkflow,
  deleteWorkflow,
  duplicateWorkflow,
  startWorkflowRun,
  stopWorkflowRun,
  retryFailedWorkflowAccounts,
  importWorkflowsBatch,
  batchWorkflowAction,
  exportWorkflowRecipe,
  proposeWorkflowHeal,
  applyWorkflowHeal,
  staggerWorkflowSchedules,
  validateWorkflowHealth,
  diagnoseWorkflowFailures,
  applyWorkflowAutoFix,
  dryRunWorkflow,
  getWorkflowRunStatus,
  getWorkflowHistory,
  getTaskHistoryLogs,
  type WorkflowCategory,
  type WorkflowItem,
  type WorkflowHealProposal,
  type WorkflowRunStatus,
  type WorkflowHealthReport,
  type WorkflowDiagnosisReport,
  type WorkflowDryRunResult,
  type TaskHistoryLog,
} from '../lib/api'
import { subscribeWorkflowEvents, type WorkflowStatusEvent } from '../lib/events'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import { cleanTargetDisplay, collectWorkflowTargets, formatRelativeCountdown } from '../composables/useWorkflowMeta'
import AsyncChunkFallback from '../components/AsyncChunkFallback.vue'
import CustomSelect from '../components/CustomSelect.vue'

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
const WorkflowRecipeModal = defineAsyncComponent({
  loader: () => import('../components/workflows/WorkflowRecipeModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})
const WorkflowHealDiffModal = defineAsyncComponent({
  loader: () => import('../components/workflows/WorkflowHealDiffModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})
const WorkflowTemplateGalleryModal = defineAsyncComponent({
  loader: () => import('../components/workflows/WorkflowTemplateGalleryModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})
const WorkflowVersionsModal = defineAsyncComponent({
  loader: () => import('../components/workflows/WorkflowVersionsModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})
const WorkflowScheduleTimelineModal = defineAsyncComponent({
  loader: () => import('../components/workflows/WorkflowScheduleTimelineModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})
const WorkflowLogDrawer = defineAsyncComponent({
  loader: () => import('../components/workflows/WorkflowLogDrawer.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 80,
})

const props = withDefaults(
  defineProps<{
    expiredAccountsCount?: number
    activeOverlay?: 'accounts' | 'settings' | 'logs' | 'profile' | null
  }>(),
  {
    expiredAccountsCount: 0,
    activeOverlay: null,
  }
)

const emit = defineEmits<{
  (e: 'open-overlay', panel: 'accounts' | 'settings' | 'logs'): void
}>()

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const workflows = ref<WorkflowItem[]>([])
const searchQuery = ref('')
const debouncedSearchQuery = ref('')
let searchDebounceTimer: ReturnType<typeof setTimeout> | null = null
const accountFilter = ref('')
const taskStatusFilter = ref<'all' | 'enabled' | 'paused' | 'failed'>('all')
const _readPref = <T extends string>(key: string, allowed: readonly T[], fallback: T): T => {
  try {
    if (typeof localStorage === 'undefined') return fallback
    const v = localStorage.getItem(key) as T | null
    return v && allowed.includes(v) ? v : fallback
  } catch {
    return fallback
  }
}
const _writePref = (key: string, val: string) => {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(key, val)
  } catch {}
}
const triggerFilter = ref<'all' | 'scheduled' | 'monitor' | 'manual'>(
  _readPref('tg_tasks_trigger_filter', ['all', 'scheduled', 'monitor', 'manual'] as const, 'all')
)
const sortBy = ref<'default' | 'next_run' | 'failed_first' | 'name'>(
  _readPref('tg_tasks_sort_by', ['default', 'next_run', 'failed_first', 'name'] as const, 'default')
)
watch(triggerFilter, (v) => _writePref('tg_tasks_trigger_filter', v))
watch(sortBy, (v) => _writePref('tg_tasks_sort_by', v))
const triggerFilterOptions = computed(() => [
  { value: 'all', label: locale.value === 'zh' ? '全部类型' : 'All types' },
  { value: 'scheduled', label: locale.value === 'zh' ? '定时' : 'Scheduled' },
  { value: 'monitor', label: locale.value === 'zh' ? '监控' : 'Monitor' },
  { value: 'manual', label: locale.value === 'zh' ? '手动' : 'Manual' },
])
const sortByOptions = computed(() => [
  { value: 'default', label: locale.value === 'zh' ? '默认排序' : 'Default' },
  { value: 'next_run', label: locale.value === 'zh' ? '下次执行' : 'Next run' },
  { value: 'failed_first', label: locale.value === 'zh' ? '异常优先' : 'Failed first' },
  { value: 'name', label: locale.value === 'zh' ? '名称排序' : 'Name' },
])
const batchBusy = ref(false)
const moreMenuOpen = ref(false)
const moreMenuRef = ref<HTMLElement | null>(null)
const showRecipeModal = ref(false)
const showTemplateGalleryModal = ref(false)
const showScheduleTimelineModal = ref(false)
const showVersionsModal = ref(false)
const versionsTargetWf = ref<WorkflowItem | null>(null)

const handleOpenVersions = (wf: WorkflowItem) => {
  versionsTargetWf.value = wf
  showVersionsModal.value = true
}

const getWorkflowTagBadges = (wf: WorkflowItem): string[] => {
  const wfTags = Array.isArray(wf.tags) ? wf.tags.filter(Boolean) : []
  const accTags = (wf.account_names || [])
    .filter((a) => typeof a === 'string' && a.toLowerCase().startsWith('@tag:'))
    .map((a) => a.slice(5).trim())
    .filter(Boolean)
  return Array.from(new Set([...wfTags, ...accTags]))
}

const selectedTagFilter = ref('')

const allWorkflowTags = computed(() => {
  const counts = new Map<string, { tag: string; count: number }>()
  for (const wf of workflows.value) {
    for (const raw of wf.tags || []) {
      const clean = String(raw || '').trim()
      if (!clean) continue
      const key = clean.toLowerCase()
      const prev = counts.get(key)
      if (prev) prev.count += 1
      else counts.set(key, { tag: clean, count: 1 })
    }
  }
  return Array.from(counts.values()).sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag))
})

const handleRunTagGroup = async () => {
  const key = selectedTagFilter.value.toLowerCase()
  if (!key || batchBusy.value) return
  const token = getAuthToken()
  if (!token) return
  const targets = workflows.value.filter(
    (w) => w.trigger_mode !== 'monitor' && (w.tags || []).some((t) => String(t).toLowerCase() === key)
  )
  if (targets.length === 0) return
  batchBusy.value = true
  try {
    let started = 0
    for (const wf of targets) {
      try {
        await startWorkflowRun(token, wf.id)
        started += 1
      } catch {}
    }
    toast.success(locale.value === 'zh' ? `已触发 #${selectedTagFilter.value} 分组 ${started}/${targets.length} 个任务` : `Triggered ${started}/${targets.length} workflow(s) in #${selectedTagFilter.value}`)
    await loadAll(false)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  } finally {
    batchBusy.value = false
  }
}

const handleToggleTagGroup = async (enable: boolean) => {
  const key = selectedTagFilter.value.toLowerCase()
  if (!key || batchBusy.value) return
  const token = getAuthToken()
  if (!token) return
  const targets = workflows.value.filter(
    (w) => (w.tags || []).some((t) => String(t).toLowerCase() === key)
  )
  if (targets.length === 0) return
  batchBusy.value = true
  try {
    const res = await batchWorkflowAction(token, {
      workflow_ids: targets.map((t) => t.id),
      action: enable ? 'enable' : 'disable',
    })
    toast.success(locale.value === 'zh' ? `已${enable ? '启用' : '暂停'} #${selectedTagFilter.value} 分组 ${res.affected} 个任务` : `${enable ? 'Enabled' : 'Paused'} ${res.affected} workflow(s)`)
    await loadAll(false)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  } finally {
    batchBusy.value = false
  }
}

const handleTemplateCreated = async (created: WorkflowItem) => {
  await loadAll(false)
  const fresh = workflows.value.find((w) => w.id === created.id) || created
  selectWorkflow(fresh, false, true)
}

const showHealModal = ref(false)
const healLoading = ref(false)
const healApplying = ref(false)
const healProposal = ref<WorkflowHealProposal | null>(null)

const handleOpenHeal = async (wf: WorkflowItem) => {
  const token = getAuthToken()
  if (!token) return
  showHealModal.value = true
  healLoading.value = true
  healProposal.value = null
  try {
    healProposal.value = await proposeWorkflowHeal(token, wf.id)
  } catch (e: any) {
    showHealModal.value = false
    toast.error(e?.message || (locale.value === 'zh' ? '生成自愈方案失败' : 'Failed to generate self-heal proposal'))
  } finally {
    healLoading.value = false
  }
}

const handleApplyHeal = async () => {
  const token = getAuthToken()
  if (!token || !healProposal.value || healApplying.value) return
  healApplying.value = true
  try {
    await applyWorkflowHeal(token, healProposal.value.workflow_id, healProposal.value.proposed_steps)
    showHealModal.value = false
    toast.success(locale.value === 'zh' ? '已应用自愈修复并重置失败计数' : 'Applied self-heal fix & reset failure counter')
    await loadAll(false)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '应用修复失败' : 'Failed to apply fix'))
  } finally {
    healApplying.value = false
  }
}

const handleCopyWorkflowRecipe = async (wf: WorkflowItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    const res = await exportWorkflowRecipe(token, wf.id)
    await navigator.clipboard.writeText(res.recipe)
    const note = res.redacted_fields?.length
      ? (locale.value === 'zh' ? `已复制脱敏分享口令（已移除 ${res.redacted_fields.length} 项敏感字段）` : `Copied redacted recipe (${res.redacted_fields.length} field(s) stripped)`)
      : (locale.value === 'zh' ? '已复制分享口令' : 'Recipe copied')
    toast.success(note)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '生成分享口令失败' : 'Failed to export recipe'))
  }
}

watch(searchQuery, (val) => {
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
  if (!val.trim()) {
    debouncedSearchQuery.value = ''
    return
  }
  searchDebounceTimer = setTimeout(() => {
    debouncedSearchQuery.value = val
    searchDebounceTimer = null
  }, 150)
})

const closeMoreMenu = () => {
  moreMenuOpen.value = false
}

const openRowMenuId = ref<string | null>(null)
const selectedWorkflowIds = ref<string[]>([])

const closeRowMenu = () => {
  openRowMenuId.value = null
}

const toggleRowMenu = (wfId: string) => {
  openRowMenuId.value = openRowMenuId.value === wfId ? null : wfId
}

const toggleWorkflowSelection = (wfId: string) => {
  const idx = selectedWorkflowIds.value.indexOf(wfId)
  if (idx >= 0) {
    selectedWorkflowIds.value.splice(idx, 1)
  } else {
    selectedWorkflowIds.value.push(wfId)
  }
}

const allFilteredSelected = computed(
  () =>
    filteredWorkflows.value.length > 0 &&
    filteredWorkflows.value.every((wf) => selectedWorkflowIds.value.includes(wf.id))
)

const toggleSelectAllFiltered = () => {
  if (allFilteredSelected.value) {
    const visibleSet = new Set(filteredWorkflows.value.map((w) => w.id))
    selectedWorkflowIds.value = selectedWorkflowIds.value.filter((id) => !visibleSet.has(id))
  } else {
    const set = new Set([...selectedWorkflowIds.value, ...filteredWorkflows.value.map((w) => w.id)])
    selectedWorkflowIds.value = Array.from(set)
  }
}

const clearWorkflowSelection = () => {
  selectedWorkflowIds.value = []
}

const handleBatchSelectedAction = async (action: 'run' | 'enable' | 'disable' | 'delete') => {
  const ids = [...selectedWorkflowIds.value]
  if (ids.length === 0 || batchBusy.value) return
  const token = getAuthToken()
  if (!token) return
  if (action === 'delete') {
    const ok = await ask({
      title: locale.value === 'zh' ? `确认删除 ${ids.length} 个工作流？` : `Delete ${ids.length} workflow(s)?`,
      message: locale.value === 'zh' ? '删除后不可恢复。' : 'This action cannot be undone.',
      confirmText: locale.value === 'zh' ? '确认删除' : 'Delete',
      danger: true,
    })
    if (!ok) return
  }
  batchBusy.value = true
  try {
    if (action === 'run') {
      let started = 0
      for (const id of ids) {
        const wf = workflows.value.find((w) => w.id === id)
        if (!wf || wf.trigger_mode === 'monitor' || isWorkflowRunning(wf)) continue
        try {
          await startWorkflowRun(token, id)
          started += 1
        } catch {}
      }
      toast.success(
        locale.value === 'zh' ? `已触发 ${started} 个工作流进入调度` : `Queued ${started} workflow(s)`
      )
      clearWorkflowSelection()
      await loadAll(false)
    } else {
      await batchWorkflowAction(token, { workflow_ids: ids, action })
      toast.success(
        locale.value === 'zh'
          ? action === 'enable'
            ? `已启用 ${ids.length} 个工作流`
            : action === 'disable'
              ? `已暂停 ${ids.length} 个工作流`
              : `已删除 ${ids.length} 个工作流`
          : `Updated ${ids.length} workflow(s)`
      )
      clearWorkflowSelection()
      await loadAll(false)
    }
  } catch (e: any) {
    toast.error(e?.message || 'Batch action failed')
  } finally {
    batchBusy.value = false
  }
}

const kpiStats = computed(() => {
  const pool = workflows.value
  const ranToday = pool.filter((w) => isRanToday(w))
  const okToday = ranToday.filter((w) => w.last_run?.success).length
  const successRate = ranToday.length > 0 ? Math.round((okToday / ranToday.length) * 100) : null

  let soonestAt: string | null = null
  let soonestName = ''
  let soonestMs = Infinity
  for (const wf of pool) {
    if (wf.enabled === false || !wf.next_run_at) continue
    const norm = /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(wf.next_run_at)
      ? wf.next_run_at.replace(' ', 'T')
      : wf.next_run_at
    const ms = new Date(norm).getTime()
    if (!Number.isNaN(ms) && ms > Date.now() - 60_000 && ms < soonestMs) {
      soonestMs = ms
      soonestAt = wf.next_run_at
      soonestName = wf.name
    }
  }

  return {
    ranTodayCount: ranToday.length,
    okToday,
    successRate,
    soonestAt,
    soonestName,
  }
})

const handleDocumentPointerDown = (e: PointerEvent) => {
  const target = e.target as HTMLElement | null
  if (moreMenuOpen.value && moreMenuRef.value && target && !moreMenuRef.value.contains(target)) {
    moreMenuOpen.value = false
  }
  if (openRowMenuId.value && target && !target.closest('[data-row-menu]')) {
    openRowMenuId.value = null
  }
}

const syncAccountFilterFromRoute = () => {
  const qAcc = typeof route.query.account === 'string' ? route.query.account.trim() : ''
  accountFilter.value = qAcc
  if (qAcc) {
    viewMode.value = 'overview'
  }
}

const clearAccountFilter = () => {
  accountFilter.value = ''
  if (route.query.account !== undefined) {
    router.replace({ path: '/tasks', query: { ...route.query, account: undefined } })
  }
}

// View Mode: Default to 'overview' (Workflow List), switch to 'editor' when editing or creating
const viewMode = ref<'overview' | 'editor'>('overview')

// Active Canvas Workflow
const selectedId = ref<string | null>(null)
const isCreatingNew = ref(false)
const draftOverride = ref<WorkflowItem | null>(null)
const creatingCategory = ref<WorkflowCategory>('scheduled')
const newSessionSeq = ref(0)
const openAiOnNextMount = ref(false)
const canvasDirty = ref(false)

const confirmDiscardIfDirty = async (): Promise<boolean> => {
  if (!canvasDirty.value) return true
  return await ask({
    title: locale.value === 'zh' ? '放弃未保存的更改？' : 'Discard unsaved changes?',
    message:
      locale.value === 'zh'
        ? '当前工作流还有未保存的修改，切换或新建后这些改动将会丢失。'
        : 'You have unsaved workflow changes. Continuing will discard them.',
    confirmText: locale.value === 'zh' ? '放弃并继续' : 'Discard',
    cancelText: locale.value === 'zh' ? '留在此页' : 'Stay',
    danger: true,
  })
}

watch(
  () => route.query.wf,
  (wfId) => {
    if (typeof wfId === 'string' && wfId) {
      const target = workflows.value.find((w) => w.id === wfId)
      if (target) {
        selectWorkflow(target)
      }
      router.replace({ path: '/tasks', query: { ...route.query, wf: undefined } })
    }
  }
)

watch(
  () => route.query.account,
  () => {
    syncAccountFilterFromRoute()
  }
)

watch(
  () => route.query.action,
  (act) => {
    if (act === 'ai') {
      startNewCanvasTask(true)
      router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
    } else if (act === 'new') {
      startNewCanvasTask(false)
      router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
    } else if (act === 'timeline') {
      showScheduleTimelineModal.value = true
      router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
    }
  }
)

// Bottom-Right Floating History & Live Log Drawer
const logDrawerOpen = ref(false)
const drawerMode = ref<'logs' | 'check'>('logs')
const logErrorsOnly = ref(false)
const logAccountFilter = ref('')
const liveStatus = ref<WorkflowRunStatus | null>(null)
const liveLogs = ref<string[]>([])
const recentHistoryLogs = ref<TaskHistoryLog[]>([])
const loadingRecentLogs = ref(false)
const isDebugging = ref(false)
const importFileInputRef = ref<HTMLInputElement | null>(null)
const staggering = ref(false)
const checkingHealth = ref(false)
const healthReport = ref<WorkflowHealthReport | null>(null)
const diagnosisReport = ref<WorkflowDiagnosisReport | null>(null)
const dryRunResult = ref<WorkflowDryRunResult | null>(null)
const runningDryRun = ref(false)
const applyingPatchId = ref<string | null>(null)
let pollTimer: ReturnType<typeof setInterval> | null = null
let liveWs: WebSocket | null = null
let isUnmounted = false

const hasFailedAccountsToRetry = computed(() => {
  if (isDebugging.value || !selectedWorkflow.value) return false
  const liveFail = Number(liveStatus.value?.failed_count || 0)
  const lastFail = Number(selectedWorkflow.value.last_run?.failed_count || 0)
  return liveFail > 0 || lastFail > 0
})

const focusStepSignal = ref<{ stepId: string; seq: number } | null>(null)

const focusFailedStep = (closeDrawer = false) => {
  const sid = liveStatus.value?.failed_step_id
  if (!sid) return
  focusStepSignal.value = { stepId: sid, seq: Date.now() }
  if (closeDrawer) logDrawerOpen.value = false
}

const runProgress = computed(() => {
  const total = Number(liveStatus.value?.total_accounts || 0)
  const ok = Number(liveStatus.value?.success_count || 0)
  const fail = Number(liveStatus.value?.failed_count || 0)
  const done = Math.min(total, ok + fail)
  const percent = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0
  return { total, ok, fail, done, percent }
})

// Full History Logs Modal
const showLogsModal = ref(false)
const logsWorkflow = ref<WorkflowItem | null>(null)

const selectedWorkflow = computed<WorkflowItem | null>(() => {
  if (isCreatingNew.value || !selectedId.value) return null
  return workflows.value.find((w) => w.id === selectedId.value) || null
})

const activeEditorWorkflow = computed<WorkflowItem | null>(() => {
  if (draftOverride.value) return draftOverride.value
  if (isCreatingNew.value) return null
  return selectedWorkflow.value
})

const editorKey = computed(() => {
  if (draftOverride.value) return `draft_${newSessionSeq.value}`
  if (isCreatingNew.value) return `new_${newSessionSeq.value}`
  return selectedId.value || `blank_${newSessionSeq.value}`
})

const failedWorkflowsCount = computed(() =>
  workflows.value.filter(
    (wf) => Boolean(wf.last_run && !wf.last_run.success && wf.last_run.state !== 'running' && wf.last_run.state !== 'cancelled')
  ).length
)

const enabledWorkflowsCount = computed(() =>
  workflows.value.filter((wf) => wf.enabled !== false).length
)

const hasAnyEnabledWorkflow = computed(() =>
  workflows.value.some((wf) => wf.trigger_mode !== 'manual' && wf.enabled !== false)
)

const hasAnyScheduledWorkflow = computed(() =>
  workflows.value.some((wf) => wf.trigger_mode !== 'manual')
)

const filteredWorkflows = computed(() => {
  const q = debouncedSearchQuery.value.trim().toLowerCase()
  const accNeedle = accountFilter.value.trim()
  const list = workflows.value.filter((wf) => {
    if (accNeedle) {
      const bound = Array.isArray(wf.account_names) ? wf.account_names : []
      const matchesAcc = bound.length === 0 || bound.includes('*') || bound.includes(accNeedle)
      if (!matchesAcc) return false
    }
    if (taskStatusFilter.value === 'enabled' && wf.enabled === false) return false
    if (taskStatusFilter.value === 'paused' && wf.enabled !== false) return false
    if (
      taskStatusFilter.value === 'failed' &&
      !(wf.last_run && !wf.last_run.success && wf.last_run.state !== 'running' && wf.last_run.state !== 'cancelled')
    ) {
      return false
    }
    if (triggerFilter.value === 'scheduled' && !['daily', 'range', 'interval'].includes(wf.trigger_mode || '')) {
      return false
    }
    if (triggerFilter.value === 'monitor' && wf.trigger_mode !== 'monitor') return false
    if (triggerFilter.value === 'manual' && wf.trigger_mode !== 'manual') return false
    if (selectedTagFilter.value) {
      const tk = selectedTagFilter.value.toLowerCase()
      if (!(wf.tags || []).some((t) => String(t).toLowerCase() === tk)) return false
    }
    if (!q) return true
    const targets = collectWorkflowTargets(wf).join(' ').toLowerCase()
    const tagText = (wf.tags || []).join(' ').toLowerCase()
    return (
      (wf.name || '').toLowerCase().includes(q) ||
      targets.includes(q) ||
      tagText.includes(q) ||
      (wf.monitor_config?.keywords || '').toLowerCase().includes(q)
    )
  })
  const parseNextMs = (wf: WorkflowItem): number => {
    if (wf.enabled === false || !wf.next_run_at) return Number.MAX_SAFE_INTEGER
    const norm = /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(wf.next_run_at)
      ? wf.next_run_at.replace(' ', 'T')
      : wf.next_run_at
    const ms = new Date(norm).getTime()
    return Number.isNaN(ms) ? Number.MAX_SAFE_INTEGER : ms
  }
  const isFailedRow = (wf: WorkflowItem): number =>
    wf.last_run && !wf.last_run.success && wf.last_run.state !== 'running' && wf.last_run.state !== 'cancelled' ? 0 : 1
  return [...list].sort((a, b) => {
    if (sortBy.value === 'default' && Boolean(a.pinned) !== Boolean(b.pinned)) {
      return a.pinned ? -1 : 1
    }
    if (sortBy.value === 'next_run') {
      const diff = parseNextMs(a) - parseNextMs(b)
      if (diff !== 0) return diff
    } else if (sortBy.value === 'failed_first') {
      const diff = isFailedRow(a) - isFailedRow(b)
      if (diff !== 0) return diff
    } else if (sortBy.value === 'name') {
      return (a.name || '').localeCompare(b.name || '', locale.value === 'zh' ? 'zh-CN' : 'en')
    }
    return (b.updated_at || '').localeCompare(a.updated_at || '')
  })
})

const optimisticRunState = ref<Record<string, { state: 'queued' | 'running'; queue_position: number; ts: number }>>({})
const optimisticStoppedAt = ref<Record<string, number>>({})
const pendingRunIds = ref<Record<string, boolean>>({})
const pendingStopIds = ref<Record<string, boolean>>({})
const batchRunningAll = ref(false)
const prevActiveSnapshot = ref<Record<string, boolean>>({})

const getWorkflowActiveState = (wf: WorkflowItem): 'queued' | 'running' | null => {
  if (optimisticStoppedAt.value[wf.id]) return null
  const opt = optimisticRunState.value[wf.id]
  if (opt && pendingRunIds.value[wf.id]) return opt.state
  if (wf.last_run?.state === 'queued') return 'queued'
  if (wf.is_running || wf.last_run?.state === 'running') return 'running'
  if (isDebugging.value && selectedId.value === wf.id) {
    return liveStatus.value?.state === 'queued' ? 'queued' : 'running'
  }
  return opt ? opt.state : null
}

const isWorkflowRunning = (wf: WorkflowItem): boolean => getWorkflowActiveState(wf) !== null
const isWorkflowQueued = (wf: WorkflowItem): boolean => getWorkflowActiveState(wf) === 'queued'
const getWorkflowQueuePos = (wf: WorkflowItem): number => {
  if (optimisticStoppedAt.value[wf.id]) return 0
  const opt = optimisticRunState.value[wf.id]
  if (opt && pendingRunIds.value[wf.id]) return opt.queue_position
  const serverPos = Number(wf.queue_position ?? wf.last_run?.queue_position ?? 0)
  if (serverPos > 0) return serverPos
  return opt?.queue_position || 0
}

const runningWorkflowCount = computed(
  () => workflows.value.filter((wf) => getWorkflowActiveState(wf) === 'running').length,
)
const queuedWorkflowCount = computed(
  () => workflows.value.filter((wf) => getWorkflowActiveState(wf) === 'queued').length,
)
const activeWorkflowCount = computed(() => runningWorkflowCount.value + queuedWorkflowCount.value)
const runnableWorkflows = computed(() =>
  filteredWorkflows.value.filter((wf) => wf.trigger_mode !== 'monitor' && !isWorkflowRunning(wf)),
)

const drawerAccountOptions = computed<string[]>(() => {
  const set = new Set<string>()
  for (const r of liveStatus.value?.account_results || []) {
    if (r?.account_name) set.add(String(r.account_name))
  }
  for (const item of recentHistoryLogs.value) {
    if (item?.account_name) set.add(String(item.account_name))
  }
  for (const line of liveLogs.value) {
    const m = line.match(/\]\s+\[([^\]]+)\]\s/)
    if (m && m[1] && !/^\d+\/\d+$/.test(m[1]) && m[1] !== 'ERROR') {
      set.add(m[1])
    }
  }
  return Array.from(set).sort()
})

const isLogErrorLine = (line: string): boolean => {
  return (
    line.includes('ERROR') ||
    line.includes('FAILED') ||
    line.includes('失败') ||
    line.includes('超时') ||
    line.includes('异常') ||
    line.includes('报错')
  )
}

const filteredLiveLogs = computed(() => {
  return liveLogs.value.filter((line) => {
    if (logErrorsOnly.value && !isLogErrorLine(line)) return false
    if (logAccountFilter.value) {
      const needle = logAccountFilter.value
      if (!line.includes(`[${needle}]`) && !line.includes(`账号 ${needle}`) && !line.includes(`${needle}:`)) {
        return false
      }
    }
    return true
  })
})

const filteredRecentHistoryLogs = computed(() => {
  return recentHistoryLogs.value.filter((item) => {
    if (logErrorsOnly.value && item.success) return false
    if (logAccountFilter.value && item.account_name !== logAccountFilter.value) return false
    return true
  })
})

const formatListTime = (wf: WorkflowItem): string => {
  if (wf.trigger_mode === 'monitor') return locale.value === 'zh' ? '监控' : 'Monitor'
  if (wf.trigger_mode === 'daily') return wf.schedule_time || '08:00'
  if (wf.trigger_mode === 'range') return wf.range_start || '08:00'
  if (wf.trigger_mode === 'interval') return `${wf.interval_minutes || 60}m`
  return locale.value === 'zh' ? '手动' : 'Manual'
}

const formatDuration = (ms?: number | null): string => {
  if (!ms || ms <= 0) return ''
  if (ms < 1000) return `${ms}ms`
  const sec = ms / 1000
  return sec < 60 ? `${sec.toFixed(1)}s` : `${Math.floor(sec / 60)}m${Math.round(sec % 60)}s`
}

const formatCooldownClock = (iso?: string | null): string => {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${hh}:${mm}`
}

const hasWorkflowStatusCapsules = (wf: WorkflowItem): boolean =>
  Boolean(
    wf.snipe_enabled ||
      (wf.max_accounts_per_run && wf.max_accounts_per_run > 0) ||
      (wf.referral_mode && wf.referral_mode !== 'off') ||
      (wf.next_cooldown_at && formatCooldownClock(wf.next_cooldown_at))
  )

const isRanToday = (wf: WorkflowItem): boolean => {
  const ts = wf.last_run?.finished_at || wf.last_run?.started_at
  if (!ts) return false
  const d = new Date(ts)
  if (Number.isNaN(d.getTime())) return false
  const now = new Date()
  return (
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  )
}

const getRowDotClass = (wf: WorkflowItem) => {
  const st = getWorkflowActiveState(wf)
  if (st === 'queued') return 'bg-amber-400 animate-pulse'
  if (st === 'running') return 'bg-emerald-400 animate-pulse'
  if (wf.enabled === false && wf.trigger_mode !== 'manual') return 'bg-slate-500'
  if (wf.last_run?.success) return 'bg-emerald-400'
  if (wf.last_run && wf.last_run.state !== 'cancelled') return 'bg-rose-400'
  return 'bg-amber-400'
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

const stopPolling = () => {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  if (liveWs) {
    try {
      liveWs.onopen = null
      liveWs.onclose = null
      liveWs.onerror = null
      liveWs.onmessage = null
      liveWs.close()
    } catch {}
    liveWs = null
  }
}

const loadWorkflowDrawerLogs = async (wfId: string) => {
  const token = getAuthToken()
  if (!token || !wfId) return
  try {
    const st = await getWorkflowRunStatus(token, wfId).catch(() => null)
    liveStatus.value = st
    if (st && Array.isArray(st.logs) && st.logs.length > 0) {
      liveLogs.value = st.logs.slice(-60)
    }
    if (st && (st.state === 'running' || st.state === 'queued')) {
      isDebugging.value = true
      startLivePolling(wfId)
      return
    }
    isDebugging.value = false
    if (!liveLogs.value.length) {
      const hist = await getWorkflowHistory(token, wfId, 1).catch(() => [])
      if (Array.isArray(hist) && hist.length > 0) {
        const latest = hist[0]
        const lines: string[] = [
          `[${(latest.finished_at || latest.started_at || '').replace('T', ' ').slice(0, 19)}] ${latest.success ? 'SUCCESS' : 'FAILED'} (${latest.success_count}/${latest.total_accounts})`,
        ]
        for (const r of latest.account_results || []) {
          lines.push(` • ${r.account_name}: ${r.extracted || r.error || r.status}`)
        }
        liveLogs.value = lines
      }
    }
  } catch {}
}

const notifyOverviewRunDone = (wfId: string, state?: string, success?: boolean | null) => {
  if (viewMode.value !== 'overview') return
  const wfName = workflows.value.find((w) => w.id === wfId)?.name || wfId
  if (state === 'cancelled') {
    toast.info(locale.value === 'zh' ? `已停止「${wfName}」` : `Stopped "${wfName}"`)
  } else if (success) {
    toast.success(locale.value === 'zh' ? `「${wfName}」执行成功` : `"${wfName}" succeeded`)
  } else {
    toast.error(locale.value === 'zh' ? `「${wfName}」执行异常，请在日志页查看详情` : `"${wfName}" failed`)
  }
}

const startHttpFallbackPolling = (wfId: string) => {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    const token = getAuthToken()
    if (isUnmounted || !token || selectedId.value !== wfId) {
      stopPolling()
      return
    }
    try {
      const st = await getWorkflowRunStatus(token, wfId)
      if (isUnmounted || selectedId.value !== wfId) {
        stopPolling()
        return
      }
      liveStatus.value = st
      if (Array.isArray(st.logs) && st.logs.length > 0) {
        liveLogs.value = st.logs.slice(-80)
      }
      if (st.state !== 'running' && st.state !== 'queued') {
        stopPolling()
        isDebugging.value = false
        await loadAll(false)
        if (!isUnmounted) {
          notifyOverviewRunDone(wfId, st.state, st.success)
          window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
        }
      }
    } catch {
      stopPolling()
      if (!isUnmounted) isDebugging.value = false
    }
  }, 1200)
}

const startLivePolling = (wfId: string) => {
  stopPolling()
  const token = getAuthToken()
  if (!token) return

  // Prefer real-time WebSocket stream with first-frame auth (zero JWT in URL); auto-fallback to HTTP polling
  if (typeof WebSocket !== 'undefined') {
    try {
      const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      const wsUrl = `${wsProto}//${window.location.host}/api/workflows/ws/${encodeURIComponent(wfId)}`
      const ws = new WebSocket(wsUrl)
      liveWs = ws

      ws.onopen = () => {
        try {
          ws.send(JSON.stringify({ type: 'auth', token }))
        } catch {
          startHttpFallbackPolling(wfId)
        }
      }

      ws.onmessage = async (event) => {
        if (isUnmounted || selectedId.value !== wfId) {
          stopPolling()
          return
        }
        try {
          const msg = JSON.parse(String(event.data || '{}'))
          if (msg.type === 'update') {
            if (Array.isArray(msg.logs) && msg.logs.length > 0) {
              liveLogs.value = [...liveLogs.value, ...msg.logs].slice(-80)
            }
            liveStatus.value = {
              ...(liveStatus.value || ({} as WorkflowRunStatus)),
              state: msg.state,
              queue_position: msg.queue_position ?? liveStatus.value?.queue_position ?? 0,
              success: msg.success,
              total_accounts: msg.total_accounts,
              success_count: msg.success_count,
              failed_count: msg.failed_count,
              duration_ms: msg.duration_ms ?? liveStatus.value?.duration_ms ?? null,
              current_step_id: msg.current_step_id ?? null,
              failed_step_id: msg.failed_step_id ?? liveStatus.value?.failed_step_id ?? null,
              completed_step_ids: Array.isArray(msg.completed_step_ids)
                ? msg.completed_step_ids
                : liveStatus.value?.completed_step_ids || [],
              account_results: msg.account_results,
            } as WorkflowRunStatus
            if (!msg.is_running) {
              isDebugging.value = false
            }
          } else if (msg.type === 'done') {
            if (liveStatus.value) {
              liveStatus.value = {
                ...liveStatus.value,
                state: msg.state || liveStatus.value.state,
                success: msg.success ?? liveStatus.value.success,
                duration_ms: msg.duration_ms ?? liveStatus.value.duration_ms ?? null,
                current_step_id: null,
                failed_step_id: msg.failed_step_id ?? liveStatus.value.failed_step_id ?? null,
                completed_step_ids: Array.isArray(msg.completed_step_ids)
                  ? msg.completed_step_ids
                  : liveStatus.value.completed_step_ids || [],
              }
            }
            stopPolling()
            isDebugging.value = false
            await loadAll(false)
            notifyOverviewRunDone(wfId, msg.state, msg.success)
            window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
          }
        } catch {}
      }

      ws.onerror = () => {
        if (liveWs === ws) liveWs = null
        if (!isUnmounted && isDebugging.value && selectedId.value === wfId) {
          startHttpFallbackPolling(wfId)
        }
      }

      ws.onclose = () => {
        if (liveWs === ws) liveWs = null
        if (!isUnmounted && isDebugging.value && selectedId.value === wfId) {
          startHttpFallbackPolling(wfId)
        }
      }
      return
    } catch {
      // Fallback below
    }
  }
  startHttpFallbackPolling(wfId)
}

const backToOverview = async (skipDirtyGuard = false) => {
  if (viewMode.value === 'editor' && !skipDirtyGuard && !(await confirmDiscardIfDirty())) {
    return
  }
  canvasDirty.value = false
  viewMode.value = 'overview'
}

const selectWorkflow = async (wf: WorkflowItem, skipDirtyGuard = false, enterEditor = true) => {
  if (viewMode.value === 'editor' && !isCreatingNew.value && selectedId.value === wf.id) {
    return
  }
  if (viewMode.value === 'editor' && !skipDirtyGuard && !(await confirmDiscardIfDirty())) {
    return
  }
  stopPolling()
  draftOverride.value = null
  isCreatingNew.value = false
  openAiOnNextMount.value = false
  canvasDirty.value = false
  selectedId.value = wf.id
  liveLogs.value = []
  liveStatus.value = null
  isDebugging.value = Boolean(wf.is_running)
  if (enterEditor) {
    viewMode.value = 'editor'
  }
  loadWorkflowDrawerLogs(wf.id)
}

const startNewCanvasTask = async (openAi = false, skipDirtyGuard = false) => {
  if (viewMode.value === 'editor' && !skipDirtyGuard && !(await confirmDiscardIfDirty())) {
    return
  }
  stopPolling()
  draftOverride.value = null
  isCreatingNew.value = true
  selectedId.value = null
  creatingCategory.value = 'scheduled'
  openAiOnNextMount.value = openAi
  canvasDirty.value = false
  newSessionSeq.value += 1
  liveLogs.value = []
  liveStatus.value = null
  isDebugging.value = false
  logDrawerOpen.value = false
  viewMode.value = 'editor'
}

const handleCanvasSaved = async (saved: WorkflowItem, runDebugAfter: boolean, testAccounts?: string[]) => {
  draftOverride.value = null
  isCreatingNew.value = false
  openAiOnNextMount.value = false
  canvasDirty.value = false
  selectedId.value = saved.id
  await loadAll(false)

  if (runDebugAfter) {
    if (saved.trigger_mode === 'monitor') {
      toast.success(locale.value === 'zh' ? '监控规则已保存并启用' : 'Monitor rule saved')
      return
    }
    const token = getAuthToken()
    if (!token) return
    drawerMode.value = 'logs'
    logDrawerOpen.value = true
    isDebugging.value = true
    liveLogs.value = [
      `[${new Date().toTimeString().slice(0, 8)}] ${
        locale.value === 'zh' ? `启动调试运行：${saved.name}...` : `Starting debug run: ${saved.name}...`
      }`,
    ]
    try {
      await startWorkflowRun(token, saved.id, testAccounts)
      startLivePolling(saved.id)
    } catch (e: any) {
      isDebugging.value = false
      liveLogs.value.push(`[ERROR] ${e?.message || (locale.value === 'zh' ? '触发失败' : 'Trigger failed')}`)
      toast.error(e?.message || (locale.value === 'zh' ? '触发调试运行失败' : 'Debug run failed'))
    }
  }
}

const handleStopDebug = async () => {
  const wf = selectedWorkflow.value
  if (!wf) return
  const token = getAuthToken()
  if (!token) return
  try {
    await stopWorkflowRun(token, wf.id)
    toast.info(locale.value === 'zh' ? '已发送停止指令' : 'Stop requested')
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '停止失败' : 'Stop failed'))
  }
}

const handleRetryFailedAccounts = async () => {
  const wf = selectedWorkflow.value
  if (!wf || isDebugging.value) return
  const token = getAuthToken()
  if (!token) return
  drawerMode.value = 'logs'
  logDrawerOpen.value = true
  isDebugging.value = true
  liveLogs.value = [
    `[${new Date().toTimeString().slice(0, 8)}] ${
      locale.value === 'zh' ? `仅重试失败账号：${wf.name}...` : `Retrying failed accounts: ${wf.name}...`
    }`,
  ]
  try {
    await retryFailedWorkflowAccounts(token, wf.id)
    startLivePolling(wf.id)
  } catch (e: any) {
    isDebugging.value = false
    liveLogs.value.push(`[ERROR] ${e?.message || (locale.value === 'zh' ? '重试失败' : 'Retry failed')}`)
    toast.error(e?.message || (locale.value === 'zh' ? '重试失败账号出错' : 'Retry failed'))
  }
}

const triggerImportWorkflowFile = () => {
  importFileInputRef.value?.click()
}

const handleImportWorkflowFile = async (e: Event) => {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (file.size > 512 * 1024) {
    toast.error(locale.value === 'zh' ? '工作流文件不能超过 512KB' : 'File exceeds 512KB')
    return
  }
  const token = getAuthToken()
  if (!token) return
  try {
    const text = await file.text()
    const parsed = JSON.parse(text)
    const list = Array.isArray(parsed)
      ? parsed
      : Array.isArray(parsed?.workflows)
        ? parsed.workflows
        : parsed && typeof parsed === 'object'
          ? [parsed]
          : []
    if (!list.length) {
      toast.error(locale.value === 'zh' ? '文件中未找到有效的工作流配置' : 'No valid workflow found')
      return
    }
    const res = await importWorkflowsBatch(token, { workflows: list, conflict_mode: 'rename' })
    toast.success(
      locale.value === 'zh'
        ? `已导入 ${res.imported} 个工作流`
        : `Imported ${res.imported} workflow(s)`
    )
    await loadAll(false)
    if (res.created_ids?.length) {
      const created = workflows.value.find((w) => w.id === res.created_ids[0])
      if (created) selectWorkflow(created, true)
    }
  } catch (err: any) {
    toast.error(err?.message || (locale.value === 'zh' ? '导入失败，请检查 JSON 格式' : 'Import failed'))
  }
}

const togglingEnabledIds = ref<Record<string, boolean>>({})
const handleToggleEnabled = async (wf: WorkflowItem) => {
  const token = getAuthToken()
  if (!token || togglingEnabledIds.value[wf.id]) return
  const prevEnabled = wf.enabled
  const nextEnabled = wf.enabled === false
  togglingEnabledIds.value = { ...togglingEnabledIds.value, [wf.id]: true }
  wf.enabled = nextEnabled
  try {
    await updateWorkflow(token, wf.id, { enabled: nextEnabled })
    toast.success(
      nextEnabled
        ? locale.value === 'zh' ? `已启用「${wf.name}」` : `Enabled "${wf.name}"`
        : locale.value === 'zh' ? `已暂停「${wf.name}」` : `Paused "${wf.name}"`
    )
  } catch (e: any) {
    wf.enabled = prevEnabled
    toast.error(e?.message || 'Update failed')
  } finally {
    const copy = { ...togglingEnabledIds.value }
    delete copy[wf.id]
    togglingEnabledIds.value = copy
  }
}

const handleTogglePinned = async (wf: WorkflowItem) => {
  const token = getAuthToken()
  if (!token) return
  const nextPinned = !wf.pinned
  try {
    await updateWorkflow(token, wf.id, { pinned: nextPinned })
    wf.pinned = nextPinned
    toast.success(
      nextPinned
        ? locale.value === 'zh' ? `已置顶「${wf.name}」` : `Pinned "${wf.name}"`
        : locale.value === 'zh' ? `已取消置顶「${wf.name}」` : `Unpinned "${wf.name}"`
    )
  } catch (e: any) {
    toast.error(e?.message || 'Update failed')
  }
}

const handleQuickRun = async (wf: WorkflowItem) => {
  if (wf.trigger_mode === 'monitor') {
    toast.info(locale.value === 'zh' ? '监控规则会自动监听消息，无需手动运行' : 'Monitor rules listen automatically')
    return
  }
  const token = getAuthToken()
  if (!token || pendingRunIds.value[wf.id]) return
  if (isWorkflowRunning(wf)) {
    toast.info(locale.value === 'zh' ? `「${wf.name}」已在队列或运行中` : `"${wf.name}" is already active`)
    return
  }

  const now = Date.now()
  if (optimisticStoppedAt.value[wf.id]) {
    const nextStopped = { ...optimisticStoppedAt.value }
    delete nextStopped[wf.id]
    optimisticStoppedAt.value = nextStopped
  }
  const predictedQueued = runningWorkflowCount.value >= 2
  const predictedPos = predictedQueued ? queuedWorkflowCount.value + 1 : 0
  pendingRunIds.value = { ...pendingRunIds.value, [wf.id]: true }
  optimisticRunState.value = {
    ...optimisticRunState.value,
    [wf.id]: {
      state: predictedQueued ? 'queued' : 'running',
      queue_position: predictedPos,
      ts: now,
    },
  }

  if (viewMode.value === 'editor') {
    await selectWorkflow(wf, false, true)
    if (selectedId.value !== wf.id) {
      const nextPending = { ...pendingRunIds.value }
      delete nextPending[wf.id]
      pendingRunIds.value = nextPending
      return
    }
    drawerMode.value = 'logs'
    logDrawerOpen.value = true
    isDebugging.value = true
    liveLogs.value = [
      `[${new Date().toTimeString().slice(0, 8)}] ${
        locale.value === 'zh' ? `启动运行：${wf.name}...` : `Starting run: ${wf.name}...`
      }`,
    ]
  }

  try {
    const res = await startWorkflowRun(token, wf.id)
    // Skip applying response if user already clicked Stop while start request was in flight
    if (!optimisticStoppedAt.value[wf.id]) {
      const state = res?.state === 'queued' ? 'queued' : 'running'
      const qpos = Number(res?.queue_position || 0)
      optimisticRunState.value = {
        ...optimisticRunState.value,
        [wf.id]: { state, queue_position: qpos, ts: Date.now() },
      }
      if (viewMode.value === 'overview') {
        if (state === 'queued') {
          toast.info(
            locale.value === 'zh'
              ? `「${wf.name}」已加入自动调度队列${qpos > 0 ? ` (#${qpos})` : ''}`
              : `"${wf.name}" queued${qpos > 0 ? ` (#${qpos})` : ''}`,
          )
        } else {
          toast.success(locale.value === 'zh' ? `已启动「${wf.name}」` : `Started "${wf.name}"`)
        }
        scheduleOverviewFastPoll()
      } else {
        startLivePolling(wf.id)
      }
    }
  } catch (e: any) {
    const copy = { ...optimisticRunState.value }
    delete copy[wf.id]
    optimisticRunState.value = copy
    if (viewMode.value === 'editor') {
      isDebugging.value = false
      liveLogs.value.push(`[ERROR] ${e?.message || (locale.value === 'zh' ? '触发失败' : 'Trigger failed')}`)
    }
    toast.error(e?.message || (locale.value === 'zh' ? '触发运行失败' : 'Run failed'))
  } finally {
    const nextPending = { ...pendingRunIds.value }
    delete nextPending[wf.id]
    pendingRunIds.value = nextPending
  }
}

const handleRunAllVisible = async () => {
  const token = getAuthToken()
  if (!token || batchRunningAll.value) return
  const targets = runnableWorkflows.value
  if (targets.length === 0) {
    toast.info(locale.value === 'zh' ? '当前没有可启动的工作流' : 'No runnable workflows')
    return
  }
  batchRunningAll.value = true
  let started = 0
  let queued = 0
  let failed = 0
  const now = Date.now()
  const baseRunning = runningWorkflowCount.value
  const baseQueued = queuedWorkflowCount.value
  const nextOpt = { ...optimisticRunState.value }
  const nextPending = { ...pendingRunIds.value }
  const nextStopped = { ...optimisticStoppedAt.value }

  targets.forEach((wf, idx) => {
    delete nextStopped[wf.id]
    nextPending[wf.id] = true
    const totalBefore = baseRunning + idx
    const isQ = totalBefore >= 2
    nextOpt[wf.id] = {
      state: isQ ? 'queued' : 'running',
      queue_position: isQ ? baseQueued + Math.max(1, totalBefore - 1) : 0,
      ts: now,
    }
  })
  optimisticStoppedAt.value = nextStopped
  pendingRunIds.value = nextPending
  optimisticRunState.value = nextOpt

  try {
    const BATCH_SIZE = 4
    for (let i = 0; i < targets.length; i += BATCH_SIZE) {
      const slice = targets.slice(i, i + BATCH_SIZE)
      await Promise.allSettled(
        slice.map(async (wf) => {
          try {
            const res = await startWorkflowRun(token, wf.id)
            if (!optimisticStoppedAt.value[wf.id]) {
              const state = res?.state === 'queued' ? 'queued' : 'running'
              const qpos = Number(res?.queue_position || 0)
              optimisticRunState.value = {
                ...optimisticRunState.value,
                [wf.id]: { state, queue_position: qpos, ts: Date.now() },
              }
              if (state === 'queued') queued += 1
              else started += 1
            }
          } catch {
            failed += 1
            const copy = { ...optimisticRunState.value }
            delete copy[wf.id]
            optimisticRunState.value = copy
          } finally {
            const p = { ...pendingRunIds.value }
            delete p[wf.id]
            pendingRunIds.value = p
          }
        })
      )
    }
    scheduleOverviewFastPoll()
    if (locale.value === 'zh') {
      toast.success(
        `已自动调度 ${started + queued} 个工作流（执行 ${started}，排队 ${queued}${failed ? `，失败 ${failed}` : ''}）`,
      )
    } else {
      toast.success(
        `Scheduled ${started + queued} workflow(s) (${started} running, ${queued} queued${failed ? `, ${failed} failed` : ''})`,
      )
    }
  } finally {
    batchRunningAll.value = false
  }
}

const handleStopAllActive = async () => {
  const token = getAuthToken()
  if (!token) return
  const active = workflows.value.filter((wf) => isWorkflowRunning(wf))
  if (active.length === 0) return
  const now = Date.now()
  const nextStopped = { ...optimisticStoppedAt.value }
  const nextPendingStop = { ...pendingStopIds.value }
  for (const wf of active) {
    nextStopped[wf.id] = now
    nextPendingStop[wf.id] = true
  }
  optimisticStoppedAt.value = nextStopped
  pendingStopIds.value = nextPendingStop
  optimisticRunState.value = {}
  toast.info(locale.value === 'zh' ? `已请求停止 ${active.length} 个工作流` : `Stopping ${active.length} workflow(s)`)
  try {
    await Promise.allSettled(active.map((wf) => stopWorkflowRun(token, wf.id)))
  } finally {
    const p = { ...pendingStopIds.value }
    for (const wf of active) delete p[wf.id]
    pendingStopIds.value = p
  }
  await loadAll(false)
}

const handleQuickStop = async (wf: WorkflowItem) => {
  const token = getAuthToken()
  if (!token || pendingStopIds.value[wf.id]) return
  const prevOpt = optimisticRunState.value[wf.id]
  const wasQueuedPos = getWorkflowQueuePos(wf)

  // Instant optimistic UI transition (Stop -> Run) with zero lag
  pendingStopIds.value = { ...pendingStopIds.value, [wf.id]: true }
  optimisticStoppedAt.value = { ...optimisticStoppedAt.value, [wf.id]: Date.now() }
  const nextOpt = { ...optimisticRunState.value }
  delete nextOpt[wf.id]
  if (wasQueuedPos > 0) {
    for (const [id, entry] of Object.entries(nextOpt)) {
      if (entry.state === 'queued' && entry.queue_position > wasQueuedPos) {
        nextOpt[id] = { ...entry, queue_position: entry.queue_position - 1 }
      }
    }
  }
  optimisticRunState.value = nextOpt
  if (selectedId.value === wf.id) {
    stopPolling()
    isDebugging.value = false
  }

  try {
    await stopWorkflowRun(token, wf.id)
    toast.info(locale.value === 'zh' ? `已请求停止「${wf.name}」` : `Stopping "${wf.name}"`)
    // Reconcile state cleanly via coalesced loadAll without blocking UI responsiveness
    loadAll(false)
  } catch (e: any) {
    const nextStopped = { ...optimisticStoppedAt.value }
    delete nextStopped[wf.id]
    optimisticStoppedAt.value = nextStopped
    if (prevOpt) {
      optimisticRunState.value = { ...optimisticRunState.value, [wf.id]: prevOpt }
    }
    toast.error(e?.message || (locale.value === 'zh' ? '停止失败' : 'Stop failed'))
    loadAll(false)
  } finally {
    const p = { ...pendingStopIds.value }
    delete p[wf.id]
    pendingStopIds.value = p
  }
}

const handleDuplicate = async (wf: WorkflowItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    const dup = await duplicateWorkflow(token, wf.id)
    toast.success(locale.value === 'zh' ? `已复制为「${dup.name}」` : `Duplicated as "${dup.name}"`)
    await loadAll(false)
    selectWorkflow(dup)
  } catch (e: any) {
    toast.error(e?.message || 'Duplicate failed')
  }
}

const handleDelete = async (wf: WorkflowItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? `删除「${wf.name}」？` : `Delete "${wf.name}"?`,
    message: locale.value === 'zh' ? '删除后将停止定时调度，历史日志仍可查看。' : 'This stops future scheduled runs.',
    confirmText: locale.value === 'zh' ? '确认删除' : 'Delete',
    danger: true,
  })
  if (!ok) return
  const token = getAuthToken()
  try {
    await deleteWorkflow(token, wf.id)
    toast.success(locale.value === 'zh' ? `已删除「${wf.name}」` : `Deleted "${wf.name}"`)
    if (selectedId.value === wf.id) {
      selectedId.value = null
      if (viewMode.value === 'editor') {
        viewMode.value = 'overview'
      }
    }
    await loadAll(false)
  } catch (e: any) {
    toast.error(e?.message || 'Delete failed')
  }
}

const loadRecentLogs = async () => {
  const token = getAuthToken()
  if (!token || loadingRecentLogs.value) return
  loadingRecentLogs.value = true
  try {
    const rows = await getTaskHistoryLogs(token, { limit: 15 }).catch(() => [])
    recentHistoryLogs.value = Array.isArray(rows) ? rows : []
  } finally {
    loadingRecentLogs.value = false
  }
}

const refreshLogDrawer = async () => {
  if (selectedId.value) {
    await loadWorkflowDrawerLogs(selectedId.value)
  }
  await loadRecentLogs()
}

const toggleLogDrawer = () => {
  logDrawerOpen.value = !logDrawerOpen.value
  if (logDrawerOpen.value) {
    if (drawerMode.value === 'check' && selectedId.value) {
      runWorkflowCheck()
    } else {
      drawerMode.value = 'logs'
      refreshLogDrawer()
    }
  }
}

const handleBatchToggleAll = async (enable: boolean) => {
  const token = getAuthToken()
  const targets = workflows.value.filter((wf) => wf.trigger_mode !== 'manual')
  if (!token || !targets.length || batchBusy.value) return
  const ok = await ask({
    title: enable
      ? (locale.value === 'zh' ? '批量启用全部定时/监控任务？' : 'Enable all scheduled workflows?')
      : (locale.value === 'zh' ? '批量暂停全部定时/监控任务？' : 'Pause all scheduled workflows?'),
    message:
      locale.value === 'zh'
        ? `将对 ${targets.length} 个非手动任务执行${enable ? '启用' : '暂停'}并同步调度器。`
        : `This will ${enable ? 'enable' : 'pause'} ${targets.length} scheduled/monitor workflow(s).`,
    confirmText: enable ? (locale.value === 'zh' ? '全部启用' : 'Enable All') : (locale.value === 'zh' ? '全部暂停' : 'Pause All'),
    danger: !enable,
  })
  if (!ok) return
  batchBusy.value = true
  try {
    const res = await batchWorkflowAction(token, {
      workflow_ids: targets.map((w) => w.id),
      action: enable ? 'enable' : 'disable',
    })
    toast.success(
      locale.value === 'zh'
        ? `已${enable ? '启用' : '暂停'} ${res.affected || targets.length} 个任务`
        : `${enable ? 'Enabled' : 'Paused'} ${res.affected || targets.length} workflow(s)`
    )
    await loadAll(false)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '批量操作失败' : 'Batch action failed'))
  } finally {
    batchBusy.value = false
  }
}

const handleExportAllWorkflows = async () => {
  const token = getAuthToken()
  if (!token || !workflows.value.length || batchBusy.value) return
  batchBusy.value = true
  try {
    const res = await batchWorkflowAction(token, {
      workflow_ids: workflows.value.map((w) => w.id),
      action: 'export',
    })
    const blob = new Blob([JSON.stringify(res.items || [], null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `tg-signpulse-workflows-${new Date().toISOString().slice(0, 10)}.json`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    toast.success(
      locale.value === 'zh'
        ? `已导出全部 ${workflows.value.length} 个工作流（已脱敏）`
        : `Exported ${workflows.value.length} workflow(s)`
    )
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '导出失败' : 'Export failed'))
  } finally {
    batchBusy.value = false
  }
}

const handleStaggerSchedules = async () => {
  const token = getAuthToken()
  if (!token || staggering.value) return
  staggering.value = true
  try {
    const res = await staggerWorkflowSchedules(token, 5)
    const count = Number(res?.updated_count || 0)
    if (count > 0) {
      toast.success(
        locale.value === 'zh'
          ? `已为 ${count} 个冲突任务自动错峰 5 分钟`
          : `Staggered ${count} overlapping workflow(s) by 5m`
      )
      await loadAll(false)
    } else {
      toast.info(locale.value === 'zh' ? '当前定时排程无时间冲突' : 'No schedule conflicts found')
    }
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '错峰排程失败' : 'Stagger failed'))
  } finally {
    staggering.value = false
  }
}

const runWorkflowCheck = async () => {
  const wf = selectedWorkflow.value
  const token = getAuthToken()
  if (!wf || !token) return
  drawerMode.value = 'check'
  logDrawerOpen.value = true
  checkingHealth.value = true
  dryRunResult.value = null
  try {
    const [health, diag] = await Promise.all([
      validateWorkflowHealth(token, wf.id).catch(() => null),
      diagnoseWorkflowFailures(token, wf.id).catch(() => null),
    ])
    healthReport.value = health
    diagnosisReport.value = diag
  } finally {
    checkingHealth.value = false
  }
}

const handleDryRun = async () => {
  const wf = selectedWorkflow.value
  const token = getAuthToken()
  if (!wf || !token || runningDryRun.value) return
  runningDryRun.value = true
  try {
    dryRunResult.value = await dryRunWorkflow(token, wf.id, {
      sample_reply:
        locale.value === 'zh' ? '签到成功，获得 10 积分' : 'Check-in succeeded, earned 10 points',
    })
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '模拟演练失败' : 'Dry-run failed'))
  } finally {
    runningDryRun.value = false
  }
}

const handleApplyAutoFix = async (patchId: string) => {
  const wf = selectedWorkflow.value
  const token = getAuthToken()
  if (!wf || !token || applyingPatchId.value) return
  applyingPatchId.value = patchId
  try {
    const res = await applyWorkflowAutoFix(token, wf.id, patchId)
    toast.success(res?.summary || (locale.value === 'zh' ? '已自动修复配置' : 'Auto-fix applied'))
    await loadAll(false)
    await runWorkflowCheck()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '自动修复失败' : 'Auto-fix failed'))
  } finally {
    applyingPatchId.value = null
  }
}

const formatLogTime = (iso?: string) => {
  if (!iso) return ''
  return iso.replace('T', ' ').slice(5, 16)
}

const openFullLogsModal = () => {
  const wf = selectedWorkflow.value
  if (!wf) {
    logDrawerOpen.value = false
    emit('open-overlay', 'logs')
    return
  }
  logsWorkflow.value = wf
  showLogsModal.value = true
}

let overviewRefreshTimer: ReturnType<typeof setInterval> | null = null
let overviewFastPollTimer: ReturnType<typeof setInterval> | null = null
let loadAllInFlight: Promise<void> | null = null
let loadAllPending = false
let loadAllSeq = 0
let unsubscribeWorkflowSse: (() => void) | null = null
const sseConnected = ref(false)

const stopOverviewFastPoll = () => {
  if (overviewFastPollTimer) {
    clearInterval(overviewFastPollTimer)
    overviewFastPollTimer = null
  }
}

const scheduleOverviewFastPoll = () => {
  if (sseConnected.value) return
  if (overviewFastPollTimer) return
  overviewFastPollTimer = setInterval(async () => {
    if (sseConnected.value) {
      stopOverviewFastPoll()
      return
    }
    if (document.visibilityState !== 'visible' || viewMode.value !== 'overview') return
    if (loadAllInFlight) return
    await loadAll(false, { isPoll: true })
    if (activeWorkflowCount.value === 0) {
      stopOverviewFastPoll()
    }
  }, 1800)
}

const handleWorkflowSseEvent = (evt: WorkflowStatusEvent) => {
  const wfId = evt.workflow_id
  if (!wfId) return
  const idx = workflows.value.findIndex((w) => w.id === wfId)
  if (idx === -1) {
    void loadAll(false, { isPoll: true })
    return
  }
  const active = evt.state === 'running' || evt.state === 'queued'
  const wasActive = Boolean(prevActiveSnapshot.value[wfId])
  const wf = workflows.value[idx]
  const nextList = workflows.value.slice()
  nextList[idx] = {
    ...wf,
    is_running: active,
    queue_position: evt.state === 'queued' ? Number(evt.queue_position || 0) : 0,
    last_run: {
      run_id: evt.run_id || wf.last_run?.run_id,
      state: evt.state,
      queue_position: evt.state === 'queued' ? Number(evt.queue_position || 0) : 0,
      success: evt.success ?? wf.last_run?.success,
      total_accounts: evt.total_accounts ?? wf.last_run?.total_accounts ?? 0,
      success_count: evt.success_count ?? wf.last_run?.success_count ?? 0,
      failed_count: evt.failed_count ?? wf.last_run?.failed_count ?? 0,
      started_at: evt.started_at ?? wf.last_run?.started_at,
      finished_at: evt.finished_at ?? wf.last_run?.finished_at,
      duration_ms: evt.duration_ms ?? wf.last_run?.duration_ms,
    },
  }
  workflows.value = nextList
  prevActiveSnapshot.value = { ...prevActiveSnapshot.value, [wfId]: active }
  const nextOptimistic = { ...optimisticRunState.value }
  if (active) {
    nextOptimistic[wfId] = {
      state: evt.state === 'queued' ? 'queued' : 'running',
      queue_position: Number(evt.queue_position || 0),
      ts: Date.now(),
    }
  } else {
    delete nextOptimistic[wfId]
  }
  optimisticRunState.value = nextOptimistic

  if (wasActive && !active) {
    if (viewMode.value === 'overview') {
      notifyOverviewRunDone(wfId, evt.state, evt.success)
    }
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
    void loadAll(false, { isPoll: true })
  }
}

const loadAll = async (autoSelectFirst = false, options?: { isPoll?: boolean }): Promise<void> => {
  const token = getAuthToken()
  if (!token) return
  if (loadAllInFlight) {
    if (!options?.isPoll) {
      loadAllPending = true
    }
    return loadAllInFlight
  }

  const mySeq = ++loadAllSeq
  const reqStartedAt = Date.now()
  const run = (async () => {
    try {
      const wfRes = await listWorkflows(token).catch(() => null)
      if (isUnmounted || mySeq !== loadAllSeq || !Array.isArray(wfRes)) return
      const nextList = wfRes
      const nextSnapshot: Record<string, boolean> = {}
      const nextOptimistic = { ...optimisticRunState.value }
      const nextStopped = { ...optimisticStoppedAt.value }
      let finishedAny = false

      for (const wf of nextList) {
        const serverActive = Boolean(
          wf.is_running || wf.last_run?.state === 'running' || wf.last_run?.state === 'queued'
        )
        nextSnapshot[wf.id] = serverActive

        const stopTs = nextStopped[wf.id]
        if (stopTs) {
          if (!serverActive || (!pendingStopIds.value[wf.id] && reqStartedAt >= stopTs + 1500)) {
            delete nextStopped[wf.id]
          }
        }

        const opt = nextOptimistic[wf.id]
        if (opt) {
          if (serverActive) {
            nextOptimistic[wf.id] = {
              state: wf.last_run?.state === 'queued' ? 'queued' : 'running',
              queue_position: Number(wf.queue_position ?? wf.last_run?.queue_position ?? 0),
              ts: opt.ts,
            }
          } else if (!pendingRunIds.value[wf.id] && reqStartedAt >= opt.ts) {
            delete nextOptimistic[wf.id]
          }
        }

        if (prevActiveSnapshot.value[wf.id] && !serverActive && viewMode.value === 'overview') {
          finishedAny = true
          notifyOverviewRunDone(wf.id, wf.last_run?.state, wf.last_run?.success)
        }
      }

      prevActiveSnapshot.value = nextSnapshot
      optimisticRunState.value = nextOptimistic
      optimisticStoppedAt.value = nextStopped
      workflows.value = nextList

      if (finishedAny) {
        window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
      }
      if (
        nextList.some((w) => w.is_running || w.last_run?.state === 'queued' || w.last_run?.state === 'running') ||
        Object.keys(nextOptimistic).length > 0
      ) {
        scheduleOverviewFastPoll()
      }
      if (logDrawerOpen.value) {
        loadRecentLogs()
      }

      const qWf = typeof route.query.wf === 'string' ? route.query.wf : ''
      if (qWf && workflows.value.some((w) => w.id === qWf)) {
        const target = workflows.value.find((w) => w.id === qWf)!
        selectWorkflow(target, true, true)
        router.replace({ path: '/tasks', query: { ...route.query, wf: undefined } })
        return
      }

      if (autoSelectFirst && viewMode.value === 'editor' && !isCreatingNew.value && !draftOverride.value) {
        if (selectedId.value && workflows.value.some((w) => w.id === selectedId.value)) {
          loadWorkflowDrawerLogs(selectedId.value)
        } else if (workflows.value.length > 0) {
          selectWorkflow(workflows.value[0], true, true)
        } else {
          isCreatingNew.value = true
          selectedId.value = null
        }
      }
    } finally {
      loadAllInFlight = null
      if (loadAllPending) {
        loadAllPending = false
        void loadAll(false)
      }
    }
  })()

  loadAllInFlight = run
  return run
}

const handleShowListEvent = () => {
  if (viewMode.value === 'editor') {
    backToOverview()
  } else {
    loadAll(false)
  }
}

const handleTasksKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape') {
    if (openRowMenuId.value) {
      openRowMenuId.value = null
      return
    }
    if (moreMenuOpen.value) {
      moreMenuOpen.value = false
      return
    }
    if (props.activeOverlay || showLogsModal.value || document.querySelector('[data-tg-modal="open"]')) return
    if (logDrawerOpen.value) logDrawerOpen.value = false
  }
}

const handleOverviewVisibility = () => {
  if (document.visibilityState === 'visible' && viewMode.value === 'overview' && !props.activeOverlay) {
    loadAll(false, { isPoll: true })
  }
}

onMounted(async () => {
  syncAccountFilterFromRoute()
  window.addEventListener('keydown', handleTasksKeydown)
  window.addEventListener('tg-tasks-show-list', handleShowListEvent)
  document.addEventListener('visibilitychange', handleOverviewVisibility)
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  const token = getAuthToken()
  if (token) {
    unsubscribeWorkflowSse = subscribeWorkflowEvents(
      token,
      handleWorkflowSseEvent,
      (connected) => {
        sseConnected.value = connected
        if (connected) {
          stopOverviewFastPoll()
        } else if (activeWorkflowCount.value > 0) {
          scheduleOverviewFastPoll()
        }
      },
    )
  }
  await loadAll(false)
  overviewRefreshTimer = setInterval(() => {
    if (sseConnected.value) return
    if (document.visibilityState === 'visible' && viewMode.value === 'overview' && !props.activeOverlay && !isDebugging.value) {
      loadAll(false, { isPoll: true })
    }
  }, 30_000)
  if (route.query.action === 'ai') {
    startNewCanvasTask(true, true)
    router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
    return
  }
  if (route.query.action === 'new') {
    startNewCanvasTask(false, true)
    router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
    return
  }
  if (route.query.action === 'timeline') {
    showScheduleTimelineModal.value = true
    router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
  }
})

onUnmounted(() => {
  isUnmounted = true
  if (unsubscribeWorkflowSse) {
    unsubscribeWorkflowSse()
    unsubscribeWorkflowSse = null
  }
  window.removeEventListener('keydown', handleTasksKeydown)
  window.removeEventListener('tg-tasks-show-list', handleShowListEvent)
  document.removeEventListener('visibilitychange', handleOverviewVisibility)
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
  if (overviewRefreshTimer) {
    clearInterval(overviewRefreshTimer)
    overviewRefreshTimer = null
  }
  stopOverviewFastPoll()
  stopPolling()
})
</script>

<template>
  <div class="relative flex-1 min-h-0 h-full w-full overflow-hidden flex flex-col">
    <!-- Hidden Import File Input (shared across Overview & Editor) -->
    <input
      ref="importFileInputRef"
      type="file"
      accept=".json,application/json"
      class="hidden"
      @change="handleImportWorkflowFile"
    />

    <!-- ==================== MODE 1 (DEFAULT): UNIFIED WORKFLOW LIST ==================== -->
    <div
      v-if="viewMode === 'overview'"
      class="flex-1 min-h-0 overflow-y-auto overscroll-contain tg-page-scroll pt-2.5 sm:pt-4 pb-4 sm:pb-6"
    >
      <div class="tg-container space-y-2.5 sm:space-y-4">
        <!-- Minimal 3-Column KPI Summary Strip (1 compact horizontal row on mobile) -->
        <div v-if="workflows.length > 0" class="grid grid-cols-3 gap-1.5 sm:gap-3">
          <div class="tg-kpi-card px-2.5 py-2 sm:px-4 sm:py-3 space-y-0.5 sm:space-y-1 min-w-0">
            <div class="flex items-center gap-1 sm:gap-1.5 text-[10px] sm:text-[11px] font-medium text-[var(--tg-muted)]">
              <Activity class="w-3 h-3 sm:w-3.5 sm:h-3.5 shrink-0" :class="activeWorkflowCount > 0 ? 'text-emerald-400 animate-pulse' : ''" />
              <span class="truncate">{{ locale === 'zh' ? '实时运行' : 'Active' }}</span>
            </div>
            <div class="flex items-baseline gap-2 min-w-0">
              <span class="text-base sm:text-xl font-semibold font-mono tabular-nums" :class="activeWorkflowCount > 0 ? 'text-emerald-400' : 'text-[var(--tg-text)]'">
                {{ runningWorkflowCount }}
              </span>
              <span class="hidden sm:inline text-[11px] text-[var(--tg-muted)] truncate">
                {{ queuedWorkflowCount > 0 ? (locale === 'zh' ? `${queuedWorkflowCount} 排队中` : `${queuedWorkflowCount} queued`) : (locale === 'zh' ? '队列空闲' : 'Idle') }}
              </span>
            </div>
          </div>

          <div class="tg-kpi-card px-2.5 py-2 sm:px-4 sm:py-3 space-y-0.5 sm:space-y-1 min-w-0">
            <div class="flex items-center gap-1 sm:gap-1.5 text-[10px] sm:text-[11px] font-medium text-[var(--tg-muted)]">
              <CheckCircle2 class="w-3 h-3 sm:w-3.5 sm:h-3.5 shrink-0 text-emerald-400/85" />
              <span class="truncate">{{ locale === 'zh' ? '今日成功率' : 'Success' }}</span>
            </div>
            <div class="flex items-baseline gap-2 min-w-0">
              <span
                class="text-base sm:text-xl font-semibold font-mono tabular-nums"
                :class="kpiStats.successRate === null ? 'text-[var(--tg-text)]' : kpiStats.successRate >= 80 ? 'text-emerald-400' : 'text-amber-400'"
              >
                {{ kpiStats.successRate === null ? '—' : `${kpiStats.successRate}%` }}
              </span>
              <span class="hidden sm:inline text-[11px] text-[var(--tg-muted)] truncate">
                {{ kpiStats.ranTodayCount > 0 ? `${kpiStats.okToday}/${kpiStats.ranTodayCount} ${locale === 'zh' ? '完成' : 'ok'}` : (locale === 'zh' ? '今日未运行' : 'No runs') }}
              </span>
            </div>
          </div>

          <button
            type="button"
            @click="showScheduleTimelineModal = true"
            class="tg-kpi-card text-left px-2.5 py-2 sm:px-4 sm:py-3 space-y-0.5 sm:space-y-1 min-w-0 cursor-pointer hover:border-[var(--tg-border-strong)] transition-colors"
            :title="locale === 'zh' ? '点击查看 24 小时排期时间轴' : 'View 24h schedule timeline'"
          >
            <div class="flex items-center gap-1 sm:gap-1.5 text-[10px] sm:text-[11px] font-medium text-[var(--tg-muted)]">
              <CalendarClock class="w-3 h-3 sm:w-3.5 sm:h-3.5 shrink-0 text-cyan-400/85" />
              <span class="truncate">{{ locale === 'zh' ? '下次执行' : 'Next Run' }}</span>
            </div>
            <div class="flex items-baseline gap-2 min-w-0">
              <span class="text-base sm:text-xl font-semibold font-mono tabular-nums text-[var(--tg-text)] truncate shrink-0">
                {{ kpiStats.soonestAt ? formatRelativeCountdown(kpiStats.soonestAt, locale) : '—' }}
              </span>
              <span v-if="kpiStats.soonestName" class="hidden sm:inline text-[11px] text-[var(--tg-muted)] truncate">
                {{ kpiStats.soonestName }}
              </span>
            </div>
          </button>
        </div>

        <!-- Unified Full-Width Workflow List Panel -->
        <section class="rounded tg-panel overflow-visible">
          <div class="px-2.5 sm:px-3.5 py-2 sm:py-2.5 border-b border-[var(--tg-border)] flex flex-wrap xl:flex-nowrap items-center gap-2">
            <!-- 1. Search Box -->
            <div class="order-1 relative flex-1 min-w-0 sm:flex-none sm:w-52 shrink-0">
              <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                v-model="searchQuery"
                :placeholder="locale === 'zh' ? '搜索工作流名称或 @bot...' : 'Search workflow or @bot...'"
                class="tg-input w-full h-8 pl-8 pr-7 rounded text-xs"
              />
              <button
                v-if="searchQuery"
                type="button"
                @click="searchQuery = ''"
                class="absolute right-1.5 top-1/2 -translate-y-1/2 w-5 h-5 rounded inline-flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
                :aria-label="locale === 'zh' ? '清空搜索' : 'Clear search'"
              >
                <X class="w-3 h-3" />
              </button>
            </div>

            <!-- 2. Status Filter Tabs -->
            <div class="order-3 w-full sm:w-auto sm:order-2 xl:flex-1 min-w-0 flex items-center gap-1 overflow-x-auto no-scrollbar">
              <button
                v-for="tab in [
                  { id: 'all', zh: '全部', en: 'All', count: workflows.length },
                  { id: 'enabled', zh: '启用', en: 'Enabled', count: enabledWorkflowsCount },
                  { id: 'paused', zh: '暂停', en: 'Paused', count: workflows.length - enabledWorkflowsCount },
                  { id: 'failed', zh: '异常', en: 'Failed', count: failedWorkflowsCount },
                ]"
                :key="`ov_${tab.id}`"
                type="button"
                @click="taskStatusFilter = tab.id as any"
                class="relative h-7.5 sm:h-8 px-2.5 text-xs whitespace-nowrap shrink-0 transition-colors cursor-pointer"
                :class="
                  taskStatusFilter === tab.id
                    ? tab.id === 'failed'
                      ? 'text-rose-300 font-medium'
                      : 'text-[var(--tg-text)] font-medium'
                    : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                "
              >
                <span>{{ locale === 'zh' ? tab.zh : tab.en }}<template v-if="tab.count > 0"> <span class="font-mono tabular-nums text-[11px] opacity-70">{{ tab.count }}</span></template></span>
                <span
                  v-if="taskStatusFilter === tab.id"
                  class="absolute bottom-0 inset-x-1.5 h-[2px]"
                  :class="tab.id === 'failed' ? 'bg-rose-500' : 'bg-[var(--tg-accent)]'"
                ></span>
              </button>
              <button
                v-if="accountFilter"
                type="button"
                @click="clearAccountFilter"
                class="ml-1 inline-flex items-center gap-1 h-6.5 px-2 rounded text-[11px] font-mono bg-emerald-500/12 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-500/20 shrink-0 cursor-pointer"
                :title="locale === 'zh' ? '清除账号筛选' : 'Clear account filter'"
              >
                <span>@{{ accountFilter }}</span>
                <X class="w-3 h-3" />
              </button>
            </div>

            <!-- 3. Trigger & Sort Dropdowns -->
            <div v-if="workflows.length > 0" class="order-4 w-full sm:w-auto sm:order-3 grid grid-cols-2 sm:flex items-center gap-1.5 shrink-0">
              <CustomSelect
                v-model="triggerFilter"
                size="xs"
                className="w-full sm:w-28"
                :options="triggerFilterOptions"
              />
              <CustomSelect
                v-model="sortBy"
                size="xs"
                className="w-full sm:w-28"
                :options="sortByOptions"
              />
            </div>

            <!-- 4. Primary Creation Actions + Compact More Dropdown -->
            <div class="order-2 sm:order-4 flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                @click="startNewCanvasTask(true)"
                class="tg-btn-secondary h-8 w-8 sm:w-auto px-0 sm:px-3 rounded text-xs inline-flex items-center justify-center gap-1.5 shrink-0"
                :title="locale === 'zh' ? 'AI 生成' : 'AI Draft'"
                :aria-label="locale === 'zh' ? 'AI 生成' : 'AI Draft'"
              >
                <Sparkles class="w-3.5 h-3.5 text-emerald-400" />
                <span class="hidden sm:inline">{{ locale === 'zh' ? 'AI 生成' : 'AI Draft' }}</span>
              </button>
              <button
                type="button"
                @click="startNewCanvasTask(false)"
                class="tg-accent-btn h-8 px-2.5 sm:px-3.5 rounded text-xs inline-flex items-center justify-center gap-1 sm:gap-1.5 shrink-0 whitespace-nowrap"
              >
                <Plus class="w-3.5 h-3.5" />
                <span class="sm:hidden">{{ locale === 'zh' ? '新建' : 'New' }}</span>
                <span class="hidden sm:inline">{{ locale === 'zh' ? '新建工作流' : 'New Workflow' }}</span>
              </button>

              <!-- Compact More Actions Dropdown (Batch Run / Pause / Stagger / Import / Export) -->
              <div ref="moreMenuRef" class="relative shrink-0">
                <button
                  type="button"
                  @click="moreMenuOpen = !moreMenuOpen"
                  aria-haspopup="menu"
                  :aria-expanded="moreMenuOpen"
                  :aria-label="locale === 'zh' ? '更多操作' : 'More actions'"
                  :title="locale === 'zh' ? '更多操作' : 'More actions'"
                  class="tg-btn-secondary h-8 w-8 rounded inline-flex items-center justify-center transition-colors cursor-pointer"
                  :class="moreMenuOpen ? '!border-emerald-500/50 !text-[var(--tg-text)]' : ''"
                >
                  <MoreHorizontal class="w-4 h-4" />
                </button>

                <Transition
                  enter-active-class="transition duration-120 ease-out"
                  enter-from-class="opacity-0 -translate-y-1 scale-95"
                  enter-to-class="opacity-100 translate-y-0 scale-100"
                  leave-active-class="transition duration-90 ease-in"
                  leave-from-class="opacity-100 translate-y-0 scale-100"
                  leave-to-class="opacity-0 -translate-y-1 scale-95"
                >
                  <div
                    v-if="moreMenuOpen"
                    role="menu"
                    class="absolute right-0 top-full mt-1.5 z-40 w-52 max-w-[calc(100vw-2rem)] rounded tg-glass p-1 text-xs space-y-0.5"
                  >
                    <template v-if="workflows.length > 0">
                      <button
                        type="button"
                        role="menuitem"
                        :disabled="batchRunningAll || runnableWorkflows.length === 0"
                        @click="closeMoreMenu(); handleRunAllVisible()"
                        class="w-full px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] disabled:opacity-40 disabled:pointer-events-none flex items-center justify-between gap-2 transition-colors cursor-pointer"
                      >
                        <span class="inline-flex items-center gap-2 min-w-0">
                          <Play class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                          <span class="truncate">{{ locale === 'zh' ? '全部运行' : 'Run All' }}</span>
                        </span>
                        <span
                          v-if="runnableWorkflows.length > 0"
                          class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/12 text-emerald-400 shrink-0"
                        >
                          {{ runnableWorkflows.length }}
                        </span>
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        :disabled="batchBusy || !hasAnyScheduledWorkflow"
                        @click="closeMoreMenu(); handleBatchToggleAll(!hasAnyEnabledWorkflow)"
                        class="w-full px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] disabled:opacity-40 disabled:pointer-events-none flex items-center gap-2 transition-colors cursor-pointer"
                      >
                        <Power class="w-3.5 h-3.5 shrink-0" :class="hasAnyEnabledWorkflow ? 'text-amber-400' : 'text-emerald-400'" />
                        <span class="truncate">
                          {{
                            hasAnyEnabledWorkflow
                              ? (locale === 'zh' ? '全部暂停' : 'Pause All')
                              : (locale === 'zh' ? '全部启用' : 'Enable All')
                          }}
                        </span>
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        @click="closeRowMenu(); closeMoreMenu(); showScheduleTimelineModal = true"
                        class="w-full px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 transition-colors cursor-pointer"
                      >
                        <CalendarClock class="w-3.5 h-3.5 text-cyan-400 shrink-0" />
                        <span class="truncate">{{ locale === 'zh' ? '24h 排期时间轴' : '24h Timeline' }}</span>
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        :disabled="staggering || workflows.length < 2"
                        @click="closeMoreMenu(); handleStaggerSchedules()"
                        class="w-full px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] disabled:opacity-40 disabled:pointer-events-none flex items-center gap-2 transition-colors cursor-pointer"
                      >
                        <SlidersHorizontal class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                        <span class="truncate">
                          {{ staggering ? (locale === 'zh' ? '错峰排期中...' : 'Staggering...') : (locale === 'zh' ? '错峰排期' : 'Stagger Schedules') }}
                        </span>
                      </button>
                      <div class="my-1 border-t border-[var(--tg-border)]"></div>
                    </template>
                    <button
                      type="button"
                      role="menuitem"
                      @click="closeMoreMenu(); showTemplateGalleryModal = true"
                      class="w-full px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 transition-colors cursor-pointer"
                    >
                      <BookOpen class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                      <span class="truncate">{{ locale === 'zh' ? '内置模板库' : 'Template Gallery' }}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      @click="closeMoreMenu(); showRecipeModal = true"
                      class="w-full px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 transition-colors cursor-pointer"
                    >
                      <ClipboardPaste class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                      <span class="truncate">{{ locale === 'zh' ? '导入分享口令' : 'Import Recipe' }}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      @click="closeMoreMenu(); triggerImportWorkflowFile()"
                      class="w-full px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 transition-colors cursor-pointer"
                    >
                      <Upload class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                      <span class="truncate">{{ locale === 'zh' ? '导入 JSON' : 'Import JSON' }}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      :disabled="batchBusy || workflows.length === 0"
                      @click="closeMoreMenu(); handleExportAllWorkflows()"
                      class="w-full px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] disabled:opacity-40 disabled:pointer-events-none flex items-center gap-2 transition-colors cursor-pointer"
                    >
                      <Download class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                      <span class="truncate">{{ locale === 'zh' ? '导出全部' : 'Export All' }}</span>
                    </button>
                  </div>
                </Transition>
              </div>
            </div>
          </div>

          <!-- Workflow #tag Group Filter & Quick Batch Bar (only shown when tags exist) -->
          <div
            v-if="allWorkflowTags.length > 0"
            class="px-2.5 sm:px-3.5 py-1.5 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/35 flex flex-wrap items-center justify-between gap-2 text-[11px]"
          >
            <div class="flex items-center gap-1.5 overflow-x-auto no-scrollbar min-w-0">
              <button
                type="button"
                @click="selectedTagFilter = ''"
                class="px-2 py-0.5 rounded border whitespace-nowrap shrink-0 cursor-pointer transition-colors"
                :class="!selectedTagFilter ? 'tg-chip-active font-medium' : 'tg-chip'"
              >
                {{ locale === 'zh' ? '全部标签' : 'All Tags' }}
              </button>
              <button
                v-for="tg in allWorkflowTags"
                :key="`wftag_${tg.tag}`"
                type="button"
                @click="selectedTagFilter = selectedTagFilter === tg.tag ? '' : tg.tag"
                class="px-2 py-0.5 rounded border font-mono whitespace-nowrap shrink-0 cursor-pointer transition-colors"
                :class="selectedTagFilter.toLowerCase() === tg.tag.toLowerCase() ? 'tg-chip-active font-medium' : 'tg-chip'"
              >
                #{{ tg.tag }} <span class="opacity-65">{{ tg.count }}</span>
              </button>
            </div>
            <div v-if="selectedTagFilter" class="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                :disabled="batchBusy"
                @click="handleRunTagGroup"
                class="h-6 px-2 rounded text-[11px] tg-accent-btn disabled:opacity-50 cursor-pointer"
              >
                {{ locale === 'zh' ? '运行该分组' : 'Run Group' }}
              </button>
              <button
                type="button"
                :disabled="batchBusy"
                @click="handleToggleTagGroup(true)"
                class="h-6 px-2 rounded text-[11px] tg-btn-secondary disabled:opacity-50 cursor-pointer"
              >
                {{ locale === 'zh' ? '启用' : 'Enable' }}
              </button>
              <button
                type="button"
                :disabled="batchBusy"
                @click="handleToggleTagGroup(false)"
                class="h-6 px-2 rounded text-[11px] tg-btn-secondary disabled:opacity-50 cursor-pointer"
              >
                {{ locale === 'zh' ? '暂停' : 'Pause' }}
              </button>
            </div>
          </div>

          <!-- Active Queue Banner (shown whenever >=1 workflow is running or queued) -->
          <div
            v-if="activeWorkflowCount > 0"
            class="px-3.5 sm:px-4 py-2 border-b border-[var(--tg-border)] bg-emerald-500/[0.06] flex flex-wrap items-center justify-between gap-2 text-xs"
          >
            <div class="flex items-center gap-2 min-w-0">
              <span class="w-2 h-2 rounded-full bg-emerald-400 animate-pulse shrink-0"></span>
              <span class="font-medium text-[var(--tg-text)]">
                {{
                  locale === 'zh'
                    ? `自动调度中：${runningWorkflowCount} 个运行中${queuedWorkflowCount > 0 ? ` · ${queuedWorkflowCount} 个排队中` : ''}`
                    : `Scheduler active: ${runningWorkflowCount} running${queuedWorkflowCount > 0 ? ` · ${queuedWorkflowCount} queued` : ''}`
                }}
              </span>
            </div>
            <button
              type="button"
              @click="handleStopAllActive"
              class="h-6.5 px-2.5 rounded text-[11px] font-medium bg-rose-500/15 text-rose-300 border border-rose-500/30 hover:bg-rose-500/25 inline-flex items-center gap-1 transition-colors cursor-pointer"
            >
              <Square class="w-2.5 h-2.5 fill-current" />
              <span>{{ locale === 'zh' ? '全部停止' : 'Stop all' }}</span>
            </button>
          </div>

          <!-- Modern Empty State with 3 Actionable Quick-Start Cards -->
          <div
            v-if="filteredWorkflows.length === 0"
            class="px-6 py-12"
          >
            <div v-if="workflows.length === 0" class="max-w-xl mx-auto text-center space-y-6">
              <div class="space-y-1.5">
                <h3 class="text-base font-semibold text-[var(--tg-text)]">
                  {{ locale === 'zh' ? '开始创建你的第一个自动化工作流' : 'Create your first automation workflow' }}
                </h3>
                <p class="text-xs text-[var(--tg-muted)]">
                  {{ locale === 'zh' ? '通过可视化画布编排 Telegram 机器人、HTTP 接口、条件分支与通知推送' : 'Orchestrate Telegram bots, HTTP APIs, branches, and notifications on a visual canvas' }}
                </p>
              </div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-left">
                <button
                  type="button"
                  @click="startNewCanvasTask(false)"
                  class="group p-4 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 hover:bg-[var(--tg-subtle)] hover:border-emerald-500/45 transition-all space-y-2 cursor-pointer"
                >
                  <div class="w-8 h-8 rounded bg-emerald-500/15 border border-emerald-500/30 text-emerald-400 flex items-center justify-center">
                    <Plus class="w-4 h-4" />
                  </div>
                  <div class="text-sm font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '新建空白工作流' : 'Blank Workflow' }}</div>
                  <div class="text-[11px] text-[var(--tg-muted)] leading-relaxed">{{ locale === 'zh' ? '自由拖入 TG、HTTP、分支与推送节点' : 'Drag TG, HTTP, branch & notify nodes onto canvas' }}</div>
                </button>
                <button
                  type="button"
                  @click="startNewCanvasTask(true)"
                  class="group p-4 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 hover:bg-[var(--tg-subtle)] hover:border-cyan-500/45 transition-all space-y-2 cursor-pointer"
                >
                  <div class="w-8 h-8 rounded bg-cyan-500/15 border border-cyan-500/30 text-cyan-400 flex items-center justify-center">
                    <Sparkles class="w-4 h-4" />
                  </div>
                  <div class="text-sm font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? 'AI 一句话生成' : 'AI Draft' }}</div>
                  <div class="text-[11px] text-[var(--tg-muted)] leading-relaxed">{{ locale === 'zh' ? '描述需求自动生成完整步骤与分支' : 'Describe your task to auto-build steps' }}</div>
                </button>
              </div>
            </div>
            <div v-else class="text-center text-xs text-[var(--tg-muted)] py-6">
              {{ locale === 'zh' ? '无匹配结果' : 'No matching workflows' }}
            </div>
          </div>

          <!-- Desktop Table Header (md+) + Adaptive Rows -->
          <template v-else>
            <div class="hidden md:grid md:grid-cols-12 gap-3 px-4 py-2 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/55 text-[11px] font-medium tracking-wide text-[var(--tg-muted)] items-center">
              <div class="col-span-4 flex items-center gap-2.5">
                <button
                  type="button"
                  @click="toggleSelectAllFiltered"
                  class="w-4 h-4 rounded border flex items-center justify-center transition-colors shrink-0 cursor-pointer"
                  :class="allFilteredSelected ? 'bg-emerald-500 border-emerald-500 text-slate-950' : 'border-[var(--tg-border-strong)] hover:border-emerald-400'"
                  :aria-label="locale === 'zh' ? '全选' : 'Select all'"
                >
                  <Check v-if="allFilteredSelected" class="w-3 h-3 stroke-[3]" />
                </button>
                <span>{{ locale === 'zh' ? '名称' : 'Name' }}</span>
              </div>
              <div class="col-span-3">{{ locale === 'zh' ? '执行对象' : 'Target' }}</div>
              <div class="col-span-3">{{ locale === 'zh' ? '计划' : 'Schedule' }}</div>
              <div class="col-span-2 text-right">{{ locale === 'zh' ? '操作' : 'Actions' }}</div>
            </div>

            <div class="divide-y divide-[var(--tg-divider)]">
              <div
                v-for="wf in filteredWorkflows"
                :key="`card_${wf.id}`"
                @click="selectWorkflow(wf, false, true)"
                class="group px-3 sm:px-4 py-2 sm:py-3 hover:bg-[var(--tg-hover)] transition-colors cursor-pointer"
                :class="[
                  wf.enabled === false && wf.trigger_mode !== 'manual' ? 'opacity-65' : '',
                  selectedWorkflowIds.includes(wf.id) ? 'bg-emerald-500/[0.04] shadow-[inset_2px_0_0_var(--tg-accent)]' : '',
                ]"
              >
                <!-- Desktop Row (md+) -->
                <div class="hidden md:grid md:grid-cols-12 gap-3 items-center">
                  <div class="col-span-4 flex items-center gap-2.5 min-w-0">
                    <button
                      type="button"
                      @click.stop="toggleWorkflowSelection(wf.id)"
                      class="w-4 h-4 rounded border flex items-center justify-center transition-colors shrink-0 cursor-pointer"
                      :class="
                        selectedWorkflowIds.includes(wf.id)
                          ? 'bg-emerald-500 border-emerald-500 text-slate-950'
                          : 'border-[var(--tg-border-strong)] opacity-45 group-hover:opacity-100 hover:border-emerald-400'
                      "
                      :aria-label="locale === 'zh' ? '选择工作流' : 'Select workflow'"
                    >
                      <Check v-if="selectedWorkflowIds.includes(wf.id)" class="w-3 h-3 stroke-[3]" />
                    </button>
                    <span class="w-2 h-2 rounded-full shrink-0" :class="getRowDotClass(wf)"></span>
                    <Star v-if="wf.pinned" class="w-3 h-3 text-amber-400 fill-amber-400 shrink-0" />
                    <span class="text-[13px] font-medium text-[var(--tg-text)] truncate group-hover:text-[var(--tg-accent)] transition-colors">
                      {{ wf.name }}
                    </span>
                    <span class="text-[11px] font-mono tabular-nums text-[var(--tg-muted)] shrink-0">
                      {{ (wf.steps || []).length }}{{ locale === 'zh' ? '步' : ((wf.steps || []).length === 1 ? ' step' : ' steps') }}
                    </span>
                  </div>

                  <div class="col-span-3 flex items-center gap-2 min-w-0 text-xs text-[var(--tg-muted)]">
                    <span class="font-mono truncate">{{ getPrimaryTargetLabel(wf) }}</span>
                    <span
                      v-for="tg in getWorkflowTagBadges(wf).slice(0, 2)"
                      :key="`dtg_${wf.id}_${tg}`"
                      class="px-1 py-0 rounded text-[10px] font-mono bg-[var(--tg-accent-soft)] text-[var(--tg-accent)] shrink-0"
                    >
                      #{{ tg }}
                    </span>
                    <span
                      v-if="isWorkflowQueued(wf)"
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30 animate-pulse shrink-0"
                    >
                      {{ locale === 'zh' ? '排队中' : 'Queued' }}<template v-if="getWorkflowQueuePos(wf) > 0"> #{{ getWorkflowQueuePos(wf) }}</template>
                    </span>
                    <span
                      v-else-if="isWorkflowRunning(wf)"
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 animate-pulse shrink-0"
                    >
                      {{ locale === 'zh' ? '运行中' : 'Running' }}<template v-if="selectedId === wf.id && runProgress.total > 0"> {{ runProgress.done }}/{{ runProgress.total }}</template>
                    </span>
                    <span
                      v-else-if="isRanToday(wf)"
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono shrink-0"
                      :class="wf.last_run?.success ? 'bg-emerald-500/10 text-emerald-400' : 'bg-rose-500/12 text-rose-400'"
                      :title="wf.last_run?.error_summary || ''"
                    >
                      {{ wf.last_run?.success ? (locale === 'zh' ? '成功' : 'OK') : (locale === 'zh' ? '异常' : 'Err') }}{{ formatDuration(wf.last_run?.duration_ms) ? ` · ${formatDuration(wf.last_run?.duration_ms)}` : '' }}
                    </span>
                  </div>

                  <div class="col-span-3 min-w-0">
                    <span
                      class="inline-block max-w-full truncate px-1.5 py-0.5 rounded text-[11px] font-mono tabular-nums border"
                      :class="
                        wf.trigger_mode === 'manual' || wf.enabled === false
                          ? 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
                          : 'bg-emerald-500/10 text-emerald-400 border-emerald-500/25'
                      "
                    >
                      {{ formatListTime(wf) }}<template v-if="wf.enabled !== false && wf.next_run_at"> · {{ formatRelativeCountdown(wf.next_run_at, locale) }}</template>
                    </span>
                  </div>

                  <div class="col-span-2 flex items-center justify-end gap-2 shrink-0" @click.stop>
                    <button
                      v-if="wf.trigger_mode !== 'monitor' && isWorkflowRunning(wf)"
                      type="button"
                      @click="handleQuickStop(wf)"
                      class="h-7 px-3 rounded text-xs font-medium bg-rose-500/15 text-rose-300 border border-rose-500/35 hover:bg-rose-500/25 inline-flex items-center gap-1 transition-colors cursor-pointer"
                    >
                      <Square class="w-2.5 h-2.5 fill-current" />
                      <span>{{ locale === 'zh' ? '停止' : 'Stop' }}</span>
                    </button>
                    <button
                      v-else-if="wf.trigger_mode !== 'monitor'"
                      type="button"
                      @click="handleQuickRun(wf)"
                      class="tg-btn-soft h-7 px-3 rounded text-xs inline-flex items-center gap-1 cursor-pointer"
                    >
                      <Play class="w-3 h-3 fill-current" />
                      <span>{{ locale === 'zh' ? '运行' : 'Run' }}</span>
                    </button>
                    <button
                      v-if="wf.trigger_mode !== 'manual'"
                      type="button"
                      role="switch"
                      :aria-checked="wf.enabled !== false"
                      :data-checked="wf.enabled !== false"
                      :disabled="Boolean(togglingEnabledIds[wf.id])"
                      @click="handleToggleEnabled(wf)"
                      class="tg-switch disabled:opacity-50"
                      :title="wf.enabled !== false ? (locale === 'zh' ? '点击暂停调度' : 'Pause schedule') : (locale === 'zh' ? '点击启用调度' : 'Enable schedule')"
                    ></button>
                    <span
                      v-else
                      class="w-8 shrink-0"
                      aria-hidden="true"
                    ></span>
                    <div class="relative" data-row-menu>
                      <button
                        type="button"
                        @click="toggleRowMenu(wf.id)"
                        class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center cursor-pointer"
                        :class="openRowMenuId === wf.id ? 'bg-[var(--tg-subtle)] text-[var(--tg-text)]' : ''"
                        :aria-label="locale === 'zh' ? '更多操作' : 'Row actions'"
                      >
                        <MoreHorizontal class="w-4 h-4" />
                      </button>
                      <div
                        v-if="openRowMenuId === wf.id"
                        role="menu"
                        class="absolute right-0 top-full mt-1 z-40 w-44 rounded tg-glass p-1 text-xs space-y-0.5"
                      >
                        <button
                          type="button"
                          @click="closeRowMenu(); handleTogglePinned(wf)"
                          class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                        >
                          <Star class="w-3.5 h-3.5" :class="wf.pinned ? 'text-amber-400 fill-amber-400' : 'text-[var(--tg-muted)]'" />
                          <span>{{ wf.pinned ? (locale === 'zh' ? '取消置顶' : 'Unpin') : (locale === 'zh' ? '置顶' : 'Pin') }}</span>
                        </button>
                        <button
                          type="button"
                          @click="closeRowMenu(); handleOpenHeal(wf)"
                          class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                        >
                          <Wrench class="w-3.5 h-3.5" :class="(wf.consecutive_failures || 0) > 0 || wf.last_failure_snapshot ? 'text-amber-400' : 'text-[var(--tg-muted)]'" />
                          <span>{{ t('workflows.heal.title') }}</span>
                        </button>
                        <button
                          type="button"
                          @click="closeRowMenu(); handleOpenVersions(wf)"
                          class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                        >
                          <History class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                          <span>{{ locale === 'zh' ? '历史版本' : 'Versions' }}</span>
                        </button>
                        <button
                          type="button"
                          @click="closeRowMenu(); handleDuplicate(wf)"
                          class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                        >
                          <Copy class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                          <span>{{ locale === 'zh' ? '复制工作流' : 'Duplicate' }}</span>
                        </button>
                        <button
                          type="button"
                          @click="closeRowMenu(); handleCopyWorkflowRecipe(wf)"
                          class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                        >
                          <Share2 class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                          <span>{{ locale === 'zh' ? '复制分享口令' : 'Copy Recipe' }}</span>
                        </button>
                        <div class="my-1 border-t border-[var(--tg-border)]"></div>
                        <button
                          type="button"
                          @click="closeRowMenu(); handleDelete(wf)"
                          class="w-full px-2.5 py-1.5 rounded text-left text-rose-400 hover:bg-rose-500/12 flex items-center gap-2 cursor-pointer"
                        >
                          <Trash2 class="w-3.5 h-3.5" />
                          <span>{{ locale === 'zh' ? '删除' : 'Delete' }}</span>
                        </button>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- Desktop Inline Error Summary (shown directly when last run failed) -->
                <div
                  v-if="!isWorkflowRunning(wf) && wf.last_run && wf.last_run.success === false && wf.last_run.state !== 'cancelled' && wf.last_run.error_summary"
                  class="hidden md:block mt-1 pl-6 text-[11px] font-mono text-rose-400/90 truncate"
                  :title="wf.last_run.error_summary"
                >
                  {{ wf.last_run.error_summary }}
                </div>

                <!-- Desktop Status Capsules (only when Wave 1-7 advanced modes are active) -->
                <div
                  v-if="hasWorkflowStatusCapsules(wf)"
                  class="hidden md:flex flex-wrap items-center gap-1.5 pl-4 mt-1.5"
                >
                  <span
                    v-if="wf.snipe_enabled"
                    class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/12 text-amber-300 border border-amber-500/25"
                  >
                    ⚡ {{ wf.snipe_time || wf.schedule_time || '00:00:00' }}
                  </span>
                  <span
                    v-if="wf.max_accounts_per_run && wf.max_accounts_per_run > 0"
                    class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-sky-500/12 text-sky-300 border border-sky-500/25"
                  >
                    {{ locale === 'zh' ? `波次 ${wf.max_accounts_per_run}号` : `Wave ${wf.max_accounts_per_run}` }}
                  </span>
                  <span
                    v-if="wf.referral_mode && wf.referral_mode !== 'off'"
                    class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-violet-500/12 text-violet-300 border border-violet-500/25"
                  >
                    {{
                      wf.referral_mode === 'star'
                        ? (locale === 'zh' ? '星型互助' : 'Star')
                        : (locale === 'zh' ? '环形互助' : 'Ring')
                    }}
                  </span>
                  <span
                    v-if="wf.next_cooldown_at && formatCooldownClock(wf.next_cooldown_at)"
                    class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-cyan-500/12 text-cyan-300 border border-cyan-500/25"
                  >
                    {{
                      locale === 'zh'
                        ? `冷却预约 ${formatCooldownClock(wf.next_cooldown_at)}`
                        : `CD ${formatCooldownClock(wf.next_cooldown_at)}`
                    }}
                  </span>
                </div>

                <!-- Mobile Row (< md, compact 2-row layout) -->
                <div class="md:hidden space-y-1.5">
                  <div class="flex items-center gap-1.5 min-w-0">
                    <span class="w-2 h-2 rounded-full shrink-0" :class="getRowDotClass(wf)"></span>
                    <Star v-if="wf.pinned" class="w-3 h-3 text-amber-400 fill-amber-400 shrink-0" />
                    <span class="text-[13px] font-medium text-[var(--tg-text)] truncate flex-1">{{ wf.name }}</span>
                    <span
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono border shrink-0"
                      :class="
                        wf.trigger_mode === 'manual' || wf.enabled === false
                          ? 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
                          : 'bg-emerald-500/10 text-emerald-400 border-emerald-500/25'
                      "
                    >
                      {{ formatListTime(wf) }}
                    </span>
                  </div>
                  <div class="flex items-center justify-between gap-2 pl-3.5">
                    <div class="flex items-center gap-1.5 min-w-0 text-[11px] text-[var(--tg-muted)]">
                      <span class="font-mono truncate">{{ getPrimaryTargetLabel(wf) }}</span>
                    <span
                      v-for="tg in getWorkflowTagBadges(wf).slice(0, 2)"
                      :key="`dtg_${wf.id}_${tg}`"
                      class="px-1 py-0 rounded text-[10px] font-mono bg-[var(--tg-accent-soft)] text-[var(--tg-accent)] shrink-0"
                    >
                      #{{ tg }}
                    </span>
                      <span class="font-mono opacity-75 shrink-0">{{ (wf.steps || []).length }}{{ locale === 'zh' ? '步' : 's' }}</span>
                      <span
                        v-if="isWorkflowQueued(wf)"
                        class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30 animate-pulse shrink-0"
                      >
                        {{ locale === 'zh' ? '排队中' : 'Queued' }}<template v-if="getWorkflowQueuePos(wf) > 0"> #{{ getWorkflowQueuePos(wf) }}</template>
                      </span>
                      <span
                        v-else-if="isWorkflowRunning(wf)"
                        class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 animate-pulse shrink-0"
                      >
                        {{ locale === 'zh' ? '运行中' : 'Running' }}
                      </span>
                      <span
                        v-else-if="isRanToday(wf)"
                        class="px-1.5 py-0.5 rounded text-[10px] font-mono shrink-0"
                        :class="wf.last_run?.success ? 'bg-emerald-500/10 text-emerald-400' : 'bg-rose-500/12 text-rose-400'"
                        :title="wf.last_run?.error_summary || ''"
                      >
                        {{ wf.last_run?.success ? (locale === 'zh' ? '成功' : 'OK') : (locale === 'zh' ? '异常' : 'Err') }}
                      </span>
                    </div>
                    <div class="flex items-center gap-1.5 shrink-0" @click.stop>
                      <button
                        v-if="wf.trigger_mode !== 'monitor' && isWorkflowRunning(wf)"
                        type="button"
                        @click="handleQuickStop(wf)"
                        class="h-6.5 px-2.5 rounded text-[11px] font-medium bg-rose-500/15 text-rose-300 border border-rose-500/35 hover:bg-rose-500/25 inline-flex items-center gap-1 transition-colors cursor-pointer"
                      >
                        <Square class="w-2.5 h-2.5 fill-current" />
                        <span>{{ locale === 'zh' ? '停止' : 'Stop' }}</span>
                      </button>
                      <button
                        v-else-if="wf.trigger_mode !== 'monitor'"
                        type="button"
                        @click="handleQuickRun(wf)"
                        class="tg-btn-soft h-6.5 px-2.5 rounded text-[11px] inline-flex items-center gap-1 cursor-pointer"
                      >
                        <Play class="w-2.5 h-2.5 fill-current" />
                        <span>{{ locale === 'zh' ? '运行' : 'Run' }}</span>
                      </button>
                      <button
                        v-if="wf.trigger_mode !== 'manual'"
                        type="button"
                        role="switch"
                        :aria-checked="wf.enabled !== false"
                        :data-checked="wf.enabled !== false"
                        :disabled="Boolean(togglingEnabledIds[wf.id])"
                        @click="handleToggleEnabled(wf)"
                        class="tg-switch disabled:opacity-50"
                        :title="wf.enabled !== false ? (locale === 'zh' ? '点击暂停调度' : 'Pause schedule') : (locale === 'zh' ? '点击启用调度' : 'Enable schedule')"
                      ></button>
                      <div class="relative" data-row-menu>
                        <button
                          type="button"
                          @click="toggleRowMenu(wf.id)"
                          class="tg-dock-btn w-6.5 h-6.5 rounded inline-flex items-center justify-center cursor-pointer"
                          :class="openRowMenuId === wf.id ? 'bg-[var(--tg-subtle)] text-[var(--tg-text)]' : ''"
                          :aria-label="locale === 'zh' ? '更多操作' : 'Row actions'"
                        >
                          <MoreHorizontal class="w-4 h-4" />
                        </button>
                        <div
                          v-if="openRowMenuId === wf.id"
                          role="menu"
                          class="absolute right-0 top-full mt-1 z-40 w-44 rounded tg-glass p-1 text-xs space-y-0.5"
                        >
                          <button
                            type="button"
                            @click="closeRowMenu(); handleTogglePinned(wf)"
                            class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                          >
                            <Star class="w-3.5 h-3.5" :class="wf.pinned ? 'text-amber-400 fill-amber-400' : 'text-[var(--tg-muted)]'" />
                            <span>{{ wf.pinned ? (locale === 'zh' ? '取消置顶' : 'Unpin') : (locale === 'zh' ? '置顶' : 'Pin') }}</span>
                          </button>
                          <button
                            type="button"
                            @click="closeRowMenu(); handleOpenHeal(wf)"
                            class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                          >
                            <Wrench class="w-3.5 h-3.5" :class="(wf.consecutive_failures || 0) > 0 || wf.last_failure_snapshot ? 'text-amber-400' : 'text-[var(--tg-muted)]'" />
                            <span>{{ t('workflows.heal.title') }}</span>
                          </button>
                          <button
                            type="button"
                            @click="closeRowMenu(); handleOpenVersions(wf)"
                            class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                          >
                            <History class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                            <span>{{ locale === 'zh' ? '历史版本' : 'Versions' }}</span>
                          </button>
                          <button
                            type="button"
                            @click="closeRowMenu(); handleDuplicate(wf)"
                            class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                          >
                            <Copy class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                            <span>{{ locale === 'zh' ? '复制工作流' : 'Duplicate' }}</span>
                          </button>
                          <button
                            type="button"
                            @click="closeRowMenu(); handleCopyWorkflowRecipe(wf)"
                            class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2 cursor-pointer"
                          >
                            <Share2 class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                            <span>{{ locale === 'zh' ? '复制分享口令' : 'Copy Recipe' }}</span>
                          </button>
                          <div class="my-1 border-t border-[var(--tg-border)]"></div>
                          <button
                            type="button"
                            @click="closeRowMenu(); handleDelete(wf)"
                            class="w-full px-2.5 py-1.5 rounded text-left text-rose-400 hover:bg-rose-500/12 flex items-center gap-2 cursor-pointer"
                          >
                            <Trash2 class="w-3.5 h-3.5" />
                            <span>{{ locale === 'zh' ? '删除' : 'Delete' }}</span>
                          </button>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div
                    v-if="hasWorkflowStatusCapsules(wf)"
                    class="flex flex-wrap items-center gap-1 pl-3.5"
                  >
                    <span
                      v-if="wf.snipe_enabled"
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/12 text-amber-300 border border-amber-500/25"
                    >
                      ⚡ {{ wf.snipe_time || wf.schedule_time || '00:00:00' }}
                    </span>
                    <span
                      v-if="wf.max_accounts_per_run && wf.max_accounts_per_run > 0"
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-sky-500/12 text-sky-300 border border-sky-500/25"
                    >
                      {{ locale === 'zh' ? `波次 ${wf.max_accounts_per_run}号` : `Wave ${wf.max_accounts_per_run}` }}
                    </span>
                    <span
                      v-if="wf.referral_mode && wf.referral_mode !== 'off'"
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-violet-500/12 text-violet-300 border border-violet-500/25"
                    >
                      {{
                        wf.referral_mode === 'star'
                          ? (locale === 'zh' ? '星型互助' : 'Star')
                          : (locale === 'zh' ? '环形互助' : 'Ring')
                      }}
                    </span>
                    <span
                      v-if="wf.next_cooldown_at && formatCooldownClock(wf.next_cooldown_at)"
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-cyan-500/12 text-cyan-300 border border-cyan-500/25"
                    >
                      {{
                        locale === 'zh'
                          ? `冷却预约 ${formatCooldownClock(wf.next_cooldown_at)}`
                          : `CD ${formatCooldownClock(wf.next_cooldown_at)}`
                      }}
                    </span>
                  </div>
                  <div
                    v-if="!isWorkflowRunning(wf) && wf.last_run && wf.last_run.success === false && wf.last_run.state !== 'cancelled' && wf.last_run.error_summary"
                    class="pl-3.5 text-[11px] font-mono text-rose-400/90 truncate"
                    :title="wf.last_run.error_summary"
                  >
                    {{ wf.last_run.error_summary }}
                  </div>
                </div>
              </div>
            </div>
          </template>
        </section>
      </div>

      <!-- Floating Bottom Bulk Action Pill (Linear-style multi-select) -->
      <Transition
        enter-active-class="transition duration-160 ease-out"
        enter-from-class="opacity-0 translate-y-3 scale-95"
        enter-to-class="opacity-100 translate-y-0 scale-100"
        leave-active-class="transition duration-120 ease-in"
        leave-from-class="opacity-100 translate-y-0 scale-100"
        leave-to-class="opacity-0 translate-y-3 scale-95"
      >
        <div
          v-if="selectedWorkflowIds.length > 0"
          class="fixed bottom-18 md:bottom-6 left-1/2 -translate-x-1/2 z-40 tg-glass rounded px-3 py-1.5 flex items-center gap-1.5 text-xs border border-[var(--tg-border-strong)]"
        >
          <span class="px-2 font-medium text-[var(--tg-text)] whitespace-nowrap">
            {{ locale === 'zh' ? `已选 ${selectedWorkflowIds.length} 项` : `${selectedWorkflowIds.length} selected` }}
          </span>
          <span class="w-px h-4 bg-[var(--tg-border)]"></span>
          <button
            type="button"
            :disabled="batchBusy"
            @click="handleBatchSelectedAction('run')"
            class="h-7 px-2.5 rounded text-emerald-300 hover:bg-emerald-500/15 inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
          >
            <Play class="w-3 h-3 fill-current" />
            <span>{{ locale === 'zh' ? '运行' : 'Run' }}</span>
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            @click="handleBatchSelectedAction('enable')"
            class="h-7 px-2.5 rounded text-[var(--tg-text)] hover:bg-[var(--tg-hover)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
          >
            <Power class="w-3 h-3 text-emerald-400" />
            <span>{{ locale === 'zh' ? '启用' : 'Enable' }}</span>
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            @click="handleBatchSelectedAction('disable')"
            class="h-7 px-2.5 rounded text-[var(--tg-text)] hover:bg-[var(--tg-hover)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
          >
            <Power class="w-3 h-3 text-amber-400" />
            <span>{{ locale === 'zh' ? '暂停' : 'Pause' }}</span>
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            @click="handleBatchSelectedAction('delete')"
            class="h-7 px-2.5 rounded text-rose-400 hover:bg-rose-500/15 inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
          >
            <Trash2 class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '删除' : 'Delete' }}</span>
          </button>
          <button
            type="button"
            @click="clearWorkflowSelection"
            class="w-7 h-7 rounded inline-flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-hover)] cursor-pointer"
            :aria-label="locale === 'zh' ? '取消选择' : 'Clear selection'"
          >
            <X class="w-3.5 h-3.5" />
          </button>
        </div>
      </Transition>
    </div>

    <!-- ==================== MODE 2: CENTERED WORKFLOW STUDIO ==================== -->
    <div v-else class="flex-1 min-h-0 w-full flex flex-col overflow-hidden md:py-3.5">
      <div class="tg-container !px-0 md:!px-6 lg:!px-8 flex-1 min-h-0 flex flex-col">
        <div class="flex-1 min-h-0 w-full flex flex-col overflow-hidden bg-[var(--tg-surface)] md:rounded md:border md:border-[var(--tg-border)]">
          <WorkflowCanvasEditor
            :key="editorKey"
            :workflow="activeEditorWorkflow"
            :initialCategory="creatingCategory"
            :availableWorkflows="workflows.map((w) => ({ id: w.id, name: w.name }))"
            :embedded="true"
            :openAiOnMount="openAiOnNextMount"
            :isRunning="isDebugging"
            :activeStepId="liveStatus?.current_step_id || null"
            :failedStepId="liveStatus?.failed_step_id || null"
            :completedStepIds="liveStatus?.completed_step_ids || []"
            :focusStepSignal="focusStepSignal"
            :logDrawerOpen="logDrawerOpen"
            :overlayOpen="Boolean(props.activeOverlay) || showLogsModal"
            @saved="handleCanvasSaved"
            @dirty-change="canvasDirty = $event"
            @stop-debug="handleStopDebug"
          >
            <!-- Editor Top-Left Slot: Clean Back-to-List Button (Title is now inline-editable inside canvas header) -->
            <template #switcher>
              <div class="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  @click="backToOverview()"
                  class="tg-dock-btn inline-flex items-center gap-1 h-7.5 px-2 rounded text-xs font-medium cursor-pointer"
                  :title="locale === 'zh' ? '返回工作流列表' : 'Back to list'"
                >
                  <ArrowLeft class="w-3.5 h-3.5 shrink-0" />
                  <span class="hidden sm:inline">{{ locale === 'zh' ? '列表' : 'List' }}</span>
                </button>
                <span class="w-px h-4 bg-[var(--tg-border)] shrink-0"></span>
              </div>
            </template>

      <!-- Bottom-Right Slot: Collapsible History & Live Log Drawer (Lazy Component) -->
      <template #log-drawer>
        <Transition
          enter-active-class="transition duration-150 ease-out"
          enter-from-class="opacity-0 translate-y-2 scale-95"
          enter-to-class="opacity-100 translate-y-0 scale-100"
          leave-active-class="transition duration-100 ease-in"
          leave-from-class="opacity-100 translate-y-0 scale-100"
          leave-to-class="opacity-0 translate-y-2 scale-95"
        >
          <WorkflowLogDrawer
            v-if="logDrawerOpen"
            variant="desktop"
            :workflowName="selectedWorkflow?.name || ''"
            :hasSelectedWorkflow="Boolean(selectedWorkflow)"
            :isDebugging="isDebugging"
            :drawerMode="drawerMode"
            :logErrorsOnly="logErrorsOnly"
            :logAccountFilter="logAccountFilter"
            :drawerAccountOptions="drawerAccountOptions"
            :runProgress="runProgress"
            :liveLogs="liveLogs"
            :filteredLiveLogs="filteredLiveLogs"
            :recentHistoryLogs="recentHistoryLogs"
            :filteredRecentHistoryLogs="filteredRecentHistoryLogs"
            :loadingRecentLogs="loadingRecentLogs"
            :failedStepId="liveStatus?.failed_step_id || null"
            :hasFailedAccountsToRetry="hasFailedAccountsToRetry"
            :checkingHealth="checkingHealth"
            :runningDryRun="runningDryRun"
            :applyingPatchId="applyingPatchId"
            :healthReport="healthReport"
            :diagnosisReport="diagnosisReport"
            :dryRunResult="dryRunResult"
            :isLogErrorLine="isLogErrorLine"
            :formatLogTime="formatLogTime"
            @close="logDrawerOpen = false"
            @toggle-check="drawerMode === 'check' ? (drawerMode = 'logs') : runWorkflowCheck()"
            @locate-failed="focusFailedStep(false)"
            @stop-debug="handleStopDebug"
            @retry-failed="handleRetryFailedAccounts"
            @refresh="refreshLogDrawer"
            @open-full-logs="openFullLogsModal"
            @update:logErrorsOnly="logErrorsOnly = $event"
            @update:logAccountFilter="logAccountFilter = $event"
            @dry-run="handleDryRun"
            @apply-auto-fix="handleApplyAutoFix"
            @open-logs-page="logDrawerOpen = false; emit('open-overlay', 'logs')"
          />
        </Transition>
      </template>
      <!-- Bottom-Right Slot: Compact Execution Log & Check Toggle -->
      <template #log-toggle>
        <button
          type="button"
          @click="toggleLogDrawer"
          class="h-8 px-3 rounded tg-glass text-xs font-medium leading-none inline-flex items-center gap-2 transition-colors shrink-0 whitespace-nowrap"
          :class="
            logDrawerOpen
              ? 'border-emerald-400/40 text-[var(--tg-text)]'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
          "
          :title="locale === 'zh' ? '查看实时日志与配置预检' : 'Execution Logs & Check'"
        >
          <Terminal class="w-3.5 h-3.5 shrink-0" :class="isDebugging ? 'text-emerald-400 animate-pulse' : logDrawerOpen ? 'text-emerald-400' : ''" />
          <span>{{ locale === 'zh' ? '执行日志' : 'Logs' }}</span>
          <span
            class="w-1.5 h-1.5 rounded-full shrink-0"
            :class="isDebugging ? 'bg-emerald-400 animate-pulse' : liveStatus?.failed_step_id ? 'bg-rose-400' : 'bg-emerald-400/80'"
          ></span>
        </button>
      </template>
    </WorkflowCanvasEditor>
        </div>
      </div>
    </div>

    <!-- Mobile Compact Editor Log Button (< md, floats cleanly above mobile bottom bar) -->
    <button
      v-if="viewMode === 'editor'"
      type="button"
      @click="toggleLogDrawer"
      class="md:hidden fixed bottom-16 right-3 z-30 h-8 px-3 rounded tg-glass text-xs font-medium inline-flex items-center gap-1.5"
      :class="logDrawerOpen ? 'border-emerald-400/40 text-[var(--tg-text)]' : 'text-[var(--tg-muted)]'"
    >
      <Terminal class="w-3.5 h-3.5 shrink-0" :class="isDebugging ? 'text-emerald-400 animate-pulse' : logDrawerOpen ? 'text-emerald-400' : ''" />
      <span>{{ locale === 'zh' ? '日志' : 'Logs' }}</span>
    </button>

    <!-- Mobile Floating Log Drawer (< md, lazy shared component) -->
    <WorkflowLogDrawer
      v-if="viewMode === 'editor' && logDrawerOpen"
      variant="mobile"
      :workflowName="selectedWorkflow?.name || ''"
      :hasSelectedWorkflow="Boolean(selectedWorkflow)"
      :isDebugging="isDebugging"
      :drawerMode="drawerMode"
      :logErrorsOnly="logErrorsOnly"
      :logAccountFilter="logAccountFilter"
      :drawerAccountOptions="drawerAccountOptions"
      :runProgress="runProgress"
      :liveLogs="liveLogs"
      :filteredLiveLogs="filteredLiveLogs"
      :recentHistoryLogs="recentHistoryLogs"
      :filteredRecentHistoryLogs="filteredRecentHistoryLogs"
      :loadingRecentLogs="loadingRecentLogs"
      :failedStepId="liveStatus?.failed_step_id || null"
      :hasFailedAccountsToRetry="hasFailedAccountsToRetry"
      :checkingHealth="checkingHealth"
      :runningDryRun="runningDryRun"
      :applyingPatchId="applyingPatchId"
      :healthReport="healthReport"
      :diagnosisReport="diagnosisReport"
      :dryRunResult="dryRunResult"
      :isLogErrorLine="isLogErrorLine"
      :formatLogTime="formatLogTime"
      @close="logDrawerOpen = false"
      @toggle-check="drawerMode === 'check' ? (drawerMode = 'logs') : runWorkflowCheck()"
      @locate-failed="focusFailedStep(true)"
      @stop-debug="handleStopDebug"
      @retry-failed="handleRetryFailedAccounts"
      @refresh="refreshLogDrawer"
      @open-full-logs="openFullLogsModal"
      @update:logErrorsOnly="logErrorsOnly = $event"
      @update:logAccountFilter="logAccountFilter = $event"
      @dry-run="handleDryRun"
      @apply-auto-fix="handleApplyAutoFix"
      @open-logs-page="logDrawerOpen = false; emit('open-overlay', 'logs')"
    />
    <!-- Full History Logs Modal -->
    <WorkflowLogsModal
      :isOpen="showLogsModal"
      :workflow="logsWorkflow"
      :liveMode="isDebugging"
      @close="showLogsModal = false"
      @updated="loadAll(false)"
    />

    <!-- Import Shareable Recipe Modal (Lazy Chunk) -->
    <WorkflowRecipeModal
      v-if="showRecipeModal"
      :isOpen="showRecipeModal"
      @close="showRecipeModal = false"
      @imported="loadAll(false)"
    />

    <!-- Built-in Template Gallery Modal (Lazy Chunk) -->
    <WorkflowTemplateGalleryModal
      v-if="showTemplateGalleryModal"
      :isOpen="showTemplateGalleryModal"
      @close="showTemplateGalleryModal = false"
      @created="handleTemplateCreated"
    />

    <!-- AI Self-Heal Diff Modal (Lazy Chunk) -->
    <WorkflowHealDiffModal
      v-if="showHealModal"
      :isOpen="showHealModal"
      :loading="healLoading"
      :applying="healApplying"
      :proposal="healProposal"
      @close="showHealModal = false"
      @apply="handleApplyHeal"
    />

    <!-- Workflow Version History & Rollback Modal (Lazy Chunk) -->
    <WorkflowVersionsModal
      v-if="showVersionsModal && versionsTargetWf"
      :isOpen="showVersionsModal"
      :workflowId="versionsTargetWf.id"
      :workflowName="versionsTargetWf.name"
      @close="showVersionsModal = false"
      @rolled-back="loadAll(false)"
    />

    <!-- 24h Schedule Timeline & Stagger Preview Modal (Lazy Chunk) -->
    <WorkflowScheduleTimelineModal
      v-if="showScheduleTimelineModal"
      :isOpen="showScheduleTimelineModal"
      @close="showScheduleTimelineModal = false"
      @applied="loadAll(false)"
    />
  </div>
</template>
