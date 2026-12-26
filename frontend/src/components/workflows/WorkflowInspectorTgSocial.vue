<script setup lang="ts">
import { ListChecks, Upload } from 'lucide-vue-next'
import CustomSelect from '../CustomSelect.vue'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const { locale } = useI18n()
const toast = useToast()

const props = defineProps<{
  selectedNode: Record<string, any>
  templateVarChips: Array<{ token: string; labelZh: string; labelEn: string }>
}>()

const emit = defineEmits<{
  (e: 'open-chat-picker', field: string, opts: { multi?: boolean; allowMe?: boolean; title: string }): void
  (e: 'append-var', field: 'text' | 'copy_prefix' | 'title' | 'body' | 'prompt' | 'value_template', token: string): void
}>()

const MAX_TXT_IMPORT_BYTES = 1024 * 1024
const MAX_TXT_IMPORT_TARGETS = 2000

const importTxtTargets = async (ev: Event) => {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  try {
    if (file.size > MAX_TXT_IMPORT_BYTES) {
      toast.error(locale.value === 'zh' ? '文件过大，请限制在 1MB 以内' : 'File too large (max 1MB)')
      return
    }
    const text = await file.text()
    const incoming = text
      .split(/[\r\n,，]+/)
      .map((s) => s.trim())
      .filter((s) => s && !s.startsWith('#'))
      .slice(0, MAX_TXT_IMPORT_TARGETS)
    if (incoming.length === 0) return
    const seed = props.selectedNode.type === 'start_bot'
      ? String(props.selectedNode.targets || props.selectedNode.bot_url || '')
      : String(props.selectedNode.targets || '')
    const existing = seed
      .split(/[\r\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    const merged = Array.from(new Set([...existing, ...incoming])).slice(0, MAX_TXT_IMPORT_TARGETS)
    props.selectedNode.targets = merged.join('\n')
    if (props.selectedNode.type === 'start_bot') {
      props.selectedNode.bot_url = merged[0] || ''
    }
  } finally {
    input.value = ''
  }
}

const cleanupTypeOptions = [
  { id: 'group', zh: '群组', en: 'Groups' },
  { id: 'channel', zh: '频道', en: 'Channels' },
  { id: 'bot', zh: 'Bot', en: 'Bots' },
  { id: 'deleted', zh: '已注销账号', en: 'Deleted' },
  { id: 'private', zh: '私聊', en: 'Private' },
]

const toggleCleanupType = (id: string) => {
  const cur: string[] = Array.isArray(props.selectedNode.chat_types)
    ? [...props.selectedNode.chat_types]
    : ['group', 'channel', 'deleted']
  const idx = cur.indexOf(id)
  if (idx >= 0) {
    if (cur.length > 1) cur.splice(idx, 1)
  } else {
    cur.push(id)
  }
  props.selectedNode.chat_types = cur
}
</script>

<template>
  <!-- forward_message -->
  <template v-if="selectedNode.type === 'forward_message'">
    <div class="space-y-1.5">
      <div class="flex items-center justify-between gap-2">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标会话' : 'Target Chat' }}</label>
        <button
          type="button"
          @click="emit('open-chat-picker', 'node_target_chat', { allowMe: true, title: locale === 'zh' ? '选择转发目标会话' : 'Pick Forward Target' })"
          class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
        >
          <ListChecks class="w-3 h-3" />
          <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
        </button>
      </div>
      <input
        v-model="selectedNode.target_chat"
        placeholder="me / @username / -1001234567890"
        class="w-full h-9 px-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      />
    </div>
    <div class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '转发方式' : 'Forward Mode' }}</label>
      <CustomSelect
        v-model="selectedNode.mode"
        size="sm"
        :options="[
          { value: 'forward', label: locale === 'zh' ? '原样转发（保留原来源）' : 'Forward (keep source)' },
          { value: 'copy', label: locale === 'zh' ? '无来源复制发送（支持自定义前缀）' : 'Copy without forward header' },
        ]"
      />
    </div>
    <div v-if="selectedNode.mode === 'copy'" class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '自定义前缀（选填）' : 'Prefix (Optional)' }}</label>
      <input
        v-model="selectedNode.copy_prefix"
        :placeholder="locale === 'zh' ? '【{chat_title}】{sender}:' : '[{chat_title}] {sender}:'"
        class="w-full h-9 px-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      />
      <div class="flex flex-wrap gap-1">
        <button
          v-for="chip in templateVarChips"
          :key="chip.token"
          type="button"
          @click="emit('append-var', 'copy_prefix', chip.token)"
          class="px-1.5 py-0.5 rounded text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
        >
          {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
        </button>
      </div>
    </div>
  </template>

  <!-- reply_message -->
  <template v-else-if="selectedNode.type === 'reply_message'">
    <div class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '回复内容' : 'Reply Text' }}</label>
      <textarea
        v-model="selectedNode.text"
        rows="3"
        :placeholder="locale === 'zh' ? '如：参与抽奖 或 {group1}' : 'e.g. Join or {group1}'"
        class="w-full p-2.5 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      ></textarea>
      <div class="flex flex-wrap gap-1">
        <button
          v-for="chip in templateVarChips"
          :key="chip.token"
          type="button"
          @click="emit('append-var', 'text', chip.token)"
          class="px-1.5 py-0.5 rounded text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
        >
          {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
        </button>
      </div>
    </div>
    <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
      <input type="checkbox" v-model="selectedNode.quote_trigger" class="accent-emerald-500" />
      <span>{{ locale === 'zh' ? '引用原消息回复' : 'Quote triggered message' }}</span>
    </label>
  </template>

  <!-- react_message -->
  <template v-else-if="selectedNode.type === 'react_message'">
    <div class="space-y-2.5 text-xs">
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标频道/群组（留空使用当前目标）' : 'Target chat (optional)' }}</label>
        <input v-model="selectedNode.target" placeholder="@channel" class="w-full h-8.5 px-2.5 font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
      </div>
      <div class="grid grid-cols-2 gap-2">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '表情列表（逗号分隔随机选）' : 'Emojis (comma-separated)' }}</label>
          <input v-model="selectedNode.emojis" placeholder="👍,🔥,🎉" class="w-full h-8.5 px-2.5 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '最近消息条数 (1-5)' : 'Message count (1-5)' }}</label>
          <input v-model.number="selectedNode.count" type="number" min="1" max="5" class="w-full h-8.5 px-2.5 font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
        </div>
      </div>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.mark_read" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '互动前标记聊天已读' : 'Mark chat as read first' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.react_trigger_message" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '监控触发时优先点赞原消息' : 'React to trigger message directly' }}</span>
      </label>
    </div>
  </template>

  <!-- vote_poll -->
  <template v-else-if="selectedNode.type === 'vote_poll'">
    <div class="space-y-2.5 text-xs">
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标群组/频道（留空使用当前目标）' : 'Target chat (blank = current)' }}</label>
        <input
          v-model="selectedNode.target"
          placeholder="@channel"
          class="w-full h-8.5 px-2.5 font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '匹配选项关键词（逗号分隔，留空按策略选）' : 'Option keywords (optional)' }}</label>
        <input
          v-model="selectedNode.option_text"
          :placeholder="locale === 'zh' ? '如：支持, 赞成, Yes' : 'e.g. Yes, Support'"
          class="w-full h-8.5 px-2.5 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <div class="grid grid-cols-2 gap-2">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '兜底选择策略' : 'Fallback Strategy' }}</label>
          <CustomSelect
            v-model="selectedNode.strategy"
            size="xs"
            :options="[
              { value: 'match_or_first', label: locale === 'zh' ? '匹配失败选序号' : 'Match or Index' },
              { value: 'match_only', label: locale === 'zh' ? '仅精确匹配' : 'Match Only' },
              { value: 'first', label: locale === 'zh' ? '固定第 N 项' : 'Fixed Index' },
              { value: 'most_voted', label: locale === 'zh' ? '跟随最多票' : 'Most Voted' },
              { value: 'random', label: locale === 'zh' ? '随机选一项' : 'Random' },
            ]"
          />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '默认选项序号 (1-10)' : 'Option # (1-10)' }}</label>
          <input
            v-model.number="selectedNode.option_index"
            type="number"
            min="1"
            max="10"
            class="w-full h-8 px-2 font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.vote_trigger_message" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '监控触发时直接对原投票消息投票' : 'Vote directly on trigger poll' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.optional" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '未找到投票或已结束时自动跳过' : 'Skip if no open poll found' }}</span>
      </label>
    </div>
  </template>

  <!-- comment_post -->
  <template v-else-if="selectedNode.type === 'comment_post'">
    <div class="space-y-2.5 text-xs">
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标频道（留空使用当前目标）' : 'Target channel (blank = current)' }}</label>
        <input
          v-model="selectedNode.target"
          placeholder="@channel"
          class="w-full h-8.5 px-2.5 font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.use_ai" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '使用 AI 生成拟人化评论（需已配 AI Key）' : 'Generate natural comment with AI' }}</span>
      </label>
      <div v-if="selectedNode.use_ai" class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? 'AI 评论指令（选填）' : 'AI Prompt (optional)' }}</label>
        <textarea
          v-model="selectedNode.ai_prompt"
          rows="2"
          :placeholder="locale === 'zh' ? '根据帖子写一句简短自然的中文评论（≤30字）' : 'Write a short friendly comment based on the post'"
          class="w-full p-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>
      <div v-else class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '评论口令（支持 | 分隔多条随机选）' : 'Comment text (| separated random)' }}</label>
        <textarea
          v-model="selectedNode.text"
          rows="2"
          :placeholder="locale === 'zh' ? '支持一下！| 不错的分享 | 感谢整理' : 'Nice! | Thanks for sharing'"
          class="w-full p-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.comment_trigger_message" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '监控触发时直接对新帖抢评' : 'Comment on trigger channel post' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.optional" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '无关联讨论组或评论关闭时自动跳过' : 'Skip if comments disabled' }}</span>
      </label>
    </div>
  </template>

  <!-- start_bot (batch start/join bots with ?start= referral support) -->
  <template v-else-if="selectedNode.type === 'start_bot'">
    <div class="space-y-2.5 text-xs">
      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '机器人列表（每行一个，支持 ?start= 邀请链接）' : 'Bot list (one per line, supports ?start= links)' }}
          </label>
          <div class="flex items-center gap-1 shrink-0">
            <label class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] bg-[var(--tg-surface)] transition-colors cursor-pointer">
              <Upload class="w-3 h-3" />
              <span>.txt</span>
              <input type="file" accept=".txt,.csv,text/plain" class="hidden" @change="importTxtTargets" />
            </label>
            <button
              type="button"
              @click="emit('open-chat-picker', 'node_targets', { multi: true, title: locale === 'zh' ? '选择要启动的机器人' : 'Pick Bots' })"
              class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] bg-[var(--tg-surface)] transition-colors shrink-0"
            >
              <ListChecks class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
            </button>
          </div>
        </div>
        <textarea
          :value="selectedNode.targets || selectedNode.bot_url || ''"
          @input="selectedNode.targets = ($event.target as HTMLTextAreaElement).value; selectedNode.bot_url = selectedNode.targets.split(/[\r\n,，]+/).map((s: string) => s.trim()).filter(Boolean)[0] || ''"
          rows="4"
          :placeholder="locale === 'zh' ? '@demo_bot\nhttps://t.me/xxx_bot?start=ref123' : '@demo_bot\nhttps://t.me/xxx_bot?start=ref123'"
          class="w-full p-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>
      <div class="grid grid-cols-2 gap-2">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '启动间隔（秒）' : 'Interval (s)' }}</label>
          <input
            v-model="selectedNode.join_interval"
            placeholder="1-3"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '等待回复（秒）' : 'Wait reply (s)' }}</label>
          <input
            v-model.number="selectedNode.wait_reply_seconds"
            type="number"
            min="0"
            max="60"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '单次上限（0=全部）' : 'Max per run (0=all)' }}</label>
        <input
          v-model.number="selectedNode.max_per_run"
          type="number"
          min="0"
          max="200"
          placeholder="0"
          class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.shuffle_targets" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '每账号随机打乱顺序（防关联）' : 'Shuffle target order per account' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.auto_mute" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '启动后自动静音' : 'Auto-mute after start' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.auto_archive" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '启动后自动归档' : 'Auto-archive after start' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.ignore_errors" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '单个失败时跳过并继续' : 'Skip errors and continue' }}</span>
      </label>
    </div>
  </template>

  <!-- leave_chat (batch leave groups / unsubscribe channels) -->
  <template v-else-if="selectedNode.type === 'leave_chat'">
    <div class="space-y-2.5 text-xs">
      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '群组 / 频道列表（每行一个，留空=当前目标）' : 'Groups / channels (one per line, blank=current)' }}
          </label>
          <div class="flex items-center gap-1 shrink-0">
            <label class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] bg-[var(--tg-surface)] transition-colors cursor-pointer">
              <Upload class="w-3 h-3" />
              <span>.txt</span>
              <input type="file" accept=".txt,.csv,text/plain" class="hidden" @change="importTxtTargets" />
            </label>
            <button
              type="button"
              @click="emit('open-chat-picker', 'node_targets', { multi: true, title: locale === 'zh' ? '选择要退出的群组或频道' : 'Pick Chats to Leave' })"
              class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] bg-[var(--tg-surface)] transition-colors shrink-0"
            >
              <ListChecks class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
            </button>
          </div>
        </div>
        <textarea
          v-model="selectedNode.targets"
          rows="4"
          :placeholder="locale === 'zh' ? '@old_group\nhttps://t.me/old_channel\n-1001234567890' : '@old_group\nhttps://t.me/old_channel\n-1001234567890'"
          class="w-full p-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>
      <div class="grid grid-cols-2 gap-2">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '操作间隔（秒）' : 'Interval (s)' }}</label>
          <input
            v-model="selectedNode.interval"
            placeholder="1-3"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '单次上限 (0=全部)' : 'Max/run (0=all)' }}</label>
          <input
            v-model.number="selectedNode.max_per_run"
            type="number"
            min="0"
            max="200"
            placeholder="0"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.shuffle_targets" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '每账号随机打乱顺序（防关联）' : 'Shuffle target order per account' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.delete_history" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '退群同时删除本地对话历史' : 'Also delete chat history on leave' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.ignore_errors" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '单个失败时跳过并继续（已退出自动跳过）' : 'Skip errors (auto-skip already left)' }}</span>
      </label>
    </div>
  </template>

  <!-- manage_chat (batch delete / block / unblock / mute-archive / unarchive) -->
  <template v-else-if="selectedNode.type === 'manage_chat'">
    <div class="space-y-2.5 text-xs">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '批量操作类型' : 'Action Type' }}</label>
        <CustomSelect
          v-model="selectedNode.action"
          size="sm"
          :options="[
            { value: 'delete_and_block', label: locale === 'zh' ? '删除对话并拉黑 / 停用 Bot（群自动退）' : 'Delete & Block (groups auto-leave)' },
            { value: 'block_only', label: locale === 'zh' ? '仅拉黑 / 停用 Bot' : 'Block Only' },
            { value: 'unblock', label: locale === 'zh' ? '解除拉黑' : 'Unblock' },
            { value: 'delete_history', label: locale === 'zh' ? '仅删除对话历史' : 'Delete History Only' },
            { value: 'mute_archive', label: locale === 'zh' ? '静音并归档会话' : 'Mute & Archive' },
            { value: 'unarchive', label: locale === 'zh' ? '取消归档' : 'Unarchive' },
          ]"
        />
      </div>
      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '目标会话列表（每行一个，留空=当前目标）' : 'Target chats (one per line, blank=current)' }}
          </label>
          <div class="flex items-center gap-1 shrink-0">
            <label class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] bg-[var(--tg-surface)] transition-colors cursor-pointer">
              <Upload class="w-3 h-3" />
              <span>.txt</span>
              <input type="file" accept=".txt,.csv,text/plain" class="hidden" @change="importTxtTargets" />
            </label>
            <button
              type="button"
              @click="emit('open-chat-picker', 'node_targets', { multi: true, title: locale === 'zh' ? '选择要处理的会话' : 'Pick Target Chats' })"
              class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] bg-[var(--tg-surface)] transition-colors shrink-0"
            >
              <ListChecks class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
            </button>
          </div>
        </div>
        <textarea
          v-model="selectedNode.targets"
          rows="4"
          :placeholder="locale === 'zh' ? '@spam_bot\n@old_channel\n-1001234567890' : '@spam_bot\n@old_channel\n-1001234567890'"
          class="w-full p-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>
      <div class="grid grid-cols-2 gap-2">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '操作间隔（秒）' : 'Interval (s)' }}</label>
          <input
            v-model="selectedNode.interval"
            placeholder="1-3"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '单次上限 (0=全部)' : 'Max/run (0=all)' }}</label>
          <input
            v-model.number="selectedNode.max_per_run"
            type="number"
            min="0"
            max="200"
            placeholder="0"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.shuffle_targets" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '每账号随机打乱顺序（防关联）' : 'Shuffle target order per account' }}</span>
      </label>
      <label
        v-if="!selectedNode.action || selectedNode.action === 'delete_and_block' || selectedNode.action === 'delete_history'"
        class="flex items-center gap-2 cursor-pointer"
      >
        <input type="checkbox" v-model="selectedNode.revoke" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '同时对对方撤回删除（私聊适用）' : 'Revoke for both sides (private chats)' }}</span>
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" v-model="selectedNode.ignore_errors" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '单个失败时跳过并继续' : 'Skip errors and continue' }}</span>
      </label>
    </div>
  </template>

  <!-- cleanup_dialogs (rule-based dialog scan & cleanup) -->
  <template v-else-if="selectedNode.type === 'cleanup_dialogs'">
    <div class="space-y-2.5 text-xs">
      <label class="flex items-start gap-2 cursor-pointer p-2.5 rounded border border-amber-500/35 bg-amber-500/[0.06] text-[var(--tg-text)]">
        <input type="checkbox" v-model="selectedNode.dry_run" class="mt-0.5 accent-emerald-500" />
        <span>
          <span class="font-medium block">{{ locale === 'zh' ? '仅预览匹配名单，不执行真实删除/退群' : 'Preview only (dry-run, no real delete)' }}</span>
          <span class="text-[10px] text-[var(--tg-muted)] block mt-0.5">{{ locale === 'zh' ? '建议首次先运行预览核对名单，确认无误再关闭' : 'Run preview first before turning off' }}</span>
        </span>
      </label>

      <div class="space-y-1.5">
        <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标会话类型（可多选）' : 'Chat Types' }}</label>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="ct in cleanupTypeOptions"
            :key="ct.id"
            type="button"
            @click="toggleCleanupType(ct.id)"
            class="px-2 py-1 rounded text-[11px] border transition-colors cursor-pointer"
            :class="(selectedNode.chat_types || ['group', 'channel', 'deleted']).includes(ct.id) ? 'tg-chip-active font-medium' : 'tg-chip'"
          >
            {{ locale === 'zh' ? ct.zh : ct.en }}
          </button>
        </div>
      </div>

      <div class="space-y-1">
        <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '命中后执行动作' : 'Cleanup Action' }}</label>
        <CustomSelect
          v-model="selectedNode.action"
          size="xs"
          :options="[
            { value: 'leave', label: locale === 'zh' ? '退群 / 取关（私聊删记录）' : 'Leave / Delete dialog' },
            { value: 'delete_and_block', label: locale === 'zh' ? '删除并拉黑 / 停用 Bot' : 'Delete & Block' },
            { value: 'mute_archive', label: locale === 'zh' ? '仅静音并归档' : 'Mute & Archive only' },
          ]"
        />
      </div>

      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '包含关键词（选填，逗号分隔）' : 'Include keywords (optional)' }}</label>
        <input
          v-model="selectedNode.include_keywords"
          :placeholder="locale === 'zh' ? '留空匹配所选类型全部' : 'Blank = all selected types'"
          class="w-full h-8 px-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>

      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '白名单排除关键词（保护主力群）' : 'Whitelist exclude keywords' }}</label>
        <input
          v-model="selectedNode.exclude_keywords"
          :placeholder="locale === 'zh' ? '如：主力, 官方, VIP' : 'e.g. main, official, vip'"
          class="w-full h-8 px-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>

      <div class="grid grid-cols-3 gap-2">
        <div class="space-y-1">
          <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '静默天数' : 'Inactive d' }}</label>
          <input v-model.number="selectedNode.inactive_days" type="number" min="0" max="3650" class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
        </div>
        <div class="space-y-1">
          <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '单次上限' : 'Max count' }}</label>
          <input v-model.number="selectedNode.max_count" type="number" min="1" max="200" class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
        </div>
        <div class="space-y-1">
          <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '扫描上限' : 'Scan limit' }}</label>
          <input v-model.number="selectedNode.scan_limit" type="number" min="20" max="500" class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-x-4 gap-y-1.5">
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" v-model="selectedNode.exclude_pinned" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '跳过置顶会话' : 'Skip pinned' }}</span>
        </label>
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" v-model="selectedNode.only_archived" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '仅扫描已归档' : 'Archived only' }}</span>
        </label>
      </div>
    </div>
  </template>
</template>
