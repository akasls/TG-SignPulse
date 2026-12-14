<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  CheckCircle2,
  MessageSquare,
  Users,
  Settings,
  UserCircle,
  Moon,
  Sun,
  Zap,
} from 'lucide-vue-next'
import { useTheme } from '../composables/useTheme'
import { useI18n } from '../composables/useI18n'
import { getRuntimeStatus } from '../lib/api'
import CommandPalette from '../components/CommandPalette.vue'
import ShortcutsHelpModal from '../components/ShortcutsHelpModal.vue'
import UserProfileModal from '../components/settings/UserProfileModal.vue'

const route = useRoute()
const router = useRouter()
const { isDark, toggleTheme } = useTheme()
const { t, locale } = useI18n()

const showProfileModal = ref(false)
const showCommandPalette = ref(false)
const showShortcutsModal = ref(false)

const failedWorkflowsCount = ref(0)
const expiredAccountsCount = ref(0)

// Exact Scheme 2 menu order requested: 签到 -> 聊天 -> 账号 (Settings pinned at bottom-left)
const primaryNav = [
  { id: 'tasks', name: 'tasks', icon: CheckCircle2, shortZh: '签到', shortEn: 'Tasks', labelKey: 'nav.tasks' },
  { id: 'chat', name: 'chat', icon: MessageSquare, shortZh: '聊天', shortEn: 'Chat', labelKey: 'nav.chat' },
  { id: 'accounts', name: 'accounts', icon: Users, shortZh: '账号', shortEn: 'Accs', labelKey: 'nav.accounts' },
]

const mobileNav = [
  ...primaryNav,
  { id: 'settings', name: 'settings', icon: Settings, shortZh: '设置', shortEn: 'Settings', labelKey: 'nav.settings' },
]

const isFullBleedWorkspace = computed(() => route.name === 'tasks' || route.name === 'chat')

const currentPageTitle = computed(() => {
  const cur = mobileNav.find((n) => n.name === route.name)
  if (cur) return locale.value === 'zh' ? cur.shortZh : cur.shortEn
  if (route.name === 'logs') return locale.value === 'zh' ? '执行日志' : 'Logs'
  if (route.name === 'dashboard') return locale.value === 'zh' ? '概览' : 'Dashboard'
  return 'TG-SignPulse'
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

onMounted(async () => {
  window.addEventListener('keydown', handleGlobalShortcutKey)
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const rt = await getRuntimeStatus(token).catch(() => null)
    if (rt) {
      failedWorkflowsCount.value = Number(rt.failed_workflows_count || 0)
      expiredAccountsCount.value = Number(rt.expired_accounts_count || 0)
    }
  } catch {}
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleGlobalShortcutKey)
})
</script>

<template>
  <div class="flex h-screen w-screen overflow-hidden bg-[var(--tg-bg)] text-[var(--tg-text)]">
    <!-- ==================== SCHEME 2: ULTRA-CLEAN 60px LEFT RAIL (>= md) ==================== -->
    <aside
      class="hidden md:flex flex-col items-center w-[60px] shrink-0 py-3 bg-[#17212b] dark:bg-[#0b1017] text-[#8ba0b5] border-r border-white/10 z-40 select-none"
    >
      <!-- Compact Brand Logo -->
      <button
        type="button"
        @click="router.push({ name: 'tasks' })"
        title="TG-SignPulse"
        aria-label="TG-SignPulse"
        class="w-9 h-9 rounded-xl bg-[#0088cc] hover:bg-[#0077b5] text-white flex items-center justify-center mb-3 transition-colors shadow-sm"
      >
        <Zap class="w-[18px] h-[18px]" :stroke-width="2.1" />
      </button>

      <!-- Primary Nav: 签到 -> 聊天 -> 账号 -->
      <nav class="flex flex-col items-center gap-1.5 w-full px-1.5">
        <router-link
          v-for="nav in primaryNav"
          :key="nav.id"
          :to="{ name: nav.name }"
          :title="t(nav.labelKey)"
          class="relative w-full h-11 rounded-xl flex flex-col items-center justify-center gap-0.5 transition-all"
          :class="
            route.name === nav.name
              ? 'bg-[#38a3f1]/20 text-[#7dd3fc]'
              : 'text-[#8ba0b5] hover:text-white hover:bg-white/8'
          "
        >
          <component
            :is="nav.icon"
            class="w-[18px] h-[18px] shrink-0"
            :stroke-width="route.name === nav.name ? 2.1 : 1.75"
          />
          <span class="text-[10px] leading-none font-medium">
            {{ locale === 'zh' ? nav.shortZh : nav.shortEn }}
          </span>

          <span
            v-if="nav.id === 'tasks' && failedWorkflowsCount > 0"
            class="absolute top-1 right-1 min-w-[14px] h-[14px] px-1 rounded-full text-[9px] font-mono font-bold bg-amber-500 text-white flex items-center justify-center"
            :title="locale === 'zh' ? `${failedWorkflowsCount} 条任务异常` : `${failedWorkflowsCount} failed`"
          >
            {{ failedWorkflowsCount > 9 ? '9+' : failedWorkflowsCount }}
          </span>
          <span
            v-else-if="nav.id === 'accounts' && expiredAccountsCount > 0"
            class="absolute top-1 right-1 min-w-[14px] h-[14px] px-1 rounded-full text-[9px] font-mono font-bold bg-rose-500 text-white flex items-center justify-center"
            :title="locale === 'zh' ? `${expiredAccountsCount} 个账号需重新登录` : `${expiredAccountsCount} expired`"
          >
            {{ expiredAccountsCount > 9 ? '9+' : expiredAccountsCount }}
          </span>
        </router-link>
      </nav>

      <div class="flex-1"></div>

      <!-- Bottom-Left: 设置 + Minimal Theme / Profile -->
      <div class="flex flex-col items-center gap-1.5 w-full px-1.5">
        <router-link
          :to="{ name: 'settings' }"
          :title="t('nav.settings')"
          class="w-full h-11 rounded-xl flex flex-col items-center justify-center gap-0.5 transition-all"
          :class="
            route.name === 'settings'
              ? 'bg-[#38a3f1]/20 text-[#7dd3fc]'
              : 'text-[#8ba0b5] hover:text-white hover:bg-white/8'
          "
        >
          <Settings class="w-[18px] h-[18px] shrink-0" :stroke-width="route.name === 'settings' ? 2.1 : 1.75" />
          <span class="text-[10px] leading-none font-medium">{{ locale === 'zh' ? '设置' : 'Prefs' }}</span>
        </router-link>

        <div class="w-6 h-px bg-white/10 my-0.5"></div>

        <button
          type="button"
          @click="toggleTheme"
          class="w-9 h-8 rounded-xl flex items-center justify-center text-[#8ba0b5] hover:text-white hover:bg-white/10 transition-colors"
          :title="isDark ? (locale === 'zh' ? '切换浅色模式' : 'Light Mode') : (locale === 'zh' ? '切换夜间模式' : 'Dark Mode')"
          :aria-label="locale === 'zh' ? '切换明暗主题' : 'Toggle Theme'"
        >
          <Sun v-if="isDark" class="w-4 h-4" />
          <Moon v-else class="w-4 h-4" />
        </button>

        <button
          type="button"
          @click="showProfileModal = true"
          class="w-9 h-8 rounded-xl flex items-center justify-center text-[#8ba0b5] hover:text-white hover:bg-white/10 transition-colors"
          :title="t('nav.profile')"
          :aria-label="t('nav.profile')"
        >
          <UserCircle class="w-4 h-4" />
        </button>
      </div>
    </aside>

    <!-- ==================== MAIN FULL-VIEWPORT STAGE ==================== -->
    <main class="flex-1 min-w-0 h-full flex flex-col overflow-hidden">
      <!-- Slim Mobile-Only Top Bar (< md) -->
      <header class="md:hidden h-12 px-3.5 flex items-center justify-between border-b border-[var(--tg-border)] bg-[var(--tg-surface)] shrink-0">
        <div class="flex items-center gap-2 min-w-0">
          <span class="w-6 h-6 rounded-lg bg-[#0088cc] text-white flex items-center justify-center shrink-0">
            <Zap class="w-3.5 h-3.5" />
          </span>
          <span class="text-sm font-semibold text-[var(--tg-text)] truncate">{{ currentPageTitle }}</span>
        </div>
        <div class="flex items-center gap-1">
          <button
            type="button"
            @click="toggleTheme"
            class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
            :aria-label="locale === 'zh' ? '切换主题' : 'Toggle Theme'"
          >
            <Sun v-if="isDark" class="w-4 h-4" />
            <Moon v-else class="w-4 h-4" />
          </button>
          <button
            type="button"
            @click="showProfileModal = true"
            class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
            :aria-label="t('nav.profile')"
          >
            <UserCircle class="w-4 h-4" />
          </button>
        </div>
      </header>

      <!-- Route Content Area -->
      <div
        class="flex-1 min-h-0 min-w-0"
        :class="isFullBleedWorkspace ? 'overflow-hidden' : 'overflow-y-auto px-4 sm:px-6 lg:px-8 py-5 pb-20 md:pb-8'"
      >
        <router-view v-slot="{ Component }">
          <transition name="fade" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </div>

      <!-- Mobile Bottom 4-Tab Bar (< md): 签到 / 聊天 / 账号 / 设置 -->
      <nav class="md:hidden h-14 px-2 border-t border-[var(--tg-border)] bg-[var(--tg-surface)] grid grid-cols-4 shrink-0 z-30">
        <router-link
          v-for="nav in mobileNav"
          :key="`m_${nav.id}`"
          :to="{ name: nav.name }"
          class="flex flex-col items-center justify-center gap-0.5 text-[10px] font-medium transition-colors"
          :class="route.name === nav.name ? 'text-[#0088cc] dark:text-[#5eb5f7]' : 'text-[var(--tg-muted)]'"
        >
          <component :is="nav.icon" class="w-[18px] h-[18px]" :stroke-width="route.name === nav.name ? 2.1 : 1.75" />
          <span>{{ locale === 'zh' ? nav.shortZh : nav.shortEn }}</span>
        </router-link>
      </nav>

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
  transition: opacity 0.14s ease;
}
.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}
</style>
