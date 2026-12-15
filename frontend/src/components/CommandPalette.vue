<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import {
  Search,
  LayoutDashboard,
  Workflow,
  Users,
  Terminal,
  Settings,
  Sparkles,
  Moon,
  Sun,
  Globe,
  Trash2,
  CornerDownLeft,
  X,
  Coins,
  Keyboard,
} from 'lucide-vue-next'
import {
  listWorkflows,
  listAccounts,
  releaseRuntimeResources,
  type WorkflowItem,
} from '../lib/api'
import { useTheme } from '../composables/useTheme'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'

const props = defineProps<{
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'open'): void
  (e: 'open-shortcuts'): void
}>()

const router = useRouter()
const { isDark, toggleTheme } = useTheme()
const { locale, toggleLanguage } = useI18n()
const toast = useToast()

const query = ref('')
const activeIndex = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)
const workflows = ref<WorkflowItem[]>([])
const accounts = ref<string[]>([])

interface PaletteItem {
  id: string
  group: string
  title: string
  subtitle?: string
  icon: any
  run: () => void | Promise<void>
}

const loadDynamicItems = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const [wfRes, accRes] = await Promise.all([
      listWorkflows(token).catch(() => []),
      listAccounts(token).catch(() => ({ accounts: [], total: 0 })),
    ])
    workflows.value = Array.isArray(wfRes) ? wfRes : []
    accounts.value = (accRes.accounts || []).map((a) => a.name)
  } catch {}
}

const allItems = computed<PaletteItem[]>(() => {
  const zh = locale.value === 'zh'
  const navGroup = zh ? '页面跳转' : 'Navigation'
  const actGroup = zh ? '快捷操作' : 'Quick Actions'
  const wfGroup = zh ? '自动化任务' : 'Workflows'
  const accGroup = zh ? '已登录账号' : 'Accounts'

  const base: PaletteItem[] = [
    {
      id: 'act_ai',
      group: actGroup,
      title: zh ? 'AI 生成任务流' : 'AI Workflow Generator',
      subtitle: zh ? '自然语言描述需求自动搭好画布节点' : 'Generate workflow from plain text',
      icon: Sparkles,
      run: () => {
        router.push({ path: '/tasks', query: { action: 'ai' } })
      },
    },
    {
      id: 'act_ledger',
      group: actGroup,
      title: zh ? '查看积分与收益账本' : 'Open Points & Streak Ledger',
      subtitle: zh ? '按账号/任务统计连签天数、积分趋势与 CSV 导出' : 'Track streaks, points & export CSV',
      icon: Coins,
      run: () => {
        router.push({ path: '/logs', query: { tab: 'ledger' } })
      },
    },
    {
      id: 'act_shortcuts',
      group: actGroup,
      title: zh ? '查看键盘快捷键指南 (?)' : 'Keyboard Shortcuts Cheat Sheet (?)',
      subtitle: zh ? '全局与工作流画布效率快捷键' : 'Global & Canvas shortcuts',
      icon: Keyboard,
      run: () => {
        emit('open-shortcuts')
      },
    },
    {
      id: 'act_theme',
      group: actGroup,
      title: isDark.value
        ? zh ? '切换为浅色主题' : 'Switch to Light Theme'
        : zh ? '切换为深色主题' : 'Switch to Dark Theme',
      subtitle: zh ? 'Telegram 原生浅色 / 深色视觉切换' : 'Toggle Telegram light/dark mode',
      icon: isDark.value ? Sun : Moon,
      run: () => toggleTheme(),
    },
    {
      id: 'act_lang',
      group: actGroup,
      title: zh ? '切换界面语言 (中文 / English)' : 'Switch Language (EN / 中文)',
      icon: Globe,
      run: () => toggleLanguage(),
    },
    {
      id: 'act_ram',
      group: actGroup,
      title: zh ? '立即释放 VPS 空闲内存' : 'Release VPS idle RAM',
      subtitle: zh ? '断开空闲聊天会话并触发内存回收' : 'Disconnect idle sessions & GC',
      icon: Trash2,
      run: async () => {
        const token = localStorage.getItem('tg-signer-token') || ''
        if (!token) return
        try {
          const res = await releaseRuntimeResources(token)
          toast.success(
            zh
              ? `已释放内存（${res.before_rss_mb}MB → ${res.after_rss_mb}MB）`
              : `Released RAM (${res.before_rss_mb}MB → ${res.after_rss_mb}MB)`
          )
        } catch (e: any) {
          toast.error(e?.message || '释放失败')
        }
      },
    },
    {
      id: 'nav_dashboard',
      group: navGroup,
      title: zh ? '仪表盘' : 'Dashboard',
      subtitle: '/',
      icon: LayoutDashboard,
      run: () => router.push('/'),
    },
    {
      id: 'nav_tasks',
      group: navGroup,
      title: zh ? '任务编排' : 'Tasks & Workflows',
      subtitle: '/tasks',
      icon: Workflow,
      run: () => router.push('/tasks'),
    },
    {
      id: 'nav_accounts',
      group: navGroup,
      title: zh ? '账号管理' : 'Accounts',
      subtitle: '/accounts',
      icon: Users,
      run: () => router.push('/accounts'),
    },
    {
      id: 'nav_logs',
      group: navGroup,
      title: zh ? '日志中心' : 'Logs',
      subtitle: '/logs',
      icon: Terminal,
      run: () => router.push('/logs'),
    },
    {
      id: 'nav_settings',
      group: navGroup,
      title: zh ? '系统设置' : 'Settings',
      subtitle: '/settings',
      icon: Settings,
      run: () => router.push('/settings'),
    },
  ]

  for (const wf of workflows.value) {
    const tgt = (wf.target_bots && wf.target_bots.join(', ')) || wf.target_bot || wf.monitor_config?.keywords || ''
    base.push({
      id: `wf_${wf.id}`,
      group: wfGroup,
      title: wf.name,
      subtitle: tgt || wf.trigger_mode || '',
      icon: Workflow,
      run: () => {
        router.push({ path: '/tasks', query: { wf: wf.id } })
      },
    })
  }

  for (const acc of accounts.value) {
    base.push({
      id: `acc_${acc}`,
      group: accGroup,
      title: acc,
      subtitle: zh ? '查看该账号关联任务' : 'Filter tasks for this account',
      icon: Users,
      run: () => {
        router.push({ path: '/tasks', query: { account: acc } })
      },
    })
  }

  return base
})

const filteredItems = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return allItems.value.slice(0, 14)
  return allItems.value
    .filter((item) => {
      const hay = `${item.title} ${item.subtitle || ''} ${item.group}`.toLowerCase()
      return hay.includes(q)
    })
    .slice(0, 18)
})

watch(filteredItems, () => {
  activeIndex.value = 0
})

watch(
  () => props.isOpen,
  async (open) => {
    if (open) {
      query.value = ''
      activeIndex.value = 0
      loadDynamicItems()
      await nextTick()
      inputRef.value?.focus()
      requestAnimationFrame(() => inputRef.value?.focus())
    }
  }
)

const executeItem = async (item: PaletteItem) => {
  emit('close')
  await item.run()
}

const handleGlobalKeydown = (e: KeyboardEvent) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    if (props.isOpen) emit('close')
    else emit('open')
    return
  }
  if (!props.isOpen) return
  if (e.key === 'Escape') {
    e.preventDefault()
    emit('close')
  } else if (e.key === 'ArrowDown') {
    e.preventDefault()
    if (filteredItems.value.length > 0) {
      activeIndex.value = (activeIndex.value + 1) % filteredItems.value.length
    }
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    if (filteredItems.value.length > 0) {
      activeIndex.value = (activeIndex.value - 1 + filteredItems.value.length) % filteredItems.value.length
    }
  } else if (e.key === 'Enter') {
    const item = filteredItems.value[activeIndex.value]
    if (item) {
      e.preventDefault()
      executeItem(item)
    }
  }
}

onMounted(() => window.addEventListener('keydown', handleGlobalKeydown))
onUnmounted(() => window.removeEventListener('keydown', handleGlobalKeydown))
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
        class="fixed inset-0 z-[130] bg-slate-950/45 backdrop-blur-[2px] flex items-start justify-center pt-[12vh] px-4"
        @click.self="emit('close')"
      >
        <div class="w-full max-w-lg rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-2xl overflow-hidden">
          <!-- Search Bar -->
          <div class="px-4 h-12 flex items-center gap-2.5 border-b border-[var(--tg-border)]">
            <Search class="w-4 h-4 text-violet-600 dark:text-violet-400 shrink-0" />
            <input
              ref="inputRef"
              v-model="query"
              type="text"
              :placeholder="locale === 'zh' ? '搜索任务、账号、页面或快捷命令...' : 'Search workflows, accounts, pages, actions...'"
              class="flex-1 bg-transparent text-sm text-[var(--tg-text)] placeholder:text-[var(--tg-muted)] outline-none"
            />
            <button
              type="button"
              @click="emit('close')"
              class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]"
              :aria-label="locale === 'zh' ? '关闭命令面板' : 'Close command palette'"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <!-- Results List -->
          <div class="max-h-[52vh] overflow-y-auto py-2 px-2 custom-scrollbar">
            <div v-if="filteredItems.length === 0" class="py-10 text-center text-xs text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '未找到匹配的命令或任务' : 'No matching commands or tasks' }}
            </div>

            <div v-else class="space-y-0.5">
              <button
                v-for="(item, idx) in filteredItems"
                :key="item.id"
                type="button"
                @mouseenter="activeIndex = idx"
                @click="executeItem(item)"
                class="w-full px-3 py-2 rounded-xl text-left flex items-center justify-between gap-3 transition-colors"
                :class="
                  idx === activeIndex
                    ? 'bg-violet-50 dark:bg-violet-500/15 text-violet-700 dark:text-violet-100'
                    : 'text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
                "
              >
                <div class="flex items-center gap-2.5 min-w-0">
                  <component
                    :is="item.icon"
                    class="w-4 h-4 shrink-0"
                    :class="idx === activeIndex ? 'text-violet-600 dark:text-[#7dd3fc]' : 'text-[var(--tg-muted)]'"
                  />
                  <div class="min-w-0">
                    <div class="text-xs font-medium truncate">{{ item.title }}</div>
                    <div v-if="item.subtitle" class="text-[11px] opacity-70 truncate font-mono">
                      {{ item.subtitle }}
                    </div>
                  </div>
                </div>
                <div class="flex items-center gap-1.5 shrink-0">
                  <span class="text-[10px] px-1.5 py-0.5 rounded-md bg-black/5 dark:bg-white/10 opacity-75">
                    {{ item.group }}
                  </span>
                  <CornerDownLeft v-if="idx === activeIndex" class="w-3.5 h-3.5 opacity-70" />
                </div>
              </button>
            </div>
          </div>

          <!-- Keyboard Hint Footer -->
          <div class="px-4 py-2 border-t border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 flex items-center justify-between text-[11px] text-[var(--tg-muted)]">
            <span>{{ locale === 'zh' ? '↑↓ 移动 · Enter 执行 · Esc 关闭' : '↑↓ Navigate · Enter Run · Esc Close' }}</span>
            <span class="font-mono">Ctrl+K</span>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>
