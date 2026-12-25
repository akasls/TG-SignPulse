<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Workflow,
  Users,
  Settings,
  ScrollText,
  Sun,
  Moon,
  User,
  Languages,
  Search,
} from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'
import { useTheme } from '../composables/useTheme'
import { getRuntimeStatus } from '../lib/api'
import { subscribeWorkflowEvents, type WorkflowStatusEvent } from '../lib/events'
import BrandLogo from '../components/BrandLogo.vue'
import Tasks from './Tasks.vue'
import AsyncChunkFallback from '../components/AsyncChunkFallback.vue'

const CommandPalette = defineAsyncComponent(() => import('../components/CommandPalette.vue'))
const ShortcutsHelpModal = defineAsyncComponent(() => import('../components/ShortcutsHelpModal.vue'))

const sectionLoaders: Record<string, () => Promise<any>> = {
  accounts: () => import('./Accounts.vue'),
  settings: () => import('./Settings.vue'),
  logs: () => import('./Logs.vue'),
  profile: () => import('./Profile.vue'),
}
const prefetchedSections = new Set<string>()
const prefetchSection = (section: string) => {
  if (prefetchedSections.has(section)) return
  const loader = sectionLoaders[section]
  if (!loader) return
  prefetchedSections.add(section)
  loader().catch(() => {
    prefetchedSections.delete(section)
  })
}

const AccountsView = defineAsyncComponent({
  loader: sectionLoaders.accounts,
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})
const SettingsView = defineAsyncComponent({
  loader: sectionLoaders.settings,
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})
const LogsView = defineAsyncComponent({
  loader: sectionLoaders.logs,
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})
const ProfileView = defineAsyncComponent({
  loader: sectionLoaders.profile,
  loadingComponent: AsyncChunkFallback,
  delay: 120,
})

const route = useRoute()
const router = useRouter()
const { locale, toggleLocale } = useI18n()
const { isDark, toggleTheme } = useTheme()

const GITHUB_REPO_URL = 'https://github.com/akasls/TG-SignPulse'

const showCommandPalette = ref(false)
const showShortcutsModal = ref(false)
const expiredAccountsCount = ref(0)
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
    title: locale.value === 'zh' ? 'Telegram 账号与会话管理' : 'Telegram accounts & sessions',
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
    }
  } catch {}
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

const stopRuntimePoll = () => {
  if (runtimePollTimer) {
    clearTimeout(runtimePollTimer)
    runtimePollTimer = null
  }
}

const handleVisibilityChange = () => {
  if (document.visibilityState === 'visible') {
    refreshRuntimeCounts(false).finally(() => {
      scheduleNextRuntimePoll()
    })
  } else {
    stopRuntimePoll()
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
let unsubscribeWorkflowSse: (() => void) | null = null
let runtimeSseConnected = false

const handleWorkflowSseEvent = (evt: WorkflowStatusEvent) => {
  if (evt.state === 'finished' || evt.state === 'cancelled') {
    refreshRuntimeCounts(false)
  }
}

const scheduleNextRuntimePoll = () => {
  if (unmounted) return
  stopRuntimePoll()
  if (document.visibilityState !== 'visible') return
  const delayMs = runtimeSseConnected ? 60_000 : 25_000
  runtimePollTimer = setTimeout(async () => {
    runtimePollTimer = null
    if (unmounted || document.visibilityState !== 'visible') return
    await refreshRuntimeCounts(false)
    scheduleNextRuntimePoll()
  }, delayMs)
}

onMounted(() => {
  unmounted = false
  window.addEventListener('keydown', handleGlobalShortcutKey)
  window.addEventListener('tg-accounts-updated', handleAccountsUpdatedEvent)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  const token = getAuthToken()
  if (token) {
    unsubscribeWorkflowSse = subscribeWorkflowEvents(
      token,
      handleWorkflowSseEvent,
      (connected) => {
        runtimeSseConnected = connected
      },
    )
  }
  refreshRuntimeCounts(true).finally(() => {
    scheduleNextRuntimePoll()
  })
})

onUnmounted(() => {
  unmounted = true
  if (unsubscribeWorkflowSse) {
    unsubscribeWorkflowSse()
    unsubscribeWorkflowSse = null
  }
  window.removeEventListener('keydown', handleGlobalShortcutKey)
  window.removeEventListener('tg-accounts-updated', handleAccountsUpdatedEvent)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  stopRuntimePoll()
})
</script>

<template>
  <div class="relative flex flex-col h-[100dvh] w-full overflow-hidden tg-starry-bg text-[var(--tg-text)]">
    <!-- ==================== UNIFIED TOP HEADER (Desktop & Mobile) ==================== -->
    <header
      class="shrink-0 h-12 bg-[var(--tg-header-bg)] border-b border-[var(--tg-border)] z-30"
    >
      <div class="tg-container h-full flex items-center justify-between gap-2 sm:gap-3">
        <div class="flex items-center gap-4 md:gap-5 min-w-0 h-full">
          <button
            type="button"
            @click="navigateToSection('tasks')"
            class="flex items-center gap-2.5 shrink-0 group cursor-pointer"
          >
            <BrandLogo size="sm" />
            <span class="text-[14px] font-semibold tracking-[-0.025em] text-[var(--tg-text)] select-none">
              TG-SignPulse
            </span>
          </button>

          <span class="hidden md:block w-px h-4 bg-[var(--tg-border)] shrink-0"></span>

          <!-- Desktop Top Navigation: Crisp flush bottom-indicator tabs -->
          <nav class="hidden md:flex items-center gap-1 h-full" :aria-label="locale === 'zh' ? '主导航' : 'Main Navigation'">
            <button
              v-for="item in navItems"
              :key="item.id"
              type="button"
              :title="(item as any).title || item.label"
              @mouseenter="prefetchSection(item.id)"
              @focus="prefetchSection(item.id)"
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
                class="absolute bottom-0 inset-x-2 h-[2px] bg-[var(--tg-accent)]"
              ></span>
            </button>
          </nav>
        </div>

        <!-- Top-Right Utility Icons: Command Palette Trigger + Language + Theme + GitHub + Profile -->
        <div class="flex items-center gap-1 sm:gap-1.5 shrink-0">
          <button
            type="button"
            @click="showCommandPalette = true"
            class="hidden sm:inline-flex items-center gap-2 h-7.5 pl-2.5 pr-1.5 rounded bg-[var(--tg-bg)] hover:bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[var(--tg-border-strong)] text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] transition-colors cursor-pointer"
            :title="locale === 'zh' ? '全局命令与快速跳转 (Ctrl+K)' : 'Command Palette (Ctrl+K)'"
          >
            <Search class="w-3.5 h-3.5 shrink-0" />
            <span class="hidden lg:inline whitespace-nowrap">{{ locale === 'zh' ? '搜索或跳转...' : 'Search...' }}</span>
            <kbd class="tg-kbd">Ctrl K</kbd>
          </button>
          <button
            type="button"
            @click="showCommandPalette = true"
            class="sm:hidden tg-dock-btn w-8 h-8 rounded inline-flex items-center justify-center cursor-pointer"
            :aria-label="locale === 'zh' ? '打开命令面板' : 'Open command palette'"
          >
            <Search class="w-4 h-4" />
          </button>
          <span class="hidden sm:block w-px h-4 bg-[var(--tg-border)] mx-0.5"></span>
          <button
            type="button"
            @click="toggleLocale"
            class="tg-dock-btn h-8 px-2 rounded inline-flex items-center justify-center gap-1 cursor-pointer"
            :title="locale === 'zh' ? 'Switch to English' : '切换为中文'"
            :aria-label="locale === 'zh' ? 'Switch to English' : '切换为中文'"
          >
            <Languages class="w-4 h-4 shrink-0" />
            <span class="text-[11px] font-mono font-medium leading-none">{{ locale === 'zh' ? '中' : 'EN' }}</span>
          </button>
          <button
            type="button"
            @click="toggleTheme"
            class="tg-dock-btn w-8 h-8 rounded inline-flex items-center justify-center cursor-pointer"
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
            class="hidden sm:inline-flex tg-dock-btn w-8 h-8 rounded items-center justify-center"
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
          <span class="hidden sm:block w-px h-4 bg-[var(--tg-border)] mx-1"></span>
          <button
            type="button"
            @mouseenter="prefetchSection('profile')"
            @focus="prefetchSection('profile')"
            @click="navigateToSection('profile')"
            class="w-8 h-8 rounded inline-flex items-center justify-center border transition-colors cursor-pointer"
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
        class="flex-1 min-h-0 overflow-y-auto overscroll-contain tg-page-scroll pt-2.5 sm:pt-3.5 pb-4 sm:pb-6"
      >
        <div class="tg-container">
          <AccountsView />
        </div>
      </div>

      <div
        v-else-if="activeSection === 'logs'"
        class="flex-1 min-h-0 overflow-y-auto overscroll-contain tg-page-scroll pt-2.5 sm:pt-3.5 pb-4 sm:pb-6"
      >
        <div class="tg-container">
          <LogsView />
        </div>
      </div>

      <div
        v-else-if="activeSection === 'settings'"
        class="flex-1 min-h-0 overflow-y-auto overscroll-contain tg-page-scroll pt-2.5 sm:pt-3.5 pb-4 sm:pb-6"
      >
        <div class="tg-container">
          <SettingsView />
        </div>
      </div>

      <div
        v-else-if="activeSection === 'profile'"
        class="flex-1 min-h-0 overflow-y-auto overscroll-contain tg-page-scroll pt-2.5 sm:pt-3.5 pb-4 sm:pb-6"
      >
        <div class="tg-container">
          <ProfileView />
        </div>
      </div>
    </main>

    <!-- ==================== MOBILE FIXED BOTTOM BAR (< md, matches desktop indicator tab style) ==================== -->
    <nav
      class="md:hidden shrink-0 z-40 pb-safe bg-[var(--tg-header-bg)] border-t border-[var(--tg-border)]"
      :aria-label="locale === 'zh' ? '移动端导航' : 'Mobile Navigation'"
    >
      <div class="h-14 grid grid-cols-4 items-stretch">
        <button
          v-for="item in navItems"
          :key="`m_${item.id}`"
          type="button"
          @click="navigateToSection(item.id)"
          class="relative flex flex-col items-center justify-center gap-1 text-[11px] transition-colors cursor-pointer"
          :class="
            activeSection === item.id
              ? 'text-[var(--tg-text)] font-medium'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] font-normal'
          "
        >
          <span
            v-if="activeSection === item.id"
            class="absolute top-0 inset-x-3 h-[2px] bg-[var(--tg-accent)]"
          ></span>
          <span class="relative inline-flex items-center justify-center">
            <component
              :is="item.icon"
              class="w-4 h-4 shrink-0 transition-colors"
              :class="activeSection === item.id ? 'text-[var(--tg-accent)]' : 'text-[var(--tg-muted)]'"
            />
            <span
              v-if="item.badge > 0"
              class="absolute -top-1.5 -right-2.5 min-w-[14px] h-[14px] px-1 rounded text-[9px] font-mono tabular-nums font-semibold bg-rose-500 text-white inline-flex items-center justify-center"
            >
              {{ item.badge > 9 ? '9+' : item.badge }}
            </span>
          </span>
          <span>{{ item.label }}</span>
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
