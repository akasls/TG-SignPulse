<script setup lang="ts">
import { Copy, Plus, Power, Trash2, ClipboardPaste, LayoutGrid, Maximize2 } from 'lucide-vue-next'
import { useI18n } from '../../composables/useI18n'

const { locale } = useI18n()

defineProps<{
  x: number
  y: number
  nodeId: string | null
  nodeEnabled: boolean
  hasCopiedNode: boolean
}>()

const emit = defineEmits<{
  (e: 'copy-node'): void
  (e: 'duplicate-node'): void
  (e: 'toggle-node-enabled'): void
  (e: 'delete-node'): void
  (e: 'paste-node'): void
  (e: 'auto-layout'): void
  (e: 'fit-view'): void
}>()
</script>

<template>
  <div
    @pointerdown.stop
    @click.stop
    class="absolute z-50 w-44 rounded-md tg-glass p-1 text-xs space-y-0.5"
    :style="{ left: `${x}px`, top: `${y}px` }"
  >
    <template v-if="nodeId">
      <button
        type="button"
        @click="emit('copy-node')"
        class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center justify-between gap-2"
      >
        <span class="inline-flex items-center gap-1.5">
          <Copy class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
          {{ locale === 'zh' ? '复制节点' : 'Copy Node' }}
        </span>
        <span class="text-[10px] font-mono text-[var(--tg-muted)]">Ctrl+C</span>
      </button>
      <button
        type="button"
        @click="emit('duplicate-node')"
        class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-1.5"
      >
        <Plus class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ locale === 'zh' ? '创建副本' : 'Duplicate' }}</span>
      </button>
      <button
        type="button"
        @click="emit('toggle-node-enabled')"
        class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-1.5"
      >
        <Power class="w-3.5 h-3.5 text-emerald-400" />
        <span>{{ nodeEnabled ? (locale === 'zh' ? '禁用节点' : 'Disable') : (locale === 'zh' ? '启用节点' : 'Enable') }}</span>
      </button>
      <div class="my-1 border-t border-[var(--tg-border)]"></div>
      <button
        type="button"
        @click="emit('delete-node')"
        class="w-full px-2.5 py-1.5 rounded text-left text-rose-400 hover:bg-rose-500/15 flex items-center justify-between gap-2"
      >
        <span class="inline-flex items-center gap-1.5">
          <Trash2 class="w-3.5 h-3.5" />
          {{ locale === 'zh' ? '删除节点' : 'Delete' }}
        </span>
        <span class="text-[10px] font-mono opacity-75">Del</span>
      </button>
    </template>
    <template v-else>
      <button
        v-if="hasCopiedNode"
        type="button"
        @click="emit('paste-node')"
        class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center justify-between gap-2"
      >
        <span class="inline-flex items-center gap-1.5">
          <ClipboardPaste class="w-3.5 h-3.5 text-emerald-400" />
          {{ locale === 'zh' ? '粘贴节点' : 'Paste Node' }}
        </span>
        <span class="text-[10px] font-mono text-[var(--tg-muted)]">Ctrl+V</span>
      </button>
      <button
        type="button"
        @click="emit('auto-layout')"
        class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-1.5"
      >
        <LayoutGrid class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ locale === 'zh' ? '一键自动对齐' : 'Auto Align' }}</span>
      </button>
      <button
        type="button"
        @click="emit('fit-view')"
        class="w-full px-2.5 py-1.5 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] flex items-center gap-1.5"
      >
        <Maximize2 class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
        <span>{{ locale === 'zh' ? '居中重置视图' : 'Reset View' }}</span>
      </button>
    </template>
  </div>
</template>
