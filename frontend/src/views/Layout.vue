<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  LayoutDashboard,
  Users,
  Zap,
  MessageSquare,
  ScrollText,
  Settings,
  UserCircle,
  Globe,
  Moon,
  Sun,
  Search,
  Keyboard,
  Plus,
  Check,
  Cpu,
} from 'lucide-vue-next'
import { useTheme } from '../composables/useTheme'
import { useI18n } from '../composables/useI18n'
import { getRuntimeStatus, listAccounts, type AccountInfo } from '../lib/api'
import CommandPalette from '../components/CommandPalette.vue'
import ShortcutsHelpModal from '../components/ShortcutsHelpModal.vue'
import UserProfileModal from '../components/settings/UserProfileModal.vue'

const route = useRoute()
const router = useRouter()
const { isDark, toggleTheme } = useTheme()
const { toggleLanguage, t, locale } = useI18n()

const showProfileModal = ref(false)
const showCommandPalette = ref(false)
const showShortcutsModal = ref(false)
const showAccountMenu = ref(false)
const accountMenuRef = ref<HTMLElement | null>(null)

const rssMb = ref<number | null>(null)
const failedWorkflowsCount = ref(0)
const expiredAccountsCount = ref(0)
const accounts = ref<AccountInfo[]>([])

const activeAccountName = computed(() => {
  const qAcc = typeof route.query.account === 'string' ? route.query.account : ''
  if (qAcc && accounts.value.some((a) => a.name === qAcc)) return qAcc
  return accounts.value[0]?.name || ''
})

const activeAccountInitial = computed(() => {
  const name = activeAccountName.value.trim()
  if (!name) return ''
  return name.slice(0, 1).toUpperCase()
})

const navigation = [
  { id: 'chat', name: 'chat', icon: MessageSquare, shortZh: '对话', shortEn: 'Chat', labelKey: 'nav.chat' },
  { id: 'tasks', name: 'tasks', icon: Zap, shortZh: '任务', shortEn: 'Tasks', labelKey: 'nav.tasks' },
  { id: 'dashboard', name: 'dashboard', icon: LayoutDashboard, shortZh: '概览', shortEn: 'Home', labelKey: 'nav.dashboard' },
  { id: 'accounts', name: 'accounts', icon: Users, shortZh: '账号', shortEn: 'Accs', labelKey: 'nav.accounts' },
  { id: 'logs', name: 'logs', icon: ScrollText, shortZh: '账本', shortEn: 'Logs', labelKey: 'nav.logs' },
  { id: 'settings', name: 'settings', icon: Settings, shortZh: '设置', shortEn: 'Prefs', labelKey: 'nav.settings' },
]

const isFullBleedWorkspace = computed(() => route.name === 'tasks' || route.name === 'chat')

const currentPageTitle = computed(() => {
  const cur = navigation.find((n) => n.name === route.name)
  return cur ? t(cur.labelKey) : 'TG-SignPulse'
})

const switchAccountToChat = (accountName: string) => {
  showAccountMenu.value = false
  router.push({ name: 'chat', query: { account: accountName } })
}

const handleDocumentClick = (e: MouseEvent) => {
  if (!showAccountMenu.value) return
  if (e.target instanceof Node && accountMenuRef.value?.contains(e.target)) return
  showAccountMenu.value = false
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
  document.addEventListener('mousedown', handleDocumentClick)
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const [rt, accRes] = await Promise.all([
      getRuntimeStatus(token).catch(() => null),
      listAccounts(token).catch(() => null),
    ])
    if (rt) {
      if (typeof rt.rss_mb === 'number') rssMb.value = rt.rss_mb
      failedWorkflowsCount.value = Number(rt.failed_workflows_count || 0)
      expiredAccountsCount.value = Number(rt.expired_accounts_count || 0)
    }
    if (accRes && Array.isArray(accRes.accounts)) {
      accounts.value = accRes.accounts
    }
  } catch {}
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleGlobalShortcutKey)
  document.removeEventListener('mousedown', handleDocumentClick)
})
</script>

<template>
  <div class="flex h-screen w-screen overflow-hidden bg-[var(--tg-bg)] text-[var(--tg-text)]">
    <!-- ==================== SCHEME A: TELEGRAM DESKTOP 68px SLIM ICON RAIL (>= md) ==================== -->
    <aside
      class="hidden md:flex flex-col items-center w-[68px] shrink-0 py-3 gap-1.5 bg-[#17212b] dark:bg-[#0b121b] text-[#9eb2c7] border-r border-white/10 z-40 select-none"
    >
      <!-- Top Account Switcher Avatar -->
      <div ref="accountMenuRef" class="relative mb-1">
        <button
          type="button"
          @click="showAccountMenu = !showAccountMenu"
          :title="activeAccountName ? `${locale === 'zh' ? '切换账号：' : 'Switch Account: '}${activeAccountName}` : (locale === 'zh' ? '切换 / 添加 Telegram 账号' : 'Switch / Add Account')"
          :aria-label="locale === 'zh' ? '切换账号' : 'Switch account'"
          class="w-10 h-10 rounded-full flex items-center justify-center bg-[#2AABEE] text-white font-semibold text-xs ring-2 ring-white/15 hover:ring-[#5eb5f7] transition-all relative"
        >
          <span v-if="activeAccountInitial">{{ activeAccountInitial }}</span>
          <Users v-else class="w-4 h-4" />
          <span
            class="w-2.5 h-2.5 rounded-full border-2 border-[#17212b] dark:border-[#0b121b] absolute -bottom-0.5 -right-0.5"
            :class="accounts.length > 0 ? 'bg-emerald-400' : 'bg-slate-400'"
          ></span>
        </button>

        <!-- Account Switcher Popover -->
        <Transition
          enter-active-class="transition duration-120 ease-out"
          enter-from-class="opacity-0 scale-95"
          enter-to-class="opacity-100 scale-100"
          leave-active-class="transition duration-90 ease-in"
          leave-from-class="opacity-100 scale-100"
          leave-to-class="opacity-0 scale-95"
        >
          <div
            v-if="showAccountMenu"
            class="absolute left-[62px] top-0 w-56 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-2xl p-1.5 z-50 text-[var(--tg-text)]"
          >
            <div class="px-2.5 py-1.5 text-[11px] font-semibold text-[var(--tg-muted)] flex items-center justify-between">
              <span>{{ locale === 'zh' ? 'Telegram 账号' : 'Telegram Accounts' }}</span>
              <span class="font-mono text-[10px]">{{ accounts.length }}</span>
            </div>
            <div v-if="accounts.length === 0" class="px-2.5 py-3 text-xs text-[var(--tg-muted)] text-center">
              {{ locale === 'zh' ? '暂未登录账号' : 'No accounts yet' }}
            </div>
            <div v-else class="max-h-56 overflow-y-auto space-y-0.5">
              <button
                v-for="acc in accounts"
                :key="acc.name"
                type="button"
                @click="switchAccountToChat(acc.name)"
                class="w-full px-2.5 py-2 rounded-xl flex items-center gap-2 text-xs text-left transition-colors hover:bg-[var(--tg-subtle)]"
                :class="acc.name === activeAccountName ? 'bg-[#e5f3fb]/80 dark:bg-[#2b5278]/50 text-[#0077b5] dark:text-[#7dd3fc] font-medium' : ''"
              >
                <span class="w-6 h-6 rounded-full bg-[#2AABEE]/15 text-[#0088cc] dark:text-[#5eb5f7] font-mono font-semibold text-[10px] flex items-center justify-center shrink-0">
                  {{ acc.name.slice(0, 1).toUpperCase() }}
                </span>
                <span class="flex-1 truncate font-mono">{{ acc.name }}</span>
                <Check v-if="acc.name === activeAccountName" class="w-3.5 h-3.5 shrink-0" />
              </button>
            </div>
            <div class="mt-1 pt-1 border-t border-[var(--tg-border)]">
              <button
                type="button"
                @click="showAccountMenu = false; router.push({ name: 'accounts' })"
                class="w-full px-2.5 py-2 rounded-xl flex items-center gap-2 text-xs font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:bg-[var(--tg-subtle)] transition-colors"
              >
                <Plus class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '管理 / 添加账号' : 'Manage Accounts' }}</span>
              </button>
            </div>
          </div>
        </Transition>
      </div>

      <div class="w-7 h-px bg-white/10 my-0.5"></div>

      <!-- Primary Workspace Rail Channels -->
      <nav class="flex-1 flex flex-col items-center gap-1 w-full px-1.5 overflow-y-auto no-scrollbar">
        <router-link
          v-for="nav in navigation"
          :key="nav.id"
          :to="{ name: nav.name }"
          :title="t(nav.labelKey)"
          class="relative w-full py-2 rounded-xl flex flex-col items-center justify-center gap-1 transition-all"
          :class="
            route.name === nav.name
              ? 'bg-[#2AABEE]/22 text-[#7dd3fc]'
              : 'text-[#8da2b8] hover:text-white hover:bg-white/8'
          "
        >
          <component
            :is="nav.icon"
            class="w-[19px] h-[19px] shrink-0"
            :stroke-width="route.name === nav.name ? 2.1 : 1.75"
          />
          <span class="text-[10px] leading-none font-medium">
            {{ locale === 'zh' ? nav.shortZh : nav.shortEn }}
          </span>

          <!-- Compact Counter Badges -->
          <span
            v-if="nav.id === 'tasks' && failedWorkflowsCount > 0"
            class="absolute top-1 right-1.5 min-w-[15px] h-[15px] px-1 rounded-full text-[9px] font-mono font-bold bg-amber-500 text-white flex items-center justify-center"
            :title="locale === 'zh' ? `${failedWorkflowsCount} 条任务异常` : `${failedWorkflowsCount} failed`"
          >
            {{ failedWorkflowsCount > 9 ? '9+' : failedWorkflowsCount }}
          </span>
          <span
            v-else-if="nav.id === 'accounts' && expiredAccountsCount > 0"
            class="absolute top-1 right-1.5 min-w-[15px] h-[15px] px-1 rounded-full text-[9px] font-mono font-bold bg-rose-500 text-white flex items-center justify-center"
            :title="locale === 'zh' ? `${expiredAccountsCount} 个账号需重新登录` : `${expiredAccountsCount} expired`"
          >
            {{ expiredAccountsCount > 9 ? '9+' : expiredAccountsCount }}
          </span>
        </router-link>
      </nav>

      <!-- Bottom Compact Utility Icons (100% Lucide SVG, Zero Emoji) -->
      <div class="flex flex-col items-center gap-1 w-full px-1.5 pt-2 border-t border-white/10">
        <button
          type="button"
          @click="showCommandPalette = true"
          class="w-10 h-8 rounded-xl flex items-center justify-center text-[#8da2b8] hover:text-white hover:bg-white/10 transition-colors"
          :title="locale === 'zh' ? '快捷命令面板 (Ctrl+K)' : 'Command Palette (Ctrl+K)'"
          :aria-label="locale === 'zh' ? '快捷命令面板' : 'Command Palette'"
        >
          <Search class="w-4 h-4" />
        </button>
        <button
          type="button"
          @click="toggleTheme"
          class="w-10 h-8 rounded-xl flex items-center justify-center text-[#8da2b8] hover:text-white hover:bg-white/10 transition-colors"
          :title="isDark ? (locale === 'zh' ? '切换浅色模式' : 'Light Mode') : (locale === 'zh' ? '切换夜间模式' : 'Dark Mode')"
          :aria-label="locale === 'zh' ? '切换明暗主题' : 'Toggle Theme'"
        >
          <Sun v-if="isDark" class="w-4 h-4" />
          <Moon v-else class="w-4 h-4" />
        </button>
        <button
          type="button"
          @click="toggleLanguage"
          class="w-10 h-8 rounded-xl flex items-center justify-center text-[#8da2b8] hover:text-white hover:bg-white/10 transition-colors"
          :title="locale === 'zh' ? 'Switch to English' : '切换为中文'"
          :aria-label="locale === 'zh' ? '切换语言' : 'Change Language'"
        >
          <Globe class="w-4 h-4" />
        </button>
        <button
          type="button"
          @click="showShortcutsModal = true"
          class="w-10 h-8 rounded-xl flex items-center justify-center text-[#8da2b8] hover:text-white hover:bg-white/10 transition-colors"
          :title="locale === 'zh' ? '快捷键指南 (?)' : 'Keyboard Shortcuts (?)'"
          :aria-label="locale === 'zh' ? '快捷键指南' : 'Keyboard Shortcuts'"
        >
          <Keyboard class="w-4 h-4" />
        </button>
        <button
          type="button"
          @click="showProfileModal = true"
          class="w-10 h-8 rounded-xl flex items-center justify-center text-[#8da2b8] hover:text-white hover:bg-white/10 transition-colors"
          :title="t('nav.profile')"
          :aria-label="t('nav.profile')"
        >
          <UserCircle class="w-4 h-4" />
        </button>
        <div
          v-if="rssMb !== null"
          class="mt-1 px-1.5 py-0.5 rounded-md bg-emerald-500/15 text-emerald-300 font-mono text-[9px] flex items-center gap-0.5"
          :title="`Backend RSS: ${rssMb} MB`"
        >
          <Cpu class="w-2.5 h-2.5 shrink-0" />
          <span>{{ Math.round(rssMb) }}M</span>
        </div>
      </div>
    </aside>

    <!-- ==================== MAIN FULL-VIEWPORT SINGLE-SCREEN STAGE ==================== -->
    <main class="flex-1 min-w-0 h-full flex flex-col overflow-hidden">
      <!-- Slim Mobile-Only Top Bar (< md) -->
      <header class="md:hidden h-12 px-3 flex items-center justify-between border-b border-[var(--tg-border)] bg-[var(--tg-surface)] shrink-0">
        <span class="text-sm font-semibold text-[var(--tg-text)] truncate">{{ currentPageTitle }}</span>
        <div class="flex items-center gap-1">
          <button
            type="button"
            @click="showCommandPalette = true"
            class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
            :aria-label="locale === 'zh' ? '快捷命令面板' : 'Search'"
          >
            <Search class="w-4 h-4" />
          </button>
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

      <!-- Route Content Area: Edge-to-Edge for Chat/Tasks, Smooth Scroll for Secondary Panels -->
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

      <!-- Mobile Bottom Telegram Tab Bar (< md) -->
      <nav class="md:hidden h-14 px-1 border-t border-[var(--tg-border)] bg-[var(--tg-surface)] grid grid-cols-6 shrink-0 z-30">
        <router-link
          v-for="nav in navigation"
          :key="`m_${nav.id}`"
          :to="{ name: nav.name }"
          class="flex flex-col items-center justify-center gap-0.5 text-[10px] font-medium transition-colors"
          :class="route.name === nav.name ? 'text-[#0088cc] dark:text-[#5eb5f7]' : 'text-[var(--tg-muted)]'"
        >
          <component :is="nav.icon" class="w-4 h-4" :stroke-width="route.name === nav.name ? 2.1 : 1.75" />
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
