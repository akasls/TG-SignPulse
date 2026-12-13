<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import {
  LayoutDashboard,
  Users,
  Workflow,
  MessageSquare,
  Terminal,
  Settings,
  UserCircle,
  Github,
  Globe,
  Moon,
  Sun,
  Menu,
  Cpu,
  Search,
  Keyboard,
} from 'lucide-vue-next'
import { useTheme } from '../composables/useTheme'
import { useI18n } from '../composables/useI18n'
import { getRuntimeStatus } from '../lib/api'
import BrandLogo from '../components/BrandLogo.vue'
import CommandPalette from '../components/CommandPalette.vue'
import ShortcutsHelpModal from '../components/ShortcutsHelpModal.vue'
import UserProfileModal from '../components/settings/UserProfileModal.vue'

const route = useRoute()
const { isDark, toggleTheme } = useTheme()
const { toggleLanguage, t, locale } = useI18n()
const isMobileMenuOpen = ref(false)
const showProfileModal = ref(false)
const showCommandPalette = ref(false)
const showShortcutsModal = ref(false)
const rssMb = ref<number | null>(null)
const failedWorkflowsCount = ref(0)
const expiredAccountsCount = ref(0)

const navigation = [
  { id: 'dashboard', name: 'dashboard', icon: LayoutDashboard, labelKey: 'nav.dashboard' },
  { id: 'tasks', name: 'tasks', icon: Workflow, labelKey: 'nav.tasks' },
  { id: 'chat', name: 'chat', icon: MessageSquare, labelKey: 'nav.chat' },
  { id: 'accounts', name: 'accounts', icon: Users, labelKey: 'nav.accounts' },
  { id: 'logs', name: 'logs', icon: Terminal, labelKey: 'nav.logs' },
  { id: 'settings', name: 'settings', icon: Settings, labelKey: 'nav.settings' },
]

const currentTitle = computed(() => {
  const current = navigation.find((n) => n.name === route.name)
  if (!current) return 'TG-SignPulse'
  return t(current.labelKey)
})

const isFullBleedWorkspace = computed(() => route.name === 'tasks' || route.name === 'chat')

const openGithub = () => {
  window.open('https://github.com/akasls/TG-SignPulse', '_blank')
}

const handleNavClick = () => {
  isMobileMenuOpen.value = false
}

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

onMounted(async () => {
  window.addEventListener('keydown', handleGlobalShortcutKey)
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const rt = await getRuntimeStatus(token)
    if (typeof rt?.rss_mb === 'number') rssMb.value = rt.rss_mb
    failedWorkflowsCount.value = Number(rt?.failed_workflows_count || 0)
    expiredAccountsCount.value = Number(rt?.expired_accounts_count || 0)
  } catch {}
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleGlobalShortcutKey)
})
</script>

<template>
  <div class="flex min-h-screen w-full overflow-x-hidden bg-[var(--tg-bg)] text-[var(--tg-text)]">
    <!-- Mobile Menu Overlay -->
    <div
      v-if="isMobileMenuOpen"
      class="fixed inset-0 bg-slate-900/40 dark:bg-black/65 backdrop-blur-[2px] z-40 lg:hidden"
      @click="isMobileMenuOpen = false"
    ></div>

    <!-- Telegram Desktop-Inspired Navigation Rail / Sidebar -->
    <aside
      class="fixed inset-y-0 left-0 z-50 flex flex-col bg-[var(--tg-surface)] border-r border-[var(--tg-border)] transition-transform duration-200 ease-out w-60"
      :class="isMobileMenuOpen ? 'translate-x-0' : '-translate-x-full lg:translate-x-0'"
    >
      <!-- Brand Header -->
      <div class="flex items-center gap-3 h-15 px-4 border-b border-[var(--tg-border)] shrink-0">
        <BrandLogo size="sm" />
        <div class="min-w-0">
          <div class="text-sm font-semibold tracking-tight text-[var(--tg-text)] truncate">TG-SignPulse</div>
          <div class="text-[11px] text-[var(--tg-muted)] truncate">
            {{ locale === 'zh' ? 'Telegram 自动化工作台' : 'Telegram Automation' }}
          </div>
        </div>
      </div>

      <!-- Navigation List -->
      <nav class="flex-1 py-3.5 px-2.5 flex flex-col gap-1 overflow-y-auto custom-scrollbar">
        <router-link
          v-for="nav in navigation"
          :key="nav.id"
          :to="{ name: nav.name }"
          @click="handleNavClick"
          class="flex items-center gap-3 h-10 px-3 rounded-xl text-[13px] font-medium transition-all whitespace-nowrap"
          :class="
            route.name === nav.name
              ? 'bg-[#e5f3fb] dark:bg-[#2b5278]/70 text-[#0077b5] dark:text-[#e8f4ff]'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
          "
        >
          <component
            :is="nav.icon"
            class="w-[18px] h-[18px] shrink-0"
            :stroke-width="route.name === nav.name ? 2 : 1.7"
          />
          <span class="flex-1 truncate">{{ t(nav.labelKey) }}</span>
          <span
            v-if="nav.id === 'tasks' && failedWorkflowsCount > 0"
            class="px-1.5 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-amber-500/15 text-amber-700 dark:text-amber-300"
            :title="locale === 'zh' ? `${failedWorkflowsCount} 条任务最近执行异常` : `${failedWorkflowsCount} failed workflows`"
          >
            {{ failedWorkflowsCount }}
          </span>
          <span
            v-else-if="nav.id === 'accounts' && expiredAccountsCount > 0"
            class="px-1.5 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-rose-500/15 text-rose-600 dark:text-rose-400"
            :title="locale === 'zh' ? `${expiredAccountsCount} 个账号需要重新登录` : `${expiredAccountsCount} expired accounts`"
          >
            {{ expiredAccountsCount }}
          </span>
        </router-link>
      </nav>

      <!-- Bottom Compact Status + Account Center -->
      <div class="p-2.5 border-t border-[var(--tg-border)] space-y-1.5">
        <div
          v-if="rssMb !== null"
          class="flex items-center justify-between px-3 py-1.5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[11px] font-mono text-[var(--tg-muted)]"
        >
          <span class="inline-flex items-center gap-1.5">
            <Cpu class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
            <span>RAM</span>
          </span>
          <span class="text-[var(--tg-text)] font-medium">{{ rssMb }} MB</span>
        </div>
        <button
          type="button"
          @click="showProfileModal = true; isMobileMenuOpen = false"
          class="flex items-center gap-3 w-full h-10 px-3 rounded-xl text-[13px] font-medium text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors whitespace-nowrap"
        >
          <UserCircle class="w-[18px] h-[18px] shrink-0" stroke-width="1.7" />
          <span>{{ t('nav.profile') }}</span>
        </button>
      </div>
    </aside>

    <!-- Main Workspace Column -->
    <main class="flex-1 w-full pl-0 lg:pl-60 flex flex-col min-h-screen max-w-[100vw]">
      <header class="h-14 flex items-center justify-between px-4 lg:px-6 shrink-0 border-b border-[var(--tg-border)] bg-[var(--tg-surface)]/85 backdrop-blur-md sticky top-0 z-30">
        <div class="flex items-center gap-2.5 min-w-0">
          <button
            type="button"
            @click="isMobileMenuOpen = true"
            class="lg:hidden w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
            :aria-label="locale === 'zh' ? '打开导航菜单' : 'Open navigation menu'"
          >
            <Menu class="w-5 h-5" />
          </button>
          <h1 class="text-[15px] font-semibold text-[var(--tg-text)] tracking-tight truncate">
            {{ currentTitle }}
          </h1>
        </div>

        <div class="flex items-center gap-1.5">
          <button
            type="button"
            @click="showCommandPalette = true"
            class="h-8 px-2.5 rounded-full flex items-center gap-2 text-xs text-[var(--tg-muted)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[#0088cc] hover:text-[var(--tg-text)] transition-colors"
            :title="locale === 'zh' ? '全局快捷命令面板 (Ctrl+K)' : 'Command Palette (Ctrl+K)'"
            :aria-label="locale === 'zh' ? '全局快捷命令面板' : 'Open Command Palette'"
          >
            <Search class="w-3.5 h-3.5" />
            <span class="hidden sm:inline">{{ locale === 'zh' ? '快捷跳转...' : 'Jump to...' }}</span>
            <kbd class="hidden md:inline px-1.5 py-0.5 rounded-md text-[10px] font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)]">Ctrl K</kbd>
          </button>
          <button
            type="button"
            @click="showShortcutsModal = true"
            class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
            :title="locale === 'zh' ? '键盘快捷键指南 (?)' : 'Keyboard Shortcuts (?)'"
            :aria-label="locale === 'zh' ? '键盘快捷键指南' : 'Keyboard Shortcuts'"
          >
            <Keyboard class="w-4 h-4" />
          </button>
          <button
            type="button"
            @click="openGithub"
            class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
            title="GitHub"
            aria-label="GitHub"
          >
            <Github class="w-4 h-4" />
          </button>
          <button
            type="button"
            @click="toggleLanguage"
            class="h-8 px-2.5 rounded-xl flex items-center gap-1 text-xs font-medium text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
            :title="locale === 'zh' ? '切换语言' : 'Change Language'"
            :aria-label="locale === 'zh' ? '切换语言' : 'Change Language'"
          >
            <Globe class="w-3.5 h-3.5" />
            <span class="hidden sm:inline font-mono uppercase">{{ locale }}</span>
          </button>
          <button
            type="button"
            @click="toggleTheme"
            class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
            :title="locale === 'zh' ? '切换明暗主题' : 'Toggle Theme'"
            :aria-label="locale === 'zh' ? '切换明暗主题' : 'Toggle Theme'"
          >
            <Moon v-if="!isDark" class="w-4 h-4" />
            <Sun v-else class="w-4 h-4" />
          </button>
        </div>
      </header>

      <div
        class="flex-1 overflow-x-hidden"
        :class="isFullBleedWorkspace ? 'p-3 lg:p-4' : 'px-4 lg:px-6 py-5 pb-12'"
      >
        <router-view v-slot="{ Component }">
          <transition name="fade" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </div>

      <UserProfileModal :isOpen="showProfileModal" @close="showProfileModal = false" />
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
    </main>
  </div>
</template>

<style>
::view-transition-old(root),
::view-transition-new(root) {
  animation: none;
  mix-blend-mode: normal;
}
</style>
<style scoped>
.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.16s ease;
}
.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}
</style>
