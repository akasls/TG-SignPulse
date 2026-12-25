<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import {
  Search,
  Plus,
  Workflow,
  Users,
  Terminal,
  Settings,
  Sparkles,
  Globe,
  Trash2,
  CornerDownLeft,
  X,
  Coins,
  Keyboard,
  User,
  CalendarClock,
  Play,
} from 'lucide-vue-next'
import {
  listWorkflows,
  listAccounts,
  releaseRuntimeResources,
  startWorkflowRun,
  type WorkflowItem,
} from '../lib/api'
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
  quickRunWorkflowId?: string
  quickRunLabel?: string
}

const quickRunWorkflow = async (item: PaletteItem) => {
  if (!item.quickRunWorkflowId) return
  const token = getAuthToken()
  if (!token) return
  emit('close')
  try {
    await startWorkflowRun(token, item.quickRunWorkflowId)
    toast.success(locale.value === 'zh' ? `已触发运行：${item.title}` : `Started: ${item.title}`)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '触发运行失败' : 'Failed to start workflow'))
  }
}

const loadDynamicItems = async () => {
  const token = getAuthToken()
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
      id: 'act_new_wf',
      group: actGroup,
      title: zh ? '新建自动化工作流' : 'New Workflow',
      subtitle: zh ? '打开空白画布开始编排新任务' : 'Open a blank canvas to build a task',
      icon: Plus,
      run: () => {
        router.push({ path: '/tasks', query: { action: 'new' } })
      },
    },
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
      id: 'act_timeline',
      group: actGroup,
      title: zh ? '24 小时排期时间轴' : '24h Schedule Timeline',
      subtitle: zh ? '查看全天任务分布与错峰预演' : 'Inspect daily schedule & stagger preview',
      icon: CalendarClock,
      run: () => {
        router.push({ path: '/tasks', query: { action: 'timeline' } })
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
        const token = getAuthToken()
        if (!token) return
        try {
          const res = await releaseRuntimeResources(token)
          const isZh = locale.value === 'zh'
          toast.success(
            isZh
              ? `已释放内存（${res.before_rss_mb}MB → ${res.after_rss_mb}MB）`
              : `Released RAM (${res.before_rss_mb}MB → ${res.after_rss_mb}MB)`
          )
        } catch (e: any) {
          toast.error(e?.message || (locale.value === 'zh' ? '释放失败' : 'Failed to release memory'))
        }
      },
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
    {
      id: 'nav_profile',
      group: navGroup,
      title: zh ? '个人中心' : 'Profile',
      subtitle: '/profile',
      icon: User,
      run: () => router.push('/profile'),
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
      quickRunWorkflowId: wf.trigger_mode !== 'monitor' ? wf.id : undefined,
      quickRunLabel: zh ? '运行' : 'Run',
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
      subtitle: zh ? '打开账号管理面板' : 'Open Telegram accounts panel',
      icon: Users,
      run: () => {
        router.push('/accounts')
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
      requestAnimationFrame(() => {
        if (props.isOpen) inputRef.value?.focus()
      })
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
        class="fixed inset-0 z-[130] bg-black/55 flex items-start justify-center pt-[12vh] px-4"
        @click.self="emit('close')"
      >
        <div
          role="dialog"
          aria-modal="true"
          :aria-label="locale === 'zh' ? '命令面板' : 'Command Palette'"
          class="w-full max-w-lg rounded tg-glass overflow-hidden"
        >
          <!-- Search Bar -->
          <div class="px-4 h-12 flex items-center gap-2.5 border-b border-[var(--tg-border)]">
            <Search class="w-4 h-4 text-[var(--tg-accent)] shrink-0" />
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
              class="p-1 rounded text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] cursor-pointer"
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

            <div v-else class="space-y-0.5" role="listbox">
              <div
                v-for="(item, idx) in filteredItems"
                :key="item.id"
                role="option"
                :aria-selected="idx === activeIndex"
                tabindex="0"
                @mouseenter="activeIndex = idx"
                @click="executeItem(item)"
                @keydown.enter.self="executeItem(item)"
                class="w-full px-3 py-2 rounded text-left flex items-center justify-between gap-3 transition-colors cursor-pointer"
                :class="
                  idx === activeIndex
                    ? 'bg-[var(--tg-accent-soft)] text-[var(--tg-text)]'
                    : 'text-[var(--tg-text)] hover:bg-[var(--tg-hover)]'
                "
              >
                <div class="flex items-center gap-2.5 min-w-0">
                  <component
                    :is="item.icon"
                    class="w-4 h-4 shrink-0"
                    :class="idx === activeIndex ? 'text-[var(--tg-accent)]' : 'text-[var(--tg-muted)]'"
                  />
                  <div class="min-w-0">
                    <div class="text-xs font-medium truncate">{{ item.title }}</div>
                    <div v-if="item.subtitle" class="text-[11px] text-[var(--tg-muted)] truncate font-mono">
                      {{ item.subtitle }}
                    </div>
                  </div>
                </div>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    v-if="item.quickRunWorkflowId"
                    type="button"
                    @click.stop="quickRunWorkflow(item)"
                    class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-medium bg-[var(--tg-accent-soft)] text-[var(--tg-accent)] border border-[var(--tg-accent)]/40 hover:bg-[var(--tg-accent)] hover:text-white transition-colors cursor-pointer"
                    :aria-label="`${item.quickRunLabel || 'Run'} ${item.title}`"
                  >
                    <Play class="w-2.5 h-2.5" />
                    {{ item.quickRunLabel || 'Run' }}
                  </button>
                  <span class="text-[10px] px-1.5 py-0.5 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
                    {{ item.group }}
                  </span>
                  <CornerDownLeft v-if="idx === activeIndex" class="w-3.5 h-3.5 text-[var(--tg-accent)]" />
                </div>
              </div>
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
