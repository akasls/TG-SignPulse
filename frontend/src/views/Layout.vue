<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Users,
  Settings,
  ScrollText,
  Moon,
  Sun,
  Send,
  X,
} from 'lucide-vue-next'
import { useTheme } from '../composables/useTheme'
import { useI18n } from '../composables/useI18n'
import { getRuntimeStatus } from '../lib/api'
import Tasks from './Tasks.vue'
import CommandPalette from '../components/CommandPalette.vue'
import ShortcutsHelpModal from '../components/ShortcutsHelpModal.vue'
import AsyncChunkFallback from '../components/AsyncChunkFallback.vue'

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
const { isDark, toggleTheme } = useTheme()
const { locale } = useI18n()

const showCommandPalette = ref(false)
const showShortcutsModal = ref(false)
const expiredAccountsCount = ref(0)

type OverlayPanel = 'accounts' | 'settings' | 'logs' | null

const activeOverlay = computed<OverlayPanel>(() => {
  if (route.name === 'accounts') return 'accounts'
  if (route.name === 'settings') return 'settings'
  if (route.name === 'logs') return 'logs'
  return null
})

const overlayMeta = computed(() => {
  if (activeOverlay.value === 'accounts') {
    return {
      icon: Users,
      title: locale.value === 'zh' ? 'Telegram 账号管理' : 'Telegram Accounts',
      maxWidth: 'max-w-5xl',
    }
  }
  if (activeOverlay.value === 'settings') {
    return {
      icon: Settings,
      title: locale.value === 'zh' ? '系统设置' : 'Settings',
      maxWidth: 'max-w-4xl',
    }
  }
  if (activeOverlay.value === 'logs') {
    return {
      icon: ScrollText,
      title: locale.value === 'zh' ? '执行日志与账本' : 'Logs & Ledger',
      maxWidth: 'max-w-6xl',
    }
  }
  return null
})

const refreshRuntimeCounts = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  try {
    const rt = await getRuntimeStatus(token).catch(() => null)
    if (rt) {
      expiredAccountsCount.value = Number(rt.expired_accounts_count || 0)
    }
  } catch {}
}

const openOverlay = (panel: Exclude<OverlayPanel, null>) => {
  if (activeOverlay.value === panel) {
    closeOverlay()
    return
  }
  router.push({ name: panel })
}

const closeOverlay = () => {
  if (activeOverlay.value) {
    router.push({ name: 'tasks' })
  }
}

// Refresh canvas accounts & status badges whenever leaving Accounts overlay
watch(activeOverlay, (next, prev) => {
  if (prev === 'accounts' && next === null) {
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
    refreshRuntimeCounts()
  }
})

const handleGlobalShortcutKey = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && activeOverlay.value && !showCommandPalette.value && !showShortcutsModal.value) {
    e.preventDefault()
    closeOverlay()
    return
  }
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

onMounted(() => {
  window.addEventListener('keydown', handleGlobalShortcutKey)
  refreshRuntimeCounts()
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleGlobalShortcutKey)
})
</script>

<template>
  <div class="relative flex flex-col h-screen w-screen overflow-hidden bg-[var(--tg-bg)] text-[var(--tg-text)]">
    <!-- ==================== SLIM MOBILE-ONLY TOP BAR (< md · NO BOTTOM NAV) ==================== -->
    <header class="md:hidden h-11 px-3 flex items-center justify-between gap-2 border-b border-[var(--tg-border)] bg-[#090B10] text-slate-200 shrink-0 z-30">
      <button
        type="button"
        @click="closeOverlay"
        class="flex items-center gap-2 min-w-0"
      >
        <span class="w-6 h-6 rounded-lg bg-gradient-to-br from-violet-500 to-cyan-400 text-white flex items-center justify-center shrink-0 shadow-sm shadow-violet-500/30">
          <Send class="w-3 h-3" />
        </span>
        <span class="text-xs font-semibold tracking-tight text-white truncate">TG-SignPulse</span>
      </button>

      <div class="flex items-center gap-1 shrink-0">
        <button
          type="button"
          @click="openOverlay('accounts')"
          class="relative inline-flex items-center justify-center w-7 h-7 rounded-lg border transition-colors"
          :class="
            activeOverlay === 'accounts'
              ? 'bg-violet-500/20 text-violet-300 border-violet-500/40'
              : 'bg-white/[0.06] text-slate-200 border-white/10 hover:bg-white/[0.12]'
          "
          :title="locale === 'zh' ? 'Telegram 账号管理' : 'Telegram Accounts'"
          :aria-label="locale === 'zh' ? 'Telegram 账号管理' : 'Telegram Accounts'"
        >
          <Users class="w-3.5 h-3.5" />
          <span
            v-if="expiredAccountsCount > 0"
            class="absolute -top-0.5 -right-0.5 min-w-[13px] h-[13px] px-0.5 rounded-full text-[8px] font-mono font-bold bg-rose-500 text-white flex items-center justify-center"
          >
            {{ expiredAccountsCount > 9 ? '9+' : expiredAccountsCount }}
          </span>
        </button>

        <button
          type="button"
          @click="openOverlay('settings')"
          class="inline-flex items-center justify-center w-7 h-7 rounded-lg border transition-colors"
          :class="
            activeOverlay === 'settings'
              ? 'bg-violet-500/20 text-violet-300 border-violet-500/40'
              : 'bg-white/[0.06] text-slate-200 border-white/10 hover:bg-white/[0.12]'
          "
          :title="locale === 'zh' ? '系统设置' : 'Settings'"
          :aria-label="locale === 'zh' ? '系统设置' : 'Settings'"
        >
          <Settings class="w-3.5 h-3.5" />
        </button>

        <button
          type="button"
          @click="toggleTheme"
          class="w-7 h-7 rounded-lg flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/[0.08] transition-colors"
          :title="locale === 'zh' ? '切换主题' : 'Toggle Theme'"
          :aria-label="locale === 'zh' ? '切换主题' : 'Toggle Theme'"
        >
          <Sun v-if="isDark" class="w-3.5 h-3.5" />
          <Moon v-else class="w-3.5 h-3.5" />
        </button>
      </div>
    </header>

    <!-- ==================== 100% FULL-BLEED CANVAS WORKSPACE (ZERO SIDEBAR) ==================== -->
    <main class="relative flex-1 min-h-0 min-w-0 overflow-hidden">
      <Tasks
        :expiredAccountsCount="expiredAccountsCount"
        :activeOverlay="activeOverlay"
        @open-overlay="openOverlay"
      />
    </main>

    <!-- ==================== IN-CANVAS FLOATING GLASS OVERLAYS (ACCOUNTS / SETTINGS / LOGS) ==================== -->
    <Transition
      enter-active-class="transition duration-160 ease-out"
      enter-from-class="opacity-0"
      enter-to-class="opacity-100"
      leave-active-class="transition duration-120 ease-in"
      leave-from-class="opacity-100"
      leave-to-class="opacity-0"
    >
      <div
        v-if="activeOverlay && overlayMeta"
        @click.self="closeOverlay"
        class="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-sm flex items-center justify-center p-2 sm:p-5 md:p-7"
      >
        <div
          class="w-full h-[calc(100dvh-16px)] sm:h-[86vh] max-h-[860px] tg-glass rounded-2xl flex flex-col overflow-hidden"
          :class="overlayMeta.maxWidth"
        >
          <!-- Overlay Header -->
          <div class="px-4 sm:px-5 py-3 border-b border-[var(--tg-border)] flex items-center justify-between gap-3 shrink-0 bg-slate-50/70 dark:bg-white/[0.02]">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-7 h-7 rounded-xl bg-violet-500/15 text-violet-500 dark:text-violet-300 border border-violet-500/30 flex items-center justify-center shrink-0">
                <component :is="overlayMeta.icon" class="w-4 h-4" />
              </div>
              <h2 class="text-sm font-semibold text-[var(--tg-text)] truncate">{{ overlayMeta.title }}</h2>
            </div>

            <div class="flex items-center gap-1.5 shrink-0">
              <!-- Quick Switch Tabs inside Overlay -->
              <div class="hidden sm:flex items-center gap-1 p-0.5 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] mr-1">
                <button
                  type="button"
                  @click="router.push({ name: 'accounts' })"
                  class="px-2.5 py-1 rounded-lg text-[11px] font-medium transition-colors"
                  :class="activeOverlay === 'accounts' ? 'bg-violet-600 text-white shadow-xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
                >
                  {{ locale === 'zh' ? '账号' : 'Accounts' }}
                </button>
                <button
                  type="button"
                  @click="router.push({ name: 'settings' })"
                  class="px-2.5 py-1 rounded-lg text-[11px] font-medium transition-colors"
                  :class="activeOverlay === 'settings' ? 'bg-violet-600 text-white shadow-xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
                >
                  {{ locale === 'zh' ? '设置' : 'Settings' }}
                </button>
                <button
                  type="button"
                  @click="router.push({ name: 'logs' })"
                  class="px-2.5 py-1 rounded-lg text-[11px] font-medium transition-colors"
                  :class="activeOverlay === 'logs' ? 'bg-violet-600 text-white shadow-xs' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
                >
                  {{ locale === 'zh' ? '日志账本' : 'Logs' }}
                </button>
              </div>

              <button
                type="button"
                @click="closeOverlay"
                class="w-8 h-8 rounded-xl flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
                :title="locale === 'zh' ? '返回画布 (Esc)' : 'Back to Canvas (Esc)'"
                :aria-label="locale === 'zh' ? '关闭面板' : 'Close panel'"
              >
                <X class="w-4 h-4" />
              </button>
            </div>
          </div>

          <!-- Overlay Scrollable Body -->
          <div class="flex-1 min-h-0 overflow-y-auto px-4 sm:px-6 py-5">
            <AccountsView v-if="activeOverlay === 'accounts'" />
            <SettingsView v-else-if="activeOverlay === 'settings'" />
            <LogsView v-else-if="activeOverlay === 'logs'" />
          </div>
        </div>
      </div>
    </Transition>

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

<style>
::view-transition-old(root),
::view-transition-new(root) {
  animation: none;
  mix-blend-mode: normal;
}
</style>
