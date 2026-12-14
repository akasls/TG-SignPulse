<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Workflow,
  Play,
  FileText,
  Edit2,
  Trash2,
  Plus,
  Copy,
  ChevronRight,
  Bot,
  Sparkles,
  UserPlus,
  ShieldCheck,
  Send,
  MousePointerClick,
  CheckCircle2,
  Clock,
  Shuffle,
  Hand,
  Users,
  Radio,
  Power,
  AtSign,
  Forward,
  Bell,
  Reply,
  Search,
  Upload,
  Download,
  ArrowRightLeft,
  CalendarClock,
  GitBranch,
  Loader2,
  ArrowLeft,
  MessageSquare,
  CheckSquare,
  SlidersHorizontal,
  ExternalLink,
  RotateCcw,
  Square,
  RefreshCw,
  AlertTriangle,
  ShieldAlert,
  ChevronDown,
  ChevronUp,
  Terminal,
  X,
  Layers,
  Globe,
  FlaskConical,
  Wrench,
  Pin,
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
  validateWorkflowHealth,
  diagnoseWorkflowFailures,
  applyWorkflowAutoFix,
  retryFailedWorkflowAccounts,
  exportSingleWorkflow,
  batchWorkflowAction,
  importWorkflowsBatch,
  migrateLegacySignTask,
  aiGenerateWorkflow,
  nlEditWorkflow,
  listSignTasks,
  deleteSignTask,
  startSignTaskRun,
  listAccounts,
  type AIGenerateWorkflowResult,
  type WorkflowCategory,
  type WorkflowDiagnosisReport,
  type WorkflowHealthReport,
  type WorkflowHistoryItem,
  type WorkflowItem,
  type WorkflowRunStatus,
  type WorkflowStep,
  type WorkflowStepType,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import {
  resolveWorkflowCategory,
  cleanTargetDisplay,
  collectWorkflowTargets,
  formatRelativeCountdown,
} from '../composables/useWorkflowMeta'
import { useAutomationHandoffStore } from '../stores/automationHandoff'
import Modal from '../components/Modal.vue'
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
const TargetChatDrawer = defineAsyncComponent({
  loader: () => import('../components/workflows/TargetChatDrawer.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})
const TemplateGalleryModal = defineAsyncComponent({
  loader: () => import('../components/workflows/TemplateGalleryModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})
const DryRunModal = defineAsyncComponent({
  loader: () => import('../components/workflows/DryRunModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})
const ScheduleTimelineModal = defineAsyncComponent({
  loader: () => import('../components/workflows/ScheduleTimelineModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})
const EditTaskModal = defineAsyncComponent({
  loader: () => import('../components/tasks/EditTaskModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})
const TaskLogsModal = defineAsyncComponent({
  loader: () => import('../components/tasks/TaskLogsModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 150,
})

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()
const handoffStore = useAutomationHandoffStore()

// Category filter: 'all' | 'scheduled' | 'monitor' | 'workflow'
const activeCategory = ref<'all' | WorkflowCategory>('all')
const statusFilter = ref<'all' | 'pinned' | 'enabled' | 'paused' | 'failed'>('all')
const searchQuery = ref('')

const workflows = ref<WorkflowItem[]>([])
const allAccounts = ref<string[]>([])
const pageLoading = ref(true)

// Master-detail selection (Scheme D Telegram-native split)
const selectedWorkflowId = ref<string | null>(null)
const mobileDetailOpen = ref(false)
const batchSelectMode = ref(false)
const selectedWfIds = ref<string[]>([])
const batchBusy = ref(false)
const showCreateMenu = ref(false)
const showToolsMenu = ref(false)

// Full-workspace Canvas Editor
const showCanvasEditor = ref(false)
const editingWorkflow = ref<WorkflowItem | null>(null)
const creatingCategory = ref<WorkflowCategory>('scheduled')

// Modals & Inline Detail Workspace
const showWfLogsModal = ref(false)
const logsWorkflow = ref<WorkflowItem | null>(null)
const logsLiveMode = ref(false)
const runMenuOpen = ref(false)

const detailTab = ref<'overview' | 'logs'>('overview')
const healthReport = ref<WorkflowHealthReport | null>(null)
const healthChecking = ref(false)
const retryingFailed = ref(false)
const diagnosisReport = ref<WorkflowDiagnosisReport | null>(null)
const diagnosing = ref(false)
const applyingFixId = ref<string | null>(null)

const handleDiagnoseWorkflow = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || diagnosing.value) return
  diagnosing.value = true
  try {
    diagnosisReport.value = await diagnoseWorkflowFailures(token, wf.id)
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '智能排障失败' : 'Diagnosis failed'))
  } finally {
    diagnosing.value = false
  }
}

const handleApplyAutoFix = async (wf: WorkflowItem, patchId: string) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || applyingFixId.value) return
  applyingFixId.value = patchId
  try {
    const res = await applyWorkflowAutoFix(token, wf.id, patchId)
    toast.success(res.summary || (locale.value === 'zh' ? '已一键应用修复' : 'Auto-fix applied'))
    await loadAll()
    await handleDiagnoseWorkflow(res.workflow || wf)
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '应用修复失败' : 'Auto-fix failed'))
  } finally {
    applyingFixId.value = null
  }
}

const inlineRunStatus = ref<WorkflowRunStatus | null>(null)
const inlineHistory = ref<WorkflowHistoryItem[]>([])
const inlineLogsLoading = ref(false)
const expandedHistoryKey = ref<string | null>(null)
let inlinePollTimer: number | null = null

const showTargetDrawer = ref(false)
const targetDrawerValue = ref('')
const showTemplateGallery = ref(false)
const showDryRunModal = ref(false)
const showScheduleModal = ref(false)

// Legacy Sign Tasks
const legacyTasks = ref<any[]>([])
const showLegacyEditModal = ref(false)
const editingLegacyTask = ref<any>(null)
const showLegacyLogsModal = ref(false)
const logsLegacyTask = ref<any>(null)
const logsLegacyRunAccount = ref('')
const migratingLegacyName = ref('')

// Export / Import
const showExportModal = ref(false)
const exportWorkflowName = ref('')
const exportJsonText = ref('')
const showImportModal = ref(false)
const importJsonText = ref('')
const importConflictMode = ref<'rename' | 'skip' | 'overwrite'>('rename')
const importingSingle = ref(false)

const importPreview = computed(() => {
  const raw = importJsonText.value.trim()
  if (!raw) return { items: [] as any[], error: '', conflictCount: 0 }
  let parsed: any
  try {
    parsed = JSON.parse(raw)
  } catch {
    return {
      items: [] as any[],
      error: locale.value === 'zh' ? 'JSON 格式不正确，请检查括号与引号' : 'Invalid JSON syntax',
      conflictCount: 0,
    }
  }
  let list: any[] = []
  if (Array.isArray(parsed)) {
    list = parsed
  } else if (parsed && Array.isArray(parsed.workflows)) {
    list = parsed.workflows
  } else if (parsed && parsed.workflow && typeof parsed.workflow === 'object') {
    list = [parsed.workflow]
  } else if (parsed && typeof parsed === 'object' && Array.isArray(parsed.steps)) {
    list = [parsed]
  }
  const valid = list.filter((it) => it && typeof it === 'object' && Array.isArray(it.steps) && it.steps.length > 0)
  if (!valid.length) {
    return {
      items: [] as any[],
      error: locale.value === 'zh' ? '未识别到包含 steps 的有效工作流数据' : 'No valid workflows with steps found',
      conflictCount: 0,
    }
  }
  const existingNames = new Set(workflows.value.map((w) => (w.name || '').trim()))
  const mapped = valid.map((it, idx) => {
    const nm = String(it.name || (locale.value === 'zh' ? `导入的任务 ${idx + 1}` : `Imported ${idx + 1}`)).trim()
    const targets = Array.isArray(it.target_bots) && it.target_bots.length
      ? it.target_bots.join(', ')
      : String(it.target_bot || it.monitor_config?.keywords || '-')
    return {
      raw: it,
      name: nm,
      stepsCount: it.steps.length,
      triggerMode: it.trigger_mode || 'daily',
      targetSummary: targets,
      hasConflict: existingNames.has(nm),
    }
  })
  return {
    items: mapped,
    error: '',
    conflictCount: mapped.filter((m) => m.hasConflict).length,
  }
})

// Natural-language workflow generator modal
const showAiModal = ref(false)
const aiPrompt = ref('')
const aiGenerating = ref(false)
const aiSavingDirect = ref(false)
const aiResult = ref<AIGenerateWorkflowResult | null>(null)

// Conversational NL refinement composer (bottom of Detail pane)
interface EditThreadMsg {
  id: string
  role: 'user' | 'system'
  text: string
  meta?: string
}
const nlEditInput = ref('')
const nlEditing = ref(false)
const editThreadByWf = ref<Record<string, EditThreadMsg[]>>({})

const stepIcons: Record<WorkflowStepType, any> = {
  start_bot: Bot,
  auto_join_required: Sparkles,
  join_chat: UserPlus,
  verify_group: ShieldCheck,
  click_button: MousePointerClick,
  send_message: Send,
  check_result: CheckCircle2,
  condition: GitBranch,
  switch_target: ArrowRightLeft,
  forward_message: Forward,
  push_notify: Bell,
  reply_message: Reply,
  ai_reply: Sparkles,
  http_request: Globe,
  wait: Clock,
}

const aiExamplePrompts = [
  {
    labelZh: '多Bot定时签到',
    labelEn: 'Multi-Bot Check-in',
    textZh: '每天早上 8:00 给 @emby_bot 和 @cloud_bot 点击「签到」并过验证，检查包含签到成功并提取积分',
    textEn: 'Daily at 08:00 click check-in on @emby_bot and @cloud_bot, pass verification and check success',
  },
  {
    labelZh: '关键词监控转发',
    labelEn: 'Keyword Monitor',
    textZh: '监控群里出现 抽奖、红包、兑换码 时，排除广告，自动转发到收藏夹并推送通知',
    textEn: 'Monitor keywords giveaway, code, exclude ad, forward to Saved Messages and push notify',
  },
  {
    labelZh: '双Bot一条龙串联',
    labelEn: 'Chained Multi-Bot',
    textZh: '每天 08:00-09:30 随机时段，先给 @bot_a 发送 /checkin，再切到 @bot_b 点击「领奖励」',
    textEn: 'Randomly between 08:00-09:30 send /checkin to @bot_a then switch to @bot_b and click reward',
  },
  {
    labelZh: '自动加群过验证',
    labelEn: 'Auto Join & Verify',
    textZh: '打开 @airdrop_bot 自动提取需要加入的群组并加群过验证',
    textEn: 'Open @airdrop_bot, auto extract required groups and join with verification',
  },
]

const categoryCounts = computed(() => {
  let scheduled = 0
  let monitor = 0
  let workflow = 0
  for (const w of workflows.value) {
    const c = resolveWorkflowCategory(w)
    if (c === 'scheduled') scheduled++
    else if (c === 'monitor') monitor++
    else workflow++
  }
  return { all: workflows.value.length, scheduled, monitor, workflow }
})

const visibleWorkflows = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return workflows.value
    .filter((wf) => {
      if (activeCategory.value !== 'all' && resolveWorkflowCategory(wf) !== activeCategory.value) {
        return false
      }
      if (statusFilter.value === 'pinned' && !wf.pinned) return false
      if (statusFilter.value === 'enabled' && wf.enabled === false) return false
      if (statusFilter.value === 'paused' && wf.enabled !== false) return false
      if (statusFilter.value === 'failed') {
        if (!wf.last_run || wf.last_run.success !== false || wf.last_run.state === 'cancelled') return false
      }
      if (!q) return true
      const haystack = [
        wf.name,
        wf.description || '',
        wf.target_bot || '',
        ...(wf.target_bots || []),
        ...(wf.steps || []).map((s) => s.target || ''),
        wf.monitor_config?.keywords || '',
        wf.monitor_config?.listen_chats || '',
        ...(wf.account_names || []),
      ]
        .join(' ')
        .toLowerCase()
      return haystack.includes(q)
    })
    .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)))
})

const selectedWorkflow = computed<WorkflowItem | null>(() => {
  if (!selectedWorkflowId.value) return visibleWorkflows.value[0] || null
  return (
    workflows.value.find((w) => w.id === selectedWorkflowId.value) ||
    visibleWorkflows.value[0] ||
    null
  )
})

const selectedEditThread = computed<EditThreadMsg[]>(() => {
  const wf = selectedWorkflow.value
  if (!wf) return []
  return editThreadByWf.value[wf.id] || []
})

const nlQuickSuggestions = computed(() => {
  const wf = selectedWorkflow.value
  if (!wf) return []
  if (wf.trigger_mode === 'monitor') {
    return locale.value === 'zh'
      ? ['加关键词 福利', '最后加一步转发到收藏夹', '最后加一步推送通知', wf.enabled === false ? '启用任务' : '暂停任务']
      : ['Add keyword promo', 'Forward to Saved Messages', 'Add push notify', wf.enabled === false ? 'Enable' : 'Pause']
  }
  return locale.value === 'zh'
    ? ['改成每天 09:30 执行', '改为 08:00-09:30 随机', '加一步智能过验证', '最后加一步推送通知', wf.enabled === false ? '启用任务' : '暂停任务']
    : ['Change to daily 09:30', 'Random 08:00-09:30', 'Add smart verify', 'Add push notify']
})

const selectWorkflowItem = (wf: WorkflowItem) => {
  selectedWorkflowId.value = wf.id
  mobileDetailOpen.value = true
  runMenuOpen.value = false
}

const formatTargetBotBadge = (wf: WorkflowItem): string => {
  if (wf.trigger_mode === 'monitor') {
    const kws = (wf.monitor_config?.keywords || '').trim()
    if (!kws) return ''
    const parts = kws.split(/[\n,，]+/).map((s) => s.trim()).filter(Boolean)
    return parts.length > 1 ? `${parts[0]} +${parts.length - 1}` : parts[0] || ''
  }
  const targets = collectWorkflowTargets(wf)
  if (!targets.length) return ''
  return targets.length > 1 ? `${targets[0]} +${targets.length - 1}` : targets[0]
}

const formatTargetBotTooltip = (wf: WorkflowItem): string => {
  if (wf.trigger_mode === 'monitor') return wf.monitor_config?.keywords || ''
  return collectWorkflowTargets(wf).join(' · ')
}

const formatWeekdaysBadge = (days?: number[]): string => {
  if (!days || !days.length || days.length >= 7) return ''
  const labels =
    locale.value === 'zh'
      ? ['一', '二', '三', '四', '五', '六', '日']
      : ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
  const mapped = days
    .filter((d) => d >= 0 && d <= 6)
    .sort((a, b) => a - b)
    .map((d) => labels[d])
  return mapped.length ? (locale.value === 'zh' ? `周${mapped.join('、')}` : mapped.join(',')) : ''
}

const formatScheduleBadge = (
  wf: WorkflowItem
): { text: string; short: string; icon: any; canToggleEnabled: boolean; isMonitor: boolean } => {
  if (wf.trigger_mode === 'monitor') {
    return {
      text:
        wf.enabled === false
          ? locale.value === 'zh' ? '监控已暂停' : 'Paused'
          : wf.monitor_active
            ? locale.value === 'zh' ? '实时监听中' : 'Listening'
            : locale.value === 'zh' ? '监控已启用' : 'Enabled',
      short: wf.enabled === false ? (locale.value === 'zh' ? '暂停' : 'Off') : (locale.value === 'zh' ? '监听' : 'Live'),
      icon: Radio,
      canToggleEnabled: true,
      isMonitor: true,
    }
  }
  if (wf.trigger_mode === 'interval') {
    const mins = wf.interval_minutes || 60
    const label = mins >= 60 && mins % 60 === 0
      ? (locale.value === 'zh' ? `每 ${mins / 60} 小时` : `Every ${mins / 60}h`)
      : (locale.value === 'zh' ? `每 ${mins} 分钟` : `Every ${mins}m`)
    return {
      text: label,
      short: mins >= 60 && mins % 60 === 0 ? `${mins / 60}h` : `${mins}m`,
      icon: RefreshCw,
      canToggleEnabled: true,
      isMonitor: false,
    }
  }
  if (wf.trigger_mode === 'daily') {
    const times = wf.daily_times && wf.daily_times.length > 0 ? wf.daily_times : [wf.schedule_time || '08:00']
    const tm = times[0] || '08:00'
    return {
      text: times.length > 1
        ? `${t('workflows.trigger.badgeDaily')} ${tm} (+${times.length - 1})`
        : `${t('workflows.trigger.badgeDaily')} ${tm}`,
      short: times.length > 1 ? `${tm}×${times.length}` : tm,
      icon: Clock,
      canToggleEnabled: true,
      isMonitor: false,
    }
  }
  if (wf.trigger_mode === 'range') {
    const rs = wf.range_start || '08:00'
    const re = wf.range_end || '09:30'
    return {
      text: `${rs}-${re} ${t('workflows.trigger.badgeRandom')}`,
      short: rs,
      icon: Shuffle,
      canToggleEnabled: true,
      isMonitor: false,
    }
  }
  return {
    text: t('workflows.trigger.badgeManual'),
    short: locale.value === 'zh' ? '手动' : 'Manual',
    icon: Hand,
    canToggleEnabled: false,
    isMonitor: false,
  }
}

const formatAccountBadge = (wf: WorkflowItem): string => {
  if (!wf.account_names?.length || wf.account_names.includes('*')) {
    return t('workflows.allAccounts')
  }
  if (wf.account_names.length === 1) return wf.account_names[0]
  return `${wf.account_names.length} ${t('workflows.accountsCount')}`
}

const formatLastRun = (wf: WorkflowItem): { text: string; tone: 'running' | 'success' | 'failed' | 'idle' } => {
  if (wf.is_running || wf.last_run?.state === 'running') {
    const done = (wf.last_run?.success_count || 0) + (wf.last_run?.failed_count || 0)
    const total = wf.last_run?.total_accounts || 0
    return {
      text: total > 0 ? `${t('workflows.running')} ${done}/${total}` : t('workflows.running'),
      tone: 'running',
    }
  }
  if (!wf.last_run) {
    return {
      text:
        wf.trigger_mode === 'monitor'
          ? locale.value === 'zh' ? '等待命中' : 'Watching'
          : t('workflows.notExecuted'),
      tone: 'idle',
    }
  }
  const lr = wf.last_run
  if (lr.state === 'cancelled') {
    return { text: `${t('workflows.statusCancelled')} ${lr.success_count}/${lr.total_accounts}`, tone: 'idle' }
  }
  if (lr.success) {
    return { text: `${t('workflows.statusSuccess')} ${lr.success_count}/${lr.total_accounts}`, tone: 'success' }
  }
  return { text: `${t('workflows.statusFailed')} ${lr.success_count}/${lr.total_accounts}`, tone: 'failed' }
}

const summarizeStepBrief = (s: WorkflowStep): string => {
  switch (s.type) {
    case 'click_button':
      return s.button_text ? `「${s.button_text}」` : ''
    case 'send_message':
      return (s.text || '').slice(0, 26)
    case 'switch_target':
      return s.target ? `→ ${cleanTargetDisplay(s.target)}` : ''
    case 'http_request':
      return `${s.method || 'POST'} ${(s.url || '').replace(/^https?:\/\//i, '').slice(0, 24)}`
    case 'check_result':
      return (s.success_keywords || s.failure_keywords || '').slice(0, 24)
    case 'forward_message':
      return s.target_chat === 'me' ? '收藏夹 (me)' : cleanTargetDisplay(s.target_chat || '')
    case 'push_notify':
      return s.title || s.channel || 'default'
    case 'reply_message':
      return (s.text || '').slice(0, 24)
    case 'condition':
      return (s.keywords || '').slice(0, 22)
    case 'join_chat':
      return s.auto_extract_from_reply ? '自动提取加群' : '指定群/频道'
    case 'verify_group':
      return s.use_ai !== false ? 'AI / 算术 / 按钮' : '按钮 / 算术'
    default:
      return ''
  }
}

const getCategoryAvatarClass = (wf: WorkflowItem) => {
  const cat = resolveWorkflowCategory(wf)
  if (wf.enabled === false && cat !== 'workflow') {
    return 'bg-slate-200 dark:bg-[#233245] text-slate-500 dark:text-[#8ba0b5]'
  }
  if (cat === 'monitor') return 'bg-emerald-500/15 dark:bg-emerald-500/20 text-emerald-600 dark:text-emerald-400'
  if (cat === 'scheduled') return 'bg-[#0088cc]/12 dark:bg-[#5eb5f7]/15 text-[#0088cc] dark:text-[#5eb5f7]'
  return 'bg-slate-500/12 dark:bg-slate-400/15 text-slate-600 dark:text-slate-300'
}

const getLinkedAccounts = (wf: WorkflowItem): string[] => {
  if (!wf.account_names?.length || wf.account_names.includes('*')) {
    return allAccounts.value
  }
  return wf.account_names
}

// Batch operations
const toggleSelectWf = (id: string) => {
  if (selectedWfIds.value.includes(id)) {
    selectedWfIds.value = selectedWfIds.value.filter((x) => x !== id)
  } else {
    selectedWfIds.value = [...selectedWfIds.value, id]
  }
}

const toggleSelectAllVisible = () => {
  const visIds = visibleWorkflows.value.map((w) => w.id)
  if (visIds.length > 0 && visIds.every((id) => selectedWfIds.value.includes(id))) {
    selectedWfIds.value = selectedWfIds.value.filter((id) => !visIds.includes(id))
  } else {
    selectedWfIds.value = Array.from(new Set([...selectedWfIds.value, ...visIds]))
  }
}

const handleBatchEnable = async (enabled: boolean) => {
  if (!selectedWfIds.value.length || batchBusy.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  batchBusy.value = true
  try {
    const res = await batchWorkflowAction(token, {
      workflow_ids: selectedWfIds.value,
      action: enabled ? 'enable' : 'disable',
    })
    toast.success(
      locale.value === 'zh'
        ? `已批量${enabled ? '启用' : '暂停'} ${res.affected} 条任务`
        : `${enabled ? 'Enabled' : 'Paused'} ${res.affected} tasks`
    )
    selectedWfIds.value = []
    batchSelectMode.value = false
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '批量操作失败' : 'Batch update failed'))
  } finally {
    batchBusy.value = false
  }
}

const handleBatchExport = async () => {
  if (!selectedWfIds.value.length || batchBusy.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  batchBusy.value = true
  try {
    const res = await batchWorkflowAction(token, {
      workflow_ids: selectedWfIds.value,
      action: 'export',
    })
    const payload = JSON.stringify({ workflows: res.items }, null, 2)
    const blob = new Blob([payload], { type: 'application/json' })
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
        ? `已脱敏导出 ${res.affected} 条任务 JSON`
        : `Exported ${res.affected} workflows`
    )
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '批量导出失败' : 'Batch export failed'))
  } finally {
    batchBusy.value = false
  }
}

const handleBatchRun = async () => {
  const runnable = workflows.value.filter(
    (w) => selectedWfIds.value.includes(w.id) && w.trigger_mode !== 'monitor'
  )
  if (!runnable.length || batchBusy.value) {
    toast.info(locale.value === 'zh' ? '所选任务均为实时监控，无需手动触发' : 'No runnable tasks selected')
    return
  }
  const token = localStorage.getItem('tg-signer-token') || ''
  batchBusy.value = true
  try {
    let started = 0
    for (const wf of runnable) {
      try {
        await startWorkflowRun(token, wf.id)
        started++
      } catch {}
    }
    toast.success(locale.value === 'zh' ? `已批量启动 ${started} 条任务` : `Started ${started} tasks`)
    selectedWfIds.value = []
    batchSelectMode.value = false
    await loadAll()
  } finally {
    batchBusy.value = false
  }
}

const handleBatchDelete = async () => {
  if (!selectedWfIds.value.length || batchBusy.value) return
  if (
    !(await ask({
      message:
        locale.value === 'zh'
          ? `确定要批量删除已选中的 ${selectedWfIds.value.length} 条任务吗？此操作不可恢复。`
          : `Delete ${selectedWfIds.value.length} selected workflows?`,
      danger: true,
    }))
  ) {
    return
  }
  const token = localStorage.getItem('tg-signer-token') || ''
  batchBusy.value = true
  try {
    const res = await batchWorkflowAction(token, {
      workflow_ids: selectedWfIds.value,
      action: 'delete',
    })
    toast.success(locale.value === 'zh' ? `已原子删除 ${res.affected} 条任务` : `Deleted ${res.affected} tasks`)
    selectedWfIds.value = []
    batchSelectMode.value = false
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '批量删除失败' : 'Batch delete failed'))
  } finally {
    batchBusy.value = false
  }
}

const loadAll = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const accountFilter = route.query.account as string | undefined
    const [wfRes, accRes, legacyRes] = await Promise.all([
      listWorkflows(token).catch(() => []),
      listAccounts(token).catch(() => ({ accounts: [], total: 0 })),
      listSignTasks(token, accountFilter).catch(() => []),
    ])
    const allWf = Array.isArray(wfRes) ? wfRes : []
    workflows.value = accountFilter
      ? allWf.filter(
          (w) =>
            !w.account_names?.length ||
            w.account_names.includes('*') ||
            w.account_names.includes(accountFilter)
        )
      : allWf
    allAccounts.value = (accRes.accounts || []).map((a) => a.name)
    legacyTasks.value = Array.isArray(legacyRes) ? legacyRes : []
    if (!selectedWorkflowId.value || !workflows.value.some((w) => w.id === selectedWorkflowId.value)) {
      selectedWorkflowId.value = workflows.value[0]?.id || null
    }
  } catch (e) {
    console.error('Failed to load tasks', e)
  } finally {
    pageLoading.value = false
  }
}

const consumeIncomingDraft = () => {
  const handoff = handoffStore.consumeDraftForTasks()
  if (!handoff) return
  editingWorkflow.value = { ...handoff.draft, id: '' }
  creatingCategory.value = resolveWorkflowCategory(handoff.draft)
  showCanvasEditor.value = true
  if (handoff.notice) {
    toast.success(handoff.notice)
  }
}

const stopInlinePolling = () => {
  if (inlinePollTimer !== null) {
    window.clearInterval(inlinePollTimer)
    inlinePollTimer = null
  }
}

const loadInlineLogsAndStatus = async (wfId: string, silent = false) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !wfId) return
  if (!silent) inlineLogsLoading.value = true
  try {
    const [statusRes, histRes] = await Promise.all([
      getWorkflowRunStatus(token, wfId).catch(() => null),
      getWorkflowHistory(token, wfId, 15).catch(() => []),
    ])
    if (selectedWorkflowId.value !== wfId) return
    inlineRunStatus.value = statusRes
    inlineHistory.value = Array.isArray(histRes) ? histRes : []

    if (statusRes && statusRes.state === 'running') {
      if (inlinePollTimer === null) {
        inlinePollTimer = window.setInterval(() => {
          if (selectedWorkflowId.value === wfId) {
            loadInlineLogsAndStatus(wfId, true)
          } else {
            stopInlinePolling()
          }
        }, 1800)
      }
    } else if (inlinePollTimer !== null) {
      stopInlinePolling()
      await loadAll()
    }
  } finally {
    if (!silent) inlineLogsLoading.value = false
  }
}

const handleValidateWorkflow = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  healthChecking.value = true
  try {
    healthReport.value = await validateWorkflowHealth(token, wf.id)
    if (healthReport.value.ok) {
      toast.success(locale.value === 'zh' ? '预检通过，配置完整可用' : 'Pre-flight check passed')
    } else {
      toast.error(locale.value === 'zh' ? '发现配置错误，请查看下方预检报告' : 'Pre-flight check found errors')
    }
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '预检失败' : 'Validation failed'))
  } finally {
    healthChecking.value = false
  }
}

const handleRetryFailed = async (wf: WorkflowItem) => {
  if (retryingFailed.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  retryingFailed.value = true
  try {
    await retryFailedWorkflowAccounts(token, wf.id)
    toast.success(locale.value === 'zh' ? '已启动失败账号补跑' : 'Retrying failed accounts')
    detailTab.value = 'logs'
    await loadAll()
    await loadInlineLogsAndStatus(wf.id)
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '补跑失败' : 'Retry failed'))
  } finally {
    retryingFailed.value = false
  }
}

const handleStopInlineRun = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    await stopWorkflowRun(token, wf.id)
    toast.info(locale.value === 'zh' ? '已发送停止指令' : 'Stop signal sent')
    await loadInlineLogsAndStatus(wf.id, true)
  } catch (e: any) {
    toast.error(e.message || 'Stop failed')
  }
}

const openTargetDrawer = (target: string) => {
  targetDrawerValue.value = target
  showTargetDrawer.value = true
}

const handleAppendStepFromTargetDrawer = async (step: WorkflowStep) => {
  const wf = selectedWorkflow.value
  if (!wf) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const nextSteps = [...(wf.steps || []), step]
    const prevId = wf.steps?.length ? wf.steps[wf.steps.length - 1].id : 'trigger'
    const nextEdges = [
      ...(wf.edges || []),
      { id: `e_${prevId}_${step.id}`, source: prevId, target: step.id },
    ]
    await updateWorkflow(token, wf.id, { steps: nextSteps, edges: nextEdges })
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '追加步骤失败' : 'Failed to append step'))
  }
}

const formatIsoShort = (iso?: string | null) => {
  if (!iso) return '-'
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    return d.toLocaleString([], {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
  } catch {
    return iso
  }
}

const formatNextRunShort = (raw?: string | null) => {
  const s = (raw || '').trim()
  if (!s) return ''
  // Strip leading YYYY- so "2026-12-14 09:45" fits cleanly as "12-14 09:45"
  return s.replace(/^\d{4}-/, '')
}

watch(selectedWorkflowId, (newId) => {
  healthReport.value = null
  expandedHistoryKey.value = null
  stopInlinePolling()
  inlineRunStatus.value = null
  inlineHistory.value = []
  if (newId && detailTab.value === 'logs') {
    loadInlineLogsAndStatus(newId)
  }
})

watch(detailTab, (tab) => {
  if (tab === 'logs' && selectedWorkflowId.value) {
    loadInlineLogsAndStatus(selectedWorkflowId.value)
  } else {
    stopInlinePolling()
  }
})

const applyRouteShortcuts = () => {
  const wfParam = route.query.wf as string | undefined
  if (wfParam && workflows.value.some((w) => w.id === wfParam)) {
    selectedWorkflowId.value = wfParam
    mobileDetailOpen.value = true
  }
  const tabParam = route.query.tab as string | undefined
  if (tabParam === 'logs' || tabParam === 'overview') {
    detailTab.value = tabParam
    router.replace({ path: '/tasks', query: { ...route.query, tab: undefined } })
  }
  const act = route.query.action as string | undefined
  if (act === 'ai') {
    openAiGenerator()
    router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
  } else if (act === 'templates') {
    showTemplateGallery.value = true
    router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
  } else if (act === 'schedule') {
    showScheduleModal.value = true
    router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
  } else if (act === 'import') {
    showImportModal.value = true
    router.replace({ path: '/tasks', query: { ...route.query, action: undefined } })
  }
}

const handleTemplateCreated = async (created: WorkflowItem) => {
  selectedWorkflowId.value = created.id
  mobileDetailOpen.value = true
  await loadAll()
}

const handleTemplateDraft = (draft: WorkflowItem) => {
  editingWorkflow.value = { ...draft, id: '' }
  creatingCategory.value = resolveWorkflowCategory(draft)
  showCanvasEditor.value = true
}

onMounted(async () => {
  await loadAll()
  consumeIncomingDraft()
  applyRouteShortcuts()
})

watch(
  () => [route.query.wf, route.query.action, route.query.tab],
  () => {
    applyRouteShortcuts()
  }
)

onUnmounted(() => {
  stopInlinePolling()
})

watch(
  () => route.query.account,
  () => {
    loadAll()
  }
)

const openCreateBlank = (cat?: WorkflowCategory) => {
  editingWorkflow.value = null
  creatingCategory.value = cat || (activeCategory.value === 'all' ? 'scheduled' : activeCategory.value)
  showCanvasEditor.value = true
}

const openEditWorkflow = (wf: WorkflowItem) => {
  editingWorkflow.value = wf
  creatingCategory.value = resolveWorkflowCategory(wf)
  showCanvasEditor.value = true
}

const openWorkflowLogs = (wf: WorkflowItem, live = false) => {
  selectedWorkflowId.value = wf.id
  mobileDetailOpen.value = true
  detailTab.value = 'logs'
  void live
  loadInlineLogsAndStatus(wf.id)
}

const openTargetInWebChat = (target: string, wf?: WorkflowItem) => {
  const preferredAcc =
    wf && wf.account_names?.length && !wf.account_names.includes('*')
      ? wf.account_names[0]
      : allAccounts.value[0]
  handoffStore.openTargetInWebChat(target, preferredAcc)
  router.push('/chat')
}

const handleToggleEnabled = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const nextEnabled = wf.enabled === false
    await updateWorkflow(token, wf.id, { enabled: nextEnabled })
    toast.success(nextEnabled ? (locale.value === 'zh' ? '已启用' : 'Enabled') : (locale.value === 'zh' ? '已暂停' : 'Paused'))
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || 'Update failed')
  }
}

const handleCopyWorkflowRunbook = async (wf: WorkflowItem) => {
  const targets = collectWorkflowTargets(wf)
  const schedule = formatScheduleBadge(wf).text
  const accountsText = formatAccountBadge(wf)
  const activeSteps = (wf.steps || []).filter((s) => s.enabled !== false)
  const lines: string[] = [
    `# ${wf.name}`,
    '',
    `- **触发方式**: ${schedule}${wf.enabled === false ? ' (已暂停)' : ''}`,
    `- **执行账号**: ${accountsText}`,
  ]
  if (targets.length) {
    lines.push(`- **目标会话**: ${targets.join(', ')}`)
  }
  if (wf.monitor_config?.keywords) {
    lines.push(`- **监控关键词**: ${wf.monitor_config.keywords.replace(/\n+/g, ', ')}`)
  }
  if (wf.description) {
    lines.push(`- **备注**: ${wf.description}`)
  }
  lines.push('', '## 执行步骤', '')
  activeSteps.forEach((s, idx) => {
    const label = t(`workflows.step.${s.type}`)
    const brief = summarizeStepBrief(s)
    lines.push(`${idx + 1}. **${label}**${brief ? ` — ${brief}` : ''}`)
  })
  const md = lines.join('\n')
  try {
    await navigator.clipboard.writeText(md)
    toast.success(locale.value === 'zh' ? '已复制任务清单 (Markdown)' : 'Copied workflow runbook (Markdown)')
  } catch {
    const ta = document.createElement('textarea')
    ta.value = md
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    ta.remove()
    toast.success(locale.value === 'zh' ? '已复制任务清单 (Markdown)' : 'Copied workflow runbook (Markdown)')
  }
}

const handleTogglePinned = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  const nextPinned = !wf.pinned
  try {
    await updateWorkflow(token, wf.id, { pinned: nextPinned })
    wf.pinned = nextPinned
    toast.success(
      nextPinned
        ? (locale.value === 'zh' ? '已置顶到列表顶部' : 'Pinned to top')
        : (locale.value === 'zh' ? '已取消置顶' : 'Unpinned')
    )
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || 'Update failed')
  }
}

const handleRunClick = (wf: WorkflowItem) => {
  const linked = getLinkedAccounts(wf)
  if (linked.length <= 1) {
    doRunWorkflow(wf, linked.length === 1 ? [linked[0]] : undefined)
  } else {
    runMenuOpen.value = !runMenuOpen.value
  }
}

const doRunWorkflow = async (wf: WorkflowItem, accountNames?: string[]) => {
  runMenuOpen.value = false
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await startWorkflowRun(token, wf.id, accountNames)
    toast.success(t('workflows.started'))
    await loadAll()
    const fresh = workflows.value.find((item) => item.id === wf.id) || wf
    openWorkflowLogs(fresh, true)
  } catch (e: any) {
    toast.error(e.message || t('tasks.triggerFailed'))
  }
}

const handleSaved = async (wf: WorkflowItem, runAfter: boolean, testAccounts?: string[]) => {
  showCanvasEditor.value = false
  selectedWorkflowId.value = wf.id
  await loadAll()
  if (runAfter && wf.trigger_mode !== 'monitor') {
    await doRunWorkflow(wf, testAccounts && testAccounts.length ? testAccounts : undefined)
  }
}

const handleDuplicateWorkflow = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const dup = await duplicateWorkflow(token, wf.id)
    toast.success(t('workflows.duplicated'))
    await loadAll()
    if (dup?.id) selectedWorkflowId.value = dup.id
  } catch (e: any) {
    toast.error(e.message || 'Duplicate failed')
  }
}

const handleDeleteWorkflow = async (wf: WorkflowItem) => {
  if (!(await ask({ message: `${t('workflows.deleteConfirm')}「${wf.name}」?`, danger: true }))) return
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await deleteWorkflow(token, wf.id)
    toast.success(t('workflows.deleted'))
    mobileDetailOpen.value = false
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || t('tasks.deleteFailed'))
  }
}

// Conversational NL refinement on selected workflow
const submitNlEdit = async (overrideText?: string) => {
  const wf = selectedWorkflow.value
  if (!wf || nlEditing.value) return
  const text = (overrideText ?? nlEditInput.value).trim()
  if (!text) return
  const token = localStorage.getItem('tg-signer-token') || ''
  const thread = editThreadByWf.value[wf.id] ? [...editThreadByWf.value[wf.id]] : []
  thread.push({ id: `u_${Date.now()}`, role: 'user', text })
  editThreadByWf.value = { ...editThreadByWf.value, [wf.id]: thread }
  if (!overrideText) nlEditInput.value = ''
  nlEditing.value = true
  try {
    const res = await nlEditWorkflow(token, wf.id, { prompt: text, apply: true })
    const nextThread = [...(editThreadByWf.value[wf.id] || [])]
    nextThread.push({
      id: `s_${Date.now()}`,
      role: 'system',
      text: `已更新：${res.change_summary}`,
      meta: res.mode === 'ai' ? 'AI' : '规则解析',
    })
    editThreadByWf.value = { ...editThreadByWf.value, [wf.id]: nextThread.slice(-8) }
    await loadAll()
    selectedWorkflowId.value = res.workflow.id
  } catch (e: any) {
    const nextThread = [...(editThreadByWf.value[wf.id] || [])]
    nextThread.push({
      id: `e_${Date.now()}`,
      role: 'system',
      text: e.message || (locale.value === 'zh' ? '未能解析该修改指令' : 'Could not apply instruction'),
    })
    editThreadByWf.value = { ...editThreadByWf.value, [wf.id]: nextThread.slice(-8) }
  } finally {
    nlEditing.value = false
  }
}

// Export / Import / AI Create
const handleExportSingle = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const data = await exportSingleWorkflow(token, wf.id)
    exportWorkflowName.value = wf.name || 'workflow'
    exportJsonText.value = JSON.stringify(data, null, 2)
    showExportModal.value = true
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '导出失败' : 'Export failed'))
  }
}

const copyExportJson = async () => {
  try {
    await navigator.clipboard.writeText(exportJsonText.value)
    toast.success(locale.value === 'zh' ? '已复制脱敏配置 JSON' : 'Copied JSON')
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败，请手动全选复制' : 'Copy failed')
  }
}

const downloadExportJson = () => {
  const blob = new Blob([exportJsonText.value], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${exportWorkflowName.value.replace(/[\\/:*?"<>|]/g, '_') || 'workflow'}.json`
  a.click()
  URL.revokeObjectURL(url)
}

const handleImportFile = (e: Event) => {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    importJsonText.value = String(reader.result || '')
  }
  reader.readAsText(file)
  input.value = ''
}

const submitImportSingle = async () => {
  const preview = importPreview.value
  if (!importJsonText.value.trim()) {
    toast.error(locale.value === 'zh' ? '请粘贴任务 JSON 或选择文件' : 'Paste workflow JSON first')
    return
  }
  if (preview.error || preview.items.length === 0) {
    toast.error(preview.error || (locale.value === 'zh' ? '未识别到有效的任务步骤数据 (steps)' : 'Missing valid steps array'))
    return
  }
  importingSingle.value = true
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const res = await importWorkflowsBatch(token, {
      workflows: preview.items.map((m) => m.raw),
      conflict_mode: importConflictMode.value,
    })
    showImportModal.value = false
    importJsonText.value = ''
    if (res.created_ids?.length) {
      selectedWorkflowId.value = res.created_ids[0]
    }
    const parts: string[] = []
    if (res.imported > 0) parts.push(locale.value === 'zh' ? `成功导入 ${res.imported} 条` : `Imported ${res.imported}`)
    if (res.renamed > 0) parts.push(locale.value === 'zh' ? `重命名 ${res.renamed} 条` : `Renamed ${res.renamed}`)
    if (res.skipped > 0) parts.push(locale.value === 'zh' ? `跳过 ${res.skipped} 条` : `Skipped ${res.skipped}`)
    if (res.errors?.length) {
      toast.error(res.errors[0])
    } else {
      toast.success(parts.join(' · ') || (locale.value === 'zh' ? '导入完成' : 'Import complete'))
    }
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '导入失败' : 'Import failed'))
  } finally {
    importingSingle.value = false
  }
}

const openAiGenerator = () => {
  aiResult.value = null
  showAiModal.value = true
}

const runAiGenerate = async () => {
  const text = aiPrompt.value.trim()
  if (!text) {
    toast.info(locale.value === 'zh' ? '请先输入一段白话任务描述' : 'Please describe the task first')
    return
  }
  const token = localStorage.getItem('tg-signer-token') || ''
  aiGenerating.value = true
  aiResult.value = null
  try {
    aiResult.value = await aiGenerateWorkflow(token, {
      prompt: text,
      preferred_category: activeCategory.value === 'all' ? undefined : activeCategory.value,
    })
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '生成失败' : 'Generation failed'))
  } finally {
    aiGenerating.value = false
  }
}

const openAiDraftInCanvas = () => {
  if (!aiResult.value?.draft) return
  const draft = aiResult.value.draft
  showAiModal.value = false
  editingWorkflow.value = { ...draft, id: '' }
  creatingCategory.value = resolveWorkflowCategory(draft)
  showCanvasEditor.value = true
}

const saveAiDraftDirectly = async () => {
  if (!aiResult.value?.draft || aiSavingDirect.value) return
  const d = aiResult.value.draft
  const token = localStorage.getItem('tg-signer-token') || ''
  aiSavingDirect.value = true
  try {
    const created = await createWorkflow(token, {
      name: d.name,
      description: d.description || '',
      category: d.category,
      target_bot: d.target_bot || '',
      target_bots: d.target_bots || [],
      target_interval: d.target_interval || '2-5',
      continue_on_target_error: d.continue_on_target_error !== false,
      auto_start_target: Boolean(d.auto_start_target),
      account_names: d.account_names?.length ? d.account_names : ['*'],
      account_interval: d.account_interval || '2-5',
      trigger_mode: d.trigger_mode || 'manual',
      schedule_time: d.schedule_time || '08:00',
      range_start: d.range_start || '08:00',
      range_end: d.range_end || '09:30',
      schedule_days: d.schedule_days || [],
      retry_failed_after_minutes: d.retry_failed_after_minutes || 0,
      monitor_config: d.monitor_config,
      enabled: d.enabled !== false,
      steps: d.steps,
      edges: d.edges || [],
    })
    showAiModal.value = false
    aiPrompt.value = ''
    aiResult.value = null
    selectedWorkflowId.value = created.id
    toast.success(locale.value === 'zh' ? `已创建任务「${created.name}」` : `Created "${created.name}"`)
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '保存失败' : 'Save failed'))
  } finally {
    aiSavingDirect.value = false
  }
}

// Legacy task handlers
const getLegacyAccount = (task: any): string => {
  if (task.account_name && task.account_name !== '*') return task.account_name
  for (const n of task.account_names || []) {
    if (n && n !== '*') return n
  }
  return allAccounts.value[0] || ''
}

const runLegacyTask = async (task: any) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  const acc = getLegacyAccount(task)
  try {
    await startSignTaskRun(token, task.name, acc)
    logsLegacyRunAccount.value = acc
    logsLegacyTask.value = { name: task.name, raw: task }
    showLegacyLogsModal.value = true
  } catch (e: any) {
    toast.error(e.message || t('tasks.triggerFailed'))
  }
}

const handleMigrateLegacy = async (task: any) => {
  migratingLegacyName.value = task.name
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const created = await migrateLegacySignTask(token, {
      task_name: task.name,
      account_name: getLegacyAccount(task) || undefined,
    })
    toast.success(
      locale.value === 'zh'
        ? `已将旧任务「${task.name}」转为可视化画布任务`
        : `Migrated "${task.name}" to canvas workflow`
    )
    selectedWorkflowId.value = created.id
    await loadAll()
    openEditWorkflow(created)
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '迁移失败' : 'Migration failed'))
  } finally {
    migratingLegacyName.value = ''
  }
}

const deleteLegacyTaskItem = async (task: any) => {
  if (!(await ask({ message: `${t('tasks.deleteConfirm')} ${task.name} ?`, danger: true }))) return
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await deleteSignTask(token, task.name, getLegacyAccount(task) || undefined)
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || t('tasks.deleteFailed'))
  }
}
</script>

<template>
  <div class="relative" @click="runMenuOpen = false">
    <!-- Full-Workspace Visual Workflow Canvas Editor -->
    <WorkflowCanvasEditor
      v-if="showCanvasEditor"
      :workflow="editingWorkflow"
      :initialCategory="creatingCategory"
      @back="showCanvasEditor = false"
      @saved="handleSaved"
    />

    <!-- Scheme D: Telegram-Native Master-Detail Split Workspace -->
    <div
      v-else
      class="flex h-[calc(100vh-5.5rem)] min-h-[540px] rounded-2xl tg-panel overflow-hidden"
    >
      <!-- ==================== LEFT MASTER PANE: TASK STREAM ==================== -->
      <aside
        class="w-full md:w-[320px] lg:w-[356px] shrink-0 flex flex-col border-r border-[var(--tg-border)] bg-[var(--tg-surface)] min-h-0"
        :class="mobileDetailOpen ? 'hidden md:flex' : 'flex'"
      >
        <!-- Top Search & Create Actions (Simplified Beginner-Friendly Toolbar) -->
        <div class="p-3 space-y-2.5 border-b border-[var(--tg-border)] shrink-0">
          <div class="flex items-center gap-1.5">
            <div class="relative flex-1 min-w-0">
              <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                v-model="searchQuery"
                :placeholder="locale === 'zh' ? '搜索任务 / 机器人...' : 'Search tasks / bot...'"
                class="w-full h-9 pl-8 pr-3 rounded-full text-xs bg-[var(--tg-subtle)] border border-transparent focus:border-[#0088cc] dark:focus:border-[#5eb5f7] text-[var(--tg-text)] outline-none transition-colors"
              />
            </div>

            <!-- Unified Create Task Menu -->
            <div class="relative shrink-0">
              <button
                type="button"
                @click="showCreateMenu = !showCreateMenu; showToolsMenu = false"
                class="h-9 px-3 rounded-full inline-flex items-center gap-1 text-xs font-medium tg-accent-btn"
              >
                <Plus class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '新建' : 'New' }}</span>
              </button>
              <div
                v-if="showCreateMenu"
                class="absolute right-0 mt-1.5 w-48 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl p-1.5 z-50 flex flex-col gap-0.5"
              >
                <button
                  type="button"
                  @click="showCreateMenu = false; openCreateBlank('scheduled')"
                  class="flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] text-left"
                >
                  <Plus class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
                  <span>{{ locale === 'zh' ? '极简向导新建' : 'Simple Guided New' }}</span>
                </button>
                <button
                  type="button"
                  @click="showCreateMenu = false; openAiGenerator()"
                  class="flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] text-left"
                >
                  <Sparkles class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
                  <span>{{ locale === 'zh' ? '白话一句话生成' : 'AI Plain-Text New' }}</span>
                </button>
                <button
                  type="button"
                  @click="showCreateMenu = false; showTemplateGallery = true"
                  class="flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] text-left"
                >
                  <Layers class="w-3.5 h-3.5 text-amber-500" />
                  <span>{{ locale === 'zh' ? '从模板库套用' : 'Use Template' }}</span>
                </button>
              </div>
            </div>
          </div>

          <!-- Category Pills + Compact Tools Menu -->
          <div class="flex items-center justify-between gap-1">
            <div class="flex items-center gap-1 overflow-x-auto no-scrollbar">
              <button
                v-for="tab in [
                  { id: 'all', zh: '全部', en: 'All', count: categoryCounts.all },
                  { id: 'scheduled', zh: '定时', en: 'Sched', count: categoryCounts.scheduled },
                  { id: 'monitor', zh: '监控', en: 'Mon', count: categoryCounts.monitor },
                  { id: 'workflow', zh: '工作流', en: 'Flow', count: categoryCounts.workflow },
                ]"
                :key="tab.id"
                type="button"
                @click="activeCategory = tab.id as any"
                class="px-2.5 py-1 rounded-full text-[11px] font-medium whitespace-nowrap transition-colors shrink-0"
                :class="
                  activeCategory === tab.id
                    ? 'bg-[#e5f3fb] dark:bg-[#2b5278]/80 text-[#0077b5] dark:text-[#e8f4ff]'
                    : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
                "
              >
                {{ locale === 'zh' ? tab.zh : tab.en }}
                <span class="font-mono text-[10px] opacity-75 ml-0.5">{{ tab.count }}</span>
              </button>
            </div>

            <div class="relative shrink-0">
              <button
                type="button"
                @click="showToolsMenu = !showToolsMenu; showCreateMenu = false"
                class="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="locale === 'zh' ? '更多工具（排程 / 导入 / 批量）' : 'More Tools'"
                :aria-label="locale === 'zh' ? '更多工具' : 'More Tools'"
              >
                <SlidersHorizontal class="w-3.5 h-3.5" />
              </button>
              <div
                v-if="showToolsMenu"
                class="absolute right-0 mt-1.5 w-44 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl p-1.5 z-50 flex flex-col gap-0.5"
              >
                <button
                  type="button"
                  @click="showToolsMenu = false; showScheduleModal = true"
                  class="flex items-center gap-2 px-2.5 py-1.5 rounded-xl text-xs text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] text-left"
                >
                  <CalendarClock class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
                  <span>{{ locale === 'zh' ? '24h 排程与错峰' : '24h Schedule' }}</span>
                </button>
                <button
                  type="button"
                  @click="showToolsMenu = false; showImportModal = true"
                  class="flex items-center gap-2 px-2.5 py-1.5 rounded-xl text-xs text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] text-left"
                >
                  <Upload class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                  <span>{{ locale === 'zh' ? '导入 JSON 任务' : 'Import JSON' }}</span>
                </button>
                <button
                  v-if="workflows.length > 0"
                  type="button"
                  @click="showToolsMenu = false; batchSelectMode = !batchSelectMode; if (!batchSelectMode) selectedWfIds = []"
                  class="flex items-center gap-2 px-2.5 py-1.5 rounded-xl text-xs text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] text-left"
                >
                  <CheckSquare class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                  <span>{{ batchSelectMode ? (locale === 'zh' ? '退出批量管理' : 'Exit Batch') : (locale === 'zh' ? '批量管理任务' : 'Batch Manage') }}</span>
                </button>
              </div>
            </div>
          </div>

          <!-- Secondary Status Filter Row (only shown when tasks exist) -->
          <div v-if="workflows.length > 0" class="flex items-center gap-0.5 text-[11px]">
            <button
              v-for="sf in [
                { id: 'all', zh: '全部', en: 'Any' },
                { id: 'pinned', zh: '置顶', en: 'Pinned' },
                { id: 'enabled', zh: '启用', en: 'On' },
                { id: 'paused', zh: '暂停', en: 'Off' },
                { id: 'failed', zh: '失败', en: 'Fail' },
              ]"
              :key="sf.id"
              type="button"
              @click="statusFilter = sf.id as any"
              class="px-2 py-0.5 rounded-md whitespace-nowrap transition-colors"
              :class="
                statusFilter === sf.id
                  ? 'bg-[var(--tg-subtle)] text-[var(--tg-text)] font-medium border border-[var(--tg-border)]'
                  : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
              "
            >
              {{ locale === 'zh' ? sf.zh : sf.en }}
            </button>
          </div>

          <!-- Batch Operations Strip -->
          <div
            v-if="batchSelectMode"
            class="p-2 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex flex-wrap items-center justify-between gap-1.5 text-[11px]"
          >
            <button type="button" @click="toggleSelectAllVisible" class="font-medium text-[#0088cc] dark:text-[#5eb5f7]">
              {{ locale === 'zh' ? `全选 (${selectedWfIds.length})` : `All (${selectedWfIds.length})` }}
            </button>
            <div class="flex items-center gap-1">
              <button type="button" :disabled="!selectedWfIds.length || batchBusy" @click="handleBatchEnable(true)" class="px-2 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] disabled:opacity-40">{{ locale === 'zh' ? '启用' : 'On' }}</button>
              <button type="button" :disabled="!selectedWfIds.length || batchBusy" @click="handleBatchEnable(false)" class="px-2 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] disabled:opacity-40">{{ locale === 'zh' ? '暂停' : 'Off' }}</button>
              <button type="button" :disabled="!selectedWfIds.length || batchBusy" @click="handleBatchRun" class="px-2 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] disabled:opacity-40">{{ locale === 'zh' ? '运行' : 'Run' }}</button>
              <button type="button" :disabled="!selectedWfIds.length || batchBusy" @click="handleBatchExport" class="px-2 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] disabled:opacity-40">{{ locale === 'zh' ? '导出' : 'JSON' }}</button>
              <button type="button" :disabled="!selectedWfIds.length || batchBusy" @click="handleBatchDelete" class="px-2 py-0.5 rounded-md text-rose-600 dark:text-rose-400 bg-[var(--tg-surface)] border border-rose-200 dark:border-rose-900/60 disabled:opacity-40">{{ locale === 'zh' ? '删除' : 'Del' }}</button>
            </div>
          </div>
        </div>

        <!-- Scrollable Dialog-Like Task Stream -->
        <div class="flex-1 overflow-y-auto custom-scrollbar divide-y divide-[var(--tg-border)]/60">
          <div v-if="pageLoading" class="flex items-center justify-center py-16">
            <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
          </div>

          <div v-else-if="visibleWorkflows.length === 0 && legacyTasks.length === 0" class="px-5 py-14 text-center space-y-3">
            <div class="w-11 h-11 rounded-2xl mx-auto bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-center text-[var(--tg-muted)]">
              <Workflow class="w-5 h-5" stroke-width="1.6" />
            </div>
            <div class="text-xs font-medium text-[var(--tg-text)]">
              {{ locale === 'zh' ? '还没有自动化任务' : 'No workflows yet' }}
            </div>
            <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">
              {{ locale === 'zh' ? '点上方「+ 新建」按向导创建，或去网页聊天直接录制签到步骤。' : 'Click "+ New" above to create a task, or record steps in WebChat.' }}
            </p>
          </div>

          <template v-else>
            <div
              v-for="wf in visibleWorkflows"
              :key="wf.id"
              @click="batchSelectMode ? toggleSelectWf(wf.id) : selectWorkflowItem(wf)"
              class="px-3 py-2.5 flex items-center gap-3 cursor-pointer transition-colors"
              :class="[
                selectedWorkflow?.id === wf.id && !batchSelectMode
                  ? 'bg-[#e5f3fb]/90 dark:bg-[#2b5278]/65'
                  : 'hover:bg-[var(--tg-subtle)]/80',
                wf.enabled === false && formatScheduleBadge(wf).canToggleEnabled ? 'opacity-65' : '',
              ]"
            >
              <input
                v-if="batchSelectMode"
                type="checkbox"
                :checked="selectedWfIds.includes(wf.id)"
                @click.stop
                @change="toggleSelectWf(wf.id)"
                class="w-3.5 h-3.5 accent-[#0088cc] shrink-0"
              />

              <!-- Telegram-style Circular Category Avatar -->
              <div
                class="w-10 h-10 rounded-full flex items-center justify-center shrink-0"
                :class="getCategoryAvatarClass(wf)"
              >
                <component :is="formatScheduleBadge(wf).icon" class="w-4 h-4" stroke-width="1.8" />
              </div>

              <!-- Title + Target + Schedule + Status Dot -->
              <div class="min-w-0 flex-1">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-1 min-w-0">
                    <Pin
                      v-if="wf.pinned"
                      class="w-3 h-3 shrink-0 text-[#0088cc] dark:text-[#5eb5f7] rotate-45"
                    />
                    <span class="text-[13px] font-medium text-[var(--tg-text)] truncate">{{ wf.name }}</span>
                  </div>
                  <span class="text-[11px] font-mono text-[var(--tg-muted)] shrink-0">
                    {{ formatScheduleBadge(wf).short }}
                  </span>
                </div>
                <div class="flex items-center justify-between gap-2 mt-0.5">
                  <span
                    class="text-[11px] text-[var(--tg-muted)] font-mono truncate"
                    :title="formatTargetBotTooltip(wf)"
                  >
                    {{ formatTargetBotBadge(wf) || `${wf.steps.filter(s => s.enabled !== false).length} ${t('workflows.stepsCount')}` }}
                  </span>
                  <span
                    class="inline-flex items-center gap-1 text-[10px] shrink-0"
                    :class="{
                      'text-[#0088cc] dark:text-[#5eb5f7]': formatLastRun(wf).tone === 'running',
                      'text-emerald-600 dark:text-emerald-400': formatLastRun(wf).tone === 'success',
                      'text-rose-600 dark:text-rose-400': formatLastRun(wf).tone === 'failed',
                      'text-[var(--tg-muted)]': formatLastRun(wf).tone === 'idle',
                    }"
                  >
                    <span
                      class="w-1.5 h-1.5 rounded-full"
                      :class="{
                        'bg-[#0088cc] dark:bg-[#5eb5f7] animate-pulse': formatLastRun(wf).tone === 'running',
                        'bg-emerald-500': formatLastRun(wf).tone === 'success',
                        'bg-rose-500': formatLastRun(wf).tone === 'failed',
                        'bg-slate-400': formatLastRun(wf).tone === 'idle',
                      }"
                    ></span>
                    <span>{{ formatLastRun(wf).text }}</span>
                  </span>
                </div>
              </div>
            </div>

            <!-- Legacy Sign Tasks Compact Section -->
            <div v-if="legacyTasks.length > 0" class="p-3 bg-[var(--tg-subtle)]/50 space-y-2">
              <div class="text-[10px] font-semibold uppercase tracking-wider text-[var(--tg-muted)]">
                {{ t('workflows.legacySection') }} ({{ legacyTasks.length }})
              </div>
              <div
                v-for="lt in legacyTasks"
                :key="lt.name"
                class="p-2 rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-between gap-2"
              >
                <div class="min-w-0">
                  <div class="text-xs font-medium text-[var(--tg-text)] truncate">{{ lt.name }}</div>
                  <div class="text-[10px] font-mono text-[var(--tg-muted)]">{{ lt.sign_at || 'legacy' }}</div>
                </div>
                <div class="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    :disabled="migratingLegacyName === lt.name"
                    @click="handleMigrateLegacy(lt)"
                    class="px-2 py-1 rounded-lg text-[11px] font-medium bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]"
                  >
                    {{ migratingLegacyName === lt.name ? '...' : (locale === 'zh' ? '转画布' : 'Migrate') }}
                  </button>
                  <button type="button" @click="runLegacyTask(lt)" :aria-label="t('workflows.run')" :title="t('workflows.run')" class="p-1 text-[var(--tg-muted)] hover:text-[var(--tg-text)]"><Play class="w-3.5 h-3.5" /></button>
                  <button type="button" @click="deleteLegacyTaskItem(lt)" :aria-label="t('workflows.delete')" :title="t('workflows.delete')" class="p-1 text-[var(--tg-muted)] hover:text-rose-500"><Trash2 class="w-3.5 h-3.5" /></button>
                </div>
              </div>
            </div>
          </template>
        </div>

        <!-- Bottom WebChat Recorder Shortcut -->
        <div class="p-2.5 border-t border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 shrink-0">
          <button
            type="button"
            @click="router.push('/chat')"
            class="w-full py-2 px-3 rounded-xl flex items-center justify-between gap-2 text-xs text-[var(--tg-text)] bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors"
          >
            <span class="inline-flex items-center gap-2 min-w-0">
              <MessageSquare class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7] shrink-0" />
              <span class="truncate font-medium">{{ locale === 'zh' ? '在网页聊天中录制签到步骤' : 'Record steps in WebChat' }}</span>
            </span>
            <ChevronRight class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
          </button>
        </div>
      </aside>

      <!-- ==================== RIGHT DETAIL PANE: LIVE PIPELINE + COMPOSER ==================== -->
      <section
        class="flex-1 flex flex-col min-w-0 min-h-0 bg-[var(--tg-bg)]"
        :class="mobileDetailOpen ? 'flex' : 'hidden md:flex'"
      >
        <!-- Empty Workspace Onboarding (Clean, Restrained, Zero AI Slop) -->
        <div
          v-if="!selectedWorkflow"
          class="flex-1 flex flex-col items-center justify-center p-6 text-center"
        >
          <div class="max-w-2xl w-full space-y-5">
            <div class="w-14 h-14 rounded-2xl mx-auto bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center text-[#0088cc] dark:text-[#5eb5f7] shadow-xs">
              <Workflow class="w-6 h-6" stroke-width="1.6" />
            </div>
            <div>
              <h2 class="text-base font-semibold text-[var(--tg-text)]">
                {{ locale === 'zh' ? '开始编排你的第一个 Telegram 自动化' : 'Create your first automation' }}
              </h2>
              <p class="text-xs text-[var(--tg-muted)] mt-1.5 leading-relaxed">
                {{ locale === 'zh' ? '支持多 Bot 定时签到、关键词实时监控转发、可视化拖拽画布，以及从网页聊天直接录制步骤。' : 'Schedule multi-bot check-ins, monitor keywords, or record actions directly from WebChat.' }}
              </p>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 text-left">
              <button
                type="button"
                @click="openAiGenerator"
                class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors space-y-1.5"
              >
                <Sparkles class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
                <div class="text-xs font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '白话一句话创建' : 'Plain-text Create' }}</div>
                <div class="text-[11px] text-[var(--tg-muted)] text-balance leading-relaxed">{{ locale === 'zh' ? '描述需求，自动生成完整流程' : 'Generate flow from description' }}</div>
              </button>
              <button
                type="button"
                @click="showTemplateGallery = true"
                class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors space-y-1.5"
              >
                <Layers class="w-4 h-4 text-amber-500" />
                <div class="text-xs font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '常用模板库' : 'Template Gallery' }}</div>
                <div class="text-[11px] text-[var(--tg-muted)] text-balance leading-relaxed">{{ locale === 'zh' ? '8 套高频签到与监控模板' : '8 curated automation presets' }}</div>
              </button>
              <button
                type="button"
                @click="router.push('/chat')"
                class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors space-y-1.5"
              >
                <MessageSquare class="w-4 h-4 text-emerald-500" />
                <div class="text-xs font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '聊天录制步骤' : 'WebChat Recorder' }}</div>
                <div class="text-[11px] text-[var(--tg-muted)] text-balance leading-relaxed">{{ locale === 'zh' ? '点一次签到，自动录成任务' : 'Perform once to build workflow' }}</div>
              </button>
              <button
                type="button"
                @click="openCreateBlank('scheduled')"
                class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors space-y-1.5"
              >
                <SlidersHorizontal class="w-4 h-4 text-slate-500" />
                <div class="text-xs font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '空白画布编排' : 'Visual Canvas' }}</div>
                <div class="text-[11px] text-[var(--tg-muted)] text-balance leading-relaxed">{{ locale === 'zh' ? '自由拖拽连线，精细编排' : 'Wire nodes visually' }}</div>
              </button>
            </div>
          </div>
        </div>

        <!-- Selected Workflow Detail Workspace -->
        <template v-else>
          <!-- Detail Header -->
          <div class="px-4 py-3 bg-[var(--tg-surface)] border-b border-[var(--tg-border)] flex flex-wrap items-center justify-between gap-2.5 shrink-0">
            <div class="flex items-center gap-2.5 min-w-0">
              <button
                type="button"
                @click="mobileDetailOpen = false"
                :aria-label="locale === 'zh' ? '返回任务列表' : 'Back to task list'"
                :title="locale === 'zh' ? '返回任务列表' : 'Back to task list'"
                class="md:hidden w-8 h-8 -ml-1 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] shrink-0"
              >
                <ArrowLeft class="w-4 h-4" />
              </button>
              <div
                class="w-9 h-9 rounded-full flex items-center justify-center shrink-0"
                :class="getCategoryAvatarClass(selectedWorkflow)"
              >
                <component :is="formatScheduleBadge(selectedWorkflow).icon" class="w-4 h-4" stroke-width="1.8" />
              </div>
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <h2 class="text-sm font-semibold text-[var(--tg-text)] truncate">{{ selectedWorkflow.name }}</h2>
                  <span
                    class="px-2 py-0.5 rounded-full text-[11px] font-medium shrink-0"
                    :class="{
                      'bg-[#e5f3fb] text-[#0077b5] dark:bg-[#2b5278] dark:text-[#7dd3fc]': formatLastRun(selectedWorkflow).tone === 'running',
                      'bg-emerald-500/12 text-emerald-700 dark:text-emerald-400': formatLastRun(selectedWorkflow).tone === 'success',
                      'bg-rose-500/12 text-rose-600 dark:text-rose-400': formatLastRun(selectedWorkflow).tone === 'failed',
                      'bg-[var(--tg-subtle)] text-[var(--tg-muted)]': formatLastRun(selectedWorkflow).tone === 'idle',
                    }"
                  >
                    {{ formatLastRun(selectedWorkflow).text }}
                  </span>
                </div>
                <div class="text-[11px] font-mono text-[var(--tg-muted)] truncate mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                  <span>{{ formatScheduleBadge(selectedWorkflow).text }}</span>
                  <span v-if="formatWeekdaysBadge(selectedWorkflow.schedule_days)">· {{ formatWeekdaysBadge(selectedWorkflow.schedule_days) }}</span>
                  <span v-if="selectedWorkflow.next_run_at && selectedWorkflow.enabled !== false">
                    · {{ locale === 'zh' ? '下次' : 'Next' }} {{ selectedWorkflow.next_run_at }}
                  </span>
                  <span
                    v-if="selectedWorkflow.next_run_at && selectedWorkflow.enabled !== false && formatRelativeCountdown(selectedWorkflow.next_run_at, locale)"
                    class="px-1.5 py-0 rounded-full text-[10px] font-sans bg-[#e5f3fb] dark:bg-[#2b5278]/70 text-[#0077b5] dark:text-[#7dd3fc]"
                  >
                    {{ formatRelativeCountdown(selectedWorkflow.next_run_at, locale) }}
                  </span>
                </div>
              </div>
            </div>

            <!-- Action Bar -->
            <div class="flex flex-wrap items-center gap-1.5 w-full sm:w-auto">
              <button
                v-if="formatScheduleBadge(selectedWorkflow).canToggleEnabled"
                type="button"
                @click="handleToggleEnabled(selectedWorkflow)"
                class="h-8 px-2.5 rounded-xl border text-xs inline-flex items-center gap-1 transition-colors"
                :class="
                  selectedWorkflow.enabled !== false
                    ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
                    : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)]'
                "
                :title="selectedWorkflow.enabled !== false ? t('workflows.disableStep') : t('workflows.enableStep')"
              >
                <Power class="w-3.5 h-3.5" />
                <span class="hidden sm:inline">{{ selectedWorkflow.enabled !== false ? (locale === 'zh' ? '运行中' : 'On') : (locale === 'zh' ? '已暂停' : 'Paused') }}</span>
              </button>

              <!-- Run / Single Account Test Dropdown -->
              <div v-if="selectedWorkflow.trigger_mode !== 'monitor'" class="relative" @click.stop>
                <button
                  type="button"
                  @click="handleRunClick(selectedWorkflow)"
                  class="h-8 px-3 rounded-xl text-xs font-medium tg-accent-btn inline-flex items-center gap-1.5"
                >
                  <Play class="w-3.5 h-3.5" />
                  <span>{{ selectedWorkflow.is_running ? t('workflows.running') : t('workflows.run') }}</span>
                </button>
                <div
                  v-if="runMenuOpen"
                  class="absolute right-0 top-full mt-1.5 z-50 min-w-[186px] rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl py-1"
                >
                  <button
                    type="button"
                    @click="doRunWorkflow(selectedWorkflow)"
                    class="w-full text-left px-3 py-2 text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] border-b border-[var(--tg-border)]"
                  >
                    {{ t('workflows.runAll') }} ({{ getLinkedAccounts(selectedWorkflow).length }})
                  </button>
                  <div class="px-3 py-1 text-[10px] text-[var(--tg-muted)] uppercase tracking-wider">
                    {{ t('workflows.runSingle') }}
                  </div>
                  <div class="max-h-48 overflow-y-auto">
                    <button
                      v-for="acc in getLinkedAccounts(selectedWorkflow)"
                      :key="acc"
                      type="button"
                      @click="doRunWorkflow(selectedWorkflow, [acc])"
                      class="w-full text-left px-3 py-1.5 text-xs font-mono text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] truncate"
                    >
                      {{ acc }}
                    </button>
                  </div>
                </div>
              </div>

              <button
                v-if="selectedWorkflow.last_run && selectedWorkflow.last_run.failed_count > 0 && !selectedWorkflow.is_running"
                type="button"
                @click="handleRetryFailed(selectedWorkflow)"
                :disabled="retryingFailed"
                class="h-8 px-2.5 rounded-xl text-xs font-medium bg-amber-500/12 border border-amber-500/30 text-amber-700 dark:text-amber-300 hover:bg-amber-500/20 inline-flex items-center gap-1 transition-colors disabled:opacity-50"
                :title="locale === 'zh' ? '仅重新运行最近一次失败的账号' : 'Retry only failed accounts from last run'"
              >
                <RotateCcw class="w-3.5 h-3.5" :class="retryingFailed ? 'animate-spin' : ''" />
                <span>{{ locale === 'zh' ? `重跑失败 (${selectedWorkflow.last_run.failed_count})` : `Retry (${selectedWorkflow.last_run.failed_count})` }}</span>
              </button>

              <button
                type="button"
                @click="showDryRunModal = true"
                class="h-8 px-2.5 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] inline-flex items-center gap-1 transition-colors"
                :title="locale === 'zh' ? '不发真实消息，本地沙箱模拟演练每一步结果' : 'Dry-run sandbox simulation'"
              >
                <FlaskConical class="w-3.5 h-3.5 text-emerald-500" />
                <span class="hidden lg:inline">{{ locale === 'zh' ? '模拟演练' : 'Dry-Run' }}</span>
              </button>

              <button
                type="button"
                @click="handleValidateWorkflow(selectedWorkflow)"
                :disabled="healthChecking"
                class="h-8 px-2.5 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] inline-flex items-center gap-1 transition-colors disabled:opacity-50"
                :title="locale === 'zh' ? '运行前检查账号、目标、正则和推送配置' : 'Pre-flight config validation'"
              >
                <Loader2 v-if="healthChecking" class="w-3.5 h-3.5 animate-spin text-[#0088cc]" />
                <ShieldCheck v-else class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
                <span class="hidden lg:inline">{{ locale === 'zh' ? '配置预检' : 'Check' }}</span>
              </button>

              <button
                type="button"
                @click="openEditWorkflow(selectedWorkflow)"
                class="h-8 px-3 rounded-xl text-xs font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] inline-flex items-center gap-1.5 transition-colors"
              >
                <Edit2 class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '画布编排' : 'Canvas' }}</span>
              </button>

              <button
                type="button"
                @click="detailTab = detailTab === 'logs' ? 'overview' : 'logs'"
                class="h-8 px-2.5 rounded-xl text-xs border inline-flex items-center gap-1 transition-colors"
                :class="
                  detailTab === 'logs'
                    ? 'border-[#0088cc]/50 bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                    : 'bg-[var(--tg-subtle)] border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                "
                :title="t('workflows.logs')"
              >
                <FileText class="w-3.5 h-3.5" />
                <span class="hidden lg:inline">{{ t('workflows.logs') }}</span>
              </button>

              <button
                type="button"
                @click="handleTogglePinned(selectedWorkflow)"
                class="w-8 h-8 rounded-xl flex items-center justify-center transition-colors"
                :class="
                  selectedWorkflow.pinned
                    ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#7dd3fc]'
                    : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
                "
                :title="selectedWorkflow.pinned ? (locale === 'zh' ? '取消置顶' : 'Unpin workflow') : (locale === 'zh' ? '置顶任务' : 'Pin workflow')"
                :aria-label="selectedWorkflow.pinned ? (locale === 'zh' ? '取消置顶' : 'Unpin workflow') : (locale === 'zh' ? '置顶任务' : 'Pin workflow')"
              >
                <Pin class="w-3.5 h-3.5" :class="selectedWorkflow.pinned ? 'rotate-45' : ''" />
              </button>

              <button
                type="button"
                @click="handleDuplicateWorkflow(selectedWorkflow)"
                class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="t('workflows.duplicate')"
              >
                <Copy class="w-3.5 h-3.5" />
              </button>

              <button
                type="button"
                @click="handleExportSingle(selectedWorkflow)"
                class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="locale === 'zh' ? '脱敏导出 JSON' : 'Export JSON'"
              >
                <Download class="w-3.5 h-3.5" />
              </button>

              <button
                type="button"
                @click="handleDeleteWorkflow(selectedWorkflow)"
                class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-rose-500 hover:bg-rose-500/10 transition-colors"
                :title="t('workflows.delete')"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <!-- Detail Workspace Segmented Tabs -->
          <div class="px-4 py-2 bg-[var(--tg-surface)]/80 border-b border-[var(--tg-border)] flex items-center justify-between gap-2 shrink-0">
            <div class="inline-flex items-center p-0.5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
              <button
                type="button"
                @click="detailTab = 'overview'"
                class="px-3 py-1 rounded-lg text-xs font-medium transition-colors"
                :class="
                  detailTab === 'overview'
                    ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs'
                    : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                "
              >
                {{ locale === 'zh' ? '流程总览' : 'Overview' }}
              </button>
              <button
                type="button"
                @click="detailTab = 'logs'"
                class="px-3 py-1 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 transition-colors"
                :class="
                  detailTab === 'logs'
                    ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs'
                    : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
                "
              >
                <span>{{ locale === 'zh' ? '运行日志与历史' : 'Logs & History' }}</span>
                <span
                  v-if="selectedWorkflow.is_running"
                  class="w-1.5 h-1.5 rounded-full bg-[#0088cc] animate-pulse"
                ></span>
              </button>
            </div>

            <button
              v-if="selectedWorkflow.trigger_mode !== 'monitor'"
              type="button"
              @click="openTargetDrawer(collectWorkflowTargets(selectedWorkflow)[0] || '')"
              class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl text-[11px] font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:bg-[var(--tg-subtle)] transition-colors"
            >
              <MessageSquare class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '侧边实时对话联调' : 'Live Bot Drawer' }}</span>
            </button>
          </div>

          <!-- ==================== TAB 1: OVERVIEW ==================== -->
          <div v-if="detailTab === 'overview'" class="flex-1 overflow-y-auto custom-scrollbar p-3.5 sm:p-4 space-y-3">
            <!-- Inline Pre-flight Health Check Report -->
            <div
              v-if="healthReport"
              class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border space-y-2"
              :class="healthReport.ok ? 'border-emerald-500/30' : 'border-rose-500/35'"
            >
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-1.5 text-xs font-semibold">
                  <CheckCircle2 v-if="healthReport.ok" class="w-4 h-4 text-emerald-500" />
                  <ShieldAlert v-else class="w-4 h-4 text-rose-500" />
                  <span class="text-[var(--tg-text)]">
                    {{ healthReport.ok ? (locale === 'zh' ? '预检通过' : 'Pre-flight OK') : (locale === 'zh' ? '预检发现问题' : 'Pre-flight Issues') }}
                  </span>
                </div>
                <button
                  type="button"
                  @click="healthReport = null"
                  :aria-label="locale === 'zh' ? '关闭预检报告' : 'Close health report'"
                  class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
                >
                  <X class="w-3.5 h-3.5" />
                </button>
              </div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                <div
                  v-for="(chk, idx) in healthReport.checks"
                  :key="idx"
                  class="px-2.5 py-2 rounded-xl text-[11px] flex items-start gap-2 border"
                  :class="
                    chk.level === 'error'
                      ? 'bg-rose-500/8 border-rose-500/25 text-rose-700 dark:text-rose-300'
                      : chk.level === 'warning'
                        ? 'bg-amber-500/8 border-amber-500/25 text-amber-800 dark:text-amber-300'
                        : 'bg-emerald-500/8 border-emerald-500/20 text-emerald-800 dark:text-emerald-300'
                  "
                >
                  <ShieldAlert v-if="chk.level === 'error'" class="w-3.5 h-3.5 shrink-0 mt-0.5" />
                  <AlertTriangle v-else-if="chk.level === 'warning'" class="w-3.5 h-3.5 shrink-0 mt-0.5" />
                  <CheckCircle2 v-else class="w-3.5 h-3.5 shrink-0 mt-0.5" />
                  <div class="min-w-0">
                    <div class="font-medium">{{ chk.title }}</div>
                    <div class="opacity-80 text-[10px] break-all mt-0.5">{{ chk.detail }}</div>
                  </div>
                </div>
              </div>
            </div>

            <!-- Key Metadata Strip -->
            <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
              <div class="p-2.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)]">
                <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '关联账号' : 'Accounts' }}</div>
                <div class="text-xs font-semibold text-[var(--tg-text)] mt-0.5 flex items-center gap-1.5 truncate">
                  <Users class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7] shrink-0" />
                  <span class="truncate">{{ formatAccountBadge(selectedWorkflow) }}</span>
                </div>
              </div>
              <div class="p-2.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)]">
                <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '调度方式' : 'Trigger' }}</div>
                <div class="text-xs font-semibold font-mono text-[var(--tg-text)] mt-0.5 truncate">
                  {{ formatScheduleBadge(selectedWorkflow).text }}
                </div>
              </div>
              <div class="p-2.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)]">
                <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '下次预计执行' : 'Next Run' }}</div>
                <div
                  class="text-[11px] sm:text-xs font-semibold font-mono tabular-nums text-[var(--tg-text)] mt-0.5 flex items-center gap-1"
                  :title="selectedWorkflow.next_run_at || undefined"
                >
                  <CalendarClock class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                  <span class="whitespace-nowrap">{{ formatNextRunShort(selectedWorkflow.next_run_at) || (selectedWorkflow.trigger_mode === 'monitor' ? (locale === 'zh' ? '实时触发' : 'Real-time') : '-') }}</span>
                </div>
              </div>
              <div class="p-2.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)]">
                <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '节点步骤' : 'Steps' }}</div>
                <div class="text-xs font-semibold font-mono text-[var(--tg-text)] mt-0.5">
                  {{ selectedWorkflow.steps.filter(s => s.enabled !== false).length }} {{ t('workflows.stepsCount') }}
                  <span v-if="selectedWorkflow.retry_failed_after_minutes" class="text-[10px] font-normal text-[var(--tg-muted)]"> · +{{ selectedWorkflow.retry_failed_after_minutes }}m补跑</span>
                </div>
              </div>
            </div>

            <!-- Targets Strip with 1-Click Open in WebChat -->
            <div
              v-if="selectedWorkflow.trigger_mode !== 'monitor' && collectWorkflowTargets(selectedWorkflow).length > 0"
              class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] space-y-2"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-semibold text-[var(--tg-text)]">
                  {{ locale === 'zh' ? `执行目标 (${collectWorkflowTargets(selectedWorkflow).length})` : `Targets (${collectWorkflowTargets(selectedWorkflow).length})` }}
                </span>
                <span class="text-[11px] text-[var(--tg-muted)]">
                  {{ locale === 'zh' ? '点击任意目标可在侧边抽屉实时互动并抓取节点' : 'Click any target to open live chat drawer' }}
                </span>
              </div>
              <div class="flex flex-wrap gap-1.5">
                <button
                  v-for="tgt in collectWorkflowTargets(selectedWorkflow)"
                  :key="tgt"
                  type="button"
                  @click="openTargetDrawer(tgt)"
                  class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors"
                  :title="locale === 'zh' ? `侧边实时对话联调 ${tgt}` : `Live chat drawer for ${tgt}`"
                >
                  <AtSign class="w-3 h-3 text-[#0088cc] dark:text-[#5eb5f7]" />
                  <span>{{ tgt.replace(/^@/, '') }}</span>
                  <MessageSquare class="w-3 h-3 text-[var(--tg-muted)]" />
                </button>
              </div>
            </div>

            <!-- Monitor Config Summary -->
            <div
              v-else-if="selectedWorkflow.trigger_mode === 'monitor' && selectedWorkflow.monitor_config"
              class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] space-y-2 text-xs"
            >
              <div class="font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '监听触发条件' : 'Monitor Trigger Rule' }}</div>
              <div class="flex flex-wrap gap-2 text-[11px] font-mono">
                <span class="px-2.5 py-1 rounded-full bg-emerald-500/10 text-emerald-700 dark:text-emerald-400">
                  {{ locale === 'zh' ? '关键词：' : 'Keywords: ' }}{{ selectedWorkflow.monitor_config.keywords }}
                </span>
                <span v-if="selectedWorkflow.monitor_config.exclude_keywords" class="px-2.5 py-1 rounded-full bg-[var(--tg-subtle)] text-[var(--tg-muted)]">
                  {{ locale === 'zh' ? '排除：' : 'Exclude: ' }}{{ selectedWorkflow.monitor_config.exclude_keywords }}
                </span>
                <span v-if="selectedWorkflow.monitor_config.listen_chats" class="px-2.5 py-1 rounded-full bg-[var(--tg-subtle)] text-[var(--tg-text)]">
                  {{ locale === 'zh' ? '指定群：' : 'Chats: ' }}{{ selectedWorkflow.monitor_config.listen_chats.replace(/\n+/g, ', ') }}
                </span>
              </div>
            </div>

            <!-- Live Visual Pipeline Strip (Click any node to jump straight to Canvas Editor) -->
            <div class="p-4 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] space-y-3">
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-semibold text-[var(--tg-text)]">
                  {{ locale === 'zh' ? '可视化执行流程' : 'Execution Pipeline' }}
                </span>
                <div class="flex items-center gap-3">
                  <button
                    type="button"
                    @click="handleCopyWorkflowRunbook(selectedWorkflow)"
                    class="text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                    :title="locale === 'zh' ? '复制可读 Markdown 任务说明（不含任何密钥）' : 'Copy readable Markdown runbook (no secrets)'"
                  >
                    {{ locale === 'zh' ? '复制 Markdown 清单' : 'Copy Runbook' }}
                  </button>
                  <button
                    type="button"
                    @click="openEditWorkflow(selectedWorkflow)"
                    class="text-[11px] font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
                  >
                    {{ locale === 'zh' ? '打开完整连线画布 →' : 'Open Full Canvas →' }}
                  </button>
                </div>
              </div>

              <div class="flex flex-wrap items-center gap-2">
                <!-- Start Trigger Pill Card -->
                <button
                  type="button"
                  @click="openEditWorkflow(selectedWorkflow)"
                  class="text-left px-3 py-2.5 rounded-2xl bg-[#e5f3fb]/80 dark:bg-[#2b5278]/50 border border-[#0088cc]/30 dark:border-[#5eb5f7]/30 hover:border-[#0088cc] transition-colors min-w-[132px]"
                >
                  <div class="flex items-center gap-1.5 text-[11px] font-semibold text-[#0077b5] dark:text-[#7dd3fc]">
                    <component :is="formatScheduleBadge(selectedWorkflow).icon" class="w-3.5 h-3.5" />
                    <span>{{ locale === 'zh' ? '开始触发' : 'Trigger' }}</span>
                  </div>
                  <div class="text-xs text-[var(--tg-text)] font-mono truncate max-w-[160px] mt-0.5">
                    {{ formatScheduleBadge(selectedWorkflow).text }}
                  </div>
                </button>

                <template v-for="(s, idx) in selectedWorkflow.steps.filter(st => st.enabled !== false)" :key="s.id || idx">
                  <ChevronRight class="w-4 h-4 text-[#0088cc]/60 dark:text-[#5eb5f7]/60 shrink-0" />
                  <button
                    type="button"
                    @click="openEditWorkflow(selectedWorkflow)"
                    class="text-left px-3 py-2.5 rounded-2xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors min-w-[132px] max-w-[220px]"
                  >
                    <div class="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--tg-text)]">
                      <span class="text-[10px] font-mono text-[#0088cc] dark:text-[#5eb5f7]">{{ idx + 1 }}.</span>
                      <component :is="stepIcons[s.type] || Send" class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                      <span class="truncate">{{ t(`workflows.step.${s.type}`) }}</span>
                    </div>
                    <div class="text-[11px] font-mono text-[var(--tg-muted)] truncate mt-0.5">
                      {{ summarizeStepBrief(s) || (s.delay_after ? `+${s.delay_after}s` : '已配置') }}
                    </div>
                  </button>
                </template>
              </div>

              <p v-if="selectedWorkflow.description" class="text-[11px] text-[var(--tg-muted)] pt-1 border-t border-[var(--tg-border)]">
                {{ selectedWorkflow.description }}
              </p>
            </div>

            <!-- Conversational Modification Bubbles (Telegram-style feedback) -->
            <div v-if="selectedEditThread.length > 0" class="space-y-2 pt-1">
              <div
                v-for="msg in selectedEditThread"
                :key="msg.id"
                class="flex"
                :class="msg.role === 'user' ? 'justify-end' : 'justify-start'"
              >
                <div
                  class="px-3.5 py-2 rounded-2xl text-xs max-w-[85%] leading-relaxed"
                  :class="
                    msg.role === 'user'
                      ? 'bg-[#0088cc] dark:bg-[#2b5278] text-white'
                      : 'bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)]'
                  "
                >
                  <span>{{ msg.text }}</span>
                  <span v-if="msg.meta" class="ml-1.5 text-[10px] font-mono opacity-60">[{{ msg.meta }}]</span>
                </div>
              </div>
            </div>
          </div>

          <!-- ==================== TAB 2: INLINE LOGS & HISTORY ==================== -->
          <div v-else class="flex-1 overflow-y-auto custom-scrollbar p-3.5 sm:p-4 space-y-3">
            <!-- Smart Failure Triage & 1-Click Auto-Fix Panel -->
            <div
              v-if="diagnosisReport && diagnosisReport.workflow_id === selectedWorkflow.id"
              class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] space-y-2.5"
            >
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-2 text-xs font-semibold text-[var(--tg-text)]">
                  <Wrench class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
                  <span>{{ locale === 'zh' ? '智能排障与一键修复' : 'Smart Failure Triage & Auto-Fix' }}</span>
                  <span class="px-2 py-0.5 rounded-full text-[10px] font-mono font-normal bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
                    {{ locale === 'zh' ? `已分析 ${diagnosisReport.analyzed_runs} 次运行` : `${diagnosisReport.analyzed_runs} runs` }}
                  </span>
                </div>
                <button
                  type="button"
                  @click="diagnosisReport = null"
                  aria-label="关闭诊断面板"
                  class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
                >
                  <X class="w-3.5 h-3.5" />
                </button>
              </div>

              <div
                v-if="diagnosisReport.findings.length === 0"
                class="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/25 text-xs text-emerald-700 dark:text-emerald-300"
              >
                {{ locale === 'zh' ? '近期运行记录健康，未发现异常失败模式。' : 'Recent runs look healthy with no failure patterns detected.' }}
              </div>

              <div v-else class="space-y-2">
                <div
                  v-for="f in diagnosisReport.findings"
                  :key="f.code"
                  class="p-3 rounded-xl border flex flex-wrap items-start justify-between gap-3"
                  :class="{
                    'bg-rose-500/8 border-rose-500/25': f.severity === 'high',
                    'bg-amber-500/8 border-amber-500/25': f.severity === 'medium',
                    'bg-[var(--tg-subtle)] border-[var(--tg-border)]': f.severity !== 'high' && f.severity !== 'medium',
                  }"
                >
                  <div class="min-w-0 flex-1 space-y-1">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span class="text-xs font-semibold text-[var(--tg-text)]">{{ f.title }}</span>
                      <span
                        v-if="f.occurrences > 0"
                        class="px-1.5 py-0.5 rounded-md text-[10px] font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)]"
                      >
                        ×{{ f.occurrences }}
                      </span>
                    </div>
                    <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">{{ f.explanation }}</p>
                    <div v-if="f.affected_accounts.length" class="text-[10px] font-mono text-[var(--tg-muted)]">
                      {{ locale === 'zh' ? '受影响账号：' : 'Accounts: ' }}{{ f.affected_accounts.join(', ') }}
                    </div>
                  </div>
                  <div class="flex items-center gap-1.5 shrink-0">
                    <button
                      v-if="f.patch_id && f.patch_label"
                      type="button"
                      @click="handleApplyAutoFix(selectedWorkflow, f.patch_id)"
                      :disabled="applyingFixId === f.patch_id"
                      class="px-3 py-1.5 rounded-xl text-xs font-medium tg-accent-btn inline-flex items-center gap-1 disabled:opacity-50"
                    >
                      <Loader2 v-if="applyingFixId === f.patch_id" class="w-3 h-3 animate-spin" />
                      <Sparkles v-else class="w-3 h-3" />
                      <span>{{ f.patch_label }}</span>
                    </button>
                    <button
                      v-else-if="f.action_hint === 'open_accounts'"
                      type="button"
                      @click="router.push('/accounts')"
                      class="px-3 py-1.5 rounded-xl text-xs bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc]"
                    >
                      {{ locale === 'zh' ? '前往账号管理 →' : 'Accounts →' }}
                    </button>
                    <button
                      v-else-if="f.action_hint === 'open_dry_run'"
                      type="button"
                      @click="showDryRunModal = true"
                      class="px-3 py-1.5 rounded-xl text-xs bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc]"
                    >
                      {{ locale === 'zh' ? '打开模拟演练 →' : 'Dry-Run →' }}
                    </button>
                  </div>
                </div>
              </div>
            </div>

            <!-- Live / Latest Run Status Card -->
            <div class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] space-y-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex items-center gap-2">
                  <Terminal class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
                  <span class="text-xs font-semibold text-[var(--tg-text)]">
                    {{
                      inlineRunStatus?.state === 'running'
                        ? (locale === 'zh' ? '实时执行中' : 'Running Live')
                        : (locale === 'zh' ? '最近执行状态' : 'Latest Run Status')
                    }}
                  </span>
                  <span
                    v-if="inlineRunStatus"
                    class="px-2 py-0.5 rounded-full text-[10px] font-mono"
                    :class="
                      inlineRunStatus.state === 'running'
                        ? 'bg-[#e5f3fb] text-[#0077b5] dark:bg-[#2b5278] dark:text-[#7dd3fc]'
                        : inlineRunStatus.failed_count > 0
                          ? 'bg-rose-500/12 text-rose-600 dark:text-rose-400'
                          : inlineRunStatus.success_count > 0
                            ? 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-400'
                            : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)]'
                    "
                  >
                    {{
                      inlineRunStatus.state === 'running'
                        ? `${(inlineRunStatus.success_count || 0) + (inlineRunStatus.failed_count || 0)}/${inlineRunStatus.total_accounts}`
                        : `✓ ${inlineRunStatus.success_count || 0} / ✗ ${inlineRunStatus.failed_count || 0}`
                    }}
                  </span>
                </div>
                <div class="flex items-center gap-1.5">
                  <button
                    v-if="inlineRunStatus?.state === 'running'"
                    type="button"
                    @click="handleStopInlineRun(selectedWorkflow)"
                    class="h-7 px-2.5 rounded-lg text-[11px] font-medium bg-rose-500/12 text-rose-600 dark:text-rose-400 border border-rose-500/25 inline-flex items-center gap-1 hover:bg-rose-500/20"
                  >
                    <Square class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '停止' : 'Stop' }}</span>
                  </button>
                  <button
                    v-else-if="(inlineRunStatus?.failed_count || selectedWorkflow.last_run?.failed_count || 0) > 0"
                    type="button"
                    @click="handleRetryFailed(selectedWorkflow)"
                    :disabled="retryingFailed"
                    class="h-7 px-2.5 rounded-lg text-[11px] font-medium bg-amber-500/12 text-amber-700 dark:text-amber-300 border border-amber-500/25 inline-flex items-center gap-1 hover:bg-amber-500/20"
                  >
                    <RotateCcw class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '重跑失败账号' : 'Retry Failed' }}</span>
                  </button>
                  <button
                    type="button"
                    @click="handleDiagnoseWorkflow(selectedWorkflow)"
                    :disabled="diagnosing"
                    class="h-7 px-2.5 rounded-lg text-[11px] font-medium bg-[var(--tg-subtle)] text-[#0088cc] dark:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] inline-flex items-center gap-1 disabled:opacity-50"
                  >
                    <Loader2 v-if="diagnosing" class="w-3 h-3 animate-spin" />
                    <Wrench v-else class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '智能排障' : 'Diagnose' }}</span>
                  </button>
                  <button
                    type="button"
                    @click="loadInlineLogsAndStatus(selectedWorkflow.id)"
                    :disabled="inlineLogsLoading"
                    class="h-7 px-2 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] inline-flex items-center gap-1"
                  >
                    <RefreshCw class="w-3 h-3" :class="inlineLogsLoading ? 'animate-spin' : ''" />
                    <span>{{ locale === 'zh' ? '刷新' : 'Refresh' }}</span>
                  </button>
                  <button
                    type="button"
                    @click="logsWorkflow = selectedWorkflow; logsLiveMode = Boolean(selectedWorkflow.is_running); showWfLogsModal = true"
                    class="h-7 px-2 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] inline-flex items-center gap-1"
                    :title="locale === 'zh' ? '弹窗全屏查看实时日志' : 'Open full-screen logs modal'"
                  >
                    <ExternalLink class="w-3 h-3" />
                  </button>
                </div>
              </div>

              <!-- Per-account result pills -->
              <div
                v-if="inlineRunStatus?.account_results && inlineRunStatus.account_results.length > 0"
                class="flex flex-wrap gap-1.5"
              >
                <div
                  v-for="ar in inlineRunStatus.account_results"
                  :key="ar.account_name"
                  class="px-2.5 py-1 rounded-xl text-[11px] font-mono border inline-flex items-center gap-1.5"
                  :class="
                    ar.status === 'success'
                      ? 'bg-emerald-500/10 border-emerald-500/25 text-emerald-700 dark:text-emerald-300'
                      : ar.status === 'failed'
                        ? 'bg-rose-500/10 border-rose-500/25 text-rose-600 dark:text-rose-300'
                        : 'bg-[#e5f3fb] dark:bg-[#2b5278]/60 border-[#0088cc]/30 text-[#0077b5] dark:text-[#7dd3fc]'
                  "
                >
                  <span>{{ ar.account_name }}</span>
                  <span v-if="ar.extracted" class="font-semibold">({{ ar.extracted }})</span>
                  <span v-else-if="ar.error" class="max-w-[160px] truncate opacity-80">· {{ ar.error }}</span>
                </div>
              </div>

              <!-- Live Console Output -->
              <div
                v-if="inlineRunStatus?.logs && inlineRunStatus.logs.length > 0"
                class="max-h-56 overflow-y-auto custom-scrollbar p-3 rounded-xl bg-[#0e1621] text-slate-200 font-mono text-[11px] leading-relaxed space-y-0.5"
              >
                <div v-for="(line, lIdx) in inlineRunStatus.logs" :key="lIdx" class="break-words">
                  {{ line }}
                </div>
              </div>
              <div v-else class="text-xs text-[var(--tg-muted)] py-2">
                {{ locale === 'zh' ? '暂无本次实时运行日志，点击上方「运行」立即执行并查看输出。' : 'No active run logs yet. Click Run to start.' }}
              </div>
            </div>

            <!-- Run History List -->
            <div class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] space-y-2.5">
              <div class="flex items-center justify-between">
                <span class="text-xs font-semibold text-[var(--tg-text)]">
                  {{ locale === 'zh' ? `历史执行记录 (${inlineHistory.length})` : `Run History (${inlineHistory.length})` }}
                </span>
              </div>

              <div v-if="inlineLogsLoading && inlineHistory.length === 0" class="py-8 flex items-center justify-center">
                <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
              </div>

              <div v-else-if="inlineHistory.length === 0" class="py-6 text-center text-xs text-[var(--tg-muted)]">
                {{ locale === 'zh' ? '还没有历史运行记录' : 'No run history yet' }}
              </div>

              <div v-else class="space-y-2">
                <div
                  v-for="(item, hIdx) in inlineHistory"
                  :key="item.run_id || hIdx"
                  class="rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)]/60 overflow-hidden"
                >
                  <button
                    type="button"
                    @click="expandedHistoryKey = expandedHistoryKey === (item.run_id || String(hIdx)) ? null : (item.run_id || String(hIdx))"
                    class="w-full px-3 py-2.5 flex items-center justify-between gap-2 text-left hover:bg-[var(--tg-subtle)] transition-colors"
                  >
                    <div class="flex items-center gap-2 min-w-0">
                      <span
                        class="w-2 h-2 rounded-full shrink-0"
                        :class="item.failed_count > 0 ? 'bg-rose-500' : 'bg-emerald-500'"
                      ></span>
                      <span class="text-xs font-mono text-[var(--tg-text)] truncate">
                        {{ formatIsoShort(item.finished_at || item.started_at) }}
                      </span>
                      <span class="text-[11px] font-mono text-[var(--tg-muted)] shrink-0">
                        ✓ {{ item.success_count }} / ✗ {{ item.failed_count }}
                      </span>
                    </div>
                    <component
                      :is="expandedHistoryKey === (item.run_id || String(hIdx)) ? ChevronUp : ChevronDown"
                      class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0"
                    />
                  </button>

                  <div
                    v-if="expandedHistoryKey === (item.run_id || String(hIdx))"
                    class="px-3 pb-3 pt-1 border-t border-[var(--tg-border)] space-y-2"
                  >
                    <div v-if="item.account_results?.length" class="flex flex-wrap gap-1.5">
                      <span
                        v-for="ar in item.account_results"
                        :key="ar.account_name"
                        class="px-2 py-0.5 rounded-lg text-[10px] font-mono border"
                        :class="
                          ar.status === 'success'
                            ? 'bg-emerald-500/10 border-emerald-500/25 text-emerald-700 dark:text-emerald-300'
                            : 'bg-rose-500/10 border-rose-500/25 text-rose-600 dark:text-rose-300'
                        "
                      >
                        {{ ar.account_name }}: {{ ar.extracted || (ar.status === 'success' ? 'OK' : ar.error || 'Failed') }}
                      </span>
                    </div>
                    <div
                      v-if="item.logs?.length"
                      class="max-h-48 overflow-y-auto custom-scrollbar p-2.5 rounded-lg bg-[#0e1621] text-slate-200 font-mono text-[10px] leading-relaxed space-y-0.5"
                    >
                      <div v-for="(line, li) in item.logs" :key="li" class="break-words">{{ line }}</div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- Bottom Telegram-Style Natural-Language Quick Adjustment Composer -->
          <div class="p-3 bg-[var(--tg-surface)] border-t border-[var(--tg-border)] space-y-2 shrink-0">
            <div class="flex flex-wrap items-center gap-1.5">
              <button
                v-for="chip in nlQuickSuggestions"
                :key="chip"
                type="button"
                :disabled="nlEditing"
                @click="submitNlEdit(chip)"
                class="px-2.5 py-1 rounded-full text-[11px] bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[#0077b5] dark:hover:text-[#7dd3fc] hover:border-[#0088cc]/50 transition-colors disabled:opacity-40"
              >
                + {{ chip }}
              </button>
            </div>
            <div class="flex items-center gap-2">
              <input
                v-model="nlEditInput"
                type="text"
                @keydown.enter.prevent="submitNlEdit()"
                :placeholder="locale === 'zh' ? '像发消息一样快速微调此任务（如：改成每天 09:30 / 再加一个 @cloud_bot / 删除最后一步）' : 'Type an adjustment (e.g. change to daily 09:30, add @cloud_bot)...'"
                class="flex-1 h-9 px-3.5 rounded-full text-xs bg-[var(--tg-subtle)] border border-transparent focus:border-[#0088cc] dark:focus:border-[#5eb5f7] text-[var(--tg-text)] outline-none transition-colors"
              />
              <button
                type="button"
                :disabled="nlEditing || !nlEditInput.trim()"
                @click="submitNlEdit()"
                class="h-9 px-4 rounded-full text-xs font-medium tg-accent-btn inline-flex items-center gap-1.5 disabled:opacity-40 shrink-0"
              >
                <Loader2 v-if="nlEditing" class="w-3.5 h-3.5 animate-spin" />
                <Send v-else class="w-3.5 h-3.5" />
                <span class="hidden sm:inline">{{ locale === 'zh' ? '应用修改' : 'Apply' }}</span>
              </button>
            </div>
          </div>
        </template>
      </section>
    </div>

    <!-- Modals -->
    <WorkflowLogsModal
      :isOpen="showWfLogsModal"
      :workflow="logsWorkflow"
      :liveMode="logsLiveMode"
      @close="showWfLogsModal = false"
      @updated="loadAll"
    />
    <EditTaskModal
      :isOpen="showLegacyEditModal"
      :task="editingLegacyTask"
      @close="showLegacyEditModal = false"
      @success="loadAll"
    />
    <TaskLogsModal
      :isOpen="showLegacyLogsModal"
      :task="logsLegacyTask"
      :runAccount="logsLegacyRunAccount"
      @close="showLegacyLogsModal = false"
    />

    <!-- Single-Workflow Sanitized Export Modal -->
    <Modal
      :isOpen="showExportModal"
      @close="showExportModal = false"
      :title="locale === 'zh' ? `脱敏导出 · ${exportWorkflowName}` : `Export · ${exportWorkflowName}`"
      maxWidthClass="max-w-lg"
    >
      <div class="space-y-3">
        <p class="text-xs text-[var(--tg-muted)] leading-relaxed">
          {{ locale === 'zh' ? '已自动去除你的账号名与执行历史，仅保留触发规则和步骤编排，可放心分享给他人导入使用。' : 'Account bindings and run history have been stripped for safe sharing.' }}
        </p>
        <textarea
          :value="exportJsonText"
          readonly
          rows="10"
          class="w-full p-3 rounded-xl text-[11px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
        ></textarea>
        <div class="flex items-center justify-end gap-2">
          <button
            type="button"
            @click="downloadExportJson"
            class="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs border border-[var(--tg-border)] text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
          >
            <Download class="w-3.5 h-3.5" /> {{ locale === 'zh' ? '下载 JSON' : 'Download' }}
          </button>
          <button
            type="button"
            @click="copyExportJson"
            class="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-xl text-xs font-medium tg-accent-btn"
          >
            <Copy class="w-3.5 h-3.5" /> {{ locale === 'zh' ? '复制 JSON' : 'Copy JSON' }}
          </button>
        </div>
      </div>
    </Modal>

    <!-- Single-Workflow Import Modal -->
    <Modal
      :isOpen="showImportModal"
      @close="showImportModal = false"
      :title="locale === 'zh' ? '导入任务配置 (JSON)' : 'Import Workflows (JSON)'"
      maxWidthClass="max-w-lg"
    >
      <div class="space-y-3">
        <div class="flex items-center justify-between gap-2">
          <p class="text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '粘贴他人分享的任务 JSON，或直接选择 .json 文件。' : 'Paste shared workflow JSON or pick a .json file.' }}
          </p>
          <label class="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl text-xs border border-[var(--tg-border)] text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] cursor-pointer shrink-0">
            <Upload class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '选文件' : 'File' }}</span>
            <input type="file" accept=".json,application/json" class="hidden" @change="handleImportFile" />
          </label>
        </div>
        <textarea
          v-model="importJsonText"
          rows="7"
          :placeholder="locale === 'zh' ? '支持粘贴单条任务 JSON、批量导出的 { workflows: [...] } 或完整备份 JSON...' : 'Paste single workflow, { workflows: [...] }, or backup JSON...'"
          class="w-full p-3 rounded-xl text-[11px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
        ></textarea>

        <!-- Live Import Preview & Conflict Strategy -->
        <div v-if="importPreview.error" class="p-2.5 rounded-xl bg-rose-500/10 border border-rose-500/25 text-xs text-rose-600 dark:text-rose-400">
          {{ importPreview.error }}
        </div>
        <div
          v-else-if="importPreview.items.length > 0"
          class="p-3 rounded-xl bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] space-y-2.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span class="font-semibold text-[var(--tg-text)]">
              {{ locale === 'zh' ? `已识别 ${importPreview.items.length} 条任务` : `Detected ${importPreview.items.length} workflow(s)` }}
              <span v-if="importPreview.conflictCount > 0" class="text-amber-600 dark:text-amber-400 font-normal ml-1">
                ({{ locale === 'zh' ? `${importPreview.conflictCount} 条同名冲突` : `${importPreview.conflictCount} name conflict(s)` }})
              </span>
            </span>
            <div class="flex items-center gap-1">
              <button
                v-for="cm in [
                  { id: 'rename', zh: '重命名保留', en: 'Rename' },
                  { id: 'skip', zh: '跳过同名', en: 'Skip' },
                  { id: 'overwrite', zh: '覆盖同名', en: 'Overwrite' },
                ]"
                :key="cm.id"
                type="button"
                @click="importConflictMode = cm.id as any"
                class="px-2 py-0.5 rounded-lg text-[11px] border transition-colors"
                :class="
                  importConflictMode === cm.id
                    ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/40 font-medium'
                    : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:text-[var(--tg-text)]'
                "
              >
                {{ locale === 'zh' ? cm.zh : cm.en }}
              </button>
            </div>
          </div>

          <div class="max-h-36 overflow-y-auto space-y-1 pr-0.5">
            <div
              v-for="(item, idx) in importPreview.items"
              :key="`imp_${idx}`"
              class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-[var(--tg-surface)] border border-[var(--tg-border)] text-xs"
            >
              <div class="min-w-0 flex-1">
                <div class="font-medium text-[var(--tg-text)] truncate">{{ item.name }}</div>
                <div class="text-[10px] font-mono text-[var(--tg-muted)] truncate">
                  {{ item.triggerMode }} · {{ item.stepsCount }} {{ locale === 'zh' ? '步' : 'steps' }} · {{ item.targetSummary }}
                </div>
              </div>
              <span
                class="px-2 py-0.5 rounded-full text-[10px] font-medium shrink-0"
                :class="
                  item.hasConflict
                    ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                    : 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                "
              >
                {{ item.hasConflict ? (locale === 'zh' ? '同名冲突' : 'Conflict') : (locale === 'zh' ? '新增' : 'New') }}
              </span>
            </div>
          </div>
        </div>

        <div class="flex items-center justify-end gap-2">
          <button
            type="button"
            @click="showImportModal = false"
            class="px-3 py-1.5 rounded-xl text-xs border border-[var(--tg-border)] text-[var(--tg-muted)]"
          >
            {{ locale === 'zh' ? '取消' : 'Cancel' }}
          </button>
          <button
            type="button"
            :disabled="importingSingle || importPreview.items.length === 0"
            @click="submitImportSingle"
            class="px-3.5 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
          >
            {{
              importingSingle
                ? (locale === 'zh' ? '导入中...' : 'Importing...')
                : (locale === 'zh' ? `确认导入 (${importPreview.items.length})` : `Import (${importPreview.items.length})`)
            }}
          </button>
        </div>
      </div>
    </Modal>

    <!-- Plain-Language Natural Workflow Generator Modal -->
    <Modal
      :isOpen="showAiModal"
      @close="showAiModal = false"
      :title="locale === 'zh' ? '白话一句话新建任务' : 'Create Workflow from Description'"
      maxWidthClass="max-w-xl"
    >
      <div class="space-y-3.5">
        <p class="text-xs text-[var(--tg-muted)] leading-relaxed">
          {{ locale === 'zh' ? '用日常口语描述你的目标（支持多 Bot 定时签到、关键词监控转发、多群串联、过验证与积分提取），自动生成可直接编辑的可视化画布。' : 'Describe what you want to automate in plain words to generate an editable visual workflow.' }}
        </p>

        <div class="space-y-1.5">
          <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '常用示例（点击填入）' : 'Examples' }}</div>
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="ex in aiExamplePrompts"
              :key="ex.labelEn"
              type="button"
              @click="aiPrompt = locale === 'zh' ? ex.textZh : ex.textEn"
              class="px-2.5 py-1 rounded-full text-[11px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors"
            >
              {{ locale === 'zh' ? ex.labelZh : ex.labelEn }}
            </button>
          </div>
        </div>

        <textarea
          v-model="aiPrompt"
          rows="4"
          @keydown.ctrl.enter.prevent="runAiGenerate"
          @keydown.meta.enter.prevent="runAiGenerate"
          :placeholder="locale === 'zh' ? '例如：每天早上 8:00 给 @emby_bot 和 @cloud_bot 点击「签到」并过验证，检查包含签到成功并提取积分' : 'Describe your task...'"
          class="w-full p-3 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc] leading-relaxed"
        ></textarea>

        <div class="flex items-center justify-between gap-2">
          <span class="text-[11px] text-[var(--tg-muted)]">
            {{ locale === 'zh' ? 'Ctrl + Enter 生成 · 已配置模型时由 AI 解析，未配置时自动本地规则解析' : 'Ctrl+Enter to generate' }}
          </span>
          <button
            type="button"
            @click="runAiGenerate"
            :disabled="aiGenerating || !aiPrompt.trim()"
            class="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-40 shrink-0"
          >
            <Loader2 v-if="aiGenerating" class="w-3.5 h-3.5 animate-spin" />
            <Sparkles v-else class="w-3.5 h-3.5" />
            <span>{{ aiGenerating ? (locale === 'zh' ? '生成中...' : 'Generating...') : (locale === 'zh' ? '生成草稿' : 'Generate') }}</span>
          </button>
        </div>

        <div
          v-if="aiResult?.draft"
          class="p-3.5 rounded-2xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] space-y-2.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2 min-w-0">
              <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ aiResult.draft.name }}</span>
              <span class="px-2 py-0.5 rounded-full text-[10px] font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
                {{ aiResult.mode === 'ai' ? 'AI' : (locale === 'zh' ? '规则解析' : 'Local') }}
              </span>
            </div>
            <span class="text-[11px] font-mono text-[var(--tg-muted)]">
              {{ formatScheduleBadge(aiResult.draft).text }}
            </span>
          </div>

          <p class="text-[11px] text-[var(--tg-muted)]">{{ aiResult.summary }}</p>

          <div class="flex flex-wrap items-center gap-1.5">
            <template v-for="(s, idx) in aiResult.draft.steps" :key="s.id || idx">
              <span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] bg-[var(--tg-surface)] text-[var(--tg-text)] border border-[var(--tg-border)]">
                <component :is="stepIcons[s.type] || Send" class="w-3 h-3 text-[#0088cc] dark:text-[#5eb5f7]" />
                <span>{{ t(`workflows.step.${s.type}`) }}</span>
              </span>
              <ChevronRight v-if="idx < aiResult.draft.steps.length - 1" class="w-3 h-3 text-[var(--tg-muted)]" />
            </template>
          </div>

          <div
            v-if="aiResult.warnings?.length"
            class="text-[11px] text-amber-700 dark:text-amber-300 bg-amber-500/10 border border-amber-500/20 rounded-xl px-3 py-1.5 leading-relaxed"
          >
            {{ aiResult.warnings.join(' ') }}
          </div>

          <div class="flex flex-wrap items-center justify-end gap-2 pt-1.5 border-t border-[var(--tg-border)]">
            <button
              type="button"
              :disabled="aiSavingDirect"
              @click="saveAiDraftDirectly"
              class="px-3.5 py-1.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] disabled:opacity-50"
            >
              {{ aiSavingDirect ? (locale === 'zh' ? '保存中...' : 'Saving...') : (locale === 'zh' ? '直接保存' : 'Save Directly') }}
            </button>
            <button
              type="button"
              @click="openAiDraftInCanvas"
              class="inline-flex items-center gap-1 px-4 py-1.5 rounded-xl text-xs font-medium tg-accent-btn"
            >
              <Edit2 class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '打开画布微调' : 'Edit in Canvas' }}</span>
            </button>
          </div>
        </div>
      </div>
    </Modal>
    <!-- Built-in Template Gallery Modal -->
    <TemplateGalleryModal
      :isOpen="showTemplateGallery"
      @close="showTemplateGallery = false"
      @created="handleTemplateCreated"
      @open-draft="handleTemplateDraft"
    />

    <!-- Interactive Dry-Run Simulator Modal -->
    <DryRunModal
      :isOpen="showDryRunModal"
      :workflow="selectedWorkflow"
      :accounts="allAccounts"
      @close="showDryRunModal = false"
    />

    <!-- 24h Schedule Timeline & Smart Stagger Modal -->
    <ScheduleTimelineModal
      :isOpen="showScheduleModal"
      @close="showScheduleModal = false"
      @select-workflow="(id) => { selectedWorkflowId = id; mobileDetailOpen = true }"
      @staggered="loadAll"
    />

    <!-- Live Bot Chat Side Drawer -->
    <TargetChatDrawer
      :isOpen="showTargetDrawer"
      :accounts="allAccounts"
      :defaultAccount="
        selectedWorkflow && selectedWorkflow.account_names?.length && !selectedWorkflow.account_names.includes('*')
          ? selectedWorkflow.account_names[0]
          : allAccounts[0] || ''
      "
      :target="targetDrawerValue"
      :workflowName="selectedWorkflow?.name"
      @close="showTargetDrawer = false"
      @append-step="handleAppendStepFromTargetDrawer"
      @open-full-chat="({ target, account }) => { showTargetDrawer = false; openTargetInWebChat(target, account ? { ...selectedWorkflow!, account_names: [account] } : selectedWorkflow || undefined) }"
    />
  </div>
</template>
