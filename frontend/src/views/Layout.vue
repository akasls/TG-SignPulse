<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Workflow,
  Users,
  Settings,
  ScrollText,
  AlertTriangle,
} from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import {
  getRuntimeStatus,
  resumeWorkflowHumanVerification,
  type WaitingHumanWorkflow,
} from '../lib/api'
import Tasks from './Tasks.vue'
import AsyncChunkFallback from '../components/AsyncChunkFallback.vue'

const CommandPalette = defineAsyncComponent(() => import('../components/CommandPalette.vue'))
const ShortcutsHelpModal = defineAsyncComponent(() => import('../components/ShortcutsHelpModal.vue'))

const AccountsView = defineAsyncComponent({
  loader: () => import('./Accounts.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})
const SettingsView = defineAsyncComponent({
  loader: () => import('./Settings.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})
const LogsView = defineAsyncComponent({
  loader: () => import('./Logs.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})

const route = useRoute()
const router = useRouter()
const { locale } = useI18n()
const toast = useToast()

const showCommandPalette = ref(false)
const showShortcutsModal = ref(false)
const expiredAccountsCount = ref(0)
const waitingHumanList = ref<WaitingHumanWorkflow[]>([])
const resumingHumanId = ref<string | null>(null)
let runtimePollTimer: ReturnType<typeof setTimeout> | null = null

type MainSection = 'tasks' | 'accounts' | 'logs' | 'settings'

const activeSection = computed<MainSection>(() => {
  if (route.name === 'accounts') return 'accounts'
  if (route.name === 'settings') return 'settings'
  if (route.name === 'logs') return 'logs'
  return 'tasks'
})

const navItems = computed(() => [
  {
    id: 'tasks' as const,
    label: locale.value === 'zh' ? '工作流' : 'Workflows',
    icon: Workflow,
    badge: 0,
  },
  {
    id: 'accounts' as const,
    label: locale.value === 'zh' ? '账号' : 'Accounts',
    icon: Users,
    badge: expiredAccountsCount.value,
  },
  {
    id: 'logs' as const,
    label: locale.value === 'zh' ? '日志' : 'Logs',
    icon: ScrollText,
    badge: 0,
  },
  {
    id: 'settings' as const,
    label: locale.value === 'zh' ? '设置' : 'Settings',
    icon: Settings,
    badge: 0,
  },
])

let lastRuntimeRefreshAt = 0

const refreshRuntimeCounts = async (force = false) => {
  const now = Date.now()
  if (!force && now - lastRuntimeRefreshAt < 10_000) return
  const token = getAuthToken()
  if (!token) return
  lastRuntimeRefreshAt = now
  try {
    const rt = await getRuntimeStatus(token).catch(() => null)
    if (rt) {
      expiredAccountsCount.value = Number(rt.expired_accounts_count || 0)
      waitingHumanList.value = Array.isArray(rt.waiting_human_workflows)
        ? rt.waiting_human_workflows
        : []
    }
  } catch {}
}

const handleGlobalResumeHuman = async (item: WaitingHumanWorkflow) => {
  const token = getAuthToken()
  if (!token || !item.workflow_id || resumingHumanId.value) return
  resumingHumanId.value = item.workflow_id
  try {
    const res = await resumeWorkflowHumanVerification(token, item.workflow_id)
    waitingHumanList.value = waitingHumanList.value.filter(
      (w) => w.workflow_id !== item.workflow_id
    )
    toast.success(
      res.resumed
        ? (locale.value === 'zh' ? `已放行「${item.workflow_name || item.workflow_id}」继续执行` : 'Resumed workflow')
        : (locale.value === 'zh' ? '该任务当前已恢复或结束' : 'Already resumed or finished')
    )
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '放行失败' : 'Resume failed'))
  } finally {
    resumingHumanId.value = null
    refreshRuntimeCounts(true)
  }
}

const focusWaitingWorkflow = (workflowId: string) => {
  if (!workflowId) return
  router.push({ name: 'tasks', query: { wf: workflowId } })
}

const navigateToSection = (section: MainSection) => {
  if (activeSection.value === section && section === 'tasks') {
    window.dispatchEvent(new CustomEvent('tg-tasks-show-list'))
    return
  }
  router.push({ name: section })
}

const handleAccountsUpdatedEvent = () => {
  refreshRuntimeCounts(true)
}

const handleVisibilityChange = () => {
  if (document.visibilityState === 'visible') {
    refreshRuntimeCounts(false)
  }
}

watch(activeSection, (next, prev) => {
  if (prev === 'accounts' && next !== 'accounts') {
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
  }
})

const handleGlobalShortcutKey = (e: KeyboardEvent) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return
  if (e.key !== '?') return
  const target = e.target as HTMLElement | null
  const tag = target?.tagName?.toLowerCase() || ''
  if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) {
    return
  }
  if (showCommandPalette.value) return
  e.preventDefault()
  showShortcutsModal.value = !showShortcutsModal.value
}

let unmounted = false

const scheduleNextRuntimePoll = () => {
  if (unmounted) return
  if (runtimePollTimer) {
    clearTimeout(runtimePollTimer)
    runtimePollTimer = null
  }
  const delayMs = waitingHumanList.value.length > 0 ? 10_000 : 25_000
  runtimePollTimer = setTimeout(async () => {
    if (unmounted) return
    if (document.visibilityState === 'visible') {
      await refreshRuntimeCounts(false)
    }
    scheduleNextRuntimePoll()
  }, delayMs)
}

onMounted(() => {
  unmounted = false
  document.documentElement.classList.add('dark')
  window.addEventListener('keydown', handleGlobalShortcutKey)
  window.addEventListener('tg-accounts-updated', handleAccountsUpdatedEvent)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  refreshRuntimeCounts(true).finally(() => {
    scheduleNextRuntimePoll()
  })
})

onUnmounted(() => {
  unmounted = true
  window.removeEventListener('keydown', handleGlobalShortcutKey)
  window.removeEventListener('tg-accounts-updated', handleAccountsUpdatedEvent)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  if (runtimePollTimer) {
    clearTimeout(runtimePollTimer)
    runtimePollTimer = null
  }
})
</script>

<template>
  <div class="relative flex flex-col h-[100dvh] w-screen overflow-hidden tg-starry-bg text-[var(--tg-text)]">
    <!-- ==================== UNIFIED TOP NAV (Desktop md+ only; mobile uses bottom bar) ==================== -->
    <header class="hidden md:block shrink-0 h-12 bg-[#0b0d12]/94 backdrop-blur-md border-b border-[var(--tg-border)] z-30">
      <div class="tg-container h-full flex items-center justify-between gap-3">
        <div class="flex items-center gap-6 min-w-0 h-full">
          <button
            type="button"
            @click="navigateToSection('tasks')"
            class="flex items-center gap-2 shrink-0 group cursor-pointer"
          >
            <span class="w-2 h-2 rounded-[2px] bg-emerald-400"></span>
            <span class="text-xs font-semibold tracking-[0.12em] text-[var(--tg-text)]">TG-SignPulse</span>
          </button>

          <!-- Desktop Top Navigation: Flush bottom-indicator tabs (zero clunky grey box) -->
          <nav class="hidden md:flex items-center gap-1 h-full" aria-label="Main Navigation">
            <button
              v-for="item in navItems"
              :key="item.id"
              type="button"
              @click="navigateToSection(item.id)"
              class="relative h-full px-3 text-xs inline-flex items-center gap-1.5 transition-colors cursor-pointer"
              :class="
                activeSection === item.id
                  ? 'text-[var(--tg-text)] font-medium'
                  : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] font-normal'
              "
            >
              <component
                :is="item.icon"
                class="w-3.5 h-3.5 shrink-0 transition-colors"
                :class="activeSection === item.id ? 'text-emerald-400' : 'text-[var(--tg-muted)]'"
              />
              <span>{{ item.label }}</span>
              <span
                v-if="item.badge > 0"
                class="min-w-[15px] h-[15px] px-1 rounded text-[9px] font-mono font-bold bg-rose-500 text-white inline-flex items-center justify-center"
              >
                {{ item.badge > 9 ? '9+' : item.badge }}
              </span>
              <span
                v-if="activeSection === item.id"
                class="absolute bottom-0 inset-x-2 h-[2px] bg-emerald-400"
              ></span>
            </button>
          </nav>
        </div>
      </div>
    </header>

    <!-- ==================== GLOBAL HUMAN VERIFICATION ALERT BAR ==================== -->
    <div
      v-if="waitingHumanList.length > 0"
      class="shrink-0 py-2 border-b border-amber-500/30 bg-amber-500/[0.08] z-20"
    >
      <div class="tg-container flex flex-wrap items-center justify-between gap-2 text-xs">
        <button
          type="button"
          @click="focusWaitingWorkflow(waitingHumanList[0].workflow_id)"
          class="min-w-0 flex-1 flex items-center gap-2 text-left hover:opacity-90"
        >
          <AlertTriangle class="w-3.5 h-3.5 text-amber-400 shrink-0" />
          <span class="font-medium text-amber-200 truncate">
            {{ locale === 'zh' ? '等待人工验证' : 'Waiting Human' }} · {{ waitingHumanList[0].workflow_name || waitingHumanList[0].workflow_id }}
          </span>
          <span class="text-[11px] text-amber-200/70 truncate hidden sm:inline">
            {{ waitingHumanList[0].account_name || '' }} {{ waitingHumanList[0].target_label ? `· ${waitingHumanList[0].target_label}` : '' }}
          </span>
        </button>
        <button
          type="button"
          :disabled="resumingHumanId === waitingHumanList[0].workflow_id"
          @click="handleGlobalResumeHuman(waitingHumanList[0])"
          class="h-7 px-3 rounded-md text-[11px] tg-accent-btn shrink-0 disabled:opacity-50"
        >
          {{ resumingHumanId === waitingHumanList[0].workflow_id ? '...' : (locale === 'zh' ? '已完成，继续' : 'Resume') }}
        </button>
      </div>
    </div>

    <!-- ==================== MAIN UNIFIED WORKSPACE ==================== -->
    <main class="relative flex-1 min-h-0 min-w-0 overflow-hidden flex flex-col">
      <Tasks
        v-show="activeSection === 'tasks'"
        :expiredAccountsCount="expiredAccountsCount"
        :activeOverlay="activeSection === 'tasks' ? null : activeSection"
        @open-overlay="(p) => navigateToSection(p)"
      />

      <div
        v-if="activeSection === 'accounts'"
        class="flex-1 min-h-0 overflow-y-auto pt-4 sm:pt-5 pb-20 md:pb-8"
      >
        <div class="tg-container">
          <AccountsView />
        </div>
      </div>

      <div
        v-else-if="activeSection === 'logs'"
        class="flex-1 min-h-0 overflow-y-auto pt-4 sm:pt-5 pb-20 md:pb-8"
      >
        <div class="tg-container">
          <LogsView />
        </div>
      </div>

      <div
        v-else-if="activeSection === 'settings'"
        class="flex-1 min-h-0 overflow-y-auto pt-4 sm:pt-5 pb-20 md:pb-8"
      >
        <div class="tg-container">
          <SettingsView />
        </div>
      </div>
    </main>

    <!-- ==================== MOBILE ADAPTIVE BOTTOM BAR (< md, clean top indicator) ==================== -->
    <nav
      class="md:hidden fixed bottom-0 inset-x-0 z-40 pb-safe bg-[#0b0d12]/96 backdrop-blur-md border-t border-[var(--tg-border)]"
      aria-label="Mobile Navigation"
    >
      <div class="h-14 grid grid-cols-4 items-stretch">
        <button
          v-for="item in navItems"
          :key="`m_${item.id}`"
          type="button"
          @click="navigateToSection(item.id)"
          class="relative flex flex-col items-center justify-center gap-1 text-[10px] transition-colors"
          :class="
            activeSection === item.id
              ? 'text-[var(--tg-text)] font-medium'
              : 'text-[var(--tg-muted)]'
          "
        >
          <span
            v-if="activeSection === item.id"
            class="absolute top-0 inset-x-5 h-[2px] bg-emerald-400"
          ></span>
          <component
            :is="item.icon"
            class="w-[18px] h-[18px] shrink-0"
            :class="activeSection === item.id ? 'text-emerald-400' : 'text-[var(--tg-muted)]'"
          />
          <span>{{ item.label }}</span>
          <span
            v-if="item.badge > 0"
            class="absolute top-1.5 right-4 min-w-[14px] h-[14px] px-1 rounded text-[9px] font-mono font-bold bg-rose-500 text-white inline-flex items-center justify-center"
          >
            {{ item.badge > 9 ? '9+' : item.badge }}
          </span>
        </button>
      </div>
    </nav>

    <CommandPalette
      :isOpen="showCommandPalette"
      @open="showCommandPalette = true"
      @close="showCommandPalette = false"
      @open-shortcuts="showShortcutsModal = true"
    />
    <ShortcutsHelpModal
      :isOpen="showShortcutsModal"
      @close="showShortcutsModal = false"
    />
  </div>
</template>
