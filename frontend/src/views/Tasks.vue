<script setup lang="ts">
import { ref, computed, onMounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Workflow,
  Play,
  Plus,
  Search,
  Trash2,
  ScrollText,
  Sparkles,
  Power,
  Loader2,
  Copy,
} from 'lucide-vue-next'
import {
  listWorkflows,
  updateWorkflow,
  deleteWorkflow,
  duplicateWorkflow,
  startWorkflowRun,
  type WorkflowCategory,
  type WorkflowItem,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import { cleanTargetDisplay, collectWorkflowTargets } from '../composables/useWorkflowMeta'
import { useAutomationHandoffStore } from '../stores/automationHandoff'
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

const route = useRoute()
const router = useRouter()
const { locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()
const handoffStore = useAutomationHandoffStore()

const workflows = ref<WorkflowItem[]>([])
const pageLoading = ref(true)
const searchQuery = ref('')

// Master-Detail: Left Task List + Right Direct Canvas Editor
const selectedId = ref<string | null>(null)
const isCreatingNew = ref(false)
const draftOverride = ref<WorkflowItem | null>(null)
const creatingCategory = ref<WorkflowCategory>('scheduled')
const newSessionSeq = ref(0)
const openAiOnNextMount = ref(false)
const mobileEditorOpen = ref(false)

// Live Debug / Logs Modal
const showLogsModal = ref(false)
const logsWorkflow = ref<WorkflowItem | null>(null)
const logsLiveMode = ref(false)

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
  return selectedId.value || 'empty'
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

const formatListTime = (wf: WorkflowItem): string => {
  if (wf.trigger_mode === 'monitor') return locale.value === 'zh' ? '监控' : 'Mon'
  if (wf.trigger_mode === 'daily') return wf.schedule_time || '08:00'
  if (wf.trigger_mode === 'range') return wf.range_start || '08:00'
  if (wf.trigger_mode === 'interval') return `${wf.interval_minutes || 60}m`
  return locale.value === 'zh' ? '手动' : 'Man'
}

const getStatusMeta = (wf: WorkflowItem) => {
  if (wf.is_running || wf.last_run?.state === 'running') {
    return {
      dot: 'bg-[#0088cc] animate-pulse',
      short: locale.value === 'zh' ? '运行中' : 'Running',
    }
  }
  if (wf.enabled === false && wf.trigger_mode !== 'manual') {
    return {
      dot: 'bg-slate-400',
      short: locale.value === 'zh' ? '暂停' : 'Paused',
    }
  }
  if (wf.last_run) {
    if (wf.last_run.success) {
      return {
        dot: 'bg-emerald-500',
        short: locale.value === 'zh' ? '已签' : 'OK',
      }
    }
    if (wf.last_run.state !== 'cancelled') {
      return {
        dot: 'bg-rose-500',
        short: locale.value === 'zh' ? '失败' : 'Failed',
      }
    }
  }
  return {
    dot: 'bg-amber-500',
    short: wf.trigger_mode === 'monitor' ? (locale.value === 'zh' ? '监听中' : 'Live') : (locale.value === 'zh' ? '待签' : 'Ready'),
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

const selectWorkflow = (wf: WorkflowItem) => {
  draftOverride.value = null
  isCreatingNew.value = false
  openAiOnNextMount.value = false
  selectedId.value = wf.id
  mobileEditorOpen.value = true
}

const startNewCanvasTask = (openAi = false) => {
  draftOverride.value = null
  isCreatingNew.value = true
  selectedId.value = null
  creatingCategory.value = 'scheduled'
  openAiOnNextMount.value = openAi
  newSessionSeq.value += 1
  mobileEditorOpen.value = true
}

const handleCanvasSaved = async (saved: WorkflowItem, runDebugAfter: boolean, testAccounts?: string[]) => {
  draftOverride.value = null
  isCreatingNew.value = false
  openAiOnNextMount.value = false
  selectedId.value = saved.id
  await loadAll(false)

  if (runDebugAfter) {
    if (saved.trigger_mode === 'monitor') {
      toast.success(locale.value === 'zh' ? '监控规则已保存并就绪' : 'Monitor rule saved')
      return
    }
    const token = localStorage.getItem('tg-signer-token') || ''
    if (!token) return
    try {
      await startWorkflowRun(token, saved.id, testAccounts)
      logsWorkflow.value = saved
      logsLiveMode.value = true
      showLogsModal.value = true
    } catch (e: any) {
      toast.error(e?.message || (locale.value === 'zh' ? '触发调试运行失败' : 'Debug run failed'))
    }
  }
}

const handleQuickRun = async (wf: WorkflowItem) => {
  if (wf.trigger_mode === 'monitor') {
    openLogsModal(wf, false)
    return
  }
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    await startWorkflowRun(token, wf.id)
    logsWorkflow.value = wf
    logsLiveMode.value = true
    showLogsModal.value = true
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '启动失败' : 'Run failed'))
  }
}

const handleToggleEnabled = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  const nextEnabled = wf.enabled === false
  try {
    await updateWorkflow(token, wf.id, { enabled: nextEnabled })
    wf.enabled = nextEnabled
    toast.success(
      nextEnabled
        ? locale.value === 'zh' ? `已启用「${wf.name}」` : `Enabled "${wf.name}"`
        : locale.value === 'zh' ? `已暂停「${wf.name}」` : `Paused "${wf.name}"`
    )
  } catch (e: any) {
    toast.error(e?.message || 'Update failed')
  }
}

const handleDuplicate = async (wf: WorkflowItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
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
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await deleteWorkflow(token, wf.id)
    toast.success(locale.value === 'zh' ? `已删除「${wf.name}」` : `Deleted "${wf.name}"`)
    if (selectedId.value === wf.id) {
      selectedId.value = null
      mobileEditorOpen.value = false
    }
    await loadAll(true)
  } catch (e: any) {
    toast.error(e?.message || 'Delete failed')
  }
}

const openLogsModal = (wf: WorkflowItem, live = false) => {
  logsWorkflow.value = wf
  logsLiveMode.value = live
  showLogsModal.value = true
}

const loadAll = async (autoSelectFirst = true) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const wfRes = await listWorkflows(token).catch(() => [])
    workflows.value = Array.isArray(wfRes) ? wfRes : []

    const qWf = typeof route.query.wf === 'string' ? route.query.wf : ''
    if (qWf && workflows.value.some((w) => w.id === qWf)) {
      const target = workflows.value.find((w) => w.id === qWf)!
      selectWorkflow(target)
      router.replace({ path: '/tasks', query: { ...route.query, wf: undefined } })
      return
    }

    if (autoSelectFirst && !isCreatingNew.value && !draftOverride.value) {
      if (selectedId.value && workflows.value.some((w) => w.id === selectedId.value)) {
        // keep current selection
      } else if (workflows.value.length > 0) {
        selectedId.value = workflows.value[0].id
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
    draftOverride.value = handoff.draft
    isCreatingNew.value = true
    selectedId.value = null
    creatingCategory.value = (handoff.draft.category as WorkflowCategory) || 'scheduled'
    newSessionSeq.value += 1
    mobileEditorOpen.value = true
  }
})
</script>

<template>
  <div class="relative h-full bg-[var(--tg-bg)]">
    <!-- ==================== SCHEME 2: LEFT TASK LIST + RIGHT DIRECT CANVAS EDITOR ==================== -->
    <div class="flex h-full overflow-hidden">
      <!-- LEFT PANE: Compact Task List -->
      <aside
        class="w-full md:w-[248px] lg:w-[268px] shrink-0 flex flex-col border-r border-[var(--tg-border)] bg-[var(--tg-surface)] min-h-0"
        :class="mobileEditorOpen ? 'hidden md:flex' : 'flex'"
      >
        <!-- Search + New + AI Generate -->
        <div class="p-2.5 border-b border-[var(--tg-border)] flex items-center gap-1.5 shrink-0">
          <div class="relative flex-1 min-w-0">
            <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              v-model="searchQuery"
              :placeholder="locale === 'zh' ? '搜任务...' : 'Search...'"
              class="w-full h-8 pl-7 pr-2.5 rounded-lg text-xs bg-[var(--tg-subtle)] border border-transparent focus:border-[#0088cc] dark:focus:border-[#5eb5f7] text-[var(--tg-text)] outline-none transition-colors"
            />
          </div>
          <button
            type="button"
            @click="startNewCanvasTask(true)"
            class="h-8 w-8 rounded-lg border border-[#0088cc]/30 bg-[#e5f3fb]/80 dark:bg-[#2b5278]/50 text-[#0077b5] dark:text-[#7dd3fc] hover:border-[#0088cc] inline-flex items-center justify-center shrink-0 transition-colors"
            :title="locale === 'zh' ? 'AI 生成任务流' : 'AI Generate Workflow'"
            :aria-label="locale === 'zh' ? 'AI 生成任务流' : 'AI Generate Workflow'"
          >
            <Sparkles class="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            @click="startNewCanvasTask(false)"
            class="h-8 px-2.5 rounded-lg text-xs font-medium bg-[#0088cc] hover:bg-[#0077b5] text-white inline-flex items-center gap-1 shrink-0 transition-colors"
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
            class="px-3 py-14 text-center space-y-1.5"
          >
            <p class="text-xs font-medium text-[var(--tg-text)]">
              {{ searchQuery ? (locale === 'zh' ? '没有匹配的任务' : 'No matching tasks') : (locale === 'zh' ? '还没有签到任务' : 'No tasks yet') }}
            </p>
            <p class="text-[11px] text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '点上方「新建」或 AI 图标开始' : 'Click New or AI icon above' }}
            </p>
          </div>

          <div
            v-for="wf in filteredWorkflows"
            :key="wf.id"
            @click="selectWorkflow(wf)"
            class="group w-full text-left px-2.5 py-2.5 rounded-xl border transition-all cursor-pointer"
            :class="
              !isCreatingNew && selectedId === wf.id
                ? 'bg-[#e5f3fb]/90 dark:bg-[#2b5278]/55 border-[#0088cc]/30'
                : 'border-transparent hover:bg-[var(--tg-subtle)]'
            "
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-2 min-w-0">
                <span class="w-2 h-2 rounded-full shrink-0" :class="getStatusMeta(wf).dot"></span>
                <span class="text-[12.5px] font-semibold text-[var(--tg-text)] truncate">{{ wf.name }}</span>
              </div>
              <span class="text-[10.5px] font-mono text-[var(--tg-muted)] shrink-0">{{ formatListTime(wf) }}</span>
            </div>

            <div class="mt-1 pl-4 flex items-center justify-between gap-1.5 text-[11px] text-[var(--tg-muted)]">
              <span class="font-mono truncate">{{ getPrimaryTargetLabel(wf) }}</span>
              <span class="shrink-0 group-hover:hidden">{{ getStatusMeta(wf).short }}</span>
              <div class="hidden group-hover:flex items-center gap-0.5 shrink-0" @click.stop>
                <button
                  v-if="wf.trigger_mode !== 'monitor'"
                  type="button"
                  @click="handleQuickRun(wf)"
                  class="p-1 rounded-md hover:bg-[var(--tg-surface)] hover:text-[#0088cc]"
                  :title="locale === 'zh' ? '立即运行' : 'Run'"
                >
                  <Play class="w-3 h-3" />
                </button>
                <button
                  type="button"
                  @click="openLogsModal(wf, false)"
                  class="p-1 rounded-md hover:bg-[var(--tg-surface)] hover:text-[var(--tg-text)]"
                  :title="locale === 'zh' ? '查看日志' : 'Logs'"
                >
                  <ScrollText class="w-3 h-3" />
                </button>
                <button
                  type="button"
                  @click="handleToggleEnabled(wf)"
                  class="p-1 rounded-md hover:bg-[var(--tg-surface)]"
                  :class="wf.enabled !== false ? 'text-emerald-600 dark:text-emerald-400' : 'text-[var(--tg-muted)]'"
                  :title="wf.enabled !== false ? (locale === 'zh' ? '暂停' : 'Pause') : (locale === 'zh' ? '启用' : 'Enable')"
                >
                  <Power class="w-3 h-3" />
                </button>
                <button
                  type="button"
                  @click="handleDuplicate(wf)"
                  class="p-1 rounded-md hover:bg-[var(--tg-surface)] hover:text-[var(--tg-text)]"
                  :title="locale === 'zh' ? '复制' : 'Duplicate'"
                >
                  <Copy class="w-3 h-3" />
                </button>
                <button
                  type="button"
                  @click="handleDelete(wf)"
                  class="p-1 rounded-md hover:bg-rose-500/10 hover:text-rose-500"
                  :title="locale === 'zh' ? '删除' : 'Delete'"
                >
                  <Trash2 class="w-3 h-3" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Subtle Footer -->
        <div class="px-3 py-2 border-t border-[var(--tg-border)] flex items-center justify-between text-[11px] text-[var(--tg-muted)] shrink-0">
          <span>{{ locale === 'zh' ? `共 ${workflows.length} 个任务` : `${workflows.length} tasks` }}</span>
          <router-link
            to="/logs"
            class="inline-flex items-center gap-1 hover:text-[var(--tg-text)] transition-colors"
          >
            <ScrollText class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '全部日志' : 'Logs' }}</span>
          </router-link>
        </div>
      </aside>

      <!-- RIGHT PANE: Direct Visual Canvas Editor -->
      <section
        class="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden bg-[var(--tg-bg)]"
        :class="mobileEditorOpen ? 'flex' : 'hidden md:flex'"
      >
        <WorkflowCanvasEditor
          v-if="isCreatingNew || selectedWorkflow"
          :key="editorKey"
          :workflow="activeEditorWorkflow"
          :initialCategory="creatingCategory"
          :embedded="true"
          :openAiOnMount="openAiOnNextMount"
          @back="mobileEditorOpen = false"
          @saved="handleCanvasSaved"
        />

        <!-- Clean Empty State (Zero starter/recommendation bloat) -->
        <div
          v-else
          class="flex-1 flex flex-col items-center justify-center text-center px-6 max-w-md mx-auto space-y-4"
        >
          <div class="w-12 h-12 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center text-[#0088cc] dark:text-[#5eb5f7] shadow-sm">
            <Workflow class="w-6 h-6" />
          </div>
          <div class="space-y-1">
            <h2 class="text-base font-semibold text-[var(--tg-text)]">
              {{ locale === 'zh' ? '创建你的自动签到任务流' : 'Build Your Auto Check-in Flow' }}
            </h2>
            <p class="text-xs text-[var(--tg-muted)] leading-relaxed">
              {{ locale === 'zh' ? '直接在画布拖拽配置节点，或点击 AI 生成一句话自动搭好流程。' : 'Configure nodes directly on canvas or generate a flow with AI.' }}
            </p>
          </div>
          <div class="flex items-center gap-2.5">
            <button
              type="button"
              @click="startNewCanvasTask(false)"
              class="h-9 px-4 rounded-xl text-xs font-medium bg-[#0088cc] hover:bg-[#0077b5] text-white inline-flex items-center gap-1.5 transition-colors shadow-sm"
            >
              <Plus class="w-4 h-4" />
              <span>{{ locale === 'zh' ? '新建任务' : 'New Task' }}</span>
            </button>
            <button
              type="button"
              @click="startNewCanvasTask(true)"
              class="h-9 px-4 rounded-xl text-xs font-medium border border-[#0088cc]/30 bg-[#e5f3fb]/80 dark:bg-[#2b5278]/50 text-[#0077b5] dark:text-[#7dd3fc] hover:border-[#0088cc] inline-flex items-center gap-1.5 transition-colors"
            >
              <Sparkles class="w-4 h-4" />
              <span>{{ locale === 'zh' ? 'AI 生成任务流' : 'AI Generate' }}</span>
            </button>
          </div>
        </div>
      </section>
    </div>

    <!-- Live Debug & Execution Logs Modal -->
    <WorkflowLogsModal
      :isOpen="showLogsModal"
      :workflow="logsWorkflow"
      :liveMode="logsLiveMode"
      @close="showLogsModal = false"
      @updated="loadAll(false)"
    />
  </div>
</template>
