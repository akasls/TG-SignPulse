<script setup lang="ts">
import { computed, onMounted, onUnmounted } from 'vue'
import { Keyboard, Command, Workflow, MessageSquare, X } from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'

const props = defineProps<{
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const { locale } = useI18n()

interface ShortcutRow {
  keys: string[]
  desc: string
}

interface ShortcutGroup {
  id: string
  title: string
  icon: any
  items: ShortcutRow[]
}

const groups = computed<ShortcutGroup[]>(() => {
  const zh = locale.value === 'zh'
  return [
    {
      id: 'global',
      title: zh ? '全局导航与效率' : 'Global Navigation',
      icon: Command,
      items: [
        { keys: ['Ctrl', 'K'], desc: zh ? '打开全局快捷命令面板（支持搜索任务、账号与页面）' : 'Open Command Palette (search tasks, accounts, pages)' },
        { keys: ['?'], desc: zh ? '打开 / 关闭本快捷键速查指南' : 'Toggle this keyboard shortcuts cheat sheet' },
        { keys: ['Esc'], desc: zh ? '关闭当前弹窗、抽屉或面板' : 'Close active modal, drawer, or palette' },
      ],
    },
    {
      id: 'canvas',
      title: zh ? '可视化工作流画布' : 'Workflow Canvas Editor',
      icon: Workflow,
      items: [
        { keys: ['Ctrl', 'Z'], desc: zh ? '撤销上一步节点编排操作' : 'Undo last canvas edit' },
        { keys: ['Ctrl', 'Y'], desc: zh ? '重做已撤销的操作（或 Ctrl+Shift+Z）' : 'Redo undone edit (or Ctrl+Shift+Z)' },
        { keys: ['Ctrl', 'S'], desc: zh ? '快速保存当前工作流配置' : 'Quick save current workflow' },
        { keys: ['Delete'], desc: zh ? '删除当前选中的步骤节点（或 Backspace）' : 'Delete selected node (or Backspace)' },
      ],
    },
    {
      id: 'webchat',
      title: zh ? '轻量网页聊天 (WebChat)' : 'Lightweight WebChat',
      icon: MessageSquare,
      items: [
        { keys: ['/'], desc: zh ? '输入框键入 / 触发快捷指令自动联想' : 'Type / to open quick snippet autocomplete' },
        { keys: ['Shift', 'Click'], desc: zh ? '点击快捷指令胶囊立即发送，无需确认' : 'Shift-click a snippet pill to send immediately' },
        { keys: ['Enter'], desc: zh ? '发送消息（Shift+Enter 插入换行）' : 'Send message (Shift+Enter for newline)' },
      ],
    },
  ]
})

const handleKeydown = (e: KeyboardEvent) => {
  if (props.isOpen && e.key === 'Escape') {
    e.preventDefault()
    emit('close')
  }
}

onMounted(() => window.addEventListener('keydown', handleKeydown))
onUnmounted(() => window.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <Teleport to="body">
    <Transition
      enter-active-class="transition duration-150 ease-out"
      enter-from-class="opacity-0"
      enter-to-class="opacity-100"
      leave-active-class="transition duration-100 ease-in"
      leave-from-class="opacity-100"
      leave-to-class="opacity-0"
    >
      <div
        v-if="isOpen"
        class="fixed inset-0 z-[135] bg-slate-950/45 backdrop-blur-[2px] flex items-center justify-center p-4"
        @click.self="emit('close')"
      >
        <div class="w-full max-w-2xl rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-2xl overflow-hidden flex flex-col max-h-[85vh]">
          <!-- Header -->
          <div class="px-5 py-3.5 border-b border-[var(--tg-border)] flex items-center justify-between gap-3">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-8 h-8 rounded-xl bg-[#e5f3fb] dark:bg-[#2b5278]/70 text-[#0088cc] dark:text-[#7dd3fc] flex items-center justify-center shrink-0">
                <Keyboard class="w-4 h-4" />
              </div>
              <div class="min-w-0">
                <h2 class="text-sm font-semibold text-[var(--tg-text)] truncate">
                  {{ locale === 'zh' ? '键盘快捷键速查' : 'Keyboard Shortcuts' }}
                </h2>
                <p class="text-[11px] text-[var(--tg-muted)] truncate">
                  {{ locale === 'zh' ? 'Mac 用户可将 Ctrl 替换为 ⌘ Command' : 'Use ⌘ Command instead of Ctrl on macOS' }}
                </p>
              </div>
            </div>
            <button
              type="button"
              @click="emit('close')"
              class="p-1.5 rounded-xl text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
              :aria-label="locale === 'zh' ? '关闭快捷键指南' : 'Close shortcuts guide'"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <!-- Groups -->
          <div class="p-5 overflow-y-auto custom-scrollbar space-y-4">
            <div
              v-for="group in groups"
              :key="group.id"
              class="rounded-2xl bg-[var(--tg-subtle)]/75 border border-[var(--tg-border)] p-4 space-y-2.5"
            >
              <div class="flex items-center gap-2 text-xs font-semibold text-[var(--tg-text)]">
                <component :is="group.icon" class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
                <span>{{ group.title }}</span>
              </div>
              <div class="divide-y divide-[var(--tg-border)]/60">
                <div
                  v-for="(item, idx) in group.items"
                  :key="idx"
                  class="py-2 first:pt-1 last:pb-0 flex items-center justify-between gap-4 text-xs"
                >
                  <span class="text-[var(--tg-muted)]">{{ item.desc }}</span>
                  <div class="flex items-center gap-1 shrink-0">
                    <template v-for="(k, kIdx) in item.keys" :key="kIdx">
                      <span v-if="kIdx > 0" class="text-[10px] text-[var(--tg-muted)]">+</span>
                      <kbd class="px-2 py-0.5 rounded-lg text-[11px] font-mono font-medium bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] shadow-xs">
                        {{ k }}
                      </kbd>
                    </template>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- Footer -->
          <div class="px-5 py-2.5 border-t border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 flex items-center justify-between text-[11px] text-[var(--tg-muted)]">
            <span>{{ locale === 'zh' ? '任意非输入区域按 ? 可随时呼出本面板' : 'Press ? outside text inputs to open anytime' }}</span>
            <kbd class="px-1.5 py-0.5 rounded-md font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)]">Esc</kbd>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>
