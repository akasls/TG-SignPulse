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
} from 'lucide-vue-next'
import {
  listWorkflows,
  updateWorkflow,
  deleteWorkflow,
  duplicateWorkflow,
  startWorkflowRun,
  listSignTasks,
  deleteSignTask,
  startSignTaskRun,
  listAccounts,
  type WorkflowCategory,
  type WorkflowItem,
  type WorkflowStepType,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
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

const stepIcons: Record<WorkflowStepType, any> = {
  start_bot: Bot,
  auto_join_required: Sparkles,
  join_chat: UserPlus,
  verify_group: ShieldCheck,
  click_button: MousePointerClick,
  send_message: Send,
  check_result: CheckCircle2,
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
  if (activeCategory.value === 'scheduled') return scheduledWorkflows.value
  if (activeCategory.value === 'monitor') return monitorWorkflows.value
  return manualWorkflows.value
})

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

const formatTargetBotBadge = (wf: WorkflowItem): string => {
  if (wf.trigger_mode === 'monitor') {
    const kws = (wf.monitor_config?.keywords || '').trim()
    if (!kws) return ''
    const parts = kws.split(/[\n,，]+/).map((s) => s.trim()).filter(Boolean)
    return parts.length > 1 ? `${parts[0]} +${parts.length - 1}` : parts[0] || ''
  }
  const raw = (wf.target_bot || '').trim()
  if (!raw) return ''
  return raw.replace(/^https?:\/\/(t\.me|telegram\.me)\//i, '@').replace(/^@@+/, '@').split('?')[0]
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

const handleSaved = async (wf: WorkflowItem, runAfter: boolean) => {
  showCanvasEditor.value = false
  activeCategory.value = resolveWorkflowCategory(wf)
  await loadAll()
  if (runAfter && wf.trigger_mode !== 'monitor') {
    await doRunWorkflow(wf)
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

        <button
          type="button"
          @click="openCreateBlank(activeCategory)"
          class="mb-1.5 inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors"
        >
          <Plus class="w-3.5 h-3.5" />
          <span>{{ createBtnLabel }}</span>
        </button>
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
        <button
          type="button"
          @click="openCreateBlank(activeCategory)"
          class="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white transition-colors"
        >
          <Plus class="w-4 h-4" />
          <span>{{ createBtnLabel }}</span>
        </button>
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
              <div class="w-9 h-9 sm:w-10 sm:h-10 shrink-0 bg-gray-100 dark:bg-gray-800 border border-gray-200 dark:border-gray-700 flex items-center justify-center text-gray-600 dark:text-gray-300 self-start sm:self-center">
                <component :is="formatScheduleBadge(wf).icon" class="w-4 h-4" stroke-width="1.6" />
              </div>

              <div class="flex-1 min-w-0 space-y-1.5">
                <div class="flex flex-wrap items-center gap-1.5 sm:gap-2">
                  <span class="text-sm font-medium text-gray-900 dark:text-gray-100 truncate max-w-full">{{ wf.name }}</span>

                  <!-- Target Bot or Monitor Keywords Badge -->
                  <span
                    v-if="formatTargetBotBadge(wf)"
                    class="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] font-mono bg-gray-100 dark:bg-gray-800 text-gray-700 dark:text-gray-300 border border-gray-200 dark:border-gray-700 max-w-[180px] truncate"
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

      <!-- FAB -->
      <div class="fixed bottom-5 right-5 lg:bottom-8 lg:right-8 z-40">
        <button
          type="button"
          @click="openCreateBlank(activeCategory)"
          class="w-11 h-11 flex items-center justify-center bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 border border-gray-800 dark:border-gray-200 shadow-md hover:shadow-lg hover:-translate-y-0.5 active:scale-95 transition-all duration-200"
          :title="createBtnLabel"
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
  </div>
</template>
