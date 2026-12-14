<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import CustomSelect from '../components/CustomSelect.vue'
import {
  MessageSquare,
  Send,
  RefreshCw,
  Search,
  Power,
  ArrowLeft,
  Bot,
  Users,
  Radio,
  User,
  Reply,
  Pencil,
  Copy,
  Check,
  CheckCheck,
  MailOpen,
  Mail,
  Trash2,
  X,
  ExternalLink,
  Loader2,
  Image as ImageIcon,
  FileText,
  Pause,
  Play,
  Archive,
  ArchiveRestore,
  Folder,
  Hash,
  Lock,
  Settings,
  MoreVertical,
  Paperclip,
  Download,
  Forward,
  Pin,
  BellOff,
  Bell,
  Workflow,
  Circle,
  Square,
  CheckCircle2,
  Plus,
  Bookmark,
  Clock,
  Zap,
  PanelRight,
} from 'lucide-vue-next'
import {
  listAccounts,
  listWorkflows,
  updateWorkflow,
  startWorkflowRun,
  getGlobalSettings,
  listWebChatSnippets,
  createWebChatSnippet,
  deleteWebChatSnippet,
  listWebChatFolders,
  listWebChatDialogs,
  listWebChatTopics,
  fetchWebChatAvatarBlobUrl,
  fetchWebChatMediaBlobUrl,
  resolveWebChatTarget,
  getWebChatMessages,
  sendWebChatMessage,
  sendWebChatMedia,
  editWebChatMessage,
  markWebChatRead,
  setWebChatArchive,
  pinWebChatDialog,
  muteWebChatDialog,
  forwardWebChatMessage,
  searchWebChatMessages,
  clickWebChatButton,
  deleteWebChatMessage,
  disconnectWebChat,
  type WebChatFolder,
  type WebChatDialog,
  type WebChatTopic,
  type WebChatMessage,
  type WebChatInlineButton,
  type WebChatSnippet,
  type WorkflowItem,
  type WorkflowStep,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import { useAutomationHandoffStore } from '../stores/automationHandoff'
import Modal from '../components/Modal.vue'

const router = useRouter()
const route = useRoute()
const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()
const handoffStore = useAutomationHandoffStore()

const accounts = ref<string[]>([])
const selectedAccount = ref('')
const loadingAccounts = ref(true)

// User-configurable limits from Settings
const configuredDialogLimit = ref(25)
const configuredMessageLimit = ref(20)
const configuredIdleTtl = ref(90)

const connected = ref(false)
const folders = ref<WebChatFolder[]>([])
// Active tab: 'all' | 'archived' | `folder:${id}`
const activeTab = ref<string>('all')
const dialogLimit = ref(25)
const dialogsByTab = ref<Record<string, WebChatDialog[]>>({})
const loadingDialogs = ref(false)
const searchQuery = ref('')
const resolvingTarget = ref(false)

// Lazy Avatar ObjectURL cache (browser memory only, revoked on unmount)
const avatarUrls = ref<Record<string, string>>({})
const avatarLoadingSet = new Set<string>()

// Forum Topics State
const activeForumDialog = ref<WebChatDialog | null>(null)
const forumTopics = ref<WebChatTopic[]>([])
const loadingTopics = ref(false)
const activeTopic = ref<WebChatTopic | null>(null)

const activeDialog = ref<WebChatDialog | null>(null)
const archivedHistoryLoaded = ref(false)
const messages = ref<WebChatMessage[]>([])
const hasMoreMessages = ref(false)
const loadingMessages = ref(false)
const loadingOlder = ref(false)
const sending = ref(false)
const clickingBtnKey = ref<string | null>(null)

const draftText = ref('')
const draftsByChat = ref<Record<string, string>>({})
const unreadOnly = ref(false)
const isDraggingFile = ref(false)
const replyToMsg = ref<WebChatMessage | null>(null)
const editingMsg = ref<WebChatMessage | null>(null)
const autoPollEnabled = ref(true)
const messagesContainer = ref<HTMLElement | null>(null)
const composerInput = ref<HTMLTextAreaElement | null>(null)

// Telegram-style Context Menus
const msgMenu = ref<{ x: number; y: number; msg: WebChatMessage } | null>(null)
const dialogMenu = ref<{ x: number; y: number; dialog: WebChatDialog } | null>(null)

// On-demand Media Preview, Upload, Forward & Remote Search State
const mediaPreviewUrls = ref<Record<string, string>>({})
const loadingMediaKey = ref<string | null>(null)
const uploadingMedia = ref(false)
const mediaFileInput = ref<HTMLInputElement | null>(null)

const showForwardModal = ref(false)
const forwardingMsg = ref<WebChatMessage | null>(null)
const forwardingLoading = ref(false)

const showSearchModal = ref(false)
const searchingRemote = ref(false)
const remoteSearchResults = ref<WebChatMessage[]>([])

const mutedChatIds = ref<Record<number, boolean>>({})

// ===== WebChat <-> Task Orchestration Recorder & Handoff =====
const isRecordingWorkflow = ref(false)
const recordedTarget = ref('')
const recordedLastTarget = ref('')
const recordedSteps = ref<WorkflowStep[]>([])

const getDialogTargetToken = (dialog: WebChatDialog): string =>
  dialog.username ? `@${dialog.username.replace(/^@/, '')}` : String(dialog.chat_id)

const buildWorkflowDraft = (opts: {
  name: string
  category: 'scheduled' | 'monitor' | 'workflow'
  trigger_mode: 'daily' | 'range' | 'monitor' | 'manual'
  target_bot?: string
  target_bots?: string[]
  auto_start_target?: boolean
  monitor_config?: any
  steps: WorkflowStep[]
}): WorkflowItem => {
  const positioned = opts.steps.map((s, idx) => ({
    ...s,
    id: s.id || `rec_${idx + 1}_${Date.now().toString(36)}`,
    enabled: true,
    x: 40 + (idx + 1) * 256,
    y: 140,
  }))
  const edges = positioned.map((s, idx) => ({
    id: `e_${idx === 0 ? 'trigger' : positioned[idx - 1].id}_${s.id}`,
    source: idx === 0 ? 'trigger' : positioned[idx - 1].id,
    target: s.id,
  }))
  const tbots = opts.target_bots?.length ? opts.target_bots : opts.target_bot ? [opts.target_bot] : []
  return {
    id: '',
    name: opts.name,
    description: '',
    category: opts.category,
    target_bot: tbots[0] || '',
    target_bots: tbots,
    target_interval: '2-5',
    continue_on_target_error: true,
    auto_start_target: Boolean(opts.auto_start_target),
    account_names: selectedAccount.value ? [selectedAccount.value] : ['*'],
    account_interval: '2-5',
    trigger_mode: opts.trigger_mode,
    schedule_time: '08:00',
    range_start: '08:00',
    range_end: '09:30',
    schedule_days: [],
    retry_failed_after_minutes: 0,
    monitor_config: opts.monitor_config || {
      listen_chats: '',
      keywords: '',
      exclude_keywords: '',
      match_mode: 'contains',
      case_sensitive: false,
      ignore_self: true,
      ignore_bots: false,
      cooldown_seconds: 3,
      quiet_hours: '',
    },
    enabled: true,
    steps: positioned,
    edges,
    created_at: '',
    updated_at: '',
    is_running: false,
  }
}

const recordActionStep = (step: WorkflowStep) => {
  if (!isRecordingWorkflow.value || !activeDialog.value) return
  const curTarget = getDialogTargetToken(activeDialog.value)
  if (!recordedTarget.value) {
    recordedTarget.value = curTarget
    recordedLastTarget.value = curTarget
  } else if (recordedLastTarget.value.toLowerCase() !== curTarget.toLowerCase()) {
    recordedSteps.value.push({
      id: `rec_sw_${Date.now().toString(36)}`,
      type: 'switch_target',
      enabled: true,
      target: curTarget,
      auto_start: false,
      wait_reply_seconds: 2,
    })
    recordedLastTarget.value = curTarget
  }
  recordedSteps.value.push(step)
}

const toggleWorkflowRecorder = () => {
  if (isRecordingWorkflow.value) {
    if (recordedSteps.value.length > 0) {
      finishRecordingToWorkflow()
    } else {
      isRecordingWorkflow.value = false
      toast.info(locale.value === 'zh' ? '已停止录制' : 'Recording stopped')
    }
    return
  }
  recordedTarget.value = activeDialog.value ? getDialogTargetToken(activeDialog.value) : ''
  recordedLastTarget.value = recordedTarget.value
  recordedSteps.value = []
  isRecordingWorkflow.value = true
  toast.info(
    locale.value === 'zh'
      ? '开始录制：正常发消息或点按钮，完成后点「生成任务」即可自动搭好画布'
      : 'Recording started: send messages or click buttons, then finish to create a workflow'
  )
}

const clearRecording = () => {
  recordedSteps.value = []
  recordedTarget.value = activeDialog.value ? getDialogTargetToken(activeDialog.value) : ''
  recordedLastTarget.value = recordedTarget.value
}

const removeRecordedStep = (idx: number) => {
  if (idx < 0 || idx >= recordedSteps.value.length) return
  recordedSteps.value.splice(idx, 1)
}

const describeRecordedStep = (s: WorkflowStep) => {
  if (s.type === 'send_message') return `发:${(s.text || '').slice(0, 12)}`
  if (s.type === 'click_button') return `点:${(s.button_text || '').slice(0, 12)}`
  if (s.type === 'check_result') return `验:${(s.success_keywords || '结果').slice(0, 10)}`
  if (s.type === 'switch_target') return `切:${(s.target || '').slice(0, 12)}`
  return s.type
}

const recordCheckResultFromMessage = (msg: WebChatMessage) => {
  const txt = (msg.text || '').trim()
  if (!txt) return
  const lines = txt.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
  const firstLine = (lines[0] || txt).slice(0, 20)
  const commonSuccess = ['签到成功', '成功', '已签到', '领取成功', '打卡成功', '获得', '积分', '余额']
  const matchedKw = commonSuccess.find((kw) => txt.includes(kw))
  const successKeywords = matchedKw ? `${matchedKw}, 成功, 已签到` : `${firstLine}, 成功`
  let extractRegex = ''
  if (/(?:积分|金币|余额|流量|天数|经验|点数|GB|MB|USDT|元)/.test(txt)) {
    extractRegex = '(\\d+(?:\\.\\d+)?)\\s*(?:积分|金币|余额|分|GB|MB|天|元|USDT)'
  }
  recordActionStep({
    id: `rec_chk_${Date.now().toString(36)}`,
    type: 'check_result',
    enabled: true,
    target: '',
    success_keywords: successKeywords,
    failure_keywords: '失败, 错误, 上限, 冷却',
    extract_regex: extractRegex,
    wait_timeout: 8,
  })
  toast.success(locale.value === 'zh' ? '已录为结果验证步骤' : 'Recorded result check step')
}

const showAppendWfModal = ref(false)
const existingWorkflows = ref<WorkflowItem[]>([])
const loadingExistingWfs = ref(false)
const appendingWfId = ref('')

// Quick Phrase Snippets (快捷指令库)
const snippets = ref<WebChatSnippet[]>([])
const showSnippetsModal = ref(false)
const newSnippetLabel = ref('')
const newSnippetText = ref('')
const savingSnippet = ref(false)

const loadSnippets = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const res = await listWebChatSnippets(token)
    snippets.value = Array.isArray(res) ? res : []
  } catch {}
}

const handleAddSnippet = async () => {
  const label = newSnippetLabel.value.trim()
  const text = newSnippetText.value.trim()
  if (!label || !text || savingSnippet.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  savingSnippet.value = true
  try {
    const created = await createWebChatSnippet(token, { label, text })
    snippets.value = [...snippets.value, created]
    newSnippetLabel.value = ''
    newSnippetText.value = ''
    toast.success(locale.value === 'zh' ? `已添加快捷指令「${created.label}」` : `Added snippet "${created.label}"`)
  } catch (e: any) {
    toast.error(e?.message || '添加快捷指令失败')
  } finally {
    savingSnippet.value = false
  }
}

const handleDeleteSnippet = async (id: string) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await deleteWebChatSnippet(token, id)
    snippets.value = snippets.value.filter((s) => s.id !== id)
    toast.success(locale.value === 'zh' ? '已删除快捷指令' : 'Deleted snippet')
  } catch (e: any) {
    toast.error(e?.message || '删除失败')
  }
}

const applySnippet = (snp: WebChatSnippet, sendNow = false) => {
  if (sendNow && activeDialog.value) {
    handleSendOrEdit(snp.text)
    return
  }
  draftText.value = snp.text
  nextTick(() => composerInput.value?.focus())
}

const slashSuggestions = computed(() => {
  const raw = draftText.value.trim()
  if (!raw.startsWith('/') || raw.includes(' ') || editingMsg.value) return []
  const q = raw.toLowerCase()
  return snippets.value
    .filter(
      (s) =>
        s.text.toLowerCase().startsWith(q) ||
        s.label.toLowerCase().includes(q.slice(1))
    )
    .slice(0, 6)
})

const exportConversationMarkdown = () => {
  if (!activeDialog.value || messages.value.length === 0) {
    toast.info(locale.value === 'zh' ? '当前会话暂无可导出的已加载消息' : 'No loaded messages to export')
    return
  }
  const title = activeTopic.value ? `${activeDialog.value.title} / #${activeTopic.value.title}` : activeDialog.value.title
  const lines: string[] = [
    `# ${title}`,
    `- Account: \`${selectedAccount.value}\``,
    `- Chat ID: \`${activeDialog.value.chat_id}\``,
    `- Exported: ${new Date().toLocaleString(locale.value === 'zh' ? 'zh-CN' : 'en-US', { hour12: false })}`,
    `- Messages: ${messages.value.length}`,
    '',
    '---',
    '',
  ]
  for (const m of messages.value) {
    const who = m.is_outgoing ? (selectedAccount.value || 'Me') : (m.sender_name || activeDialog.value.title || 'Peer')
    const ts = m.date ? new Date(m.date).toLocaleString(locale.value === 'zh' ? 'zh-CN' : 'en-US', { hour12: false }) : ''
    lines.push(`### ${who} ${ts ? `(${ts})` : ''}`)
    if (m.reply_to?.text) {
      lines.push(`> ${m.reply_to.text.replace(/\n+/g, ' ')}`)
    }
    if (m.media_type) {
      lines.push(`*[Media: ${m.media_type}${m.media_info?.file_name ? ` - ${m.media_info.file_name}` : ''}]*`)
    }
    if (m.text) {
      lines.push(m.text)
    }
    if (m.inline_buttons?.length) {
      const btnText = m.inline_buttons
        .flat()
        .map((b) => `[${b.text}]`)
        .join(' ')
      if (btnText) lines.push(`Buttons: ${btnText}`)
    }
    lines.push('')
  }
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  const safeTitle = (activeDialog.value.username || String(activeDialog.value.chat_id)).replace(/[^a-zA-Z0-9_-]/g, '_')
  a.href = url
  a.download = `tg-chat-${safeTitle}-${new Date().toISOString().slice(0, 10)}.md`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
  toast.success(locale.value === 'zh' ? `已导出 ${messages.value.length} 条聊天记录 (.md)` : `Exported ${messages.value.length} messages`)
}

const openAppendToWorkflowModal = async () => {
  if (recordedSteps.value.length === 0) {
    toast.info(locale.value === 'zh' ? '请先录制至少一个步骤' : 'Record at least one step first')
    return
  }
  showAppendWfModal.value = true
  loadingExistingWfs.value = true
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const res = await listWorkflows(token)
    existingWorkflows.value = Array.isArray(res) ? res : []
  } catch (e: any) {
    toast.error(e?.message || '加载已有任务失败')
  } finally {
    loadingExistingWfs.value = false
  }
}

const submitAppendToExistingWorkflow = async (wf: WorkflowItem) => {
  if (appendingWfId.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  appendingWfId.value = wf.id
  try {
    const stepsToAppend = [...recordedSteps.value]
    const existingTargets = Array.isArray(wf.target_bots) && wf.target_bots.length
      ? wf.target_bots
      : wf.target_bot ? [wf.target_bot] : []
    const firstRecTarget = recordedTarget.value.trim()
    if (
      firstRecTarget &&
      existingTargets.length > 0 &&
      !existingTargets.some((t) => t.toLowerCase() === firstRecTarget.toLowerCase()) &&
      stepsToAppend[0]?.type !== 'switch_target'
    ) {
      stepsToAppend.unshift({
        id: `rec_sw_${Date.now().toString(36)}`,
        type: 'switch_target',
        enabled: true,
        target: firstRecTarget,
        auto_start: false,
        wait_reply_seconds: 2,
      })
    }
    const existingSteps = [...(wf.steps || [])]
    const nextSteps = [...existingSteps, ...stepsToAppend]
    const nextEdges = [...(wf.edges || [])]
    let prevId = existingSteps.length > 0 ? existingSteps[existingSteps.length - 1].id : 'trigger'
    for (const s of stepsToAppend) {
      nextEdges.push({ id: `e_${prevId}_${s.id}`, source: prevId, target: s.id })
      prevId = s.id
    }
    await updateWorkflow(token, wf.id, { steps: nextSteps, edges: nextEdges })
    toast.success(
      locale.value === 'zh'
        ? `已将 ${stepsToAppend.length} 个步骤追加到「${wf.name}」`
        : `Appended ${stepsToAppend.length} steps to "${wf.name}"`
    )
    showAppendWfModal.value = false
    isRecordingWorkflow.value = false
    recordedSteps.value = []
  } catch (e: any) {
    toast.error(e?.message || '追加步骤失败')
  } finally {
    appendingWfId.value = ''
  }
}

const finishRecordingToWorkflow = () => {
  if (recordedSteps.value.length === 0) {
    toast.info(locale.value === 'zh' ? '还没有录到任何步骤，请先发消息或点一次机器人按钮' : 'No steps recorded yet')
    return
  }
  const primary = recordedTarget.value || (activeDialog.value ? getDialogTargetToken(activeDialog.value) : '')
  const cleanName = primary.replace(/^@/, '') || activeDialog.value?.title || '录制任务'
  const draft = buildWorkflowDraft({
    name: `${cleanName} 自动流程`,
    category: 'scheduled',
    trigger_mode: 'daily',
    target_bot: primary,
    target_bots: primary ? [primary] : [],
    steps: recordedSteps.value,
  })
  const count = recordedSteps.value.length
  isRecordingWorkflow.value = false
  recordedSteps.value = []
  handoffStore.sendDraftToTasks(
    draft,
    locale.value === 'zh'
      ? `已载入网页聊天录制的 ${count} 个步骤，核对定时时间即可保存`
      : `Loaded ${count} recorded steps into canvas`
  )
  router.push('/tasks')
}

const createAutomationFromCurrentDialog = () => {
  if (!activeDialog.value) return
  const dlg = activeDialog.value
  const targetToken = getDialogTargetToken(dlg)
  const isGroupLike = dlg.type === 'group' || dlg.type === 'supergroup' || dlg.type === 'channel'
  if (isGroupLike) {
    const draft = buildWorkflowDraft({
      name: `监控_${dlg.title.slice(0, 14)}`,
      category: 'monitor',
      trigger_mode: 'monitor',
      monitor_config: {
        listen_chats: targetToken,
        keywords: '抽奖, 红包, 兑换码',
        exclude_keywords: '广告',
        match_mode: 'contains',
        case_sensitive: false,
        ignore_self: true,
        ignore_bots: false,
        cooldown_seconds: 3,
        quiet_hours: '',
      },
      steps: [
        { id: '', type: 'forward_message', enabled: true, target_chat: 'me', mode: 'forward' },
        {
          id: '',
          type: 'push_notify',
          enabled: true,
          channel: 'default',
          title: `${dlg.title} 监控命中`,
          body: '命中关键词「{keyword}」\n来源：{chat_title}\n内容：{text}',
          include_url: true,
        },
      ],
    })
    handoffStore.sendDraftToTasks(
      draft,
      locale.value === 'zh' ? `已为「${dlg.title}」创建关键词监控草稿` : `Created monitor draft for ${dlg.title}`
    )
    router.push('/tasks')
    return
  }

  // Bot / private chat -> pre-fill scheduled check-in using latest visible button if available
  let firstBtn = ''
  for (let i = messages.value.length - 1; i >= 0; i--) {
    const rows = messages.value[i].inline_buttons
    if (rows && rows.length && rows[0].length) {
      firstBtn = rows[0][0].text
      break
    }
  }
  const steps: WorkflowStep[] = firstBtn
    ? [
        { id: '', type: 'click_button', enabled: true, button_text: firstBtn, wait_timeout: 15, optional: false },
        { id: '', type: 'check_result', enabled: true, success_keywords: '签到成功, 已签到, 积分', failure_keywords: '失败, 错误', wait_timeout: 8 },
      ]
    : [
        { id: '', type: 'send_message', enabled: true, text: '/checkin', wait_reply_seconds: 2 },
        { id: '', type: 'check_result', enabled: true, success_keywords: '签到成功, 已签到, 积分', failure_keywords: '失败, 错误', wait_timeout: 8 },
      ]
  const draft = buildWorkflowDraft({
    name: `${dlg.title.slice(0, 14)} 定时签到`,
    category: 'scheduled',
    trigger_mode: 'daily',
    target_bot: targetToken,
    target_bots: [targetToken],
    auto_start_target: Boolean(firstBtn),
    steps,
  })
  handoffStore.sendDraftToTasks(
    draft,
    locale.value === 'zh' ? `已为「${dlg.title}」生成定时任务草稿` : `Created scheduled draft for ${dlg.title}`
  )
  router.push('/tasks')
}

// ===== Scheme A: Contextual Right Automation Drawer =====
const allWorkflows = ref<WorkflowItem[]>([])
const showAutomationDrawer = ref(typeof window !== 'undefined' ? window.innerWidth >= 1280 : true)
const togglingDrawerWfId = ref('')
const runningDrawerWfId = ref('')

const loadAllWorkflows = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const res = await listWorkflows(token)
    allWorkflows.value = Array.isArray(res) ? res : []
  } catch {}
}

const normalizeMatchToken = (raw?: string | null): string =>
  (raw || '').trim().replace(/^@/, '').toLowerCase()

const collectWorkflowMatchTokens = (wf: WorkflowItem): Set<string> => {
  const set = new Set<string>()
  const addToken = (val?: string | null) => {
    const clean = normalizeMatchToken(val)
    if (clean) set.add(clean)
  }
  addToken(wf.target_bot)
  if (Array.isArray(wf.target_bots)) {
    wf.target_bots.forEach((t) => addToken(t))
  }
  const listenChats = wf.monitor_config?.listen_chats || ''
  if (listenChats) {
    listenChats
      .split(/[\n,;]+/)
      .map((s) => s.trim())
      .forEach((s) => addToken(s))
  }
  return set
}

const getWorkflowsForDialog = (d: WebChatDialog): WorkflowItem[] => {
  if (!allWorkflows.value.length) return []
  const candidates = new Set<string>()
  if (d.username) candidates.add(normalizeMatchToken(d.username))
  if (d.chat_id !== undefined && d.chat_id !== null) candidates.add(String(d.chat_id).toLowerCase())
  if (d.title) candidates.add(normalizeMatchToken(d.title))
  if (candidates.size === 0) return []
  return allWorkflows.value.filter((wf) => {
    const wfTokens = collectWorkflowMatchTokens(wf)
    for (const c of candidates) {
      if (wfTokens.has(c)) return true
    }
    return false
  })
}

const activeDialogWorkflows = computed(() =>
  activeDialog.value ? getWorkflowsForDialog(activeDialog.value) : []
)

const formatDrawerSchedule = (wf: WorkflowItem): string => {
  if (wf.trigger_mode === 'monitor') {
    return locale.value === 'zh' ? '实时关键词监控' : 'Realtime monitor'
  }
  if (wf.trigger_mode === 'daily') {
    return locale.value === 'zh' ? `每天 ${wf.schedule_time || '08:00'}` : `Daily ${wf.schedule_time || '08:00'}`
  }
  if (wf.trigger_mode === 'range') {
    return `${wf.range_start || '08:00'} ~ ${wf.range_end || '09:30'}`
  }
  return locale.value === 'zh' ? '手动触发' : 'Manual'
}

const handleDrawerToggleWorkflow = async (wf: WorkflowItem) => {
  if (togglingDrawerWfId.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  togglingDrawerWfId.value = wf.id
  const nextEnabled = wf.enabled === false
  try {
    await updateWorkflow(token, wf.id, { enabled: nextEnabled })
    wf.enabled = nextEnabled
    toast.success(
      nextEnabled
        ? locale.value === 'zh'
          ? `已启用「${wf.name}」`
          : `Enabled "${wf.name}"`
        : locale.value === 'zh'
          ? `已暂停「${wf.name}」`
          : `Paused "${wf.name}"`
    )
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '状态更新失败' : 'Toggle failed'))
  } finally {
    togglingDrawerWfId.value = ''
  }
}

const handleDrawerRunWorkflow = async (wf: WorkflowItem) => {
  if (runningDrawerWfId.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  runningDrawerWfId.value = wf.id
  try {
    const accs = selectedAccount.value ? [selectedAccount.value] : undefined
    await startWorkflowRun(token, wf.id, accs)
    toast.success(
      locale.value === 'zh'
        ? `已触发执行「${wf.name}」`
        : `Triggered "${wf.name}"`
    )
    setTimeout(() => loadAllWorkflows(), 1500)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '触发执行失败' : 'Run failed'))
  } finally {
    runningDrawerWfId.value = ''
  }
}

const handleDrawerEditWorkflow = (wf: WorkflowItem) => {
  router.push({ path: '/tasks', query: { wf: wf.id } })
}

const createTypedAutomationForCurrentDialog = (kind: 'scheduled' | 'monitor') => {
  if (!activeDialog.value) return
  const dlg = activeDialog.value
  const targetToken = getDialogTargetToken(dlg)
  if (kind === 'monitor') {
    const draft = buildWorkflowDraft({
      name: `监控_${dlg.title.slice(0, 14)}`,
      category: 'monitor',
      trigger_mode: 'monitor',
      monitor_config: {
        listen_chats: targetToken,
        keywords: '抽奖, 红包, 兑换码',
        exclude_keywords: '广告',
        match_mode: 'contains',
        case_sensitive: false,
        ignore_self: true,
        ignore_bots: false,
        cooldown_seconds: 3,
        quiet_hours: '',
      },
      steps: [
        { id: '', type: 'forward_message', enabled: true, target_chat: 'me', mode: 'forward' },
        {
          id: '',
          type: 'push_notify',
          enabled: true,
          channel: 'default',
          title: `${dlg.title} 监控命中`,
          body: '命中关键词「{keyword}」\n来源：{chat_title}\n内容：{text}',
          include_url: true,
        },
      ],
    })
    handoffStore.sendDraftToTasks(
      draft,
      locale.value === 'zh' ? `已为「${dlg.title}」创建关键词监控草稿` : `Created monitor draft for ${dlg.title}`
    )
    router.push('/tasks')
    return
  }

  let firstBtn = ''
  for (let i = messages.value.length - 1; i >= 0; i--) {
    const rows = messages.value[i].inline_buttons
    if (rows && rows.length && rows[0].length) {
      firstBtn = rows[0][0].text
      break
    }
  }
  const steps: WorkflowStep[] = firstBtn
    ? [
        { id: '', type: 'click_button', enabled: true, button_text: firstBtn, wait_timeout: 15, optional: false },
        { id: '', type: 'check_result', enabled: true, success_keywords: '签到成功, 已签到, 积分', failure_keywords: '失败, 错误', wait_timeout: 8 },
      ]
    : [
        { id: '', type: 'send_message', enabled: true, text: '/checkin', wait_reply_seconds: 2 },
        { id: '', type: 'check_result', enabled: true, success_keywords: '签到成功, 已签到, 积分', failure_keywords: '失败, 错误', wait_timeout: 8 },
      ]
  const draft = buildWorkflowDraft({
    name: `${dlg.title.slice(0, 14)} 定时签到`,
    category: 'scheduled',
    trigger_mode: 'daily',
    target_bot: targetToken,
    target_bots: [targetToken],
    auto_start_target: Boolean(firstBtn),
    steps,
  })
  handoffStore.sendDraftToTasks(
    draft,
    locale.value === 'zh' ? `已为「${dlg.title}」生成定时任务草稿` : `Created scheduled draft for ${dlg.title}`
  )
  router.push('/tasks')
}

const createTaskFromMessage = (msg: WebChatMessage) => {
  closeMenus()
  if (!activeDialog.value) return
  const dlg = activeDialog.value
  const targetToken = getDialogTargetToken(dlg)
  const txt = (msg.text || '').trim()

  if (msg.is_outgoing && txt) {
    const draft = buildWorkflowDraft({
      name: `${dlg.title.slice(0, 14)} 定时发送`,
      category: 'scheduled',
      trigger_mode: 'daily',
      target_bot: targetToken,
      target_bots: [targetToken],
      steps: [
        { id: '', type: 'send_message', enabled: true, text: txt, wait_reply_seconds: 2 },
        { id: '', type: 'check_result', enabled: true, success_keywords: '成功, 已签到', failure_keywords: '失败, 错误', wait_timeout: 8 },
      ],
    })
    handoffStore.sendDraftToTasks(draft, locale.value === 'zh' ? `已根据消息「${txt.slice(0, 16)}」生成定时任务草稿` : 'Created draft from message')
    router.push('/tasks')
    return
  }

  const firstBtn = msg.inline_buttons?.[0]?.[0]?.text || ''
  if (firstBtn) {
    const draft = buildWorkflowDraft({
      name: `${dlg.title.slice(0, 14)} 按钮签到`,
      category: 'scheduled',
      trigger_mode: 'daily',
      target_bot: targetToken,
      target_bots: [targetToken],
      auto_start_target: true,
      steps: [
        { id: '', type: 'click_button', enabled: true, button_text: firstBtn, wait_timeout: 15, optional: false },
        { id: '', type: 'check_result', enabled: true, success_keywords: '签到成功, 已签到, 积分', failure_keywords: '失败, 错误', wait_timeout: 8 },
      ],
    })
    handoffStore.sendDraftToTasks(draft, locale.value === 'zh' ? `已根据按钮「${firstBtn}」生成签到任务草稿` : 'Created draft from button')
    router.push('/tasks')
    return
  }

  // Incoming reply text -> extract keyword / regex as check_result
  const snippet = txt.split(/[\n，。！？!?,]/).map((s) => s.trim()).find((s) => s.length >= 2)?.slice(0, 14) || '签到成功'
  const extractRegex = txt.includes('积分') ? '积分[:：\\s]*(\\d+)' : txt.includes('余额') ? '余额[:：\\s]*([\\d.]+)' : ''
  const draft = buildWorkflowDraft({
    name: `${dlg.title.slice(0, 14)} 签到验证`,
    category: 'scheduled',
    trigger_mode: 'daily',
    target_bot: targetToken,
    target_bots: [targetToken],
    steps: [
      { id: '', type: 'send_message', enabled: true, text: '/checkin', wait_reply_seconds: 2 },
      { id: '', type: 'check_result', enabled: true, success_keywords: snippet, failure_keywords: '失败, 错误', extract_regex: extractRegex, wait_timeout: 8 },
    ],
  })
  handoffStore.sendDraftToTasks(draft, locale.value === 'zh' ? `已提取回复关键词「${snippet}」生成验证任务` : 'Created verification draft from reply')
  router.push('/tasks')
}

const createMonitorFromMessage = (msg: WebChatMessage) => {
  closeMenus()
  if (!activeDialog.value) return
  const dlg = activeDialog.value
  const txt = (msg.text || '').trim()
  const targetRef = dlg.username ? `@${dlg.username}` : String(dlg.chat_id)
  const kwCandidate =
    txt
      .split(/[\n，。！？!?,：:]+/)
      .map((s) => s.trim())
      .find((s) => s.length >= 2 && s.length <= 24) ||
    txt.slice(0, 16) ||
    '关键词'
  const draft = buildWorkflowDraft({
    name: `${dlg.title.slice(0, 14)} 监控「${kwCandidate.slice(0, 10)}」`,
    category: 'monitor',
    trigger_mode: 'monitor',
    monitor_config: {
      listen_chats: targetRef,
      keywords: kwCandidate,
      exclude_keywords: '',
      match_mode: 'contains',
      case_sensitive: false,
      ignore_self: true,
      ignore_bots: false,
      cooldown_seconds: 5,
    },
    steps: [
      { id: `mon_${Date.now()}_1`, type: 'forward_message', enabled: true, target_chat: 'me', mode: 'forward' },
      {
        id: `mon_${Date.now()}_2`,
        type: 'push_notify',
        enabled: true,
        channel: 'default',
        title: `监控命中 · ${dlg.title.slice(0, 16)}`,
        body: '命中词：{keyword}\n来源：{chat_title} / {sender}\n内容：{text}',
        include_url: true,
      },
    ],
  })
  handoffStore.sendDraftToTasks(
    draft,
    locale.value === 'zh'
      ? `已根据消息提取「${kwCandidate}」生成关键词监控草稿`
      : `Created keyword monitor draft for "${kwCandidate}"`
  )
  router.push('/tasks')
}

const copyCurrentChatId = async () => {
  if (!activeDialog.value) return
  const chatId = String(activeDialog.value.chat_id)
  const threadId = activeTopic.value?.id ? ` / thread:${activeTopic.value.id}` : ''
  const copyVal = activeTopic.value?.id ? `${chatId}` : chatId
  try {
    await navigator.clipboard.writeText(copyVal)
    toast.success(
      locale.value === 'zh'
        ? `已复制会话 ID: ${chatId}${threadId}`
        : `Copied Chat ID: ${chatId}${threadId}`
    )
  } catch {
    toast.info(`ID: ${chatId}${threadId}`)
  }
}

const revokeAllMediaPreviewUrls = () => {
  for (const url of Object.values(mediaPreviewUrls.value)) {
    URL.revokeObjectURL(url)
  }
  mediaPreviewUrls.value = {}
}

let pollTimer: ReturnType<typeof setInterval> | null = null
let pollingInFlight = false

const currentDialogs = computed(() => dialogsByTab.value[activeTab.value] || [])

const filteredDialogs = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return currentDialogs.value.filter((d) => {
    if (unreadOnly.value && !(d.unread_count > 0)) return false
    if (!q) return true
    return (
      d.title.toLowerCase().includes(q) ||
      (d.username && d.username.toLowerCase().includes(q)) ||
      String(d.chat_id).includes(q)
    )
  })
})

const canLoadMoreDialogs = computed(
  () => currentDialogs.value.length >= dialogLimit.value && dialogLimit.value < 80
)

const isCurrentArchivedChat = computed(
  () => Boolean(activeDialog.value?.is_archived || activeTab.value === 'archived')
)

const looksLikeTargetLink = computed(() => {
  const q = searchQuery.value.trim()
  if (!q) return false
  return q.startsWith('@') || q.includes('t.me/') || q.includes('telegram.me/') || /^-?\d{5,}$/.test(q)
})

const latestReplyKeyboard = computed(() => {
  for (let i = messages.value.length - 1; i >= 0; i--) {
    const kb = messages.value[i].reply_keyboard
    if (kb && kb.length > 0) return kb
  }
  return []
})

// Show right chat pane on mobile only when an actual conversation/topic is open
const showMobileChatPane = computed(() => {
  if (!activeDialog.value) return false
  if (activeDialog.value.is_forum && !activeTopic.value && !isCurrentArchivedChat.value) {
    return false
  }
  return true
})

const closeMenus = () => {
  msgMenu.value = null
  dialogMenu.value = null
}

const openMsgContextMenu = (msg: WebChatMessage, e: MouseEvent) => {
  e.preventDefault()
  e.stopPropagation()
  dialogMenu.value = null
  const x = Math.min(e.clientX, window.innerWidth - 170)
  const y = Math.min(e.clientY, window.innerHeight - 180)
  msgMenu.value = { x: Math.max(8, x), y: Math.max(8, y), msg }
}

const openDialogContextMenu = (dialog: WebChatDialog, e: MouseEvent) => {
  e.preventDefault()
  e.stopPropagation()
  msgMenu.value = null
  const x = Math.min(e.clientX, window.innerWidth - 170)
  const y = Math.min(e.clientY, window.innerHeight - 160)
  dialogMenu.value = { x: Math.max(8, x), y: Math.max(8, y), dialog }
}

const getDialogIcon = (type: string) => {
  if (type === 'bot') return Bot
  if (type === 'channel') return Radio
  if (type === 'group' || type === 'supergroup') return Users
  return User
}

const getAvatarInitial = (title: string) => {
  const clean = (title || '').trim()
  return clean ? clean.slice(0, 1).toUpperCase() : '?'
}

const formatTime = (iso?: string | null) => {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return ''
    const now = new Date()
    const hh = String(d.getHours()).padStart(2, '0')
    const mm = String(d.getMinutes()).padStart(2, '0')
    if (d.toDateString() === now.toDateString()) {
      return `${hh}:${mm}`
    }
    return `${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')} ${hh}:${mm}`
  } catch {
    return ''
  }
}

const formatMediaBadge = (mediaType?: string | null) => {
  if (!mediaType) return ''
  if (mediaType === 'photo') return '图片'
  if (mediaType === 'video') return '视频'
  if (mediaType === 'voice') return '语音'
  if (mediaType === 'audio') return '音频'
  if (mediaType === 'gif') return 'GIF'
  if (mediaType === 'poll') return '投票'
  if (mediaType === 'location') return '位置'
  if (mediaType === 'contact') return '联系人'
  if (mediaType.startsWith('sticker')) {
    const emoji = mediaType.split(':')[1] || ''
    return `贴纸 ${emoji}`.trim()
  }
  if (mediaType.startsWith('file:')) {
    return `文件: ${mediaType.slice(5)}`
  }
  return mediaType
}

const scrollToBottom = (force = false) => {
  nextTick(() => {
    const el = messagesContainer.value
    if (!el) return
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 140
    if (force || nearBottom) {
      el.scrollTop = el.scrollHeight
    }
  })
}

// Gently lazy-load tiny 160x160 avatars for dialogs (max 3 concurrent, never blocks main UI)
const queueAvatarsForDialogs = (list: WebChatDialog[]) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  const acc = selectedAccount.value
  if (!token || !acc) return

  const pending = list
    .map((d) => d.photo_file_id || '')
    .filter((fid) => fid && !avatarUrls.value[fid] && !avatarLoadingSet.has(fid))
    .slice(0, 20)

  if (pending.length === 0) return

  let idx = 0
  const worker = async () => {
    while (idx < pending.length) {
      const fid = pending[idx++]
      if (!fid || avatarUrls.value[fid] || avatarLoadingSet.has(fid)) continue
      avatarLoadingSet.add(fid)
      try {
        const url = await fetchWebChatAvatarBlobUrl(token, acc, fid)
        if (url) {
          avatarUrls.value = { ...avatarUrls.value, [fid]: url }
        }
      } finally {
        avatarLoadingSet.delete(fid)
      }
    }
  }
  const concurrency = Math.min(3, pending.length)
  for (let i = 0; i < concurrency; i++) {
    worker()
  }
}

const revokeAllAvatarUrls = () => {
  for (const url of Object.values(avatarUrls.value)) {
    try {
      window.URL.revokeObjectURL(url)
    } catch {}
  }
  avatarUrls.value = {}
  avatarLoadingSet.clear()
}

const loadInitialData = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  loadingAccounts.value = true
  try {
    const [accRes, globalRes] = await Promise.all([
      listAccounts(token).catch(() => ({ accounts: [], total: 0 })),
      getGlobalSettings(token).catch(() => null),
    ])
    accounts.value = (accRes.accounts || []).map((a) => a.name)
    const queryAcc = typeof route.query.account === 'string' ? route.query.account.trim() : ''
    if (queryAcc && accounts.value.includes(queryAcc)) {
      selectedAccount.value = queryAcc
    } else if (accounts.value.length > 0 && !selectedAccount.value) {
      selectedAccount.value = accounts.value[0]
    }
    if (globalRes) {
      if (globalRes.web_chat_dialog_limit) {
        configuredDialogLimit.value = globalRes.web_chat_dialog_limit
        dialogLimit.value = globalRes.web_chat_dialog_limit
      }
      if (globalRes.web_chat_message_limit) {
        configuredMessageLimit.value = globalRes.web_chat_message_limit
      }
      if (globalRes.web_chat_idle_ttl_seconds) {
        configuredIdleTtl.value = globalRes.web_chat_idle_ttl_seconds
      }
    }
  } finally {
    loadingAccounts.value = false
  }
}

const loadDialogsForTab = async (tab: string, force = false) => {
  if (!selectedAccount.value) return
  if (!force && dialogsByTab.value[tab] && dialogsByTab.value[tab].length > 0) {
    queueAvatarsForDialogs(dialogsByTab.value[tab])
    return
  }
  const token = localStorage.getItem('tg-signer-token') || ''
  loadingDialogs.value = true
  try {
    let list: WebChatDialog[] = []
    if (tab === 'archived') {
      list = await listWebChatDialogs(token, selectedAccount.value, {
        limit: dialogLimit.value,
        archived: true,
      })
    } else if (tab.startsWith('folder:')) {
      const fid = Number(tab.slice(7))
      list = await listWebChatDialogs(token, selectedAccount.value, {
        limit: dialogLimit.value,
        folder_id: fid,
      })
    } else {
      list = await listWebChatDialogs(token, selectedAccount.value, {
        limit: dialogLimit.value,
        archived: false,
      })
    }
    dialogsByTab.value = { ...dialogsByTab.value, [tab]: list }
    connected.value = true
    queueAvatarsForDialogs(list)
  } catch (e: any) {
    toast.error(e.message || '加载会话列表失败')
  } finally {
    loadingDialogs.value = false
  }
}

const connectAndRefresh = async () => {
  if (!selectedAccount.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  loadingDialogs.value = true
  try {
    const [folderList, mainDialogs] = await Promise.all([
      listWebChatFolders(token, selectedAccount.value).catch(() => []),
      listWebChatDialogs(token, selectedAccount.value, {
        limit: dialogLimit.value,
        archived: false,
      }),
    ])
    folders.value = Array.isArray(folderList) ? folderList : []
    dialogsByTab.value = { all: mainDialogs }
    activeTab.value = 'all'
    activeForumDialog.value = null
    activeTopic.value = null
    forumTopics.value = []
    connected.value = true
    queueAvatarsForDialogs(mainDialogs)
  } catch (e: any) {
    toast.error(e.message || '连接失败')
  } finally {
    loadingDialogs.value = false
  }
}

const switchTab = async (tab: string) => {
  closeMenus()
  activeForumDialog.value = null
  activeTopic.value = null
  forumTopics.value = []
  activeTab.value = tab
  dialogLimit.value = configuredDialogLimit.value
  await loadDialogsForTab(tab, false)
}

const loadMoreDialogs = async () => {
  dialogLimit.value = Math.min(80, dialogLimit.value + 20)
  await loadDialogsForTab(activeTab.value, true)
}

const openTargetLink = async () => {
  const raw = searchQuery.value.trim()
  if (!raw || !selectedAccount.value || resolvingTarget.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  resolvingTarget.value = true
  try {
    const dialog = await resolveWebChatTarget(token, selectedAccount.value, raw)
    connected.value = true
    const current = [...(dialogsByTab.value[activeTab.value] || [])]
    if (!current.some((d) => d.chat_id === dialog.chat_id)) {
      current.unshift(dialog)
      dialogsByTab.value = { ...dialogsByTab.value, [activeTab.value]: current }
    }
    queueAvatarsForDialogs([dialog])
    searchQuery.value = ''
    await selectDialog(dialog)
  } catch (e: any) {
    toast.error(e.message || '无法解析目标会话')
  } finally {
    resolvingTarget.value = false
  }
}

const fetchDialogHistory = async (
  dialog: WebChatDialog,
  limit = configuredMessageLimit.value,
  markRead = true,
  topicId?: number
) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  loadingMessages.value = true
  try {
    const res = await getWebChatMessages(token, selectedAccount.value, dialog.chat_id, {
      limit,
      topic_id: topicId,
      mark_read: markRead,
    })
    messages.value = res.messages || []
    hasMoreMessages.value = Boolean(res.has_more)
    if (markRead && !topicId) {
      dialog.unread_count = 0
    }
    connected.value = true
    scrollToBottom(true)
  } catch (e: any) {
    toast.error(e.message || '加载消息失败')
  } finally {
    loadingMessages.value = false
  }
}

const openForumTopics = async (dialog: WebChatDialog) => {
  activeForumDialog.value = dialog
  activeDialog.value = dialog
  activeTopic.value = null
  forumTopics.value = []
  messages.value = []
  hasMoreMessages.value = false
  replyToMsg.value = null
  editingMsg.value = null
  loadingTopics.value = true
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const topics = await listWebChatTopics(token, selectedAccount.value, dialog.chat_id, 25)
    forumTopics.value = Array.isArray(topics) ? topics : []
  } catch (e: any) {
    toast.error(e.message || '加载群组话题失败')
    forumTopics.value = []
  } finally {
    loadingTopics.value = false
  }
}

const selectTopic = async (topic: WebChatTopic) => {
  if (!activeForumDialog.value) return
  activeDialog.value = activeForumDialog.value
  activeTopic.value = topic
  messages.value = []
  hasMoreMessages.value = false
  replyToMsg.value = null
  editingMsg.value = null
  topic.unread_count = 0
  await fetchDialogHistory(activeForumDialog.value, configuredMessageLimit.value, false, topic.id)
}

const exitForumTopics = () => {
  activeForumDialog.value = null
  activeTopic.value = null
  forumTopics.value = []
  activeDialog.value = null
  messages.value = []
}

const draftKeyFor = (chatId?: number | null) =>
  chatId != null ? `${selectedAccount.value}:${chatId}` : ''

const selectDialog = async (dialog: WebChatDialog) => {
  closeMenus()
  if (activeDialog.value && !editingMsg.value) {
    const prevKey = draftKeyFor(activeDialog.value.chat_id)
    if (prevKey) draftsByChat.value[prevKey] = draftText.value
  }
  activeDialog.value = dialog
  activeTopic.value = null
  messages.value = []
  hasMoreMessages.value = false
  replyToMsg.value = null
  editingMsg.value = null
  archivedHistoryLoaded.value = false
  draftText.value = draftsByChat.value[draftKeyFor(dialog.chat_id)] || ''

  // Archived chats NEVER auto-load chat history or topics
  if (dialog.is_archived || activeTab.value === 'archived') {
    activeForumDialog.value = null
    return
  }

  // Forum supergroup -> show Topics list in left sidebar
  if (dialog.is_forum) {
    await openForumTopics(dialog)
    return
  }

  activeForumDialog.value = null
  await fetchDialogHistory(dialog, configuredMessageLimit.value, true)
}

const handleMobileBack = () => {
  if (activeForumDialog.value && activeTopic.value) {
    activeTopic.value = null
    messages.value = []
    return
  }
  activeDialog.value = null
  activeForumDialog.value = null
  activeTopic.value = null
}

const loadArchivedHistoryOnce = async () => {
  if (!activeDialog.value) return
  archivedHistoryLoaded.value = true
  await fetchDialogHistory(activeDialog.value, Math.min(15, configuredMessageLimit.value), false)
}

const loadOlderMessages = async () => {
  if (!activeDialog.value || !selectedAccount.value || loadingOlder.value || messages.value.length === 0) return
  const firstId = messages.value[0].id
  const token = localStorage.getItem('tg-signer-token') || ''
  loadingOlder.value = true
  try {
    const res = await getWebChatMessages(token, selectedAccount.value, activeDialog.value.chat_id, {
      limit: configuredMessageLimit.value,
      before_id: firstId,
      topic_id: activeTopic.value?.id,
    })
    const older = res.messages || []
    if (older.length > 0) {
      const existingIds = new Set(messages.value.map((m) => m.id))
      const uniqueOlder = older.filter((m) => !existingIds.has(m.id))
      messages.value = [...uniqueOlder, ...messages.value]
    }
    hasMoreMessages.value = Boolean(res.has_more) && older.length > 0
  } catch (e: any) {
    toast.error(e.message || '加载历史消息失败')
  } finally {
    loadingOlder.value = false
  }
}

const pollNewMessages = async (force = false) => {
  if (!activeDialog.value || !selectedAccount.value || !connected.value) return
  if (activeDialog.value.is_forum && !activeTopic.value && !isCurrentArchivedChat.value) return
  if (isCurrentArchivedChat.value && !force) return
  if (isCurrentArchivedChat.value && !archivedHistoryLoaded.value) return
  if (!force && (!autoPollEnabled.value || document.visibilityState !== 'visible')) return
  if (pollingInFlight) return
  pollingInFlight = true
  const token = localStorage.getItem('tg-signer-token') || ''
  const chatId = activeDialog.value.chat_id
  const topicId = activeTopic.value?.id
  const lastId = messages.value.length > 0 ? messages.value[messages.value.length - 1].id : 0
  try {
    const res = await getWebChatMessages(token, selectedAccount.value, chatId, {
      limit: Math.min(15, configuredMessageLimit.value),
      after_id: lastId || undefined,
      topic_id: topicId,
    })
    if (activeDialog.value?.chat_id !== chatId || activeTopic.value?.id !== topicId) return
    const incoming = res.messages || []
    if (incoming.length > 0) {
      const existingIds = new Set(messages.value.map((m) => m.id))
      const fresh = incoming.filter((m) => !existingIds.has(m.id))
      if (fresh.length > 0) {
        messages.value.push(...fresh)
        const newest = fresh[fresh.length - 1]
        const preview = newest.text || (newest.media_type ? `[${newest.media_type}]` : '')
        if (activeTopic.value) {
          activeTopic.value.last_message = preview
          activeTopic.value.last_message_date = newest.date
        }
        activeDialog.value.last_message = preview
        activeDialog.value.last_message_date = newest.date
        scrollToBottom(false)
      }
    }
  } catch {
    // Silent on background poll
  } finally {
    pollingInFlight = false
  }
}

const startEditMessage = (msg: WebChatMessage) => {
  closeMenus()
  if (!msg.is_outgoing) return
  replyToMsg.value = null
  editingMsg.value = msg
  draftText.value = msg.text || ''
  nextTick(() => composerInput.value?.focus())
}

const startReplyMessage = (msg: WebChatMessage) => {
  closeMenus()
  editingMsg.value = null
  replyToMsg.value = msg
  nextTick(() => composerInput.value?.focus())
}

const cancelComposeMode = () => {
  if (editingMsg.value) {
    editingMsg.value = null
    draftText.value = ''
  }
  replyToMsg.value = null
}

const copyMessageText = async (msg: WebChatMessage) => {
  closeMenus()
  const txt = (msg.text || '').trim()
  if (!txt) return
  try {
    await navigator.clipboard.writeText(txt)
    toast.success(t('chat.copied'))
  } catch {
    toast.error('Copy failed')
  }
}

const handleMessageBodyClick = (e: MouseEvent) => {
  const target = e.target as HTMLElement | null
  if (!target) return
  const spoiler = target.closest('[data-spoiler]') as HTMLElement | null
  if (spoiler) {
    spoiler.classList.toggle('tg-spoiler-revealed')
    return
  }
  const cmdBtn = target.closest('[data-cmd]') as HTMLElement | null
  if (cmdBtn) {
    const cmd = cmdBtn.getAttribute('data-cmd')
    if (cmd) {
      handleSendOrEdit(cmd)
    }
  }
}

const handleSendOrEdit = async (overrideText?: string) => {
  const text = (overrideText ?? draftText.value).trim()
  if (!text || !activeDialog.value || !selectedAccount.value || sending.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  sending.value = true
  try {
    if (!overrideText && editingMsg.value) {
      const targetId = editingMsg.value.id
      const updated = await editWebChatMessage(token, {
        account_name: selectedAccount.value,
        chat_id: activeDialog.value.chat_id,
        message_id: targetId,
        text,
      })
      const idx = messages.value.findIndex((m) => m.id === targetId)
      if (idx !== -1) {
        messages.value[idx] = {
          ...messages.value[idx],
          ...updated,
          text: updated.text || text,
          is_edited: true,
        }
      }
      if (messages.value.length > 0 && messages.value[messages.value.length - 1].id === targetId) {
        activeDialog.value.last_message = updated.text || text
      }
      editingMsg.value = null
      draftText.value = ''
      return
    }

    const sent = await sendWebChatMessage(token, {
      account_name: selectedAccount.value,
      chat_id: activeDialog.value.chat_id,
      text,
      reply_to_message_id: replyToMsg.value?.id,
      topic_id: activeTopic.value?.id,
    })
    if (!overrideText) {
      draftText.value = ''
      delete draftsByChat.value[draftKeyFor(activeDialog.value.chat_id)]
    }
    replyToMsg.value = null
    if (isCurrentArchivedChat.value) {
      archivedHistoryLoaded.value = true
    }
    if (!messages.value.some((m) => m.id === sent.id)) {
      messages.value.push(sent)
    }
    if (activeTopic.value) {
      activeTopic.value.last_message = sent.text
      activeTopic.value.last_message_date = sent.date
    }
    activeDialog.value.last_message = sent.text
    activeDialog.value.last_message_date = sent.date
    if (isRecordingWorkflow.value) {
      recordActionStep({
        id: `rec_msg_${Date.now().toString(36)}`,
        type: 'send_message',
        enabled: true,
        text,
        wait_reply_seconds: 2,
      })
    }
    scrollToBottom(true)
    setTimeout(() => pollNewMessages(true), 1200)
  } catch (e: any) {
    toast.error(e.message || (editingMsg.value ? '编辑失败' : '发送失败'))
  } finally {
    sending.value = false
  }
}

const handleMarkDialogRead = async (dialog: WebChatDialog, read: boolean) => {
  closeMenus()
  if (!selectedAccount.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await markWebChatRead(token, {
      account_name: selectedAccount.value,
      chat_id: dialog.chat_id,
      read,
    })
    dialog.unread_count = read ? 0 : Math.max(1, dialog.unread_count || 1)
    toast.success(read ? t('chat.markedRead') : t('chat.markedUnread'))
  } catch (e: any) {
    toast.error(e.message || '操作失败')
  }
}

const handleToggleArchiveDialog = async (dialog: WebChatDialog) => {
  closeMenus()
  if (!selectedAccount.value) return
  const nextArchived = !(dialog.is_archived || activeTab.value === 'archived')
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await setWebChatArchive(token, {
      account_name: selectedAccount.value,
      chat_id: dialog.chat_id,
      archived: nextArchived,
    })
    dialog.is_archived = nextArchived
    const curList = (dialogsByTab.value[activeTab.value] || []).filter((d) => d.chat_id !== dialog.chat_id)
    dialogsByTab.value = { ...dialogsByTab.value, [activeTab.value]: curList }
    const otherTab = nextArchived ? 'archived' : 'all'
    if (dialogsByTab.value[otherTab]) {
      const nextMap = { ...dialogsByTab.value }
      delete nextMap[otherTab]
      dialogsByTab.value = nextMap
    }
    if (activeDialog.value?.chat_id === dialog.chat_id) {
      activeDialog.value = null
      activeForumDialog.value = null
      activeTopic.value = null
      messages.value = []
    }
    toast.success(nextArchived ? t('chat.archivedSuccess') : t('chat.unarchivedSuccess'))
  } catch (e: any) {
    toast.error(e.message || '归档操作失败')
  }
}

const openSafeExternalUrl = (rawUrl?: string | null) => {
  const cleaned = String(rawUrl || '').trim()
  if (!/^https?:\/\//i.test(cleaned)) {
    toast.error(locale.value === 'zh' ? '已拦截不安全的链接协议' : 'Blocked unsafe URL protocol')
    return
  }
  window.open(cleaned, '_blank', 'noopener,noreferrer')
}

const handleInlineButtonClick = async (msg: WebChatMessage, btn: WebChatInlineButton) => {
  if (btn.url && !btn.callback_data) {
    openSafeExternalUrl(btn.url)
    return
  }
  if (!btn.callback_data || !activeDialog.value || !selectedAccount.value) return
  const key = `${msg.id}:${btn.callback_data}`
  if (clickingBtnKey.value) return
  clickingBtnKey.value = key
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const res = await clickWebChatButton(token, {
      account_name: selectedAccount.value,
      chat_id: activeDialog.value.chat_id,
      message_id: msg.id,
      callback_data: btn.callback_data,
    })
    if (res.message) {
      toast.info(res.message)
    } else {
      toast.success(`已点击「${btn.text}」`)
    }
    if (isRecordingWorkflow.value) {
      recordActionStep({
        id: `rec_btn_${Date.now().toString(36)}`,
        type: 'click_button',
        enabled: true,
        button_text: btn.text,
        wait_timeout: 15,
        optional: false,
      })
    }
    if (res.url) {
      openSafeExternalUrl(res.url)
    }
    setTimeout(() => pollNewMessages(true), 1000)
  } catch (e: any) {
    toast.error(e.message || '点击按钮失败')
  } finally {
    clickingBtnKey.value = null
  }
}

const handleDeleteMessage = async (msg: WebChatMessage) => {
  closeMenus()
  if (!activeDialog.value || !selectedAccount.value) return
  if (!(await ask({ message: t('chat.deleteConfirm'), danger: true }))) return
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await deleteWebChatMessage(token, {
      account_name: selectedAccount.value,
      chat_id: activeDialog.value.chat_id,
      message_id: msg.id,
      revoke: true,
    })
    messages.value = messages.value.filter((m) => m.id !== msg.id)
    if (editingMsg.value?.id === msg.id) {
      cancelComposeMode()
    }
  } catch (e: any) {
    toast.error(e.message || '删除失败')
  }
}

const handleLoadOrDownloadMedia = async (msg: WebChatMessage, forceDownload = false) => {
  if (!activeDialog.value || !selectedAccount.value) return
  const key = `${activeDialog.value.chat_id}:${msg.id}`
  if (loadingMediaKey.value === key) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return

  // If image already previewed and user clicks download, save it directly
  if (forceDownload && mediaPreviewUrls.value[key]) {
    const a = document.createElement('a')
    a.href = mediaPreviewUrls.value[key]
    a.download = msg.media_info?.file_name || `media_${msg.id}`
    document.body.appendChild(a)
    a.click()
    a.remove()
    return
  }

  loadingMediaKey.value = key
  try {
    const res = await fetchWebChatMediaBlobUrl(
      token,
      selectedAccount.value,
      activeDialog.value.chat_id,
      msg.id,
      forceDownload
    )
    if (msg.media_info?.is_image && !forceDownload) {
      if (mediaPreviewUrls.value[key]) {
        URL.revokeObjectURL(mediaPreviewUrls.value[key])
      }
      mediaPreviewUrls.value = { ...mediaPreviewUrls.value, [key]: res.url }
    } else {
      const a = document.createElement('a')
      a.href = res.url
      a.download = res.fileName
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(res.url), 5000)
    }
  } catch (e: any) {
    toast.error(e.message || '加载媒体失败')
  } finally {
    loadingMediaKey.value = null
  }
}

const triggerMediaUpload = () => {
  if (!activeDialog.value || uploadingMedia.value) return
  mediaFileInput.value?.click()
}

const uploadMediaFile = async (file: File) => {
  if (!activeDialog.value || !selectedAccount.value || uploadingMedia.value) return
  if (file.size > 10 * 1024 * 1024) {
    toast.error(locale.value === 'zh' ? '文件不能超过 10MB（低占用限制）' : 'File exceeds 10MB limit')
    return
  }
  const token = localStorage.getItem('tg-signer-token') || ''
  uploadingMedia.value = true
  try {
    const sent = await sendWebChatMedia(token, {
      account_name: selectedAccount.value,
      chat_id: activeDialog.value.chat_id,
      file,
      caption: draftText.value.trim(),
      reply_to_message_id: replyToMsg.value?.id,
      topic_id: activeTopic.value?.id,
    })
    messages.value.push(sent)
    draftText.value = ''
    delete draftsByChat.value[draftKeyFor(activeDialog.value.chat_id)]
    replyToMsg.value = null
    scrollToBottom(true)
    toast.success(locale.value === 'zh' ? '附件已发送' : 'File sent')
  } catch (err: any) {
    toast.error(err.message || '发送附件失败')
  } finally {
    uploadingMedia.value = false
  }
}

const handleMediaFileSelected = async (e: Event) => {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  await uploadMediaFile(file)
}

const handleComposerPaste = async (e: ClipboardEvent) => {
  if (editingMsg.value || !activeDialog.value) return
  const items = e.clipboardData?.items
  if (!items) return
  for (let i = 0; i < items.length; i++) {
    const item = items[i]
    if (item.kind === 'file') {
      const file = item.getAsFile()
      if (file) {
        e.preventDefault()
        await uploadMediaFile(file)
        return
      }
    }
  }
}

const handleChatDragOver = (e: DragEvent) => {
  if (!activeDialog.value || editingMsg.value) return
  if (e.dataTransfer?.types?.includes('Files')) {
    e.preventDefault()
    isDraggingFile.value = true
  }
}

const handleChatDragLeave = (e: DragEvent) => {
  const current = e.currentTarget as HTMLElement | null
  if (current && e.relatedTarget && current.contains(e.relatedTarget as Node)) return
  isDraggingFile.value = false
}

const handleChatDrop = async (e: DragEvent) => {
  e.preventDefault()
  isDraggingFile.value = false
  if (!activeDialog.value || editingMsg.value) return
  const file = e.dataTransfer?.files?.[0]
  if (file) {
    await uploadMediaFile(file)
  }
}

const openForwardModal = (msg: WebChatMessage) => {
  closeMenus()
  forwardingMsg.value = msg
  showForwardModal.value = true
}

const handleForwardTo = async (targetChatId: number) => {
  if (!forwardingMsg.value || !activeDialog.value || !selectedAccount.value || forwardingLoading.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  forwardingLoading.value = true
  try {
    await forwardWebChatMessage(token, {
      account_name: selectedAccount.value,
      from_chat_id: activeDialog.value.chat_id,
      message_id: forwardingMsg.value.id,
      to_chat_id: targetChatId,
    })
    showForwardModal.value = false
    forwardingMsg.value = null
    toast.success(locale.value === 'zh' ? '消息已转发' : 'Message forwarded')
  } catch (e: any) {
    toast.error(e.message || '转发失败')
  } finally {
    forwardingLoading.value = false
  }
}

const handleRemoteSearch = async () => {
  const q = searchQuery.value.trim()
  if (!q || !selectedAccount.value || searchingRemote.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  searchingRemote.value = true
  showSearchModal.value = true
  remoteSearchResults.value = []
  try {
    remoteSearchResults.value = await searchWebChatMessages(token, selectedAccount.value, q, {
      chat_id: activeDialog.value?.chat_id,
      limit: 20,
    })
  } catch (e: any) {
    toast.error(e.message || '搜索失败')
  } finally {
    searchingRemote.value = false
  }
}

const jumpToSearchResult = async (msg: WebChatMessage) => {
  showSearchModal.value = false
  if (!msg.chat_id) return
  const existing = currentDialogs.value.find((d) => d.chat_id === msg.chat_id)
  if (existing) {
    await selectDialog(existing)
  } else {
    try {
      const token = localStorage.getItem('tg-signer-token') || ''
      const resolved = await resolveWebChatTarget(token, selectedAccount.value, String(msg.chat_id))
      await selectDialog(resolved)
    } catch {}
  }
}

const handleTogglePinDialog = async (dialog: WebChatDialog) => {
  closeMenus()
  if (!selectedAccount.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  const nextPinned = !dialog.is_pinned
  try {
    await pinWebChatDialog(token, {
      account_name: selectedAccount.value,
      chat_id: dialog.chat_id,
      pinned: nextPinned,
    })
    dialog.is_pinned = nextPinned
    toast.success(nextPinned ? (locale.value === 'zh' ? '已置顶对话' : 'Pinned') : (locale.value === 'zh' ? '已取消置顶' : 'Unpinned'))
  } catch (e: any) {
    toast.error(e.message || '置顶操作失败')
  }
}

const handleToggleMuteDialog = async (dialog: WebChatDialog) => {
  closeMenus()
  if (!selectedAccount.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  const nextMuted = !mutedChatIds.value[dialog.chat_id]
  try {
    await muteWebChatDialog(token, {
      account_name: selectedAccount.value,
      chat_id: dialog.chat_id,
      muted: nextMuted,
    })
    mutedChatIds.value = { ...mutedChatIds.value, [dialog.chat_id]: nextMuted }
    toast.success(nextMuted ? (locale.value === 'zh' ? '已静音该会话' : 'Muted') : (locale.value === 'zh' ? '已取消静音' : 'Unmuted'))
  } catch (e: any) {
    toast.error(e.message || '静音操作失败')
  }
}

const handleDisconnect = async (silent = false) => {
  closeMenus()
  const token = localStorage.getItem('tg-signer-token') || ''
  connected.value = false
  activeDialog.value = null
  activeForumDialog.value = null
  activeTopic.value = null
  forumTopics.value = []
  messages.value = []
  folders.value = []
  dialogsByTab.value = {}
  activeTab.value = 'all'
  editingMsg.value = null
  replyToMsg.value = null
  revokeAllAvatarUrls()
  revokeAllMediaPreviewUrls()
  if (!token) return
  try {
    await disconnectWebChat(token)
    if (!silent) toast.info(t('chat.disconnected'))
  } catch {}
}

const handleInputKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape') {
    cancelComposeMode()
    return
  }
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    handleSendOrEdit()
  }
}

watch(selectedAccount, async (nextAcc, prevAcc) => {
  if (prevAcc && nextAcc !== prevAcc && connected.value) {
    activeDialog.value = null
    activeForumDialog.value = null
    activeTopic.value = null
    forumTopics.value = []
    messages.value = []
    folders.value = []
    dialogsByTab.value = {}
    activeTab.value = 'all'
    revokeAllAvatarUrls()
    await connectAndRefresh()
  }
})

watch(
  () => route.query.account,
  (acc) => {
    const nextAcc = typeof acc === 'string' ? acc.trim() : ''
    if (nextAcc && accounts.value.includes(nextAcc) && selectedAccount.value !== nextAcc) {
      selectedAccount.value = nextAcc
    }
  }
)

onMounted(async () => {
  await loadInitialData()
  const qAcc = typeof route.query.account === 'string' ? route.query.account.trim() : ''
  if (qAcc && accounts.value.includes(qAcc)) {
    selectedAccount.value = qAcc
  }
  loadSnippets()
  loadAllWorkflows()
  const incomingTarget = handoffStore.consumeChatTarget()
  if (incomingTarget?.target && accounts.value.length > 0) {
    if (incomingTarget.account && accounts.value.includes(incomingTarget.account)) {
      selectedAccount.value = incomingTarget.account
    }
    searchQuery.value = incomingTarget.target
    await openTargetLink()
  }
  window.addEventListener('click', closeMenus)
  pollTimer = setInterval(() => {
    pollNewMessages(false)
  }, 3500)
})

onUnmounted(() => {
  window.removeEventListener('click', closeMenus)
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  revokeAllAvatarUrls()
  revokeAllMediaPreviewUrls()
  if (connected.value) {
    const token = localStorage.getItem('tg-signer-token') || ''
    if (token) {
      disconnectWebChat(token).catch(() => {})
    }
  }
})
</script>

<template>
  <div class="flex flex-col h-full w-full bg-[var(--tg-surface)] overflow-hidden">
    <!-- Top Slim Status & Account Bar -->
    <div class="flex flex-wrap items-center justify-between gap-2 px-3 sm:px-4 py-2 border-b border-[var(--tg-border)] bg-[var(--tg-surface)] shrink-0">
      <div class="flex items-center gap-2 min-w-0">
        <span class="text-xs text-[var(--tg-muted)] hidden sm:inline">{{ t('chat.selectAccount') }}:</span>
        <CustomSelect
          v-model="selectedAccount"
          size="xs"
          className="w-[156px] max-w-[180px]"
          triggerClass="font-mono font-medium !bg-[var(--tg-surface)]"
          :disabled="loadingAccounts || accounts.length === 0"
          :placeholder="t('chat.noAccounts')"
          :options="accounts.map((acc) => ({ value: acc, label: acc }))"
        />

        <span
          class="hidden md:inline-flex items-center gap-1.5 text-[11px] text-[var(--tg-muted)] font-mono cursor-help"
          :title="locale === 'zh' ? '单次最多拉取消息条数 · 无操作自动断开释放内存时间（可在系统设置中调整）' : 'Max messages fetched per chat · Idle auto-disconnect TTL (configurable in Settings)'"
        >
          <span class="w-1.5 h-1.5 rounded-full" :class="connected ? 'bg-emerald-500' : 'bg-slate-400'"></span>
          <span>{{ configuredMessageLimit }} 条 · {{ configuredIdleTtl }}s 释放</span>
        </span>
      </div>

      <div class="flex items-center gap-1.5 shrink-0">
        <!-- WebChat Workflow Recorder Toggle -->
        <button
          v-if="connected"
          type="button"
          @click="toggleWorkflowRecorder"
          class="inline-flex items-center gap-1.5 h-8 px-2.5 rounded-xl text-xs font-medium border transition-colors"
          :class="
            isRecordingWorkflow
              ? 'border-rose-500/40 bg-rose-500/10 text-rose-600 dark:text-rose-400'
              : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc]'
          "
          :title="locale === 'zh' ? '录制发消息与点击按钮，一键生成自动化工作流' : 'Record chat actions as workflow steps'"
        >
          <Square v-if="isRecordingWorkflow" class="w-3 h-3 fill-current" />
          <Circle v-else class="w-3 h-3 text-rose-500 fill-rose-500" />
          <span>{{ isRecordingWorkflow ? (locale === 'zh' ? `录制中 (${recordedSteps.length})` : `Rec (${recordedSteps.length})`) : (locale === 'zh' ? '录制步骤' : 'Record') }}</span>
        </button>
        <button
          type="button"
          @click="showSnippetsModal = true; if (!snippets.length) loadSnippets()"
          class="inline-flex items-center gap-1 h-8 px-2.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
          :title="locale === 'zh' ? '管理常用 Bot 快捷指令库' : 'Manage Quick Phrase Snippets'"
        >
          <Bookmark class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
          <span class="hidden sm:inline">{{ locale === 'zh' ? '快捷指令' : 'Snippets' }}</span>
        </button>

        <button
          type="button"
          @click="router.push('/settings')"
          class="inline-flex items-center gap-1 h-8 px-2 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
          :title="t('chat.openSettings')"
        >
          <Settings class="w-3.5 h-3.5" />
        </button>

        <button
          v-if="connected"
          type="button"
          @click="autoPollEnabled = !autoPollEnabled"
          class="inline-flex items-center gap-1 h-8 px-2.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
          :title="autoPollEnabled ? t('chat.autoPollOn') : t('chat.autoPollOff')"
        >
          <Pause v-if="autoPollEnabled" class="w-3 h-3 text-emerald-500" />
          <Play v-else class="w-3 h-3 text-[var(--tg-muted)]" />
          <span class="hidden sm:inline">{{ autoPollEnabled ? t('chat.autoPollOn') : t('chat.autoPollOff') }}</span>
        </button>

        <button
          type="button"
          @click="loadDialogsForTab(activeTab, true)"
          :disabled="!connected || loadingDialogs"
          :title="connected ? t('chat.refresh') : (locale === 'zh' ? '请先连接账号后再刷新会话' : 'Connect account first')"
          class="inline-flex items-center gap-1 h-8 px-2.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
        >
          <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': loadingDialogs }" />
          <span class="hidden sm:inline">{{ t('chat.refresh') }}</span>
        </button>

        <button
          v-if="connected"
          type="button"
          @click="handleDisconnect(false)"
          class="inline-flex items-center gap-1 h-8 px-2.5 rounded-xl text-xs border border-rose-500/30 bg-rose-500/10 text-rose-600 dark:text-rose-400 hover:bg-rose-500/15 transition-colors"
        >
          <Power class="w-3.5 h-3.5" />
          <span class="hidden sm:inline">{{ t('chat.disconnect') }}</span>
        </button>
      </div>
    </div>

    <!-- Live Workflow Action Recorder Bar -->
    <div
      v-if="isRecordingWorkflow"
      class="px-3 sm:px-4 py-2 border-b border-rose-500/25 bg-rose-500/8 flex flex-wrap items-center justify-between gap-2 text-xs shrink-0"
    >
      <div class="flex flex-wrap items-center gap-1.5 min-w-0 flex-1">
        <span class="w-2 h-2 rounded-full bg-rose-500 animate-pulse shrink-0"></span>
        <span class="font-medium text-rose-700 dark:text-rose-300 shrink-0">
          {{ locale === 'zh' ? `录制中 (${recordedSteps.length}步)` : `Rec (${recordedSteps.length})` }}
        </span>
        <span v-if="recordedSteps.length === 0" class="text-[11px] text-[var(--tg-muted)] truncate">
          {{ locale === 'zh' ? '发消息、点按钮，或点机器人回复下方「+ 录为结果验证」' : 'Send messages, click buttons, or capture bot replies' }}
        </span>
        <div v-else class="flex flex-wrap items-center gap-1">
          <span
            v-for="(st, sIdx) in recordedSteps"
            :key="st.id || sIdx"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)]"
          >
            <span class="font-mono text-[10px] text-[#0088cc] dark:text-[#5eb5f7]">{{ sIdx + 1 }}</span>
            <span>{{ describeRecordedStep(st) }}</span>
            <button
              type="button"
              @click="removeRecordedStep(sIdx)"
              class="text-[var(--tg-muted)] hover:text-rose-500 transition-colors"
              :title="locale === 'zh' ? '移除此步' : 'Remove step'"
            >
              <X class="w-3 h-3" />
            </button>
          </span>
        </div>
      </div>
      <div class="flex items-center gap-1.5 shrink-0">
        <button
          v-if="recordedSteps.length > 0"
          type="button"
          @click="clearRecording"
          class="px-2.5 py-1 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
        >
          {{ locale === 'zh' ? '清空' : 'Clear' }}
        </button>
        <button
          v-if="recordedSteps.length > 0"
          type="button"
          @click="openAppendToWorkflowModal"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-medium border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc]"
        >
          <Plus class="w-3 h-3 text-[#0088cc] dark:text-[#5eb5f7]" />
          <span>{{ locale === 'zh' ? '追加到已有任务' : 'Append' }}</span>
        </button>
        <button
          type="button"
          @click="finishRecordingToWorkflow"
          :disabled="recordedSteps.length === 0"
          class="inline-flex items-center gap-1 px-3 py-1 rounded-lg text-[11px] font-medium tg-accent-btn disabled:opacity-40"
        >
          <Workflow class="w-3 h-3" />
          <span>{{ locale === 'zh' ? '生成新任务' : 'Build Task' }}</span>
        </button>
      </div>
    </div>

    <!-- Eco Standby Screen -->
    <div v-if="!connected && !loadingDialogs" class="flex-1 flex flex-col items-center justify-center p-6 text-center bg-[var(--tg-bg)]">
      <div class="w-14 h-14 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center mb-4 text-[#0088cc] dark:text-[#5eb5f7] shadow-xs">
        <MessageSquare class="w-6 h-6" stroke-width="1.6" />
      </div>
      <p class="text-sm font-semibold text-[var(--tg-text)] mb-1.5">{{ t('chat.standbyTitle') }}</p>
      <p class="text-xs text-[var(--tg-muted)] max-w-md leading-relaxed mb-5">{{ t('chat.standbyHint') }}</p>
      <button
        type="button"
        @click="connectAndRefresh"
        :disabled="!selectedAccount"
        class="inline-flex items-center gap-2 px-5 py-2.5 rounded-full text-xs font-medium tg-accent-btn disabled:opacity-40"
      >
        <span>{{ t('chat.connectNow') }}</span>
      </button>
    </div>

    <!-- Main 2-Pane Telegram Web Interface -->
    <div v-else class="flex-1 flex overflow-hidden min-h-0">
      <!-- Left Pane: Forum Topics View OR Folders + Dialogs List -->
      <aside
        class="w-full md:w-72 lg:w-80 shrink-0 border-r border-[var(--tg-border)] flex flex-col bg-[var(--tg-surface)] min-h-0"
        :class="showMobileChatPane ? 'hidden md:flex' : 'flex'"
      >
        <!-- ===== Forum Topics Sub-List Mode ===== -->
        <template v-if="activeForumDialog">
          <div class="flex items-center gap-2 px-3 h-12 border-b border-[var(--tg-border)] bg-[var(--tg-surface)] shrink-0">
            <button
              type="button"
              @click="exitForumTopics"
              class="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors shrink-0"
            >
              <ArrowLeft class="w-3.5 h-3.5" />
              <span>{{ t('chat.topicsBack') }}</span>
            </button>
            <div class="h-4 w-px bg-[var(--tg-border)] shrink-0"></div>
            <div class="min-w-0 flex-1">
              <div class="text-xs font-medium text-[var(--tg-text)] truncate">{{ activeForumDialog.title }}</div>
            </div>
            <button
              type="button"
              @click="openForumTopics(activeForumDialog)"
              :aria-label="locale === 'zh' ? '刷新话题列表' : 'Refresh topics'"
              :title="locale === 'zh' ? '刷新话题列表' : 'Refresh topics'"
              class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
            >
              <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': loadingTopics }" />
            </button>
          </div>

          <div class="flex-1 overflow-y-auto custom-scrollbar divide-y divide-[var(--tg-border)]/60">
            <div v-if="loadingTopics" class="flex items-center justify-center py-14">
              <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
            </div>
            <div v-else-if="forumTopics.length === 0" class="px-4 py-12 text-center text-xs text-[var(--tg-muted)]">
              {{ t('chat.noTopics') }}
            </div>
            <button
              v-for="topic in forumTopics"
              :key="topic.id"
              type="button"
              @click="selectTopic(topic)"
              class="w-full text-left px-3 py-2.5 flex items-center gap-2.5 hover:bg-[var(--tg-subtle)] transition-colors"
              :class="activeTopic?.id === topic.id ? 'bg-[#e5f3fb]/85 dark:bg-[#2b5278]/65' : ''"
            >
              <div class="w-8 h-8 rounded-full shrink-0 flex items-center justify-center bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[#0088cc] dark:text-[#5eb5f7]">
                <Hash class="w-3.5 h-3.5" />
              </div>
              <div class="min-w-0 flex-1">
                <div class="flex items-center justify-between gap-1.5">
                  <div class="flex items-center gap-1 min-w-0">
                    <span class="text-xs font-medium text-[var(--tg-text)] truncate">{{ topic.title }}</span>
                    <Lock v-if="topic.is_closed" class="w-3 h-3 text-[var(--tg-muted)] shrink-0" />
                  </div>
                  <span class="text-[10px] font-mono text-[var(--tg-muted)] shrink-0">{{ formatTime(topic.last_message_date) }}</span>
                </div>
                <div class="flex items-center justify-between gap-1.5 mt-0.5">
                  <span class="text-[11px] text-[var(--tg-muted)] truncate">{{ topic.last_message || `#${topic.id}` }}</span>
                  <span
                    v-if="topic.unread_count > 0"
                    class="px-1.5 py-0 text-[10px] font-mono font-semibold bg-[#0088cc] dark:bg-[#5eb5f7] text-white dark:text-[#0e1621] rounded-full shrink-0"
                  >
                    {{ topic.unread_count > 99 ? '99+' : topic.unread_count }}
                  </span>
                </div>
              </div>
            </button>
          </div>
        </template>

        <!-- ===== Main Dialogs List + Folders Mode ===== -->
        <template v-else>
          <!-- Telegram Native Chat Folders & Archived Tabs -->
          <div class="flex items-center gap-1 px-2 py-2 border-b border-[var(--tg-border)] overflow-x-auto no-scrollbar shrink-0 bg-[var(--tg-surface)]">
            <button
              type="button"
              @click="switchTab('all')"
              class="px-2.5 py-1 rounded-full text-[11px] font-medium whitespace-nowrap transition-colors shrink-0"
              :class="
                activeTab === 'all'
                  ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                  : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
              "
            >
              {{ t('chat.folderAll') }}
            </button>

            <button
              v-for="f in folders"
              :key="f.id"
              type="button"
              @click="switchTab(`folder:${f.id}`)"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium whitespace-nowrap transition-colors shrink-0"
              :class="
                activeTab === `folder:${f.id}`
                  ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                  : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
              "
            >
              <Folder class="w-3 h-3 opacity-70" />
              <span>{{ f.title }}</span>
            </button>

            <button
              type="button"
              @click="switchTab('archived')"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium whitespace-nowrap transition-colors shrink-0 ml-auto"
              :class="
                activeTab === 'archived'
                  ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
                  : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
              "
            >
              <Archive class="w-3 h-3" />
              <span>{{ t('chat.folderArchived') }}</span>
            </button>
          </div>

          <!-- Search & Direct Open @username / t.me Link -->
          <div class="p-2.5 border-b border-[var(--tg-border)] flex items-center gap-1.5 shrink-0 bg-[var(--tg-surface)]">
            <div class="relative flex-1 min-w-0">
              <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                v-model="searchQuery"
                @keydown.enter="looksLikeTargetLink && openTargetLink()"
                :placeholder="t('chat.searchPlaceholder')"
                class="w-full h-8 pl-8 pr-3 rounded-full text-xs bg-[var(--tg-subtle)] border border-transparent focus:border-[#0088cc] text-[var(--tg-text)] outline-none transition-colors"
              />
            </div>
            <button
              v-if="looksLikeTargetLink"
              type="button"
              @click="openTargetLink"
              :disabled="resolvingTarget"
              class="h-8 px-3 rounded-full text-xs font-medium tg-accent-btn shrink-0 disabled:opacity-50"
            >
              {{ resolvingTarget ? '...' : t('chat.openTarget') }}
            </button>
            <button
              v-else-if="searchQuery.trim()"
              type="button"
              @click="handleRemoteSearch"
              :disabled="searchingRemote"
              class="h-8 px-2.5 rounded-full text-[11px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] shrink-0 disabled:opacity-50"
              :title="locale === 'zh' ? '按需远程搜索消息' : 'Search remote messages'"
            >
              {{ locale === 'zh' ? '搜消息' : 'Search' }}
            </button>
            <button
              type="button"
              @click="unreadOnly = !unreadOnly"
              class="h-8 px-2.5 rounded-full text-[11px] border transition-colors shrink-0"
              :class="
                unreadOnly
                  ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/40 font-medium'
                  : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:text-[var(--tg-text)]'
              "
              :title="locale === 'zh' ? '仅显示未读会话' : 'Unread only'"
            >
              {{ locale === 'zh' ? '未读' : 'Unread' }}
            </button>
          </div>

          <!-- Dialog Rows -->
          <div class="flex-1 overflow-y-auto custom-scrollbar divide-y divide-[var(--tg-border)]/60">
            <div v-if="loadingDialogs && currentDialogs.length === 0" class="flex items-center justify-center py-14">
              <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
            </div>
            <div v-else-if="filteredDialogs.length === 0" class="px-4 py-12 text-center text-xs text-[var(--tg-muted)]">
              {{ t('chat.emptyDialogs') }}
            </div>
            <div
              v-for="d in filteredDialogs"
              :key="d.chat_id"
              @click="selectDialog(d)"
              @contextmenu="openDialogContextMenu(d, $event)"
              class="group w-full text-left px-3 py-2.5 flex items-center gap-2.5 hover:bg-[var(--tg-subtle)] transition-colors cursor-pointer"
              :class="activeDialog?.chat_id === d.chat_id ? 'bg-[#e5f3fb]/90 dark:bg-[#2b5278]/65' : ''"
            >
              <!-- Lazy Chat Avatar (Telegram Native Circle) -->
              <div class="w-10 h-10 shrink-0 rounded-full overflow-hidden bg-[#e5f3fb] dark:bg-[#233245] border border-[var(--tg-border)] flex items-center justify-center text-[#0077b5] dark:text-[#7dd3fc] font-semibold text-xs">
                <img
                  v-if="d.photo_file_id && avatarUrls[d.photo_file_id]"
                  :src="avatarUrls[d.photo_file_id]"
                  :alt="d.title"
                  loading="lazy"
                  class="w-full h-full object-cover"
                />
                <span v-else-if="d.title">{{ getAvatarInitial(d.title) }}</span>
                <component v-else :is="getDialogIcon(d.type)" class="w-4 h-4" />
              </div>

              <div class="min-w-0 flex-1">
                <div class="flex items-center justify-between gap-1.5">
                  <div class="flex items-center gap-1 min-w-0">
                    <span class="text-xs font-medium text-[var(--tg-text)] truncate">{{ d.title }}</span>
                    <span
                      v-if="d.is_forum"
                      class="inline-flex items-center px-1.5 py-0 rounded-md text-[10px] font-mono bg-[var(--tg-subtle)] text-[var(--tg-muted)] border border-[var(--tg-border)] shrink-0"
                    >
                      #
                    </span>
                    <span
                      v-if="getWorkflowsForDialog(d).length > 0"
                      class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-full text-[10px] font-medium shrink-0"
                      :class="
                        getWorkflowsForDialog(d).some((w) => w.enabled !== false && w.trigger_mode === 'monitor')
                          ? 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400'
                          : getWorkflowsForDialog(d).some((w) => w.enabled !== false)
                            ? 'bg-[#0088cc]/12 text-[#0088cc] dark:text-[#5eb5f7]'
                            : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)]'
                      "
                      :title="getWorkflowsForDialog(d).map((w) => w.name).join(' · ')"
                    >
                      <Radio
                        v-if="getWorkflowsForDialog(d).some((w) => w.enabled !== false && w.trigger_mode === 'monitor')"
                        class="w-2.5 h-2.5"
                      />
                      <Clock
                        v-else-if="getWorkflowsForDialog(d).some((w) => w.enabled !== false)"
                        class="w-2.5 h-2.5"
                      />
                      <Pause v-else class="w-2.5 h-2.5" />
                      <span v-if="getWorkflowsForDialog(d).length > 1">{{ getWorkflowsForDialog(d).length }}</span>
                    </span>
                  </div>
                  <span class="text-[10px] font-mono text-[var(--tg-muted)] shrink-0">{{ formatTime(d.last_message_date) }}</span>
                </div>
                <div class="flex items-center justify-between gap-1.5 mt-0.5">
                  <span class="text-[11px] text-[var(--tg-muted)] truncate">{{ d.last_message || (d.username ? `@${d.username}` : d.type) }}</span>
                  <div class="flex items-center gap-1 shrink-0">
                    <button
                      v-if="d.unread_count > 0"
                      type="button"
                      @click.stop="handleMarkDialogRead(d, true)"
                      class="hidden group-hover:inline-flex p-0.5 text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7]"
                      :title="t('chat.markRead')"
                    >
                      <CheckCheck class="w-3.5 h-3.5" />
                    </button>
                    <span
                      v-if="d.unread_count > 0"
                      class="px-1.5 py-0 rounded-full text-[10px] font-mono font-semibold bg-[#0088cc] dark:bg-[#5eb5f7] text-white dark:text-[#0e1621]"
                    >
                      {{ d.unread_count > 99 ? '99+' : d.unread_count }}
                    </span>
                    <button
                      type="button"
                      @click.stop="openDialogContextMenu(d, $event)"
                      :aria-label="locale === 'zh' ? '会话操作菜单' : 'Chat actions'"
                      :title="locale === 'zh' ? '会话操作菜单' : 'Chat actions'"
                      class="p-0.5 text-[var(--tg-muted)] opacity-70 sm:opacity-0 sm:group-hover:opacity-100 hover:text-[var(--tg-text)] transition-opacity"
                    >
                      <MoreVertical class="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            </div>

            <div v-if="canLoadMoreDialogs" class="p-2.5 flex justify-center">
              <button
                type="button"
                @click="loadMoreDialogs"
                :disabled="loadingDialogs"
                class="w-full py-1.5 rounded-xl text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-dashed border-[var(--tg-border)] hover:border-[#0088cc] transition-colors disabled:opacity-50"
              >
                {{ loadingDialogs ? t('common.loading') : t('chat.loadMoreDialogs') }}
              </button>
            </div>
          </div>
        </template>
      </aside>

      <!-- Right Pane: Active Conversation or Topic -->
      <section
        @dragover="handleChatDragOver"
        @dragleave="handleChatDragLeave"
        @drop="handleChatDrop"
        class="relative flex-1 flex flex-col min-w-0 min-h-0 bg-[var(--tg-chat-wall)]"
        :class="showMobileChatPane ? 'flex' : 'hidden md:flex'"
      >
        <!-- Drag & Drop Upload Overlay -->
        <div
          v-if="isDraggingFile"
          class="absolute inset-2 z-50 rounded-2xl border-2 border-dashed border-[#0088cc] dark:border-[#5eb5f7] bg-[var(--tg-surface)]/92 flex items-center justify-center pointer-events-none"
        >
          <span class="text-xs font-medium text-[#0088cc] dark:text-[#5eb5f7]">
            {{ locale === 'zh' ? '松开鼠标即可发送图片或文件（≤10MB）' : 'Drop photo or file to send (<=10MB)' }}
          </span>
        </div>
        <!-- Empty Selection Placeholder -->
        <div v-if="!activeDialog" class="flex-1 flex flex-col items-center justify-center p-6 text-center">
          <div class="w-12 h-12 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center mb-3 text-[#0088cc] dark:text-[#5eb5f7]">
            <MessageSquare class="w-5 h-5" stroke-width="1.5" />
          </div>
          <p class="text-sm font-medium text-[var(--tg-text)]">{{ t('chat.pickDialogTitle') }}</p>
          <p class="text-xs text-[var(--tg-muted)] max-w-sm mt-1.5 leading-relaxed">{{ t('chat.pickDialogHint') }}</p>
        </div>

        <!-- Forum Group Opened Without Topic Selected Yet (Desktop Hint) -->
        <div
          v-else-if="activeDialog.is_forum && !activeTopic && !isCurrentArchivedChat"
          class="flex-1 flex flex-col items-center justify-center p-6 text-center"
        >
          <div class="w-12 h-12 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center mb-3 text-[#0088cc] dark:text-[#5eb5f7]">
            <Hash class="w-5 h-5" />
          </div>
          <p class="text-sm font-medium text-[var(--tg-text)]">{{ t('chat.pickTopicTitle') }}</p>
          <p class="text-xs text-[var(--tg-muted)] max-w-sm mt-1.5 leading-relaxed">{{ t('chat.pickTopicHint') }}</p>
        </div>

        <template v-else>
          <!-- Chat Header with Avatar, Topic Badge & Client Actions -->
          <div class="flex items-center justify-between gap-2 px-3 sm:px-4 h-12 border-b border-[var(--tg-border)] bg-[var(--tg-surface)] shrink-0">
            <div class="flex items-center gap-2.5 min-w-0">
              <button
                type="button"
                @click="handleMobileBack"
                class="md:hidden p-1.5 -ml-1 rounded-xl text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
                :title="t('chat.backToList')"
              >
                <ArrowLeft class="w-4 h-4" />
              </button>
              <div class="w-8 h-8 shrink-0 rounded-full overflow-hidden bg-[#e5f3fb] dark:bg-[#233245] border border-[var(--tg-border)] flex items-center justify-center text-[#0077b5] dark:text-[#7dd3fc] text-xs font-semibold">
                <img
                  v-if="activeDialog.photo_file_id && avatarUrls[activeDialog.photo_file_id]"
                  :src="avatarUrls[activeDialog.photo_file_id]"
                  :alt="activeDialog.title"
                  class="w-full h-full object-cover"
                />
                <span v-else>{{ getAvatarInitial(activeDialog.title) }}</span>
              </div>
              <div class="min-w-0">
                <div class="flex items-center gap-1.5">
                  <span class="text-xs sm:text-sm font-semibold text-[var(--tg-text)] truncate">
                    {{ activeTopic ? `# ${activeTopic.title}` : activeDialog.title }}
                  </span>
                  <span
                    v-if="isCurrentArchivedChat"
                    class="px-1.5 py-0 rounded-md text-[10px] bg-[var(--tg-subtle)] text-[var(--tg-muted)] border border-[var(--tg-border)] shrink-0"
                  >
                    {{ t('chat.folderArchived') }}
                  </span>
                </div>
                <div class="text-[10px] font-mono text-[var(--tg-muted)] truncate">
                  {{ activeTopic ? activeDialog.title : (activeDialog.username ? `@${activeDialog.username}` : `ID: ${activeDialog.chat_id}`) }}
                </div>
              </div>
            </div>

            <div class="flex items-center gap-1 shrink-0">
              <button
                type="button"
                @click="showAutomationDrawer = !showAutomationDrawer"
                class="hidden lg:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl text-[11px] font-medium border transition-colors"
                :class="
                  showAutomationDrawer
                    ? 'bg-[#e5f3fb] dark:bg-[#2b5278]/85 text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/30'
                    : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:text-[var(--tg-text)]'
                "
                :title="locale === 'zh' ? '展开/收起此会话的自动化侧栏' : 'Toggle automation sidebar'"
              >
                <PanelRight class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '自动化' : 'Automation' }}</span>
                <span
                  v-if="activeDialogWorkflows.length > 0"
                  class="px-1.5 py-0 rounded-full text-[10px] font-mono font-semibold bg-[#0088cc] text-white"
                >
                  {{ activeDialogWorkflows.length }}
                </span>
              </button>

              <button
                type="button"
                @click="createAutomationFromCurrentDialog"
                class="inline-flex lg:hidden items-center gap-1 px-2.5 py-1 rounded-xl text-[11px] font-medium bg-[#e5f3fb] dark:bg-[#2b5278]/80 text-[#0077b5] dark:text-[#e8f4ff] hover:opacity-90 transition-opacity"
                :title="locale === 'zh' ? '以此会话一键创建定时签到或关键词监控任务' : 'Turn this chat into an automation task'"
              >
                <Workflow class="w-3.5 h-3.5" />
                <span class="hidden sm:inline">{{ (activeDialog.type === 'group' || activeDialog.type === 'supergroup' || activeDialog.type === 'channel') ? (locale === 'zh' ? '监控此群' : 'Monitor') : (locale === 'zh' ? '转为任务' : 'Automate') }}</span>
              </button>

              <button
                type="button"
                @click="handleMarkDialogRead(activeDialog, true)"
                class="inline-flex items-center gap-1 px-2 py-1 rounded-xl text-[11px] text-[var(--tg-muted)] hover:text-emerald-600 dark:hover:text-emerald-400 hover:bg-[var(--tg-subtle)] transition-colors"
                :title="t('chat.markRead')"
              >
                <CheckCheck class="w-3.5 h-3.5" />
                <span class="hidden sm:inline">{{ t('chat.markRead') }}</span>
              </button>

              <button
                type="button"
                @click="copyCurrentChatId"
                class="p-1.5 rounded-xl text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="locale === 'zh' ? `复制会话 ID (${activeDialog.chat_id}${activeTopic ? ` · 话题 ${activeTopic.id}` : ''})` : `Copy Chat ID (${activeDialog.chat_id})`"
                :aria-label="locale === 'zh' ? '复制会话 ID' : 'Copy Chat ID'"
              >
                <Hash class="w-3.5 h-3.5" />
              </button>

              <button
                v-if="messages.length > 0"
                type="button"
                @click="exportConversationMarkdown"
                class="p-1.5 rounded-xl text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="locale === 'zh' ? '导出当前聊天记录为 Markdown' : 'Export chat transcript (.md)'"
                :aria-label="locale === 'zh' ? '导出当前聊天记录' : 'Export chat transcript'"
              >
                <Download class="w-3.5 h-3.5" />
              </button>

              <button
                type="button"
                @click="handleToggleArchiveDialog(activeDialog)"
                class="p-1.5 rounded-xl text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="isCurrentArchivedChat ? t('chat.unarchiveChat') : t('chat.archiveChat')"
              >
                <ArchiveRestore v-if="isCurrentArchivedChat" class="w-3.5 h-3.5" />
                <Archive v-else class="w-3.5 h-3.5" />
              </button>

              <button
                type="button"
                @click="isCurrentArchivedChat && !archivedHistoryLoaded ? loadArchivedHistoryOnce() : pollNewMessages(true)"
                class="p-1.5 rounded-xl text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="t('chat.refresh')"
              >
                <RefreshCw class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <!-- Archived Guard -->
          <div
            v-if="isCurrentArchivedChat && !archivedHistoryLoaded"
            class="flex-1 flex flex-col items-center justify-center p-6 text-center bg-[var(--tg-chat-wall)]"
          >
            <div class="w-12 h-12 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center mb-3 text-[var(--tg-muted)]">
              <Archive class="w-5 h-5" />
            </div>
            <p class="text-xs sm:text-sm font-medium text-[var(--tg-text)] mb-1">
              {{ t('chat.archivedNoReadTitle') }}
            </p>
            <p class="text-xs text-[var(--tg-muted)] max-w-sm leading-relaxed mb-4">
              {{ t('chat.archivedNoReadDesc') }}
            </p>
            <div class="flex flex-wrap items-center justify-center gap-2">
              <button
                type="button"
                @click="loadArchivedHistoryOnce"
                class="px-3.5 py-1.5 rounded-xl text-xs font-medium tg-accent-btn"
              >
                {{ t('chat.archivedLoadOnce') }}
              </button>
              <button
                type="button"
                @click="handleMarkDialogRead(activeDialog, true)"
                class="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
              >
                <CheckCheck class="w-3.5 h-3.5" />
                <span>{{ t('chat.markRead') }}</span>
              </button>
            </div>
          </div>

          <!-- Messages Stream -->
          <div
            v-else
            ref="messagesContainer"
            class="flex-1 overflow-y-auto px-3 sm:px-5 py-4 space-y-3 bg-[var(--tg-chat-wall)] custom-scrollbar"
          >
            <div v-if="hasMoreMessages" class="flex justify-center pb-1">
              <button
                type="button"
                @click="loadOlderMessages"
                :disabled="loadingOlder"
                class="px-3.5 py-1 rounded-full text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] transition-colors disabled:opacity-50"
              >
                {{ loadingOlder ? t('common.loading') : t('chat.loadMore') }}
              </button>
            </div>

            <div v-if="loadingMessages" class="flex items-center justify-center py-16">
              <Loader2 class="w-5 h-5 animate-spin text-[#0088cc] dark:text-[#5eb5f7]" />
            </div>

            <div v-else-if="messages.length === 0" class="text-center py-16 text-xs text-[var(--tg-muted)]">
              {{ t('chat.noMessages') }}
            </div>

            <div
              v-for="msg in messages"
              :key="msg.id"
              class="flex flex-col group"
              :class="msg.is_outgoing ? 'items-end' : 'items-start'"
            >
              <div class="max-w-[88%] sm:max-w-[75%] space-y-1">
                <!-- Bubble (Telegram Native Rounded Bubble) -->
                <div
                  @contextmenu="openMsgContextMenu(msg, $event)"
                  class="relative px-3.5 py-2 rounded-2xl border text-xs leading-relaxed break-words whitespace-pre-wrap transition-colors shadow-2xs"
                  :class="[
                    msg.is_outgoing
                      ? 'bg-[#0088cc] dark:bg-[#2b5278] text-white border-[#0077b5] dark:border-[#366491] rounded-br-md tg-bubble-out'
                      : 'bg-[var(--tg-surface)] text-[var(--tg-text)] border-[var(--tg-border)] rounded-bl-md tg-bubble-in',
                    editingMsg?.id === msg.id ? 'ring-2 ring-amber-500' : '',
                  ]"
                >
                  <div
                    v-if="!msg.is_outgoing && msg.sender_name && (activeDialog.type === 'group' || activeDialog.type === 'supergroup')"
                    class="text-[10px] font-semibold text-emerald-600 dark:text-emerald-400 mb-0.5"
                  >
                    {{ msg.sender_name }}
                  </div>

                  <div
                    v-if="msg.reply_to?.text"
                    class="mb-1.5 pl-2 border-l-2 text-[11px] opacity-75 truncate"
                    :class="msg.is_outgoing ? 'border-emerald-400 dark:border-emerald-600' : 'border-[#0088cc]/60 dark:border-[#5eb5f7]/60'"
                  >
                    {{ msg.reply_to.text }}
                  </div>

                  <div v-if="msg.media_type" class="mb-1.5 space-y-1.5">
                    <img
                      v-if="activeDialog && mediaPreviewUrls[`${activeDialog.chat_id}:${msg.id}`]"
                      :src="mediaPreviewUrls[`${activeDialog.chat_id}:${msg.id}`]"
                      :alt="msg.media_info?.file_name || 'image'"
                      class="max-w-full max-h-64 rounded-xl object-contain border border-[var(--tg-border)] bg-black/5"
                    />
                    <div class="inline-flex items-center gap-1.5 flex-wrap">
                      <button
                        v-if="msg.media_info?.can_download"
                        type="button"
                        @click="handleLoadOrDownloadMedia(msg, false)"
                        :disabled="loadingMediaKey === `${activeDialog?.chat_id}:${msg.id}`"
                        class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] font-mono border transition-colors"
                        :class="
                          msg.is_outgoing
                            ? 'bg-white/15 border-white/25 text-white hover:bg-white/25'
                            : 'bg-[var(--tg-subtle)] border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc]'
                        "
                      >
                        <Loader2 v-if="loadingMediaKey === `${activeDialog?.chat_id}:${msg.id}`" class="w-3 h-3 animate-spin" />
                        <ImageIcon v-else-if="msg.media_info?.is_image" class="w-3 h-3" />
                        <FileText v-else class="w-3 h-3" />
                        <span>{{ formatMediaBadge(msg.media_type) }}</span>
                        <span class="opacity-70">· {{ msg.media_info?.is_image ? (locale === 'zh' ? '点击预览' : 'Preview') : (locale === 'zh' ? '下载' : 'Download') }}</span>
                      </button>
                      <span
                        v-else
                        class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-lg text-[10px] font-mono border"
                        :class="
                          msg.is_outgoing
                            ? 'bg-white/15 border-white/25 text-white'
                            : 'bg-[var(--tg-subtle)] border-[var(--tg-border)] text-[var(--tg-muted)]'
                        "
                      >
                        <ImageIcon v-if="msg.media_type === 'photo' || msg.media_type === 'gif'" class="w-3 h-3" />
                        <FileText v-else class="w-3 h-3" />
                        <span>{{ formatMediaBadge(msg.media_type) }}</span>
                      </span>
                      <button
                        v-if="activeDialog && msg.media_info?.is_image && mediaPreviewUrls[`${activeDialog.chat_id}:${msg.id}`]"
                        type="button"
                        @click="handleLoadOrDownloadMedia(msg, true)"
                        class="p-0.5 opacity-70 hover:opacity-100"
                        :title="locale === 'zh' ? '下载原图' : 'Download'"
                      >
                        <Download class="w-3 h-3" />
                      </button>
                    </div>
                  </div>

                  <!-- Safe Rich Formatted Telegram Message Body (raw text NEVER enters v-html) -->
                  <div
                    v-if="msg.formatted_html"
                    class="tg-rich-text"
                    @click="handleMessageBodyClick"
                    v-html="msg.formatted_html"
                  ></div>
                  <div
                    v-else-if="msg.text"
                    class="tg-rich-text whitespace-pre-wrap"
                  >{{ msg.text }}</div>

                  <!-- Clean Minimalist Timestamp + Hover/Menu Trigger (No noisy 5-icon clutter) -->
                  <div class="flex items-center justify-end gap-1.5 mt-1 text-[10px] font-mono opacity-60">
                    <span v-if="msg.is_edited">{{ t('chat.edited') }}</span>
                    <span>{{ formatTime(msg.date) }}</span>
                    <button
                      type="button"
                      @click.stop="openMsgContextMenu(msg, $event)"
                      class="opacity-70 sm:opacity-0 sm:group-hover:opacity-100 hover:opacity-100 transition-opacity"
                      :title="t('chat.edit')"
                    >
                      <MoreVertical class="w-3 h-3" />
                    </button>
                  </div>
                </div>

                <!-- Interactive Inline Keyboard Buttons -->
                <div v-if="msg.inline_buttons?.length" class="space-y-1">
                  <div
                    v-for="(row, rIdx) in msg.inline_buttons"
                    :key="rIdx"
                    class="flex flex-wrap gap-1"
                  >
                    <button
                      v-for="(btn, bIdx) in row"
                      :key="bIdx"
                      type="button"
                      @click="handleInlineButtonClick(msg, btn)"
                      :disabled="clickingBtnKey === `${msg.id}:${btn.callback_data}`"
                      class="flex-1 min-w-[72px] inline-flex items-center justify-center gap-1 px-2.5 py-1.5 rounded-xl text-[11px] font-medium bg-[var(--tg-surface)] text-[var(--tg-text)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] hover:text-[#0088cc] dark:hover:text-[#7dd3fc] transition-colors disabled:opacity-50"
                    >
                      <Loader2 v-if="clickingBtnKey === `${msg.id}:${btn.callback_data}`" class="w-3 h-3 animate-spin" />
                      <span class="truncate">{{ btn.text }}</span>
                      <ExternalLink v-if="btn.url && !btn.callback_data" class="w-3 h-3 opacity-60 shrink-0" />
                    </button>
                  </div>
                </div>

                <!-- Capture Bot Reply as check_result while Recording -->
                <div v-if="isRecordingWorkflow && !msg.is_outgoing && msg.text" class="flex items-center gap-1.5 pt-0.5">
                  <button
                    type="button"
                    @click="recordCheckResultFromMessage(msg)"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-medium bg-[var(--tg-surface)] border border-emerald-500/35 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 transition-colors"
                  >
                    <CheckCircle2 class="w-3 h-3" />
                    <span>{{ locale === 'zh' ? '+ 录为结果验证' : '+ Record Check' }}</span>
                  </button>
                </div>
              </div>
            </div>
          </div>

          <!-- Bot Reply Keyboard Bar -->
          <div
            v-if="latestReplyKeyboard.length > 0 && (!isCurrentArchivedChat || archivedHistoryLoaded)"
            class="px-3 py-2 border-t border-[var(--tg-border)] bg-[var(--tg-subtle)] space-y-1.5 max-h-32 overflow-y-auto shrink-0"
          >
            <div v-for="(row, rIdx) in latestReplyKeyboard" :key="rIdx" class="flex gap-1.5">
              <button
                v-for="(label, bIdx) in row"
                :key="bIdx"
                type="button"
                @click="handleSendOrEdit(label)"
                :disabled="sending"
                class="flex-1 px-2 py-1.5 rounded-xl text-xs bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] text-[var(--tg-text)] truncate transition-colors"
              >
                {{ label }}
              </button>
            </div>
          </div>

          <!-- Edit Mode Banner -->
          <div
            v-if="editingMsg"
            class="flex items-center justify-between gap-2 px-3 py-1.5 bg-amber-500/10 border-t border-amber-500/25 text-xs shrink-0"
          >
            <div class="flex items-center gap-1.5 min-w-0">
              <Pencil class="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
              <span class="text-amber-700 dark:text-amber-300 font-medium shrink-0">{{ t('chat.editingMsg') }}:</span>
              <span class="text-[var(--tg-text)] truncate">{{ editingMsg.text }}</span>
            </div>
            <button type="button" @click="cancelComposeMode" :aria-label="locale === 'zh' ? '取消编辑' : 'Cancel edit'" class="text-[var(--tg-muted)] hover:text-[var(--tg-text)]">
              <X class="w-3.5 h-3.5" />
            </button>
          </div>

          <!-- Reply Banner -->
          <div
            v-else-if="replyToMsg"
            class="flex items-center justify-between gap-2 px-3 py-1.5 bg-[var(--tg-subtle)] border-t border-[var(--tg-border)] text-xs shrink-0"
          >
            <div class="flex items-center gap-1.5 min-w-0">
              <Reply class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7] shrink-0" />
              <span class="text-[var(--tg-muted)] shrink-0">{{ t('chat.replyingTo') }}:</span>
              <span class="text-[var(--tg-text)] truncate">{{ replyToMsg.text || `[${replyToMsg.media_type}]` }}</span>
            </div>
            <button type="button" @click="replyToMsg = null" :aria-label="locale === 'zh' ? '取消回复' : 'Cancel reply'" class="text-[var(--tg-muted)] hover:text-[var(--tg-text)]">
              <X class="w-3.5 h-3.5" />
            </button>
          </div>

          <!-- Slash Command Auto-Suggest Popover -->
          <div
            v-if="slashSuggestions.length > 0"
            class="px-3 py-1.5 border-t border-[var(--tg-border)] bg-[var(--tg-surface)] space-y-1 shrink-0"
          >
            <div class="text-[10px] text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '快捷指令联想（点击填入）' : 'Slash command suggestions' }}
            </div>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="s in slashSuggestions"
                :key="`slash_${s.id}`"
                type="button"
                @click="applySnippet(s, false)"
                class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl text-xs bg-[#e5f3fb]/80 dark:bg-[#2b5278]/70 text-[#0077b5] dark:text-[#e8f4ff] hover:opacity-90 transition-opacity"
              >
                <span class="font-mono font-semibold">{{ s.text }}</span>
                <span class="text-[10px] opacity-75">{{ s.label }}</span>
              </button>
            </div>
          </div>

          <!-- Quick Snippets Bar above Composer -->
          <div
            v-if="snippets.length > 0 && (!isCurrentArchivedChat || archivedHistoryLoaded)"
            class="px-3 py-1.5 border-t border-[var(--tg-border)] bg-[var(--tg-surface)] flex items-center gap-1.5 overflow-x-auto no-scrollbar shrink-0"
          >
            <button
              v-for="snp in snippets"
              :key="snp.id"
              type="button"
              @click="applySnippet(snp, $event.shiftKey)"
              class="px-2.5 py-0.5 rounded-full text-[11px] bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] whitespace-nowrap transition-colors shrink-0"
              :title="`${snp.text}（点击填入，Shift+点击直接发送）`"
            >
              {{ snp.label }}
            </button>
            <button
              type="button"
              @click="showSnippetsModal = true"
              class="px-2 py-0.5 rounded-full text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] border border-dashed border-[var(--tg-border)] shrink-0"
              :title="locale === 'zh' ? '编辑快捷指令' : 'Manage snippets'"
            >
              +
            </button>
          </div>

          <!-- Message Composer -->
          <div class="p-2.5 sm:p-3 border-t border-[var(--tg-border)] bg-[var(--tg-surface)] flex items-end gap-2 shrink-0">
            <input
              ref="mediaFileInput"
              type="file"
              class="hidden"
              @change="handleMediaFileSelected"
            />
            <button
              v-if="!editingMsg"
              type="button"
              @click="triggerMediaUpload"
              :disabled="uploadingMedia"
              class="h-[38px] w-[38px] rounded-full inline-flex items-center justify-center border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-[#0088cc] transition-colors shrink-0 disabled:opacity-40"
              :title="locale === 'zh' ? '发送图片或文件（≤10MB）' : 'Send photo or file (<=10MB)'"
            >
              <Loader2 v-if="uploadingMedia" class="w-4 h-4 animate-spin" />
              <Paperclip v-else class="w-4 h-4" />
            </button>
            <textarea
              ref="composerInput"
              v-model="draftText"
              rows="1"
              @keydown="handleInputKeydown"
              @paste="handleComposerPaste"
              :placeholder="t('chat.inputPlaceholder')"
              class="flex-1 min-h-[38px] max-h-28 px-3.5 py-2 rounded-2xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc] resize-none"
            ></textarea>
            <button
              type="button"
              @click="handleSendOrEdit()"
              :disabled="sending || !draftText.trim()"
              class="h-[38px] px-4 rounded-full inline-flex items-center gap-1.5 text-xs font-medium tg-accent-btn disabled:opacity-40 shrink-0"
            >
              <Loader2 v-if="sending" class="w-3.5 h-3.5 animate-spin" />
              <Check v-else-if="editingMsg" class="w-3.5 h-3.5" />
              <Send v-else class="w-3.5 h-3.5" />
              <span class="hidden sm:inline">{{ editingMsg ? t('common.save') : t('chat.send') }}</span>
            </button>
          </div>
        </template>
      </section>

      <!-- Scheme A Third Pane: Contextual Automation Drawer -->
      <aside
        v-if="activeDialog && showAutomationDrawer"
        class="hidden lg:flex w-[288px] xl:w-[300px] shrink-0 border-l border-[var(--tg-border)] bg-[var(--tg-surface)] flex-col overflow-hidden"
      >
        <div class="h-12 px-3.5 border-b border-[var(--tg-border)] flex items-center justify-between gap-2 shrink-0">
          <div class="flex items-center gap-1.5 min-w-0">
            <Zap class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7] shrink-0" />
            <span class="text-xs font-semibold text-[var(--tg-text)] truncate">
              {{ locale === 'zh' ? '此会话的自动化' : 'Chat Automation' }}
            </span>
          </div>
          <button
            type="button"
            @click="showAutomationDrawer = false"
            class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
            :aria-label="locale === 'zh' ? '收起自动化面板' : 'Close panel'"
          >
            <X class="w-3.5 h-3.5" />
          </button>
        </div>

        <div class="flex-1 overflow-y-auto custom-scrollbar p-3 space-y-3">
          <!-- Bound Workflows List -->
          <div v-if="activeDialogWorkflows.length > 0" class="space-y-2.5">
            <div class="flex items-center justify-between text-[11px] font-medium text-[var(--tg-muted)] px-0.5">
              <span>{{ locale === 'zh' ? `已绑定 ${activeDialogWorkflows.length} 个任务` : `${activeDialogWorkflows.length} linked tasks` }}</span>
              <button
                type="button"
                @click="loadAllWorkflows"
                class="inline-flex items-center gap-1 text-[10px] hover:text-[#0088cc] dark:hover:text-[#5eb5f7]"
              >
                <RefreshCw class="w-3 h-3" />
                <span>{{ locale === 'zh' ? '刷新' : 'Refresh' }}</span>
              </button>
            </div>

            <div
              v-for="wf in activeDialogWorkflows"
              :key="wf.id"
              class="p-3 rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 space-y-2.5"
            >
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <Radio
                      v-if="wf.trigger_mode === 'monitor'"
                      class="w-3.5 h-3.5 text-emerald-500 shrink-0"
                    />
                    <Clock
                      v-else
                      class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7] shrink-0"
                    />
                    <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ wf.name }}</span>
                  </div>
                  <div class="mt-1 flex items-center gap-1.5 text-[11px] text-[var(--tg-muted)]">
                    <span>{{ formatDrawerSchedule(wf) }}</span>
                    <span>·</span>
                    <span>{{ (wf.steps || []).filter((s) => s.enabled !== false).length }} {{ locale === 'zh' ? '步' : 'steps' }}</span>
                  </div>
                </div>

                <button
                  type="button"
                  @click="handleDrawerToggleWorkflow(wf)"
                  :disabled="togglingDrawerWfId === wf.id"
                  class="px-2 py-0.5 rounded-full text-[10px] font-medium border transition-colors shrink-0 disabled:opacity-50"
                  :class="
                    wf.enabled !== false
                      ? 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400 border-emerald-500/30'
                      : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border-[var(--tg-border)]'
                  "
                >
                  {{ wf.enabled !== false ? (locale === 'zh' ? '运行中' : 'Active') : (locale === 'zh' ? '已暂停' : 'Paused') }}
                </button>
              </div>

              <!-- Last Run Pill -->
              <div
                v-if="wf.last_run"
                class="flex items-center justify-between text-[10px] px-2 py-1 rounded-lg bg-[var(--tg-surface)] border border-[var(--tg-border)]/70"
              >
                <span class="text-[var(--tg-muted)]">{{ locale === 'zh' ? '上次执行' : 'Last run' }}</span>
                <span
                  class="font-medium"
                  :class="
                    wf.last_run.state === 'running'
                      ? 'text-[#0088cc] dark:text-[#5eb5f7]'
                      : wf.last_run.success
                        ? 'text-emerald-600 dark:text-emerald-400'
                        : 'text-rose-500'
                  "
                >
                  {{ wf.last_run.success ? (locale === 'zh' ? '成功' : 'Success') : (locale === 'zh' ? '失败' : 'Failed') }}
                  ({{ wf.last_run.success_count }}/{{ wf.last_run.total_accounts }})
                </span>
              </div>

              <!-- Actions -->
              <div class="flex items-center gap-1.5">
                <button
                  v-if="wf.trigger_mode !== 'monitor'"
                  type="button"
                  @click="handleDrawerRunWorkflow(wf)"
                  :disabled="runningDrawerWfId === wf.id"
                  class="flex-1 inline-flex items-center justify-center gap-1 h-7 rounded-lg text-[11px] font-medium bg-[#0088cc] hover:bg-[#0077b5] text-white transition-colors disabled:opacity-50"
                >
                  <Loader2 v-if="runningDrawerWfId === wf.id" class="w-3 h-3 animate-spin" />
                  <Play v-else class="w-3 h-3" />
                  <span>{{ locale === 'zh' ? '立即执行' : 'Run now' }}</span>
                </button>
                <button
                  type="button"
                  @click="handleDrawerEditWorkflow(wf)"
                  class="flex-1 inline-flex items-center justify-center gap-1 h-7 rounded-lg text-[11px] font-medium border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
                >
                  <Pencil class="w-3 h-3" />
                  <span>{{ locale === 'zh' ? '编辑任务' : 'Edit' }}</span>
                </button>
              </div>
            </div>
          </div>

          <!-- Empty State Hint -->
          <div
            v-else
            class="p-3.5 rounded-xl border border-dashed border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 text-center space-y-1.5"
          >
            <div class="w-8 h-8 rounded-full mx-auto bg-[#0088cc]/10 text-[#0088cc] dark:text-[#5eb5f7] flex items-center justify-center">
              <Zap class="w-4 h-4" />
            </div>
            <div class="text-xs font-medium text-[var(--tg-text)]">
              {{ locale === 'zh' ? '此会话暂未绑定自动化' : 'No automation linked yet' }}
            </div>
            <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">
              {{ locale === 'zh' ? '可直接把当前对话一键变成每日定时签到、自动点按钮或关键词监控。' : 'Turn this chat into a daily check-in or keyword monitor in one click.' }}
            </p>
          </div>

          <!-- Quick Actions -->
          <div class="space-y-1.5 pt-1">
            <div class="text-[11px] font-medium text-[var(--tg-muted)] px-0.5">
              {{ locale === 'zh' ? '快捷创建' : 'Quick Actions' }}
            </div>
            <button
              type="button"
              @click="createTypedAutomationForCurrentDialog('scheduled')"
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:border-[#0088cc] hover:bg-[var(--tg-subtle)] text-left transition-colors"
            >
              <Clock class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7] shrink-0" />
              <div class="min-w-0">
                <div class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '创建定时签到任务' : 'Create Scheduled Task' }}</div>
                <div class="text-[10px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '每天自动发指令 / 点按钮' : 'Daily message or button click' }}</div>
              </div>
            </button>

            <button
              type="button"
              @click="createTypedAutomationForCurrentDialog('monitor')"
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:border-emerald-500 hover:bg-[var(--tg-subtle)] text-left transition-colors"
            >
              <Radio class="w-4 h-4 text-emerald-500 shrink-0" />
              <div class="min-w-0">
                <div class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '创建关键词监控' : 'Create Keyword Monitor' }}</div>
                <div class="text-[10px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '命中关键词自动转发并推送' : 'Auto-forward & push on match' }}</div>
              </div>
            </button>

            <button
              type="button"
              @click="toggleWorkflowRecorder"
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:border-rose-500 hover:bg-[var(--tg-subtle)] text-left transition-colors"
            >
              <Circle
                class="w-4 h-4 shrink-0"
                :class="isRecordingWorkflow ? 'text-rose-500 fill-rose-500 animate-pulse' : 'text-rose-500'"
              />
              <div class="min-w-0">
                <div class="text-xs font-medium text-[var(--tg-text)]">
                  {{ isRecordingWorkflow ? (locale === 'zh' ? '停止录制步骤' : 'Stop Recording') : (locale === 'zh' ? '录制操作为任务' : 'Record Chat Steps') }}
                </div>
                <div class="text-[10px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '正常发消息点按钮自动成流' : 'Record messages & button clicks' }}</div>
              </div>
            </button>

            <button
              type="button"
              @click="copyCurrentChatId"
              class="w-full flex items-center gap-2.5 px-3 py-2 rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:border-[#0088cc] hover:bg-[var(--tg-subtle)] text-left transition-colors"
            >
              <Hash class="w-4 h-4 text-[var(--tg-muted)] shrink-0" />
              <div class="min-w-0">
                <div class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '复制会话 ID' : 'Copy Chat ID' }}</div>
                <div class="text-[10px] font-mono text-[var(--tg-muted)] truncate">{{ activeDialog.chat_id }}</div>
              </div>
            </button>
          </div>
        </div>
      </aside>
    </div>

    <!-- Telegram-Style Message Context Menu -->
    <div
      v-if="msgMenu"
      @click.stop
      class="fixed z-[120] w-44 rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl py-1 text-xs overflow-hidden"
      :style="{ left: `${msgMenu.x}px`, top: `${msgMenu.y}px` }"
    >
      <button
        type="button"
        @click="startReplyMessage(msgMenu.msg)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <Reply class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ t('chat.reply') }}</span>
      </button>
      <button
        v-if="msgMenu.msg.is_outgoing && msgMenu.msg.text"
        type="button"
        @click="startEditMessage(msgMenu.msg)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <Pencil class="w-3.5 h-3.5 text-amber-500" />
        <span>{{ t('chat.edit') }}</span>
      </button>
      <button
        v-if="msgMenu.msg.text"
        type="button"
        @click="copyMessageText(msgMenu.msg)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <Copy class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ t('chat.copy') }}</span>
      </button>
      <button
        type="button"
        @click="openForwardModal(msgMenu.msg)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <Forward class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ locale === 'zh' ? '转发' : 'Forward' }}</span>
      </button>
      <button
        type="button"
        @click="createTaskFromMessage(msgMenu.msg)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[#0077b5] dark:text-[#7dd3fc] hover:bg-[#e5f3fb]/60 dark:hover:bg-[#2b5278]/50"
      >
        <Workflow class="w-3.5 h-3.5" />
        <span>{{ locale === 'zh' ? '以此消息建任务' : 'Create Task' }}</span>
      </button>
      <button
        type="button"
        @click="createMonitorFromMessage(msgMenu.msg)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-emerald-700 dark:text-emerald-400 hover:bg-emerald-500/10"
      >
        <Radio class="w-3.5 h-3.5" />
        <span>{{ locale === 'zh' ? '以此消息建监控' : 'Monitor Similar' }}</span>
      </button>
      <div class="my-1 border-t border-[var(--tg-border)]"></div>
      <button
        type="button"
        @click="handleDeleteMessage(msgMenu.msg)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10"
      >
        <Trash2 class="w-3.5 h-3.5" />
        <span>{{ t('chat.delete') }}</span>
      </button>
    </div>

    <!-- Telegram-Style Dialog Context Menu -->
    <div
      v-if="dialogMenu"
      @click.stop
      class="fixed z-[120] w-44 rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl py-1 text-xs overflow-hidden"
      :style="{ left: `${dialogMenu.x}px`, top: `${dialogMenu.y}px` }"
    >
      <button
        type="button"
        @click="handleMarkDialogRead(dialogMenu.dialog, true)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <MailOpen class="w-3.5 h-3.5 text-emerald-500" />
        <span>{{ t('chat.markRead') }}</span>
      </button>
      <button
        type="button"
        @click="handleMarkDialogRead(dialogMenu.dialog, false)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <Mail class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ t('chat.markUnread') }}</span>
      </button>
      <button
        type="button"
        @click="handleTogglePinDialog(dialogMenu.dialog)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <Pin class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ dialogMenu.dialog.is_pinned ? (locale === 'zh' ? '取消置顶' : 'Unpin') : (locale === 'zh' ? '置顶对话' : 'Pin') }}</span>
      </button>
      <button
        type="button"
        @click="handleToggleMuteDialog(dialogMenu.dialog)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <Bell v-if="mutedChatIds[dialogMenu.dialog.chat_id]" class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <BellOff v-else class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ mutedChatIds[dialogMenu.dialog.chat_id] ? (locale === 'zh' ? '取消静音' : 'Unmute') : (locale === 'zh' ? '静音通知' : 'Mute') }}</span>
      </button>
      <div class="my-1 border-t border-[var(--tg-border)]"></div>
      <button
        type="button"
        @click="handleToggleArchiveDialog(dialogMenu.dialog)"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
      >
        <ArchiveRestore v-if="dialogMenu.dialog.is_archived || activeTab === 'archived'" class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <Archive v-else class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ dialogMenu.dialog.is_archived || activeTab === 'archived' ? t('chat.unarchiveChat') : t('chat.archiveChat') }}</span>
      </button>
    </div>

    <!-- Forward Message Modal -->
    <Modal :isOpen="showForwardModal" @close="showForwardModal = false" :title="locale === 'zh' ? '转发消息至' : 'Forward Message To'">
      <div class="space-y-1 max-h-72 overflow-y-auto divide-y divide-[var(--tg-border)]">
        <div v-if="currentDialogs.length === 0" class="py-6 text-center text-xs text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '当前列表无可选会话' : 'No loaded dialogs' }}
        </div>
        <button
          v-for="d in currentDialogs"
          :key="`fwd_${d.chat_id}`"
          type="button"
          :disabled="forwardingLoading"
          @click="handleForwardTo(d.chat_id)"
          class="w-full px-3 py-2 rounded-xl text-left flex items-center justify-between gap-2 text-xs hover:bg-[var(--tg-subtle)] transition-colors disabled:opacity-50"
        >
          <span class="font-medium text-[var(--tg-text)] truncate">{{ d.title }}</span>
          <span class="text-[10px] font-mono text-[var(--tg-muted)] shrink-0">{{ d.username ? `@${d.username}` : d.chat_id }}</span>
        </button>
      </div>
    </Modal>

    <!-- Remote Search Results Modal -->
    <Modal
      :isOpen="showSearchModal"
      @close="showSearchModal = false"
      :title="`${locale === 'zh' ? '远程消息搜索' : 'Search Results'}: ${searchQuery}`"
    >
      <div v-if="searchingRemote" class="flex items-center justify-center py-10">
        <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
      </div>
      <div v-else-if="remoteSearchResults.length === 0" class="py-8 text-center text-xs text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '未搜索到匹配消息' : 'No matching messages found' }}
      </div>
      <div v-else class="space-y-1 max-h-80 overflow-y-auto divide-y divide-[var(--tg-border)]">
        <button
          v-for="item in remoteSearchResults"
          :key="`sr_${item.chat_id}_${item.id}`"
          type="button"
          @click="jumpToSearchResult(item)"
          class="w-full px-3 py-2 rounded-xl text-left hover:bg-[var(--tg-subtle)] transition-colors space-y-0.5"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-medium text-[var(--tg-text)] truncate">{{ item.chat_title || item.sender_name || item.chat_id }}</span>
            <span class="text-[10px] font-mono text-[var(--tg-muted)] shrink-0">{{ formatTime(item.date) }}</span>
          </div>
          <div class="text-xs text-[var(--tg-muted)] truncate">{{ item.text || `[${item.media_type}]` }}</div>
        </button>
      </div>
    </Modal>

    <!-- Append Recorded Steps to Existing Workflow Modal -->
    <Modal
      :isOpen="showAppendWfModal"
      @close="showAppendWfModal = false"
      :title="locale === 'zh' ? '追加录制步骤到已有任务' : 'Append Recorded Steps to Workflow'"
      maxWidthClass="max-w-md"
    >
      <div class="space-y-3">
        <p class="text-xs text-[var(--tg-muted)]">
          {{ locale === 'zh' ? `选择一个现有任务，将当前录制的 ${recordedSteps.length} 个步骤直接接到流程末尾：` : `Pick an existing workflow to append ${recordedSteps.length} steps:` }}
        </p>
        <div v-if="loadingExistingWfs" class="py-8 flex items-center justify-center">
          <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
        </div>
        <div v-else-if="existingWorkflows.length === 0" class="py-6 text-center text-xs text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '暂无已有任务，请直接点「生成新任务」' : 'No existing workflows found' }}
        </div>
        <div v-else class="max-h-72 overflow-y-auto space-y-1.5">
          <button
            v-for="wf in existingWorkflows"
            :key="wf.id"
            type="button"
            :disabled="Boolean(appendingWfId)"
            @click="submitAppendToExistingWorkflow(wf)"
            class="w-full text-left px-3 py-2.5 rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)]/60 hover:border-[#0088cc] transition-colors flex items-center justify-between gap-2 disabled:opacity-50"
          >
            <div class="min-w-0">
              <div class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ wf.name }}</div>
              <div class="text-[11px] text-[var(--tg-muted)] font-mono truncate">
                {{ wf.target_bot || (wf.target_bots && wf.target_bots[0]) || wf.trigger_mode }} · {{ wf.steps?.length || 0 }} 步
              </div>
            </div>
            <Loader2 v-if="appendingWfId === wf.id" class="w-4 h-4 animate-spin text-[#0088cc] shrink-0" />
            <Plus v-else class="w-4 h-4 text-[#0088cc] shrink-0" />
          </button>
        </div>
      </div>
    </Modal>
    <!-- Quick Phrase Snippets Manager Modal -->
    <Modal
      :isOpen="showSnippetsModal"
      @close="showSnippetsModal = false"
      :title="locale === 'zh' ? '网页聊天快捷指令库' : 'WebChat Quick Phrase Snippets'"
      maxWidthClass="max-w-md"
    >
      <div class="space-y-3.5">
        <p class="text-xs text-[var(--tg-muted)] leading-relaxed">
          {{ locale === 'zh' ? '把常用机器人指令或短语存到这里，在聊天输入框上方一键填入（按住 Shift 点击可直接发送）。' : 'Save frequently used bot commands or replies for one-click access above the composer.' }}
        </p>

        <div class="space-y-2 p-3 rounded-2xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
          <div class="grid grid-cols-[120px_1fr] gap-2">
            <input
              v-model="newSnippetLabel"
              type="text"
              :placeholder="locale === 'zh' ? '按钮简称' : 'Label'"
              class="h-8 px-2.5 rounded-xl text-xs bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
            <input
              v-model="newSnippetText"
              type="text"
              @keydown.enter.prevent="handleAddSnippet"
              :placeholder="locale === 'zh' ? '实际发送的指令或内容...' : 'Command or phrase text...'"
              class="h-8 px-2.5 rounded-xl text-xs font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>
          <div class="flex justify-end">
            <button
              type="button"
              @click="handleAddSnippet"
              :disabled="savingSnippet || !newSnippetLabel.trim() || !newSnippetText.trim()"
              class="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-45"
            >
              <Plus class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '添加指令' : 'Add Snippet' }}</span>
            </button>
          </div>
        </div>

        <div class="max-h-64 overflow-y-auto space-y-1.5 custom-scrollbar">
          <div
            v-for="snp in snippets"
            :key="snp.id"
            class="px-3 py-2 rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] flex items-center justify-between gap-2"
          >
            <div class="min-w-0">
              <div class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ snp.label }}</div>
              <div class="text-[11px] font-mono text-[var(--tg-muted)] truncate">{{ snp.text }}</div>
            </div>
            <button
              type="button"
              @click="handleDeleteSnippet(snp.id)"
              class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-rose-500 hover:bg-rose-500/10 transition-colors shrink-0"
              :title="locale === 'zh' ? '删除' : 'Delete'"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
          <div v-if="snippets.length === 0" class="py-6 text-center text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '暂无快捷指令' : 'No snippets yet' }}
          </div>
        </div>
      </div>
    </Modal>
  </div>
</template>

<style scoped>
.no-scrollbar::-webkit-scrollbar {
  display: none;
}
.no-scrollbar {
  -ms-overflow-style: none;
  scrollbar-width: none;
}

/* Telegram Rich Message Formatting Styles */
.tg-rich-text :deep(strong) {
  font-weight: 600;
}
.tg-rich-text :deep(em) {
  font-style: italic;
}
.tg-rich-text :deep(u) {
  text-decoration: underline;
}
.tg-rich-text :deep(s) {
  text-decoration: line-through;
  opacity: 0.75;
}
.tg-rich-text :deep(.tg-code) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11px;
  padding: 1px 4px;
  border-radius: 3px;
  background-color: rgba(127, 127, 127, 0.16);
}
.tg-rich-text :deep(.tg-pre) {
  margin: 6px 0;
  padding: 8px 10px;
  border-radius: 4px;
  background-color: rgba(0, 0, 0, 0.22);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11px;
  overflow-x: auto;
  white-space: pre;
}
.tg-bubble-in .tg-rich-text :deep(.tg-pre) {
  background-color: rgba(17, 24, 39, 0.06);
}
:global(.dark) .tg-bubble-in .tg-rich-text :deep(.tg-pre) {
  background-color: rgba(0, 0, 0, 0.4);
}
.tg-rich-text :deep(.tg-quote) {
  margin: 4px 0;
  padding: 2px 8px;
  border-left: 2px solid #10b981;
  background-color: rgba(16, 185, 129, 0.08);
  opacity: 0.92;
}
.tg-rich-text :deep(.tg-link) {
  color: #38bdf8;
  text-decoration: underline;
  text-underline-offset: 2px;
}
.tg-bubble-in .tg-rich-text :deep(.tg-link) {
  color: #0284c7;
}
:global(.dark) .tg-bubble-in .tg-rich-text :deep(.tg-link) {
  color: #38bdf8;
}
.tg-rich-text :deep(.tg-cmd) {
  color: #10b981;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  cursor: pointer;
  text-decoration: underline dotted;
}
.tg-rich-text :deep(.tg-mention) {
  color: #10b981;
  font-weight: 500;
}
.tg-rich-text :deep(.tg-spoiler) {
  background-color: currentColor;
  color: transparent;
  border-radius: 3px;
  padding: 0 3px;
  cursor: pointer;
  user-select: none;
  transition: all 0.15s ease;
}
.tg-rich-text :deep(.tg-spoiler.tg-spoiler-revealed) {
  background-color: rgba(127, 127, 127, 0.15);
  color: inherit;
  user-select: text;
}
</style>
