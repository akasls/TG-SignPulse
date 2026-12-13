<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { Search, Bot, Users, Radio, User, Bookmark, Loader2, RefreshCw, Check } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import { listWebChatDialogs, getAccountChats, type WebChatDialog } from '../../lib/api'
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
const dialogs = ref<WebChatDialog[]>([])
const loading = ref(false)
const errorMsg = ref('')
const query = ref('')
const typeFilter = ref<'all' | 'bot' | 'group' | 'channel' | 'private'>('all')
const pickedValues = ref<string[]>([])

const formatTargetValue = (d: WebChatDialog): string => {
  if (d.username) return `@${d.username.replace(/^@/, '')}`
  return String(d.chat_id)
}

const filteredDialogs = computed(() => {
  const q = query.value.trim().toLowerCase()
  return dialogs.value.filter((d) => {
    if (typeFilter.value === 'bot' && d.type !== 'bot') return false
    if (typeFilter.value === 'group' && d.type !== 'group' && d.type !== 'supergroup') return false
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

const loadChats = async () => {
  const acc = selectedAccount.value
  if (!acc) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  loading.value = true
  errorMsg.value = ''
  try {
    const list = await listWebChatDialogs(token, acc, { limit: 60, archived: false })
    dialogs.value = Array.isArray(list) ? list : []
  } catch {
    // Fallback to cached sign-task chats endpoint
    try {
      const fallback = await getAccountChats(token, acc, false)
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
      dialogs.value = []
      errorMsg.value = err?.message || (locale.value === 'zh' ? '拉取会话失败，请检查账号状态或代理' : 'Failed to load chats')
    }
  } finally {
    loading.value = false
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
      selectedAccount.value = fallbackAcc
      if (fallbackAcc) {
        loadChats()
      }
    }
  }
)

watch(selectedAccount, (next, prev) => {
  if (props.isOpen && next && next !== prev) {
    loadChats()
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
  if (type === 'group' || type === 'supergroup') return Users
  return User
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
        <select
          v-model="selectedAccount"
          :disabled="accounts.length === 0 || loading"
          class="py-1.5 px-2.5 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc] max-w-[140px]"
        >
          <option v-if="accounts.length === 0" value="">{{ locale === 'zh' ? '暂无账号' : 'No accounts' }}</option>
          <option v-for="acc in accounts" :key="acc" :value="acc">{{ acc }}</option>
        </select>

        <div class="relative flex-1 min-w-[140px]">
          <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            v-model="query"
            :placeholder="locale === 'zh' ? '搜索名称、@用户名或 ID...' : 'Search name, @username, ID...'"
            class="w-full h-8 pl-8 pr-3 rounded-full text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
          />
        </div>

        <button
          type="button"
          @click="loadChats"
          :disabled="loading || !selectedAccount"
          class="h-8 px-2.5 rounded-xl text-[var(--tg-muted)] hover:text-[var(--tg-text)] border border-[var(--tg-border)] bg-[var(--tg-subtle)] disabled:opacity-40 transition-colors"
          :title="locale === 'zh' ? '刷新会话' : 'Refresh'"
        >
          <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': loading }" />
        </button>
      </div>

      <!-- Type Filter Pills -->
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
          class="px-2.5 py-1 rounded-full text-[11px] font-medium border transition-colors"
          :class="
            typeFilter === tab.id
              ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/40'
              : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:text-[var(--tg-text)]'
          "
        >
          {{ tab.label }}
        </button>
      </div>

      <!-- Saved Messages Shortcut -->
      <button
        v-if="allowMe"
        type="button"
        @click="handlePickValue('me')"
        class="w-full px-3 py-2 rounded-xl text-left flex items-center justify-between gap-2 border border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 hover:border-[#0088cc] transition-colors"
      >
        <div class="flex items-center gap-2 text-xs text-[var(--tg-text)]">
          <Bookmark class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
          <span class="font-medium">{{ locale === 'zh' ? '收藏夹 (Saved Messages)' : 'Saved Messages' }}</span>
        </div>
        <span class="text-[11px] font-mono text-[var(--tg-muted)]">me</span>
      </button>

      <!-- Dialogs List -->
      <div class="rounded-2xl border border-[var(--tg-border)] overflow-hidden max-h-72 overflow-y-auto divide-y divide-[var(--tg-border)]/60">
        <div v-if="loading" class="flex items-center justify-center py-10 text-xs text-[var(--tg-muted)] gap-2">
          <Loader2 class="w-4 h-4 animate-spin text-[#0088cc]" />
          <span>{{ locale === 'zh' ? '正在按需读取会话列表...' : 'Loading dialogs...' }}</span>
        </div>
        <div v-else-if="errorMsg" class="p-4 text-xs text-rose-600 dark:text-rose-400 text-center">
          {{ errorMsg }}
        </div>
        <div v-else-if="filteredDialogs.length === 0" class="py-10 text-center text-xs text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '未找到匹配的会话，也可直接手动输入 @用户名 或 Chat ID' : 'No matching chats' }}
        </div>
        <button
          v-for="d in filteredDialogs"
          :key="d.chat_id"
          type="button"
          @click="handlePickValue(formatTargetValue(d))"
          class="w-full px-3 py-2 text-left flex items-center justify-between gap-2 hover:bg-[var(--tg-subtle)] transition-colors"
          :class="pickedValues.includes(formatTargetValue(d)) ? 'bg-[#e5f3fb]/60 dark:bg-[#2b5278]/40' : ''"
        >
          <div class="flex items-center gap-2 min-w-0">
            <component :is="iconForType(d.type)" class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
            <div class="min-w-0">
              <div class="text-xs font-medium text-[var(--tg-text)] truncate">{{ d.title }}</div>
              <div class="text-[10px] font-mono text-[var(--tg-muted)] truncate">
                {{ d.username ? `@${d.username}` : `ID: ${d.chat_id}` }}
              </div>
            </div>
          </div>
          <Check v-if="multi && pickedValues.includes(formatTargetValue(d))" class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7] shrink-0" />
        </button>
      </div>
    </div>

    <template v-if="multi" #footer>
      <button type="button" @click="emit('close')" class="px-3.5 py-1.5 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">
        {{ locale === 'zh' ? '取消' : 'Cancel' }}
      </button>
      <button
        type="button"
        @click="confirmMulti"
        :disabled="pickedValues.length === 0"
        class="px-4 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-40"
      >
        {{ locale === 'zh' ? `添加已选 (${pickedValues.length})` : `Add (${pickedValues.length})` }}
      </button>
    </template>
  </Modal>
</template>
