<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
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
} from 'lucide-vue-next'
import {
  listWorkflows,
  createWorkflow,
  updateWorkflow,
  deleteWorkflow,
  duplicateWorkflow,
  startWorkflowRun,
  exportSingleWorkflow,
  migrateLegacySignTask,
  aiGenerateWorkflow,
  listSignTasks,
  deleteSignTask,
  startSignTaskRun,
  listAccounts,
  type AIGenerateWorkflowResult,
  type WorkflowCategory,
  type WorkflowItem,
  type WorkflowStepType,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import Modal from '../components/Modal.vue'
import WorkflowCanvasEditor from '../components/workflows/WorkflowCanvasEditor.vue'
import WorkflowLogsModal from '../components/workflows/WorkflowLogsModal.vue'
import EditTaskModal from '../components/tasks/EditTaskModal.vue'
import TaskLogsModal from '../components/tasks/TaskLogsModal.vue'

const route = useRoute()
const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

// 3 unified visual categories: scheduled (定时) | monitor (监控) | workflow (工作流)
const activeCategory = ref<WorkflowCategory>('scheduled')

const workflows = ref<WorkflowItem[]>([])
const allAccounts = ref<string[]>([])
const pageLoading = ref(true)

// Canvas Editor state
const showCanvasEditor = ref(false)
const editingWorkflow = ref<WorkflowItem | null>(null)
const creatingCategory = ref<WorkflowCategory>('scheduled')

// Workflow logs modal
const showWfLogsModal = ref(false)
const logsWorkflow = ref<WorkflowItem | null>(null)
const logsLiveMode = ref(false)
const runMenuWorkflowId = ref<string | null>(null)

// Legacy Sign Tasks (backward compatibility only for pre-existing old tasks)
const legacyTasks = ref<any[]>([])
const showLegacyEditModal = ref(false)
const editingLegacyTask = ref<any>(null)
const showLegacyLogsModal = ref(false)
const logsLegacyTask = ref<any>(null)
const logsLegacyRunAccount = ref('')
const migratingLegacyName = ref('')

// Search, Status Filter, Single-Workflow Export / Import
const searchQuery = ref('')
const statusFilter = ref<'all' | 'enabled' | 'paused' | 'failed'>('all')
const showExportModal = ref(false)
const exportWorkflowName = ref('')
const exportJsonText = ref('')
const showImportModal = ref(false)
const importJsonText = ref('')
const importingSingle = ref(false)

// AI Natural-Language Task Generator
const showAiModal = ref(false)
const aiPrompt = ref('')
const aiGenerating = ref(false)
const aiSavingDirect = ref(false)
const aiResult = ref<AIGenerateWorkflowResult | null>(null)

const aiExamplePrompts = [
  {
    labelZh: '多Bot定时签到',
    labelEn: 'Multi-Bot Check-in',
    textZh: '每天早上 8:00 给 @emby_bot 和 @cloud_bot 点击「签到」并过验证，检查包含签到成功并提取积分',
    textEn: 'Daily at 08:00 click check-in on @emby_bot and @cloud_bot, pass verification and check success',
  },
  {
    labelZh: '关键词监控转发+推送',
    labelEn: 'Keyword Monitor & Push',
    textZh: '监控群里出现 抽奖、红包、兑换码 时，排除广告，自动转发到收藏夹并推送通知',
    textEn: 'Monitor keywords giveaway, code, exclude ad, forward to Saved Messages and push notify',
  },
  {
    labelZh: '多Bot一条龙串联',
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
      preferred_category: activeCategory.value,
    })
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? 'AI 生成失败' : 'AI generation failed'))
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
    activeCategory.value = resolveWorkflowCategory(created)
    toast.success(locale.value === 'zh' ? `已创建任务「${created.name}」` : `Created "${created.name}"`)
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '保存失败' : 'Save failed'))
  } finally {
    aiSavingDirect.value = false
  }
}

// Multi-select batch operations
const selectedWfIds = ref<string[]>([])
const batchBusy = ref(false)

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
    for (const id of selectedWfIds.value) {
      await updateWorkflow(token, id, { enabled }).catch(() => null)
    }
    toast.success(
      locale.value === 'zh'
        ? `已批量${enabled ? '启用' : '暂停'} ${selectedWfIds.value.length} 条任务`
        : `${enabled ? 'Enabled' : 'Paused'} ${selectedWfIds.value.length} tasks`
    )
    selectedWfIds.value = []
    await loadAll()
  } finally {
    batchBusy.value = false
  }
}

const handleBatchRun = async () => {
  const runnable = workflows.value.filter(
    (w) => selectedWfIds.value.includes(w.id) && w.trigger_mode !== 'monitor'
  )
  if (!runnable.length || batchBusy.value) {
    toast.info(locale.value === 'zh' ? '所选任务均为实时监控，无需手动触发' : 'No runnable non-monitor tasks selected')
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
    for (const id of selectedWfIds.value) {
      await deleteWorkflow(token, id).catch(() => null)
    }
    toast.success(locale.value === 'zh' ? `已删除 ${selectedWfIds.value.length} 条任务` : `Deleted ${selectedWfIds.value.length} tasks`)
    selectedWfIds.value = []
    await loadAll()
  } finally {
    batchBusy.value = false
  }
}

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
  wait: Clock,
}

const resolveWorkflowCategory = (wf: WorkflowItem): WorkflowCategory => {
  if (wf.category === 'scheduled' || wf.category === 'monitor' || wf.category === 'workflow') {
    return wf.category
  }
  if (wf.trigger_mode === 'monitor') return 'monitor'
  if (wf.trigger_mode === 'daily' || wf.trigger_mode === 'range') return 'scheduled'
  return 'workflow'
}

const scheduledWorkflows = computed(() =>
  workflows.value.filter((w) => resolveWorkflowCategory(w) === 'scheduled')
)
const monitorWorkflows = computed(() =>
  workflows.value.filter((w) => resolveWorkflowCategory(w) === 'monitor')
)
const manualWorkflows = computed(() =>
  workflows.value.filter((w) => resolveWorkflowCategory(w) === 'workflow')
)

const visibleWorkflows = computed(() => {
  const base =
    activeCategory.value === 'scheduled'
      ? scheduledWorkflows.value
      : activeCategory.value === 'monitor'
        ? monitorWorkflows.value
        : manualWorkflows.value

  const q = searchQuery.value.trim().toLowerCase()
  return base.filter((wf) => {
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
})

const formatWeekdaysBadge = (days?: number[]): string => {
  if (!days || !days.length || days.length >= 7) return ''
  const labels = locale.value === 'zh' ? ['一', '二', '三', '四', '五', '六', '日'] : ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
  const mapped = days
    .filter((d) => d >= 0 && d <= 6)
    .sort((a, b) => a - b)
    .map((d) => labels[d])
  return mapped.length ? (locale.value === 'zh' ? `周${mapped.join('、')}` : mapped.join(',')) : ''
}

const visibleLegacyTasks = computed(() => {
  if (activeCategory.value === 'scheduled') {
    return legacyTasks.value.filter((t) => t.execution_mode !== 'listen')
  }
  if (activeCategory.value === 'monitor') {
    return legacyTasks.value.filter((t) => t.execution_mode === 'listen')
  }
  return []
})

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
  } catch (e) {
    console.error('Failed to load tasks', e)
  } finally {
    pageLoading.value = false
  }
}

onMounted(() => {
  loadAll()
})

watch(
  () => route.query.account,
  () => {
    loadAll()
  }
)

const openCreateBlank = (cat: WorkflowCategory = activeCategory.value) => {
  editingWorkflow.value = null
  creatingCategory.value = cat
  showCanvasEditor.value = true
}

const openEditWorkflow = (wf: WorkflowItem) => {
  editingWorkflow.value = wf
  creatingCategory.value = resolveWorkflowCategory(wf)
  showCanvasEditor.value = true
}

const openWorkflowLogs = (wf: WorkflowItem, live = false) => {
  logsWorkflow.value = wf
  logsLiveMode.value = live
  showWfLogsModal.value = true
}

const getLinkedAccounts = (wf: WorkflowItem): string[] => {
  if (!wf.account_names?.length || wf.account_names.includes('*')) {
    return allAccounts.value
  }
  return wf.account_names
}

const formatAccountBadge = (wf: WorkflowItem): string => {
  if (!wf.account_names?.length || wf.account_names.includes('*')) {
    return t('workflows.allAccounts')
  }
  if (wf.account_names.length === 1) return wf.account_names[0]
  return `${wf.account_names.length} ${t('workflows.accountsCount')}`
}

const cleanTargetDisplay = (raw: string): string => {
  const s = (raw || '').trim()
  if (!s) return ''
  if (s.toLowerCase() === 'me') return 'me'
  if (/^-?\d+$/.test(s)) return s
  return s.replace(/^https?:\/\/(t\.me|telegram\.me)\//i, '@').replace(/^@@+/, '@').split('?')[0]
}

const collectWorkflowTargets = (wf: WorkflowItem): string[] => {
  const list: string[] = []
  const seen = new Set<string>()
  const push = (v?: string) => {
    const c = cleanTargetDisplay(v || '')
    if (!c) return
    const key = c.toLowerCase()
    if (seen.has(key)) return
    seen.add(key)
    list.push(c)
  }
  if (Array.isArray(wf.target_bots) && wf.target_bots.length > 0) {
    wf.target_bots.forEach((b) => push(b))
  } else if (wf.target_bot) {
    push(wf.target_bot)
  }
  for (const s of wf.steps || []) {
    if (s.enabled !== false && s.type === 'switch_target' && s.target) {
      push(s.target)
    }
  }
  return list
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

const formatScheduleBadge = (
  wf: WorkflowItem
): { text: string; icon: any; canToggleEnabled: boolean; isMonitor: boolean } => {
  if (wf.trigger_mode === 'monitor') {
    return {
      text: wf.enabled === false
        ? (locale.value === 'zh' ? '监控已暂停' : 'Paused')
        : (wf.monitor_active
          ? (locale.value === 'zh' ? '实时监听中' : 'Listening')
          : (locale.value === 'zh' ? '监控已启用' : 'Enabled')),
      icon: Radio,
      canToggleEnabled: true,
      isMonitor: true,
    }
  }
  if (wf.trigger_mode === 'daily') {
    return {
      text: `${t('workflows.trigger.badgeDaily')} ${wf.schedule_time || '08:00'}`,
      icon: Clock,
      canToggleEnabled: true,
      isMonitor: false,
    }
  }
  if (wf.trigger_mode === 'range') {
    return {
      text: `${wf.range_start || '08:00'}-${wf.range_end || '09:30'} ${t('workflows.trigger.badgeRandom')}`,
      icon: Shuffle,
      canToggleEnabled: true,
      isMonitor: false,
    }
  }
  return {
    text: t('workflows.trigger.badgeManual'),
    icon: Hand,
    canToggleEnabled: false,
    isMonitor: false,
  }
}

const handleToggleEnabled = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const nextEnabled = wf.enabled === false
    await updateWorkflow(token, wf.id, { enabled: nextEnabled })
    toast.success(
      nextEnabled
        ? (locale.value === 'zh' ? '已启用' : 'Enabled')
        : (locale.value === 'zh' ? '已暂停' : 'Paused')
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
    runMenuWorkflowId.value = runMenuWorkflowId.value === wf.id ? null : wf.id
  }
}

const doRunWorkflow = async (wf: WorkflowItem, accountNames?: string[]) => {
  runMenuWorkflowId.value = null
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
  activeCategory.value = resolveWorkflowCategory(wf)
  await loadAll()
  if (runAfter && wf.trigger_mode !== 'monitor') {
    await doRunWorkflow(wf, testAccounts && testAccounts.length ? testAccounts : undefined)
  }
}

const handleDuplicateWorkflow = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await duplicateWorkflow(token, wf.id)
    toast.success(t('workflows.duplicated'))
    await loadAll()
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
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || t('tasks.deleteFailed'))
  }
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
      text: wf.trigger_mode === 'monitor'
        ? (locale.value === 'zh' ? '暂无命中' : 'No hits yet')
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

const createBtnLabel = computed(() => {
  if (activeCategory.value === 'scheduled') {
    return locale.value === 'zh' ? '新建定时任务' : 'New Scheduled Task'
  }
  if (activeCategory.value === 'monitor') {
    return locale.value === 'zh' ? '新建监控任务' : 'New Monitor Task'
  }
  return locale.value === 'zh' ? '新建工作流' : 'New Workflow'
})

const emptyHintText = computed(() => {
  if (activeCategory.value === 'scheduled') {
    return locale.value === 'zh'
      ? '用可视化画布编排每日定时或随机时段任务（支持发消息、点按钮、智能过验证、结果提取与推送）。'
      : 'Build daily or random-window scheduled tasks with the visual workflow canvas.'
  }
  if (activeCategory.value === 'monitor') {
    return locale.value === 'zh'
      ? '监听指定群组/频道关键词或正则，命中后可自动转发至收藏夹/目标群、推送通知、抢楼回复或 AI 总结处理。'
      : 'Watch keywords or regex in chats and automatically forward, push notify, reply, or run AI.'
  }
  return locale.value === 'zh'
    ? '编排可一键批量执行的多步骤 Telegram 工作流（如批量加群过验证、打开机器人、组合操作）。'
    : 'Build multi-step Telegram workflows for one-click batch execution across accounts.'
})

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
  const raw = importJsonText.value.trim()
  if (!raw) {
    toast.error(locale.value === 'zh' ? '请粘贴任务 JSON 或选择文件' : 'Paste workflow JSON first')
    return
  }
  let parsed: any
  try {
    parsed = JSON.parse(raw)
  } catch {
    toast.error(locale.value === 'zh' ? 'JSON 格式不正确，请检查' : 'Invalid JSON format')
    return
  }
  const item = Array.isArray(parsed) ? parsed[0] : parsed.workflow || parsed
  if (!item || typeof item !== 'object' || !Array.isArray(item.steps)) {
    toast.error(locale.value === 'zh' ? '未识别到有效的任务步骤数据 (steps)' : 'Missing valid steps array')
    return
  }
  importingSingle.value = true
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const created = await createWorkflow(token, {
      name: String(item.name || (locale.value === 'zh' ? '导入的任务' : 'Imported Workflow')),
      description: String(item.description || ''),
      category: item.category || activeCategory.value,
      target_bot: String(item.target_bot || ''),
      target_bots: Array.isArray(item.target_bots) ? item.target_bots : undefined,
      target_interval: item.target_interval ? String(item.target_interval) : undefined,
      continue_on_target_error: item.continue_on_target_error !== undefined ? Boolean(item.continue_on_target_error) : undefined,
      auto_start_target: Boolean(item.auto_start_target),
      account_names: Array.isArray(item.account_names) && item.account_names.length ? item.account_names : ['*'],
      account_interval: String(item.account_interval || '2-5'),
      trigger_mode: item.trigger_mode || (activeCategory.value === 'monitor' ? 'monitor' : activeCategory.value === 'scheduled' ? 'daily' : 'manual'),
      schedule_time: String(item.schedule_time || '08:00'),
      range_start: String(item.range_start || '08:00'),
      range_end: String(item.range_end || '09:30'),
      schedule_days: Array.isArray(item.schedule_days) ? item.schedule_days : [],
      enabled: item.enabled !== false,
      monitor_config: item.monitor_config || undefined,
      steps: item.steps,
      edges: Array.isArray(item.edges) ? item.edges : [],
    })
    showImportModal.value = false
    importJsonText.value = ''
    activeCategory.value = resolveWorkflowCategory(created)
    toast.success(locale.value === 'zh' ? `已导入「${created.name}」` : `Imported "${created.name}"`)
    await loadAll()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '导入失败' : 'Import failed'))
  } finally {
    importingSingle.value = false
  }
}

const handleMigrateLegacy = async (task: any) => {
  migratingLegacyName.value = task.name
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const created = await migrateLegacySignTask(token, task.name)
    toast.success(
      locale.value === 'zh'
        ? `已将旧任务「${task.name}」转为可视化画布任务（原旧任务仍保留，确认无误后可自行删除）`
        : `Migrated "${task.name}" to canvas workflow`
    )
    activeCategory.value = resolveWorkflowCategory(created)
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
  <div class="relative min-h-[76vh]" @click="runMenuWorkflowId = null">
    <!-- Full-Workspace Visual Workflow Canvas Editor -->
    <WorkflowCanvasEditor
      v-if="showCanvasEditor"
      :workflow="editingWorkflow"
      :initialCategory="creatingCategory"
      @back="showCanvasEditor = false"
      @saved="handleSaved"
    />

    <!-- Task List View -->
    <template v-else>
      <!-- Unified 3-Category Tabs: 定时 | 监控 | 工作流 -->
      <div class="flex flex-wrap items-center justify-between gap-2 mb-4 border-b border-gray-200 dark:border-gray-800">
        <div class="flex items-center gap-6">
          <button
            type="button"
            @click="activeCategory = 'scheduled'"
            class="pb-2 text-sm font-medium border-b-2 transition-colors inline-flex items-center gap-1.5"
            :class="
              activeCategory === 'scheduled'
                ? 'border-gray-900 dark:border-gray-100 text-gray-900 dark:text-gray-100'
                : 'border-transparent text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'
            "
          >
            <Clock class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '定时' : 'Scheduled' }}</span>
            <span class="text-xs font-mono text-gray-400">({{ scheduledWorkflows.length }})</span>
          </button>

          <button
            type="button"
            @click="activeCategory = 'monitor'"
            class="pb-2 text-sm font-medium border-b-2 transition-colors inline-flex items-center gap-1.5"
            :class="
              activeCategory === 'monitor'
                ? 'border-gray-900 dark:border-gray-100 text-gray-900 dark:text-gray-100'
                : 'border-transparent text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'
            "
          >
            <Radio class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '监控' : 'Monitor' }}</span>
            <span class="text-xs font-mono text-gray-400">({{ monitorWorkflows.length }})</span>
          </button>

          <button
            type="button"
            @click="activeCategory = 'workflow'"
            class="pb-2 text-sm font-medium border-b-2 transition-colors inline-flex items-center gap-1.5"
            :class="
              activeCategory === 'workflow'
                ? 'border-gray-900 dark:border-gray-100 text-gray-900 dark:text-gray-100'
                : 'border-transparent text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'
            "
          >
            <Workflow class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '工作流' : 'Workflow' }}</span>
            <span class="text-xs font-mono text-gray-400">({{ manualWorkflows.length }})</span>
          </button>
        </div>

        <div class="flex items-center gap-1.5 mb-1.5">
          <button
            type="button"
            @click="openAiGenerator"
            class="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-gray-800 dark:text-gray-200 border border-gray-300 dark:border-gray-700 hover:border-gray-900 dark:hover:border-gray-200 bg-white dark:bg-gray-900 transition-colors"
            :title="locale === 'zh' ? '用白话一句话让 AI 自动生成任务流程' : 'Generate workflow with AI from plain text'"
          >
            <Sparkles class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? 'AI 生成任务' : 'AI Generate' }}</span>
          </button>
          <button
            type="button"
            @click="showImportModal = true"
            class="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs text-gray-600 dark:text-gray-300 border border-gray-200 dark:border-gray-800 hover:border-gray-400 bg-white dark:bg-gray-900 transition-colors"
            :title="locale === 'zh' ? '导入分享的单条任务 JSON' : 'Import workflow JSON'"
          >
            <Upload class="w-3.5 h-3.5" />
            <span class="hidden sm:inline">{{ locale === 'zh' ? '导入' : 'Import' }}</span>
          </button>
          <button
            type="button"
            @click="openCreateBlank(activeCategory)"
            class="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>{{ createBtnLabel }}</span>
          </button>
        </div>
      </div>

      <!-- Compact Search & Status Filter Bar -->
      <div
        v-if="!pageLoading && (workflows.length > 0 || searchQuery || statusFilter !== 'all')"
        class="flex flex-wrap items-center justify-between gap-2 mb-3.5"
      >
        <div class="relative flex-1 min-w-[180px] max-w-xs">
          <Search class="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            v-model="searchQuery"
            :placeholder="locale === 'zh' ? '搜索任务名、机器人、关键词...' : 'Search name, bot, keyword...'"
            class="w-full h-8 pl-8 pr-2.5 text-xs border border-gray-200 dark:border-gray-800 bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100 outline-none focus:border-gray-400"
          />
        </div>
        <div class="flex items-center gap-1">
          <button
            v-for="sf in [
              { id: 'all', zh: '全部', en: 'All' },
              { id: 'enabled', zh: '已启用', en: 'Active' },
              { id: 'paused', zh: '已暂停', en: 'Paused' },
              { id: 'failed', zh: '最近失败', en: 'Failed' },
            ]"
            :key="sf.id"
            type="button"
            @click="statusFilter = sf.id as any"
            class="px-2 py-1 text-[11px] border transition-colors"
            :class="
              statusFilter === sf.id
                ? 'bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 border-gray-900 dark:border-gray-100'
                : 'bg-white dark:bg-gray-900 text-gray-500 border-gray-200 dark:border-gray-800 hover:border-gray-400'
            "
          >
            {{ locale === 'zh' ? sf.zh : sf.en }}
          </button>
        </div>
      </div>

      <!-- Batch Operations Bar (shown when 1+ workflows selected) -->
      <div
        v-if="!pageLoading && selectedWfIds.length > 0"
        class="mb-3 px-3 py-2 bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 flex flex-wrap items-center justify-between gap-2 text-xs"
      >
        <div class="flex items-center gap-2">
          <span class="font-medium">{{ locale === 'zh' ? `已选 ${selectedWfIds.length} 项` : `${selectedWfIds.length} selected` }}</span>
          <button type="button" @click="toggleSelectAllVisible" class="underline opacity-85 hover:opacity-100">
            {{ locale === 'zh' ? '全选当前页' : 'Select All' }}
          </button>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            :disabled="batchBusy"
            @click="handleBatchEnable(true)"
            class="px-2 py-1 border border-white/30 dark:border-gray-900/30 hover:bg-white/10 dark:hover:bg-black/10 disabled:opacity-50"
          >
            {{ locale === 'zh' ? '批量启用' : 'Enable' }}
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            @click="handleBatchEnable(false)"
            class="px-2 py-1 border border-white/30 dark:border-gray-900/30 hover:bg-white/10 dark:hover:bg-black/10 disabled:opacity-50"
          >
            {{ locale === 'zh' ? '批量暂停' : 'Pause' }}
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            @click="handleBatchRun"
            class="px-2 py-1 border border-white/30 dark:border-gray-900/30 hover:bg-white/10 dark:hover:bg-black/10 disabled:opacity-50"
          >
            {{ locale === 'zh' ? '批量运行' : 'Run' }}
          </button>
          <button
            type="button"
            :disabled="batchBusy"
            @click="handleBatchDelete"
            class="px-2 py-1 border border-rose-400/60 text-rose-200 dark:text-rose-700 hover:bg-rose-500/20 disabled:opacity-50"
          >
            {{ locale === 'zh' ? '批量删除' : 'Delete' }}
          </button>
          <button
            type="button"
            @click="selectedWfIds = []"
            class="px-2 py-1 opacity-75 hover:opacity-100"
          >
            {{ locale === 'zh' ? '取消' : 'Cancel' }}
          </button>
        </div>
      </div>

      <div v-if="pageLoading" class="flex items-center justify-center py-20">
        <svg class="animate-spin w-6 h-6 text-gray-400" viewBox="0 0 24 24" fill="none">
          <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" />
          <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
        </svg>
      </div>

      <!-- Empty State -->
      <div
        v-else-if="visibleWorkflows.length === 0 && visibleLegacyTasks.length === 0"
        class="flex flex-col items-center justify-center py-20 px-4 text-center"
      >
        <div class="w-14 h-14 bg-gray-100 dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 flex items-center justify-center mb-4">
          <Clock v-if="activeCategory === 'scheduled'" class="w-6 h-6 text-gray-500" stroke-width="1.5" />
          <Radio v-else-if="activeCategory === 'monitor'" class="w-6 h-6 text-gray-500" stroke-width="1.5" />
          <Workflow v-else class="w-6 h-6 text-gray-500" stroke-width="1.5" />
        </div>
        <p class="text-sm text-gray-900 dark:text-gray-100 font-medium mb-1">
          {{
            activeCategory === 'scheduled'
              ? (locale === 'zh' ? '暂无定时任务' : 'No scheduled tasks')
              : activeCategory === 'monitor'
                ? (locale === 'zh' ? '暂无监控任务' : 'No monitor tasks')
                : t('workflows.empty')
          }}
        </p>
        <p class="text-xs text-gray-500 max-w-md leading-relaxed mb-5">{{ emptyHintText }}</p>
        <div class="flex flex-wrap items-center justify-center gap-2">
          <button
            type="button"
            @click="openAiGenerator"
            class="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium border border-gray-300 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100 hover:border-gray-900 dark:hover:border-gray-200 transition-colors"
          >
            <Sparkles class="w-4 h-4" />
            <span>{{ locale === 'zh' ? 'AI 一句话生成' : 'Generate with AI' }}</span>
          </button>
          <button
            type="button"
            @click="openCreateBlank(activeCategory)"
            class="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors"
          >
            <Plus class="w-4 h-4" />
            <span>{{ createBtnLabel }}</span>
          </button>
        </div>
      </div>

      <!-- Unified Task Cards List -->
      <div v-else class="space-y-4 pb-20">
        <div v-if="visibleWorkflows.length > 0" class="flex flex-col gap-2.5">
          <div
            v-for="wf in visibleWorkflows"
            :key="wf.id"
            @click="openEditWorkflow(wf)"
            class="group flex flex-col lg:flex-row lg:items-center p-3.5 sm:p-4 bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 hover:border-gray-300 dark:hover:border-gray-700 transition-colors gap-3 cursor-pointer"
            :class="wf.enabled === false && formatScheduleBadge(wf).canToggleEnabled ? 'opacity-65' : ''"
          >
            <div class="flex-1 flex gap-3 min-w-0">
              <div @click.stop class="flex items-start sm:items-center pt-1 sm:pt-0">
                <input
                  type="checkbox"
                  :checked="selectedWfIds.includes(wf.id)"
                  @change="toggleSelectWf(wf.id)"
                  class="w-3.5 h-3.5 accent-gray-900 dark:accent-gray-100 cursor-pointer"
                />
              </div>
              <div class="w-9 h-9 sm:w-10 sm:h-10 shrink-0 bg-gray-100 dark:bg-gray-800 border border-gray-200 dark:border-gray-700 flex items-center justify-center text-gray-600 dark:text-gray-300 self-start sm:self-center">
                <component :is="formatScheduleBadge(wf).icon" class="w-4 h-4" stroke-width="1.6" />
              </div>

              <div class="flex-1 min-w-0 space-y-1.5">
                <div class="flex flex-wrap items-center gap-1.5 sm:gap-2">
                  <span class="text-sm font-medium text-gray-900 dark:text-gray-100 truncate max-w-full">{{ wf.name }}</span>

                  <!-- Target Bot or Monitor Keywords Badge -->
                  <span
                    v-if="formatTargetBotBadge(wf)"
                    class="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] font-mono bg-gray-100 dark:bg-gray-800 text-gray-700 dark:text-gray-300 border border-gray-200 dark:border-gray-700 max-w-[200px] truncate"
                    :title="formatTargetBotTooltip(wf)"
                  >
                    <Radio v-if="wf.trigger_mode === 'monitor'" class="w-2.5 h-2.5 shrink-0" />
                    <AtSign v-else class="w-2.5 h-2.5 shrink-0" />
                    <span class="truncate">{{ formatTargetBotBadge(wf).replace(/^@/, '') }}</span>
                  </span>

                  <!-- Trigger / Monitor Status Badge -->
                  <span
                    class="inline-flex items-center gap-1 px-1.5 sm:px-2 py-0.5 text-[11px] font-mono border"
                    :class="
                      wf.trigger_mode === 'monitor' && wf.enabled !== false
                        ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-900/30 dark:text-emerald-400 dark:border-emerald-800/50'
                        : 'bg-gray-50 text-gray-600 border-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:border-gray-700'
                    "
                  >
                    {{ formatScheduleBadge(wf).text }}
                    <span v-if="formatWeekdaysBadge(wf.schedule_days)" class="opacity-75">· {{ formatWeekdaysBadge(wf.schedule_days) }}</span>
                  </span>

                  <!-- Next Run Preview Badge -->
                  <span
                    v-if="wf.next_run_at && wf.enabled !== false"
                    class="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] font-mono bg-gray-50 dark:bg-gray-950 text-gray-500 dark:text-gray-400 border border-gray-200 dark:border-gray-800"
                    :title="locale === 'zh' ? '下次预计执行时间' : 'Next scheduled run'"
                  >
                    <CalendarClock class="w-3 h-3" />
                    <span>{{ wf.next_run_at }}</span>
                  </span>

                  <!-- Accounts Badge -->
                  <span class="inline-flex items-center gap-1 px-1.5 sm:px-2 py-0.5 text-[11px] font-mono bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300 border border-gray-200 dark:border-gray-700">
                    <Users class="w-3 h-3" />
                    {{ formatAccountBadge(wf) }}
                  </span>

                  <!-- Last Run Status -->
                  <span
                    class="px-1.5 sm:px-2 py-0.5 text-[11px] border"
                    :class="{
                      'bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-900/30 dark:text-blue-300 dark:border-blue-800/50': formatLastRun(wf).tone === 'running',
                      'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-900/30 dark:text-emerald-400 dark:border-emerald-800/50': formatLastRun(wf).tone === 'success',
                      'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-900/30 dark:text-rose-400 dark:border-rose-800/50': formatLastRun(wf).tone === 'failed',
                      'bg-gray-50 text-gray-500 border-gray-200 dark:bg-gray-800 dark:text-gray-400 dark:border-gray-700': formatLastRun(wf).tone === 'idle',
                    }"
                  >
                    {{ formatLastRun(wf).text }}
                  </span>
                </div>

                <!-- Step Flow Preview -->
                <div class="flex flex-wrap items-center gap-1 pt-0.5">
                  <template v-for="(s, idx) in wf.steps.filter(st => st.enabled !== false)" :key="s.id">
                    <span class="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] bg-gray-50 dark:bg-gray-950 text-gray-600 dark:text-gray-400 border border-gray-200 dark:border-gray-800">
                      <component :is="stepIcons[s.type] || Send" class="w-3 h-3" />
                      <span>{{ t(`workflows.step.${s.type}`) }}</span>
                      <span v-if="s.delay_after" class="text-[10px] font-mono text-gray-400">+{{ s.delay_after }}s</span>
                    </span>
                    <ChevronRight
                      v-if="idx < wf.steps.filter(st => st.enabled !== false).length - 1"
                      class="w-3 h-3 text-gray-400"
                    />
                  </template>
                </div>
              </div>
            </div>

            <!-- Actions -->
            <div @click.stop class="flex flex-wrap items-center justify-between sm:justify-end gap-1.5 pt-2.5 lg:pt-0 border-t lg:border-t-0 border-dashed border-gray-200 dark:border-gray-800 shrink-0">
              <div class="flex items-center gap-1.5">
                <button
                  v-if="formatScheduleBadge(wf).canToggleEnabled"
                  type="button"
                  @click="handleToggleEnabled(wf)"
                  class="p-1.5 border transition-colors"
                  :class="
                    wf.enabled !== false
                      ? 'text-emerald-600 dark:text-emerald-400 border-emerald-200 dark:border-emerald-800/50 hover:bg-emerald-50 dark:hover:bg-emerald-950/30'
                      : 'text-gray-400 border-gray-200 dark:border-gray-800 hover:text-gray-700'
                  "
                  :title="wf.enabled !== false ? t('workflows.disableStep') : t('workflows.enableStep')"
                >
                  <Power class="w-3.5 h-3.5" />
                </button>

                <div v-if="wf.trigger_mode !== 'monitor'" class="relative">
                  <button
                    type="button"
                    @click="handleRunClick(wf)"
                    class="flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors"
                  >
                    <Play class="w-3.5 h-3.5" />
                    <span>{{ wf.is_running ? t('workflows.running') : t('workflows.run') }}</span>
                  </button>

                  <div
                    v-if="runMenuWorkflowId === wf.id"
                    class="absolute top-full left-0 sm:right-0 sm:left-auto mt-1 z-50 min-w-[180px] bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-700 shadow-lg py-1"
                  >
                    <button
                      type="button"
                      @click="doRunWorkflow(wf)"
                      class="w-full text-left px-3 py-2 text-xs font-medium text-gray-900 dark:text-gray-100 hover:bg-gray-100 dark:hover:bg-gray-800 border-b border-gray-100 dark:border-gray-800"
                    >
                      {{ t('workflows.runAll') }} ({{ getLinkedAccounts(wf).length }})
                    </button>
                    <div class="px-3 py-1 text-[10px] text-gray-400 uppercase tracking-wide">
                      {{ t('workflows.runSingle') }}
                    </div>
                    <div class="max-h-48 overflow-y-auto">
                      <button
                        v-for="acc in getLinkedAccounts(wf)"
                        :key="acc"
                        type="button"
                        @click="doRunWorkflow(wf, [acc])"
                        class="w-full text-left px-3 py-1.5 text-xs font-mono text-gray-700 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 truncate"
                      >
                        {{ acc }}
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              <div class="flex items-center gap-1">
                <button
                  type="button"
                  @click="openWorkflowLogs(wf, wf.is_running)"
                  class="flex items-center gap-1 px-2 py-1.5 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
                >
                  <FileText class="w-3.5 h-3.5" />
                  <span>{{ t('workflows.logs') }}</span>
                </button>

                <button
                  type="button"
                  @click="handleDuplicateWorkflow(wf)"
                  class="flex items-center gap-1 px-2 py-1.5 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
                  :title="t('workflows.duplicate')"
                >
                  <Copy class="w-3.5 h-3.5" />
                </button>

                <button
                  type="button"
                  @click="handleExportSingle(wf)"
                  class="flex items-center gap-1 px-2 py-1.5 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
                  :title="locale === 'zh' ? '脱敏导出分享 JSON' : 'Export sanitized JSON'"
                >
                  <Download class="w-3.5 h-3.5" />
                </button>

                <button
                  type="button"
                  @click="openEditWorkflow(wf)"
                  class="flex items-center gap-1 px-2 py-1.5 text-xs text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
                >
                  <Edit2 class="w-3.5 h-3.5" />
                  <span>{{ t('workflows.edit') }}</span>
                </button>

                <button
                  type="button"
                  @click="handleDeleteWorkflow(wf)"
                  class="flex items-center gap-1 px-2 py-1.5 text-xs text-gray-500 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-500/10 transition-colors"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Legacy Tasks Compatibility Footer (only shown if pre-existing old tasks exist) -->
        <div v-if="visibleLegacyTasks.length > 0" class="space-y-2 pt-3 border-t border-dashed border-gray-200 dark:border-gray-800">
          <div class="text-xs font-medium text-gray-500">
            {{ locale === 'zh' ? '旧版兼容任务（新建任务均已升级为可视化画布编排）' : 'Legacy tasks (new tasks use visual canvas)' }}
          </div>
          <div
            v-for="task in visibleLegacyTasks"
            :key="task.name"
            class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3.5 bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60"
          >
            <div class="flex items-center gap-3 min-w-0">
              <div class="w-9 h-9 bg-gray-100 dark:bg-gray-800 border border-gray-200 dark:border-gray-700 flex items-center justify-center shrink-0">
                <Radio v-if="task.execution_mode === 'listen'" class="w-4 h-4 text-gray-600 dark:text-gray-300" />
                <Shuffle v-else-if="task.execution_mode === 'range'" class="w-4 h-4 text-gray-600 dark:text-gray-300" />
                <Clock v-else class="w-4 h-4 text-gray-500" />
              </div>
              <div class="min-w-0">
                <div class="text-sm font-medium text-gray-900 dark:text-gray-200 truncate">{{ task.name }}</div>
                <div class="text-[11px] font-mono text-gray-500">
                  {{ task.execution_mode === 'listen' ? t('tasks.listenMode') : task.execution_mode === 'range' ? `${task.range_start}-${task.range_end}` : task.sign_at }}
                </div>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-1.5 shrink-0">
              <button
                type="button"
                :disabled="migratingLegacyName === task.name"
                @click="handleMigrateLegacy(task)"
                class="flex items-center gap-1 px-2 py-1 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white disabled:opacity-50"
              >
                <ArrowRightLeft class="w-3 h-3" />
                <span>{{ migratingLegacyName === task.name ? (locale === 'zh' ? '转换中...' : 'Migrating...') : (locale === 'zh' ? '转为画布任务' : 'Migrate to Canvas') }}</span>
              </button>
              <button
                type="button"
                :disabled="task.execution_mode === 'listen'"
                @click="runLegacyTask(task)"
                class="flex items-center gap-1 px-2 py-1 text-xs text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-40"
              >
                <Play class="w-3.5 h-3.5" /> {{ t('tasks.execute') }}
              </button>
              <button
                type="button"
                @click="logsLegacyRunAccount = ''; logsLegacyTask = { name: task.name, raw: task }; showLegacyLogsModal = true"
                class="flex items-center gap-1 px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800"
              >
                <FileText class="w-3.5 h-3.5" /> {{ t('tasks.logs') }}
              </button>
              <button
                type="button"
                @click="editingLegacyTask = task; showLegacyEditModal = true"
                class="flex items-center gap-1 px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800"
              >
                <Edit2 class="w-3.5 h-3.5" /> {{ t('tasks.edit') }}
              </button>
              <button
                type="button"
                @click="deleteLegacyTaskItem(task)"
                class="flex items-center gap-1 px-2 py-1 text-xs text-gray-500 hover:text-rose-500 hover:bg-rose-50 dark:hover:bg-rose-500/10"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- FAB (hidden on empty state to avoid redundant create CTAs) -->
      <div
        v-if="!pageLoading && (visibleWorkflows.length > 0 || visibleLegacyTasks.length > 0)"
        class="fixed bottom-5 right-5 lg:bottom-8 lg:right-8 z-40"
      >
        <button
          type="button"
          @click="openCreateBlank(activeCategory)"
          class="w-11 h-11 flex items-center justify-center bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 border border-gray-800 dark:border-gray-200 shadow-md hover:shadow-lg hover:-translate-y-0.5 active:scale-95 transition-all duration-200"
          :title="createBtnLabel"
          :aria-label="createBtnLabel"
        >
          <Plus class="w-5 h-5" />
        </button>
      </div>
    </template>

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
        <p class="text-xs text-gray-500 leading-relaxed">
          {{ locale === 'zh' ? '已自动去除你的账号名与执行历史，仅保留触发规则和步骤编排，可放心分享给他人导入使用。' : 'Account bindings and run history have been stripped for safe sharing.' }}
        </p>
        <textarea
          :value="exportJsonText"
          readonly
          rows="10"
          class="w-full p-2.5 text-[11px] font-mono border border-gray-200 dark:border-gray-800 bg-gray-50 dark:bg-gray-950 text-gray-800 dark:text-gray-200 outline-none"
        ></textarea>
        <div class="flex items-center justify-end gap-2">
          <button
            type="button"
            @click="downloadExportJson"
            class="inline-flex items-center gap-1 px-3 py-1.5 text-xs border border-gray-200 dark:border-gray-800 text-gray-700 dark:text-gray-300 hover:border-gray-400"
          >
            <Download class="w-3.5 h-3.5" /> {{ locale === 'zh' ? '下载 JSON' : 'Download' }}
          </button>
          <button
            type="button"
            @click="copyExportJson"
            class="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950"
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
      :title="locale === 'zh' ? '导入单条任务配置' : 'Import Single Workflow'"
      maxWidthClass="max-w-lg"
    >
      <div class="space-y-3">
        <div class="flex items-center justify-between gap-2">
          <p class="text-xs text-gray-500">
            {{ locale === 'zh' ? '粘贴他人分享的任务 JSON，或直接选择 .json 文件。' : 'Paste shared workflow JSON or pick a .json file.' }}
          </p>
          <label class="inline-flex items-center gap-1 px-2.5 py-1 text-xs border border-gray-200 dark:border-gray-800 text-gray-700 dark:text-gray-300 hover:border-gray-400 cursor-pointer shrink-0">
            <Upload class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '选文件' : 'File' }}</span>
            <input type="file" accept=".json,application/json" class="hidden" @change="handleImportFile" />
          </label>
        </div>
        <textarea
          v-model="importJsonText"
          rows="10"
          :placeholder="locale === 'zh' ? '在此粘贴导出的 JSON 内容...' : 'Paste exported workflow JSON here...'"
          class="w-full p-2.5 text-[11px] font-mono border border-gray-200 dark:border-gray-800 bg-gray-50 dark:bg-gray-950 text-gray-900 dark:text-gray-100 outline-none focus:border-gray-400"
        ></textarea>
        <div class="flex items-center justify-end gap-2">
          <button
            type="button"
            @click="showImportModal = false"
            class="px-3 py-1.5 text-xs border border-gray-200 dark:border-gray-800 text-gray-600 dark:text-gray-400"
          >
            {{ locale === 'zh' ? '取消' : 'Cancel' }}
          </button>
          <button
            type="button"
            :disabled="importingSingle"
            @click="submitImportSingle"
            class="px-3.5 py-1.5 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 disabled:opacity-50"
          >
            {{ importingSingle ? (locale === 'zh' ? '导入中...' : 'Importing...') : (locale === 'zh' ? '确认导入' : 'Import') }}
          </button>
        </div>
      </div>
    </Modal>

    <!-- AI Natural-Language Workflow Generator Modal -->
    <Modal
      :isOpen="showAiModal"
      @close="showAiModal = false"
      :title="locale === 'zh' ? 'AI 白话一键生成任务' : 'AI Task Generator'"
      maxWidthClass="max-w-xl"
    >
      <div class="space-y-3.5">
        <p class="text-xs text-gray-500 leading-relaxed">
          {{ locale === 'zh' ? '像聊天一样说出你的想法（支持多 Bot 定时签到、关键词监控转发、多群串联、过验证、结果提取），系统将自动搭好可视化画布供你微调或直接保存。' : 'Describe your automation goal in plain words to generate a ready-to-edit visual workflow.' }}
        </p>

        <!-- One-click Example Chips -->
        <div class="space-y-1.5">
          <div class="text-[11px] text-gray-400">{{ locale === 'zh' ? '试试这些常用说法（点一下填入）' : 'Examples (click to try)' }}</div>
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="ex in aiExamplePrompts"
              :key="ex.labelEn"
              type="button"
              @click="aiPrompt = locale === 'zh' ? ex.textZh : ex.textEn"
              class="px-2 py-1 text-[11px] border border-gray-200 dark:border-gray-800 bg-gray-50 dark:bg-gray-950 text-gray-700 dark:text-gray-300 hover:border-gray-500 transition-colors"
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
          class="w-full p-2.5 text-xs border border-gray-200 dark:border-gray-800 bg-gray-50/60 dark:bg-gray-950 text-gray-900 dark:text-gray-100 outline-none focus:border-gray-500 leading-relaxed"
        ></textarea>

        <div class="flex items-center justify-between gap-2">
          <span class="text-[10px] text-gray-400">
            {{ locale === 'zh' ? 'Ctrl + Enter 快速生成 · 已配置 AI API Key 时调用大模型，未配置时自动本地智能解析' : 'Ctrl+Enter to generate' }}
          </span>
          <button
            type="button"
            @click="runAiGenerate"
            :disabled="aiGenerating || !aiPrompt.trim()"
            class="inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white disabled:opacity-40 shrink-0"
          >
            <Loader2 v-if="aiGenerating" class="w-3.5 h-3.5 animate-spin" />
            <Sparkles v-else class="w-3.5 h-3.5" />
            <span>{{ aiGenerating ? (locale === 'zh' ? '正在生成...' : 'Generating...') : (locale === 'zh' ? '一键生成流程' : 'Generate Flow') }}</span>
          </button>
        </div>

        <!-- Generated Preview Card -->
        <div
          v-if="aiResult?.draft"
          class="p-3 bg-gray-50/90 dark:bg-gray-950 border border-gray-200 dark:border-gray-800 space-y-2.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2 min-w-0">
              <span class="text-xs font-semibold text-gray-900 dark:text-gray-100 truncate">{{ aiResult.draft.name }}</span>
              <span class="px-1.5 py-0.5 text-[10px] font-mono border border-gray-300 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-600 dark:text-gray-300">
                {{ aiResult.mode === 'ai' ? (locale === 'zh' ? 'AI 大模型生成' : 'AI Generated') : (locale === 'zh' ? '本地智能解析' : 'Local Parser') }}
              </span>
            </div>
            <span class="text-[11px] font-mono text-gray-500">
              {{ formatScheduleBadge(aiResult.draft).text }}
            </span>
          </div>

          <p class="text-[11px] text-gray-600 dark:text-gray-400">{{ aiResult.summary }}</p>

          <div v-if="formatTargetBotBadge(aiResult.draft)" class="text-[11px] font-mono text-gray-700 dark:text-gray-300">
            {{ aiResult.draft.trigger_mode === 'monitor' ? (locale === 'zh' ? '监控关键词：' : 'Keywords: ') : (locale === 'zh' ? '目标会话：' : 'Targets: ') }}
            <span>{{ formatTargetBotTooltip(aiResult.draft) || formatTargetBotBadge(aiResult.draft) }}</span>
          </div>

          <!-- Step Flow Preview -->
          <div class="flex flex-wrap items-center gap-1 pt-0.5">
            <template v-for="(s, idx) in aiResult.draft.steps" :key="s.id || idx">
              <span class="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-300 border border-gray-200 dark:border-gray-800">
                <component :is="stepIcons[s.type] || Send" class="w-3 h-3" />
                <span>{{ t(`workflows.step.${s.type}`) }}</span>
              </span>
              <ChevronRight v-if="idx < aiResult.draft.steps.length - 1" class="w-3 h-3 text-gray-400" />
            </template>
          </div>

          <div
            v-if="aiResult.warnings?.length"
            class="text-[11px] text-amber-700 dark:text-amber-400 bg-amber-50/70 dark:bg-amber-950/30 border border-amber-200/70 dark:border-amber-800/50 px-2.5 py-1.5 leading-relaxed"
          >
            {{ aiResult.warnings.join(' ') }}
          </div>

          <div class="flex flex-wrap items-center justify-end gap-2 pt-1 border-t border-gray-200/80 dark:border-gray-800">
            <button
              type="button"
              :disabled="aiSavingDirect"
              @click="saveAiDraftDirectly"
              class="px-3 py-1.5 text-xs border border-gray-300 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-800 dark:text-gray-200 hover:border-gray-500 disabled:opacity-50"
            >
              {{ aiSavingDirect ? (locale === 'zh' ? '保存中...' : 'Saving...') : (locale === 'zh' ? '直接保存任务' : 'Save Directly') }}
            </button>
            <button
              type="button"
              @click="openAiDraftInCanvas"
              class="inline-flex items-center gap-1 px-3.5 py-1.5 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white"
            >
              <Edit2 class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '进入画布微调（推荐）' : 'Edit in Canvas' }}</span>
            </button>
          </div>
        </div>
      </div>
    </Modal>
  </div>
</template>
