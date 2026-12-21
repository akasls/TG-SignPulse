<script setup lang="ts">
import { getAuthToken } from '../../lib/jwt'
import { ref, computed, watch, onUnmounted } from 'vue'
import { Search, Bot, Users, Radio, User, Folder, Archive, Loader2, RefreshCw, Check } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import CustomSelect from '../CustomSelect.vue'
import {
  listWebChatDialogs,
  listWebChatFolders,
  fetchWebChatAvatar,
  resolveWebChatTarget,
  getAccountChats,
  type WebChatDialog,
  type WebChatFolder,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'

const { locale } = useI18n()

const props = defineProps<{
  isOpen: boolean
  accounts: string[]
  defaultAccount?: string
  multi?: boolean
  allowMe?: boolean
  title?: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'select', values: string[]): void
}>()

const selectedAccount = ref('')
const folders = ref<WebChatFolder[]>([])
const selectedScope = ref<'all' | 'archived' | number>('all')
const dialogs = ref<WebChatDialog[]>([])
const loading = ref(false)
const resolvingTarget = ref(false)
const resolveError = ref('')
const errorMsg = ref('')
const query = ref('')
const typeFilter = ref<'all' | 'bot' | 'group' | 'channel' | 'private'>('all')
const pickedValues = ref<string[]>([])
const avatarUrls = ref<Record<string, string>>({})

const formatTargetValue = (d: WebChatDialog): string => {
  if (d.username) return `@${d.username.replace(/^@/, '')}`
  return String(d.chat_id)
}

const avatarKey = (account: string, fileId: string) => `${account}:${fileId}`

const getDialogAvatar = (d: WebChatDialog): string => {
  if (!d.photo_file_id || !selectedAccount.value) return ''
  return avatarUrls.value[avatarKey(selectedAccount.value, d.photo_file_id)] || ''
}

const getInitial = (title: string): string => {
  const clean = (title || '').trim()
  if (!clean) return '?'
  return Array.from(clean)[0].toUpperCase()
}

const filteredDialogs = computed(() => {
  const q = query.value.trim().toLowerCase()
  return dialogs.value.filter((d) => {
    if (typeFilter.value === 'bot' && d.type !== 'bot') return false
    if (typeFilter.value === 'group' && d.type !== 'group' && d.type !== 'supergroup' && d.type !== 'forum') return false
    if (typeFilter.value === 'channel' && d.type !== 'channel') return false
    if (typeFilter.value === 'private' && d.type !== 'private') return false
    if (!q) return true
    return (
      (d.title || '').toLowerCase().includes(q) ||
      (d.username || '').toLowerCase().includes(q) ||
      String(d.chat_id).includes(q)
    )
  })
})

let loadSeq = 0
let avatarSeq = 0
let activeAbort: AbortController | null = null
let avatarAbort: AbortController | null = null

const abortActiveLoad = () => {
  if (activeAbort) {
    activeAbort.abort()
    activeAbort = null
  }
}

const abortAvatarLoad = () => {
  if (avatarAbort) {
    avatarAbort.abort()
    avatarAbort = null
  }
}

const revokeAllAvatars = () => {
  for (const url of Object.values(avatarUrls.value)) {
    if (url.startsWith('blob:')) {
      URL.revokeObjectURL(url)
    }
  }
  avatarUrls.value = {}
}

const hydrateAvatars = async (acc: string, list: WebChatDialog[]) => {
  const token = getAuthToken()
  if (!token || !acc) return
  abortAvatarLoad()
  const seq = ++avatarSeq
  const controller = new AbortController()
  avatarAbort = controller

  const targets = list.filter(
    (d) => d.photo_file_id && !avatarUrls.value[avatarKey(acc, d.photo_file_id)]
  )
  if (!targets.length) return

  let cursor = 0
  const concurrency = 3
  const worker = async () => {
    while (cursor < targets.length) {
      if (seq !== avatarSeq || controller.signal.aborted) return
      const item = targets[cursor++]
      const fid = item.photo_file_id || ''
      if (!fid) continue
      const key = avatarKey(acc, fid)
      if (avatarUrls.value[key]) continue
      const blobUrl = await fetchWebChatAvatar(token, acc, fid, controller.signal)
      if (!blobUrl) continue
      if (seq !== avatarSeq || controller.signal.aborted) {
        if (blobUrl.startsWith('blob:')) URL.revokeObjectURL(blobUrl)
        return
      }
      avatarUrls.value = { ...avatarUrls.value, [key]: blobUrl }
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, targets.length) }, () => worker()))
}

const loadChats = async (options?: { reloadFolders?: boolean }) => {
  const acc = selectedAccount.value
  if (!acc) return
  const token = getAuthToken()
  if (!token) return
  abortActiveLoad()
  abortAvatarLoad()
  const seq = ++loadSeq
  const controller = new AbortController()
  activeAbort = controller
  loading.value = true
  errorMsg.value = ''

  const needFolders = Boolean(options?.reloadFolders)
  if (needFolders) {
    folders.value = []
    selectedScope.value = 'all'
  }
  resolveError.value = ''

  try {
    const dialogOpts: { limit: number; archived: boolean; folder_id?: number; signal: AbortSignal } = {
      limit: 60,
      archived: !needFolders && selectedScope.value === 'archived',
      signal: controller.signal,
    }
    if (!needFolders && typeof selectedScope.value === 'number') {
      dialogOpts.folder_id = selectedScope.value
    }

    const list = await listWebChatDialogs(token, acc, dialogOpts)
    if (seq !== loadSeq) return
    dialogs.value = Array.isArray(list) ? list : []
    loading.value = false

    if (needFolders) {
      // Load Telegram native folders first using the warm session before streaming avatars
      try {
        const folderList = await listWebChatFolders(token, acc, controller.signal)
        if (seq === loadSeq && !controller.signal.aborted) {
          folders.value = Array.isArray(folderList) ? folderList : []
        }
      } catch {
        // Ignore optional folder errors
      }
    }

    if (seq === loadSeq && !controller.signal.aborted) {
      hydrateAvatars(acc, dialogs.value)
    }
  } catch (primaryErr: any) {
    if (seq !== loadSeq || controller.signal.aborted) return
    const primaryMsg = String(primaryErr?.message || '')
    // Do not waste another 20-30s on fallback if session is clearly invalid/unauthorized or timed out
    if (
      primaryErr?.status === 400 &&
      (primaryMsg.includes('登录已失效') ||
        primaryMsg.includes('未授权') ||
        primaryMsg.includes('Session') ||
        primaryMsg.includes('超时'))
    ) {
      dialogs.value = []
      errorMsg.value = primaryMsg
      return
    }
    // Fallback to cached sign-task chats endpoint
    try {
      const fallback = await getAccountChats(token, acc, false, controller.signal)
      if (seq !== loadSeq) return
      dialogs.value = (fallback || []).map((c) => ({
        chat_id: c.id,
        title: c.title || c.first_name || c.username || String(c.id),
        username: c.username || '',
        type: c.type || 'group',
        unread_count: 0,
        is_pinned: false,
        last_message: '',
      }))
    } catch (err: any) {
      if (seq !== loadSeq || controller.signal.aborted) return
      dialogs.value = []
      errorMsg.value =
        err?.message ||
        primaryMsg ||
        (locale.value === 'zh' ? '拉取会话失败，请检查账号状态或代理' : 'Failed to load chats')
    }
  } finally {
    if (seq === loadSeq) {
      loading.value = false
      if (activeAbort === controller) {
        activeAbort = null
      }
    }
  }
}

const selectScope = (scope: 'all' | 'archived' | number) => {
  if (selectedScope.value === scope) return
  selectedScope.value = scope
  loadChats({ reloadFolders: false })
}

const handleResolveQueryTarget = async () => {
  const raw = query.value.trim()
  const acc = selectedAccount.value
  const token = getAuthToken()
  if (!raw || !acc || !token || resolvingTarget.value) return
  resolvingTarget.value = true
  resolveError.value = ''
  try {
    const resolved = await resolveWebChatTarget(token, acc, raw)
    if (resolved && resolved.chat_id) {
      if (!dialogs.value.some((d) => d.chat_id === resolved.chat_id)) {
        dialogs.value = [resolved, ...dialogs.value]
      }
      if (resolved.photo_file_id) {
        hydrateAvatars(acc, [resolved])
      }
      handlePickValue(formatTargetValue(resolved))
    }
  } catch (e: any) {
    resolveError.value =
      e?.message ||
      (locale.value === 'zh' ? '未能解析该目标，请检查 @用户名 或 ID 是否正确' : 'Failed to resolve target')
  } finally {
    resolvingTarget.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open) {
      query.value = ''
      typeFilter.value = 'all'
      pickedValues.value = []
      const fallbackAcc =
        (props.defaultAccount && props.accounts.includes(props.defaultAccount)
          ? props.defaultAccount
          : props.accounts[0]) || ''
      const changed = selectedAccount.value !== fallbackAcc
      selectedAccount.value = fallbackAcc
      if (fallbackAcc && !changed) {
        loadChats({ reloadFolders: true })
      }
    } else {
      abortActiveLoad()
      abortAvatarLoad()
      loading.value = false
    }
  }
)

onUnmounted(() => {
  abortActiveLoad()
  abortAvatarLoad()
  revokeAllAvatars()
})

watch(selectedAccount, (next, prev) => {
  if (props.isOpen && next && next !== prev) {
    loadChats({ reloadFolders: true })
  }
})

const handlePickValue = (val: string) => {
  if (!props.multi) {
    emit('select', [val])
    emit('close')
    return
  }
  const idx = pickedValues.value.indexOf(val)
  if (idx >= 0) {
    pickedValues.value.splice(idx, 1)
  } else {
    pickedValues.value.push(val)
  }
}

const confirmMulti = () => {
  if (pickedValues.value.length > 0) {
    emit('select', [...pickedValues.value])
  }
  emit('close')
}

const iconForType = (type: string) => {
  if (type === 'bot') return Bot
  if (type === 'channel') return Radio
  if (type === 'group' || type === 'supergroup' || type === 'forum') return Users
  return User
}

const avatarBgForType = (type: string) => {
  if (type === 'bot') return 'bg-emerald-500/12 text-emerald-400 border-emerald-500/25'
  if (type === 'channel') return 'bg-sky-500/12 text-sky-400 border-sky-500/25'
  if (type === 'group' || type === 'supergroup' || type === 'forum') return 'bg-amber-500/12 text-amber-400 border-amber-500/25'
  return 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="title || (locale === 'zh' ? '从账号会话选择目标' : 'Pick Chat / Bot')"
    maxWidthClass="max-w-lg"
  >
    <div class="space-y-3">
      <!-- Account + Search Row -->
      <div class="flex flex-wrap items-center gap-2">
        <CustomSelect
          v-model="selectedAccount"
          size="xs"
          className="w-[140px]"
          triggerClass="font-mono"
          :disabled="accounts.length === 0 || loading"
          :placeholder="locale === 'zh' ? '暂无账号' : 'No accounts'"
          :options="accounts.map((acc) => ({ value: acc, label: acc }))"
        />

        <div class="relative flex-1 min-w-[140px]">
          <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            v-model="query"
            :placeholder="locale === 'zh' ? '搜索名称、@用户名或 ID...' : 'Search name, @username, ID...'"
            class="tg-input w-full h-8 pl-8 pr-3 rounded-md text-xs"
          />
        </div>

        <button
          type="button"
          @click="loadChats({ reloadFolders: true })"
          :disabled="loading || !selectedAccount"
          class="tg-btn-secondary h-8 px-2.5 rounded-md disabled:opacity-40 inline-flex items-center justify-center"
          :title="locale === 'zh' ? '刷新会话与分组' : 'Refresh'"
        >
          <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': loading }" />
        </button>
      </div>

      <!-- Telegram Native Folders + Archived Scope Strip -->
      <div class="flex items-center gap-1 border-b border-[var(--tg-border)] overflow-x-auto no-scrollbar -mx-0.5 px-0.5">
        <button
          type="button"
          @click="selectScope('all')"
          class="relative h-8 px-2.5 text-xs whitespace-nowrap shrink-0 inline-flex items-center gap-1.5 transition-colors cursor-pointer"
          :class="
            selectedScope === 'all'
              ? 'text-[var(--tg-text)] font-medium'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
          "
        >
          <span>{{ locale === 'zh' ? '全部会话' : 'All Chats' }}</span>
          <span
            v-if="selectedScope === 'all'"
            class="absolute bottom-0 inset-x-1.5 h-[2px] rounded-t-full bg-[var(--tg-accent)]"
          ></span>
        </button>
        <button
          v-for="folder in folders"
          :key="folder.id"
          type="button"
          @click="selectScope(folder.id)"
          class="relative h-8 px-2.5 text-xs whitespace-nowrap shrink-0 inline-flex items-center gap-1 transition-colors cursor-pointer"
          :class="
            selectedScope === folder.id
              ? 'text-[var(--tg-text)] font-medium'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
          "
        >
          <span v-if="folder.emoticon" class="text-xs leading-none">{{ folder.emoticon }}</span>
          <Folder v-else class="w-3 h-3 shrink-0 opacity-75" />
          <span>{{ folder.title }}</span>
          <span
            v-if="selectedScope === folder.id"
            class="absolute bottom-0 inset-x-1.5 h-[2px] rounded-t-full bg-[var(--tg-accent)]"
          ></span>
        </button>
        <button
          type="button"
          @click="selectScope('archived')"
          class="relative h-8 px-2.5 text-xs whitespace-nowrap shrink-0 inline-flex items-center gap-1 transition-colors cursor-pointer"
          :class="
            selectedScope === 'archived'
              ? 'text-[var(--tg-text)] font-medium'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
          "
        >
          <Archive class="w-3 h-3 shrink-0 opacity-75" />
          <span>{{ locale === 'zh' ? '已归档' : 'Archived' }}</span>
          <span
            v-if="selectedScope === 'archived'"
            class="absolute bottom-0 inset-x-1.5 h-[2px] rounded-t-full bg-[var(--tg-accent)]"
          ></span>
        </button>
      </div>

      <!-- Type Filter Chips -->
      <div class="flex flex-wrap items-center gap-1.5">
        <button
          v-for="tab in [
            { id: 'all', label: locale === 'zh' ? '全部' : 'All' },
            { id: 'bot', label: 'Bot' },
            { id: 'group', label: locale === 'zh' ? '群组' : 'Groups' },
            { id: 'channel', label: locale === 'zh' ? '频道' : 'Channels' },
            { id: 'private', label: locale === 'zh' ? '私聊' : 'Users' },
          ]"
          :key="tab.id"
          type="button"
          @click="typeFilter = tab.id as any"
          class="px-2.5 py-1 rounded-md text-[11px] font-medium cursor-pointer"
          :class="typeFilter === tab.id ? 'tg-chip-active' : 'tg-chip'"
        >
          {{ tab.label }}
        </button>
      </div>

      <!-- Dialogs List -->
      <div class="rounded-md border border-[var(--tg-border)] overflow-hidden max-h-80 overflow-y-auto divide-y divide-[var(--tg-divider)] bg-[var(--tg-surface)]">
        <div v-if="loading" class="flex items-center justify-center py-10 text-xs text-[var(--tg-muted)] gap-2">
          <Loader2 class="w-4 h-4 animate-spin text-[var(--tg-accent)]" />
          <span>{{ locale === 'zh' ? '正在按需读取会话列表...' : 'Loading dialogs...' }}</span>
        </div>
        <div v-else-if="errorMsg" class="p-4 text-xs text-rose-400 text-center">
          {{ errorMsg }}
        </div>
        <div v-else-if="filteredDialogs.length === 0" class="px-4 py-8 text-center space-y-2.5">
          <div class="text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '未在当前列表找到匹配会话' : 'No matching chats in current list' }}
          </div>
          <div v-if="query.trim() && selectedAccount" class="flex flex-col items-center gap-1.5">
            <button
              type="button"
              :disabled="resolvingTarget"
              @click="handleResolveQueryTarget"
              class="tg-btn-soft h-7.5 px-3 rounded-md text-xs inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
            >
              <Loader2 v-if="resolvingTarget" class="w-3 h-3 animate-spin" />
              <span>{{ resolvingTarget ? (locale === 'zh' ? '正在解析...' : 'Resolving...') : (locale === 'zh' ? `直接解析「${query.trim()}」` : `Resolve "${query.trim()}"`) }}</span>
            </button>
            <div v-if="resolveError" class="text-[11px] text-rose-400">{{ resolveError }}</div>
          </div>
        </div>
        <button
          v-for="d in filteredDialogs"
          :key="d.chat_id"
          type="button"
          @click="handlePickValue(formatTargetValue(d))"
          class="w-full px-3 py-2 text-left flex items-center justify-between gap-2.5 hover:bg-[var(--tg-hover)] transition-colors cursor-pointer"
          :class="pickedValues.includes(formatTargetValue(d)) ? 'bg-[var(--tg-accent-soft)]' : ''"
        >
          <div class="flex items-center gap-2.5 min-w-0">
            <!-- Chat Avatar (real thumbnail with crisp fallback initial & type badge) -->
            <div class="relative w-8 h-8 shrink-0">
              <div
                class="w-8 h-8 rounded-full border overflow-hidden flex items-center justify-center text-xs font-semibold select-none"
                :class="getDialogAvatar(d) ? 'border-[var(--tg-border)] bg-[var(--tg-subtle)]' : avatarBgForType(d.type)"
              >
                <img
                  v-if="getDialogAvatar(d)"
                  :src="getDialogAvatar(d)"
                  :alt="d.title"
                  class="w-full h-full object-cover"
                />
                <span v-else>{{ getInitial(d.title) }}</span>
              </div>
              <span
                class="absolute -bottom-0.5 -right-0.5 w-3.5 h-3.5 rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] flex items-center justify-center text-[var(--tg-muted)]"
                :title="d.type"
              >
                <component :is="iconForType(d.type)" class="w-2.5 h-2.5" />
              </span>
            </div>

            <div class="min-w-0">
              <div class="text-xs font-medium text-[var(--tg-text)] truncate">{{ d.title }}</div>
              <div class="text-[10px] font-mono text-[var(--tg-muted)] truncate">
                {{ d.username ? `@${d.username}` : `ID: ${d.chat_id}` }}
              </div>
            </div>
          </div>
          <Check v-if="multi && pickedValues.includes(formatTargetValue(d))" class="w-3.5 h-3.5 text-[var(--tg-accent)] shrink-0" />
        </button>
      </div>
    </div>

    <template v-if="multi" #footer>
      <button type="button" @click="emit('close')" class="tg-btn-secondary px-3.5 py-1.5 rounded-md text-xs">
        {{ locale === 'zh' ? '取消' : 'Cancel' }}
      </button>
      <button
        type="button"
        @click="confirmMulti"
        :disabled="pickedValues.length === 0"
        class="px-4 py-1.5 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-40"
      >
        {{ locale === 'zh' ? `添加已选 (${pickedValues.length})` : `Add (${pickedValues.length})` }}
      </button>
    </template>
  </Modal>
</template>
