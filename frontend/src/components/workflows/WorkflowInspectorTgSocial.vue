<script setup lang="ts">
import { ListChecks } from 'lucide-vue-next'
import CustomSelect from '../CustomSelect.vue'
import { useI18n } from '../../composables/useI18n'

const { locale } = useI18n()

defineProps<{
  selectedNode: Record<string, any>
  templateVarChips: Array<{ token: string; labelZh: string; labelEn: string }>
}>()

const emit = defineEmits<{
  (e: 'open-chat-picker', field: string, opts: { multi?: boolean; allowMe?: boolean; title: string }): void
  (e: 'append-var', field: 'text' | 'copy_prefix' | 'title' | 'body' | 'prompt' | 'value_template', token: string): void
}>()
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
</template>
