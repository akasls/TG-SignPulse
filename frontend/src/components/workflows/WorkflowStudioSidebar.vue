<script setup lang="ts">
import { ref, computed } from 'vue'
import { Search, X } from 'lucide-vue-next'
import type { WorkflowStepType } from '../../lib/api'
import type { NodeMeta } from './workflowNodeCatalog'
import { useI18n } from '../../composables/useI18n'

const { t, locale } = useI18n()

const props = defineProps<{
  nodePalette: NodeMeta[]
}>()

const emit = defineEmits<{
  (e: 'append-node', type: WorkflowStepType): void
}>()

const searchQuery = ref('')
const searchInputRef = ref<HTMLInputElement | null>(null)

defineExpose({
  focusSearch: () => {
    searchInputRef.value?.focus()
    searchInputRef.value?.select()
  },
})

const matchesNodeQuery = (item: NodeMeta): boolean => {
  const q = searchQuery.value.trim().toLowerCase()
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
}

const findNode = (type: string): NodeMeta | undefined =>
  props.nodePalette.find((n) => n.type === type)

const telegramNodes = computed<NodeMeta[]>(() =>
  [
    'smart_checkin',
    'send_message',
    'click_button',
    'check_result',
    'join_chat',
    'start_bot',
    'leave_chat',
    'manage_chat',
    'cleanup_dialogs',
    'verify_group',
    'open_webapp',
    'switch_target',
    'forward_message',
    'reply_message',
    'react_message',
    'vote_poll',
    'comment_post',
  ]
    .map((tp) => findNode(tp))
    .filter((n): n is NodeMeta => Boolean(n && matchesNodeQuery(n)))
)

const flowAndIntegrationNodes = computed<NodeMeta[]>(() =>
  ['condition', 'loop', 'set_var', 'run_workflow', 'http_request', 'ai_reply', 'push_notify']
    .map((tp) => findNode(tp))
    .filter((n): n is NodeMeta => Boolean(n && matchesNodeQuery(n)))
)

const onDragStartNode = (e: DragEvent, type: WorkflowStepType) => {
  if (!e.dataTransfer) return
  e.dataTransfer.setData('application/x-tg-canvas-item', JSON.stringify({ kind: 'node', type }))
  e.dataTransfer.effectAllowed = 'copy'
}
</script>

<template>
  <aside
    class="hidden lg:flex flex-col h-full w-[228px] shrink-0 border-r border-[var(--tg-border)] bg-[var(--tg-surface)] overflow-hidden select-none z-20"
  >
    <!-- Flat Search Input -->
    <div class="p-2.5 border-b border-[var(--tg-border)] shrink-0">
      <div class="relative">
        <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2 top-1/2 -translate-y-1/2 pointer-events-none" />
        <input
          ref="searchInputRef"
          v-model="searchQuery"
          :placeholder="locale === 'zh' ? '搜索节点...' : 'Search nodes...'"
          class="tg-input w-full h-7.5 pl-7 pr-6 rounded text-xs"
        />
        <button
          v-if="searchQuery"
          type="button"
          @click="searchQuery = ''"
          class="absolute right-1.5 top-1/2 -translate-y-1/2 w-4 h-4 rounded-sm inline-flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer"
        >
          <X class="w-3 h-3" />
        </button>
        <kbd v-else class="tg-kbd absolute right-1.5 top-1/2 -translate-y-1/2 pointer-events-none">/</kbd>
      </div>
    </div>

    <!-- Flat 2-Group Fully Expanded Node Palette -->
    <div class="flex-1 min-h-0 overflow-y-auto overscroll-contain p-2 space-y-3 text-xs">
      <section v-if="telegramNodes.length > 0" class="space-y-0.5">
        <div class="px-1.5 pb-1 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-[var(--tg-muted)]">
          <span>Telegram</span>
          <span class="font-mono font-normal opacity-65">{{ telegramNodes.length }}</span>
        </div>
        <button
          v-for="item in telegramNodes"
          :key="item.type"
          type="button"
          draggable="true"
          @dragstart="onDragStartNode($event, item.type)"
          @click="emit('append-node', item.type)"
          class="w-full h-7.5 px-2 rounded border border-transparent hover:border-[var(--tg-border)] hover:bg-[var(--tg-hover)] text-[var(--tg-text)] flex items-center gap-2 text-left transition-colors cursor-grab active:cursor-grabbing"
          :title="locale === 'zh' ? item.hintZh : item.hintEn"
        >
          <span
            class="w-5 h-5 rounded-sm flex items-center justify-center shrink-0"
            :style="{ background: `${item.hex}18`, color: item.hex }"
          >
            <component :is="item.icon" class="w-3 h-3 shrink-0" />
          </span>
          <span class="min-w-0 flex-1 truncate text-[12px]">{{ t(`workflows.step.${item.type}`) }}</span>
        </button>
      </section>

      <section v-if="flowAndIntegrationNodes.length > 0" class="pt-2.5 border-t border-[var(--tg-divider)] space-y-0.5">
        <div class="px-1.5 pb-1 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-[var(--tg-muted)]">
          <span>{{ locale === 'zh' ? '流程与集成' : 'Flow & Integration' }}</span>
          <span class="font-mono font-normal opacity-65">{{ flowAndIntegrationNodes.length }}</span>
        </div>
        <button
          v-for="item in flowAndIntegrationNodes"
          :key="item.type"
          type="button"
          draggable="true"
          @dragstart="onDragStartNode($event, item.type)"
          @click="emit('append-node', item.type)"
          class="w-full h-7.5 px-2 rounded border border-transparent hover:border-[var(--tg-border)] hover:bg-[var(--tg-hover)] text-[var(--tg-text)] flex items-center gap-2 text-left transition-colors cursor-grab active:cursor-grabbing"
          :title="locale === 'zh' ? item.hintZh : item.hintEn"
        >
          <span
            class="w-5 h-5 rounded-sm flex items-center justify-center shrink-0"
            :style="{ background: `${item.hex}18`, color: item.hex }"
          >
            <component :is="item.icon" class="w-3 h-3 shrink-0" />
          </span>
          <span class="min-w-0 flex-1 truncate text-[12px]">{{ t(`workflows.step.${item.type}`) }}</span>
        </button>
      </section>

      <div
        v-if="telegramNodes.length === 0 && flowAndIntegrationNodes.length === 0"
        class="py-8 text-center text-[11px] text-[var(--tg-muted)]"
      >
        {{ locale === 'zh' ? '无匹配节点' : 'No matching nodes' }}
      </div>
    </div>
  </aside>
</template>
