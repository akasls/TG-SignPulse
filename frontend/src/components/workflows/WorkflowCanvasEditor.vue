<script setup lang="ts">
import { getAuthToken } from '../../lib/jwt'
import { ref, computed, watch, nextTick, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import {
  Sparkles,
  Clock,
  Plus,
  Play,
  Square,
  Save,
  LayoutGrid,
  ZoomIn,
  ZoomOut,
  Trash2,
  Power,
  X,
  Shuffle,
  Hand,
  Radio,
  RefreshCw,
  Undo2,
  Redo2,
  Code2,
  Copy,
  Compass,
  Search,
  ChevronDown,
  History,
} from 'lucide-vue-next'
import WorkflowMobileFlowView from './WorkflowMobileFlowView.vue'
import WorkflowTriggerInspector from './WorkflowTriggerInspector.vue'
import WorkflowStarterCards from './WorkflowStarterCards.vue'
import WorkflowCanvasContextMenu from './WorkflowCanvasContextMenu.vue'
import WorkflowStudioSidebar from './WorkflowStudioSidebar.vue'
import type { WorkflowVarChip } from './WorkflowVarPicker.vue'

const ChatPickerModal = defineAsyncComponent(() => import('./ChatPickerModal.vue'))
const WorkflowAiGenerateModal = defineAsyncComponent(() => import('./WorkflowAiGenerateModal.vue'))
const WorkflowStepInspector = defineAsyncComponent(() => import('./WorkflowStepInspector.vue'))
const WorkflowJsonPreviewModal = defineAsyncComponent(() => import('./WorkflowJsonPreviewModal.vue'))
const WorkflowVersionsModal = defineAsyncComponent(() => import('./WorkflowVersionsModal.vue'))
import {
  COL_GAP,
  allNodeMetas,
  createDefaultNode,
  delayPresets,
  getMeta,
  getStarterScenarios,
  makeId,
  type NodeMeta,
  type StarterScenario,
} from './workflowNodeCatalog'
import {
  buildLinearEdges,
  getBranchPortY,
  getOrderedWorkflowNodes,
  makeBezierPath,
  wouldEdgeCreateCycle,
} from './workflowGraphUtils'
import {
  createWorkflow,
  updateWorkflow,
  listAccounts,
  inspectWorkflowTarget,
  rotateWorkflowWebhookSecret,
  getGlobalVars,
  type WorkflowCategory,
  type WorkflowEdge,
  type WorkflowInspectTargetResult,
  type WorkflowItem,
  type WorkflowMonitorConfig,
  type WorkflowStep,
  type WorkflowStepType,
  type WorkflowTriggerMode,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const { t, locale } = useI18n()
const toast = useToast()

const props = defineProps<{
  workflow?: WorkflowItem | null
  initialCategory?: WorkflowCategory
  availableWorkflows?: Array<{ id: string; name: string }>
  embedded?: boolean
  openAiOnMount?: boolean
  isRunning?: boolean
  activeStepId?: string | null
  failedStepId?: string | null
  completedStepIds?: string[]
  focusStepSignal?: { stepId: string; seq: number } | null
  logDrawerOpen?: boolean
  overlayOpen?: boolean
}>()

const emit = defineEmits<{
  (e: 'back'): void
  (e: 'saved', wf: WorkflowItem, runAfter: boolean, testAccounts?: string[]): void
  (e: 'dirty-change', dirty: boolean): void
  (e: 'stop-debug'): void
}>()

// Desktop node geometry (compact Scheme A dark glow cards)
const TRIGGER_W = 216
const TRIGGER_H = 92
const NODE_W = 216
const NODE_H = 92

// Workflow metadata + Start Trigger
const name = ref('')
const description = ref('')
const tagsText = ref('')
const category = ref<WorkflowCategory>('workflow')
const targetBot = ref('')
const targetBots = ref<string[]>([])
const targetBotInput = ref('')
const targetInterval = ref('2-5')
const continueOnTargetError = ref(true)
const autoStartTarget = ref(false)
const accounts = ref<string[]>([])
const accountTags = ref<string[]>([])
const accountTagCounts = ref<Array<{ tag: string; count: number }>>([])
const selectedAccounts = ref<string[]>([])
const allAccountsMode = ref(true)
const accountInterval = ref('2-5')
const shuffleAccounts = ref(false)
const maxAccountsPerRun = ref(0)
const referralMode = ref<'off' | 'star' | 'ring'>('off')
const referralVar = ref('ref_link')
const autoRescheduleCooldown = ref(false)
const snipeEnabled = ref(false)
const snipeTime = ref('')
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
    toast.error(locale.value === 'zh' ? '复制失败，请手动从输入框复制' : 'Copy failed; please copy from the input')
  }
}

const handleRotateWebhookSecret = async () => {
  if (!props.workflow?.id || rotatingWebhook.value) return
  const token = getAuthToken()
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
  dedup_window_minutes: 0,
  dedup_regex: '',
  quiet_hours: '',
  dispatch_mode: 'all',
  race_max_accounts: 3,
  rr_once_per_day: false,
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

const inspectLoading = ref(false)
const inspectResult = ref<WorkflowInspectTargetResult | null>(null)
const inspectTargetChoice = ref('')
const showAiModal = ref(false)
const showVersionsModal = ref(false)

const conditionBranchTargetOptions = computed(() => [
  { value: '', label: locale.value === 'zh' ? '不跳转（结束或线性）' : 'None / Linear' },
  ...orderedNodes.value
    .filter((x) => x.id !== selectedNode.value?.id)
    .map((nOpt, nIdx) => ({
      value: nOpt.id,
      label: `#${nIdx + 1} · ${t(`workflows.step.${nOpt.type}`)} (${nOpt.id})`,
    })),
])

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
      : triggerMode.value === 'daily' || triggerMode.value === 'range' || triggerMode.value === 'interval'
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

const handleAiWorkflowGenerated = (draft: WorkflowItem, summary: string, warnings?: string[]) => {
  applyGeneratedDraftToCanvas(draft, summary)
  if (warnings?.length) {
    toast.info(warnings[0])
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

const globalVarKeys = ref<string[]>([])
const accountVarKeys = ref<string[]>([])

const baseMonitorVarChips: WorkflowVarChip[] = [
  { labelZh: '关键词', labelEn: 'keyword', token: '{keyword}', tokenZh: '{关键词}', descZh: '本次命中的监听关键词', descEn: 'Matched monitor keyword', group: 'common', quick: true },
  { labelZh: '正则提取', labelEn: 'group1', token: '{group1}', tokenZh: '{正则提取}', descZh: '正则匹配捕获到的第 1 组内容（如口令/兑换码）', descEn: 'First regex capture group (e.g. code)', group: 'common', quick: true },
  { labelZh: '消息内容', labelEn: 'text', token: '{text}', tokenZh: '{消息内容}', descZh: '触发监控的完整消息正文', descEn: 'Full triggered message text', group: 'common', quick: true },
  { labelZh: '群名', labelEn: 'chat', token: '{chat_title}', tokenZh: '{群名}', descZh: '触发消息所在的群组或频道名称', descEn: 'Source group or channel title', group: 'common', quick: true },
  { labelZh: '发送者', labelEn: 'sender', token: '{sender}', tokenZh: '{发送者}', descZh: '发送触发消息的用户或 Bot', descEn: 'Sender name or username', group: 'common', quick: true },
  { labelZh: '原消息链接', labelEn: 'url', token: '{url}', tokenZh: '{原消息链接}', descZh: '原消息跳转链接（私密群可能为空）', descEn: 'Direct link to the triggered message', group: 'common', quick: true },
  { labelZh: '账号', labelEn: 'account', token: '{account}', tokenZh: '{账号}', descZh: '当前执行此任务的 TG 账号名', descEn: 'Current Telegram account name', group: 'common', quick: false },
  { labelZh: '日期', labelEn: 'date', token: '{date}', tokenZh: '{日期}', descZh: '当前执行日期（如 2026-12-27）', descEn: 'Execution date (YYYY-MM-DD)', group: 'common', quick: false },
  { labelZh: '时间', labelEn: 'time', token: '{time}', tokenZh: '{时间}', descZh: '当前执行时间（如 08:30:00）', descEn: 'Execution time (HH:MM:SS)', group: 'common', quick: false },
]

const baseScheduledVarChips: WorkflowVarChip[] = [
  { labelZh: '账号', labelEn: 'account', token: '{account}', tokenZh: '{账号}', descZh: '当前执行此任务的 TG 账号名', descEn: 'Current Telegram account name', group: 'common', quick: true },
  { labelZh: '目标', labelEn: 'target', token: '{target}', tokenZh: '{目标}', descZh: '当前执行的机器人 / 群组目标', descEn: 'Current target bot or chat', group: 'common', quick: true },
  { labelZh: '提取值', labelEn: 'extracted', token: '{extracted}', tokenZh: '{提取值}', descZh: '前面步骤提取到的积分、兑换码等结果', descEn: 'Value extracted by previous steps', group: 'common', quick: true },
  { labelZh: '最新回复', labelEn: 'last_reply', token: '{last_reply}', tokenZh: '{最新回复}', descZh: '机器人或会话返回的最新一条消息文本', descEn: 'Latest reply text from bot or chat', group: 'common', quick: true },
  { labelZh: '任务名', labelEn: 'workflow', token: '{workflow}', tokenZh: '{任务名}', descZh: '当前工作流的名称', descEn: 'Current workflow name', group: 'common', quick: false },
  { labelZh: '日期', labelEn: 'date', token: '{date}', tokenZh: '{日期}', descZh: '当前执行日期（如 2026-12-27）', descEn: 'Execution date (YYYY-MM-DD)', group: 'common', quick: false },
  { labelZh: '时间', labelEn: 'time', token: '{time}', tokenZh: '{时间}', descZh: '当前执行时间（如 08:30:00）', descEn: 'Execution time (HH:MM:SS)', group: 'common', quick: false },
]

const templateVarChips = computed<WorkflowVarChip[]>(() => {
  const list: WorkflowVarChip[] = isMonitorMode.value ? [...baseMonitorVarChips] : [...baseScheduledVarChips]
  const seen = new Set(list.map((b) => b.token))
  const pushUnique = (chip: WorkflowVarChip) => {
    if (seen.has(chip.token)) return
    seen.add(chip.token)
    list.push(chip)
  }

  if (referralMode.value !== 'off') {
    pushUnique({
      labelZh: '助力码',
      labelEn: 'Referral Code',
      token: '{referral_code}',
      tokenZh: '{助力码}',
      descZh: '多号互助编排时分配到的助力码/邀请码',
      descEn: 'Assigned referral code in referral matrix',
      group: 'step',
      quick: true,
    })
    pushUnique({
      labelZh: '助力来源',
      labelEn: 'Referral Source',
      token: '{referral_source}',
      tokenZh: '{助力来源}',
      descZh: '提供本次助力码的账号名称',
      descEn: 'Source account providing the referral code',
      group: 'step',
      quick: false,
    })
  }

  for (const n of nodes.value) {
    if (n.type === 'open_webapp') {
      pushUnique({ labelZh: '小程序链接', labelEn: 'webapp.url', token: '{webapp.url}', tokenZh: '{小程序链接}', descZh: '打开后的签名小程序完整 URL', descEn: 'Signed Mini App URL', group: 'advanced', quick: false })
      pushUnique({ labelZh: '小程序凭证', labelEn: 'webapp.init_data', token: '{webapp.init_data}', tokenZh: '{小程序凭证}', descZh: 'Telegram 小程序登录校验 initData（调接口常用）', descEn: 'Telegram Mini App initData string', group: 'advanced', quick: false })
      if (n.captcha_auto_solve) {
        pushUnique({ labelZh: '小程序正文', labelEn: 'webapp.page_text', token: '{webapp.page_text}', tokenZh: '{小程序正文}', descZh: '过验证后小程序页面上的可见文本', descEn: 'Visible text from verified Mini App page', group: 'advanced', quick: false })
        pushUnique({ labelZh: '小程序Cookie', labelEn: 'webapp.cookies', token: '{webapp.cookies}', tokenZh: '{小程序Cookie}', descZh: '浏览器过验证后保存的 Cookie', descEn: 'Cookies captured after verification', group: 'advanced', quick: false })
        pushUnique({ labelZh: 'CF通行证', labelEn: 'webapp.cf_clearance', token: '{webapp.cf_clearance}', tokenZh: '{CF通行证}', descZh: 'Cloudflare 验证通过后获取的 cf_clearance', descEn: 'Cloudflare cf_clearance cookie', group: 'advanced', quick: false })
        pushUnique({ labelZh: '人机令牌', labelEn: 'webapp.turnstile_token', token: '{webapp.turnstile_token}', tokenZh: '{人机令牌}', descZh: 'Turnstile / 人机验证返回的 Token', descEn: 'Turnstile/CAPTCHA response token', group: 'advanced', quick: false })
        pushUnique({ labelZh: '浏览器标识', labelEn: 'webapp.user_agent', token: '{webapp.user_agent}', tokenZh: '{浏览器标识}', descZh: '过验证时使用的 User-Agent', descEn: 'Browser User-Agent used during verification', group: 'advanced', quick: false })
      }
    }
    if (n.type === 'http_request') {
      pushUnique({ labelZh: '接口响应', labelEn: 'http_body', token: '{http_body}', tokenZh: '{接口响应}', descZh: '上一步 HTTP 接口返回的响应正文（前 1000 字）', descEn: 'HTTP response body preview', group: 'advanced', quick: false })
      pushUnique({ labelZh: '接口状态码', labelEn: 'http_status', token: '{http_status}', tokenZh: '{接口状态码}', descZh: '上一步 HTTP 接口返回的状态码（如 200）', descEn: 'HTTP response status code', group: 'advanced', quick: false })
      pushUnique({ labelZh: '接口Cookie', labelEn: 'http_cookies', token: '{http_cookies}', tokenZh: '{接口Cookie}', descZh: '接口响应头 Set-Cookie 自动保存的值', descEn: 'Cookies parsed from Set-Cookie header', group: 'advanced', quick: false })
    }
    if (n.type === 'set_var') {
      const vn = String(n.var_name || '').trim().replace(/[^A-Za-z0-9_\u4e00-\u9fff]/g, '')
      if (vn) {
        pushUnique({
          labelZh: `账号变量·${vn}`,
          labelEn: `var.${vn}`,
          token: `{var.${vn}}`,
          tokenZh: `{账号变量.${vn}}`,
          descZh: '本工作流中写入的账号变量',
          descEn: 'Account variable set in this workflow',
          group: 'stored',
          quick: true,
        })
      }
    }
    const varName = String(n.save_as || '').trim().replace(/[^A-Za-z0-9_\u4e00-\u9fff]/g, '')
    if (varName && !(n.type === 'open_webapp' && varName === 'webapp')) {
      pushUnique({
        labelZh: varName,
        labelEn: varName,
        token: `{${varName}}`,
        tokenZh: `{${varName}}`,
        descZh: '前面步骤提取并保存的自定义变量',
        descEn: 'Custom variable saved by an earlier step',
        group: 'step',
        quick: true,
      })
    }
  }

  if (globalVarKeys.value.length > 0) {
    for (const k of globalVarKeys.value) {
      pushUnique({
        labelZh: `全局变量·${k}`,
        labelEn: `global.${k}`,
        token: `{global.${k}}`,
        tokenZh: `{全局变量.${k}}`,
        descZh: '在「系统设置 → 全局共享变量」中配置',
        descEn: 'Configured in Settings → Global Shared Variables',
        group: 'stored',
        quick: false,
      })
    }
  } else {
    pushUnique({
      labelZh: '全局变量',
      labelEn: 'Global Var',
      token: '{global.key}',
      tokenZh: '{全局变量.键名}',
      descZh: '在「系统设置 → 全局共享变量」里配置并加密存储',
      descEn: 'Configured in Settings → Global Shared Variables',
      group: 'stored',
      quick: false,
    })
  }
  if (accountVarKeys.value.length > 0) {
    for (const k of accountVarKeys.value) {
      pushUnique({
        labelZh: `账号变量·${k}`,
        labelEn: `var.${k}`,
        token: `{var.${k}}`,
        tokenZh: `{账号变量.${k}}`,
        descZh: '在「账号 → 变量」中已配置的账号变量',
        descEn: 'Configured per-account variable',
        group: 'stored',
        quick: false,
      })
    }
  } else {
    pushUnique({
      labelZh: '账号变量',
      labelEn: 'Account Var',
      token: '{var.uid}',
      tokenZh: '{账号变量.名称}',
      descZh: '在「账号 → 变量」或「设置变量」节点中配置',
      descEn: 'Configured per account or via Set Variable node',
      group: 'stored',
      quick: false,
    })
  }
  return list
})

const regexQuickPresets = [
  { labelZh: '积分数字', labelEn: 'Points', pattern: '积分[:：\\s]*(\\d+(?:\\.\\d+)?)' },
  { labelZh: '余额小数', labelEn: 'Balance', pattern: '余额[:：\\s]*([\\d.]+)' },
  { labelZh: '流量 GB/MB', labelEn: 'Traffic', pattern: '(\\d+(?:\\.\\d+)?\\s*(?:GB|MB|TB))' },
  { labelZh: '兑换码/口令', labelEn: 'Code', pattern: '(?:兑换码|口令|卡密)[:：\\s]*([A-Za-z0-9_-]+)' },
]

const DEFAULT_SAMPLE_ZH = '签到成功！今日获得积分：18.5，当前余额 240.00，流量 5.2GB'
const DEFAULT_SAMPLE_EN = 'Check-in succeeded! Earned 18.5 points, balance 240.00, traffic 5.2GB'
const checkResultSampleText = ref(locale.value === 'zh' ? DEFAULT_SAMPLE_ZH : DEFAULT_SAMPLE_EN)

watch(locale, (nextLoc) => {
  if (
    checkResultSampleText.value === DEFAULT_SAMPLE_ZH ||
    checkResultSampleText.value === DEFAULT_SAMPLE_EN
  ) {
    checkResultSampleText.value = nextLoc === 'zh' ? DEFAULT_SAMPLE_ZH : DEFAULT_SAMPLE_EN
  }
})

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

  const varName = String(node.save_as || '').trim().replace(/[^A-Za-z0-9_\u4e00-\u9fff]/g, '')
  return {
    verdict,
    verdictText,
    extracted,
    regexError,
    varToken: varName ? `{${varName}}` : (locale.value === 'zh' ? '{提取值}' : '{extracted}'),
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
      const seed = selectedNode.value.type === 'start_bot'
        ? (selectedNode.value.targets || selectedNode.value.bot_url || '')
        : (selectedNode.value.targets || '')
      const existing = seed
        .split(/[\r\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean)
      const merged = Array.from(new Set([...existing, ...values]))
      selectedNode.value.targets = merged.join('\n')
      if (selectedNode.value.type === 'start_bot') {
        selectedNode.value.bot_url = merged[0] || ''
      }
    }
  }
  isDirty.value = true
}

const appendVarToSelectedField = (
  field: 'text' | 'copy_prefix' | 'title' | 'body' | 'prompt' | 'value_template' | 'source_template',
  token: string,
) => {
  if (!selectedNode.value) return
  const cur = String((selectedNode.value as any)[field] || '')
  ;(selectedNode.value as any)[field] = cur ? `${cur}${token}` : token
  isDirty.value = true
}

const autoProbeLoading = ref(false)

const handleAutoProbeBot = async () => {
  if (targetBotInput.value.trim()) {
    addTargetBotsFromRaw()
  }
  syncTargetBotPrimary()
  const effectiveTarget = (targetBots.value[0] || targetBot.value || '').trim()
  if (!effectiveTarget) {
    toast.error(locale.value === 'zh' ? '请先输入目标机器人 @username 或链接' : 'Please enter a target bot first')
    return
  }
  const explicitAcc = !allAccountsMode.value
    ? selectedAccounts.value.find((a) => !a.toLowerCase().startsWith('@tag:') && accounts.value.includes(a))
    : undefined
  const acc = explicitAcc || accounts.value[0] || ''
  if (!acc) {
    toast.error(locale.value === 'zh' ? '请先登录至少一个 Telegram 账号' : 'Please login a Telegram account first')
    return
  }
  const token = getAuthToken()
  autoProbeLoading.value = true
  try {
    const res = await inspectWorkflowTarget(token, {
      account_name: acc,
      target: effectiveTarget,
      limit: 5,
      send_start: true,
    })
    inspectResult.value = res
    const suggested = Array.isArray(res.suggested_steps) ? res.suggested_steps : []
    if (suggested.length === 0) {
      toast.info(locale.value === 'zh' ? '已读取机器人回复，但未识别到可自动生成的步骤' : 'No suggested steps detected')
      return
    }
    pushUndoSnapshot()
    const laidOut: WorkflowStep[] = suggested.map((step, idx) => ({
      ...step,
      id: step.id || `probe_${Date.now().toString(36)}_${idx + 1}`,
      enabled: step.enabled !== false,
      delay_after: step.delay_after || '',
      retry_count: step.retry_count ?? 0,
      on_error: step.on_error || 'stop',
      x: 40 + (idx + 1) * COL_GAP,
      y: 140,
    }))
    nodes.value = laidOut
    edges.value = buildLinearEdges(laidOut)
    if (res.suggested_auto_start) {
      autoStartTarget.value = true
    }
    if (!name.value.trim() && res.chat_title) {
      name.value =
        locale.value === 'zh' ? `${res.chat_title} 自动签到` : `${res.chat_title} Auto Check-in`
    }
    isDirty.value = true
    selectedNodeId.value = laidOut[0]?.id || 'trigger'
    requestAnimationFrame(fitView)
    toast.success(
      res.suggested_summary ||
        (locale.value === 'zh'
          ? `已自动生成 ${laidOut.length} 个步骤，直接保存或试跑即可`
          : `Generated ${laidOut.length} steps`)
    )
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '探测机器人失败' : 'Auto-probe failed'))
  } finally {
    autoProbeLoading.value = false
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
  const explicitAcc = !allAccountsMode.value
    ? selectedAccounts.value.find((a) => !a.toLowerCase().startsWith('@tag:') && accounts.value.includes(a))
    : undefined
  const acc = explicitAcc || accounts.value[0] || ''
  if (!acc) {
    toast.error(locale.value === 'zh' ? '请先登录至少一个 Telegram 账号' : 'Please login a Telegram account first')
    return
  }
  const token = getAuthToken()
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

// Canvas graph state
const triggerPos = ref({ x: 40, y: 140 })
const nodes = ref<WorkflowStep[]>([])
const edges = ref<WorkflowEdge[]>([])
const selectedNodeId = ref<string | null>(null)

// Pan & zoom (desktop)
const canvasRef = ref<HTMLElement | null>(null)
const pan = ref({ x: 0, y: 0 })
const zoom = ref(1)

// Interaction state (desktop) — keep pointer math scratch vars non-reactive to avoid drag/pan churn
const draggingNodeId = ref<string | null>(null)
let dragStartMouse = { x: 0, y: 0 }
let dragStartPos = { x: 0, y: 0 }
let didDragMove = false

const isPanning = ref(false)
let panStartMouse = { x: 0, y: 0 }
let panStartOffset = { x: 0, y: 0 }

const connectingFrom = ref<string | null>(null)
const connectingBranch = ref<'true' | 'false' | null>(null)
const connectCursor = ref({ x: 0, y: 0 })
const hoveredTargetId = ref<string | null>(null)
let cachedCanvasRect: DOMRect | null = null
let pointerMoveRafId: number | null = null
let pendingPointerCoords: { clientX: number; clientY: number } | null = null

// Node insertion popovers (desktop + mobile)
const pickerContext = ref<
  | null
  | {
      mode: 'append'
      sourceId: string
      branch?: 'true' | 'false'
      x: number
      y: number
    }
  | {
      mode: 'insert'
      edgeId: string
      sourceId: string
      targetId: string
      branch?: 'true' | 'false'
      x: number
      y: number
    }
>(null)

// Right-click context menu & clipboard node for Ctrl+C / Ctrl+V
const contextMenu = ref<null | { x: number; y: number; nodeId: string | null }>(null)
const copiedNodeSnapshot = ref<WorkflowStep | null>(null)

const starterScenarios = computed<StarterScenario[]>(() =>
  getStarterScenarios(triggerMode.value, category.value, locale.value).slice(0, 6)
)

const applyStarterScenario = (scenario: StarterScenario) => {
  pushUndoSnapshot()
  const built = scenario.buildSteps()
  nodes.value = built
  edges.value = buildLinearEdges(built)
  selectedNodeId.value = window.innerWidth >= 1024 ? 'trigger' : null
  isDirty.value = true
  toast.success(locale.value === 'zh' ? `已套用模板「${scenario.titleZh}」` : `Applied "${scenario.titleEn}"`)
  requestAnimationFrame(fitView)
}

const openNodeContextMenu = (nodeId: string, e: MouseEvent) => {
  e.preventDefault()
  e.stopPropagation()
  pickerContext.value = null
  const rect = canvasRef.value?.getBoundingClientRect()
  const x = rect ? Math.min(e.clientX - rect.left, Math.max(16, rect.width - 188)) : e.clientX
  const y = rect ? Math.min(e.clientY - rect.top, Math.max(16, rect.height - 200)) : e.clientY
  selectedNodeId.value = nodeId
  contextMenu.value = { x: Math.max(8, x), y: Math.max(8, y), nodeId }
}

const openCanvasContextMenu = (e: MouseEvent) => {
  e.preventDefault()
  pickerContext.value = null
  const rect = canvasRef.value?.getBoundingClientRect()
  const x = rect ? Math.min(e.clientX - rect.left, Math.max(16, rect.width - 188)) : e.clientX
  const y = rect ? Math.min(e.clientY - rect.top, Math.max(16, rect.height - 160)) : e.clientY
  contextMenu.value = { x: Math.max(8, x), y: Math.max(8, y), nodeId: null }
}

const copySelectedNode = (nodeId?: string | null) => {
  const targetId = nodeId ?? selectedNodeId.value
  if (!targetId || targetId === 'trigger') return
  const node = nodes.value.find((n) => n.id === targetId)
  if (!node) return
  copiedNodeSnapshot.value = JSON.parse(JSON.stringify(node))
  toast.info(locale.value === 'zh' ? '已复制节点，按 Ctrl+V 粘贴' : 'Node copied (Ctrl+V to paste)')
}

const pasteCopiedNode = () => {
  if (!copiedNodeSnapshot.value) return
  pushUndoSnapshot()
  const ordered = getOrderedNodes()
  const anchorId =
    selectedNodeId.value && selectedNodeId.value !== 'trigger' && nodes.value.some((n) => n.id === selectedNodeId.value)
      ? selectedNodeId.value
      : ordered.length > 0
        ? ordered[ordered.length - 1].id
        : 'trigger'
  const anchorBox = getNodeBox(anchorId)
  const src: WorkflowStep = JSON.parse(JSON.stringify(copiedNodeSnapshot.value))
  const created: WorkflowStep = {
    ...src,
    id: makeId(),
    ...(src.type === 'condition' ? { true_step_id: '', false_step_id: '' } : {}),
    x: anchorBox.x + COL_GAP,
    y: anchorBox.y,
  }
  nodes.value.push(created)
  const anchorNode = nodes.value.find((n) => n.id === anchorId)
  if (!anchorNode || anchorNode.type !== 'condition') {
    const hasOut = edges.value.some((e) => e.source === anchorId)
    if (!hasOut) {
      edges.value.push({ id: `e_${anchorId}_${created.id}`, source: anchorId, target: created.id })
    }
  }
  selectedNodeId.value = created.id
  requestAnimationFrame(fitView)
}

const showNodeNav = ref(false)
const debugAccountMenuOpen = ref(false)
const debugAccountMenuRef = ref<HTMLElement | null>(null)
const handleDebugMenuPointerDown = (e: PointerEvent) => {
  if (!debugAccountMenuOpen.value) return
  const target = e.target as Node | null
  if (debugAccountMenuRef.value && target && !debugAccountMenuRef.value.contains(target)) {
    debugAccountMenuOpen.value = false
  }
}
const showJsonModal = ref(false)

const workflowJsonPreview = computed(() => ({
  name: name.value.trim() || (locale.value === 'zh' ? '未命名任务' : 'Untitled Workflow'),
  category: category.value,
  trigger_mode: triggerMode.value,
  schedule_time: scheduleTime.value,
  range_start: rangeStart.value,
  range_end: rangeEnd.value,
  interval_minutes: intervalMinutes.value,
  schedule_days: scheduleDays.value,
  quiet_hours: scheduleQuietHours.value,
  enabled: scheduleEnabled.value,
  account_names: allAccountsMode.value ? ['*'] : selectedAccounts.value,
  account_interval: accountInterval.value,
  target_bots: targetBots.value,
  target_interval: targetInterval.value,
  continue_on_target_error: continueOnTargetError.value,
  steps: orderedNodes.value,
  edges: edges.value,
}))

const focusStepOnCanvas = (stepId: string) => {
  if (!stepId) return
  if (stepId !== 'trigger' && !nodes.value.some((n) => n.id === stepId)) return
  selectedNodeId.value = stepId
  const el = canvasRef.value
  if (!el || el.clientWidth === 0) return
  const box = getNodeBox(stepId)
  const nextZoom = Math.max(0.85, Math.min(1.05, zoom.value))
  zoom.value = nextZoom
  const centerX = el.clientWidth / 2
  const centerY = el.clientHeight / 2
  pan.value = {
    x: Math.round(centerX - (box.x + box.w / 2) * nextZoom),
    y: Math.round(centerY - (box.y + box.h / 2) * nextZoom),
  }
}

watch(
  () => props.focusStepSignal?.seq,
  () => {
    const sid = props.focusStepSignal?.stepId
    if (sid) focusStepOnCanvas(sid)
  }
)

const accountOptions = computed(() => {
  const opts: Array<{ label: string; value: string }> = []
  const countMap = new Map(accountTagCounts.value.map((x) => [x.tag, x.count]))
  for (const tg of accountTags.value) {
    const cnt = countMap.get(tg) || 0
    opts.push({
      label: locale.value === 'zh' ? `分组: #${tg} (${cnt})` : `Group: #${tg} (${cnt})`,
      value: `@tag:${tg}`,
    })
  }
  for (const a of accounts.value) {
    opts.push({ label: a, value: a })
  }
  return opts
})

const nodePalette = computed<NodeMeta[]>(() => {
  const order: WorkflowStepType[] = isMonitorMode.value
    ? [
        'forward_message',
        'push_notify',
        'reply_message',
        'ai_reply',
        'condition',
        'http_request',
        'switch_target',
        'click_button',
        'open_webapp',
        'send_message',
        'join_chat',
        'verify_group',
        'check_result',
        'smart_checkin',
        'set_var',
        'run_workflow',
      ]
    : [
        'smart_checkin',
        'send_message',
        'click_button',
        'open_webapp',
        'verify_group',
        'check_result',
        'set_var',
        'run_workflow',
        'condition',
        'join_chat',
        'start_bot',
        'leave_chat',
        'manage_chat',
        'cleanup_dialogs',
        'push_notify',
        'switch_target',
        'reply_message',
        'ai_reply',
        'http_request',
        'forward_message',
      ]
  const ordered = order.map((tp) => allNodeMetas.find((m) => m.type === tp)!).filter(Boolean)
  const seen = new Set(ordered.map((m) => m.type))
  for (const m of allNodeMetas) {
    if (!seen.has(m.type)) ordered.push(m)
  }
  return ordered
})

const nodeById = computed(() => {
  const map = new Map<string, WorkflowStep>()
  for (const item of nodes.value) {
    map.set(item.id, item)
  }
  return map
})

const getNodeBox = (id: string) => {
  if (id === 'trigger') {
    return { x: triggerPos.value.x, y: triggerPos.value.y, w: TRIGGER_W, h: TRIGGER_H }
  }
  const n = nodeById.value.get(id)
  return { x: n?.x ?? 0, y: n?.y ?? 0, w: NODE_W, h: NODE_H }
}

const getOrderedNodes = (): WorkflowStep[] =>
  getOrderedWorkflowNodes(nodes.value, edges.value)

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
  let maxX = Math.max(...boxes.map((b) => b.x + b.w)) + 84
  const minY = Math.min(...boxes.map((b) => b.y))
  let maxY = Math.max(...boxes.map((b) => b.y + b.h)) + 28
  if (nodes.value.length === 0) {
    maxX = Math.max(maxX, triggerPos.value.x + TRIGGER_W + 92 + 348)
    maxY = Math.max(maxY, Math.max(40, triggerPos.value.y - 36) + 200)
  }
  const contentW = Math.max(200, maxX - minX)
  const contentH = Math.max(120, maxY - minY)
  const availW = Math.max(320, el.clientWidth - 56)
  const availH = Math.max(220, el.clientHeight - 148)
  const nextZoom = Math.max(0.55, Math.min(1, Number(Math.min(availW / contentW, availH / contentH).toFixed(2))))
  zoom.value = nextZoom
  const scaledW = contentW * nextZoom
  const startX = scaledW < availW ? 28 + (availW - scaledW) / 2 : 28
  pan.value = {
    x: Math.round(startX - minX * nextZoom),
    y: Math.round(Math.max(72, 60 + (availH - contentH * nextZoom) / 2) - minY * nextZoom),
  }
}

const hydrateConditionBranchEdges = () => {
  const byId = new Map(nodes.value.map((n) => [n.id, n]))
  // 1. Sync edge.branch -> condition node true_step_id / false_step_id
  for (const e of edges.value) {
    const srcNode = byId.get(e.source)
    if (srcNode?.type === 'condition' && (e.branch === 'true' || e.branch === 'false')) {
      if (e.branch === 'true' && !srcNode.true_step_id) srcNode.true_step_id = e.target
      if (e.branch === 'false' && !srcNode.false_step_id) srcNode.false_step_id = e.target
    }
  }
  // 2. Sync condition node true_step_id / false_step_id -> edge.branch
  for (const n of nodes.value) {
    if (n.type !== 'condition') continue
    const pairs: Array<['true' | 'false', string]> = [
      ['true', (n.true_step_id || '').trim()],
      ['false', (n.false_step_id || '').trim()],
    ]
    for (const [br, tgt] of pairs) {
      if (!tgt || !byId.has(tgt)) continue
      const existing = edges.value.find((e) => e.source === n.id && e.target === tgt)
      if (existing) {
        existing.branch = br
      } else {
        edges.value.push({ id: `e_${n.id}_${br}_${tgt}`, source: n.id, target: tgt, branch: br })
      }
    }
  }
}

const syncConditionBranchEdge = (condNode: WorkflowStep, branch: 'true' | 'false', targetId: string) => {
  const cleanTarget = targetId.trim()
  const key = branch === 'true' ? 'true_step_id' : 'false_step_id'
  const prevTarget = String(condNode[key] || '').trim()
  condNode[key] = cleanTarget
  // Remove previous edge for this branch
  edges.value = edges.value.filter(
    (e) =>
      !(
        e.source === condNode.id &&
        (e.branch === branch || (prevTarget && e.target === prevTarget && !e.branch))
      )
  )
  if (cleanTarget && cleanTarget !== condNode.id) {
    const dup = edges.value.find((e) => e.source === condNode.id && e.target === cleanTarget)
    if (dup) {
      dup.branch = branch
    } else {
      edges.value.push({
        id: `e_${condNode.id}_${branch}_${cleanTarget}_${Date.now().toString(36)}`,
        source: condNode.id,
        target: cleanTarget,
        branch,
      })
    }
  }
  isDirty.value = true
}

const autoLayout = () => {
  triggerPos.value = { x: 40, y: 160 }
  const ordered = getOrderedNodes()
  if (ordered.length === 0) {
    requestAnimationFrame(fitView)
    return
  }

  const byId = new Map(nodes.value.map((n) => [n.id, n]))
  const outEdges = new Map<string, WorkflowEdge[]>()
  for (const e of edges.value) {
    const arr = outEdges.get(e.source) || []
    arr.push(e)
    outEdges.set(e.source, arr)
  }

  const depth = new Map<string, number>([['trigger', 0]])
  const targetY = new Map<string, number>([['trigger', 160]])
  const queue: string[] = ['trigger']
  const seen = new Set<string>(['trigger'])

  while (queue.length > 0) {
    const cur = queue.shift()!
    const curDepth = depth.get(cur) ?? 0
    const curY = targetY.get(cur) ?? 160
    const outs = outEdges.get(cur) || []
    outs.forEach((edge, idx) => {
      const nextDepth = Math.max(depth.get(edge.target) ?? 0, curDepth + 1)
      depth.set(edge.target, nextDepth)
      if (!targetY.has(edge.target)) {
        let offset = 0
        if (edge.branch === 'true') offset = -68
        else if (edge.branch === 'false') offset = 68
        else if (outs.length > 1) offset = (idx - (outs.length - 1) / 2) * 130
        targetY.set(edge.target, curY + offset)
      }
      if (!seen.has(edge.target) && byId.has(edge.target)) {
        seen.add(edge.target)
        queue.push(edge.target)
      }
    })
  }

  let fallbackCol = Math.max(1, ...Array.from(depth.values()))
  for (const n of ordered) {
    if (!depth.has(n.id)) {
      fallbackCol += 1
      depth.set(n.id, fallbackCol)
      targetY.set(n.id, 160)
    }
  }

  // Group by column and resolve vertical overlaps cleanly
  const cols = new Map<number, WorkflowStep[]>()
  for (const n of ordered) {
    const col = depth.get(n.id) ?? 1
    const arr = cols.get(col) || []
    arr.push(n)
    cols.set(col, arr)
  }

  const ROW_STEP = NODE_H + 44
  for (const [col, colNodes] of cols.entries()) {
    colNodes.sort((a, b) => (targetY.get(a.id) ?? 160) - (targetY.get(b.id) ?? 160))
    let prevY = -Infinity
    for (const n of colNodes) {
      let desired = Math.round(targetY.get(n.id) ?? 160)
      if (desired < prevY + ROW_STEP) {
        desired = prevY + ROW_STEP
      }
      n.x = 40 + col * COL_GAP
      n.y = desired
      prevY = desired
    }
  }

  // Shift everything down slightly if any branch went negative
  const minY = Math.min(triggerPos.value.y, ...nodes.value.map((n) => n.y ?? 160))
  if (minY < 72) {
    const shift = 72 - minY
    triggerPos.value.y += shift
    for (const n of nodes.value) {
      n.y = (n.y ?? 160) + shift
    }
  }
  requestAnimationFrame(fitView)
}

const rebuildOrderAndLayout = (list: WorkflowStep[]) => {
  nodes.value = list.map((n, idx) => ({
    ...n,
    x: 40 + (idx + 1) * COL_GAP,
    y: 140,
  }))
  edges.value = buildLinearEdges(nodes.value)
  hydrateConditionBranchEdges()
}

const refreshCanvasAccounts = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    const res = await listAccounts(token)
    const list = [...(res.accounts || [])].sort((a, b) => {
      const aBad = a.needs_relogin || a.status === 'invalid' || a.status === 'error' ? 1 : 0
      const bBad = b.needs_relogin || b.status === 'invalid' || b.status === 'error' ? 1 : 0
      return aBad - bBad
    })
    accounts.value = list.map((a) => a.name)
    const tagCountMap = new Map<string, number>()
    const accVarKeySet = new Set<string>()
    for (const a of list) {
      for (const tg of a.tags || []) {
        tagCountMap.set(tg, (tagCountMap.get(tg) || 0) + 1)
      }
      for (const vk of Object.keys(a.vars || {})) {
        const cleanVk = String(vk || '').trim()
        if (cleanVk) accVarKeySet.add(cleanVk)
      }
    }
    accountVarKeys.value = Array.from(accVarKeySet).sort()
    accountTags.value = Array.from(tagCountMap.keys()).sort()
    accountTagCounts.value = accountTags.value.map((tag) => ({
      tag,
      count: tagCountMap.get(tag) || 0,
    }))
  } catch {}
}

const initCanvas = async () => {
  await refreshCanvasAccounts()

  if (props.workflow) {
    name.value = props.workflow.name || ''
    description.value = props.workflow.description || ''
    tagsText.value = Array.isArray(props.workflow.tags) ? props.workflow.tags.join(', ') : ''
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
    shuffleAccounts.value = Boolean(props.workflow.shuffle_accounts)
    maxAccountsPerRun.value = Number(props.workflow.max_accounts_per_run || 0)
    referralMode.value = props.workflow.referral_mode || 'off'
    referralVar.value = props.workflow.referral_var || 'ref_link'
    autoRescheduleCooldown.value = Boolean(props.workflow.auto_reschedule_cooldown)
    snipeEnabled.value = Boolean(props.workflow.snipe_enabled)
    snipeTime.value = props.workflow.snipe_time || ''
    triggerMode.value = props.workflow.trigger_mode || 'manual'
    category.value =
      props.workflow.category ||
      (triggerMode.value === 'monitor'
        ? 'monitor'
        : triggerMode.value === 'daily' || triggerMode.value === 'range' || triggerMode.value === 'interval'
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
      dedup_window_minutes: props.workflow.monitor_config?.dedup_window_minutes ?? 0,
      dedup_regex: props.workflow.monitor_config?.dedup_regex || '',
      quiet_hours: props.workflow.monitor_config?.quiet_hours || '',
      dispatch_mode: props.workflow.monitor_config?.dispatch_mode || 'all',
      race_max_accounts: props.workflow.monitor_config?.race_max_accounts ?? 3,
      rr_once_per_day: Boolean(props.workflow.monitor_config?.rr_once_per_day),
    }
    const accs = props.workflow.account_names || ['*']
    if (accs.includes('*')) {
      allAccountsMode.value = true
      selectedAccounts.value = [...accounts.value]
    } else {
      allAccountsMode.value = false
      selectedAccounts.value = accs.filter(
        (a) => a === 'local' || accounts.value.includes(a) || a.toLowerCase().startsWith('@tag:')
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
    hydrateConditionBranchEdges()
    selectedNodeId.value = window.innerWidth >= 1024 ? cloned[0]?.id || 'trigger' : null
  } else {
    const initCat: WorkflowCategory = props.initialCategory || 'workflow'
    category.value = initCat
    name.value = ''
    description.value = ''
    tagsText.value = ''
    targetBots.value = []
    targetBot.value = ''
    targetBotInput.value = ''
    targetInterval.value = '2-5'
    continueOnTargetError.value = true
    inspectTargetChoice.value = ''
    autoStartTarget.value = false
    accountInterval.value = '2-5'
    triggerMode.value =
      initCat === 'monitor' ? 'monitor' : initCat === 'scheduled' ? 'range' : 'manual'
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
  await nextTick()
  hydrating.value = false
  isDirty.value = Boolean(props.workflow && !props.workflow.id)
  requestAnimationFrame(fitView)
}

const handleEditorKeydown = (e: KeyboardEvent) => {
  if (props.overlayOpen || showAiModal.value || chatPicker.value.isOpen || document.querySelector('[data-tg-modal="open"]')) {
    return
  }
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
  if (mod && key === 'c' && !isTyping) {
    if (selectedNodeId.value && selectedNodeId.value !== 'trigger') {
      const sel = window.getSelection()?.toString() || ''
      if (!sel) {
        e.preventDefault()
        copySelectedNode(selectedNodeId.value)
      }
    }
    return
  }
  if (mod && key === 'v' && !isTyping) {
    if (copiedNodeSnapshot.value) {
      e.preventDefault()
      pasteCopiedNode()
    }
    return
  }
  if (mod && key === 'd' && !isTyping) {
    if (selectedNodeId.value && selectedNodeId.value !== 'trigger') {
      const target = nodes.value.find((n) => n.id === selectedNodeId.value)
      if (target) {
        e.preventDefault()
        duplicateNode(target)
      }
    }
    return
  }
  if (e.code === 'Space' && !isTyping && !e.repeat) {
    spacePanning.value = true
    return
  }
  if (key === 'f' && !mod && !e.altKey && !isTyping) {
    e.preventDefault()
    fitView()
    return
  }
  if (e.key === '/' && !mod && !e.altKey && !isTyping) {
    if (window.innerWidth >= 1024) {
      e.preventDefault()
      studioSidebarRef.value?.focusSearch()
    }
    return
  }
  if (e.key === 'Escape') {
    pickerContext.value = null
    contextMenu.value = null
    debugAccountMenuOpen.value = false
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
    selectedAccounts,
    allAccountsMode,
    accountInterval,
    shuffleAccounts,
    maxAccountsPerRun,
    referralMode,
    referralVar,
    autoRescheduleCooldown,
    snipeEnabled,
    snipeTime,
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

const handleBeforeUnload = (e: BeforeUnloadEvent) => {
  if (!isDirty.value) return
  e.preventDefault()
  e.returnValue = ''
}

watch(
  isDirty,
  (val) => {
    emit('dirty-change', val)
  },
  { immediate: true }
)

let resizeFitTimer: ReturnType<typeof setTimeout> | null = null
const handleWindowResize = () => {
  if (resizeFitTimer) clearTimeout(resizeFitTimer)
  resizeFitTimer = setTimeout(() => {
    fitView()
  }, 180)
}

const handleEditorKeyup = (e: KeyboardEvent) => {
  if (e.code === 'Space') {
    spacePanning.value = false
  }
}

const handleWindowBlur = () => {
  spacePanning.value = false
}

onMounted(() => {
  hydrating.value = true
  initCanvas()
  const authTok = getAuthToken()
  if (authTok) {
    getGlobalVars(authTok)
      .then((res) => {
        globalVarKeys.value = Object.keys(res?.vars || {})
      })
      .catch(() => {})
  }
  if (props.openAiOnMount) {
    showAiModal.value = true
  }
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
  document.addEventListener('pointerdown', handleDebugMenuPointerDown)
  window.addEventListener('keydown', handleEditorKeydown)
  window.addEventListener('keyup', handleEditorKeyup)
  window.addEventListener('blur', handleWindowBlur)
  window.addEventListener('beforeunload', handleBeforeUnload)
  window.addEventListener('tg-accounts-updated', refreshCanvasAccounts)
  window.addEventListener('resize', handleWindowResize)
})

onUnmounted(() => {
  if (resizeFitTimer) {
    clearTimeout(resizeFitTimer)
    resizeFitTimer = null
  }
  if (pointerMoveRafId !== null) {
    cancelAnimationFrame(pointerMoveRafId)
    pointerMoveRafId = null
  }
  pendingPointerCoords = null
  cachedCanvasRect = null
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  document.removeEventListener('pointerdown', handleDebugMenuPointerDown)
  window.removeEventListener('keydown', handleEditorKeydown)
  window.removeEventListener('keyup', handleEditorKeyup)
  window.removeEventListener('blur', handleWindowBlur)
  window.removeEventListener('beforeunload', handleBeforeUnload)
  window.removeEventListener('tg-accounts-updated', refreshCanvasAccounts)
  window.removeEventListener('resize', handleWindowResize)
})

watch(
  () => props.workflow?.id,
  () => {
    initCanvas()
  }
)

const renderedEdges = computed(() =>
  edges.value.map((e) => {
    const src = getNodeBox(e.source)
    const tgt = getNodeBox(e.target)
    const x1 = src.x + src.w
    const y1 = getBranchPortY(src, e.branch)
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
    // Condition nodes use dedicated True/False dual branch ports & buttons
    if (n.type === 'condition') continue
    if (!hasOut.has(n.id)) ids.push(n.id)
  }
  return ids
})

const conditionOpenBranches = computed(() => {
  const result: Array<{ nodeId: string; branch: 'true' | 'false'; x1: number; y1: number; x2: number; y2: number }> = []
  for (const n of nodes.value) {
    if (n.type !== 'condition') continue
    const box = getNodeBox(n.id)
    const hasTrue = Boolean((n.true_step_id || '').trim()) || edges.value.some((e) => e.source === n.id && e.branch === 'true')
    const hasFalse = Boolean((n.false_step_id || '').trim()) || edges.value.some((e) => e.source === n.id && e.branch === 'false')
    if (!hasTrue) {
      const y1 = getBranchPortY(box, 'true')
      result.push({ nodeId: n.id, branch: 'true', x1: box.x + box.w, y1, x2: box.x + box.w + 46, y2: y1 - 12 })
    }
    if (!hasFalse) {
      const y1 = getBranchPortY(box, 'false')
      result.push({ nodeId: n.id, branch: 'false', x1: box.x + box.w, y1, x2: box.x + box.w + 46, y2: y1 + 12 })
    }
  }
  return result
})

const draftConnectionPath = computed(() => {
  if (!connectingFrom.value) return ''
  const src = getNodeBox(connectingFrom.value)
  const y1 = getBranchPortY(src, connectingBranch.value)
  return makeBezierPath(src.x + src.w, y1, connectCursor.value.x, connectCursor.value.y)
})

const selectedNode = computed(() => {
  if (!selectedNodeId.value || selectedNodeId.value === 'trigger') return null
  return nodes.value.find((n) => n.id === selectedNodeId.value) || null
})

const clientToWorld = (clientX: number, clientY: number, rect?: DOMRect | null) => {
  const targetRect = rect || canvasRef.value?.getBoundingClientRect()
  if (!targetRect) return { x: 0, y: 0 }
  return {
    x: (clientX - targetRect.left - pan.value.x) / zoom.value,
    y: (clientY - targetRect.top - pan.value.y) / zoom.value,
  }
}

const startCanvasPan = (e: PointerEvent) => {
  if (e.button !== 0) return
  pickerContext.value = null
  contextMenu.value = null
  selectedNodeId.value = null
  isPanning.value = true
  panStartMouse = { x: e.clientX, y: e.clientY }
  panStartOffset = { ...pan.value }
}

const startNodeDrag = (id: string, e: PointerEvent) => {
  if (e.button !== 0 || spacePanning.value) return
  e.stopPropagation()
  pickerContext.value = null
  contextMenu.value = null
  draggingNodeId.value = id
  didDragMove = false
  dragStartMouse = { x: e.clientX, y: e.clientY }
  const box = getNodeBox(id)
  dragStartPos = { x: box.x, y: box.y }
}

const startConnect = (sourceId: string, e: PointerEvent, branch?: 'true' | 'false') => {
  e.stopPropagation()
  pickerContext.value = null
  connectingFrom.value = sourceId
  connectingBranch.value = branch ?? null
  cachedCanvasRect = canvasRef.value?.getBoundingClientRect() || null
  connectCursor.value = clientToWorld(e.clientX, e.clientY, cachedCanvasRect)
}

const flushPendingPointerMove = () => {
  pointerMoveRafId = null
  const coords = pendingPointerCoords
  if (!coords) return
  pendingPointerCoords = null
  if (draggingNodeId.value) {
    const dx = (coords.clientX - dragStartMouse.x) / zoom.value
    const dy = (coords.clientY - dragStartMouse.y) / zoom.value
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
      didDragMove = true
    }
    const nx = Math.round(dragStartPos.x + dx)
    const ny = Math.round(dragStartPos.y + dy)
    if (draggingNodeId.value === 'trigger') {
      if (triggerPos.value.x !== nx || triggerPos.value.y !== ny) {
        triggerPos.value = { x: nx, y: ny }
      }
    } else {
      const target = nodeById.value.get(draggingNodeId.value)
      if (target && (target.x !== nx || target.y !== ny)) {
        target.x = nx
        target.y = ny
      }
    }
    return
  }

  if (isPanning.value) {
    const px = panStartOffset.x + (coords.clientX - panStartMouse.x)
    const py = panStartOffset.y + (coords.clientY - panStartMouse.y)
    if (pan.value.x !== px || pan.value.y !== py) {
      pan.value = { x: px, y: py }
    }
    return
  }

  if (connectingFrom.value) {
    connectCursor.value = clientToWorld(coords.clientX, coords.clientY, cachedCanvasRect)
  }
}

const onPointerMove = (e: PointerEvent) => {
  if (!draggingNodeId.value && !isPanning.value && !connectingFrom.value) return
  pendingPointerCoords = { clientX: e.clientX, clientY: e.clientY }
  if (pointerMoveRafId === null) {
    pointerMoveRafId = requestAnimationFrame(flushPendingPointerMove)
  }
}

const wouldCreateCycle = (src: string, tgt: string): boolean =>
  wouldEdgeCreateCycle(edges.value, src, tgt)

const finishConnectOnNode = (targetId: string) => {
  if (!connectingFrom.value || targetId === 'trigger') return
  const src = connectingFrom.value
  const branch = connectingBranch.value
  connectingFrom.value = null
  connectingBranch.value = null
  hoveredTargetId.value = null
  cachedCanvasRect = null
  if (wouldCreateCycle(src, targetId)) return
  const srcNode = nodeById.value.get(src)
  if (srcNode?.type === 'condition' && (branch === 'true' || branch === 'false')) {
    pushUndoSnapshot()
    syncConditionBranchEdge(srcNode, branch, targetId)
    return
  }
  const exists = edges.value.some((e) => e.source === src && e.target === targetId)
  if (!exists) {
    pushUndoSnapshot()
    edges.value.push({ id: `e_${src}_${targetId}_${Date.now().toString(36)}`, source: src, target: targetId })
  }
}

const onPointerUp = () => {
  if (pointerMoveRafId !== null) {
    cancelAnimationFrame(pointerMoveRafId)
    pointerMoveRafId = null
  }
  flushPendingPointerMove()
  if (draggingNodeId.value) {
    if (!didDragMove) {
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
      connectingBranch.value = null
      cachedCanvasRect = null
    }
  }
}

const onWheel = (e: WheelEvent) => {
  if (!e.ctrlKey && !e.metaKey) return
  e.preventDefault()
  const delta = e.deltaY > 0 ? -0.1 : 0.1
  zoom.value = Math.max(0.5, Math.min(1.5, Number((zoom.value + delta).toFixed(2))))
}

// Append a node quickly from the studio sidebar or bottom dock (both desktop & mobile)
const quickAppendStep = (type: WorkflowStepType, preset?: Partial<WorkflowStep>) => {
  pushUndoSnapshot()
  pickerContext.value = null
  const ordered = getOrderedNodes()
  const lastId = ordered.length > 0 ? ordered[ordered.length - 1].id : 'trigger'
  const src = getNodeBox(lastId)
  const created: WorkflowStep = {
    ...createDefaultNode(type, src.x + COL_GAP, src.y, locale.value),
    ...(preset || {}),
  }
  nodes.value.push(created)
  edges.value.push({ id: `e_${lastId}_${created.id}`, source: lastId, target: created.id })
  selectedNodeId.value = created.id
  isDirty.value = true
  requestAnimationFrame(fitView)
}

// Mobile insert at specific index
const mobileInsertAt = (index: number, type: WorkflowStepType) => {
  pushUndoSnapshot()
  const list = [...getOrderedNodes()]
  const created = createDefaultNode(type, 40 + (index + 1) * COL_GAP, 140, locale.value)
  list.splice(index, 0, created)
  rebuildOrderAndLayout(list)
  selectedNodeId.value = created.id
}

// Mobile append branch step onto a condition node (True / False)
const mobileAppendBranch = (sourceId: string, branch: 'true' | 'false', type: WorkflowStepType) => {
  const condNode = nodes.value.find((n) => n.id === sourceId && n.type === 'condition')
  if (!condNode) return
  pushUndoSnapshot()
  const src = getNodeBox(sourceId)
  const yDelta = branch === 'true' ? -68 : 68
  const created = createDefaultNode(type, src.x + COL_GAP, Math.max(56, src.y + yDelta), locale.value)
  nodes.value.push(created)
  syncConditionBranchEdge(condNode, branch, created.id)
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

const openAppendPicker = (sourceId: string, e: MouseEvent, branch?: 'true' | 'false') => {
  e.stopPropagation()
  const box = getNodeBox(sourceId)
  const yOffset = branch === 'true' ? -72 : branch === 'false' ? 48 : -40
  pickerContext.value = {
    mode: 'append',
    sourceId,
    branch,
    x: box.x + box.w + 56,
    y: Math.max(20, box.y + yOffset),
  }
}

const openInsertPicker = (edge: WorkflowEdge, midX: number, midY: number, e: MouseEvent) => {
  e.stopPropagation()
  pickerContext.value = {
    mode: 'insert',
    edgeId: edge.id,
    sourceId: edge.source,
    targetId: edge.target,
    branch: edge.branch,
    x: midX - 10,
    y: midY + 14,
  }
}

// Canvas-First Flat Studio
const studioSidebarRef = ref<InstanceType<typeof WorkflowStudioSidebar> | null>(null)
const isCanvasDragOver = ref(false)
const spacePanning = ref(false)

const getCanvasNodeTitle = (node: WorkflowStep): string => t(`workflows.step.${node.type}`)

const getCanvasNodeSublabel = (node: WorkflowStep): string =>
  locale.value === 'zh' ? getMeta(node.type).badge : getMeta(node.type).badgeEn

const getCanvasNodeLine1 = (node: WorkflowStep): string => getNodeSummary(node).text

const getCanvasNodeLine2 = (node: WorkflowStep): string =>
  locale.value === 'zh' ? getMeta(node.type).hintZh : getMeta(node.type).hintEn

const handleNodeDblClick = (node: WorkflowStep) => {
  selectedNodeId.value = node.id
}

const onCanvasDragOver = (e: DragEvent) => {
  if (!e.dataTransfer?.types?.includes('application/x-tg-canvas-item')) return
  e.preventDefault()
  e.dataTransfer.dropEffect = 'copy'
  isCanvasDragOver.value = true
}

const onCanvasDragLeave = (e: DragEvent) => {
  const cur = e.currentTarget as HTMLElement | null
  const rel = e.relatedTarget as Node | null
  if (cur && rel && cur.contains(rel)) return
  isCanvasDragOver.value = false
}

const onCanvasDrop = (e: DragEvent) => {
  isCanvasDragOver.value = false
  const raw = e.dataTransfer?.getData('application/x-tg-canvas-item')
  if (!raw) return
  e.preventDefault()
  let payload: { kind?: string; type?: WorkflowStepType; path?: string } | null = null
  try {
    payload = JSON.parse(raw)
  } catch {
    return
  }
  if (!payload) return
  const pt = clientToWorld(e.clientX, e.clientY)
  const x = Math.round(pt.x - NODE_W / 2)
  const y = Math.round(pt.y - NODE_H / 2)
  const nodeType: WorkflowStepType | undefined = payload.kind === 'node' ? payload.type : undefined
  if (!nodeType) return

  pushUndoSnapshot()
  pickerContext.value = null
  const prevLeaves = [...leafNodeIds.value]
  const created: WorkflowStep = createDefaultNode(nodeType, x, y, locale.value)
  nodes.value.push(created)
  if (nodes.value.length === 1) {
    edges.value.push({ id: `e_trigger_${created.id}`, source: 'trigger', target: created.id })
  } else if (prevLeaves.length === 1) {
    const srcId = prevLeaves[0]
    edges.value.push({ id: `e_${srcId}_${created.id}`, source: srcId, target: created.id })
  }
  selectedNodeId.value = created.id
  isDirty.value = true
}

// Node Picker search state
const pickerSearch = ref('')

watch(pickerContext, (ctx) => {
  if (ctx) {
    pickerSearch.value = ''
  }
})

const filteredPickerNodes = computed<NodeMeta[]>(() => {
  const q = pickerSearch.value.trim().toLowerCase()
  return nodePalette.value.filter((item) => {
    if (!q) return true
    const label = t(`workflows.step.${item.type}`).toLowerCase()
    const hint = (locale.value === 'zh' ? item.hintZh : item.hintEn).toLowerCase()
    return (
      label.includes(q) ||
      item.type.toLowerCase().includes(q) ||
      item.badge.toLowerCase().includes(q) ||
      item.badgeEn.toLowerCase().includes(q) ||
      hint.includes(q)
    )
  })
})

const openQuickAddNodePicker = () => {
  if (pickerContext.value) {
    pickerContext.value = null
    return
  }
  const ordered = getOrderedNodes()
  const sourceId = ordered.length > 0 ? ordered[ordered.length - 1].id : 'trigger'
  const box = getNodeBox(sourceId)
  pickerContext.value = {
    mode: 'append',
    sourceId,
    x: box.x + box.w + 48,
    y: Math.max(24, box.y - 40),
  }
  focusStepOnCanvas(sourceId)
}

const selectNodeTypeFromPicker = (type: WorkflowStepType, preset?: Partial<WorkflowStep>) => {
  const ctx = pickerContext.value
  if (!ctx) return
  pickerContext.value = null
  pushUndoSnapshot()

  if (ctx.mode === 'append') {
    const src = getNodeBox(ctx.sourceId)
    const yDelta = ctx.branch === 'true' ? -68 : ctx.branch === 'false' ? 68 : 0
    const created: WorkflowStep = {
      ...createDefaultNode(type, src.x + COL_GAP, Math.max(56, src.y + yDelta), locale.value),
      ...(preset || {}),
    }
    nodes.value.push(created)
    const srcNode = nodes.value.find((n) => n.id === ctx.sourceId)
    if (srcNode?.type === 'condition' && (ctx.branch === 'true' || ctx.branch === 'false')) {
      syncConditionBranchEdge(srcNode, ctx.branch, created.id)
    } else {
      edges.value.push({ id: `e_${ctx.sourceId}_${created.id}`, source: ctx.sourceId, target: created.id })
    }
    selectedNodeId.value = created.id
  } else {
    const src = getNodeBox(ctx.sourceId)
    const yDelta = ctx.branch === 'true' ? -68 : ctx.branch === 'false' ? 68 : 0
    const created: WorkflowStep = {
      ...createDefaultNode(type, src.x + COL_GAP, Math.max(56, src.y + yDelta), locale.value),
      ...(preset || {}),
    }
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
    const srcNode = nodes.value.find((n) => n.id === ctx.sourceId)
    if (srcNode?.type === 'condition' && (ctx.branch === 'true' || ctx.branch === 'false')) {
      syncConditionBranchEdge(srcNode, ctx.branch, created.id)
    } else {
      edges.value.push({
        id: `e_${ctx.sourceId}_${created.id}`,
        source: ctx.sourceId,
        target: created.id,
        ...(ctx.branch ? { branch: ctx.branch } : {}),
      })
    }
    edges.value.push({ id: `e_${created.id}_${ctx.targetId}`, source: created.id, target: ctx.targetId })
    selectedNodeId.value = created.id
  }
  requestAnimationFrame(fitView)
}

const removeEdge = (edgeId: string, e: MouseEvent) => {
  e.stopPropagation()
  pushUndoSnapshot()
  const targetEdge = edges.value.find((ed) => ed.id === edgeId)
  if (targetEdge) {
    const srcNode = nodes.value.find((n) => n.id === targetEdge.source)
    if (srcNode?.type === 'condition') {
      if (targetEdge.branch === 'true' || srcNode.true_step_id === targetEdge.target) {
        srcNode.true_step_id = ''
      }
      if (targetEdge.branch === 'false' || srcNode.false_step_id === targetEdge.target) {
        srcNode.false_step_id = ''
      }
    }
  }
  edges.value = edges.value.filter((ed) => ed.id !== edgeId)
}

const deleteNode = (nodeId: string) => {
  pushUndoSnapshot()
  const incoming = edges.value.filter((e) => e.target === nodeId)
  const outgoing = edges.value.filter((e) => e.source === nodeId)
  edges.value = edges.value.filter((e) => e.source !== nodeId && e.target !== nodeId)
  // Clear any condition branch reference pointing to the deleted node
  for (const n of nodes.value) {
    if (n.type === 'condition') {
      if (n.true_step_id === nodeId) n.true_step_id = ''
      if (n.false_step_id === nodeId) n.false_step_id = ''
    }
  }
  if (incoming.length === 1 && outgoing.length === 1) {
    const src = incoming[0].source
    const tgt = outgoing[0].target
    const br = incoming[0].branch
    if (src !== tgt && !edges.value.some((e) => e.source === src && e.target === tgt)) {
      const srcNode = nodes.value.find((n) => n.id === src)
      if (srcNode?.type === 'condition' && (br === 'true' || br === 'false')) {
        syncConditionBranchEdge(srcNode, br, tgt)
      } else {
        edges.value.push({ id: `e_${src}_${tgt}`, source: src, target: tgt })
      }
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
    ...(node.type === 'condition' ? { true_step_id: '', false_step_id: '' } : {}),
    x: (node.x ?? 300) + 40,
    y: (node.y ?? 140) + 96,
  }
  nodes.value.push(created)
  selectedNodeId.value = created.id
}

const getNodeSummary = (node: WorkflowStep): { text: string; needsConfig: boolean } => {
  const zh = locale.value === 'zh'
  switch (node.type) {
    case 'smart_checkin': {
      const hint = (node.action_hint || '').trim()
      const caps = [
        node.auto_verify !== false ? (zh ? '自动过验证' : 'Auto-verify') : '',
        node.auto_join !== false ? (zh ? '自动加群' : 'Auto-join') : '',
      ].filter(Boolean)
      const head = hint
        ? (zh ? `签到「${hint}」` : `Check-in "${hint}"`)
        : (zh ? '全自动识别签到' : 'Auto-detect check-in')
      return {
        text: caps.length ? `${head} · ${caps.join('/')}` : head,
        needsConfig: false,
      }
    }
    case 'start_bot': {
      const lines = (node.targets || node.bot_url || '')
        .split(/[\r\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean)
      if (!lines.length) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      if (lines.length === 1) {
        const short = lines[0].replace(/^https?:\/\/(t\.me|telegram\.me)\//i, '')
        return { text: short, needsConfig: false }
      }
      return { text: zh ? `${lines.length} 个机器人` : `${lines.length} bots`, needsConfig: false }
    }
    case 'leave_chat': {
      const lines = (node.targets || '')
        .split(/[\r\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean)
      const tail = node.delete_history ? (zh ? ' · 删历史' : ' · Del') : ''
      if (!lines.length) return { text: (zh ? '当前目标会话' : 'Current target') + tail, needsConfig: false }
      if (lines.length === 1) {
        return { text: `${lines[0].replace(/^https?:\/\/t\.me\//i, '')}${tail}`, needsConfig: false }
      }
      return { text: (zh ? `${lines.length} 个群/频道` : `${lines.length} chats`) + tail, needsConfig: false }
    }
    case 'manage_chat': {
      const lines = (node.targets || '')
        .split(/[\r\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean)
      const actMap: Record<string, [string, string]> = {
        delete_and_block: ['删除并拉黑', 'Delete & Block'],
        block_only: ['仅拉黑', 'Block'],
        unblock: ['解除拉黑', 'Unblock'],
        delete_history: ['仅删历史', 'Delete History'],
        mute_archive: ['静音归档', 'Mute & Archive'],
        unarchive: ['取消归档', 'Unarchive'],
      }
      const pair = actMap[node.action || 'delete_and_block'] || actMap.delete_and_block
      const lbl = zh ? pair[0] : pair[1]
      if (!lines.length) return { text: `${lbl} · ${zh ? '当前目标' : 'Current'}`, needsConfig: false }
      return { text: `${lbl} · ${zh ? `${lines.length} 个会话` : `${lines.length} chats`}`, needsConfig: false }
    }
    case 'cleanup_dialogs': {
      const types = Array.isArray(node.chat_types) && node.chat_types.length > 0 ? node.chat_types : ['group', 'channel']
      const pre = node.dry_run !== false ? (zh ? '[预览] ' : '[Dry] ') : ''
      const maxC = node.max_count || 20
      return { text: `${pre}${types.join('/')} · ≤${maxC}`, needsConfig: false }
    }
    case 'auto_join_required': {
      const parts = [
        node.auto_verify_group !== false
          ? (zh ? '自动加群 + 过验证' : 'Auto-join + Verify')
          : (zh ? '自动加群' : 'Auto-join'),
      ]
      if (node.verify_button_text?.trim()) {
        parts.push(zh ? `点「${node.verify_button_text.trim()}」` : `Click "${node.verify_button_text.trim()}"`)
      }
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
      if (autoMode) parts.push(zh ? '自动提取回复中的群' : 'Auto-extract chats')
      if (lines.length === 1) parts.push(lines[0].replace(/^https?:\/\/t\.me\//i, ''))
      else if (lines.length > 1) parts.push(zh ? `${lines.length} 个群/频道` : `${lines.length} chats`)
      if (node.auto_verify_group !== false) parts.push(zh ? '过验证' : 'Verify')
      return { text: parts.join(' · '), needsConfig: false }
    }
    case 'verify_group': {
      return {
        text: node.use_ai !== false
          ? (zh ? '按钮 / 算术 / AI / 小程序' : 'Button / Math / AI / MiniApp')
          : (zh ? '按钮 / 算术 / 小程序' : 'Button / Math / MiniApp'),
        needsConfig: false,
      }
    }
    case 'click_button': {
      const btn = (node.button_text || '').trim()
      if (!btn) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      return { text: zh ? `点击「${btn}」` : `Click "${btn}"`, needsConfig: false }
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
      if (ok) return { text: zh ? `包含: ${ok}` : `Match: ${ok}`, needsConfig: false }
      return { text: zh ? `不含: ${fail}` : `Exclude: ${fail}`, needsConfig: false }
    }
    case 'forward_message': {
      const tgt = (node.target_chat || '').trim()
      if (!tgt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const modeLabel = node.mode === 'copy'
        ? (zh ? '复制至' : 'Copy to')
        : (zh ? '转发至' : 'Forward to')
      const targetLabel = tgt === 'me' ? (zh ? '收藏夹(me)' : 'Saved Messages (me)') : tgt
      return { text: `${modeLabel} ${targetLabel}`, needsConfig: false }
    }
    case 'push_notify': {
      const title = (node.title || '').trim() || (zh ? '系统通知' : 'System Alert')
      return { text: `[${node.channel || 'default'}] ${title}`, needsConfig: false }
    }
    case 'reply_message': {
      const txt = (node.text || '').trim()
      if (!txt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const prefix = node.quote_trigger !== false
        ? (zh ? '引用回复' : 'Quote reply')
        : (zh ? '跟发' : 'Reply')
      return { text: `${prefix}: ${txt}`, needsConfig: false }
    }
    case 'ai_reply': {
      const prompt = (node.prompt || '').trim()
      if (!prompt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const act = node.action === 'reply'
        ? (zh ? '回复' : 'Reply')
        : node.action === 'forward'
          ? (zh ? '转发' : 'Forward')
          : (zh ? '推送' : 'Push')
      return { text: `AI ${act} · ${prompt}`, needsConfig: false }
    }
    case 'condition': {
      const kws = (node.keywords || '').trim()
      if (!kws) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const tId = (node.true_step_id || '').trim()
      const fId = (node.false_step_id || '').trim()
      if (tId || fId) {
        const parts: string[] = []
        if (tId) parts.push(`${zh ? '是' : 'T'}→#${String(nodeStepIndex.value[tId] || '?').padStart(2, '0')}`)
        if (fId) parts.push(`${zh ? '否' : 'F'}→#${String(nodeStepIndex.value[fId] || '?').padStart(2, '0')}`)
        return { text: `${kws} (${parts.join(' / ')})`, needsConfig: false }
      }
      const act = node.on_match === 'continue'
        ? (zh ? '命中才继续' : 'Continue on match')
        : (zh ? '命中即跳过' : 'Stop on match')
      return { text: `${act}: ${kws}`, needsConfig: false }
    }
    case 'set_var': {
      const vn = (node.var_name || '').trim()
      if (!vn) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const op = node.increment ? '+=' : '='
      return { text: `${vn} ${op} ${node.value_template || (zh ? '{提取值}' : '{extracted}')}`, needsConfig: false }
    }
    case 'run_workflow': {
      const tid = (node.target_workflow_id || '').trim()
      if (!tid) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const match = (props.availableWorkflows || []).find((w) => w.id === tid)
      return { text: `→ ${match ? match.name : tid}`, needsConfig: false }
    }
    case 'switch_target': {
      const tgt = (node.target || '').trim()
      if (!tgt) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const label = formatTargetChip(tgt)
      return {
        text: node.auto_start
          ? (zh ? `切到 ${label} + /start` : `Switch to ${label} + /start`)
          : (zh ? `切到 ${label}` : `Switch to ${label}`),
        needsConfig: false,
      }
    }
    case 'http_request': {
      const u = (node.url || '').trim()
      if (!u) return { text: t('workflows.canvas.clickToConfig'), needsConfig: true }
      const shortU = u.replace(/^https?:\/\//i, '').slice(0, 26)
      return { text: `${node.method || 'POST'} ${shortU}`, needsConfig: false }
    }
    case 'open_webapp': {
      const lbl = (node.button_text || '').trim().split(/[,，\n]/)[0].trim()
      const confirm = (node.confirm_button_text || '').trim().split(/[,，\n]/)[0].trim()
      const url = (node.webapp_url || '').trim()
      if (lbl && confirm) {
        return {
          text: zh ? `验证「${lbl}」→「${confirm}」` : `Verify "${lbl}" → "${confirm}"`,
          needsConfig: false,
        }
      }
      if (lbl) return { text: zh ? `验证「${lbl}」` : `Verify "${lbl}"`, needsConfig: false }
      if (confirm) {
        return {
          text: zh ? `过小程序验证 →「${confirm}」` : `Mini App Verify → "${confirm}"`,
          needsConfig: false,
        }
      }
      if (url) return { text: url.replace(/^https?:\/\//i, '').slice(0, 26), needsConfig: false }
      return {
        text: zh
          ? (node.optional ? '自动过验证 → 点确认（可跳过）' : '自动过验证 → 点确认')
          : (node.optional ? 'Auto Verify → Confirm (optional)' : 'Auto Verify → Confirm'),
        needsConfig: false,
      }
    }
    case 'react_message': {
      const em = (node.emojis || '👍').trim()
      const cnt = node.count || 1
      return { text: zh ? `表情 ${em} · ×${cnt}` : `React ${em} ×${cnt}`, needsConfig: false }
    }
    case 'vote_poll': {
      const kw = (node.option_text || '').trim()
      const idx = node.option_index || 1
      return {
        text: kw ? (zh ? `投票「${kw}」` : `Vote "${kw}"`) : (zh ? `投票 #${idx}` : `Vote #${idx}`),
        needsConfig: false,
      }
    }
    case 'comment_post': {
      const txt = (node.text || '').trim()
      if (node.use_ai) return { text: zh ? 'AI 拟人化评论' : 'AI comment', needsConfig: false }
      return {
        text: txt ? txt.slice(0, 26) : (zh ? '未填写评论' : 'No text'),
        needsConfig: !txt,
      }
    }
    case 'loop': {
      const maxI = node.max_iterations || 3
      const brk = (node.break_pattern || '').trim()
      return {
        text: brk
          ? (zh ? `循环 ≤${maxI} 次 (遇「${brk}」停)` : `Loop ≤${maxI} (break: ${brk})`)
          : (zh ? `循环 ≤${maxI} 次` : `Loop ≤${maxI}`),
        needsConfig: false,
      }
    }
    case 'wait':
      return { text: zh ? `等 ${node.seconds || '2'} 秒` : `Wait ${node.seconds || '2'}s`, needsConfig: false }
  }
}

const triggerTargetDisplay = computed(() => {
  if (triggerMode.value === 'monitor') {
    const kws = monitorConfig.value.keywords.trim()
    if (!kws) return locale.value === 'zh' ? '点击设置监控关键词' : 'Click to set monitor keywords'
    const first = kws.split(/[\n,，]+/).map((s) => s.trim()).filter(Boolean)
    if (locale.value === 'zh') {
      return first.length > 1 ? `监控: ${first[0]} 等 ${first.length} 词` : `监控: ${first[0]}`
    }
    return first.length > 1 ? `Monitor: ${first[0]} +${first.length - 1}` : `Monitor: ${first[0]}`
  }
  if (targetBots.value.length > 1) {
    const first = formatTargetChip(targetBots.value[0])
    return locale.value === 'zh'
      ? `${first} 等 ${targetBots.value.length} 个目标`
      : `${first} +${targetBots.value.length - 1} more`
  }
  const raw = (targetBots.value[0] || targetBotInput.value || targetBot.value || '').trim()
  if (!raw) {
    return locale.value === 'zh' ? '点击设置目标' : 'Set target bot'
  }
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
  if (triggerMode.value === 'interval') return RefreshCw
  return Hand
})

const selectTriggerMode = (mode: WorkflowTriggerMode) => {
  triggerMode.value = mode
  if (mode === 'monitor') category.value = 'monitor'
  else if (mode === 'daily' || mode === 'range' || mode === 'interval') category.value = 'scheduled'
  else category.value = 'workflow'
}

const submit = async (runAfter: boolean, testAccounts?: string[]) => {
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

  // Auto-open trigger panel if scheduled/manual workflow needs a target bot/chat
  const hasIndependentTargetStep = ordered.some(
    (s) =>
      s.enabled !== false &&
      (s.type === 'switch_target' ||
        s.type === 'join_chat' ||
        s.type === 'http_request' ||
        (s.type === 'start_bot' && Boolean(String(s.targets || s.bot_url || '').trim())) ||
        (s.type === 'leave_chat' && Boolean(String(s.targets || '').trim())) ||
        (s.type === 'manage_chat' && Boolean(String(s.targets || '').trim())) ||
        s.type === 'cleanup_dialogs' ||
        Boolean(String(s.target || '').trim()))
  )
  if (
    triggerMode.value !== 'monitor' &&
    targetBots.value.length === 0 &&
    !hasIndependentTargetStep
  ) {
    selectedNodeId.value = 'trigger'
    errorMsg.value =
      locale.value === 'zh'
        ? '请先在右侧「开始设置」填写目标机器人或群组'
        : 'Please add a target bot or chat in Trigger settings'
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
    const zh = locale.value === 'zh'
    const timeStamp = new Date().toLocaleTimeString('en-GB', { hour12: false })
    if (triggerMode.value === 'monitor') {
      const firstKw = monitorConfig.value.keywords.split(/[\n,，]+/).map((s) => s.trim()).filter(Boolean)[0] || ''
      name.value = firstKw
        ? `${zh ? '监控' : 'Monitor'}_${firstKw.slice(0, 16)}`
        : `${zh ? '监控' : 'Monitor'}_${timeStamp}`
    } else {
      const rawTarget = (targetBots.value[0] || targetBot.value || '').trim()
      if (rawTarget) {
        const cleaned = rawTarget.replace(/^https?:\/\/(t\.me|telegram\.me)\//i, '').split('?')[0].replace(/^@/, '')
        if (cleaned) {
          name.value =
            targetBots.value.length > 1
              ? (zh ? `${cleaned} 等${targetBots.value.length}目标` : `${cleaned} +${targetBots.value.length - 1}`)
              : (zh ? `${cleaned} 任务` : `${cleaned} Workflow`)
        } else {
          name.value = `${zh ? '任务' : 'Workflow'}_${timeStamp}`
        }
      } else {
        name.value = `${zh ? '任务' : 'Workflow'}_${timeStamp}`
      }
    }
  }

  const finalCategory: WorkflowCategory =
    triggerMode.value === 'monitor'
      ? 'monitor'
      : triggerMode.value === 'daily' || triggerMode.value === 'range' || triggerMode.value === 'interval'
        ? 'scheduled'
        : 'workflow'

  const token = getAuthToken()
  const payload = {
    name: name.value.trim(),
    description: description.value.trim(),
    category: finalCategory,
    tags: tagsText.value
      .split(/[,，\s]+/)
      .map((s) => s.trim().replace(/^#+/, ''))
      .filter(Boolean),
    target_bot: targetBots.value[0] || '',
    target_bots: [...targetBots.value],
    target_interval: targetInterval.value.trim() || '2-5',
    continue_on_target_error: continueOnTargetError.value,
    auto_start_target: autoStartTarget.value,
    account_names: allAccountsMode.value ? ['*'] : selectedAccounts.value,
    account_interval: accountInterval.value.trim() || '2-5',
    shuffle_accounts: shuffleAccounts.value,
    max_accounts_per_run: Math.max(0, Math.min(500, Number(maxAccountsPerRun.value || 0))),
    referral_mode: referralMode.value,
    referral_var: referralVar.value.trim() || 'ref_link',
    auto_reschedule_cooldown: autoRescheduleCooldown.value,
    snipe_enabled: snipeEnabled.value,
    snipe_time: snipeTime.value.trim(),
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

// Prevent overlap between the right inspector and bottom-right log drawer on compact viewports
watch(
  () => props.logDrawerOpen,
  (opened) => {
    if (opened && typeof window !== 'undefined' && window.innerHeight < 920 && selectedNodeId.value) {
      selectedNodeId.value = null
    }
  }
)
</script>

<template>
  <div class="relative flex flex-col h-full w-full canvas-grid overflow-hidden">
    <!-- ==================== FLAT STUDIO SUB-HEADER (44px) ==================== -->
    <div class="shrink-0 h-11 px-2 sm:px-3 border-b border-[var(--tg-border)] bg-[var(--tg-surface)] flex items-center justify-between gap-1.5 sm:gap-2 z-30">
      <!-- Left: Back + Editable Title + Library Toggle -->
      <div class="flex items-center gap-1.5 sm:gap-2 min-w-0 flex-1">
        <slot name="switcher"></slot>
        <div class="flex items-center gap-1.5 flex-1 min-w-0 sm:max-w-[340px]">
          <span
            class="w-1.5 h-1.5 rounded-full shrink-0"
            :class="isRunning ? 'bg-emerald-400 animate-pulse' : isDirty ? 'bg-amber-400' : 'bg-emerald-400/75'"
          ></span>
          <input
            v-model="name"
            @keydown.enter.prevent="($event.target as HTMLInputElement)?.blur()"
            :placeholder="locale === 'zh' ? '未命名任务...' : 'Untitled workflow...'"
            class="min-w-0 w-full h-7 px-2 rounded text-[13px] font-medium text-[var(--tg-text)] bg-transparent border border-transparent hover:border-[var(--tg-border)] focus:border-[var(--tg-accent)] focus:bg-[var(--tg-bg)] outline-none transition-colors truncate"
            :title="locale === 'zh' ? '点击直接重命名任务' : 'Click to rename'"
          />
        </div>
      </div>

      <!-- Right: Undo/Redo + AI + Save + Debug -->
      <div class="flex items-center gap-1.5 shrink-0">
        <div v-if="undoStack.length > 0 || redoStack.length > 0" class="hidden md:flex items-center gap-0.5 pr-1.5 mr-0.5 border-r border-[var(--tg-border)]">
          <button
            type="button"
            @click="handleUndo"
            :disabled="undoStack.length === 0"
            class="tg-dock-btn inline-flex items-center justify-center w-7 h-7 rounded text-xs disabled:opacity-30"
            :title="locale === 'zh' ? '撤销 (Ctrl+Z)' : 'Undo (Ctrl+Z)'"
            :aria-label="locale === 'zh' ? '撤销' : 'Undo'"
          >
            <Undo2 class="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            @click="handleRedo"
            :disabled="redoStack.length === 0"
            class="tg-dock-btn inline-flex items-center justify-center w-7 h-7 rounded text-xs disabled:opacity-30"
            :title="locale === 'zh' ? '重做 (Ctrl+Y)' : 'Redo (Ctrl+Y)'"
            :aria-label="locale === 'zh' ? '重做' : 'Redo'"
          >
            <Redo2 class="w-3.5 h-3.5" />
          </button>
        </div>

        <button
          type="button"
          @click="openQuickAddNodePicker"
          class="hidden md:inline-flex lg:hidden tg-dock-btn items-center justify-center gap-1 h-7.5 px-2.5 rounded text-xs font-medium"
          :title="locale === 'zh' ? '添加节点' : 'Add node'"
        >
          <Plus class="w-3.5 h-3.5 text-emerald-400" />
          <span>{{ locale === 'zh' ? '节点' : 'Node' }}</span>
        </button>

        <button
          v-if="props.workflow?.id"
          type="button"
          @click="showVersionsModal = true"
          class="tg-dock-btn inline-flex items-center justify-center gap-1 h-7.5 w-7.5 sm:w-auto sm:px-2 rounded text-xs font-medium"
          :title="locale === 'zh' ? '历史版本与一键回滚' : 'Version History & Rollback'"
          :aria-label="locale === 'zh' ? '历史版本' : 'Versions'"
        >
          <History class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
          <span class="hidden md:inline">{{ locale === 'zh' ? '版本' : 'History' }}</span>
        </button>

        <button
          type="button"
          @click="showAiModal = true"
          class="tg-dock-btn inline-flex items-center justify-center gap-1.5 h-7.5 px-2 sm:px-2.5 rounded text-xs font-medium"
          :title="locale === 'zh' ? 'AI 一句话建任务' : 'AI Flow Generator'"
        >
          <Sparkles class="w-3.5 h-3.5 text-emerald-400" />
          <span class="hidden sm:inline">{{ locale === 'zh' ? 'AI 生成' : 'AI' }}</span>
        </button>

        <button
          type="button"
          @click="submit(false)"
          :disabled="saving"
          class="tg-btn-secondary inline-flex items-center gap-1.5 h-7.5 px-2.5 sm:px-3 rounded text-xs disabled:opacity-50"
          :class="isDirty ? '!border-amber-500/45 !text-amber-400' : ''"
          :title="isDirty ? (locale === 'zh' ? '有未保存的更改 (Ctrl+S)' : 'Unsaved changes (Ctrl+S)') : (locale === 'zh' ? '保存 (Ctrl+S)' : 'Save (Ctrl+S)')"
        >
          <Save class="w-3.5 h-3.5 hidden sm:block" :class="isDirty ? 'text-amber-400' : 'text-[var(--tg-muted)]'" />
          <span>{{ saving ? t('workflows.saving') : t('common.save') }}</span>
          <span v-if="isDirty && !saving" class="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0"></span>
        </button>

        <button
          v-if="props.isRunning"
          type="button"
          @click="emit('stop-debug')"
          class="inline-flex items-center gap-1.5 h-7.5 px-3 rounded text-xs font-medium bg-rose-500/18 text-rose-300 border border-rose-500/35 hover:bg-rose-500/25 transition-colors"
          :title="locale === 'zh' ? '停止当前调试运行' : 'Stop debug run'"
        >
          <Square class="w-2.5 h-2.5 fill-current" />
          <span>{{ locale === 'zh' ? '停止' : 'Stop' }}</span>
        </button>
        <div
          v-else
          ref="debugAccountMenuRef"
          class="relative inline-flex items-stretch shrink-0"
        >
          <button
            type="button"
            @click="debugAccountMenuOpen = false; submit(true)"
            :disabled="saving"
            class="inline-flex items-center gap-1.5 h-7.5 px-3 sm:px-3.5 text-xs tg-accent-btn disabled:opacity-50"
            :class="triggerMode !== 'monitor' && accountOptions.length > 1 ? 'rounded-l' : 'rounded'"
            :title="locale === 'zh' ? '保存并试运行调试' : 'Save & debug run'"
          >
            <Play class="w-3 h-3 fill-current" />
            <span>{{ locale === 'zh' ? '调试' : 'Debug' }}</span>
          </button>
          <button
            v-if="triggerMode !== 'monitor' && accountOptions.length > 1"
            type="button"
            :disabled="saving"
            @click="debugAccountMenuOpen = !debugAccountMenuOpen"
            class="h-7.5 w-6 rounded-r border-l border-emerald-950/25 tg-accent-btn inline-flex items-center justify-center disabled:opacity-50"
            :title="locale === 'zh' ? '选择单个账号试跑' : 'Debug with a single account'"
            :aria-label="locale === 'zh' ? '选择调试账号' : 'Pick debug account'"
            :aria-expanded="debugAccountMenuOpen"
          >
            <ChevronDown class="w-3 h-3" />
          </button>
          <div
            v-if="debugAccountMenuOpen"
            role="menu"
            class="absolute right-0 top-full mt-1.5 z-50 w-52 max-h-64 overflow-y-auto rounded tg-glass p-1 text-xs space-y-0.5"
          >
            <button
              type="button"
              role="menuitem"
              @click="debugAccountMenuOpen = false; submit(true)"
              class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-2"
            >
              <Play class="w-3 h-3 text-emerald-400 shrink-0" />
              <span class="truncate font-medium">{{ locale === 'zh' ? '全部绑定账号调试' : 'All bound accounts' }}</span>
            </button>
            <div class="my-1 border-t border-[var(--tg-border)]"></div>
            <button
              v-for="acc in accountOptions"
              :key="`dbg_${acc.value}`"
              type="button"
              role="menuitem"
              @click="debugAccountMenuOpen = false; submit(true, [acc.value])"
              class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] font-mono truncate"
            >
              {{ acc.label }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Floating Error Toast Banner -->
    <div
      v-if="errorMsg"
      class="absolute top-14 left-1/2 -translate-x-1/2 z-40 max-w-lg px-4 py-2 rounded text-xs text-rose-400 tg-glass !border-rose-500/45 flex items-center gap-3"
    >
      <span>{{ errorMsg }}</span>
      <button type="button" @click="errorMsg = ''" :aria-label="locale === 'zh' ? '关闭错误提示' : 'Dismiss error'" class="text-rose-400 hover:text-rose-300 shrink-0">
        <X class="w-3.5 h-3.5" />
      </button>
    </div>

    <!-- ==================== UNIFIED CANVAS-FIRST AUTOMATION STUDIO ==================== -->
    <div class="relative flex-1 min-h-0 flex flex-col lg:flex-row overflow-hidden">
      <!-- Left Persistent Node Studio Sidebar (lg+) -->
      <WorkflowStudioSidebar
        ref="studioSidebarRef"
        :nodePalette="nodePalette"
        @append-node="quickAppendStep($event)"
      />

      <!-- ==================== MOBILE VERTICAL FLOW (< md) ==================== -->
      <WorkflowMobileFlowView
        :orderedNodes="orderedNodes"
        :nodePalette="nodePalette"
        :selectedNodeId="selectedNodeId"
        :isRunning="isRunning"
        :activeStepId="activeStepId"
        :failedStepId="failedStepId"
        :completedStepIds="completedStepIds"
        :workflowName="name"
        :triggerIcon="triggerIcon"
        :triggerTargetDisplay="triggerTargetDisplay"
        :triggerScheduleLabel="triggerScheduleLabel"
        :triggerAccountSummary="triggerAccountSummary"
        :autoStartTarget="autoStartTarget"
        :starterScenarios="starterScenarios"
        :getMeta="getMeta"
        :getNodeSummary="getNodeSummary"
        @select-node="selectedNodeId = $event"
        @insert-at="mobileInsertAt"
        @move-order="moveStepOrder"
        @delete-node="deleteNode"
        @append-step="quickAppendStep"
        @append-branch="mobileAppendBranch"
        @apply-starter="applyStarterScenario"
      />

      <!-- ==================== DESKTOP FLAT DOT-GRID CANVAS (md+) ==================== -->
      <div
        ref="canvasRef"
        @pointerdown="startCanvasPan"
        @dblclick.self="fitView"
        @contextmenu="openCanvasContextMenu"
        @wheel="onWheel"
        @dragover="onCanvasDragOver"
        @dragleave="onCanvasDragLeave"
        @drop="onCanvasDrop"
        class="hidden md:block relative flex-1 min-w-0 overflow-hidden select-none canvas-grid transition-shadow"
        :class="[
          isPanning ? 'cursor-grabbing' : spacePanning ? 'cursor-grab' : 'cursor-default',
          isCanvasDragOver ? 'ring-2 ring-inset ring-emerald-500/60 bg-emerald-500/[0.03]' : '',
        ]"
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
                <path d="M 0 1.5 L 9 5 L 0 8.5 z" class="fill-slate-400 dark:fill-slate-500" />
              </marker>
            </defs>

            <g v-for="edge in renderedEdges" :key="edge.id">
              <path
                :d="edge.path"
                fill="none"
                :stroke-width="isRunning ? 2.5 : 2"
                :class="
                  edge.branch === 'true'
                    ? isRunning ? 'stroke-emerald-400 edge-flowing' : 'stroke-emerald-500/80'
                    : edge.branch === 'false'
                      ? isRunning ? 'stroke-rose-400 edge-flowing' : 'stroke-rose-500/80'
                      : isRunning
                        ? 'stroke-emerald-500 edge-flowing'
                        : 'stroke-slate-400/65 dark:stroke-slate-400/35'
                "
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
                class="stroke-slate-400/50 dark:stroke-slate-400/28"
              />
            </g>

            <!-- Condition Open Branch Stubs (True = Emerald Upper, False = Rose Lower) -->
            <g v-for="stub in conditionOpenBranches" :key="`cstub_${stub.nodeId}_${stub.branch}`">
              <path
                :d="makeBezierPath(stub.x1, stub.y1, stub.x2, stub.y2)"
                fill="none"
                stroke-width="1.5"
                stroke-dasharray="4 4"
                :class="stub.branch === 'true' ? 'stroke-emerald-500/60' : 'stroke-rose-500/60'"
              />
            </g>

            <path
              v-if="connectingFrom"
              :d="draftConnectionPath"
              fill="none"
              stroke-width="2"
              stroke-dasharray="5 4"
              :class="
                connectingBranch === 'true'
                  ? 'stroke-emerald-400'
                  : connectingBranch === 'false'
                    ? 'stroke-rose-400'
                    : 'stroke-emerald-400'
              "
            />
          </svg>

          <!-- Edge Midpoint Controls (Branch Tag + Insert / × Disconnect) -->
          <div
            v-for="edge in renderedEdges"
            :key="`ctrl_${edge.id}`"
            class="absolute -translate-x-1/2 -translate-y-1/2 flex items-center gap-0.5 group z-10"
            :style="{ left: `${edge.midX}px`, top: `${edge.midY}px` }"
          >
            <span
              v-if="edge.branch === 'true' || edge.branch === 'false'"
              class="px-1.5 h-5 inline-flex items-center rounded text-[10px] font-semibold border pointer-events-none select-none"
              :class="
                edge.branch === 'true'
                  ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/40'
                  : 'bg-rose-500/15 text-rose-400 border-rose-500/40'
              "
            >
              {{ edge.branch === 'true' ? (locale === 'zh' ? '是' : 'T') : (locale === 'zh' ? '否' : 'F') }}
            </span>
            <button
              type="button"
              @pointerdown.stop
              @click="openInsertPicker(edge, edge.midX, edge.midY, $event)"
              class="w-5 h-5 flex items-center justify-center rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-emerald-400 hover:border-emerald-500 shadow-xs transition-all"
              :title="t('workflows.canvas.insertNode')"
            >
              <Plus class="w-3 h-3" />
            </button>
            <button
              type="button"
              @pointerdown.stop
              @click="removeEdge(edge.id, $event)"
              class="w-4 h-4 hidden group-hover:flex items-center justify-center rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-rose-400 hover:border-rose-400 shadow-xs transition-all"
              :title="t('workflows.canvas.deleteEdge')"
            >
              <X class="w-2.5 h-2.5" />
            </button>
          </div>

          <!-- Trigger Start Node -->
          <div
            @pointerdown="startNodeDrag('trigger', $event)"
            class="absolute rounded tg-node border transition-all cursor-pointer flex flex-col justify-between p-2.5 pt-3 z-20"
            :class="[
              isRunning ? 'node-running-glow' : '',
              selectedNodeId === 'trigger'
                ? 'border-emerald-500 ring-2 ring-emerald-500/20'
                : 'border-[var(--tg-border)] hover:border-[var(--tg-border-strong)]',
            ]"
            :style="{
              left: `${triggerPos.x}px`,
              top: `${triggerPos.y}px`,
              width: `${TRIGGER_W}px`,
              height: `${TRIGGER_H}px`,
            }"
          >
            <div class="absolute inset-x-0 top-0 h-[2px] bg-amber-500 pointer-events-none"></div>
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-2 min-w-0">
                <div class="w-7 h-7 rounded flex items-center justify-center shrink-0 bg-amber-500/15 text-amber-400 border border-amber-500/35">
                  <component :is="triggerIcon" class="w-3.5 h-3.5" />
                </div>
                <div class="min-w-0">
                  <div class="text-xs font-semibold text-[var(--tg-text)] leading-tight truncate">{{ name.trim() || triggerTargetDisplay }}</div>
                  <div class="text-[10px] text-[var(--tg-muted)] mt-0.5 truncate">{{ name.trim() ? triggerTargetDisplay : (locale === 'zh' ? '触发起点' : 'Start') }}</div>
                </div>
              </div>
              <span class="text-[10px] font-mono text-[var(--tg-muted)] shrink-0">#00</span>
            </div>

            <div class="pt-1.5 border-t border-[var(--tg-divider)] flex items-center justify-between gap-2 text-[10px]">
              <span class="font-mono text-[var(--tg-text)]/85 truncate">{{ triggerScheduleLabel }}</span>
              <span class="text-[var(--tg-muted)] truncate">{{ triggerAccountSummary }}{{ autoStartTarget ? ' · /start' : '' }}</span>
            </div>

            <button
              type="button"
              @pointerdown="startConnect('trigger', $event)"
              class="absolute -right-1.5 top-1/2 -translate-y-1/2 w-3 h-3 rounded-full bg-[var(--tg-surface)] border-2 border-emerald-500 hover:scale-125 transition-transform cursor-crosshair"
              :title="locale === 'zh' ? '拖拽连线' : 'Drag to connect'"
            />
          </div>

          <!-- Task Nodes (Modern Elevated Cards) -->
          <div
            v-for="node in nodes"
            :key="node.id"
            @pointerdown="startNodeDrag(node.id, $event)"
            @dblclick.stop="handleNodeDblClick(node)"
            @contextmenu="openNodeContextMenu(node.id, $event)"
            @pointerenter="connectingFrom && (hoveredTargetId = node.id)"
            @pointerleave="hoveredTargetId === node.id && (hoveredTargetId = null)"
            class="group absolute rounded tg-node border transition-all cursor-pointer flex flex-col justify-between p-2.5 pt-3 z-20"
            :class="[
              activeStepId === node.id
                ? 'node-running-glow border-emerald-500 ring-2 ring-emerald-500/30'
                : failedStepId === node.id
                  ? 'border-rose-500 ring-2 ring-rose-500/30'
                  : isRunning && !activeStepId && node.enabled !== false
                    ? 'node-running-glow'
                    : '',
              selectedNodeId === node.id
                ? 'border-emerald-500 ring-2 ring-emerald-500/20'
                : completedStepIds?.includes(node.id) && failedStepId !== node.id
                  ? 'border-emerald-500/45'
                  : 'border-[var(--tg-border)] hover:border-[var(--tg-border-strong)]',
              hoveredTargetId === node.id ? 'ring-2 ring-emerald-500' : '',
              !node.enabled ? 'opacity-45' : '',
            ]"
            :style="{
              left: `${node.x ?? 0}px`,
              top: `${node.y ?? 0}px`,
              width: `${NODE_W}px`,
              height: `${NODE_H}px`,
            }"
          >
            <!-- Category Top Edge Accent -->
            <div
              class="absolute inset-x-0 top-0 h-[2px] pointer-events-none"
              :style="{ backgroundColor: getMeta(node.type).hex }"
            ></div>
            <!-- Left Input Port -->
            <div
              class="absolute -left-1.5 top-1/2 -translate-y-1/2 w-3 h-3 rounded-full bg-[var(--tg-surface)] border-2 border-[var(--tg-border-strong)] transition-transform"
              :class="hoveredTargetId === node.id ? 'border-emerald-500 scale-125 bg-emerald-500/25' : ''"
            />

            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-2 min-w-0">
                <div
                  class="w-7 h-7 rounded flex items-center justify-center shrink-0"
                  :style="{
                    background: `${getMeta(node.type).hex}20`,
                    color: getMeta(node.type).hex,
                    border: `1px solid ${getMeta(node.type).hex}45`,
                  }"
                >
                  <component :is="getMeta(node.type).icon" class="w-3.5 h-3.5" />
                </div>
                <div class="min-w-0">
                  <div class="text-xs font-semibold text-[var(--tg-text)] leading-tight truncate">
                    {{ getCanvasNodeTitle(node) }}
                  </div>
                  <div class="text-[10px] font-mono text-[var(--tg-muted)] mt-0.5 flex items-center gap-1.5">
                    <span>{{ getCanvasNodeSublabel(node) }}</span>
                    <span
                      v-if="nodeTargetBadge(node)"
                      class="text-emerald-400 truncate max-w-[78px]"
                      :title="effectiveTargetByNodeId[node.id]"
                    >
                      {{ nodeTargetBadge(node) }}
                    </span>
                  </div>
                </div>
              </div>

              <div class="flex items-center gap-1 shrink-0">
                <span
                  v-if="activeStepId === node.id"
                  class="px-1.5 py-0.5 rounded text-[9px] font-mono bg-emerald-500/20 text-emerald-300 border border-emerald-400/40 animate-pulse"
                >{{ locale === 'zh' ? '执行中' : 'RUN' }}</span>
                <span
                  v-else-if="failedStepId === node.id"
                  class="px-1.5 py-0.5 rounded text-[9px] font-mono bg-rose-500/20 text-rose-300 border border-rose-400/40"
                >{{ locale === 'zh' ? '报错' : 'ERR' }}</span>
                <span
                  v-else
                  class="w-1.5 h-1.5 rounded-full"
                  :class="
                    completedStepIds?.includes(node.id)
                      ? 'bg-emerald-400'
                      : getNodeSummary(node).needsConfig
                        ? 'bg-amber-400'
                        : 'bg-emerald-400'
                  "
                ></span>
                <span class="text-[10px] font-mono text-[var(--tg-muted)]">
                  #{{ String(nodeStepIndex[node.id] || '').padStart(2, '0') }}
                </span>
              </div>
            </div>

            <div class="pt-2 border-t border-[var(--tg-divider)] space-y-0.5">
              <div
                class="text-[11px] font-mono truncate"
                :class="getNodeSummary(node).needsConfig ? 'text-amber-400' : 'text-[var(--tg-text)]/85'"
              >
                {{ getCanvasNodeLine1(node) }}
              </div>
              <div class="text-[10.5px] text-[var(--tg-muted)] truncate">
                {{ getCanvasNodeLine2(node) }}
              </div>
            </div>

            <!-- Quick Hover Actions (Flat) -->
            <div class="hidden group-hover:flex items-center gap-0.5 absolute -top-3.5 right-2 rounded bg-[var(--tg-surface)] border border-[var(--tg-border-strong)] px-1 py-0.5">
              <button
                type="button"
                @pointerdown.stop
                @click.stop="duplicateNode(node)"
                class="p-0.5 text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer"
                :title="locale === 'zh' ? '复制节点 (Ctrl+D)' : 'Duplicate (Ctrl+D)'"
              >
                <Copy class="w-3 h-3" />
              </button>
              <button
                type="button"
                @pointerdown.stop
                @click.stop="node.enabled = !node.enabled"
                class="p-0.5 text-[var(--tg-muted)] hover:text-emerald-400 cursor-pointer"
                :title="node.enabled ? t('workflows.disableStep') : t('workflows.enableStep')"
              >
                <Power class="w-3 h-3" />
              </button>
              <button
                type="button"
                @pointerdown.stop
                @click.stop="deleteNode(node.id)"
                class="p-0.5 text-[var(--tg-muted)] hover:text-rose-400 cursor-pointer"
                :title="t('workflows.delete')"
              >
                <Trash2 class="w-3 h-3" />
              </button>
            </div>

            <!-- Per-Step Delay Badge Right Below Node -->
            <button
              v-if="node.delay_after"
              type="button"
              @pointerdown.stop
              @click.stop="selectedNodeId = node.id"
              class="absolute -bottom-5 left-1/2 -translate-x-1/2 inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-mono border whitespace-nowrap bg-amber-500/15 text-amber-300 border-amber-500/35"
            >
              <Clock class="w-2.5 h-2.5" />
              <span>{{ locale === 'zh' ? `延迟 ${node.delay_after}s` : `Delay ${node.delay_after}s` }}</span>
            </button>

            <!-- Right Output Port(s): Dual True/False Ports for Condition, Single Port for Regular Nodes -->
            <template v-if="node.type === 'condition'">
              <button
                type="button"
                @pointerdown="startConnect(node.id, $event, 'true')"
                class="absolute -right-1.5 top-[30%] -translate-y-1/2 w-3 h-3 rounded-full bg-[var(--tg-surface)] border-2 border-emerald-500 hover:bg-emerald-500 hover:scale-125 transition-all cursor-crosshair"
                :title="locale === 'zh' ? '拖拽连线：条件满足 (是)' : 'Drag True branch'"
              />
              <button
                type="button"
                @pointerdown="startConnect(node.id, $event, 'false')"
                class="absolute -right-1.5 top-[72%] -translate-y-1/2 w-3 h-3 rounded-full bg-[var(--tg-surface)] border-2 border-rose-500 hover:bg-rose-500 hover:scale-125 transition-all cursor-crosshair"
                :title="locale === 'zh' ? '拖拽连线：条件不满足 (否)' : 'Drag False branch'"
              />
            </template>
            <button
              v-else
              type="button"
              @pointerdown="startConnect(node.id, $event)"
              class="absolute -right-1.5 top-1/2 -translate-y-1/2 w-3 h-3 rounded-full bg-[var(--tg-surface)] border-2 border-emerald-500/80 hover:border-emerald-500 hover:bg-emerald-500 hover:scale-125 transition-all cursor-crosshair"
              :title="locale === 'zh' ? '拖拽连线到下一步' : 'Drag to connect to next step'"
            />
          </div>

          <!-- End-of-Chain Quick-Add (+) -->
          <button
            v-for="leafId in leafNodeIds"
            :key="`add_${leafId}`"
            type="button"
            @pointerdown.stop
            @click="openAppendPicker(leafId, $event)"
            class="absolute -translate-y-1/2 w-8 h-8 rounded-full flex items-center justify-center bg-[var(--tg-surface)] border border-dashed border-[var(--tg-border-strong)] text-[var(--tg-muted)] hover:text-emerald-400 hover:border-solid hover:border-emerald-400 shadow-xs transition-all z-20"
            :style="{
              left: `${getNodeBox(leafId).x + getNodeBox(leafId).w + 42}px`,
              top: `${getNodeBox(leafId).y + getNodeBox(leafId).h / 2}px`,
            }"
            :title="t('workflows.canvas.addNode')"
          >
            <Plus class="w-4 h-4" />
          </button>

          <!-- Empty-Canvas Quick-Start Scenario Cards (Extracted Component) -->
          <WorkflowStarterCards
            v-if="nodes.length === 0 && !pickerContext"
            :scenarios="starterScenarios"
            :left="triggerPos.x + TRIGGER_W + 92"
            :top="Math.max(40, triggerPos.y - 36)"
            @apply="applyStarterScenario"
          />

          <!-- Condition Dual-Branch Quick-Add Buttons (+ 是 / + 否) -->
          <button
            v-for="stub in conditionOpenBranches"
            :key="`cadd_${stub.nodeId}_${stub.branch}`"
            type="button"
            @pointerdown.stop
            @click="openAppendPicker(stub.nodeId, $event, stub.branch)"
            class="absolute -translate-y-1/2 h-6 px-2 rounded border border-dashed text-[10px] font-semibold inline-flex items-center gap-0.5 bg-[var(--tg-surface)] shadow-xs transition-all z-20"
            :class="
              stub.branch === 'true'
                ? 'border-emerald-500/50 text-emerald-400 hover:border-solid hover:bg-emerald-500/15'
                : 'border-rose-500/50 text-rose-400 hover:border-solid hover:bg-rose-500/15'
            "
            :style="{
              left: `${stub.x2}px`,
              top: `${stub.y2}px`,
            }"
            :title="stub.branch === 'true' ? (locale === 'zh' ? '添加「满足条件 (是)」分支节点' : 'Add True branch step') : (locale === 'zh' ? '添加「不满足条件 (否)」分支节点' : 'Add False branch step')"
          >
            <Plus class="w-3 h-3" />
            <span>{{ stub.branch === 'true' ? (locale === 'zh' ? '是' : 'True') : (locale === 'zh' ? '否' : 'False') }}</span>
          </button>

          <!-- Unified Node Picker Popover -->
          <div
            v-if="pickerContext"
            @pointerdown.stop
            @wheel.stop
            class="absolute z-40 w-[464px] max-w-[92vw] rounded tg-glass py-1.5 overflow-hidden"
            :style="{ left: `${pickerContext.x}px`, top: `${pickerContext.y}px` }"
          >
            <div class="px-2.5 pt-1 pb-2 border-b border-[var(--tg-border)] flex items-center gap-2">
              <div class="relative flex-1 min-w-0">
                <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  v-model="pickerSearch"
                  :placeholder="locale === 'zh' ? '搜索 Telegram 或流程节点...' : 'Search Telegram or flow nodes...'"
                  class="tg-input w-full h-8 pl-8 pr-7 rounded text-xs"
                  autofocus
                />
                <button
                  v-if="pickerSearch"
                  type="button"
                  @click="pickerSearch = ''"
                  class="absolute right-1.5 top-1/2 -translate-y-1/2 w-5 h-5 rounded inline-flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
                >
                  <X class="w-3 h-3" />
                </button>
              </div>
              <button
                type="button"
                @click="pickerContext = null"
                class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center shrink-0"
                :aria-label="locale === 'zh' ? '关闭节点面板' : 'Close picker'"
              >
                <X class="w-3.5 h-3.5" />
              </button>
            </div>

            <div class="max-h-[420px] overflow-y-auto p-1.5 space-y-2">
              <div v-if="filteredPickerNodes.length > 0" class="grid grid-cols-2 gap-1">
                <button
                  v-for="item in filteredPickerNodes"
                  :key="item.type"
                  type="button"
                  @click="selectNodeTypeFromPicker(item.type)"
                  class="w-full text-left px-2.5 py-2 rounded flex items-start gap-2 hover:bg-[var(--tg-subtle)] border border-transparent hover:border-[var(--tg-border)] transition-colors"
                >
                  <div class="w-6.5 h-6.5 flex items-center justify-center shrink-0 mt-0.5" :class="item.iconClass">
                    <component :is="item.icon" class="w-3.5 h-3.5" />
                  </div>
                  <div class="min-w-0 flex-1">
                    <div class="text-xs font-medium text-[var(--tg-text)] truncate">
                      {{ t(`workflows.step.${item.type}`) }}
                    </div>
                    <div class="text-[10px] text-[var(--tg-muted)] leading-snug mt-0.5 line-clamp-2">
                      {{ locale === 'zh' ? item.hintZh : item.hintEn }}
                    </div>
                  </div>
                </button>
              </div>

              <div
                v-if="filteredPickerNodes.length === 0"
                class="py-8 text-center text-xs text-[var(--tg-muted)]"
              >
                {{ locale === 'zh' ? '无匹配节点' : 'No matching nodes' }}
              </div>
            </div>
          </div>
        </div>

        <!-- Right-Click Context Menu (Extracted Component) -->
        <WorkflowCanvasContextMenu
          v-if="contextMenu"
          :x="contextMenu.x"
          :y="contextMenu.y"
          :nodeId="contextMenu.nodeId"
          :nodeEnabled="nodes.find((x) => x.id === contextMenu?.nodeId)?.enabled !== false"
          :hasCopiedNode="Boolean(copiedNodeSnapshot)"
          @copy-node="if (contextMenu?.nodeId) copySelectedNode(contextMenu.nodeId); contextMenu = null"
          @duplicate-node="() => { const n = nodes.find((x) => x.id === contextMenu?.nodeId); if (n) duplicateNode(n); contextMenu = null }"
          @toggle-node-enabled="() => { const n = nodes.find((x) => x.id === contextMenu?.nodeId); if (n) { pushUndoSnapshot(); n.enabled = !n.enabled } contextMenu = null }"
          @delete-node="if (contextMenu?.nodeId) deleteNode(contextMenu.nodeId); contextMenu = null"
          @paste-node="pasteCopiedNode(); contextMenu = null"
          @auto-layout="autoLayout(); contextMenu = null"
          @fit-view="fitView(); contextMenu = null"
        />

        <!-- ==================== MODERN FLOATING CENTER ZOOM & CANVAS DOCK ==================== -->
        <div
          @pointerdown.stop
          class="absolute bottom-4 left-1/2 -translate-x-1/2 z-30 flex items-center pointer-events-none"
        >
          <div class="pointer-events-auto h-8 px-1 flex items-center gap-0.5 tg-glass rounded text-xs text-[var(--tg-text)]">
            <button
              type="button"
              @click="zoom = Math.max(0.5, Number((zoom - 0.1).toFixed(2)))"
              class="tg-dock-btn w-6.5 h-6.5 rounded flex items-center justify-center"
              :aria-label="locale === 'zh' ? '缩小画布' : 'Zoom out'"
              :title="locale === 'zh' ? '缩小画布' : 'Zoom out'"
            >
              <ZoomOut class="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              @click="fitView"
              class="tg-dock-btn h-6.5 px-1.5 rounded font-mono text-[11px] min-w-[40px] inline-flex items-center justify-center"
              :title="locale === 'zh' ? '点击重置缩放与居中 (F)' : 'Fit view (F)'"
            >
              {{ Math.round(zoom * 100) }}%
            </button>
            <button
              type="button"
              @click="zoom = Math.min(1.5, Number((zoom + 0.1).toFixed(2)))"
              class="tg-dock-btn w-6.5 h-6.5 rounded flex items-center justify-center"
              :aria-label="locale === 'zh' ? '放大画布' : 'Zoom in'"
              :title="locale === 'zh' ? '放大画布' : 'Zoom in'"
            >
              <ZoomIn class="w-3.5 h-3.5" />
            </button>
            <div class="w-px h-3.5 bg-[var(--tg-border)] mx-0.5"></div>
            <button
              type="button"
              @click="autoLayout"
              class="tg-dock-btn px-2 h-6.5 rounded text-xs inline-flex items-center gap-1 whitespace-nowrap"
              :title="t('workflows.canvas.autoLayout')"
            >
              <LayoutGrid class="w-3.5 h-3.5" />
              <span class="hidden xl:inline">{{ locale === 'zh' ? '对齐' : 'Align' }}</span>
            </button>
            <div v-if="orderedNodes.length > 0" class="relative flex items-center">
              <div class="w-px h-3.5 bg-[var(--tg-border)] mx-0.5"></div>
              <button
                type="button"
                @click="showNodeNav = !showNodeNav"
                class="px-2 h-6.5 rounded text-xs inline-flex items-center gap-1 whitespace-nowrap transition-colors"
                :class="
                  showNodeNav
                    ? 'bg-[var(--tg-subtle)] text-[var(--tg-text)]'
                    : 'tg-dock-btn'
                "
                :title="locale === 'zh' ? '快速定位任意节点' : 'Quick jump to node'"
              >
                <Compass class="w-3.5 h-3.5" :class="showNodeNav ? 'text-emerald-400' : ''" />
                <span class="font-mono text-[11px]">{{ orderedNodes.length }}</span>
              </button>
              <div
                v-if="showNodeNav"
                class="absolute left-0 bottom-10 w-56 max-h-60 overflow-y-auto tg-glass rounded p-1.5 space-y-0.5 z-50"
              >
                <div class="px-2 py-1 text-[10px] font-medium text-[var(--tg-muted)] border-b border-[var(--tg-border)] mb-1">
                  {{ locale === 'zh' ? '点击跳转定位节点' : 'Jump to Node' }}
                </div>
                <button
                  type="button"
                  @click="focusStepOnCanvas('trigger'); showNodeNav = false"
                  class="w-full px-2 py-1.5 rounded text-left text-[11px] flex items-center gap-2 hover:bg-[var(--tg-hover)] transition-colors"
                  :class="selectedNodeId === 'trigger' ? 'bg-emerald-500/15 text-emerald-300' : 'text-[var(--tg-text)]'"
                >
                  <span class="font-mono text-[10px] text-amber-400">#00</span>
                  <span class="truncate">{{ name.trim() || (locale === 'zh' ? '触发起点' : 'Trigger') }}</span>
                </button>
                <button
                  v-for="(node, nIdx) in orderedNodes"
                  :key="`nav_${node.id}`"
                  type="button"
                  @click="focusStepOnCanvas(node.id); showNodeNav = false"
                  class="w-full px-2 py-1.5 rounded text-left text-[11px] flex items-center justify-between gap-2 hover:bg-[var(--tg-hover)] transition-colors"
                  :class="selectedNodeId === node.id ? 'bg-emerald-500/15 text-emerald-300' : 'text-[var(--tg-text)]'"
                >
                  <span class="flex items-center gap-2 min-w-0">
                    <span class="font-mono text-[10px] text-[var(--tg-muted)]">#{{ String(nIdx + 1).padStart(2, '0') }}</span>
                    <span class="truncate" :class="node.enabled === false ? 'line-through opacity-50' : ''">
                      {{ t(`workflows.step.${node.type}`) }}
                    </span>
                  </span>
                  <span
                    v-if="failedStepId === node.id"
                    class="w-1.5 h-1.5 rounded-full bg-rose-400 shrink-0"
                  ></span>
                  <span
                    v-else-if="activeStepId === node.id"
                    class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse shrink-0"
                  ></span>
                  <span
                    v-else-if="completedStepIds?.includes(node.id)"
                    class="w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0"
                  ></span>
                </button>
              </div>
            </div>
            <div class="w-px h-4 bg-[var(--tg-border)] mx-0.5"></div>
            <button
              type="button"
              @click="showJsonModal = true; showNodeNav = false"
              class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center"
              :title="locale === 'zh' ? '查看 / 复制工作流 JSON 源码' : 'View / Copy Workflow JSON'"
              :aria-label="locale === 'zh' ? '查看工作流 JSON' : 'View Workflow JSON'"
            >
              <Code2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <!-- ==================== BOTTOM-RIGHT LOG COMPONENT (h-9 = 36px, CLICK TO VIEW PREVIOUS LOGS) ==================== -->
        <div
          @pointerdown.stop
          class="absolute bottom-3.5 right-3.5 z-40 flex flex-col gap-2 items-end pointer-events-none"
        >
          <slot name="log-drawer"></slot>
          <div class="pointer-events-auto">
            <slot name="log-toggle"></slot>
          </div>
        </div>
      </div>

      <!-- Mobile / Tablet Backdrop for Bottom-Sheet Inspector -->
      <div
        v-if="selectedNodeId"
        @click="selectedNodeId = null"
        class="fixed inset-0 bg-black/55 z-40 lg:hidden"
      ></div>

      <!-- Docked Full-Height Right Inspector (lg+) / Bottom Sheet (< lg) -->
      <aside
        v-if="selectedNodeId"
        class="fixed inset-x-0 bottom-0 z-50 max-h-[82vh] pb-safe rounded-t border-t tg-glass lg:static lg:inset-auto lg:max-h-none lg:h-full lg:w-[320px] lg:shrink-0 lg:rounded-none lg:pb-0 lg:border-t-0 lg:border-l lg:border-[var(--tg-border)] lg:bg-[var(--tg-surface)] lg:shadow-none flex flex-col overflow-hidden"
      >
        <!-- Trigger Node Inspector (Extracted Component) -->
        <WorkflowTriggerInspector
          v-if="selectedNodeId === 'trigger'"
          :triggerIcon="triggerIcon"
          :triggerMode="triggerMode"
          :targetBots="targetBots"
          :accountOptions="accountOptions"
          :accountTagCounts="accountTagCounts"
          :weekdayOptions="weekdayOptions"
          :webhookTriggerUrl="webhookTriggerUrl"
          :rotatingWebhook="rotatingWebhook"
          :autoProbeLoading="autoProbeLoading"
          :hasSteps="nodes.length > 0"
          :formatTargetChip="formatTargetChip"
          v-model:monitorConfig="monitorConfig"
          v-model:rangeStart="rangeStart"
          v-model:rangeEnd="rangeEnd"
          v-model:scheduleTime="scheduleTime"
          v-model:intervalMinutes="intervalMinutes"
          v-model:scheduleQuietHours="scheduleQuietHours"
          v-model:scheduleDays="scheduleDays"
          v-model:targetBotInput="targetBotInput"
          v-model:selectedAccounts="selectedAccounts"
          v-model:allAccountsMode="allAccountsMode"
          v-model:scheduleEnabled="scheduleEnabled"
          v-model:dailyTimesText="dailyTimesText"
          v-model:targetInterval="targetInterval"
          v-model:continueOnTargetError="continueOnTargetError"
          v-model:retryFailedAfterMinutes="retryFailedAfterMinutes"
          v-model:maxConsecutiveFailures="maxConsecutiveFailures"
          v-model:accountInterval="accountInterval"
          v-model:shuffleAccounts="shuffleAccounts"
          v-model:maxAccountsPerRun="maxAccountsPerRun"
          v-model:referralMode="referralMode"
          v-model:referralVar="referralVar"
          v-model:autoRescheduleCooldown="autoRescheduleCooldown"
          v-model:snipeEnabled="snipeEnabled"
          v-model:snipeTime="snipeTime"
          v-model:tagsText="tagsText"
          v-model:webhookEnabled="webhookEnabled"
          @close="selectedNodeId = null"
          @select-trigger-mode="selectTriggerMode"
          @open-chat-picker="openChatPicker"
          @toggle-schedule-day="toggleScheduleDay"
          @add-targets="addTargetBotsFromRaw()"
          @remove-target="removeTargetBot"
          @paste-targets="handleTargetInputPaste"
          @auto-probe-bot="handleAutoProbeBot"
          @copy-webhook-url="handleCopyWebhookUrl"
          @rotate-webhook-secret="handleRotateWebhookSecret"
        />

        <!-- Step Node Inspector -->
        <WorkflowStepInspector
          v-else-if="selectedNode"
          :selectedNode="selectedNode"
          :nodeIcon="getMeta(selectedNode.type).icon"
          :targetBots="targetBots"
          :showInspectTargetSelector="showInspectTargetSelector"
          :inspectLoading="inspectLoading"
          :inspectResult="inspectResult"
          :templateVarChips="templateVarChips"
          :regexQuickPresets="regexQuickPresets"
          :delayPresets="delayPresets"
          :checkResultLivePreview="checkResultLivePreview"
          :conditionBranchTargetOptions="conditionBranchTargetOptions"
          :availableWorkflows="(availableWorkflows || []).filter((w) => w.id !== workflow?.id)"
          :formatTargetChip="formatTargetChip"
          v-model:inspectTargetChoice="inspectTargetChoice"
          v-model:checkResultSampleText="checkResultSampleText"
          @duplicate="duplicateNode"
          @delete="deleteNode"
          @close="selectedNodeId = null"
          @mark-dirty="isDirty = true"
          @inspect-target="handleInspectTarget"
          @clear-inspect-result="inspectResult = null"
          @open-chat-picker="openChatPicker"
          @append-var="appendVarToSelectedField"
          @sync-condition-branch="syncConditionBranchEdge"
        />
      </aside>
    </div>

    <!-- Visual Chat / Bot Picker Modal -->
    <ChatPickerModal
      :isOpen="chatPicker.isOpen"
      :accounts="accounts"
      :defaultAccount="(!allAccountsMode && selectedAccounts.find((a) => !a.toLowerCase().startsWith('@tag:') && accounts.includes(a))) || accounts[0] || ''"
      :multi="chatPicker.multi"
      :allowMe="chatPicker.allowMe"
      :title="chatPicker.title"
      @close="chatPicker.isOpen = false"
      @select="handleChatPicked"
    />

    <!-- AI Task-Flow Generator Modal -->
    <WorkflowAiGenerateModal
      :isOpen="showAiModal"
      :preferredCategory="category"
      @close="showAiModal = false"
      @generated="handleAiWorkflowGenerated"
    />

    <!-- Redacted Workflow JSON Preview & Copy Modal -->
    <WorkflowJsonPreviewModal
      :isOpen="showJsonModal"
      :workflowName="name"
      :jsonPayload="workflowJsonPreview"
      @close="showJsonModal = false"
    />

    <!-- Workflow Version History & Rollback Modal -->
    <WorkflowVersionsModal
      v-if="showVersionsModal && props.workflow?.id"
      :isOpen="showVersionsModal"
      :workflowId="props.workflow.id"
      :workflowName="name || props.workflow.name"
      @close="showVersionsModal = false"
      @rolled-back="(wf) => { emit('saved', wf, false); isDirty = false }"
    />
  </div>
</template>
