<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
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
  nlEditWorkflow,
  listSignTasks,
  deleteSignTask,
  startSignTaskRun,
  listAccounts,
  type AIGenerateWorkflowResult,
  type WorkflowCategory,
  type WorkflowItem,
  type WorkflowStep,
  type WorkflowStepType,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import { useAutomationHandoffStore } from '../stores/automationHandoff'
import Modal from '../components/Modal.vue'
import WorkflowCanvasEditor from '../components/workflows/WorkflowCanvasEditor.vue'
import WorkflowLogsModal from '../components/workflows/WorkflowLogsModal.vue'
import EditTaskModal from '../components/tasks/EditTaskModal.vue'
import TaskLogsModal from '../components/tasks/TaskLogsModal.vue'

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()
const handoffStore = useAutomationHandoffStore()

// Category filter: 'all' | 'scheduled' | 'monitor' | 'workflow'
const activeCategory = ref<'all' | WorkflowCategory>('all')
const statusFilter = ref<'all' | 'enabled' | 'paused' | 'failed'>('all')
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

// Full-workspace Canvas Editor
const showCanvasEditor = ref(false)
const editingWorkflow = ref<WorkflowItem | null>(null)
const creatingCategory = ref<WorkflowCategory>('scheduled')

// Modals
const showWfLogsModal = ref(false)
const logsWorkflow = ref<WorkflowItem | null>(null)
const logsLiveMode = ref(false)
const runMenuOpen = ref(false)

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
const importingSingle = ref(false)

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

const resolveWorkflowCategory = (wf: WorkflowItem): WorkflowCategory => {
  if (wf.category === 'scheduled' || wf.category === 'monitor' || wf.category === 'workflow') {
    return wf.category
  }
  if (wf.trigger_mode === 'monitor') return 'monitor'
  if (wf.trigger_mode === 'daily' || wf.trigger_mode === 'range') return 'scheduled'
  return 'workflow'
}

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

const visibleWorkflows = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return workflows.value.filter((wf) => {
    if (activeCategory.value !== 'all' && resolveWorkflowCategory(wf) !== activeCategory.value) {
      return false
    }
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
  if (wf.trigger_mode === 'daily') {
    const tm = wf.schedule_time || '08:00'
    return {
      text: `${t('workflows.trigger.badgeDaily')} ${tm}`,
      short: tm,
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
    for (const id of selectedWfIds.value) {
      await updateWorkflow(token, id, { enabled }).catch(() => null)
    }
    toast.success(
      locale.value === 'zh'
        ? `已批量${enabled ? '启用' : '暂停'} ${selectedWfIds.value.length} 条任务`
        : `${enabled ? 'Enabled' : 'Paused'} ${selectedWfIds.value.length} tasks`
    )
    selectedWfIds.value = []
    batchSelectMode.value = false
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
    for (const id of selectedWfIds.value) {
      await deleteWorkflow(token, id).catch(() => null)
    }
    toast.success(locale.value === 'zh' ? `已删除 ${selectedWfIds.value.length} 条任务` : `Deleted ${selectedWfIds.value.length} tasks`)
    selectedWfIds.value = []
    batchSelectMode.value = false
    await loadAll()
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

onMounted(async () => {
  await loadAll()
  consumeIncomingDraft()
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
  logsWorkflow.value = wf
  logsLiveMode.value = live
  showWfLogsModal.value = true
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
      category: item.category || (activeCategory.value === 'all' ? 'scheduled' : activeCategory.value),
      target_bot: String(item.target_bot || ''),
      target_bots: Array.isArray(item.target_bots) ? item.target_bots : undefined,
      target_interval: item.target_interval ? String(item.target_interval) : undefined,
      continue_on_target_error: item.continue_on_target_error !== undefined ? Boolean(item.continue_on_target_error) : undefined,
      auto_start_target: Boolean(item.auto_start_target),
      account_names: Array.isArray(item.account_names) && item.account_names.length ? item.account_names : ['*'],
      account_interval: String(item.account_interval || '2-5'),
      trigger_mode: item.trigger_mode || 'daily',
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
    selectedWorkflowId.value = created.id
    toast.success(locale.value === 'zh' ? `已导入「${created.name}」` : `Imported "${created.name}"`)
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
    const created = await migrateLegacySignTask(token, task.name)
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
        <!-- Top Search & Create Actions -->
        <div class="p-3 space-y-2.5 border-b border-[var(--tg-border)] shrink-0">
          <div class="flex items-center gap-1.5">
            <div class="relative flex-1 min-w-0">
              <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                v-model="searchQuery"
                :placeholder="locale === 'zh' ? '搜索任务、@机器人、关键词...' : 'Search tasks, @bot, keyword...'"
                class="w-full h-9 pl-8 pr-3 rounded-full text-xs bg-[var(--tg-subtle)] border border-transparent focus:border-[#0088cc] dark:focus:border-[#5eb5f7] text-[var(--tg-text)] outline-none transition-colors"
              />
            </div>
            <button
              type="button"
              @click="openAiGenerator"
              class="h-9 px-2.5 rounded-full inline-flex items-center gap-1 text-xs font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors shrink-0"
              :title="locale === 'zh' ? '用自然语言一句话创建任务' : 'Create from plain text'"
            >
              <Sparkles class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
              <span class="hidden sm:inline">{{ locale === 'zh' ? '白话新建' : 'Prompt' }}</span>
            </button>
            <button
              type="button"
              @click="openCreateBlank()"
              class="w-9 h-9 rounded-full inline-flex items-center justify-center tg-accent-btn shrink-0"
              :title="locale === 'zh' ? '空白画布新建' : 'New blank workflow'"
              :aria-label="locale === 'zh' ? '空白画布新建' : 'New blank workflow'"
            >
              <Plus class="w-4 h-4" />
            </button>
          </div>

          <!-- Category Pills (All / Scheduled / Monitor / Workflow) -->
          <div class="flex items-center justify-between gap-1">
            <div class="flex flex-wrap items-center gap-0.5 min-w-0">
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
                class="px-2 py-1 rounded-full text-[11px] font-medium whitespace-nowrap transition-colors"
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

            <div class="flex items-center gap-0.5 shrink-0">
              <button
                type="button"
                @click="showImportModal = true"
                class="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="locale === 'zh' ? '导入 JSON' : 'Import JSON'"
              >
                <Upload class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                @click="batchSelectMode = !batchSelectMode; if (!batchSelectMode) selectedWfIds = []"
                class="w-7 h-7 rounded-lg flex items-center justify-center transition-colors"
                :class="
                  batchSelectMode
                    ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0088cc] dark:text-[#7dd3fc]'
                    : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
                "
                :title="locale === 'zh' ? '批量管理' : 'Batch Select'"
              >
                <CheckSquare class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <!-- Secondary Status Filter Row (compact) -->
          <div class="flex items-center gap-1 text-[11px]">
            <button
              v-for="sf in [
                { id: 'all', zh: '所有状态', en: 'Any' },
                { id: 'enabled', zh: '已启用', en: 'Active' },
                { id: 'paused', zh: '已暂停', en: 'Paused' },
                { id: 'failed', zh: '最近失败', en: 'Failed' },
              ]"
              :key="sf.id"
              type="button"
              @click="statusFilter = sf.id as any"
              class="px-2 py-0.5 rounded-md transition-colors"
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
              <button type="button" :disabled="!selectedWfIds.length || batchBusy" @click="handleBatchEnable(true)" class="px-2 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] disabled:opacity-40">{{ locale === 'zh' ? '启用' : 'On' }}</button>
              <button type="button" :disabled="!selectedWfIds.length || batchBusy" @click="handleBatchEnable(false)" class="px-2 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] disabled:opacity-40">{{ locale === 'zh' ? '暂停' : 'Off' }}</button>
              <button type="button" :disabled="!selectedWfIds.length || batchBusy" @click="handleBatchRun" class="px-2 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] disabled:opacity-40">{{ locale === 'zh' ? '运行' : 'Run' }}</button>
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
              {{ locale === 'zh' ? '点上方「白话新建」一句话生成，或去网页聊天录制签到步骤。' : 'Describe a task in plain words or record steps in WebChat.' }}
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
                  <span class="text-[13px] font-medium text-[var(--tg-text)] truncate">{{ wf.name }}</span>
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
                  <button type="button" @click="runLegacyTask(lt)" class="p-1 text-[var(--tg-muted)] hover:text-[var(--tg-text)]"><Play class="w-3.5 h-3.5" /></button>
                  <button type="button" @click="deleteLegacyTaskItem(lt)" class="p-1 text-[var(--tg-muted)] hover:text-rose-500"><Trash2 class="w-3.5 h-3.5" /></button>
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
          <div class="max-w-md w-full space-y-5">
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
            <div class="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-left">
              <button
                type="button"
                @click="openAiGenerator"
                class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors space-y-1.5"
              >
                <Sparkles class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
                <div class="text-xs font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '白话一句话创建' : 'Plain-text Create' }}</div>
                <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '直接描述需求自动搭好节点' : 'Generate flow from description' }}</div>
              </button>
              <button
                type="button"
                @click="router.push('/chat')"
                class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors space-y-1.5"
              >
                <MessageSquare class="w-4 h-4 text-emerald-500" />
                <div class="text-xs font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '聊天录制步骤' : 'WebChat Recorder' }}</div>
                <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '手动点一次签到自动变任务' : 'Perform once to build workflow' }}</div>
              </button>
              <button
                type="button"
                @click="openCreateBlank('scheduled')"
                class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors space-y-1.5"
              >
                <SlidersHorizontal class="w-4 h-4 text-slate-500" />
                <div class="text-xs font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? '空白画布编排' : 'Visual Canvas' }}</div>
                <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '自由连线定制精细流程' : 'Wire nodes visually' }}</div>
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
                class="md:hidden w-8 h-8 -ml-1 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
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
                <div class="text-[11px] font-mono text-[var(--tg-muted)] truncate mt-0.5">
                  {{ formatScheduleBadge(selectedWorkflow).text }}
                  <span v-if="formatWeekdaysBadge(selectedWorkflow.schedule_days)"> · {{ formatWeekdaysBadge(selectedWorkflow.schedule_days) }}</span>
                  <span v-if="selectedWorkflow.next_run_at && selectedWorkflow.enabled !== false"> · {{ locale === 'zh' ? '下次' : 'Next' }} {{ selectedWorkflow.next_run_at }}</span>
                </div>
              </div>
            </div>

            <!-- Action Bar -->
            <div class="flex flex-wrap items-center gap-1.5 shrink-0">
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
                type="button"
                @click="openEditWorkflow(selectedWorkflow)"
                class="h-8 px-3 rounded-xl text-xs font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] inline-flex items-center gap-1.5 transition-colors"
              >
                <Edit2 class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '画布编排' : 'Canvas' }}</span>
              </button>

              <button
                type="button"
                @click="openWorkflowLogs(selectedWorkflow, selectedWorkflow.is_running)"
                class="h-8 px-2.5 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] inline-flex items-center gap-1 transition-colors"
                :title="t('workflows.logs')"
              >
                <FileText class="w-3.5 h-3.5" />
                <span class="hidden lg:inline">{{ t('workflows.logs') }}</span>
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

          <!-- Middle Scrollable Canvas Overview & Targets & Conversational Feedback -->
          <div class="flex-1 overflow-y-auto custom-scrollbar p-3.5 sm:p-4 space-y-3">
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
                <div class="text-xs font-semibold font-mono text-[var(--tg-text)] mt-0.5 flex items-center gap-1 truncate">
                  <CalendarClock class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                  <span class="truncate">{{ selectedWorkflow.next_run_at || (selectedWorkflow.trigger_mode === 'monitor' ? (locale === 'zh' ? '实时触发' : 'Real-time') : '-') }}</span>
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
                  {{ locale === 'zh' ? '点击任意目标可直接在网页聊天打开调试' : 'Click any target to open in WebChat' }}
                </span>
              </div>
              <div class="flex flex-wrap gap-1.5">
                <button
                  v-for="tgt in collectWorkflowTargets(selectedWorkflow)"
                  :key="tgt"
                  type="button"
                  @click="openTargetInWebChat(tgt, selectedWorkflow)"
                  class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors"
                  :title="locale === 'zh' ? `在网页聊天中打开 ${tgt}` : `Open ${tgt} in WebChat`"
                >
                  <AtSign class="w-3 h-3 text-[#0088cc] dark:text-[#5eb5f7]" />
                  <span>{{ tgt.replace(/^@/, '') }}</span>
                  <ExternalLink class="w-3 h-3 text-[var(--tg-muted)]" />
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
                <button
                  type="button"
                  @click="openEditWorkflow(selectedWorkflow)"
                  class="text-[11px] font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
                >
                  {{ locale === 'zh' ? '打开完整连线画布 →' : 'Open Full Canvas →' }}
                </button>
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
      :title="locale === 'zh' ? '导入单条任务配置' : 'Import Single Workflow'"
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
          rows="10"
          :placeholder="locale === 'zh' ? '在此粘贴导出的 JSON 内容...' : 'Paste exported workflow JSON here...'"
          class="w-full p-3 rounded-xl text-[11px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
        ></textarea>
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
            :disabled="importingSingle"
            @click="submitImportSingle"
            class="px-3.5 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
          >
            {{ importingSingle ? (locale === 'zh' ? '导入中...' : 'Importing...') : (locale === 'zh' ? '确认导入' : 'Import') }}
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
  </div>
</template>
