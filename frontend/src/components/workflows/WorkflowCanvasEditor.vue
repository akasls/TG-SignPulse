<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import {
  ArrowLeft,
  ArrowUp,
  ArrowDown,
  Bot,
  Sparkles,
  UserPlus,
  ShieldCheck,
  Send,
  MousePointerClick,
  CheckCircle2,
  Clock,
  Plus,
  Play,
  Save,
  LayoutGrid,
  ZoomIn,
  ZoomOut,
  Maximize2,
  Trash2,
  Power,
  X,
  Copy,
  Shuffle,
  Hand,
  Radio,
  Forward,
  Bell,
  Reply,
  Undo2,
  Redo2,
  ListChecks,
  Eye,
  Loader2,
  GitBranch,
  ArrowRightLeft,
  MessageSquare,
  Globe,
  Blocks,
  RefreshCw,
} from 'lucide-vue-next'
import { useRouter } from 'vue-router'
import MultiSelect from '../MultiSelect.vue'
import ChatPickerModal from './ChatPickerModal.vue'
import TargetChatDrawer from './TargetChatDrawer.vue'
import MacrosLibraryModal from './MacrosLibraryModal.vue'
import { useAutomationHandoffStore } from '../../stores/automationHandoff'
import {
  createWorkflow,
  updateWorkflow,
  listAccounts,
  previewMonitorRule,
  inspectWorkflowTarget,
  aiGenerateWorkflow,
  rotateWorkflowWebhookSecret,
  type WorkflowCategory,
  type WorkflowEdge,
  type WorkflowInspectTargetResult,
  type WorkflowItem,
  type WorkflowMacroItem,
  type WorkflowMonitorConfig,
  type WorkflowStep,
  type WorkflowStepType,
  type WorkflowTriggerMode,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { useConfirm } from '../../composables/useConfirm'

const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()
const router = useRouter()
const handoffStore = useAutomationHandoffStore()

const props = defineProps<{
  workflow?: WorkflowItem | null
  initialCategory?: WorkflowCategory
}>()

const emit = defineEmits<{
  (e: 'back'): void
  (e: 'saved', wf: WorkflowItem, runAfter: boolean, testAccounts?: string[]): void
}>()

// Desktop node geometry
const TRIGGER_W = 204
const TRIGGER_H = 78
const NODE_W = 204
const NODE_H = 74
const COL_GAP = 256

// Workflow metadata + Start Trigger
const name = ref('')
const description = ref('')
const category = ref<WorkflowCategory>('workflow')
const targetBot = ref('')
const targetBots = ref<string[]>([])
const targetBotInput = ref('')
const targetInterval = ref('2-5')
const continueOnTargetError = ref(true)
const autoStartTarget = ref(false)
const accounts = ref<string[]>([])
const accountTags = ref<string[]>([])
const selectedAccounts = ref<string[]>([])
const allAccountsMode = ref(true)
const accountInterval = ref('2-5')
const triggerMode = ref<WorkflowTriggerMode>('manual')
const scheduleTime = ref('08:00')
const dailyTimesText = ref('')
const rangeStart = ref('08:00')
const rangeEnd = ref('09:30')
const intervalMinutes = ref<number>(60)
const scheduleQuietHours = ref('')
const scheduleDays = ref<number[]>([])
const retryFailedAfterMinutes = ref<number>(0)
const maxConsecutiveFailures = ref<number>(0)
const webhookEnabled = ref(false)
const webhookSecret = ref('')
const rotatingWebhook = ref(false)
const scheduleEnabled = ref(true)

const webhookTriggerUrl = computed(() => {
  if (!props.workflow?.id || !webhookSecret.value) return ''
  return `${window.location.origin}/api/workflows/webhook/${props.workflow.id}/${webhookSecret.value}`
})

const handleCopyWebhookUrl = async () => {
  if (!webhookTriggerUrl.value) return
  try {
    await navigator.clipboard.writeText(webhookTriggerUrl.value)
    toast.success(locale.value === 'zh' ? '已复制 Webhook 触发地址' : 'Webhook URL copied')
  } catch {
    toast.info(webhookTriggerUrl.value)
  }
}

const handleRotateWebhookSecret = async () => {
  if (!props.workflow?.id || rotatingWebhook.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  rotatingWebhook.value = true
  try {
    const updated = await rotateWorkflowWebhookSecret(token, props.workflow.id)
    webhookEnabled.value = Boolean(updated.webhook_enabled)
    webhookSecret.value = updated.webhook_secret || ''
    toast.success(locale.value === 'zh' ? '已生成新的 Webhook 触发密钥' : 'Webhook secret rotated')
  } catch (e: any) {
    toast.error(e?.message || 'Rotate failed')
  } finally {
    rotatingWebhook.value = false
  }
}
const monitorConfig = ref<WorkflowMonitorConfig>({
  listen_chats: '',
  keywords: '',
  exclude_keywords: '',
  match_mode: 'contains',
  case_sensitive: false,
  ignore_self: true,
  ignore_bots: false,
  cooldown_seconds: 3,
  quiet_hours: '',
})
const saving = ref(false)
const errorMsg = ref('')

// Beginner UX state: dirty guard, undo stack, chat picker, monitor live tester, target inspector
const isDirty = ref(false)
const hydrating = ref(true)
const undoStack = ref<Array<{ nodes: WorkflowStep[]; edges: WorkflowEdge[] }>>([])
const redoStack = ref<Array<{ nodes: WorkflowStep[]; edges: WorkflowEdge[] }>>([])

const chatPicker = ref<{
  isOpen: boolean
  field: string
  multi: boolean
  allowMe: boolean
  title: string
}>({
  isOpen: false,
  field: '',
  multi: false,
  allowMe: false,
  title: '',
})

const monitorSampleText = ref('')
const monitorTestLoading = ref(false)
const monitorTestResult = ref<{ matched: boolean; match_info?: { keyword: string; match: string; group1: string } | null } | null>(null)

const inspectLoading = ref(false)
const inspectResult = ref<WorkflowInspectTargetResult | null>(null)
const inspectTargetChoice = ref('')
const showTestRunMenu = ref(false)
const canvasAiPrompt = ref('')
const canvasAiLoading = ref(false)
const showChatDrawer = ref(false)

const drawerTarget = computed(() => {
  if (selectedNode.value) {
    const eff = (effectiveTargetByNodeId.value[selectedNode.value.id] || '').trim()
    if (eff) return eff
  }
  return (targetBots.value[0] || targetBotInput.value || targetBot.value || '').trim()
})

const handleAppendStepFromDrawer = (step: WorkflowStep) => {
  pushUndoSnapshot()
  const ordered = getOrderedNodes()
  const nextX = 40 + (ordered.length + 1) * COL_GAP
  const nextNode: WorkflowStep = {
    ...step,
    id: makeId(),
    x: nextX,
    y: 140,
  }
  const tailId = ordered.length > 0 ? ordered[ordered.length - 1].id : 'trigger'
  nodes.value.push(nextNode)
  edges.value.push({
    id: `e_${tailId}_${nextNode.id}`,
    source: tailId,
    target: nextNode.id,
  })
  selectedNodeId.value = nextNode.id
  requestAnimationFrame(fitView)
}

const handleOpenFullChatFromDrawer = (payload: { target: string; account?: string }) => {
  showChatDrawer.value = false
  if (payload.target) {
    handoffStore.openTargetInWebChat(payload.target, payload.account)
  }
  router.push('/chat')
}

const showMacrosModal = ref(false)

const handleInsertMacro = (macro: WorkflowMacroItem) => {
  const macroSteps = macro.steps || []
  if (!macroSteps.length) return
  pushUndoSnapshot()
  let prevId = orderedNodes.value.length > 0 ? orderedNodes.value[orderedNodes.value.length - 1].id : 'trigger'
  let lastCreatedId = ''
  const baseOffset = nodes.value.length

  macroSteps.forEach((rawStep, idx) => {
    const stepId = makeId()
    const created: WorkflowStep = {
      ...rawStep,
      id: stepId,
      enabled: rawStep.enabled !== false,
      delay_after: rawStep.delay_after || '',
      retry_count: rawStep.retry_count ?? 0,
      on_error: rawStep.on_error || 'stop',
      x: 40 + (baseOffset + idx + 1) * COL_GAP,
      y: 140,
    }
    nodes.value.push(created)
    edges.value.push({ id: `e_${prevId}_${stepId}`, source: prevId, target: stepId })
    prevId = stepId
    lastCreatedId = stepId
  })

  if (lastCreatedId) {
    selectedNodeId.value = lastCreatedId
  }
  isDirty.value = true
  autoLayout()
  requestAnimationFrame(fitView)
  toast.success(
    locale.value === 'zh'
      ? `已追加动作宏「${macro.name}」（+${macroSteps.length} 步）`
      : `Appended macro "${macro.name}" (+${macroSteps.length} steps)`
  )
}

const applyGeneratedDraftToCanvas = (draft: WorkflowItem, summary?: string) => {
  pushUndoSnapshot()
  hydrating.value = true
  name.value = draft.name || ''
  description.value = draft.description || ''
  const targets =
    Array.isArray(draft.target_bots) && draft.target_bots.length > 0
      ? [...draft.target_bots]
      : draft.target_bot
        ? [draft.target_bot]
        : []
  targetBots.value = targets
  targetBot.value = targets[0] || ''
  targetBotInput.value = ''
  targetInterval.value = draft.target_interval || '2-5'
  continueOnTargetError.value = draft.continue_on_target_error !== false
  inspectTargetChoice.value = targets[0] || ''
  autoStartTarget.value = Boolean(draft.auto_start_target)
  triggerMode.value = draft.trigger_mode || 'manual'
  category.value =
    draft.category ||
    (triggerMode.value === 'monitor'
      ? 'monitor'
      : triggerMode.value === 'daily' || triggerMode.value === 'range'
        ? 'scheduled'
        : 'workflow')
  scheduleTime.value = draft.schedule_time || '08:00'
  rangeStart.value = draft.range_start || '08:00'
  rangeEnd.value = draft.range_end || '09:30'
  dailyTimesText.value = Array.isArray(draft.daily_times) && draft.daily_times.length > 1 ? draft.daily_times.join(', ') : ''
  intervalMinutes.value = Number(draft.interval_minutes || 60)
  scheduleQuietHours.value = draft.quiet_hours || ''
  scheduleDays.value = Array.isArray(draft.schedule_days) ? [...draft.schedule_days] : []
  retryFailedAfterMinutes.value = Number(draft.retry_failed_after_minutes || 0)
  maxConsecutiveFailures.value = Number(draft.max_consecutive_failures || 0)
  webhookEnabled.value = Boolean(draft.webhook_enabled)
  webhookSecret.value = draft.webhook_secret || ''
  scheduleEnabled.value = draft.enabled !== false
  if (draft.monitor_config) {
    monitorConfig.value = {
      listen_chats: draft.monitor_config.listen_chats || '',
      keywords: draft.monitor_config.keywords || '',
      exclude_keywords: draft.monitor_config.exclude_keywords || '',
      match_mode: draft.monitor_config.match_mode || 'contains',
      case_sensitive: Boolean(draft.monitor_config.case_sensitive),
      ignore_self: draft.monitor_config.ignore_self !== false,
      ignore_bots: Boolean(draft.monitor_config.ignore_bots),
      cooldown_seconds: draft.monitor_config.cooldown_seconds ?? 3,
      quiet_hours: draft.monitor_config.quiet_hours || '',
    }
  }
  const cloned = (draft.steps || []).map((s, idx) => ({
    ...s,
    delay_after: s.delay_after || '',
    retry_count: s.retry_count ?? 0,
    on_error: s.on_error || 'stop',
    x: s.x ?? 40 + (idx + 1) * COL_GAP,
    y: s.y ?? 140,
  }))
  nodes.value = cloned
  edges.value = draft.edges?.length ? draft.edges.map((e) => ({ ...e })) : buildLinearEdges(cloned)
  selectedNodeId.value = window.innerWidth >= 1024 ? 'trigger' : null
  hydrating.value = false
  isDirty.value = true
  requestAnimationFrame(fitView)
  if (summary) toast.success(summary)
}

const runCanvasAiGenerate = async () => {
  const prompt = canvasAiPrompt.value.trim()
  if (!prompt || canvasAiLoading.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  canvasAiLoading.value = true
  try {
    const res = await aiGenerateWorkflow(token, {
      prompt,
      preferred_category: category.value,
    })
    applyGeneratedDraftToCanvas(
      res.draft,
      locale.value === 'zh'
        ? `${res.mode === 'ai' ? 'AI' : '智能解析'}已生成流程：${res.summary}`
        : `Generated: ${res.summary}`
    )
    if (res.warnings?.length) {
      toast.info(res.warnings[0])
    }
    canvasAiPrompt.value = ''
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? 'AI 生成失败' : 'Generation failed'))
  } finally {
    canvasAiLoading.value = false
  }
}

const formatTargetChip = (raw: string): string => {
  const s = (raw || '').trim()
  if (!s) return ''
  if (s.toLowerCase() === 'me') return locale.value === 'zh' ? '收藏夹 (me)' : 'Saved Messages (me)'
  if (/^-?\d+$/.test(s)) return s
  return s.replace(/^https?:\/\/(t\.me|telegram\.me)\//i, '@').replace(/^@@+/, '@').split('?')[0]
}

const syncTargetBotPrimary = () => {
  targetBot.value = targetBots.value[0] || ''
  if (!targetBots.value.includes(inspectTargetChoice.value)) {
    inspectTargetChoice.value = targetBots.value[0] || ''
  }
}

const addTargetBotsFromRaw = (raw?: string): number => {
  const source = raw !== undefined ? raw : targetBotInput.value
  const items = source
    .split(/[\r\n,，]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  if (!items.length) {
    if (raw === undefined) targetBotInput.value = ''
    return 0
  }
  const seen = new Set(targetBots.value.map((x) => x.toLowerCase()))
  let added = 0
  for (const item of items) {
    const key = item.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    targetBots.value.push(item)
    added++
  }
  if (raw === undefined) targetBotInput.value = ''
  if (added > 0) {
    syncTargetBotPrimary()
    isDirty.value = true
  }
  return added
}

const removeTargetBot = (idx: number) => {
  targetBots.value.splice(idx, 1)
  syncTargetBotPrimary()
  isDirty.value = true
}

const handleTargetInputPaste = (e: ClipboardEvent) => {
  const pasted = e.clipboardData?.getData('text') || ''
  if (/[\r\n,，]/.test(pasted)) {
    e.preventDefault()
    const added = addTargetBotsFromRaw(pasted)
    if (added > 0) {
      toast.info(locale.value === 'zh' ? `已批量添加 ${added} 个目标` : `Added ${added} targets`)
    }
  }
}

const weekdayOptions = [
  { id: 0, zh: '一', en: 'Mon' },
  { id: 1, zh: '二', en: 'Tue' },
  { id: 2, zh: '三', en: 'Wed' },
  { id: 3, zh: '四', en: 'Thu' },
  { id: 4, zh: '五', en: 'Fri' },
  { id: 5, zh: '六', en: 'Sat' },
  { id: 6, zh: '日', en: 'Sun' },
]

const timeQuickPresets = [
  { label: '00:05', mode: 'daily' as const, time: '00:05' },
  { label: '08:00', mode: 'daily' as const, time: '08:00' },
  { label: '08:00-09:30', mode: 'range' as const, start: '08:00', end: '09:30' },
  { label: '12:00', mode: 'daily' as const, time: '12:00' },
  { label: '21:00', mode: 'daily' as const, time: '21:00' },
]

const baseMonitorVarChips = [
  { labelZh: '+关键词', labelEn: '+keyword', token: '{keyword}' },
  { labelZh: '+提取值', labelEn: '+group1', token: '{group1}' },
  { labelZh: '+原文', labelEn: '+text', token: '{text}' },
  { labelZh: '+群名', labelEn: '+chat', token: '{chat_title}' },
  { labelZh: '+发送者', labelEn: '+sender', token: '{sender}' },
  { labelZh: '+链接', labelEn: '+url', token: '{url}' },
]

const baseScheduledVarChips = [
  { labelZh: '+账号', labelEn: '+account', token: '{account}' },
  { labelZh: '+目标', labelEn: '+target', token: '{target}' },
  { labelZh: '+提取值', labelEn: '+extracted', token: '{extracted}' },
  { labelZh: '+最新回复', labelEn: '+last_reply', token: '{last_reply}' },
]

const templateVarChips = computed(() => {
  const base = isMonitorMode.value ? [...baseMonitorVarChips] : [...baseScheduledVarChips]
  const seen = new Set(base.map((b) => b.token))
  for (const n of nodes.value) {
    const varName = String(n.save_as || '').trim().replace(/[^A-Za-z0-9_]/g, '')
    if (varName) {
      const token = `{${varName}}`
      if (!seen.has(token)) {
        seen.add(token)
        base.unshift({ labelZh: `+${token}`, labelEn: `+${token}`, token })
      }
    }
  }
  if (!seen.has('{var.uid}')) {
    base.push({ labelZh: '+账号变量{var.uid}', labelEn: '+{var.uid}', token: '{var.uid}' })
  }
  return base
})

const regexQuickPresets = [
  { labelZh: '积分数字', labelEn: 'Points', pattern: '积分[:：\\s]*(\\d+(?:\\.\\d+)?)' },
  { labelZh: '余额小数', labelEn: 'Balance', pattern: '余额[:：\\s]*([\\d.]+)' },
  { labelZh: '流量 GB/MB', labelEn: 'Traffic', pattern: '(\\d+(?:\\.\\d+)?\\s*(?:GB|MB|TB))' },
  { labelZh: '兑换码/口令', labelEn: 'Code', pattern: '(?:兑换码|口令|卡密)[:：\\s]*([A-Za-z0-9_-]+)' },
]

const checkResultSampleText = ref('签到成功！今日获得积分：18.5，当前余额 240.00，流量 5.2GB')

const checkResultLivePreview = computed(() => {
  const node = selectedNode.value
  if (!node || node.type !== 'check_result') return null
  const text = checkResultSampleText.value || ''
  if (!text.trim()) return null

  const splitKws = (raw?: string) =>
    String(raw || '')
      .split(/[\r\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean)

  const failKws = splitKws(node.failure_keywords)
  const okKws = splitKws(node.success_keywords)
  const low = text.toLowerCase()

  const hitFail = failKws.find((k) => low.includes(k.toLowerCase())) || null
  const hitOk = okKws.find((k) => low.includes(k.toLowerCase())) || null

  let verdict: 'pass' | 'fail' | 'neutral' = 'neutral'
  let verdictText = locale.value === 'zh' ? '未命中成功或失败关键词' : 'No keyword matched'
  if (hitFail) {
    verdict = 'fail'
    verdictText = locale.value === 'zh' ? `命中失败词「${hitFail}」` : `Matched failure "${hitFail}"`
  } else if (hitOk) {
    verdict = 'pass'
    verdictText = locale.value === 'zh' ? `命中成功词「${hitOk}」` : `Matched success "${hitOk}"`
  } else if (okKws.length === 0) {
    verdict = 'pass'
    verdictText = locale.value === 'zh' ? '未命中失败词，视为通过' : 'No failure hit (pass)'
  }

  let extracted: string | null = null
  let regexError: string | null = null
  const pattern = String(node.extract_regex || '').trim()
  if (pattern) {
    try {
      const re = new RegExp(pattern, 'i')
      const m = text.match(re)
      if (m) {
        extracted = m[1] !== undefined ? m[1] : m[0]
      }
    } catch (err: any) {
      regexError = err?.message || 'Invalid RegExp'
    }
  }

  const varName = String(node.save_as || '').trim().replace(/[^A-Za-z0-9_]/g, '')
  return {
    verdict,
    verdictText,
    extracted,
    regexError,
    varToken: varName ? `{${varName}}` : '{extracted}',
  }
})

const isMonitorMode = computed(() => triggerMode.value === 'monitor' || category.value === 'monitor')

const toggleScheduleDay = (dayId: number) => {
  const next = new Set(scheduleDays.value)
  if (next.has(dayId)) next.delete(dayId)
  else next.add(dayId)
  scheduleDays.value = next.size >= 7 ? [] : Array.from(next).sort((a, b) => a - b)
  isDirty.value = true
}

const applyTimePreset = (p: (typeof timeQuickPresets)[number]) => {
  selectTriggerMode(p.mode)
  if (p.mode === 'daily' && p.time) {
    scheduleTime.value = p.time
  } else if (p.mode === 'range' && p.start && p.end) {
    rangeStart.value = p.start
    rangeEnd.value = p.end
  }
  isDirty.value = true
}

const nextRunPreview = computed(() => {
  if (!scheduleEnabled.value || (triggerMode.value !== 'daily' && triggerMode.value !== 'range')) return ''
  const clock = triggerMode.value === 'range' ? rangeStart.value : scheduleTime.value
  const parts = (clock || '08:00').split(':')
  const h = Number(parts[0])
  const m = Number(parts[1])
  if (Number.isNaN(h) || Number.isNaN(m)) return ''
  const now = new Date()
  const allowed = new Set(scheduleDays.value)
  for (let offset = 0; offset < 8; offset++) {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset, h, m, 0, 0)
    if (d <= now) continue
    // JS getDay(): 0=Sun..6=Sat -> convert to 0=Mon..6=Sun
    const monDay = (d.getDay() + 6) % 7
    if (allowed.size > 0 && !allowed.has(monDay)) continue
    const mo = String(d.getMonth() + 1).padStart(2, '0')
    const da = String(d.getDate()).padStart(2, '0')
    const hh = String(h).padStart(2, '0')
    const mm = String(m).padStart(2, '0')
    return `${mo}-${da} ${hh}:${mm}`
  }
  return ''
})

const pushUndoSnapshot = () => {
  const snap = {
    nodes: JSON.parse(JSON.stringify(nodes.value)),
    edges: JSON.parse(JSON.stringify(edges.value)),
  }
  undoStack.value.push(snap)
  if (undoStack.value.length > 25) undoStack.value.shift()
  redoStack.value = []
  isDirty.value = true
}

const handleUndo = () => {
  const prev = undoStack.value.pop()
  if (!prev) return
  redoStack.value.push({
    nodes: JSON.parse(JSON.stringify(nodes.value)),
    edges: JSON.parse(JSON.stringify(edges.value)),
  })
  if (redoStack.value.length > 25) redoStack.value.shift()
  nodes.value = prev.nodes
  edges.value = prev.edges
  if (selectedNodeId.value && selectedNodeId.value !== 'trigger' && !nodes.value.some((n) => n.id === selectedNodeId.value)) {
    selectedNodeId.value = null
  }
  toast.info(locale.value === 'zh' ? '已撤销上一步操作' : 'Undone')
}

const handleRedo = () => {
  const next = redoStack.value.pop()
  if (!next) return
  undoStack.value.push({
    nodes: JSON.parse(JSON.stringify(nodes.value)),
    edges: JSON.parse(JSON.stringify(edges.value)),
  })
  if (undoStack.value.length > 25) undoStack.value.shift()
  nodes.value = next.nodes
  edges.value = next.edges
  if (selectedNodeId.value && selectedNodeId.value !== 'trigger' && !nodes.value.some((n) => n.id === selectedNodeId.value)) {
    selectedNodeId.value = null
  }
  toast.info(locale.value === 'zh' ? '已重做操作' : 'Redone')
}

const openChatPicker = (
  field: string,
  options?: { multi?: boolean; allowMe?: boolean; title?: string }
) => {
  chatPicker.value = {
    isOpen: true,
    field,
    multi: Boolean(options?.multi),
    allowMe: Boolean(options?.allowMe),
    title: options?.title || '',
  }
}

const handleChatPicked = (values: string[]) => {
  if (!values.length) return
  const field = chatPicker.value.field
  if (field === 'targetBots') {
    addTargetBotsFromRaw(values.join('\n'))
  } else if (field === 'targetBot') {
    targetBots.value = [values[0]]
    syncTargetBotPrimary()
  } else if (field === 'listen_chats') {
    const existing = monitorConfig.value.listen_chats
      .split(/[\r\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    const merged = Array.from(new Set([...existing, ...values]))
    monitorConfig.value.listen_chats = merged.join('\n')
  } else if (selectedNode.value) {
    if (field === 'node_target_chat') {
      selectedNode.value.target_chat = values[0]
    } else if (field === 'node_target' || field === 'node_switch_target') {
      selectedNode.value.target = values[0]
    } else if (field === 'node_targets') {
      const existing = (selectedNode.value.targets || '')
        .split(/[\r\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean)
      const merged = Array.from(new Set([...existing, ...values]))
      selectedNode.value.targets = merged.join('\n')
    }
  }
  isDirty.value = true
}

const appendVarToSelectedField = (field: 'text' | 'copy_prefix' | 'title' | 'body' | 'prompt', token: string) => {
  if (!selectedNode.value) return
  const cur = String((selectedNode.value as any)[field] || '')
  ;(selectedNode.value as any)[field] = cur ? `${cur}${token}` : token
  isDirty.value = true
}

const runMonitorPreviewTest = async () => {
  const sample = monitorSampleText.value.trim()
  if (!sample) {
    toast.info(locale.value === 'zh' ? '请先粘贴一段测试消息' : 'Enter sample text first')
    return
  }
  const token = localStorage.getItem('tg-signer-token') || ''
  monitorTestLoading.value = true
  monitorTestResult.value = null
  try {
    monitorTestResult.value = await previewMonitorRule(token, {
      monitor_config: monitorConfig.value,
      sample_text: sample,
    })
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '规则测试失败' : 'Test failed'))
  } finally {
    monitorTestLoading.value = false
  }
}

const handleInspectTarget = async () => {
  const nodeOverride = (selectedNode.value?.target || '').trim()
  const switched = selectedNode.value ? effectiveTargetByNodeId.value[selectedNode.value.id] || '' : ''
  const defaultPrimary = targetBots.value[0] || targetBot.value.trim()
  const useChoice =
    !nodeOverride &&
    targetBots.value.length > 1 &&
    switched.toLowerCase() === defaultPrimary.toLowerCase() &&
    inspectTargetChoice.value
  const effectiveTarget = (
    nodeOverride ||
    (useChoice ? inspectTargetChoice.value : switched) ||
    inspectTargetChoice.value ||
    defaultPrimary ||
    targetBotInput.value
  ).trim()
  if (!effectiveTarget) {
    toast.error(locale.value === 'zh' ? '请先在触发节点设置目标机器人或填写覆盖目标' : 'Please set target bot first')
    return
  }
  const acc = (!allAccountsMode.value && selectedAccounts.value[0]) || accounts.value[0] || ''
  if (!acc) {
    toast.error(locale.value === 'zh' ? '请先登录至少一个 Telegram 账号' : 'Please login a Telegram account first')
    return
  }
  const token = localStorage.getItem('tg-signer-token') || ''
  inspectLoading.value = true
  inspectResult.value = null
  try {
    inspectResult.value = await inspectWorkflowTarget(token, {
      account_name: acc,
      target: effectiveTarget,
      limit: 3,
    })
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '读取最新消息失败' : 'Inspect failed'))
  } finally {
    inspectLoading.value = false
  }
}

interface StarterScenario {
  id: string
  titleZh: string
  titleEn: string
  descZh: string
  descEn: string
  buildSteps: () => WorkflowStep[]
}

const starterScenarios = computed<StarterScenario[]>(() => {
  if (triggerMode.value === 'monitor' || category.value === 'monitor') {
    return [
      {
        id: 'mon_fwd_me',
        titleZh: '命中转发到收藏夹',
        titleEn: 'Forward hits to Saved Messages',
        descZh: '监听群组关键词，命中后自动转发至收藏夹 (me)',
        descEn: 'Watch keywords and forward matched messages to me',
        buildSteps: () => [
          { ...createDefaultNode('forward_message', 296, 140), target_chat: 'me', mode: 'forward' },
        ],
      },
      {
        id: 'mon_push',
        titleZh: '命中推送提醒',
        titleEn: 'Push alert on match',
        descZh: '命中关键词后立刻通过 Telegram / Bark / Webhook 推送',
        descEn: 'Send push notification with link when matched',
        buildSteps: () => [createDefaultNode('push_notify', 296, 140)],
      },
      {
        id: 'mon_reply',
        titleZh: '自动抢口令 / 跟发',
        titleEn: 'Auto reply / grab code',
        descZh: '命中关键词或正则后直接在群内快捷回复',
        descEn: 'Quickly reply in triggered chat using {group1}',
        buildSteps: () => [
          { ...createDefaultNode('reply_message', 296, 140), text: '{group1}', quote_trigger: true },
        ],
      },
      {
        id: 'mon_ai',
        titleZh: 'AI 总结福利并推送',
        titleEn: 'AI summarize & push',
        descZh: '用 AI 提取消息重点/兑换码并推送到通知中心',
        descEn: 'Summarize matched message with AI and push alert',
        buildSteps: () => [createDefaultNode('ai_reply', 296, 140)],
      },
    ]
  }
  if (category.value === 'scheduled' || triggerMode.value === 'daily' || triggerMode.value === 'range') {
    return [
      {
        id: 'sched_btn_sign',
        titleZh: 'Bot 按钮签到',
        titleEn: 'Bot Button Check-in',
        descZh: '打开机器人 → 点击「签到」按钮 → 验证回复关键词',
        descEn: 'Open bot -> Click check-in button -> Check result',
        buildSteps: () => [
          { ...createDefaultNode('click_button', 296, 140), button_text: '签到' },
          createDefaultNode('check_result', 296 + COL_GAP, 140),
        ],
      },
      {
        id: 'sched_msg_sign',
        titleZh: '发送命令签到',
        titleEn: 'Send Command Check-in',
        descZh: '定时发送 /checkin 或自定义消息 → 验证结果',
        descEn: 'Send /checkin on schedule -> Verify result',
        buildSteps: () => [
          { ...createDefaultNode('send_message', 296, 140), text: '/checkin' },
          createDefaultNode('check_result', 296 + COL_GAP, 140),
        ],
      },
      {
        id: 'sched_verify_sign',
        titleZh: '带验证的 Bot 签到',
        titleEn: 'Check-in with Smart Verify',
        descZh: '点击签到 → 智能过算术/AI验证码 → 验证结果',
        descEn: 'Click check-in -> Auto-solve captcha -> Check result',
        buildSteps: () => [
          { ...createDefaultNode('click_button', 296, 140), button_text: '签到' },
          createDefaultNode('verify_group', 296 + COL_GAP, 140),
          createDefaultNode('check_result', 296 + COL_GAP * 2, 140),
        ],
      },
      {
        id: 'sched_multi_bot',
        titleZh: '多机器人一条龙签到',
        titleEn: 'Multi-Bot Chain Check-in',
        descZh: '先操作第 1 个 Bot → 切换目标到第 2 个 Bot → 继续执行不同步骤',
        descEn: 'Run step on Bot A -> Switch Target to Bot B -> Continue workflow',
        buildSteps: () => [
          { ...createDefaultNode('click_button', 296, 140), button_text: '签到' },
          createDefaultNode('switch_target', 296 + COL_GAP, 140),
          { ...createDefaultNode('click_button', 296 + COL_GAP * 2, 140), button_text: '签到' },
        ],
      },
    ]
  }
  return [
    {
      id: 'wf_bot_join',
      titleZh: '开 Bot 自动加群过验证',
      titleEn: 'Start Bot & Auto Join',
      descZh: '自动提取机器人要求的群/频道并加入过验证',
      descEn: 'Extract required chats from bot reply and verify',
      buildSteps: () => [
        { ...createDefaultNode('join_chat', 296, 140), auto_extract_from_reply: true, auto_verify_group: true },
        createDefaultNode('verify_group', 296 + COL_GAP, 140),
      ],
    },
    {
      id: 'wf_batch_join',
      titleZh: '批量加群过验证',
      titleEn: 'Batch Join & Verify',
      descZh: '粘贴多个群组链接批量加入并自动处理入群验证',
      descEn: 'Join multiple groups and auto-solve group guards',
      buildSteps: () => [
        { ...createDefaultNode('join_chat', 296, 140), auto_extract_from_reply: false, auto_verify_group: true },
      ],
    },
  ]
})

const applyStarterScenario = (scenario: StarterScenario) => {
  pushUndoSnapshot()
  const built = scenario.buildSteps()
  nodes.value = built
  edges.value = buildLinearEdges(built)
  if (scenario.id === 'sched_btn_sign' || scenario.id === 'sched_verify_sign' || scenario.id === 'wf_bot_join') {
    autoStartTarget.value = true
  }
  selectedNodeId.value = 'trigger'
  requestAnimationFrame(fitView)
  toast.success(locale.value === 'zh' ? `已套用「${scenario.titleZh}」，填好触发目标即可保存` : `Applied "${scenario.titleEn}"`)
}

const handleBack = async () => {
  if (isDirty.value) {
    const confirmed = await ask({
      title: locale.value === 'zh' ? '放弃未保存的修改？' : 'Discard unsaved changes?',
      message: locale.value === 'zh' ? '当前画布有尚未保存的更改，返回将丢失本次编辑。' : 'You have unsaved changes. Leave without saving?',
      danger: true,
    })
    if (!confirmed) return
  }
  emit('back')
}

// Canvas graph state
const triggerPos = ref({ x: 40, y: 140 })
const nodes = ref<WorkflowStep[]>([])
const edges = ref<WorkflowEdge[]>([])
const selectedNodeId = ref<string | null>(null)

// Pan & zoom (desktop)
const canvasRef = ref<HTMLElement | null>(null)
const pan = ref({ x: 0, y: 0 })
const zoom = ref(1)

// Interaction state (desktop)
const draggingNodeId = ref<string | null>(null)
const dragStartMouse = ref({ x: 0, y: 0 })
const dragStartPos = ref({ x: 0, y: 0 })
const didDragMove = ref(false)

const isPanning = ref(false)
const panStartMouse = ref({ x: 0, y: 0 })
const panStartOffset = ref({ x: 0, y: 0 })

const connectingFrom = ref<string | null>(null)
const connectCursor = ref({ x: 0, y: 0 })
const hoveredTargetId = ref<string | null>(null)

// Node insertion popovers (desktop + mobile)
const pickerContext = ref<
  | null
  | {
      mode: 'append'
      sourceId: string
      x: number
      y: number
    }
  | {
      mode: 'insert'
      edgeId: string
      sourceId: string
      targetId: string
      x: number
      y: number
    }
>(null)
const mobileInsertIndex = ref<number | null>(null)

const accountOptions = computed(() => [
  ...accountTags.value.map((tg) => ({
    label: locale.value === 'zh' ? `分组: #${tg}` : `Group: #${tg}`,
    value: `@tag:${tg}`,
  })),
  ...accounts.value.map((a) => ({ label: a, value: a })),
])

// Strictly 5 clean task nodes exposed in the palette
interface NodeMeta {
  type: WorkflowStepType
  icon: any
  colorBar: string
  iconClass: string
  hintZh: string
  hintEn: string
}

const NODE_ACCENT_BAR = 'bg-[#0088cc] dark:bg-[#5eb5f7]'
const NODE_ICON_CLS = 'rounded-xl text-[#0088cc] dark:text-[#5eb5f7] bg-[var(--tg-subtle)] border border-[var(--tg-border)]'

const allNodeMetas: NodeMeta[] = [
  {
    type: 'click_button',
    icon: MousePointerClick,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '点击机器人内联按钮或回复菜单',
    hintEn: 'Click bot inline or menu button',
  },
  {
    type: 'send_message',
    icon: Send,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '发送 /start、/checkin 或任意消息（支持变量）',
    hintEn: 'Send /start, /checkin or any text',
  },
  {
    type: 'forward_message',
    icon: Forward,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '将命中消息或最新回复转发/复制到目标群、频道或 me 收藏夹',
    hintEn: 'Forward or copy message to target chat or Saved Messages (me)',
  },
  {
    type: 'push_notify',
    icon: Bell,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '推送到 Telegram Bot / Bark / Webhook 通知中心',
    hintEn: 'Push alert via Telegram Bot, Bark, or Webhook',
  },
  {
    type: 'reply_message',
    icon: Reply,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '在当前会话直接回复触发消息（支持抢口令/跟发变量）',
    hintEn: 'Quickly reply to triggered message in current chat',
  },
  {
    type: 'ai_reply',
    icon: Sparkles,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '调用 AI 总结/提取信息或智能生成回复并转发/推送',
    hintEn: 'Process message with AI to reply, forward, or push',
  },
  {
    type: 'verify_group',
    icon: ShieldCheck,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '自动过机器人签到验证及入群验证(AI/算术/按钮/小程序)',
    hintEn: 'Auto-solve bot check-in & group verification',
  },
  {
    type: 'join_chat',
    icon: UserPlus,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '加指定或机器人要求的群/频道，精准点自己验证消息与小程序',
    hintEn: 'Join groups/channels & pass own verification',
  },
  {
    type: 'check_result',
    icon: CheckCircle2,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '检查回复关键词判断任务成功还是失败，并可正则提取积分',
    hintEn: 'Verify reply keywords & extract values via regex',
  },
  {
    type: 'condition',
    icon: GitBranch,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '按上一步回复关键词决定继续执行或跳过后续（如已签到直接结束）',
    hintEn: 'Continue or stop early based on reply/message keywords',
  },
  {
    type: 'switch_target',
    icon: ArrowRightLeft,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '切换到另一个机器人、群组或频道，后续节点自动针对新目标执行',
    hintEn: 'Switch to another bot, group, or channel for subsequent steps',
  },
  {
    type: 'http_request',
    icon: Globe,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '请求外部 HTTP/Webhook API（支持传递变量、解析 JSON 路径并传给后续节点）',
    hintEn: 'Call external HTTP/Webhook API and extract JSON/regex variables',
  },
]

const nodePalette = computed<NodeMeta[]>(() => {
  const order: WorkflowStepType[] = isMonitorMode.value
    ? ['forward_message', 'push_notify', 'http_request', 'reply_message', 'ai_reply', 'condition', 'switch_target', 'click_button', 'send_message', 'join_chat']
    : ['click_button', 'send_message', 'switch_target', 'verify_group', 'join_chat', 'check_result', 'condition', 'http_request', 'push_notify', 'forward_message']
  return order.map((tp) => allNodeMetas.find((m) => m.type === tp)!).filter(Boolean)
})

// Fallback metadata for legacy saved workflows (backward compatibility)
const legacyNodeMeta: Record<string, NodeMeta> = {
  start_bot: {
    type: 'start_bot',
    icon: Bot,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '启动机器人',
    hintEn: 'Open bot',
  },
  auto_join_required: {
    type: 'auto_join_required',
    icon: Sparkles,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '自动加群并验证',
    hintEn: 'Auto join required chats',
  },
  wait: {
    type: 'wait',
    icon: Clock,
    colorBar: 'bg-[var(--tg-muted)]',
    iconClass: NODE_ICON_CLS,
    hintZh: '等待延迟',
    hintEn: 'Wait seconds',
  },
}

const getMeta = (type: WorkflowStepType): NodeMeta =>
  allNodeMetas.find((p) => p.type === type) || legacyNodeMeta[type] || allNodeMetas[0]

const makeId = () => `n_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`

const createDefaultNode = (type: WorkflowStepType, x = 296, y = 140): WorkflowStep => {
  const base: WorkflowStep = {
    id: makeId(),
    type,
    enabled: true,
    delay_after: '',
    retry_count: 0,
    on_error: 'stop',
    x,
    y,
  }
  switch (type) {
    case 'click_button':
      return { ...base, button_text: '', target: '', wait_timeout: 15, optional: false }
    case 'send_message':
      return { ...base, text: '', target: '', wait_reply_seconds: 2, reply_to_trigger: false }
    case 'forward_message':
      return { ...base, target_chat: 'me', mode: 'forward', copy_prefix: '' }
    case 'push_notify':
      return {
        ...base,
        channel: 'default',
        title: 'TG-SignPulse 监控命中',
        body: '命中关键词「{keyword}」\n来源：{chat_title} / {sender}\n内容：{text}',
        include_url: true,
      }
    case 'reply_message':
      return { ...base, text: '', quote_trigger: true }
    case 'ai_reply':
      return {
        ...base,
        prompt: '请用简洁中文总结该消息核心信息，若包含兑换码/链接请一并提取：',
        action: 'push',
        target_chat: 'me',
        quote_trigger: true,
      }
    case 'verify_group':
      return {
        ...base,
        target: '',
        verify_keywords: '',
        wait_timeout: 12,
        use_ai: true,
        ai_prompt: '',
        optional: true,
      }
    case 'join_chat':
      return {
        ...base,
        targets: '',
        auto_extract_from_reply: false,
        target: '',
        verify_button_text: '',
        resend_start_after_join: false,
        join_interval: '1-3',
        auto_verify_group: true,
        verify_timeout: 12,
        use_ai_verify: true,
        ignore_errors: true,
      }
    case 'check_result':
      return {
        ...base,
        target: '',
        success_keywords: '成功, 已签到',
        failure_keywords: '失败, 错误',
        extract_regex: '',
        save_as: '',
        wait_timeout: 8,
      }
    case 'http_request':
      return {
        ...base,
        method: 'POST',
        url: '',
        headers: '',
        body: '{"account": "{account}", "result": "{extracted}"}',
        timeout: 10,
        extract_path: '',
        save_as: 'http_value',
        expect_status: '2xx',
      }
    case 'start_bot':
      return { ...base, bot_url: '', wait_reply_seconds: 3 }
    case 'auto_join_required':
      return {
        ...base,
        target: '',
        verify_button_text: '',
        resend_start_after_join: true,
        auto_verify_group: true,
        verify_timeout: 12,
        use_ai_verify: true,
        join_interval: '1-3',
        wait_timeout: 10,
        max_joins: 10,
        ignore_errors: true,
      }
    case 'condition':
      return {
        ...base,
        operator: 'contains',
        keywords: '已签到, 已经签到',
        on_match: 'stop_success',
        target: '',
        true_step_id: '',
        false_step_id: '',
      }
    case 'switch_target':
      return {
        ...base,
        target: '',
        auto_start: false,
        wait_reply_seconds: 2,
      }
    case 'wait':
      return { ...base, seconds: '2' }
  }
}

const delayPresets = [
  { label: '无', value: '' },
  { label: '1s', value: '1' },
  { label: '2s', value: '2' },
  { label: '1-3s', value: '1-3' },
  { label: '3-5s', value: '3-5' },
]

const getNodeBox = (id: string) => {
  if (id === 'trigger') {
    return { x: triggerPos.value.x, y: triggerPos.value.y, w: TRIGGER_W, h: TRIGGER_H }
  }
  const n = nodes.value.find((item) => item.id === id)
  return { x: n?.x ?? 0, y: n?.y ?? 0, w: NODE_W, h: NODE_H }
}

const getOrderedNodes = (): WorkflowStep[] => {
  const byId = new Map(nodes.value.map((n) => [n.id, n]))
  const adj = new Map<string, string[]>()
  for (const e of edges.value) {
    const arr = adj.get(e.source) || []
    arr.push(e.target)
    adj.set(e.source, arr)
  }
  const ordered: WorkflowStep[] = []
  const visited = new Set<string>()
  const queue = [...(adj.get('trigger') || [])]
  while (queue.length > 0) {
    const id = queue.shift()!
    if (visited.has(id)) continue
    visited.add(id)
    const node = byId.get(id)
    if (node) ordered.push(node)
    for (const nextId of adj.get(id) || []) {
      if (!visited.has(nextId)) queue.push(nextId)
    }
  }
  for (const n of nodes.value) {
    if (!visited.has(n.id)) ordered.push(n)
  }
  return ordered
}

const orderedNodes = computed(() => getOrderedNodes())

const nodeStepIndex = computed(() => {
  const map: Record<string, number> = {}
  orderedNodes.value.forEach((n, idx) => {
    map[n.id] = idx + 1
  })
  return map
})

const effectiveTargetByNodeId = computed(() => {
  const map: Record<string, string> = {}
  let active = (targetBots.value[0] || targetBot.value || '').trim()
  for (const n of orderedNodes.value) {
    if (n.type === 'switch_target') {
      const next = (n.target || '').trim()
      if (next) active = next
      map[n.id] = active
    } else {
      map[n.id] = (n.target || '').trim() || active
    }
  }
  return map
})

const nodeTargetBadge = (node: WorkflowStep): string => {
  if (node.type === 'switch_target' || node.type === 'push_notify' || node.type === 'http_request' || node.type === 'wait') return ''
  const defaultStart = (targetBots.value[0] || targetBot.value || '').trim().toLowerCase()
  const eff = (effectiveTargetByNodeId.value[node.id] || '').trim()
  if (!eff) return ''
  const explicitOverride = Boolean((node.target || '').trim())
  if (!explicitOverride && eff.toLowerCase() === defaultStart) return ''
  return formatTargetChip(eff)
}

const showInspectTargetSelector = computed(() => {
  if (targetBots.value.length <= 1) return false
  if (!selectedNode.value) return false
  if ((selectedNode.value.target || '').trim()) return false
  const defaultPrimary = (targetBots.value[0] || '').trim().toLowerCase()
  const eff = (effectiveTargetByNodeId.value[selectedNode.value.id] || '').trim().toLowerCase()
  return !eff || eff === defaultPrimary
})

const fitView = () => {
  const el = canvasRef.value
  if (!el || el.clientWidth === 0) {
    pan.value = { x: 0, y: 0 }
    zoom.value = 1
    return
  }
  const boxes = [getNodeBox('trigger'), ...nodes.value.map((n) => getNodeBox(n.id))]
  const minX = Math.min(...boxes.map((b) => b.x))
  const maxX = Math.max(...boxes.map((b) => b.x + b.w)) + 84
  const minY = Math.min(...boxes.map((b) => b.y))
  const maxY = Math.max(...boxes.map((b) => b.y + b.h)) + 28
  const contentW = Math.max(200, maxX - minX)
  const contentH = Math.max(120, maxY - minY)
  const availW = Math.max(320, el.clientWidth - 48)
  const availH = Math.max(220, el.clientHeight - 104)
  const nextZoom = Math.max(0.6, Math.min(1, Number(Math.min(availW / contentW, availH / contentH).toFixed(2))))
  zoom.value = nextZoom
  pan.value = {
    x: Math.round(24 - minX * nextZoom),
    y: Math.round(Math.max(24, (availH - contentH * nextZoom) / 2) - minY * nextZoom),
  }
}

const autoLayout = () => {
  triggerPos.value = { x: 40, y: 140 }
  const ordered = getOrderedNodes()
  ordered.forEach((n, idx) => {
    n.x = 40 + (idx + 1) * COL_GAP
    n.y = 140
  })
  requestAnimationFrame(fitView)
}

const buildLinearEdges = (list: WorkflowStep[]): WorkflowEdge[] => {
  const res: WorkflowEdge[] = []
  let prev = 'trigger'
  for (const n of list) {
    res.push({ id: `e_${prev}_${n.id}`, source: prev, target: n.id })
    prev = n.id
  }
  return res
}

const rebuildOrderAndLayout = (list: WorkflowStep[]) => {
  nodes.value = list.map((n, idx) => ({
    ...n,
    x: 40 + (idx + 1) * COL_GAP,
    y: 140,
  }))
  edges.value = buildLinearEdges(nodes.value)
}

const initCanvas = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const res = await listAccounts(token)
    const list = res.accounts || []
    accounts.value = list.map((a) => a.name)
    const tagSet = new Set<string>()
    for (const a of list) {
      for (const tg of a.tags || []) {
        tagSet.add(tg)
      }
    }
    accountTags.value = Array.from(tagSet).sort()
  } catch {}

  if (props.workflow) {
    name.value = props.workflow.name || ''
    description.value = props.workflow.description || ''
    const initialTargets =
      Array.isArray(props.workflow.target_bots) && props.workflow.target_bots.length > 0
        ? [...props.workflow.target_bots]
        : props.workflow.target_bot
          ? [props.workflow.target_bot]
          : []
    targetBots.value = initialTargets
    targetBot.value = initialTargets[0] || ''
    targetBotInput.value = ''
    targetInterval.value = props.workflow.target_interval || '2-5'
    continueOnTargetError.value = props.workflow.continue_on_target_error !== false
    inspectTargetChoice.value = initialTargets[0] || ''
    autoStartTarget.value = Boolean(props.workflow.auto_start_target)
    accountInterval.value = props.workflow.account_interval || '2-5'
    triggerMode.value = props.workflow.trigger_mode || 'manual'
    category.value =
      props.workflow.category ||
      (triggerMode.value === 'monitor'
        ? 'monitor'
        : triggerMode.value === 'daily' || triggerMode.value === 'range'
          ? 'scheduled'
          : 'workflow')
    scheduleTime.value = props.workflow.schedule_time || '08:00'
    rangeStart.value = props.workflow.range_start || '08:00'
    rangeEnd.value = props.workflow.range_end || '09:30'
    dailyTimesText.value =
      Array.isArray(props.workflow.daily_times) && props.workflow.daily_times.length > 1
        ? props.workflow.daily_times.join(', ')
        : ''
    intervalMinutes.value = Number(props.workflow.interval_minutes || 60)
    scheduleQuietHours.value = props.workflow.quiet_hours || ''
    scheduleDays.value = Array.isArray(props.workflow.schedule_days) ? [...props.workflow.schedule_days] : []
    retryFailedAfterMinutes.value = Number(props.workflow.retry_failed_after_minutes || 0)
    maxConsecutiveFailures.value = Number(props.workflow.max_consecutive_failures || 0)
    webhookEnabled.value = Boolean(props.workflow.webhook_enabled)
    webhookSecret.value = props.workflow.webhook_secret || ''
    scheduleEnabled.value = props.workflow.enabled !== false
    monitorConfig.value = {
      listen_chats: props.workflow.monitor_config?.listen_chats || '',
      keywords: props.workflow.monitor_config?.keywords || '',
      exclude_keywords: props.workflow.monitor_config?.exclude_keywords || '',
      match_mode: props.workflow.monitor_config?.match_mode || 'contains',
      case_sensitive: Boolean(props.workflow.monitor_config?.case_sensitive),
      ignore_self: props.workflow.monitor_config?.ignore_self !== false,
      ignore_bots: Boolean(props.workflow.monitor_config?.ignore_bots),
      cooldown_seconds: props.workflow.monitor_config?.cooldown_seconds ?? 3,
      quiet_hours: props.workflow.monitor_config?.quiet_hours || '',
    }
    const accs = props.workflow.account_names || ['*']
    if (accs.includes('*')) {
      allAccountsMode.value = true
      selectedAccounts.value = [...accounts.value]
    } else {
      allAccountsMode.value = false
      selectedAccounts.value = accs.filter(
        (a) => accounts.value.includes(a) || a.toLowerCase().startsWith('@tag:')
      )
    }

    const cloned = (props.workflow.steps || []).map((s, idx) => ({
      ...s,
      delay_after: s.delay_after || '',
      retry_count: s.retry_count ?? 0,
      on_error: s.on_error || 'stop',
      x: s.x ?? 40 + (idx + 1) * COL_GAP,
      y: s.y ?? 140,
    }))
    nodes.value = cloned
    edges.value =
      props.workflow.edges && props.workflow.edges.length > 0
        ? props.workflow.edges.map((e) => ({ ...e }))
        : buildLinearEdges(cloned)
    selectedNodeId.value = window.innerWidth >= 1024 ? cloned[0]?.id || 'trigger' : null
  } else {
    const initCat: WorkflowCategory = props.initialCategory || 'workflow'
    category.value = initCat
    name.value = ''
    description.value = ''
    targetBots.value = []
    targetBot.value = ''
    targetBotInput.value = ''
    targetInterval.value = '2-5'
    continueOnTargetError.value = true
    inspectTargetChoice.value = ''
    autoStartTarget.value = false
    accountInterval.value = '2-5'
    triggerMode.value =
      initCat === 'monitor' ? 'monitor' : initCat === 'scheduled' ? 'daily' : 'manual'
    scheduleTime.value = '08:00'
    rangeStart.value = '08:00'
    rangeEnd.value = '09:30'
    dailyTimesText.value = ''
    intervalMinutes.value = 60
    scheduleQuietHours.value = ''
    scheduleDays.value = []
    retryFailedAfterMinutes.value = 0
    maxConsecutiveFailures.value = 0
    webhookEnabled.value = false
    webhookSecret.value = ''
    scheduleEnabled.value = true
    monitorConfig.value = {
      listen_chats: '',
      keywords: '',
      exclude_keywords: '',
      match_mode: 'contains',
      case_sensitive: false,
      ignore_self: true,
      ignore_bots: false,
      cooldown_seconds: 3,
      quiet_hours: '',
    }
    allAccountsMode.value = true
    selectedAccounts.value = [...accounts.value]
    nodes.value = []
    edges.value = []
    selectedNodeId.value = window.innerWidth >= 1024 ? 'trigger' : null
  }
  undoStack.value = []
  redoStack.value = []
  inspectResult.value = null
  monitorTestResult.value = null
  await nextTick()
  hydrating.value = false
  isDirty.value = Boolean(props.workflow && !props.workflow.id)
  requestAnimationFrame(fitView)
}

const handleEditorKeydown = (e: KeyboardEvent) => {
  const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase()
  const isTyping = tag === 'input' || tag === 'textarea' || tag === 'select'
  const mod = e.ctrlKey || e.metaKey
  const key = e.key.toLowerCase()

  if (mod && key === 's') {
    e.preventDefault()
    if (!saving.value) submit(false)
    return
  }
  if (mod && (key === 'y' || (key === 'z' && e.shiftKey)) && !isTyping) {
    if (redoStack.value.length > 0) {
      e.preventDefault()
      handleRedo()
    }
    return
  }
  if (mod && key === 'z' && !e.shiftKey && !isTyping) {
    if (undoStack.value.length > 0) {
      e.preventDefault()
      handleUndo()
    }
    return
  }
  if ((e.key === 'Delete' || e.key === 'Backspace') && !isTyping) {
    if (selectedNodeId.value && selectedNodeId.value !== 'trigger') {
      e.preventDefault()
      deleteNode(selectedNodeId.value)
    }
  }
}

watch(
  [
    name,
    description,
    targetBot,
    targetBots,
    targetInterval,
    continueOnTargetError,
    autoStartTarget,
    triggerMode,
    scheduleTime,
    dailyTimesText,
    rangeStart,
    rangeEnd,
    intervalMinutes,
    scheduleQuietHours,
    scheduleDays,
    retryFailedAfterMinutes,
    maxConsecutiveFailures,
    webhookEnabled,
    scheduleEnabled,
    monitorConfig,
    nodes,
    edges,
  ],
  () => {
    if (!hydrating.value) {
      isDirty.value = true
    }
  },
  { deep: true }
)

onMounted(() => {
  hydrating.value = true
  initCanvas()
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
  window.addEventListener('keydown', handleEditorKeydown)
})

onUnmounted(() => {
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  window.removeEventListener('keydown', handleEditorKeydown)
})

watch(
  () => props.workflow?.id,
  () => {
    initCanvas()
  }
)

// SVG Bézier helpers
const makeBezierPath = (x1: number, y1: number, x2: number, y2: number) => {
  const dx = Math.max(52, Math.abs(x2 - x1) * 0.45)
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
}

const renderedEdges = computed(() =>
  edges.value.map((e) => {
    const src = getNodeBox(e.source)
    const tgt = getNodeBox(e.target)
    const x1 = src.x + src.w
    const y1 = src.y + src.h / 2
    const x2 = tgt.x
    const y2 = tgt.y + tgt.h / 2
    return {
      ...e,
      x1,
      y1,
      x2,
      y2,
      midX: (x1 + x2) / 2,
      midY: (y1 + y2) / 2,
      path: makeBezierPath(x1, y1, x2, y2),
    }
  })
)

const leafNodeIds = computed(() => {
  const hasOut = new Set(edges.value.map((e) => e.source))
  const ids: string[] = []
  if (!hasOut.has('trigger')) ids.push('trigger')
  for (const n of nodes.value) {
    if (!hasOut.has(n.id)) ids.push(n.id)
  }
  return ids
})

const draftConnectionPath = computed(() => {
  if (!connectingFrom.value) return ''
  const src = getNodeBox(connectingFrom.value)
  return makeBezierPath(src.x + src.w, src.y + src.h / 2, connectCursor.value.x, connectCursor.value.y)
})

const selectedNode = computed(() => {
  if (!selectedNodeId.value || selectedNodeId.value === 'trigger') return null
  return nodes.value.find((n) => n.id === selectedNodeId.value) || null
})

const clientToWorld = (clientX: number, clientY: number) => {
  const rect = canvasRef.value?.getBoundingClientRect()
  if (!rect) return { x: 0, y: 0 }
  return {
    x: (clientX - rect.left - pan.value.x) / zoom.value,
    y: (clientY - rect.top - pan.value.y) / zoom.value,
  }
}

const startCanvasPan = (e: PointerEvent) => {
  pickerContext.value = null
  selectedNodeId.value = null
  isPanning.value = true
  panStartMouse.value = { x: e.clientX, y: e.clientY }
  panStartOffset.value = { ...pan.value }
}

const startNodeDrag = (id: string, e: PointerEvent) => {
  e.stopPropagation()
  pickerContext.value = null
  draggingNodeId.value = id
  didDragMove.value = false
  dragStartMouse.value = { x: e.clientX, y: e.clientY }
  const box = getNodeBox(id)
  dragStartPos.value = { x: box.x, y: box.y }
}

const startConnect = (sourceId: string, e: PointerEvent) => {
  e.stopPropagation()
  pickerContext.value = null
  connectingFrom.value = sourceId
  connectCursor.value = clientToWorld(e.clientX, e.clientY)
}

const onPointerMove = (e: PointerEvent) => {
  if (draggingNodeId.value) {
    const dx = (e.clientX - dragStartMouse.value.x) / zoom.value
    const dy = (e.clientY - dragStartMouse.value.y) / zoom.value
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
      didDragMove.value = true
    }
    const nx = Math.round(dragStartPos.value.x + dx)
    const ny = Math.round(dragStartPos.value.y + dy)
    if (draggingNodeId.value === 'trigger') {
      triggerPos.value = { x: nx, y: ny }
    } else {
      const target = nodes.value.find((n) => n.id === draggingNodeId.value)
      if (target) {
        target.x = nx
        target.y = ny
      }
    }
    return
  }

  if (isPanning.value) {
    pan.value = {
      x: panStartOffset.value.x + (e.clientX - panStartMouse.value.x),
      y: panStartOffset.value.y + (e.clientY - panStartMouse.value.y),
    }
    return
  }

  if (connectingFrom.value) {
    connectCursor.value = clientToWorld(e.clientX, e.clientY)
  }
}

const wouldCreateCycle = (src: string, tgt: string): boolean => {
  if (src === tgt) return true
  const adj = new Map<string, string[]>()
  for (const e of edges.value) {
    const list = adj.get(e.source) || []
    list.push(e.target)
    adj.set(e.source, list)
  }
  const visited = new Set<string>()
  const stack = [tgt]
  while (stack.length) {
    const cur = stack.pop()!
    if (cur === src) return true
    if (visited.has(cur)) continue
    visited.add(cur)
    for (const nxt of adj.get(cur) || []) stack.push(nxt)
  }
  return false
}

const finishConnectOnNode = (targetId: string) => {
  if (!connectingFrom.value || targetId === 'trigger') return
  const src = connectingFrom.value
  connectingFrom.value = null
  hoveredTargetId.value = null
  if (wouldCreateCycle(src, targetId)) return
  const exists = edges.value.some((e) => e.source === src && e.target === targetId)
  if (!exists) {
    edges.value.push({ id: `e_${src}_${targetId}_${Date.now().toString(36)}`, source: src, target: targetId })
  }
}

const onPointerUp = () => {
  if (draggingNodeId.value) {
    if (!didDragMove.value) {
      selectedNodeId.value = draggingNodeId.value
    }
    draggingNodeId.value = null
  }
  isPanning.value = false
  if (connectingFrom.value) {
    if (hoveredTargetId.value) {
      finishConnectOnNode(hoveredTargetId.value)
    } else {
      connectingFrom.value = null
    }
  }
}

const onWheel = (e: WheelEvent) => {
  if (!e.ctrlKey && !e.metaKey) return
  e.preventDefault()
  const delta = e.deltaY > 0 ? -0.1 : 0.1
  zoom.value = Math.max(0.5, Math.min(1.5, Number((zoom.value + delta).toFixed(2))))
}

// Append a node quickly from the bottom dock (both desktop & mobile)
const quickAppendStep = (type: WorkflowStepType) => {
  pushUndoSnapshot()
  pickerContext.value = null
  mobileInsertIndex.value = null
  const ordered = getOrderedNodes()
  const lastId = ordered.length > 0 ? ordered[ordered.length - 1].id : 'trigger'
  const src = getNodeBox(lastId)
  const created = createDefaultNode(type, src.x + COL_GAP, src.y)
  nodes.value.push(created)
  edges.value.push({ id: `e_${lastId}_${created.id}`, source: lastId, target: created.id })
  selectedNodeId.value = created.id
  requestAnimationFrame(fitView)
}

// Mobile insert at specific index
const mobileInsertAt = (index: number, type: WorkflowStepType) => {
  pushUndoSnapshot()
  const list = [...getOrderedNodes()]
  const created = createDefaultNode(type, 40 + (index + 1) * COL_GAP, 140)
  list.splice(index, 0, created)
  rebuildOrderAndLayout(list)
  mobileInsertIndex.value = null
  selectedNodeId.value = created.id
}

// Mobile reorder step up/down
const moveStepOrder = (index: number, delta: -1 | 1) => {
  pushUndoSnapshot()
  const list = [...getOrderedNodes()]
  const targetIdx = index + delta
  if (targetIdx < 0 || targetIdx >= list.length) return
  const [item] = list.splice(index, 1)
  list.splice(targetIdx, 0, item)
  rebuildOrderAndLayout(list)
}

const openAppendPicker = (sourceId: string, e: MouseEvent) => {
  e.stopPropagation()
  const box = getNodeBox(sourceId)
  pickerContext.value = {
    mode: 'append',
    sourceId,
    x: box.x + box.w + 52,
    y: Math.max(20, box.y - 40),
  }
}

const openInsertPicker = (edge: WorkflowEdge, midX: number, midY: number, e: MouseEvent) => {
  e.stopPropagation()
  pickerContext.value = {
    mode: 'insert',
    edgeId: edge.id,
    sourceId: edge.source,
    targetId: edge.target,
    x: midX - 10,
    y: midY + 14,
  }
}

const selectNodeTypeFromPicker = (type: WorkflowStepType) => {
  const ctx = pickerContext.value
  if (!ctx) return
  pickerContext.value = null
  pushUndoSnapshot()

  if (ctx.mode === 'append') {
    const src = getNodeBox(ctx.sourceId)
    const created = createDefaultNode(type, src.x + COL_GAP, src.y)
    nodes.value.push(created)
    edges.value.push({ id: `e_${ctx.sourceId}_${created.id}`, source: ctx.sourceId, target: created.id })
    selectedNodeId.value = created.id
  } else {
    const src = getNodeBox(ctx.sourceId)
    const created = createDefaultNode(type, src.x + COL_GAP, src.y)
    nodes.value.push(created)
    const downstream = new Set<string>()
    const queue = [ctx.targetId]
    while (queue.length) {
      const cur = queue.shift()!
      if (downstream.has(cur)) continue
      downstream.add(cur)
      for (const e of edges.value) {
        if (e.source === cur) queue.push(e.target)
      }
    }
    for (const n of nodes.value) {
      if (downstream.has(n.id)) {
        n.x = (n.x ?? 0) + COL_GAP
      }
    }
    edges.value = edges.value.filter((e) => e.id !== ctx.edgeId)
    edges.value.push(
      { id: `e_${ctx.sourceId}_${created.id}`, source: ctx.sourceId, target: created.id },
      { id: `e_${created.id}_${ctx.targetId}`, source: created.id, target: ctx.targetId }
    )
    selectedNodeId.value = created.id
  }
  requestAnimationFrame(fitView)
}

const removeEdge = (edgeId: string, e: MouseEvent) => {
  e.stopPropagation()
  pushUndoSnapshot()
  edges.value = edges.value.filter((ed) => ed.id !== edgeId)
}

const deleteNode = (nodeId: string) => {
  pushUndoSnapshot()
  const incoming = edges.value.filter((e) => e.target === nodeId)
  const outgoing = edges.value.filter((e) => e.source === nodeId)
  edges.value = edges.value.filter((e) => e.source !== nodeId && e.target !== nodeId)
  if (incoming.length === 1 && outgoing.length === 1) {
    const src = incoming[0].source
    const tgt = outgoing[0].target
    if (src !== tgt && !edges.value.some((e) => e.source === src && e.target === tgt)) {
      edges.value.push({ id: `e_${src}_${tgt}`, source: src, target: tgt })
    }
  }
  nodes.value = nodes.value.filter((n) => n.id !== nodeId)
  if (selectedNodeId.value === nodeId) {
    selectedNodeId.value = null
  }
}

const duplicateNode = (node: WorkflowStep) => {
  pushUndoSnapshot()
  const created: WorkflowStep = {
    ...node,
    id: makeId(),
    x: (node.x ?? 300) + 40,
    y: (node.y ?? 140) + 96,
  }
  nodes.value.push(created)
  selectedNodeId.value = created.id
}

const getNodeSummary = (node: WorkflowStep): { text: string; needsConfig: boolean } => {
  switch (node.type) {
    case 'start_bot': {
      const url = (node.bot_url || '').trim()
      if (!url) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const short = url.replace(/^https?:\/\/(t\.me|telegram\.me)\//i, '')
      return { text: short, needsConfig: false }
    }
    case 'auto_join_required': {
      const parts = [node.auto_verify_group !== false ? '自动加群 + 过验证' : '自动加群']
      if (node.verify_button_text?.trim()) parts.push(`点「${node.verify_button_text.trim()}」`)
      return { text: parts.join(' · '), needsConfig: false }
    }
    case 'join_chat': {
      const lines = (node.targets || '')
        .split(/[\r\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean)
      const autoMode = Boolean(node.auto_extract_from_reply)
      if (!autoMode && !lines.length) {
        return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      }
      const parts: string[] = []
      if (autoMode) parts.push('自动提取回复中的群')
      if (lines.length === 1) parts.push(lines[0].replace(/^https?:\/\/t\.me\//i, ''))
      else if (lines.length > 1) parts.push(`${lines.length} 个群/频道`)
      if (node.auto_verify_group !== false) parts.push('过验证')
      return { text: parts.join(' · '), needsConfig: false }
    }
    case 'verify_group': {
      return {
        text: node.use_ai !== false ? '按钮 / 算术 / AI / 小程序' : '按钮 / 算术 / 小程序',
        needsConfig: false,
      }
    }
    case 'click_button': {
      const btn = (node.button_text || '').trim()
      if (!btn) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      return { text: `点击「${btn}」`, needsConfig: false }
    }
    case 'send_message': {
      const txt = (node.text || '').trim()
      if (!txt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      return { text: txt, needsConfig: false }
    }
    case 'check_result': {
      const ok = (node.success_keywords || '').trim()
      const fail = (node.failure_keywords || '').trim()
      if (!ok && !fail) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      if (ok) return { text: `包含: ${ok}`, needsConfig: false }
      return { text: `不含: ${fail}`, needsConfig: false }
    }
    case 'forward_message': {
      const tgt = (node.target_chat || '').trim()
      if (!tgt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const modeLabel = node.mode === 'copy' ? '复制至' : '转发至'
      return { text: `${modeLabel} ${tgt === 'me' ? '收藏夹(me)' : tgt}`, needsConfig: false }
    }
    case 'push_notify': {
      const title = (node.title || '').trim() || '系统通知'
      return { text: `[${node.channel || 'default'}] ${title}`, needsConfig: false }
    }
    case 'reply_message': {
      const txt = (node.text || '').trim()
      if (!txt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      return { text: `${node.quote_trigger !== false ? '引用回复' : '跟发'}: ${txt}`, needsConfig: false }
    }
    case 'ai_reply': {
      const prompt = (node.prompt || '').trim()
      if (!prompt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const act = node.action === 'reply' ? '回复' : node.action === 'forward' ? '转发' : '推送'
      return { text: `AI ${act} · ${prompt}`, needsConfig: false }
    }
    case 'condition': {
      const kws = (node.keywords || '').trim()
      if (!kws) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const act = node.on_match === 'continue' ? '命中才继续' : '命中即跳过'
      return { text: `${act}: ${kws}`, needsConfig: false }
    }
    case 'switch_target': {
      const tgt = (node.target || '').trim()
      if (!tgt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const label = formatTargetChip(tgt)
      return { text: node.auto_start ? `切到 ${label} + /start` : `切到 ${label}`, needsConfig: false }
    }
    case 'http_request': {
      const u = (node.url || '').trim()
      if (!u) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const shortU = u.replace(/^https?:\/\//i, '').slice(0, 26)
      return { text: `${node.method || 'POST'} ${shortU}`, needsConfig: false }
    }
    case 'wait':
      return { text: `等 ${node.seconds || '2'} 秒`, needsConfig: false }
  }
}

const triggerTargetDisplay = computed(() => {
  if (triggerMode.value === 'monitor') {
    const kws = monitorConfig.value.keywords.trim()
    if (!kws) return locale.value === 'zh' ? '点击设置监控关键词' : 'Click to set monitor keywords'
    const first = kws.split(/[\n,，]+/).map((s) => s.trim()).filter(Boolean)
    return first.length > 1 ? `监控: ${first[0]} 等 ${first.length} 词` : `监控: ${first[0]}`
  }
  if (targetBots.value.length > 1) {
    const first = formatTargetChip(targetBots.value[0])
    return locale.value === 'zh'
      ? `${first} 等 ${targetBots.value.length} 个目标`
      : `${first} +${targetBots.value.length - 1} more`
  }
  const raw = (targetBots.value[0] || targetBotInput.value || targetBot.value || '').trim()
  if (!raw) return locale.value === 'zh' ? '点击设置目标机器人 / 群' : 'Click to set target bot/chat'
  return formatTargetChip(raw)
})

const triggerScheduleLabel = computed(() => {
  if (triggerMode.value === 'monitor') {
    return locale.value === 'zh' ? '实时监控' : 'Monitor'
  }
  if (triggerMode.value === 'interval') {
    const m = Math.max(5, Number(intervalMinutes.value || 60))
    return m >= 60 && m % 60 === 0
      ? (locale.value === 'zh' ? `每 ${m / 60} 小时` : `Every ${m / 60}h`)
      : (locale.value === 'zh' ? `每 ${m} 分钟` : `Every ${m}m`)
  }
  if (triggerMode.value === 'daily') {
    const extra = dailyTimesText.value.split(/[\n,，;；\s]+/).map((s) => s.trim()).filter(Boolean)
    return extra.length > 1
      ? `${t('workflows.trigger.badgeDaily')} ${extra[0]} (+${extra.length - 1})`
      : `${t('workflows.trigger.badgeDaily')} ${scheduleTime.value}`
  }
  if (triggerMode.value === 'range') {
    return `${rangeStart.value}-${rangeEnd.value} ${t('workflows.trigger.badgeRandom')}`
  }
  return t('workflows.trigger.badgeManual')
})

const triggerAccountSummary = computed(() => {
  if (allAccountsMode.value) return t('workflows.allAccounts')
  if (selectedAccounts.value.length === 0) return t('multiSelect.placeholder')
  if (selectedAccounts.value.length === 1) return selectedAccounts.value[0]
  return `${selectedAccounts.value.length} ${t('workflows.accountsCount')}`
})

const triggerIcon = computed(() => {
  if (triggerMode.value === 'monitor') return Radio
  if (triggerMode.value === 'daily') return Clock
  if (triggerMode.value === 'range') return Shuffle
  return Hand
})

const selectTriggerMode = (mode: WorkflowTriggerMode) => {
  triggerMode.value = mode
  if (mode === 'monitor') category.value = 'monitor'
  else if (mode === 'daily' || mode === 'range' || mode === 'interval') category.value = 'scheduled'
  else category.value = 'workflow'
}

const submit = async (runAfter: boolean, testAccounts?: string[]) => {
  showTestRunMenu.value = false
  errorMsg.value = ''
  // Auto-flush any target typed into the input box so beginners don't lose it if they forgot to press Enter
  if (triggerMode.value !== 'monitor' && targetBotInput.value.trim()) {
    addTargetBotsFromRaw()
  }
  syncTargetBotPrimary()
  const ordered = getOrderedNodes()
  if (ordered.length === 0) {
    errorMsg.value = t('workflows.noStepsWarning')
    return
  }

  if (triggerMode.value === 'monitor' && !monitorConfig.value.keywords.trim()) {
    errorMsg.value = locale.value === 'zh' ? '请先在左侧触发节点填写监控关键词' : 'Please set monitor keywords in Trigger node'
    selectedNodeId.value = 'trigger'
    return
  }

  // Pre-save health check: highlight and focus first incomplete enabled node
  for (let i = 0; i < ordered.length; i++) {
    const stepNode = ordered[i]
    if (stepNode.enabled === false) continue
    if (getNodeSummary(stepNode).needsConfig) {
      selectedNodeId.value = stepNode.id
      errorMsg.value =
        locale.value === 'zh'
          ? `第 ${i + 1} 步「${t(`workflows.step.${stepNode.type}`)}」还有必填项未填写，已为你自动定位`
          : `Step #${i + 1} (${t(`workflows.step.${stepNode.type}`)}) requires configuration`
      return
    }
  }

  if (!name.value.trim()) {
    if (triggerMode.value === 'monitor') {
      const firstKw = monitorConfig.value.keywords.split(/[\n,，]+/).map((s) => s.trim()).filter(Boolean)[0] || ''
      name.value = firstKw ? `监控_${firstKw.slice(0, 16)}` : `监控_${new Date().toLocaleTimeString('en-GB', { hour12: false })}`
    } else {
      const rawTarget = (targetBots.value[0] || targetBot.value || '').trim()
      if (rawTarget) {
        const cleaned = rawTarget.replace(/^https?:\/\/(t\.me|telegram\.me)\//i, '').split('?')[0].replace(/^@/, '')
        if (cleaned) {
          name.value =
            targetBots.value.length > 1
              ? `${cleaned} 等${targetBots.value.length}目标`
              : `${cleaned} 任务`
        } else {
          name.value = `任务_${new Date().toLocaleTimeString('en-GB', { hour12: false })}`
        }
      } else {
        name.value = `任务_${new Date().toLocaleTimeString('en-GB', { hour12: false })}`
      }
    }
  }

  const finalCategory: WorkflowCategory =
    triggerMode.value === 'monitor'
      ? 'monitor'
      : triggerMode.value === 'daily' || triggerMode.value === 'range'
        ? 'scheduled'
        : 'workflow'

  const token = localStorage.getItem('tg-signer-token') || ''
  const payload = {
    name: name.value.trim(),
    description: description.value.trim(),
    category: finalCategory,
    target_bot: targetBots.value[0] || '',
    target_bots: [...targetBots.value],
    target_interval: targetInterval.value.trim() || '2-5',
    continue_on_target_error: continueOnTargetError.value,
    auto_start_target: autoStartTarget.value,
    account_names: allAccountsMode.value ? ['*'] : selectedAccounts.value,
    account_interval: accountInterval.value.trim() || '2-5',
    trigger_mode: triggerMode.value,
    schedule_time: scheduleTime.value || '08:00',
    daily_times: dailyTimesText.value.trim()
      ? dailyTimesText.value.split(/[\n,，;；\s]+/).map((s) => s.trim()).filter(Boolean)
      : [scheduleTime.value || '08:00'],
    range_start: rangeStart.value || '08:00',
    range_end: rangeEnd.value || '09:30',
    interval_minutes: Math.max(5, Math.min(Number(intervalMinutes.value || 60), 1440)),
    quiet_hours: scheduleQuietHours.value.trim(),
    schedule_days: scheduleDays.value,
    retry_failed_after_minutes: retryFailedAfterMinutes.value,
    max_consecutive_failures: maxConsecutiveFailures.value,
    webhook_enabled: webhookEnabled.value,
    monitor_config: monitorConfig.value,
    enabled: scheduleEnabled.value,
    steps: ordered,
    edges: edges.value,
  }

  saving.value = true
  try {
    const isExisting = Boolean(props.workflow?.id)
    const saved = isExisting
      ? await updateWorkflow(token, props.workflow!.id, payload)
      : await createWorkflow(token, payload)
    isDirty.value = false
    toast.success(isExisting ? t('workflows.updated') : t('workflows.created'))
    emit('saved', saved, triggerMode.value === 'monitor' ? false : runAfter, testAccounts)
  } catch (e: any) {
    errorMsg.value = e.message || t('taskModal.saveFailed')
    toast.error(errorMsg.value)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="flex flex-col min-h-[calc(100vh-6rem)] md:h-[calc(100vh-5.5rem)] md:min-h-[560px] rounded-2xl tg-panel overflow-hidden">
    <!-- Top Slim Responsive Toolbar -->
    <div class="flex flex-wrap items-center justify-between gap-2 px-3 sm:px-4 py-2.5 border-b border-[var(--tg-border)] bg-[var(--tg-surface)] shrink-0">
      <div class="flex items-center gap-2 min-w-0 flex-1 basis-[200px]">
        <button
          type="button"
          @click="handleBack"
          class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors shrink-0"
        >
          <ArrowLeft class="w-3.5 h-3.5" />
          <span class="hidden sm:inline">{{ t('workflows.canvas.back') }}</span>
        </button>

        <div class="h-4 w-px bg-[var(--tg-border)] shrink-0"></div>

        <input
          v-model="name"
          :placeholder="t('workflows.namePlaceholder')"
          class="w-full min-w-[100px] sm:max-w-[260px] flex-1 h-8 px-2.5 rounded-xl text-sm font-semibold bg-transparent border border-transparent hover:border-[var(--tg-border)] focus:border-[#0088cc] dark:focus:border-[#5eb5f7] focus:bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none transition-colors"
        />
      </div>

      <div class="flex flex-wrap items-center justify-end gap-1.5 sm:gap-2 shrink-0 ml-auto max-w-full">
        <div v-if="undoStack.length > 0 || redoStack.length > 0" class="flex items-center gap-1">
          <button
            type="button"
            @click="handleUndo"
            :disabled="undoStack.length === 0"
            class="inline-flex items-center gap-1 h-8 sm:h-9 px-2 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors disabled:opacity-35"
            :title="locale === 'zh' ? '撤销 (Ctrl+Z)' : 'Undo (Ctrl+Z)'"
            :aria-label="locale === 'zh' ? '撤销' : 'Undo'"
          >
            <Undo2 class="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            @click="handleRedo"
            :disabled="redoStack.length === 0"
            class="inline-flex items-center gap-1 h-8 sm:h-9 px-2 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors disabled:opacity-35"
            :title="locale === 'zh' ? '重做 (Ctrl+Y)' : 'Redo (Ctrl+Y)'"
            :aria-label="locale === 'zh' ? '重做' : 'Redo'"
          >
            <Redo2 class="w-3.5 h-3.5" />
          </button>
        </div>

        <button
          type="button"
          @click="showMacrosModal = true"
          class="inline-flex items-center gap-1 h-8 sm:h-9 px-2.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
          :title="locale === 'zh' ? '插入或保存可复用动作宏（节点组）' : 'Insert or save reusable action macros'"
        >
          <Blocks class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
          <span class="hidden sm:inline">{{ locale === 'zh' ? '动作宏' : 'Macros' }}</span>
        </button>

        <button
          v-if="triggerMode !== 'monitor'"
          type="button"
          @click="showChatDrawer = true"
          class="inline-flex items-center gap-1 h-8 sm:h-9 px-2.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[#0088cc] dark:text-[#5eb5f7] hover:border-[#0088cc] transition-colors"
          :title="locale === 'zh' ? '侧边实时与目标机器人对话并一键录制节点' : 'Live chat with target bot and capture steps'"
        >
          <MessageSquare class="w-3.5 h-3.5" />
          <span class="hidden sm:inline">{{ locale === 'zh' ? '实时对话' : 'Live Chat' }}</span>
        </button>

        <button
          type="button"
          @click="autoLayout"
          class="hidden md:inline-flex items-center gap-1 h-9 px-2.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
          :title="t('workflows.canvas.autoLayout')"
        >
          <LayoutGrid class="w-3.5 h-3.5" />
          <span>{{ t('workflows.canvas.autoLayout') }}</span>
        </button>

        <button
          type="button"
          @click="submit(false)"
          :disabled="saving"
          class="inline-flex items-center gap-1 h-8 sm:h-9 px-3 rounded-xl text-xs font-medium border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors disabled:opacity-50"
        >
          <Save class="w-3.5 h-3.5" />
          <span>{{ saving ? t('workflows.saving') : t('common.save') }}</span>
        </button>

        <!-- Single-Account Safe Test Run Dropdown -->
        <div v-if="triggerMode !== 'monitor' && accounts.length > 0" class="relative">
          <button
            type="button"
            @click.stop="showTestRunMenu = !showTestRunMenu"
            :disabled="saving"
            class="inline-flex items-center gap-1 h-8 sm:h-9 px-2.5 rounded-xl text-xs font-medium border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors disabled:opacity-50"
            :title="locale === 'zh' ? '只用 1 个测试账号保存并试跑，不影响其他账号' : 'Save & test with a single account'"
          >
            <Play class="w-3 h-3" />
            <span class="hidden sm:inline">{{ locale === 'zh' ? '单号试跑' : 'Test 1' }}</span>
          </button>
          <div
            v-if="showTestRunMenu"
            class="absolute right-0 top-full mt-1.5 z-50 min-w-[168px] rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl py-1"
          >
            <div class="px-3 py-1 text-[10px] text-[var(--tg-muted)] border-b border-[var(--tg-border)]">
              {{ locale === 'zh' ? '选 1 个账号试跑' : 'Pick 1 account to test' }}
            </div>
            <div class="max-h-48 overflow-y-auto">
              <button
                v-for="acc in accounts"
                :key="acc"
                type="button"
                @click="submit(true, [acc])"
                class="w-full text-left px-3 py-1.5 text-xs font-mono text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] truncate"
              >
                {{ acc }}
              </button>
            </div>
          </div>
        </div>

        <button
          type="button"
          @click="submit(triggerMode !== 'monitor')"
          :disabled="saving"
          class="inline-flex items-center gap-1 sm:gap-1.5 h-8 sm:h-9 px-3 sm:px-4 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
        >
          <Radio v-if="triggerMode === 'monitor'" class="w-3.5 h-3.5" />
          <Play v-else class="w-3.5 h-3.5" />
          <span>{{ triggerMode === 'monitor' ? (locale === 'zh' ? '保存并启用监控' : 'Save & Monitor') : t('workflows.saveAndRun') }}</span>
        </button>
      </div>
    </div>

    <!-- Error Banner -->
    <div
      v-if="errorMsg"
      class="px-4 py-2 text-xs text-rose-600 dark:text-rose-400 bg-rose-50 dark:bg-rose-950/40 border-b border-rose-200 dark:border-rose-800/50 flex items-center justify-between"
    >
      <span>{{ errorMsg }}</span>
      <button type="button" @click="errorMsg = ''" :aria-label="locale === 'zh' ? '关闭错误提示' : 'Dismiss error'" class="text-rose-500 hover:text-rose-700">
        <X class="w-3.5 h-3.5" />
      </button>
    </div>

    <!-- Main Split: Canvas (Mobile Vertical / Desktop n8n) + Adaptive Inspector -->
    <div class="relative flex-1 flex flex-col md:flex-row overflow-hidden">
      <!-- ==================== MOBILE VERTICAL FLOW (< md) ==================== -->
      <div class="md:hidden flex-1 overflow-y-auto canvas-grid px-3 py-4 pb-6 flex flex-col items-center">
        <!-- Mobile Trigger Card -->
        <button
          type="button"
          @click="selectedNodeId = 'trigger'"
          class="w-full max-w-md text-left rounded-2xl bg-[#0088cc] dark:bg-[#2b5278] text-white border border-[#0077b5] dark:border-[#3c6d9c] p-3.5 shadow-sm flex items-center gap-3 transition-all"
          :class="selectedNodeId === 'trigger' ? 'ring-2 ring-[#5eb5f7]' : ''"
        >
          <div class="w-9 h-9 rounded-xl bg-white/15 text-white flex items-center justify-center shrink-0">
            <component :is="triggerIcon" class="w-4 h-4" />
          </div>
          <div class="min-w-0 flex-1">
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-semibold truncate">{{ triggerTargetDisplay }}</span>
              <span class="text-[10px] font-mono opacity-85 shrink-0">{{ triggerScheduleLabel }}</span>
            </div>
            <div class="text-[11px] opacity-80 font-mono truncate mt-0.5">
              {{ triggerAccountSummary }}{{ autoStartTarget ? ' · /start' : '' }}
            </div>
          </div>
        </button>

        <!-- Mobile Connected Steps -->
        <template v-for="(node, idx) in orderedNodes" :key="`m_${node.id}`">
          <!-- Vertical Wire + Insert (+) -->
          <div class="flex flex-col items-center my-0.5">
            <div class="w-px h-3.5 bg-[var(--tg-border-strong)]"></div>
            <button
              type="button"
              @click="mobileInsertIndex = mobileInsertIndex === idx ? null : idx"
              class="w-6 h-6 rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[#0088cc] hover:border-[#0088cc] flex items-center justify-center shadow-xs"
              :title="t('workflows.canvas.insertNode')"
            >
              <Plus class="w-3 h-3" />
            </button>
            <div class="w-px h-3.5 bg-[var(--tg-border-strong)]"></div>
          </div>

          <!-- Inline Insert Picker for Mobile -->
          <div
            v-if="mobileInsertIndex === idx"
            class="w-full max-w-md mb-2 p-2 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-lg grid grid-cols-2 gap-1.5"
          >
            <button
              v-for="item in nodePalette"
              :key="`mins_${idx}_${item.type}`"
              type="button"
              @click="mobileInsertAt(idx, item.type)"
              class="flex items-center gap-1.5 px-2.5 py-2 rounded-xl text-xs text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc]"
            >
              <component :is="item.icon" class="w-3.5 h-3.5 shrink-0 text-[#0088cc] dark:text-[#5eb5f7]" />
              <span class="truncate">{{ t(`workflows.step.${item.type}`) }}</span>
            </button>
          </div>

          <!-- Mobile Step Card -->
          <div class="w-full max-w-md">
            <div
              @click="selectedNodeId = node.id"
              class="relative rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] p-3 pl-4 flex items-center gap-3 shadow-xs active:scale-[0.99] transition-all cursor-pointer"
              :class="[
                selectedNodeId === node.id ? 'ring-2 ring-[#0088cc] dark:ring-[#5eb5f7] border-transparent' : '',
                !node.enabled ? 'opacity-50' : '',
              ]"
            >
              <div class="absolute left-0 top-2.5 bottom-2.5 w-1 rounded-r-full" :class="getMeta(node.type).colorBar"></div>

              <div class="w-9 h-9 flex items-center justify-center shrink-0" :class="getMeta(node.type).iconClass">
                <component :is="getMeta(node.type).icon" class="w-4 h-4" />
              </div>

              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-1.5">
                  <span class="text-[10px] font-mono text-[var(--tg-muted)]">#{{ idx + 1 }}</span>
                  <span class="text-xs font-medium text-[var(--tg-text)] truncate">
                    {{ t(`workflows.step.${node.type}`) }}
                  </span>
                  <span
                    class="w-1.5 h-1.5 rounded-full shrink-0"
                    :class="getNodeSummary(node).needsConfig ? 'bg-amber-500' : 'bg-emerald-500'"
                  ></span>
                  <span
                    v-if="nodeTargetBadge(node)"
                    class="px-1.5 py-0 rounded-md text-[9px] font-mono bg-[var(--tg-subtle)] text-[#0088cc] dark:text-[#5eb5f7] border border-[var(--tg-border)] truncate max-w-[90px]"
                    :title="effectiveTargetByNodeId[node.id]"
                  >
                    {{ nodeTargetBadge(node) }}
                  </span>
                </div>
                <div
                  class="text-[11px] truncate mt-0.5 font-mono"
                  :class="getNodeSummary(node).needsConfig ? 'text-amber-600 dark:text-amber-400' : 'text-[var(--tg-muted)]'"
                >
                  {{ getNodeSummary(node).text }}
                </div>
              </div>

              <!-- Quick Mobile Reorder & Delete -->
              <div @click.stop class="flex items-center gap-0.5 shrink-0">
                <button
                  type="button"
                  :disabled="idx === 0"
                  @click="moveStepOrder(idx, -1)"
                  :aria-label="locale === 'zh' ? '上移步骤' : 'Move step up'"
                  :title="locale === 'zh' ? '上移' : 'Move up'"
                  class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-25"
                >
                  <ArrowUp class="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  :disabled="idx === orderedNodes.length - 1"
                  @click="moveStepOrder(idx, 1)"
                  :aria-label="locale === 'zh' ? '下移步骤' : 'Move step down'"
                  :title="locale === 'zh' ? '下移' : 'Move down'"
                  class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-25"
                >
                  <ArrowDown class="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  @click="deleteNode(node.id)"
                  :aria-label="locale === 'zh' ? '删除步骤' : 'Delete step'"
                  :title="locale === 'zh' ? '删除' : 'Delete'"
                  class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-rose-500"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            <!-- Per-Step Delay Pill Directly Underneath Card -->
            <div class="flex justify-center mt-1">
              <button
                type="button"
                @click="selectedNodeId = node.id"
                class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-mono border transition-colors"
                :class="
                  node.delay_after
                    ? 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/30'
                    : 'bg-[var(--tg-surface)]/90 text-[var(--tg-muted)] border-dashed border-[var(--tg-border)] hover:text-[var(--tg-text)]'
                "
              >
                <Clock class="w-2.5 h-2.5" />
                <span>{{ node.delay_after ? `延迟 ${node.delay_after}s` : '+ 添加延迟' }}</span>
              </button>
            </div>
          </div>
        </template>

        <!-- Mobile Quick Starter Scenarios (shown only on empty canvas) -->
        <div
          v-if="orderedNodes.length === 0"
          class="w-full max-w-md mt-3 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] p-3 space-y-2"
        >
          <div class="text-[11px] font-medium text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '快捷起手式（点一下自动铺好节点）' : 'Quick Starters' }}
          </div>
          <div class="grid grid-cols-1 gap-1.5">
            <button
              v-for="sc in starterScenarios"
              :key="`m_sc_${sc.id}`"
              type="button"
              @click="applyStarterScenario(sc)"
              class="text-left p-2.5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc] transition-colors"
            >
              <div class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? sc.titleZh : sc.titleEn }}</div>
              <div class="text-[11px] text-[var(--tg-muted)] mt-0.5">{{ locale === 'zh' ? sc.descZh : sc.descEn }}</div>
            </button>
          </div>
        </div>

        <!-- Bottom Connector into Mobile Add Grid -->
        <div class="w-px h-5 bg-[var(--tg-border-strong)] my-1"></div>

        <div class="w-full max-w-md rounded-2xl bg-[var(--tg-surface)] border border-dashed border-[var(--tg-border)] p-3 space-y-2">
          <div class="text-[11px] font-medium text-[var(--tg-muted)] flex items-center gap-1">
            <Plus class="w-3.5 h-3.5" />
            <span>{{ t('workflows.addStep') }}</span>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <button
              v-for="item in nodePalette"
              :key="`m_add_${item.type}`"
              type="button"
              @click="quickAppendStep(item.type)"
              class="flex items-center gap-2 p-2.5 rounded-xl text-left bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc] transition-colors"
            >
              <div class="w-7 h-7 flex items-center justify-center shrink-0" :class="item.iconClass">
                <component :is="item.icon" class="w-3.5 h-3.5" />
              </div>
              <span class="text-xs font-medium text-[var(--tg-text)] truncate">
                {{ t(`workflows.step.${item.type}`) }}
              </span>
            </button>
          </div>
        </div>
      </div>

      <!-- ==================== DESKTOP N8N DOT-GRID CANVAS (md+) ==================== -->
      <div
        ref="canvasRef"
        @pointerdown="startCanvasPan"
        @wheel="onWheel"
        class="hidden md:block relative flex-1 overflow-hidden select-none canvas-grid"
        :class="isPanning ? 'cursor-grabbing' : 'cursor-grab'"
      >
        <!-- Transformed World Layer -->
        <div
          class="absolute inset-0 origin-top-left"
          :style="{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }"
        >
          <!-- SVG Wire Layer -->
          <svg class="absolute inset-0 overflow-visible pointer-events-none" width="1" height="1">
            <defs>
              <marker
                id="wf-arrow"
                viewBox="0 0 10 10"
                refX="8"
                refY="5"
                markerWidth="6"
                markerHeight="6"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.5 L 9 5 L 0 8.5 z" class="fill-gray-400 dark:fill-gray-600" />
              </marker>
            </defs>

            <g v-for="edge in renderedEdges" :key="edge.id">
              <path
                :d="edge.path"
                fill="none"
                stroke-width="2"
                class="stroke-gray-300 dark:stroke-gray-700"
                marker-end="url(#wf-arrow)"
              />
            </g>

            <g v-for="leafId in leafNodeIds" :key="`stub_${leafId}`">
              <line
                :x1="getNodeBox(leafId).x + getNodeBox(leafId).w"
                :y1="getNodeBox(leafId).y + getNodeBox(leafId).h / 2"
                :x2="getNodeBox(leafId).x + getNodeBox(leafId).w + 42"
                :y2="getNodeBox(leafId).y + getNodeBox(leafId).h / 2"
                stroke-width="1.5"
                stroke-dasharray="4 4"
                class="stroke-gray-300 dark:stroke-gray-700"
              />
            </g>

            <path
              v-if="connectingFrom"
              :d="draftConnectionPath"
              fill="none"
              stroke-width="2"
              stroke-dasharray="5 4"
              class="stroke-emerald-500"
            />
          </svg>

          <!-- Edge Midpoint Controls (+ Insert / × Disconnect) -->
          <div
            v-for="edge in renderedEdges"
            :key="`ctrl_${edge.id}`"
            class="absolute -translate-x-1/2 -translate-y-1/2 flex items-center gap-0.5 group z-10"
            :style="{ left: `${edge.midX}px`, top: `${edge.midY}px` }"
          >
            <button
              type="button"
              @pointerdown.stop
              @click="openInsertPicker(edge, edge.midX, edge.midY, $event)"
              class="w-5 h-5 flex items-center justify-center rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] hover:border-[#0088cc] shadow-xs transition-all"
              :title="t('workflows.canvas.insertNode')"
            >
              <Plus class="w-3 h-3" />
            </button>
            <button
              type="button"
              @pointerdown.stop
              @click="removeEdge(edge.id, $event)"
              class="w-4 h-4 hidden group-hover:flex items-center justify-center rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-rose-500 hover:border-rose-400 shadow-xs transition-all"
              :title="t('workflows.canvas.deleteEdge')"
            >
              <X class="w-2.5 h-2.5" />
            </button>
          </div>

          <!-- Trigger Start Node (Telegram Native Azure Card) -->
          <div
            @pointerdown="startNodeDrag('trigger', $event)"
            class="absolute rounded-2xl bg-[#0088cc] dark:bg-[#2b5278] text-white border border-[#0077b5] dark:border-[#3c6d9c] shadow-md hover:shadow-lg transition-shadow cursor-pointer flex items-center px-3.5 gap-3 z-20"
            :class="selectedNodeId === 'trigger' ? 'ring-2 ring-[#5eb5f7] ring-offset-2 ring-offset-[var(--tg-bg)]' : ''"
            :style="{
              left: `${triggerPos.x}px`,
              top: `${triggerPos.y}px`,
              width: `${TRIGGER_W}px`,
              height: `${TRIGGER_H}px`,
            }"
          >
            <div class="w-9 h-9 rounded-xl bg-white/15 text-white flex items-center justify-center shrink-0">
              <component :is="triggerIcon" class="w-4 h-4" />
            </div>
            <div class="min-w-0 flex-1">
              <div class="text-xs font-semibold tracking-wide truncate">{{ triggerTargetDisplay }}</div>
              <div class="text-[10px] opacity-85 font-mono truncate mt-0.5">
                {{ triggerScheduleLabel }} · {{ triggerAccountSummary }}
              </div>
            </div>
            <button
              type="button"
              @pointerdown="startConnect('trigger', $event)"
              class="absolute -right-2 top-1/2 -translate-y-1/2 w-4 h-4 rounded-full bg-white border-2 border-[#0088cc] dark:border-[#5eb5f7] hover:scale-125 transition-transform cursor-crosshair"
              title="拖拽连线"
            />
          </div>

          <!-- Task Nodes -->
          <div
            v-for="node in nodes"
            :key="node.id"
            @pointerdown="startNodeDrag(node.id, $event)"
            @pointerenter="connectingFrom && (hoveredTargetId = node.id)"
            @pointerleave="hoveredTargetId === node.id && (hoveredTargetId = null)"
            class="group absolute rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-sm hover:shadow-md transition-all cursor-pointer flex items-center pl-3.5 pr-3 gap-2.5 z-20"
            :class="[
              selectedNodeId === node.id ? 'ring-2 ring-[#0088cc] dark:ring-[#5eb5f7] border-transparent' : '',
              hoveredTargetId === node.id ? 'ring-2 ring-emerald-500' : '',
              !node.enabled ? 'opacity-50' : '',
            ]"
            :style="{
              left: `${node.x ?? 0}px`,
              top: `${node.y ?? 0}px`,
              width: `${NODE_W}px`,
              height: `${NODE_H}px`,
            }"
          >
            <div class="absolute left-0 top-2.5 bottom-2.5 w-1 rounded-r-full bg-[#0088cc] dark:bg-[#5eb5f7]"></div>

            <!-- Step Number Badge + Optional Switched Target Badge -->
            <div class="absolute -top-2.5 left-3 flex items-center gap-1">
              <span class="px-1.5 py-0 rounded-md text-[10px] font-mono font-semibold bg-[var(--tg-subtle)] text-[var(--tg-muted)] border border-[var(--tg-border)]">
                {{ nodeStepIndex[node.id] || '' }}
              </span>
              <span
                v-if="nodeTargetBadge(node)"
                class="px-1.5 py-0 rounded-md text-[9px] font-mono bg-[var(--tg-surface)] text-[#0088cc] dark:text-[#5eb5f7] border border-[var(--tg-border)] truncate max-w-[110px]"
                :title="effectiveTargetByNodeId[node.id]"
              >
                {{ nodeTargetBadge(node) }}
              </span>
            </div>

            <!-- Left Input Port -->
            <div
              class="absolute -left-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 rounded-full bg-[var(--tg-surface)] border-2 border-[var(--tg-border-strong)] transition-transform"
              :class="hoveredTargetId === node.id ? 'border-emerald-500 scale-125 bg-emerald-500/20' : ''"
            />

            <div class="w-9 h-9 rounded-xl flex items-center justify-center shrink-0 bg-[var(--tg-subtle)] text-[#0088cc] dark:text-[#5eb5f7] border border-[var(--tg-border)]">
              <component :is="getMeta(node.type).icon" class="w-4 h-4" />
            </div>

            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1.5">
                <span class="text-xs font-medium text-[var(--tg-text)] truncate">
                  {{ t(`workflows.step.${node.type}`) }}
                </span>
                <span
                  class="w-1.5 h-1.5 rounded-full shrink-0"
                  :class="getNodeSummary(node).needsConfig ? 'bg-amber-500' : 'bg-emerald-500'"
                ></span>
              </div>
              <div
                class="text-[11px] truncate mt-0.5 font-mono"
                :class="getNodeSummary(node).needsConfig ? 'text-amber-600 dark:text-amber-400' : 'text-[var(--tg-muted)]'"
              >
                {{ getNodeSummary(node).text }}
              </div>
            </div>

            <!-- Quick Hover Actions -->
            <div class="hidden group-hover:flex items-center gap-0.5 absolute -top-3 right-1.5 rounded-lg bg-[var(--tg-surface)] border border-[var(--tg-border)] px-1 py-0.5 shadow-sm">
              <button
                type="button"
                @pointerdown.stop
                @click.stop="node.enabled = !node.enabled"
                class="p-0.5 text-[var(--tg-muted)] hover:text-emerald-500"
                :title="node.enabled ? t('workflows.disableStep') : t('workflows.enableStep')"
              >
                <Power class="w-3 h-3" />
              </button>
              <button
                type="button"
                @pointerdown.stop
                @click.stop="deleteNode(node.id)"
                class="p-0.5 text-[var(--tg-muted)] hover:text-rose-500"
                :title="t('workflows.delete')"
              >
                <Trash2 class="w-3 h-3" />
              </button>
            </div>

            <!-- Per-Step Delay Badge Right Below Node -->
            <button
              type="button"
              @pointerdown.stop
              @click.stop="selectedNodeId = node.id"
              class="absolute -bottom-5 left-1/2 -translate-x-1/2 inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-mono border whitespace-nowrap transition-opacity"
              :class="
                node.delay_after
                  ? 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/30 opacity-100'
                  : 'bg-[var(--tg-surface)]/95 text-[var(--tg-muted)] border-dashed border-[var(--tg-border)] opacity-0 group-hover:opacity-100 hover:text-[var(--tg-text)]'
              "
            >
              <Clock class="w-2.5 h-2.5" />
              <span>{{ node.delay_after ? `延迟 ${node.delay_after}s` : '+ 延迟' }}</span>
            </button>

            <!-- Right Output Port -->
            <button
              type="button"
              @pointerdown="startConnect(node.id, $event)"
              class="absolute -right-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 rounded-full bg-[var(--tg-surface)] border-2 border-[#0088cc]/70 dark:border-[#5eb5f7]/70 hover:border-emerald-500 hover:bg-emerald-500 hover:scale-125 transition-all cursor-crosshair"
              title="拖拽连线到下一步"
            />
          </div>

          <!-- End-of-Chain Quick-Add (+) -->
          <button
            v-for="leafId in leafNodeIds"
            :key="`add_${leafId}`"
            type="button"
            @pointerdown.stop
            @click="openAppendPicker(leafId, $event)"
            class="absolute -translate-y-1/2 w-8 h-8 rounded-full flex items-center justify-center bg-[var(--tg-surface)] border border-dashed border-[var(--tg-border-strong)] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] hover:border-solid hover:border-[#0088cc] dark:hover:border-[#5eb5f7] shadow-xs transition-all z-20"
            :style="{
              left: `${getNodeBox(leafId).x + getNodeBox(leafId).w + 42}px`,
              top: `${getNodeBox(leafId).y + getNodeBox(leafId).h / 2}px`,
            }"
            :title="t('workflows.canvas.addNode')"
          >
            <Plus class="w-4 h-4" />
          </button>

          <!-- Floating Node Picker Popover -->
          <div
            v-if="pickerContext"
            @pointerdown.stop
            class="absolute z-40 w-72 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl py-1.5 overflow-hidden"
            :style="{ left: `${pickerContext.x}px`, top: `${pickerContext.y}px` }"
          >
            <div class="px-3 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--tg-muted)] border-b border-[var(--tg-border)]">
              {{ t('workflows.canvas.addNode') }}
            </div>
            <div class="max-h-72 overflow-y-auto">
              <button
                v-for="item in nodePalette"
                :key="item.type"
                type="button"
                @click="selectNodeTypeFromPicker(item.type)"
                class="w-full text-left px-3 py-2 flex items-start gap-2.5 hover:bg-[var(--tg-subtle)] transition-colors"
              >
                <div class="w-7 h-7 flex items-center justify-center shrink-0 mt-0.5" :class="item.iconClass">
                  <component :is="item.icon" class="w-3.5 h-3.5" />
                </div>
                <div class="min-w-0">
                  <div class="text-xs font-medium text-[var(--tg-text)]">
                    {{ t(`workflows.step.${item.type}`) }}
                  </div>
                  <div class="text-[10px] text-[var(--tg-muted)] leading-snug mt-0.5">
                    {{ locale === 'zh' ? item.hintZh : item.hintEn }}
                  </div>
                </div>
              </button>
            </div>
          </div>
        </div>

        <!-- Bottom Quick-Add Dock + Zoom -->
        <div
          @pointerdown.stop
          class="absolute bottom-3 left-3 right-3 z-30 flex flex-wrap items-center justify-between gap-2 pointer-events-none"
        >
          <div class="pointer-events-auto flex flex-wrap items-center gap-1.5 rounded-2xl bg-[var(--tg-surface)]/95 backdrop-blur-md border border-[var(--tg-border)] px-3 py-2 shadow-md">
            <span class="text-[11px] text-[var(--tg-muted)] mr-1">{{ t('workflows.addStep') }}:</span>
            <button
              v-for="item in nodePalette"
              :key="`dock_${item.type}`"
              type="button"
              @click="quickAppendStep(item.type)"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl text-[11px] text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors"
              :title="locale === 'zh' ? item.hintZh : item.hintEn"
            >
              <component :is="item.icon" class="w-3 h-3 text-[#0088cc] dark:text-[#5eb5f7]" />
              <span>{{ t(`workflows.step.${item.type}`) }}</span>
            </button>
          </div>

          <div class="pointer-events-auto flex items-center rounded-xl bg-[var(--tg-surface)]/95 backdrop-blur-md border border-[var(--tg-border)] shadow-sm text-xs">
            <button
              type="button"
              @click="zoom = Math.max(0.5, Number((zoom - 0.1).toFixed(2)))"
              class="p-1.5 text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
              :aria-label="locale === 'zh' ? '缩小画布' : 'Zoom out'"
              :title="locale === 'zh' ? '缩小画布' : 'Zoom out'"
            >
              <ZoomOut class="w-3.5 h-3.5" />
            </button>
            <span class="px-1.5 font-mono text-[11px] text-[var(--tg-muted)]">
              {{ Math.round(zoom * 100) }}%
            </span>
            <button
              type="button"
              @click="zoom = Math.min(1.5, Number((zoom + 0.1).toFixed(2)))"
              class="p-1.5 text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
              :aria-label="locale === 'zh' ? '放大画布' : 'Zoom in'"
              :title="locale === 'zh' ? '放大画布' : 'Zoom in'"
            >
              <ZoomIn class="w-3.5 h-3.5" />
            </button>
            <div class="w-px h-4 bg-[var(--tg-border)]"></div>
            <button
              type="button"
              @click="fitView"
              class="p-1.5 text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
              :aria-label="locale === 'zh' ? '自适应视图' : 'Reset view'"
              :title="locale === 'zh' ? '自适应视图' : 'Reset view'"
            >
              <Maximize2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <!-- Desktop Empty-Canvas Starter Scenarios Overlay -->
        <div
          v-if="nodes.length === 0"
          @pointerdown.stop
          class="absolute left-[308px] right-4 top-6 xl:top-1/2 xl:-translate-y-1/2 z-20 max-w-2xl rounded-2xl bg-[var(--tg-surface)]/95 backdrop-blur-md border border-[var(--tg-border)] shadow-md p-4 space-y-3"
        >
          <div class="flex items-center justify-between">
            <div>
              <div class="text-xs font-semibold text-[var(--tg-text)]">
                {{ locale === 'zh' ? '一句话生成 / 常用场景起手式' : 'Plain-Text Builder / Quick Starters' }}
              </div>
              <div class="text-[11px] text-[var(--tg-muted)] mt-0.5">
                {{ locale === 'zh' ? '用日常口语描述需求自动搭好节点，或点选下方常用流程' : 'Describe your task in plain language or pick a starter flow' }}
              </div>
            </div>
          </div>
          <div class="flex gap-2">
            <input
              v-model="canvasAiPrompt"
              @keydown.enter.prevent="runCanvasAiGenerate"
              :placeholder="locale === 'zh' ? '如：每天8点给 @bot1 和 @bot2 点签到并检查包含签到成功' : 'e.g. Daily 08:00 click check-in on @bot1 and @bot2'"
              class="flex-1 h-9 px-3 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
            <button
              type="button"
              @click="runCanvasAiGenerate"
              :disabled="canvasAiLoading || !canvasAiPrompt.trim()"
              class="inline-flex items-center gap-1.5 h-9 px-3.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-40 shrink-0"
            >
              <Loader2 v-if="canvasAiLoading" class="w-3.5 h-3.5 animate-spin" />
              <Sparkles v-else class="w-3.5 h-3.5" />
              <span>{{ canvasAiLoading ? (locale === 'zh' ? '生成中...' : 'Generating...') : (locale === 'zh' ? '一键生成' : 'Generate') }}</span>
            </button>
          </div>
          <div
            class="grid gap-2"
            :class="starterScenarios.length === 3 ? 'grid-cols-1 xl:grid-cols-3' : 'grid-cols-1 sm:grid-cols-2'"
          >
            <button
              v-for="sc in starterScenarios"
              :key="`d_sc_${sc.id}`"
              type="button"
              @click="applyStarterScenario(sc)"
              class="text-left p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors"
            >
              <div class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? sc.titleZh : sc.titleEn }}</div>
              <div class="text-[11px] text-[var(--tg-muted)] mt-1 leading-relaxed">{{ locale === 'zh' ? sc.descZh : sc.descEn }}</div>
            </button>
          </div>
        </div>
      </div>

      <!-- Mobile / Tablet Backdrop for Bottom-Sheet Inspector -->
      <div
        v-if="selectedNodeId"
        @click="selectedNodeId = null"
        class="fixed inset-0 bg-slate-900/40 backdrop-blur-[2px] z-40 lg:hidden"
      ></div>

      <!-- Adaptive Inspector: Bottom Sheet on < lg, Right Side Panel on lg+ -->
      <aside
        v-if="selectedNodeId"
        class="fixed inset-x-0 bottom-0 z-50 max-h-[82vh] rounded-t-2xl border-t shadow-2xl lg:static lg:inset-auto lg:z-30 lg:w-80 lg:max-h-none lg:rounded-none lg:border-t-0 lg:border-l lg:shadow-none shrink-0 border-[var(--tg-border)] bg-[var(--tg-surface)] flex flex-col overflow-hidden"
      >
        <!-- Mobile Drag Handle Indicator -->
        <div class="flex justify-center pt-2 pb-0.5 lg:hidden bg-[var(--tg-surface)]">
          <div class="w-10 h-1 rounded-full bg-[var(--tg-border)]"></div>
        </div>

        <!-- Trigger Node Inspector (Target Bot + Schedule + Accounts) -->
        <template v-if="selectedNodeId === 'trigger'">
          <div class="flex items-center justify-between px-4 h-12 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/60 shrink-0">
            <div class="flex items-center gap-2 min-w-0">
              <component :is="triggerIcon" class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7] shrink-0" />
              <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ t('workflows.trigger.title') }}</span>
            </div>
            <button
              type="button"
              @click="selectedNodeId = null"
              class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
              :aria-label="locale === 'zh' ? '关闭配置面板' : 'Close inspector'"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <div class="p-4 pb-8 space-y-4 overflow-y-auto flex-1 text-left">
            <!-- 4 Clean Trigger Mode Cards (Scheduled Daily / Scheduled Random / Monitor / Manual Workflow) -->
            <div class="space-y-1.5">
              <label class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '任务触发方式' : 'Trigger Type' }}</label>
              <div class="grid grid-cols-2 gap-1.5">
                <button
                  type="button"
                  @click="selectTriggerMode('daily')"
                  class="text-left p-2 rounded-xl border transition-colors flex items-center gap-2"
                  :class="
                    triggerMode === 'daily'
                      ? 'border-[#0088cc]/50 dark:border-[#5eb5f7]/50 bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                      : 'border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-[#0088cc]/40'
                  "
                >
                  <Clock class="w-3.5 h-3.5 shrink-0" />
                  <span class="text-xs font-medium truncate">{{ locale === 'zh' ? '每日定时' : 'Daily' }}</span>
                </button>
                <button
                  type="button"
                  @click="selectTriggerMode('range')"
                  class="text-left p-2 rounded-xl border transition-colors flex items-center gap-2"
                  :class="
                    triggerMode === 'range'
                      ? 'border-[#0088cc]/50 dark:border-[#5eb5f7]/50 bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                      : 'border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-[#0088cc]/40'
                  "
                >
                  <Shuffle class="w-3.5 h-3.5 shrink-0" />
                  <span class="text-xs font-medium truncate">{{ locale === 'zh' ? '随机时段' : 'Random' }}</span>
                </button>
                <button
                  type="button"
                  @click="selectTriggerMode('monitor')"
                  class="text-left p-2 rounded-xl border transition-colors flex items-center gap-2"
                  :class="
                    triggerMode === 'monitor'
                      ? 'border-[#0088cc]/50 dark:border-[#5eb5f7]/50 bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                      : 'border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-[#0088cc]/40'
                  "
                >
                  <Radio class="w-3.5 h-3.5 shrink-0" />
                  <span class="text-xs font-medium truncate">{{ locale === 'zh' ? '关键词监控' : 'Monitor' }}</span>
                </button>
                <button
                  type="button"
                  @click="selectTriggerMode('interval')"
                  class="text-left p-2 rounded-xl border transition-colors flex items-center gap-2"
                  :class="
                    triggerMode === 'interval'
                      ? 'border-[#0088cc]/50 dark:border-[#5eb5f7]/50 bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                      : 'border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-[#0088cc]/40'
                  "
                >
                  <RefreshCw class="w-3.5 h-3.5 shrink-0" />
                  <span class="text-xs font-medium truncate">{{ locale === 'zh' ? '间隔循环' : 'Interval' }}</span>
                </button>
                <button
                  type="button"
                  @click="selectTriggerMode('manual')"
                  class="text-left p-2 rounded-xl border transition-colors flex items-center gap-2"
                  :class="
                    triggerMode === 'manual'
                      ? 'border-[#0088cc]/50 dark:border-[#5eb5f7]/50 bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                      : 'border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-[#0088cc]/40'
                  "
                >
                  <Hand class="w-3.5 h-3.5 shrink-0" />
                  <span class="text-xs font-medium truncate">{{ locale === 'zh' ? '手动工作流' : 'Manual' }}</span>
                </button>
              </div>
            </div>

            <!-- Monitor Trigger Settings -->
            <template v-if="triggerMode === 'monitor'">
              <div class="space-y-3 pt-2 border-t border-[var(--tg-border)]">
                <div class="space-y-1.5">
                  <div class="flex items-center justify-between gap-2">
                    <label class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '监听群组 / 频道（选填）' : 'Listen Chats (Optional)' }}</label>
                    <button
                      type="button"
                      @click="openChatPicker('listen_chats', { multi: true, title: locale === 'zh' ? '选择要监听的群组/频道' : 'Pick Chats to Monitor' })"
                      class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] transition-colors"
                    >
                      <ListChecks class="w-3 h-3" />
                      <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
                    </button>
                  </div>
                  <textarea
                    v-model="monitorConfig.listen_chats"
                    rows="2"
                    :placeholder="locale === 'zh' ? '每行一个 @用户名、链接或 Chat ID；留空监听全部会话' : 'One @username, link or Chat ID per line; blank = all chats'"
                    class="w-full p-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  ></textarea>
                </div>

                <div class="space-y-1.5">
                  <label class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '触发关键词 / 正则' : 'Trigger Keywords / Regex' }}</label>
                  <textarea
                    v-model="monitorConfig.keywords"
                    rows="2"
                    :placeholder="locale === 'zh' ? '逗号或换行分隔，如：抽奖, 红包, 兑换码' : 'Comma or newline separated keywords'"
                    class="w-full p-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  ></textarea>
                  <div v-if="monitorConfig.match_mode === 'regex'" class="flex flex-wrap gap-1">
                    <button
                      v-for="rp in regexQuickPresets"
                      :key="`mon_rp_${rp.labelEn}`"
                      type="button"
                      @click="monitorConfig.keywords = rp.pattern"
                      class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                    >
                      {{ locale === 'zh' ? rp.labelZh : rp.labelEn }}
                    </button>
                  </div>
                </div>

                <div class="space-y-1.5">
                  <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '屏蔽关键词（选填）' : 'Exclude Keywords (Optional)' }}</label>
                  <input
                    v-model="monitorConfig.exclude_keywords"
                    :placeholder="locale === 'zh' ? '命中这些词时不触发，如：广告, 已结束' : 'Skip if contains any of these'"
                    class="w-full h-8 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>

                <div class="grid grid-cols-2 gap-2">
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '匹配模式' : 'Match Mode' }}</label>
                    <select
                      v-model="monitorConfig.match_mode"
                      class="w-full h-8 px-2 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    >
                      <option value="contains">{{ locale === 'zh' ? '包含匹配' : 'Contains' }}</option>
                      <option value="exact">{{ locale === 'zh' ? '精确匹配' : 'Exact' }}</option>
                      <option value="regex">{{ locale === 'zh' ? '正则匹配' : 'Regex' }}</option>
                    </select>
                  </div>
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '冷却时间 (秒)' : 'Cooldown (s)' }}</label>
                    <input
                      v-model.number="monitorConfig.cooldown_seconds"
                      type="number"
                      min="0"
                      max="3600"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                </div>

                <div class="space-y-1">
                  <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '免打扰时段（选填，留空全天）' : 'Quiet Hours (optional)' }}</label>
                  <input
                    v-model="monitorConfig.quiet_hours"
                    placeholder="00:00-07:00"
                    class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>

                <div class="flex flex-wrap gap-x-4 gap-y-2 text-xs text-[var(--tg-text)]">
                  <label class="flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" v-model="monitorConfig.ignore_self" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ locale === 'zh' ? '忽略自己消息' : 'Ignore self' }}</span>
                  </label>
                  <label class="flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" v-model="monitorConfig.ignore_bots" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ locale === 'zh' ? '忽略机器人' : 'Ignore bots' }}</span>
                  </label>
                  <label class="flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" v-model="monitorConfig.case_sensitive" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ locale === 'zh' ? '区分大小写' : 'Case sensitive' }}</span>
                  </label>
                </div>

                <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none pt-1">
                  <input type="checkbox" v-model="scheduleEnabled" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                  <span>{{ locale === 'zh' ? '启用实时监控' : 'Enable live monitoring' }}</span>
                </label>

                <!-- Live Monitor Rule Tester (No Save Required) -->
                <div class="pt-2.5 border-t border-[var(--tg-border)] space-y-2">
                  <div class="text-[11px] font-medium text-[var(--tg-muted)]">
                    {{ locale === 'zh' ? '即时测试规则（无需先保存）' : 'Test Rule Live' }}
                  </div>
                  <div class="flex gap-1.5">
                    <input
                      v-model="monitorSampleText"
                      @keydown.enter="runMonitorPreviewTest"
                      :placeholder="locale === 'zh' ? '粘贴一段群消息试试能否命中...' : 'Paste sample message...'"
                      class="flex-1 h-8 px-2.5 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                    <button
                      type="button"
                      @click="runMonitorPreviewTest"
                      :disabled="monitorTestLoading"
                      class="h-8 px-3 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] shrink-0 disabled:opacity-40 transition-colors"
                    >
                      {{ monitorTestLoading ? '...' : (locale === 'zh' ? '测试' : 'Test') }}
                    </button>
                  </div>
                  <div
                    v-if="monitorTestResult"
                    class="p-2.5 rounded-xl text-[11px] border font-mono"
                    :class="
                      monitorTestResult.matched
                        ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-700 dark:text-emerald-300'
                        : 'bg-[var(--tg-subtle)] border-[var(--tg-border)] text-[var(--tg-muted)]'
                    "
                  >
                    <div v-if="monitorTestResult.matched">
                      ✓ {{ locale === 'zh' ? '命中' : 'Matched' }} · keyword={{ monitorTestResult.match_info?.keyword }} · group1={{ monitorTestResult.match_info?.group1 }}
                    </div>
                    <div v-else>
                      × {{ locale === 'zh' ? '未命中当前规则（或被屏蔽词过滤）' : 'Not matched' }}
                    </div>
                  </div>
                </div>
              </div>
            </template>

            <!-- Scheduled / Manual Target Bots (Single or Multi-Target Batch) & Time Pickers -->
            <template v-else>
              <div class="space-y-2 pt-2 border-t border-[var(--tg-border)]">
                <div class="flex items-center justify-between gap-2">
                  <label class="text-xs font-medium text-[var(--tg-text)]">
                    {{ locale === 'zh' ? '目标机器人 / 群组（支持多个）' : 'Target Bots / Chats (Multi)' }}
                  </label>
                  <button
                    type="button"
                    @click="openChatPicker('targetBots', { multi: true, allowMe: true, title: locale === 'zh' ? '选择目标机器人 / 群组（可多选）' : 'Pick Target Bots / Chats' })"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] shrink-0 transition-colors"
                  >
                    <ListChecks class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '选会话(可多选)' : 'Pick Multi' }}</span>
                  </button>
                </div>

                <!-- Added Target Chips -->
                <div v-if="targetBots.length > 0" class="flex flex-wrap gap-1.5">
                  <span
                    v-for="(tb, tbIdx) in targetBots"
                    :key="`tb_${tbIdx}_${tb}`"
                    class="inline-flex items-center gap-1 max-w-full px-2.5 py-1 rounded-full text-[11px] font-mono bg-[var(--tg-subtle)] text-[var(--tg-text)] border border-[var(--tg-border)]"
                    :title="tb"
                  >
                    <span class="text-[10px] text-[var(--tg-muted)]">{{ tbIdx + 1 }}.</span>
                    <span class="truncate max-w-[165px]">{{ formatTargetChip(tb) }}</span>
                    <button
                      type="button"
                      @click="removeTargetBot(tbIdx)"
                      class="text-[var(--tg-muted)] hover:text-rose-500 shrink-0"
                      :aria-label="locale === 'zh' ? '移除目标' : 'Remove target'"
                    >
                      <X class="w-3 h-3" />
                    </button>
                  </span>
                </div>

                <!-- Quick Add Input (Enter or Button or Multi-line Paste) -->
                <div class="flex gap-1.5">
                  <input
                    v-model="targetBotInput"
                    @keydown.enter.prevent="addTargetBotsFromRaw()"
                    @paste="handleTargetInputPaste"
                    :placeholder="locale === 'zh' ? '输入 @bot / t.me链接 / 群ID，回车添加' : 'Enter @bot / t.me link / ID, Enter to add'"
                    class="flex-1 min-w-0 h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                  <button
                    type="button"
                    @click="addTargetBotsFromRaw()"
                    :disabled="!targetBotInput.trim()"
                    class="h-9 px-3 rounded-xl text-xs font-medium border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] shrink-0 disabled:opacity-40 transition-colors"
                  >
                    {{ locale === 'zh' ? '添加' : 'Add' }}
                  </button>
                </div>

                <p class="text-[10px] text-[var(--tg-muted)] leading-relaxed">
                  {{ locale === 'zh' ? '填 1 个即单目标执行；填多个将自动依次执行同一套步骤（也可粘贴多行批量添加）。若各群步骤不同，请在画布中加「切换目标」节点。' : 'Add 1 for single target, or multiple to run the same steps across all targets sequentially. For different steps per bot, add a Switch Target node.' }}
                </p>

                <!-- Multi-target batch options (only shown when >1 targets are configured) -->
                <div
                  v-if="targetBots.length > 1"
                  class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] space-y-2"
                >
                  <div class="text-[11px] font-medium text-[var(--tg-text)]">
                    {{ locale === 'zh' ? `批量轮询模式：依次对以上 ${targetBots.length} 个目标执行画布步骤` : `Batch mode: run canvas steps for all ${targetBots.length} targets` }}
                  </div>
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标间随机间隔 (秒)' : 'Delay Between Targets (s)' }}</label>
                    <input
                      v-model="targetInterval"
                      placeholder="2-5"
                      class="w-full h-8 px-2.5 rounded-xl text-xs font-mono border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
                    <input type="checkbox" v-model="continueOnTargetError" class="mt-0.5 accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span class="leading-snug">{{ locale === 'zh' ? '某个目标失败时，继续执行下一个目标' : 'Continue next target if one fails' }}</span>
                  </label>
                </div>

                <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none pt-0.5">
                  <input type="checkbox" v-model="autoStartTarget" class="mt-0.5 accent-[#0088cc] dark:accent-[#5eb5f7]" />
                  <span class="leading-snug">{{ t('workflows.autoStartTarget') }}</span>
                </label>
              </div>

              <!-- Quick Time Presets & Interval Settings -->
              <div v-if="triggerMode === 'interval'" class="space-y-2.5">
                <div class="grid grid-cols-2 gap-2">
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '循环间隔 (分钟, 5-1440)' : 'Interval (min)' }}</label>
                    <input
                      v-model.number="intervalMinutes"
                      type="number"
                      min="5"
                      max="1440"
                      class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '免打扰时段 (选填)' : 'Quiet Hours' }}</label>
                    <input
                      v-model="scheduleQuietHours"
                      placeholder="00:00-07:00"
                      class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                </div>
                <div class="flex flex-wrap gap-1">
                  <button
                    v-for="mPreset in [30, 60, 120, 240, 360]"
                    :key="`iv_${mPreset}`"
                    type="button"
                    @click="intervalMinutes = mPreset"
                    class="px-2 py-0.5 rounded-lg text-[10px] font-mono border transition-colors"
                    :class="
                      intervalMinutes === mPreset
                        ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/50'
                        : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc]/40'
                    "
                  >
                    {{ mPreset >= 60 ? `${mPreset / 60}h` : `${mPreset}m` }}
                  </button>
                </div>
              </div>

              <div v-if="triggerMode === 'daily' || triggerMode === 'range'" class="space-y-2">
                <div class="space-y-1">
                  <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '常用时间预设' : 'Quick Time Presets' }}</div>
                  <div class="flex flex-wrap gap-1">
                    <button
                      v-for="tp in timeQuickPresets"
                      :key="tp.label"
                      type="button"
                      @click="applyTimePreset(tp)"
                      class="px-1.5 py-0.5 text-[10px] font-mono border transition-colors"
                      :class="
                        (tp.mode === 'daily' && triggerMode === 'daily' && scheduleTime === tp.time) ||
                        (tp.mode === 'range' && triggerMode === 'range' && rangeStart === tp.start && rangeEnd === tp.end)
                          ? 'rounded-lg bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/50'
                          : 'rounded-lg border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc]/40'
                      "
                    >
                      {{ tp.label }}
                    </button>
                  </div>
                </div>

                <div v-if="triggerMode === 'daily'" class="space-y-2">
                  <div class="space-y-1">
                    <label class="text-xs text-[var(--tg-muted)]">{{ t('workflows.trigger.time') }}</label>
                    <input
                      v-model="scheduleTime"
                      type="time"
                      class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '每日多时段（选填，逗号分隔，如 08:00, 12:30, 21:00）' : 'Multiple Daily Slots (optional)' }}</label>
                    <input
                      v-model="dailyTimesText"
                      placeholder="08:00, 12:30, 21:00"
                      class="w-full h-8 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                </div>

                <div v-else class="grid grid-cols-2 gap-2.5">
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.trigger.startTime') }}</label>
                    <input
                      v-model="rangeStart"
                      type="time"
                      class="w-full h-9 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.trigger.endTime') }}</label>
                    <input
                      v-model="rangeEnd"
                      type="time"
                      class="w-full h-9 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                </div>

                <!-- Weekday Selector -->
                <div class="space-y-1">
                  <div class="flex items-center justify-between text-[11px] text-[var(--tg-muted)]">
                    <span>{{ locale === 'zh' ? '执行周期（不选=每天）' : 'Weekdays (none = daily)' }}</span>
                    <button
                      v-if="scheduleDays.length > 0"
                      type="button"
                      @click="scheduleDays = []"
                      class="underline hover:text-[var(--tg-text)]"
                    >
                      {{ locale === 'zh' ? '恢复每天' : 'Reset daily' }}
                    </button>
                    <span v-else class="text-[10px] text-[var(--tg-muted)] font-mono">
                      {{ locale === 'zh' ? '当前: 每天' : 'Daily' }}
                    </span>
                  </div>
                  <div class="grid grid-cols-7 gap-1">
                    <button
                      v-for="wd in weekdayOptions"
                      :key="wd.id"
                      type="button"
                      @click="toggleScheduleDay(wd.id)"
                      class="h-7 text-[11px] border transition-colors"
                      :class="
                        scheduleDays.includes(wd.id)
                          ? 'rounded-lg bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/50 font-medium'
                          : scheduleDays.length === 0
                            ? 'rounded-lg bg-[var(--tg-surface)] text-[var(--tg-text)] border-[var(--tg-border)] hover:border-[#0088cc]/40'
                            : 'rounded-lg bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:border-[#0088cc]/40'
                      "
                    >
                      {{ locale === 'zh' ? wd.zh : wd.en }}
                    </button>
                  </div>
                </div>

                <div v-if="nextRunPreview" class="text-[11px] font-mono text-[var(--tg-muted)]">
                  {{ locale === 'zh' ? `下次预计执行：${nextRunPreview}` : `Next run: ${nextRunPreview}` }}
                </div>

                <div class="space-y-1 pt-1">
                  <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '定时失败自动补跑（仅补跑失败账号 1 次）' : 'Auto-retry failed accounts once' }}</label>
                  <select
                    v-model.number="retryFailedAfterMinutes"
                    class="w-full h-8 px-2 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  >
                    <option :value="0">{{ locale === 'zh' ? '关闭自动补跑' : 'Off' }}</option>
                    <option :value="10">{{ locale === 'zh' ? '10 分钟后补跑 1 次' : 'Retry after 10 min' }}</option>
                    <option :value="15">{{ locale === 'zh' ? '15 分钟后补跑 1 次' : 'Retry after 15 min' }}</option>
                    <option :value="30">{{ locale === 'zh' ? '30 分钟后补跑 1 次' : 'Retry after 30 min' }}</option>
                  </select>
                </div>

                <div class="space-y-1 pt-1">
                  <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '连续失败自动熔断暂停（防风控）' : 'Circuit Breaker (Auto-Pause)' }}</label>
                  <select
                    v-model.number="maxConsecutiveFailures"
                    class="w-full h-8 px-2 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  >
                    <option :value="0">{{ locale === 'zh' ? '关闭熔断' : 'Off' }}</option>
                    <option :value="2">{{ locale === 'zh' ? '连续失败 2 次自动暂停' : 'Auto-pause after 2 fails' }}</option>
                    <option :value="3">{{ locale === 'zh' ? '连续失败 3 次自动暂停' : 'Auto-pause after 3 fails' }}</option>
                    <option :value="5">{{ locale === 'zh' ? '连续失败 5 次自动暂停' : 'Auto-pause after 5 fails' }}</option>
                  </select>
                </div>
              </div>

              <label
                v-if="triggerMode !== 'manual'"
                class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none"
              >
                <input type="checkbox" v-model="scheduleEnabled" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span>{{ t('workflows.trigger.enabled') }}</span>
              </label>
            </template>

            <!-- Account Selection -->
            <div class="space-y-1.5 pt-2 border-t border-[var(--tg-border)]">
              <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.linkedAccounts') }}</label>
              <MultiSelect
                v-model="selectedAccounts"
                :options="accountOptions"
                :allMode="allAccountsMode"
                @update:allMode="allAccountsMode = $event"
              />
            </div>

            <details class="pt-2 border-t border-[var(--tg-border)]">
              <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
              <div class="mt-3 space-y-3">
                <div class="space-y-1">
                  <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.accountInterval') }}</label>
                  <input
                    v-model="accountInterval"
                    :placeholder="t('workflows.accountIntervalPlaceholder')"
                    class="w-full h-8 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>
                <div class="space-y-1">
                  <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.description') }}</label>
                  <textarea
                    v-model="description"
                    rows="2"
                    :placeholder="t('workflows.descriptionPlaceholder')"
                    class="w-full p-2 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  ></textarea>
                </div>

                <!-- Inbound Signed Webhook Trigger -->
                <div class="pt-2 border-t border-[var(--tg-border)] space-y-2">
                  <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
                    <input type="checkbox" v-model="webhookEnabled" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ locale === 'zh' ? '开启外部 Webhook 触发链接' : 'Enable Inbound Webhook Trigger' }}</span>
                  </label>
                  <div v-if="webhookEnabled && webhookTriggerUrl" class="space-y-1.5">
                    <input
                      :value="webhookTriggerUrl"
                      readonly
                      class="w-full h-8 px-2 text-[11px] font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] outline-none"
                    />
                    <div class="flex items-center gap-1.5">
                      <button
                        type="button"
                        @click="handleCopyWebhookUrl"
                        class="flex-1 h-7 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
                      >
                        {{ locale === 'zh' ? '复制 POST 地址' : 'Copy POST URL' }}
                      </button>
                      <button
                        type="button"
                        @click="handleRotateWebhookSecret"
                        :disabled="rotatingWebhook"
                        class="h-7 px-2.5 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-muted)] hover:text-amber-600 hover:border-amber-500/40 disabled:opacity-50 transition-colors"
                      >
                        {{ rotatingWebhook ? '...' : (locale === 'zh' ? '轮换密钥' : 'Rotate') }}
                      </button>
                    </div>
                  </div>
                  <p v-else-if="webhookEnabled" class="text-[10px] text-[var(--tg-muted)]">
                    {{ locale === 'zh' ? '保存工作流后自动生成高强度签名 Webhook 地址，支持 POST JSON 传入 {webhook.键名}。' : 'Save workflow to generate signed webhook URL.' }}
                  </p>
                </div>
              </div>
            </details>
          </div>
        </template>

        <!-- Step Node Inspector -->
        <template v-else-if="selectedNode">
          <div class="flex items-center justify-between px-4 h-12 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 shrink-0">
            <div class="flex items-center gap-2 min-w-0">
              <component :is="getMeta(selectedNode.type).icon" class="w-4 h-4 shrink-0 text-[var(--tg-text)]" />
              <span class="text-xs font-semibold text-[var(--tg-text)] truncate">
                {{ t(`workflows.step.${selectedNode.type}`) }}
              </span>
            </div>
            <div class="flex items-center gap-1 shrink-0">
              <button
                type="button"
                @click="duplicateNode(selectedNode)"
                class="p-1 text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
                :title="t('workflows.duplicate')"
              >
                <Copy class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                @click="deleteNode(selectedNode.id)"
                class="p-1 text-[var(--tg-muted)] hover:text-rose-500"
                :title="t('workflows.delete')"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                @click="selectedNodeId = null"
                class="p-1 text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
                :aria-label="locale === 'zh' ? '关闭配置面板' : 'Close inspector'"
              >
                <X class="w-4 h-4" />
              </button>
            </div>
          </div>

          <div class="p-4 pb-8 space-y-4 overflow-y-auto flex-1 text-left">
            <!-- 1. click_button -->
            <template v-if="selectedNode.type === 'click_button'">
              <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">
                {{ locale === 'zh' ? '填按钮上的几个字即可，带表情符号也能自动认出并点击；支持内联按钮、回复键盘与小程序按钮。' : 'Enter a few words from the button text; emojis are ignored automatically.' }}
              </p>
              <div class="space-y-1.5">
                <div class="flex flex-wrap items-center justify-between gap-1.5">
                  <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.buttonText') }}</label>
                  <div class="flex items-center gap-1 ml-auto">
                    <select
                      v-if="showInspectTargetSelector"
                      v-model="inspectTargetChoice"
                      class="h-6 max-w-[108px] px-1.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                      :title="locale === 'zh' ? '选择要读取哪个目标的按钮' : 'Target to inspect'"
                    >
                      <option v-for="tb in targetBots" :key="`icb_${tb}`" :value="tb">{{ formatTargetChip(tb) }}</option>
                    </select>
                    <button
                      type="button"
                      @click="handleInspectTarget"
                      :disabled="inspectLoading"
                      class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[#0088cc] dark:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-subtle)] disabled:opacity-50 shrink-0 transition-colors"
                    >
                      <Loader2 v-if="inspectLoading" class="w-3 h-3 animate-spin" />
                      <Eye v-else class="w-3 h-3" />
                      <span>{{ locale === 'zh' ? '读取最新按钮' : 'Inspect Buttons' }}</span>
                    </button>
                  </div>
                </div>
                <input
                  v-model="selectedNode.button_text"
                  :placeholder="t('workflows.field.buttonTextPlaceholder')"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
                <div v-if="inspectResult" class="p-2.5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] space-y-1.5">
                  <div class="flex items-center justify-between text-[10px] text-[var(--tg-muted)]">
                    <span>{{ locale === 'zh' ? `点选填入按钮（${inspectResult.chat_title || inspectResult.username || inspectResult.chat_id}）` : `Pick button (${inspectResult.chat_title || inspectResult.username || inspectResult.chat_id})` }}</span>
                    <button type="button" @click="inspectResult = null" :aria-label="locale === 'zh' ? '关闭预览' : 'Close preview'" class="hover:text-[var(--tg-text)]">
                      <X class="w-3 h-3" />
                    </button>
                  </div>
                  <div v-if="inspectResult.buttons.length" class="flex flex-wrap gap-1">
                    <button
                      v-for="btn in inspectResult.buttons"
                      :key="btn"
                      type="button"
                      @click="selectedNode.button_text = btn; isDirty = true"
                      class="px-2 py-0.5 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                    >
                      {{ btn }}
                    </button>
                  </div>
                  <div v-else class="text-[11px] text-[var(--tg-muted)]">
                    {{ locale === 'zh' ? '最近 3 条机器人消息未发现按钮，可先发送 /start 再读取。' : 'No buttons found in recent messages.' }}
                  </div>
                </div>
              </div>

              <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer select-none">
                <input type="checkbox" v-model="selectedNode.optional" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span>{{ t('workflows.field.optionalStep') }}</span>
              </label>

              <details class="pt-2 border-t border-[var(--tg-border)]">
                <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
                <div class="mt-3 space-y-3">
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.timeout') }}</label>
                    <input
                      v-model.number="selectedNode.wait_timeout"
                      type="number"
                      min="1"
                      max="120"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <div class="space-y-1">
                    <div class="flex items-center justify-between gap-2">
                      <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.targetOverride') }}</label>
                      <button
                        type="button"
                        @click="openChatPicker('node_target', { title: locale === 'zh' ? '选择本步目标会话' : 'Pick Step Target' })"
                        class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] transition-colors"
                      >
                        <ListChecks class="w-2.5 h-2.5" /> {{ locale === 'zh' ? '选会话' : 'Pick' }}
                      </button>
                    </div>
                    <input
                      v-model="selectedNode.target"
                      :placeholder="t('workflows.field.targetOverridePlaceholder')"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                </div>
              </details>
            </template>

            <!-- 2. send_message -->
            <template v-else-if="selectedNode.type === 'send_message'">
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.messageText') }}</label>
                <textarea
                  v-model="selectedNode.text"
                  rows="3"
                  :placeholder="t('workflows.field.messageTextPlaceholder')"
                  class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
                <div class="flex flex-wrap gap-1">
                  <button
                    v-for="chip in templateVarChips"
                    :key="chip.token"
                    type="button"
                    @click="appendVarToSelectedField('text', chip.token)"
                    class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                  >
                    {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
                  </button>
                </div>
              </div>
              <details class="pt-2 border-t border-[var(--tg-border)]">
                <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
                <div class="mt-3 space-y-3">
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.waitReply') }}</label>
                    <input
                      v-model.number="selectedNode.wait_reply_seconds"
                      type="number"
                      min="0"
                      max="60"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <div class="space-y-1">
                    <div class="flex items-center justify-between gap-2">
                      <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.targetOverride') }}</label>
                      <button
                        type="button"
                        @click="openChatPicker('node_target', { allowMe: true, title: locale === 'zh' ? '选择本步目标会话' : 'Pick Step Target' })"
                        class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] transition-colors"
                      >
                        <ListChecks class="w-2.5 h-2.5" /> {{ locale === 'zh' ? '选会话' : 'Pick' }}
                      </button>
                    </div>
                    <input
                      v-model="selectedNode.target"
                      :placeholder="t('workflows.field.targetOverridePlaceholder')"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                </div>
              </details>
            </template>

            <!-- 3. verify_group (Smart Verify: Bot Check-in + Group Join + Mini App) -->
            <template v-else-if="selectedNode.type === 'verify_group'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ t('workflows.canvas.autoVerifyDesc') }}
              </p>

              <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
                <input type="checkbox" v-model="selectedNode.use_ai" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span>{{ t('workflows.canvas.useAiVerify') }}</span>
              </label>

              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.canvas.verifyKeywords') }}</label>
                <input
                  v-model="selectedNode.verify_keywords"
                  :placeholder="t('workflows.canvas.verifyKeywordsPlaceholder')"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>

              <details class="pt-2 border-t border-[var(--tg-border)]">
                <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
                <div class="mt-3 space-y-3 text-xs text-[var(--tg-muted)]">
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.targetOverride') }}</label>
                    <input
                      v-model="selectedNode.target"
                      :placeholder="t('workflows.field.targetOverridePlaceholder')"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.timeout') }}</label>
                    <input
                      v-model.number="selectedNode.wait_timeout"
                      type="number"
                      min="1"
                      max="90"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.canvas.aiPrompt') }}</label>
                    <input
                      v-model="selectedNode.ai_prompt"
                      class="w-full h-8 px-2 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <label class="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" v-model="selectedNode.optional" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ t('workflows.field.optionalStep') }}</span>
                  </label>
                </div>
              </details>
            </template>

            <!-- 4. join_chat (Unified: Manual Links + Auto Extract from Bot Reply + Own-Message & Mini App Verify) -->
            <template v-else-if="selectedNode.type === 'join_chat'">
              <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none p-2.5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
                <input type="checkbox" v-model="selectedNode.auto_extract_from_reply" class="mt-0.5 accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span>
                  <span class="font-medium block">{{ t('workflows.field.autoExtractJoin') }}</span>
                  <span class="text-[10px] text-[var(--tg-muted)] block mt-0.5">{{ t('workflows.field.autoJoinHint') }}</span>
                </span>
              </label>

              <div class="space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <label class="text-xs font-medium text-[var(--tg-muted)]">
                    {{ t('workflows.field.joinTargets') }}
                    <span v-if="selectedNode.auto_extract_from_reply" class="text-[10px] text-[var(--tg-muted)] font-normal">({{ locale === 'zh' ? '选填，可额外补充' : 'optional extra' }})</span>
                  </label>
                  <button
                    type="button"
                    @click="openChatPicker('node_targets', { multi: true, title: locale === 'zh' ? '选择群组 / 频道' : 'Pick Chats' })"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] transition-colors"
                  >
                    <ListChecks class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
                  </button>
                </div>
                <textarea
                  v-model="selectedNode.targets"
                  rows="3"
                  :placeholder="t('workflows.field.joinTargetsPlaceholder')"
                  class="w-full p-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
              </div>

              <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
                <input type="checkbox" v-model="selectedNode.auto_verify_group" class="mt-0.5 accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span>
                  <span class="font-medium block">{{ t('workflows.canvas.autoVerifyGroup') }}</span>
                  <span class="text-[10px] text-[var(--tg-muted)] block mt-0.5">{{ t('workflows.canvas.autoVerifyDesc') }}</span>
                </span>
              </label>

              <div v-if="selectedNode.auto_extract_from_reply" class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.verifyBtn') }}</label>
                <input
                  v-model="selectedNode.verify_button_text"
                  :placeholder="t('workflows.field.verifyBtnPlaceholder')"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>

              <details class="pt-2 border-t border-[var(--tg-border)]">
                <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
                <div class="mt-3 space-y-3 text-xs text-[var(--tg-muted)]">
                  <label class="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" v-model="selectedNode.use_ai_verify" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ t('workflows.canvas.useAiVerify') }}</span>
                  </label>
                  <label class="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" v-model="selectedNode.resend_start_after_join" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ t('workflows.field.resendStart') }}</span>
                  </label>
                  <label class="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" v-model="selectedNode.ignore_errors" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                    <span>{{ t('workflows.field.ignoreErrors') }}</span>
                  </label>
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.joinInterval') }}</label>
                    <input
                      v-model="selectedNode.join_interval"
                      placeholder="1-3"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                </div>
              </details>
            </template>

            <!-- 5. check_result (Result Verification) -->
            <template v-else-if="selectedNode.type === 'check_result'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ t('workflows.field.checkResultHint') }}
              </p>

              <div class="flex items-center justify-between gap-2">
                <span class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '不确定机器人回复文案？可读取参考' : 'Preview recent bot replies' }}</span>
                <div class="flex items-center gap-1 shrink-0">
                  <select
                    v-if="showInspectTargetSelector"
                    v-model="inspectTargetChoice"
                    class="h-6 max-w-[96px] px-1.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    :title="locale === 'zh' ? '选择要读取哪个目标的回复' : 'Target to inspect'"
                  >
                    <option v-for="tb in targetBots" :key="`icr_${tb}`" :value="tb">{{ formatTargetChip(tb) }}</option>
                  </select>
                  <button
                    type="button"
                    @click="handleInspectTarget"
                    :disabled="inspectLoading"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[#0088cc] dark:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-subtle)] disabled:opacity-50 transition-colors"
                  >
                    <Loader2 v-if="inspectLoading" class="w-3 h-3 animate-spin" />
                    <Eye v-else class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '读取最新回复' : 'Inspect' }}</span>
                  </button>
                </div>
              </div>

              <div v-if="inspectResult?.messages?.length" class="p-2.5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] space-y-1.5 max-h-36 overflow-y-auto">
                <div class="flex items-center justify-between text-[10px] text-[var(--tg-muted)]">
                  <span>{{ locale === 'zh' ? '最近回复（可供对照关键词）' : 'Recent bot replies' }}</span>
                  <button type="button" @click="inspectResult = null" :aria-label="locale === 'zh' ? '关闭回复预览' : 'Close reply preview'" class="hover:text-[var(--tg-text)]">
                    <X class="w-3 h-3" />
                  </button>
                </div>
                <div
                  v-for="m in inspectResult.messages"
                  :key="m.id"
                  class="text-[11px] font-mono text-[var(--tg-text)] p-2 rounded-lg bg-[var(--tg-surface)] border border-[var(--tg-border)] whitespace-pre-wrap break-all"
                >
                  {{ m.text || (locale === 'zh' ? '[无文本内容]' : '[No text]') }}
                </div>
              </div>

              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.successKeywords') }}</label>
                <textarea
                  v-model="selectedNode.success_keywords"
                  rows="2"
                  :placeholder="t('workflows.field.successKeywordsPlaceholder')"
                  class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
              </div>

              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.failureKeywords') }}</label>
                <textarea
                  v-model="selectedNode.failure_keywords"
                  rows="2"
                  :placeholder="t('workflows.field.failureKeywordsPlaceholder')"
                  class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
              </div>

              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">
                  {{ locale === 'zh' ? '结果提取正则（可选）' : 'Extract Regex (Optional)' }}
                </label>
                <input
                  v-model="selectedNode.extract_regex"
                  :placeholder="locale === 'zh' ? '如：积分[:：]\\s*(\\d+)' : 'e.g. points:\\s*(\\d+)'"
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
                <div class="flex flex-wrap gap-1">
                  <button
                    v-for="rp in regexQuickPresets"
                    :key="rp.pattern"
                    type="button"
                    @click="selectedNode.extract_regex = rp.pattern; isDirty = true"
                    class="px-2 py-0.5 rounded-lg text-[10px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                  >
                    +{{ locale === 'zh' ? rp.labelZh : rp.labelEn }}
                  </button>
                </div>
              </div>

              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '存为变量名（选填，供后续节点 {变量名} 引用）' : 'Save Extracted As Variable (Optional)' }}</label>
                <input
                  v-model="selectedNode.save_as"
                  placeholder="points"
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>

              <!-- Zero-Network Live Regex & Keyword Workbench -->
              <div class="p-3 rounded-xl bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] space-y-2">
                <div class="flex items-center justify-between gap-2">
                  <span class="text-[11px] font-semibold text-[var(--tg-text)]">
                    {{ locale === 'zh' ? '实时关键词与正则提取测试' : 'Live Keyword & Regex Tester' }}
                  </span>
                  <span
                    v-if="checkResultLivePreview"
                    class="px-2 py-0.5 rounded-full text-[10px] font-medium"
                    :class="
                      checkResultLivePreview.verdict === 'pass'
                        ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                        : checkResultLivePreview.verdict === 'fail'
                          ? 'bg-rose-500/15 text-rose-600 dark:text-rose-400'
                          : 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                    "
                  >
                    {{ checkResultLivePreview.verdictText }}
                  </span>
                </div>
                <textarea
                  v-model="checkResultSampleText"
                  rows="2"
                  :placeholder="locale === 'zh' ? '粘贴任意机器人回复文本，实时验证上方规则...' : 'Paste sample bot reply to test rules live...'"
                  class="w-full p-2 text-[11px] font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
                <div v-if="checkResultLivePreview" class="text-[11px] flex flex-wrap items-center gap-1.5">
                  <span v-if="checkResultLivePreview.regexError" class="text-rose-600 dark:text-rose-400 font-mono">
                    {{ locale === 'zh' ? '正则语法错误：' : 'Regex error: ' }}{{ checkResultLivePreview.regexError }}
                  </span>
                  <template v-else-if="selectedNode.extract_regex">
                    <span class="text-[var(--tg-muted)]">{{ locale === 'zh' ? '提取预览：' : 'Extracted:' }}</span>
                    <span
                      v-if="checkResultLivePreview.extracted !== null"
                      class="px-2 py-0.5 rounded-lg font-mono bg-[#e5f3fb] dark:bg-[#2b5278]/80 text-[#0077b5] dark:text-[#7dd3fc]"
                    >
                      {{ checkResultLivePreview.varToken }} = {{ checkResultLivePreview.extracted }}
                    </span>
                    <span v-else class="text-amber-600 dark:text-amber-400">
                      {{ locale === 'zh' ? '当前正则未匹配到内容' : 'Regex did not match sample' }}
                    </span>
                  </template>
                </div>
              </div>

              <details class="pt-2 border-t border-[var(--tg-border)]">
                <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
                <div class="mt-3 space-y-3">
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.timeout') }}</label>
                    <input
                      v-model.number="selectedNode.wait_timeout"
                      type="number"
                      min="1"
                      max="60"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                  <div class="space-y-1">
                    <div class="flex items-center justify-between gap-2">
                      <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.targetOverride') }}</label>
                      <button
                        type="button"
                        @click="openChatPicker('node_target', { title: locale === 'zh' ? '选择本步目标会话' : 'Pick Step Target' })"
                        class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] transition-colors"
                      >
                        <ListChecks class="w-2.5 h-2.5" /> {{ locale === 'zh' ? '选会话' : 'Pick' }}
                      </button>
                    </div>
                    <input
                      v-model="selectedNode.target"
                      :placeholder="t('workflows.field.targetOverridePlaceholder')"
                      class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    />
                  </div>
                </div>
              </details>
            </template>

            <!-- 5.5 http_request -->
            <template v-else-if="selectedNode.type === 'http_request'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ locale === 'zh' ? '调用外部 HTTP / Webhook API，支持变量替换，并可从返回 JSON 提取字段存入变量供后续节点使用。' : 'Call external HTTP/Webhook APIs, interpolate variables, and extract JSON/regex values.' }}
              </p>

              <div class="grid grid-cols-[92px_1fr] gap-2 items-end">
                <div class="space-y-1">
                  <label class="text-xs font-medium text-[var(--tg-muted)] block">{{ locale === 'zh' ? '方法' : 'Method' }}</label>
                  <select
                    v-model="selectedNode.method"
                    class="w-full h-9 px-2 py-1 text-xs font-mono leading-normal rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  >
                    <option value="POST">POST</option>
                    <option value="GET">GET</option>
                    <option value="PUT">PUT</option>
                    <option value="PATCH">PATCH</option>
                    <option value="DELETE">DELETE</option>
                  </select>
                </div>
                <div class="space-y-1">
                  <label class="text-xs font-medium text-[var(--tg-muted)] block">URL</label>
                  <input
                    v-model="selectedNode.url"
                    placeholder="https://example.com/api/hook"
                    class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>
              </div>

              <div v-if="selectedNode.method !== 'GET'" class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '请求体 (JSON / 文本)' : 'Request Body' }}</label>
                <textarea
                  v-model="selectedNode.body"
                  rows="3"
                  placeholder='{"account": "{account}", "extracted": "{extracted}"}'
                  class="w-full p-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
                <div class="flex flex-wrap gap-1">
                  <button
                    v-for="chip in templateVarChips"
                    :key="`http_${chip.token}`"
                    type="button"
                    @click="appendVarToSelectedField('body', chip.token)"
                    class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc]"
                  >
                    {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
                  </button>
                </div>
              </div>

              <div class="grid grid-cols-2 gap-2 items-end">
                <div class="space-y-1">
                  <label class="text-[11px] text-[var(--tg-muted)] block truncate">{{ locale === 'zh' ? '响应提取 (路径/正则)' : 'Extract Path / Regex' }}</label>
                  <input
                    v-model="selectedNode.extract_path"
                    placeholder="data.code"
                    class="w-full h-8 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>
                <div class="space-y-1">
                  <label class="text-[11px] text-[var(--tg-muted)] block truncate">{{ locale === 'zh' ? '存入变量名' : 'Save As Var' }}</label>
                  <input
                    v-model="selectedNode.save_as"
                    placeholder="http_value"
                    class="w-full h-8 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  />
                </div>
              </div>

              <details class="pt-2 border-t border-[var(--tg-border)]">
                <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
                <div class="mt-3 space-y-2.5">
                  <div class="space-y-1">
                    <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '自定义请求头 (每行 Key: Value 或 JSON)' : 'Headers (Key: Value or JSON)' }}</label>
                    <textarea
                      v-model="selectedNode.headers"
                      rows="2"
                      placeholder="Authorization: Bearer xxx"
                      class="w-full p-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                    ></textarea>
                  </div>
                  <div class="grid grid-cols-2 gap-2">
                    <div class="space-y-1">
                      <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '期望状态码' : 'Expect Status' }}</label>
                      <input
                        v-model="selectedNode.expect_status"
                        placeholder="2xx / 200,201 / any"
                        class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                      />
                    </div>
                    <div class="space-y-1">
                      <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时 (秒)' : 'Timeout (s)' }}</label>
                      <input
                        v-model.number="selectedNode.timeout"
                        type="number"
                        min="1"
                        max="30"
                        class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                      />
                    </div>
                  </div>
                </div>
              </details>
            </template>

            <!-- 6. forward_message -->
            <template v-else-if="selectedNode.type === 'forward_message'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ locale === 'zh' ? '将监控命中消息（或工作流最新回复）转发或无来源复制到目标会话，填 me 可直接存进「收藏夹」。' : 'Forward or copy the matched message to any chat/channel, or use "me" for Saved Messages.' }}
              </p>
              <div class="space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标会话' : 'Target Chat' }}</label>
                  <button
                    type="button"
                    @click="openChatPicker('node_target_chat', { allowMe: true, title: locale === 'zh' ? '选择转发目标会话' : 'Pick Forward Target' })"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] transition-colors"
                  >
                    <ListChecks class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
                  </button>
                </div>
                <input
                  v-model="selectedNode.target_chat"
                  placeholder="me / @username / -1001234567890"
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '转发方式' : 'Forward Mode' }}</label>
                <select
                  v-model="selectedNode.mode"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                >
                  <option value="forward">{{ locale === 'zh' ? '原样转发（保留原来源）' : 'Forward (keep source)' }}</option>
                  <option value="copy">{{ locale === 'zh' ? '无来源复制发送（支持自定义前缀）' : 'Copy without forward header' }}</option>
                </select>
              </div>
              <div v-if="selectedNode.mode === 'copy'" class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '自定义前缀（选填）' : 'Prefix (Optional)' }}</label>
                <input
                  v-model="selectedNode.copy_prefix"
                  placeholder="【{chat_title}】{sender}:"
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
                <div class="flex flex-wrap gap-1">
                  <button
                    v-for="chip in templateVarChips"
                    :key="chip.token"
                    type="button"
                    @click="appendVarToSelectedField('copy_prefix', chip.token)"
                    class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                  >
                    {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
                  </button>
                </div>
              </div>
            </template>

            <!-- 7. push_notify -->
            <template v-else-if="selectedNode.type === 'push_notify'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ locale === 'zh' ? '使用系统设置中的推送渠道发送通知，点击下方变量标签可一键插入正文。' : 'Push alert via configured notification channel. Click variable chips to insert.' }}
              </p>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '推送渠道' : 'Channel' }}</label>
                <select
                  v-model="selectedNode.channel"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                >
                  <option value="default">{{ locale === 'zh' ? '跟随系统默认渠道' : 'System Default' }}</option>
                  <option value="telegram">Telegram Bot</option>
                  <option value="bark">Bark</option>
                  <option value="webhook">Webhook</option>
                </select>
              </div>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '通知标题' : 'Title' }}</label>
                <input
                  v-model="selectedNode.title"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '通知正文模板' : 'Body Template' }}</label>
                <textarea
                  v-model="selectedNode.body"
                  rows="3"
                  class="w-full p-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
                <div class="flex flex-wrap gap-1">
                  <button
                    v-for="chip in templateVarChips"
                    :key="chip.token"
                    type="button"
                    @click="appendVarToSelectedField('body', chip.token)"
                    class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                  >
                    {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
                  </button>
                </div>
              </div>
              <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
                <input type="checkbox" v-model="selectedNode.include_url" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span>{{ locale === 'zh' ? '附带原消息直达链接' : 'Include message link' }}</span>
              </label>
            </template>

            <!-- 8. reply_message -->
            <template v-else-if="selectedNode.type === 'reply_message'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ locale === 'zh' ? '在触发群组/会话内立即回复或跟发口令，可点选下方变量标签插入。' : 'Reply immediately in the triggered chat. Click variable chips to insert.' }}
              </p>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '回复内容' : 'Reply Text' }}</label>
                <textarea
                  v-model="selectedNode.text"
                  rows="3"
                  :placeholder="locale === 'zh' ? '如：参与抽奖 或 {group1}' : 'e.g. Join or {group1}'"
                  class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
                <div class="flex flex-wrap gap-1">
                  <button
                    v-for="chip in templateVarChips"
                    :key="chip.token"
                    type="button"
                    @click="appendVarToSelectedField('text', chip.token)"
                    class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                  >
                    {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
                  </button>
                </div>
              </div>
              <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
                <input type="checkbox" v-model="selectedNode.quote_trigger" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span>{{ locale === 'zh' ? '引用原消息回复' : 'Quote triggered message' }}</span>
              </label>
            </template>

            <!-- 9. ai_reply -->
            <template v-else-if="selectedNode.type === 'ai_reply'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ locale === 'zh' ? '调用系统设置中的 AI 模型总结、提取信息或生成回复，并按下方选择自动推送、转发或直接回复。' : 'Use configured AI model to summarize, extract, or draft a reply.' }}
              </p>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? 'AI 处理指令（Prompt）' : 'AI Prompt' }}</label>
                <textarea
                  v-model="selectedNode.prompt"
                  rows="3"
                  class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
                <div class="flex flex-wrap gap-1">
                  <button
                    v-for="chip in templateVarChips"
                    :key="chip.token"
                    type="button"
                    @click="appendVarToSelectedField('prompt', chip.token)"
                    class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] transition-colors"
                  >
                    {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
                  </button>
                </div>
              </div>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? 'AI 结果输出方式' : 'Output Action' }}</label>
                <select
                  v-model="selectedNode.action"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                >
                  <option value="push">{{ locale === 'zh' ? '推送到通知中心' : 'Push Notification' }}</option>
                  <option value="forward">{{ locale === 'zh' ? '发送到指定会话/收藏夹' : 'Send to Target Chat' }}</option>
                  <option value="reply">{{ locale === 'zh' ? '直接回复到当前会话' : 'Reply in Current Chat' }}</option>
                </select>
              </div>
              <div v-if="selectedNode.action === 'forward'" class="space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标会话' : 'Target Chat' }}</label>
                  <button
                    type="button"
                    @click="openChatPicker('node_target_chat', { allowMe: true, title: locale === 'zh' ? '选择 AI 发送目标会话' : 'Pick AI Output Chat' })"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] transition-colors"
                  >
                    <ListChecks class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
                  </button>
                </div>
                <input
                  v-model="selectedNode.target_chat"
                  placeholder="me / @username / -100..."
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
              <label v-if="selectedNode.action === 'reply'" class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
                <input type="checkbox" v-model="selectedNode.quote_trigger" class="accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span>{{ locale === 'zh' ? '引用原消息回复' : 'Quote triggered message' }}</span>
              </label>
            </template>

            <!-- 10. condition (Branch / Early Stop) -->
            <template v-else-if="selectedNode.type === 'condition'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ locale === 'zh' ? '根据触发消息或机器人最新回复的文字，决定继续执行还是直接跳过后续节点（例如检测到「今日已签到」直接成功结束）。' : 'Decide whether to continue or stop early based on message/reply keywords.' }}
              </p>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '判断方式' : 'Operator' }}</label>
                <select
                  v-model="selectedNode.operator"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                >
                  <option value="contains">{{ locale === 'zh' ? '包含以下任意关键词' : 'Contains any keyword' }}</option>
                  <option value="not_contains">{{ locale === 'zh' ? '不包含以下关键词' : 'Does not contain' }}</option>
                  <option value="regex">{{ locale === 'zh' ? '匹配正则表达式' : 'Matches regex' }}</option>
                </select>
              </div>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '判断关键词（逗号或换行分隔）' : 'Keywords' }}</label>
                <textarea
                  v-model="selectedNode.keywords"
                  rows="2"
                  :placeholder="locale === 'zh' ? '例如：已签到, 已经签到, 明天再来' : 'e.g. already checked in'"
                  class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                ></textarea>
              </div>
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '条件满足时动作（默认线性模式）' : 'When Matched (Linear)' }}</label>
                <select
                  v-model="selectedNode.on_match"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                >
                  <option value="stop_success">{{ locale === 'zh' ? '跳过后续节点，直接标记成功结束' : 'Skip remaining steps & finish OK' }}</option>
                  <option value="continue">{{ locale === 'zh' ? '继续执行后续节点（不满足则跳过）' : 'Continue only when matched' }}</option>
                </select>
              </div>
              <div class="p-3 rounded-xl bg-[var(--tg-subtle)]/75 border border-[var(--tg-border)] space-y-2.5">
                <div class="text-[11px] font-semibold text-[var(--tg-text)]">
                  {{ locale === 'zh' ? '双分支跳转（选填，配置后按真/假分流）' : 'True / False Dual Branching (Optional)' }}
                </div>
                <div class="space-y-1">
                  <label class="text-[11px] text-emerald-700 dark:text-emerald-400 font-medium block">
                    ✓ {{ locale === 'zh' ? '条件满足 (True) 跳转至节点' : 'If True → Jump to Step' }}
                  </label>
                  <select
                    :value="selectedNode.true_step_id || ''"
                    @change="selectedNode.true_step_id = ($event.target as HTMLSelectElement).value"
                    class="w-full h-8 px-2 text-xs rounded-xl border border-emerald-500/30 bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-emerald-500"
                  >
                    <option value="">{{ locale === 'zh' ? '不跳转（结束或线性）' : 'None / Linear' }}</option>
                    <option
                      v-for="(nOpt, nIdx) in orderedNodes.filter((x) => x.id !== selectedNode?.id)"
                      :key="`bt_${nOpt.id}`"
                      :value="nOpt.id"
                    >
                      #{{ nIdx + 1 }} · {{ t(`workflows.step.${nOpt.type}`) }} ({{ nOpt.id }})
                    </option>
                  </select>
                </div>
                <div class="space-y-1">
                  <label class="text-[11px] text-rose-600 dark:text-rose-400 font-medium block">
                    × {{ locale === 'zh' ? '条件不满足 (False) 跳转至节点' : 'If False → Jump to Step' }}
                  </label>
                  <select
                    :value="selectedNode.false_step_id || ''"
                    @change="selectedNode.false_step_id = ($event.target as HTMLSelectElement).value"
                    class="w-full h-8 px-2 text-xs rounded-xl border border-rose-500/30 bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-rose-500"
                  >
                    <option value="">{{ locale === 'zh' ? '不跳转（结束或线性）' : 'None / Linear' }}</option>
                    <option
                      v-for="(nOpt, nIdx) in orderedNodes.filter((x) => x.id !== selectedNode?.id)"
                      :key="`bf_${nOpt.id}`"
                      :value="nOpt.id"
                    >
                      #{{ nIdx + 1 }} · {{ t(`workflows.step.${nOpt.type}`) }} ({{ nOpt.id }})
                    </option>
                  </select>
                </div>
              </div>
            </template>

            <!-- 11. switch_target (Multi-Bot / Multi-Group Chaining) -->
            <template v-else-if="selectedNode.type === 'switch_target'">
              <p class="text-[11px] text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] rounded-xl p-2.5 leading-relaxed">
                {{ locale === 'zh' ? '执行到这里后，把后续所有节点的默认目标切换为新的机器人、群组或频道（例如先在 @bot_a 签到，再切到 @bot_b 领奖励）。' : 'Switches the active bot, group, or channel for all subsequent nodes.' }}
              </p>
              <div class="space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <label class="text-xs font-medium text-[var(--tg-muted)]">
                    {{ locale === 'zh' ? '切换到目标机器人 / 群组' : 'New Target Bot / Chat' }}
                  </label>
                  <button
                    type="button"
                    @click="openChatPicker('node_switch_target', { allowMe: true, title: locale === 'zh' ? '选择要切换的目标会话' : 'Pick Target to Switch To' })"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] hover:border-[#0088cc] bg-[var(--tg-surface)] transition-colors"
                  >
                    <ListChecks class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
                  </button>
                </div>
                <input
                  v-model="selectedNode.target"
                  :placeholder="locale === 'zh' ? '@用户名 / https://t.me/xxx_bot / 群ID / me' : '@username / t.me link / chat ID / me'"
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
              <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
                <input type="checkbox" v-model="selectedNode.auto_start" class="mt-0.5 accent-[#0088cc] dark:accent-[#5eb5f7]" />
                <span class="leading-snug">{{ locale === 'zh' ? '切换后自动发送 /start（适用于需要激活菜单的 Bot）' : 'Auto-send /start after switching' }}</span>
              </label>
              <div v-if="selectedNode.auto_start" class="space-y-1">
                <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.waitReply') }}</label>
                <input
                  v-model.number="selectedNode.wait_reply_seconds"
                  type="number"
                  min="0"
                  max="30"
                  class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
            </template>

            <!-- Legacy node types support (only if editing an older saved workflow) -->
            <template v-else-if="selectedNode.type === 'start_bot'">
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.botUrl') }}</label>
                <input
                  v-model="selectedNode.bot_url"
                  :placeholder="t('workflows.field.botUrlPlaceholder')"
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
            </template>
            <template v-else-if="selectedNode.type === 'auto_join_required'">
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.verifyBtn') }}</label>
                <input
                  v-model="selectedNode.verify_button_text"
                  :placeholder="t('workflows.field.verifyBtnPlaceholder')"
                  class="w-full h-9 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
            </template>
            <template v-else-if="selectedNode.type === 'wait'">
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.waitSeconds') }}</label>
                <input
                  v-model="selectedNode.seconds"
                  :placeholder="t('workflows.field.waitSecondsPlaceholder')"
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
            </template>

            <!-- Universal Per-Step Post-Delay & Fault Tolerance Section -->
            <div v-if="selectedNode.type !== 'wait'" class="pt-3 border-t border-[var(--tg-border)] space-y-3">
              <div class="grid grid-cols-2 gap-2">
                <div class="space-y-1">
                  <label class="text-[11px] text-[var(--tg-muted)] block">{{ locale === 'zh' ? '失败重试次数' : 'Retries' }}</label>
                  <select
                    v-model.number="selectedNode.retry_count"
                    class="w-full h-8 px-2 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  >
                    <option :value="0">0</option>
                    <option :value="1">1</option>
                    <option :value="2">2</option>
                    <option :value="3">3</option>
                  </select>
                </div>
                <div class="space-y-1">
                  <label class="text-[11px] text-[var(--tg-muted)] block">{{ locale === 'zh' ? '失败处理' : 'On Error' }}</label>
                  <select
                    v-model="selectedNode.on_error"
                    class="w-full h-8 px-2 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                  >
                    <option value="stop">{{ locale === 'zh' ? '中止任务' : 'Stop' }}</option>
                    <option value="continue">{{ locale === 'zh' ? '忽略并继续' : 'Continue' }}</option>
                  </select>
                </div>
              </div>

              <div class="space-y-2">
                <label class="flex items-center gap-1.5 text-xs font-medium text-[var(--tg-text)]">
                  <Clock class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
                  <span>{{ t('workflows.field.delayAfter') }}</span>
                </label>
                <input
                  v-model="selectedNode.delay_after"
                  :placeholder="t('workflows.field.delayAfterPlaceholder')"
                  class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
                <div class="flex flex-wrap gap-1.5">
                  <button
                    v-for="preset in delayPresets"
                    :key="preset.label"
                    type="button"
                    @click="selectedNode.delay_after = preset.value"
                    class="px-2 py-0.5 text-[11px] font-mono border transition-colors"
                    :class="
                      (selectedNode.delay_after || '') === preset.value
                        ? 'rounded-lg bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/50'
                        : 'rounded-lg bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:border-[#0088cc]/40'
                    "
                  >
                    {{ preset.label }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </template>
      </aside>
    </div>

    <!-- Visual Chat / Bot Picker Modal -->
    <ChatPickerModal
      :isOpen="chatPicker.isOpen"
      :accounts="accounts"
      :defaultAccount="(!allAccountsMode && selectedAccounts[0]) || accounts[0] || ''"
      :multi="chatPicker.multi"
      :allowMe="chatPicker.allowMe"
      :title="chatPicker.title"
      @close="chatPicker.isOpen = false"
      @select="handleChatPicked"
    />

    <!-- Reusable Action Macros Plugin Modal -->
    <MacrosLibraryModal
      :isOpen="showMacrosModal"
      :currentSteps="orderedNodes"
      :currentCategory="category"
      @close="showMacrosModal = false"
      @insert-macro="handleInsertMacro"
    />

    <!-- Live Bot Chat Side Drawer (WebChat ↔ Canvas Orchestration) -->
    <TargetChatDrawer
      :isOpen="showChatDrawer"
      :accounts="accounts"
      :defaultAccount="(!allAccountsMode && selectedAccounts[0]) || accounts[0] || ''"
      :target="drawerTarget"
      :workflowName="name || undefined"
      @close="showChatDrawer = false"
      @append-step="handleAppendStepFromDrawer"
      @open-full-chat="handleOpenFullChatFromDrawer"
    />
  </div>
</template>
