<script setup lang="ts">
import { ref, watch, nextTick, computed } from 'vue'
import {
  X,
  Send,
  RefreshCw,
  ExternalLink,
  Plus,
  Loader2,
  Bot,
  MessageSquare,
  CheckCircle2,
  MousePointerClick,
  WifiOff,
  AlertCircle,
} from 'lucide-vue-next'
import {
  resolveWebChatTarget,
  getWebChatMessages,
  sendWebChatMessage,
  clickWebChatButton,
  disconnectWebChat,
  type WebChatDialog,
  type WebChatInlineButton,
  type WebChatMessage,
  type WorkflowStep,
} from '../../lib/api'
import { useToast } from '../../composables/useToast'

const props = defineProps<{
  isOpen: boolean
  accounts: string[]
  defaultAccount?: string
  target?: string
  workflowName?: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'append-step', step: WorkflowStep): void
  (e: 'open-full-chat', payload: { target: string; account?: string }): void
}>()

const toast = useToast()

const selectedAccount = ref('')
const targetInput = ref('')
const resolvedDialog = ref<WebChatDialog | null>(null)
const messages = ref<WebChatMessage[]>([])
const loading = ref(false)
const sending = ref(false)
const clickingKey = ref('')
const errorMsg = ref('')
const draftText = ref('')
const addedCount = ref(0)
const listContainerRef = ref<HTMLElement | null>(null)

const getToken = () => localStorage.getItem('tg-signer-token') || ''

const canConnect = computed(() => Boolean(selectedAccount.value.trim() && targetInput.value.trim()))

const scrollToBottom = async () => {
  await nextTick()
  const el = listContainerRef.value
  if (el) {
    el.scrollTop = el.scrollHeight
  }
}

const formatTime = (iso?: string | null) => {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return ''
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  } catch {
    return ''
  }
}

const connectAndLoad = async () => {
  const token = getToken()
  if (!token) return
  if (!selectedAccount.value.trim()) {
    errorMsg.value = '请先选择一个已登录账号'
    return
  }
  if (!targetInput.value.trim()) {
    errorMsg.value = '请填写目标机器人用户名、链接或群组 ID'
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const dialog = await resolveWebChatTarget(token, selectedAccount.value.trim(), targetInput.value.trim())
    resolvedDialog.value = dialog
    const res = await getWebChatMessages(token, selectedAccount.value.trim(), dialog.chat_id, {
      limit: 15,
    })
    messages.value = res.messages || []
    await scrollToBottom()
  } catch (e: any) {
    errorMsg.value = e?.message || '连接目标会话失败，请检查账号状态或目标用户名'
  } finally {
    loading.value = false
  }
}

const refreshMessages = async () => {
  const token = getToken()
  if (!token || !resolvedDialog.value || !selectedAccount.value) {
    await connectAndLoad()
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await getWebChatMessages(token, selectedAccount.value, resolvedDialog.value.chat_id, {
      limit: 15,
    })
    messages.value = res.messages || []
    await scrollToBottom()
  } catch (e: any) {
    errorMsg.value = e?.message || '刷新消息失败'
  } finally {
    loading.value = false
  }
}

const handleSendMessage = async (customText?: string) => {
  const text = (customText ?? draftText.value).trim()
  if (!text || sending.value) return
  const token = getToken()
  if (!token) return
  if (!resolvedDialog.value) {
    await connectAndLoad()
    if (!resolvedDialog.value) return
  }
  sending.value = true
  errorMsg.value = ''
  try {
    const sent = await sendWebChatMessage(token, {
      account_name: selectedAccount.value,
      chat_id: resolvedDialog.value.chat_id,
      text,
    })
    if (customText === undefined) {
      draftText.value = ''
    }
    messages.value = [...messages.value, sent]
    await scrollToBottom()
    window.setTimeout(() => {
      if (props.isOpen && resolvedDialog.value) {
        refreshMessages()
      }
    }, 1500)
  } catch (e: any) {
    toast.error(e?.message || '发送失败')
  } finally {
    sending.value = false
  }
}

const handleLiveClickButton = async (msg: WebChatMessage, btn: WebChatInlineButton) => {
  if (!resolvedDialog.value || !btn.callback_data) {
    if (btn.url) {
      window.open(btn.url, '_blank', 'noopener,noreferrer')
    }
    return
  }
  const token = getToken()
  if (!token) return
  const key = `${msg.id}:${btn.callback_data}`
  clickingKey.value = key
  try {
    const res = await clickWebChatButton(token, {
      account_name: selectedAccount.value,
      chat_id: resolvedDialog.value.chat_id,
      message_id: msg.id,
      callback_data: btn.callback_data,
    })
    if (res.message) {
      toast.info(res.message)
    } else {
      toast.success(`已点击「${btn.text}」`)
    }
    window.setTimeout(() => {
      if (props.isOpen && resolvedDialog.value) {
        refreshMessages()
      }
    }, 1200)
  } catch (e: any) {
    toast.error(e?.message || '点击按钮失败')
  } finally {
    clickingKey.value = ''
  }
}

const makeStepId = (prefix: string) =>
  `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`

const captureSendStep = (text: string) => {
  const clean = text.trim()
  if (!clean) return
  emit('append-step', {
    id: makeStepId('send'),
    type: 'send_message',
    enabled: true,
    text: clean,
    target: '',
    wait_reply_seconds: 2,
    reply_to_trigger: false,
    delay_after: '1-2',
    retry_count: 0,
    on_error: 'stop',
  })
  addedCount.value += 1
  toast.success(`已添加发送步骤「${clean.slice(0, 18)}」`)
}

const captureButtonStep = (btn: WebChatInlineButton) => {
  const label = (btn.text || '').trim()
  if (!label) return
  emit('append-step', {
    id: makeStepId('click'),
    type: 'click_button',
    enabled: true,
    button_text: label,
    target: '',
    wait_timeout: 15,
    optional: false,
    delay_after: '1-2',
    retry_count: 1,
    on_error: 'stop',
  })
  addedCount.value += 1
  toast.success(`已添加点击按钮步骤「${label}」`)
}

const captureCheckStep = (msg: WebChatMessage) => {
  const text = (msg.text || '').trim()
  if (!text) return
  const lines = text
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
  const firstLine = (lines[0] || text).slice(0, 20)
  const commonSuccess = ['签到成功', '成功', '已签到', '领取成功', '打卡成功', '获得', '积分', '余额']
  const matchedKw = commonSuccess.find((kw) => text.includes(kw))
  const successKeywords = matchedKw ? `${matchedKw}, 成功, 已签到` : `${firstLine}, 成功`

  let extractRegex = ''
  if (/(?:积分|金币|余额|流量|天数|经验|点数|GB|MB|USDT|元)/.test(text)) {
    extractRegex = '(\\d+(?:\\.\\d+)?)\\s*(?:积分|金币|余额|分|GB|MB|天|元|USDT)'
  }

  emit('append-step', {
    id: makeStepId('check'),
    type: 'check_result',
    enabled: true,
    target: '',
    success_keywords: successKeywords,
    failure_keywords: '失败, 错误, 上限, 冷却',
    extract_regex: extractRegex,
    wait_timeout: 8,
    delay_after: '',
    retry_count: 0,
    on_error: 'stop',
  })
  addedCount.value += 1
  toast.success('已添加结果验证步骤')
}

const handleDisconnect = async () => {
  const token = getToken()
  if (!token) return
  try {
    await disconnectWebChat(token, selectedAccount.value || undefined)
    resolvedDialog.value = null
    toast.success('已释放聊天连接')
  } catch (e: any) {
    toast.error(e?.message || '释放连接失败')
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open) {
      addedCount.value = 0
      errorMsg.value = ''
      messages.value = []
      resolvedDialog.value = null
      const preferred =
        props.defaultAccount && props.accounts.includes(props.defaultAccount)
          ? props.defaultAccount
          : props.accounts[0] || ''
      selectedAccount.value = preferred
      targetInput.value = (props.target || '').trim()
      if (selectedAccount.value && targetInput.value) {
        connectAndLoad()
      }
    }
  }
)

watch(
  () => props.target,
  (val) => {
    if (props.isOpen && val && val.trim() !== targetInput.value.trim()) {
      targetInput.value = val.trim()
      if (selectedAccount.value) {
        connectAndLoad()
      }
    }
  }
)
</script>

<template>
  <Teleport to="body">
    <Transition
      enter-active-class="transition duration-200 ease-out"
      enter-from-class="opacity-0"
      enter-to-class="opacity-100"
      leave-active-class="transition duration-150 ease-in"
      leave-from-class="opacity-100"
      leave-to-class="opacity-0"
    >
      <div
        v-if="isOpen"
        class="fixed inset-0 z-[115] bg-slate-950/40 backdrop-blur-[2px] flex justify-end"
        @click.self="emit('close')"
      >
        <div
          class="w-full max-w-[440px] h-full bg-[var(--tg-surface)] border-l border-[var(--tg-border)] shadow-2xl flex flex-col overflow-hidden"
        >
          <!-- Drawer Header -->
          <div class="px-4 py-3 border-b border-[var(--tg-border)] flex items-center justify-between gap-2 shrink-0">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-9 h-9 rounded-full bg-[#0088cc]/12 text-[#0088cc] dark:text-[#5eb5f7] flex items-center justify-center shrink-0">
                <Bot class="w-4.5 h-4.5" />
              </div>
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <h3 class="text-sm font-semibold text-[var(--tg-text)] truncate">
                    {{ resolvedDialog?.title || targetInput || '实时对话调试' }}
                  </h3>
                  <span
                    v-if="addedCount > 0"
                    class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 shrink-0"
                  >
                    已添 {{ addedCount }} 步
                  </span>
                </div>
                <p class="text-[11px] text-[var(--tg-muted)] truncate">
                  {{ workflowName ? `联调任务：${workflowName}` : '实时互动并一键抓取为自动化节点' }}
                </p>
              </div>
            </div>

            <div class="flex items-center gap-1 shrink-0">
              <button
                v-if="resolvedDialog"
                type="button"
                @click="handleDisconnect"
                class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-amber-600 hover:bg-[var(--tg-subtle)] transition-colors"
                title="断开聊天连接释放内存"
              >
                <WifiOff class="w-4 h-4" />
              </button>
              <button
                type="button"
                @click="emit('open-full-chat', { target: targetInput.trim(), account: selectedAccount })"
                class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] hover:bg-[var(--tg-subtle)] transition-colors"
                title="在完整网页聊天中打开"
              >
                <ExternalLink class="w-4 h-4" />
              </button>
              <button
                type="button"
                @click="emit('close')"
                class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
                title="关闭"
              >
                <X class="w-4 h-4" />
              </button>
            </div>
          </div>

          <!-- Target & Account Bar -->
          <div class="px-4 py-2.5 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/60 flex flex-col gap-2 shrink-0">
            <div class="grid grid-cols-[128px_1fr_auto] gap-2 items-center">
              <select
                v-model="selectedAccount"
                class="px-2.5 py-1.5 text-xs rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              >
                <option v-if="accounts.length === 0" value="">无已登录账号</option>
                <option v-for="acc in accounts" :key="acc" :value="acc">{{ acc }}</option>
              </select>
              <input
                v-model="targetInput"
                type="text"
                placeholder="@bot 或 t.me/..."
                class="px-3 py-1.5 text-xs rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] placeholder:text-[var(--tg-muted)] outline-none focus:border-[#0088cc]"
                @keyup.enter="connectAndLoad"
              />
              <button
                type="button"
                @click="connectAndLoad"
                :disabled="loading || !canConnect"
                class="px-3 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50 inline-flex items-center gap-1"
              >
                <RefreshCw class="w-3.5 h-3.5" :class="loading ? 'animate-spin' : ''" />
                <span>{{ resolvedDialog ? '刷新' : '连接' }}</span>
              </button>
            </div>
            <p class="text-[11px] text-[var(--tg-muted)] leading-snug">
              直接发消息或点按钮试跑，点每条消息旁的「+」即可同步追加到当前流程。
            </p>
          </div>

          <!-- Error Banner -->
          <div
            v-if="errorMsg"
            class="mx-4 mt-3 px-3 py-2 rounded-xl bg-rose-500/10 border border-rose-500/20 text-xs text-rose-600 dark:text-rose-300 flex items-start gap-2 shrink-0"
          >
            <AlertCircle class="w-4 h-4 shrink-0 mt-0.5" />
            <span class="leading-relaxed">{{ errorMsg }}</span>
          </div>

          <!-- Messages Feed -->
          <div
            ref="listContainerRef"
            class="flex-1 overflow-y-auto px-4 py-3 space-y-3 bg-[var(--tg-bg)]"
          >
            <div v-if="loading && messages.length === 0" class="py-16 flex flex-col items-center justify-center text-[var(--tg-muted)] gap-2">
              <Loader2 class="w-6 h-6 animate-spin text-[#0088cc]" />
              <span class="text-xs">正在读取最近对话...</span>
            </div>

            <div
              v-else-if="!loading && messages.length === 0"
              class="py-14 px-4 flex flex-col items-center justify-center text-center"
            >
              <div class="w-11 h-11 rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center text-[var(--tg-muted)] mb-3">
                <MessageSquare class="w-5 h-5" />
              </div>
              <p class="text-xs font-medium text-[var(--tg-text)]">
                {{ resolvedDialog ? '暂无最近消息' : '输入目标机器人并点击「连接」' }}
              </p>
              <p class="text-[11px] text-[var(--tg-muted)] mt-1 max-w-[260px]">
                你可以发送 /start 或 /checkin 唤醒机器人，然后把按钮和回复直接存为自动化节点。
              </p>
            </div>

            <div
              v-for="msg in messages"
              :key="msg.id"
              class="flex flex-col gap-1"
              :class="msg.is_outgoing ? 'items-end' : 'items-start'"
            >
              <div
                class="max-w-[88%] rounded-2xl px-3.5 py-2.5 text-[13px] leading-relaxed border shadow-2xs"
                :class="
                  msg.is_outgoing
                    ? 'bg-[#e3f2fd] dark:bg-[#2b5278] border-[#c5e2fa] dark:border-[#37648f] text-slate-900 dark:text-slate-100 rounded-br-md'
                    : 'bg-[var(--tg-surface)] border-[var(--tg-border)] text-[var(--tg-text)] rounded-bl-md'
                "
              >
                <div v-if="!msg.is_outgoing && msg.sender_name" class="text-[11px] font-semibold text-[#0088cc] dark:text-[#5eb5f7] mb-0.5">
                  {{ msg.sender_name }}
                </div>
                <div class="whitespace-pre-wrap break-words">
                  {{ msg.text || (msg.media_type ? `[${msg.media_type}]` : '[空消息]') }}
                </div>
                <div class="mt-1 flex items-center justify-end gap-1.5 text-[10px] opacity-65">
                  <span>{{ formatTime(msg.date) }}</span>
                </div>

                <!-- Inline Buttons with Live Click + Capture Step -->
                <div v-if="msg.inline_buttons && msg.inline_buttons.length > 0" class="mt-2.5 space-y-1.5 pt-2 border-t border-black/5 dark:border-white/10">
                  <div
                    v-for="(row, rIdx) in msg.inline_buttons"
                    :key="rIdx"
                    class="flex flex-wrap gap-1.5"
                  >
                    <div
                      v-for="(btn, bIdx) in row"
                      :key="bIdx"
                      class="inline-flex items-stretch rounded-lg overflow-hidden border border-[#0088cc]/25 bg-[#0088cc]/8 dark:bg-[#5eb5f7]/12"
                    >
                      <button
                        type="button"
                        @click="handleLiveClickButton(msg, btn)"
                        :disabled="clickingKey === `${msg.id}:${btn.callback_data}`"
                        class="px-2.5 py-1 text-[11px] font-medium text-[#0077b3] dark:text-[#8fd0ff] hover:bg-[#0088cc]/12 transition-colors flex items-center gap-1"
                        :title="btn.callback_data ? '点击实时触发该按钮' : btn.url || btn.text"
                      >
                        <Loader2
                          v-if="clickingKey === `${msg.id}:${btn.callback_data}`"
                          class="w-3 h-3 animate-spin"
                        />
                        <span>{{ btn.text }}</span>
                      </button>
                      <button
                        type="button"
                        @click.stop="captureButtonStep(btn)"
                        class="px-1.5 py-1 border-l border-[#0088cc]/20 text-[#0077b3] dark:text-[#8fd0ff] hover:bg-[#0088cc] hover:text-white transition-colors flex items-center"
                        :title="`将「${btn.text}」加入流程作为点击按钮节点`"
                      >
                        <Plus class="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              <!-- Quick Capture Action Strip -->
              <div class="flex items-center gap-1.5 px-1">
                <button
                  v-if="msg.is_outgoing && msg.text"
                  type="button"
                  @click="captureSendStep(msg.text)"
                  class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium text-[#0088cc] dark:text-[#5eb5f7] bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc]/50 transition-colors"
                >
                  <Plus class="w-3 h-3" />
                  <span>加为发送节点</span>
                </button>
                <button
                  v-if="!msg.is_outgoing && msg.text"
                  type="button"
                  @click="captureCheckStep(msg)"
                  class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium text-emerald-700 dark:text-emerald-300 bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-emerald-500/50 transition-colors"
                >
                  <CheckCircle2 class="w-3 h-3" />
                  <span>设为验证结果</span>
                </button>
                <span
                  v-if="!msg.is_outgoing && msg.inline_buttons && msg.inline_buttons.length > 0"
                  class="inline-flex items-center gap-1 text-[10px] text-[var(--tg-muted)]"
                >
                  <MousePointerClick class="w-3 h-3" />
                  <span>点按钮右侧「+」录制点击</span>
                </span>
              </div>
            </div>
          </div>

          <!-- Quick Commands + Composer -->
          <div class="px-4 py-3 border-t border-[var(--tg-border)] bg-[var(--tg-surface)] space-y-2 shrink-0">
            <div class="flex items-center gap-1.5 flex-wrap">
              <span class="text-[11px] text-[var(--tg-muted)]">快捷试发：</span>
              <button
                v-for="cmd in ['/start', '/checkin', '签到']"
                :key="cmd"
                type="button"
                :disabled="sending || !canConnect"
                @click="handleSendMessage(cmd)"
                class="px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] border border-[var(--tg-border)] transition-colors disabled:opacity-50"
              >
                {{ cmd }}
              </button>
            </div>

            <div class="flex items-center gap-2">
              <input
                v-model="draftText"
                type="text"
                placeholder="输入指令测试发送，如 /checkin..."
                class="flex-1 px-3.5 py-2 text-xs rounded-full bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] placeholder:text-[var(--tg-muted)] outline-none focus:border-[#0088cc]"
                @keyup.enter="handleSendMessage()"
              />
              <button
                type="button"
                @click="handleSendMessage()"
                :disabled="sending || !draftText.trim() || !canConnect"
                class="w-9 h-9 rounded-full tg-accent-btn flex items-center justify-center shrink-0 disabled:opacity-45"
                title="发送测试消息"
              >
                <Loader2 v-if="sending" class="w-4 h-4 animate-spin" />
                <Send v-else class="w-4 h-4" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>
