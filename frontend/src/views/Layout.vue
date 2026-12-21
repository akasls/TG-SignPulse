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
  Sun,
  Moon,
  User,
} from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'
import { useTheme } from '../composables/useTheme'
import { useToast } from '../composables/useToast'
import {
  getRuntimeStatus,
  resumeWorkflowHumanVerification,
  type WaitingHumanWorkflow,
} from '../lib/api'
import BrandLogo from '../components/BrandLogo.vue'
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
const ProfileView = defineAsyncComponent({
  loader: () => import('./Profile.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})

const route = useRoute()
const router = useRouter()
const { locale } = useI18n()
const { isDark, toggleTheme } = useTheme()
const toast = useToast()

const GITHUB_REPO_URL = 'https://github.com/akasls/TG-SignPulse'

const showCommandPalette = ref(false)
const showShortcutsModal = ref(false)
const expiredAccountsCount = ref(0)
const waitingHumanList = ref<WaitingHumanWorkflow[]>([])
const resumingHumanId = ref<string | null>(null)
let runtimePollTimer: ReturnType<typeof setTimeout> | null = null

type MainSection = 'tasks' | 'accounts' | 'logs' | 'settings' | 'profile'

const activeSection = computed<MainSection>(() => {
  if (route.name === 'accounts') return 'accounts'
  if (route.name === 'settings') return 'settings'
  if (route.name === 'logs') return 'logs'
  if (route.name === 'profile') return 'profile'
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
  <div class="relative flex flex-col h-[100dvh] w-full overflow-hidden tg-starry-bg text-[var(--tg-text)]">
    <!-- ==================== UNIFIED TOP HEADER (Desktop & Mobile) ==================== -->
    <header
      class="shrink-0 h-13 bg-[var(--tg-header-bg)] backdrop-blur-md border-b border-[var(--tg-border)] z-30"
      style="box-shadow: var(--tg-header-shadow)"
    >
      <div class="tg-container h-full flex items-center justify-between gap-3">
        <div class="flex items-center gap-5 md:gap-7 min-w-0 h-full">
          <button
            type="button"
            @click="navigateToSection('tasks')"
            class="flex items-center gap-2.5 shrink-0 group cursor-pointer"
          >
            <BrandLogo size="sm" />
            <span class="text-[15px] font-semibold tracking-[-0.025em] text-[var(--tg-text)] select-none">
              TG-SignPulse
            </span>
          </button>

          <!-- Desktop Top Navigation: Flush bottom-indicator tabs -->
          <nav class="hidden md:flex items-center gap-1 h-full" aria-label="Main Navigation">
            <button
              v-for="item in navItems"
              :key="item.id"
              type="button"
              @click="navigateToSection(item.id)"
              class="relative h-full px-3 text-[13px] inline-flex items-center gap-1.5 transition-colors cursor-pointer"
              :class="
                activeSection === item.id
                  ? 'text-[var(--tg-text)] font-medium'
                  : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] font-normal'
              "
            >
              <component
                :is="item.icon"
                class="w-3.5 h-3.5 shrink-0 transition-colors"
                :class="activeSection === item.id ? 'text-[var(--tg-accent)]' : 'text-[var(--tg-muted)]'"
              />
              <span>{{ item.label }}</span>
              <span
                v-if="item.badge > 0"
                class="min-w-[16px] h-[16px] px-1 rounded text-[10px] font-mono tabular-nums font-semibold bg-rose-500 text-white inline-flex items-center justify-center"
              >
                {{ item.badge > 9 ? '9+' : item.badge }}
              </span>
              <span
                v-if="activeSection === item.id"
                class="absolute bottom-0 inset-x-2 h-[2px] rounded-t-full bg-[var(--tg-accent)]"
              ></span>
            </button>
          </nav>
        </div>

        <!-- Top-Right Utility Icons: Theme Switch + GitHub Repo + Profile (Desktop & Mobile) -->
        <div class="flex items-center gap-1 shrink-0">
          <button
            type="button"
            @click="toggleTheme"
            class="tg-dock-btn w-8 h-8 rounded-md inline-flex items-center justify-center cursor-pointer"
            :title="isDark ? (locale === 'zh' ? '切换为亮色主题' : 'Switch to light theme') : (locale === 'zh' ? '切换为暗色主题' : 'Switch to dark theme')"
            :aria-label="isDark ? (locale === 'zh' ? '切换为亮色主题' : 'Switch to light theme') : (locale === 'zh' ? '切换为暗色主题' : 'Switch to dark theme')"
          >
            <Sun v-if="isDark" class="w-4 h-4" />
            <Moon v-else class="w-4 h-4" />
          </button>
          <a
            :href="GITHUB_REPO_URL"
            target="_blank"
            rel="noopener noreferrer"
            class="tg-dock-btn w-8 h-8 rounded-md inline-flex items-center justify-center"
            :title="locale === 'zh' ? '访问 GitHub 仓库' : 'GitHub Repository'"
            :aria-label="locale === 'zh' ? '访问 GitHub 仓库' : 'GitHub Repository'"
          >
            <svg viewBox="0 0 24 24" fill="currentColor" class="w-4 h-4" aria-hidden="true">
              <path
                fill-rule="evenodd"
                clip-rule="evenodd"
                d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z"
              />
            </svg>
          </a>
          <span class="w-px h-4 bg-[var(--tg-border)] mx-1"></span>
          <button
            type="button"
            @click="navigateToSection('profile')"
            class="w-8 h-8 rounded-md inline-flex items-center justify-center border transition-colors cursor-pointer"
            :class="
              activeSection === 'profile'
                ? 'bg-[var(--tg-accent-soft)] text-[var(--tg-accent)] border-[var(--tg-accent)]/35'
                : 'border-transparent tg-dock-btn'
            "
            :title="locale === 'zh' ? '个人中心' : 'Profile'"
            :aria-label="locale === 'zh' ? '个人中心' : 'Profile'"
          >
            <User class="w-4 h-4" />
          </button>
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
        class="flex-1 min-h-0 overflow-y-auto overscroll-contain pt-3.5 sm:pt-5 pb-6 md:pb-8"
      >
        <div class="tg-container">
          <AccountsView />
        </div>
      </div>

      <div
        v-else-if="activeSection === 'logs'"
        class="flex-1 min-h-0 overflow-y-auto overscroll-contain pt-3.5 sm:pt-5 pb-6 md:pb-8"
      >
        <div class="tg-container">
          <LogsView />
        </div>
      </div>

      <div
        v-else-if="activeSection === 'settings'"
        class="flex-1 min-h-0 overflow-y-auto overscroll-contain pt-3.5 sm:pt-5 pb-6 md:pb-8"
      >
        <div class="tg-container">
          <SettingsView />
        </div>
      </div>

      <div
        v-else-if="activeSection === 'profile'"
        class="flex-1 min-h-0 overflow-y-auto overscroll-contain pt-3.5 sm:pt-5 pb-6 md:pb-8"
      >
        <div class="tg-container">
          <ProfileView />
        </div>
      </div>
    </main>

    <!-- ==================== MOBILE FIXED BOTTOM BAR (< md, pinned outside scrollable main) ==================== -->
    <nav
      class="md:hidden shrink-0 z-40 pb-safe bg-[var(--tg-header-bg)] backdrop-blur-md border-t border-[var(--tg-border)]"
      aria-label="Mobile Navigation"
    >
      <div class="h-14 grid grid-cols-4 items-stretch">
        <button
          v-for="item in navItems"
          :key="`m_${item.id}`"
          type="button"
          @click="navigateToSection(item.id)"
          class="relative flex flex-col items-center justify-center gap-0.5 text-[10px] transition-colors"
          :class="
            activeSection === item.id
              ? 'text-[var(--tg-text)] font-medium'
              : 'text-[var(--tg-muted)]'
          "
        >
          <span
            class="w-9 h-6 rounded-md inline-flex items-center justify-center transition-colors"
            :class="activeSection === item.id ? 'bg-[var(--tg-accent-soft)]' : ''"
          >
            <component
              :is="item.icon"
              class="w-[17px] h-[17px] shrink-0"
              :class="activeSection === item.id ? 'text-[var(--tg-accent)]' : 'text-[var(--tg-muted)]'"
            />
          </span>
          <span>{{ item.label }}</span>
          <span
            v-if="item.badge > 0"
            class="absolute top-1 right-4 min-w-[14px] h-[14px] px-1 rounded text-[9px] font-mono tabular-nums font-bold bg-rose-500 text-white inline-flex items-center justify-center"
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
