<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Users,
  Settings,
  ScrollText,
  X,
} from 'lucide-vue-next'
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

let lastRuntimeRefreshAt = 0

const refreshRuntimeCounts = async (force = false) => {
  const now = Date.now()
  if (!force && now - lastRuntimeRefreshAt < 15_000) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  lastRuntimeRefreshAt = now
  try {
    const rt = await getRuntimeStatus(token).catch(() => null)
    if (rt) {
      expiredAccountsCount.value = Number(rt.expired_accounts_count || 0)
    }
  } catch {}
}

const handleAccountsUpdatedEvent = () => {
  refreshRuntimeCounts(true)
}

const handleVisibilityChange = () => {
  if (document.visibilityState === 'visible') {
    refreshRuntimeCounts(false)
  }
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
  document.documentElement.classList.add('dark')
  window.addEventListener('keydown', handleGlobalShortcutKey)
  window.addEventListener('tg-accounts-updated', handleAccountsUpdatedEvent)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  refreshRuntimeCounts(true)
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleGlobalShortcutKey)
  window.removeEventListener('tg-accounts-updated', handleAccountsUpdatedEvent)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
})
</script>

<template>
  <div class="relative flex flex-col h-screen w-screen overflow-hidden bg-[var(--tg-bg)] text-[var(--tg-text)]">
    <!-- ==================== 100% FULL-BLEED CANVAS WORKSPACE (ZERO SIDEBAR, ZERO MOBILE TOP BAR) ==================== -->
    <main class="relative flex-1 min-h-0 min-w-0 overflow-hidden">
      <Tasks
        :expiredAccountsCount="expiredAccountsCount"
        :activeOverlay="activeOverlay"
        @open-overlay="openOverlay"
      />
    </main>

    <!-- ==================== FOCUSED SINGLE-PURPOSE GLASS OVERLAY (NO CROSS-PAGE TABS) ==================== -->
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
          class="w-full h-[calc(100dvh-16px)] sm:h-[86vh] max-h-[860px] tg-glass rounded-lg flex flex-col overflow-hidden"
          :class="overlayMeta.maxWidth"
        >
          <!-- Clean Overlay Header (Icon + Title + Close Only) -->
          <div class="px-4 sm:px-5 py-3 border-b border-[var(--tg-border)] flex items-center justify-between gap-3 shrink-0 bg-white/[0.02]">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-7 h-7 rounded-md bg-blue-500/15 text-blue-300 border border-blue-500/30 flex items-center justify-center shrink-0">
                <component :is="overlayMeta.icon" class="w-4 h-4" />
              </div>
              <h2 class="text-sm font-semibold text-[var(--tg-text)] truncate">{{ overlayMeta.title }}</h2>
            </div>

            <button
              type="button"
              @click="closeOverlay"
              class="w-8 h-8 rounded-md flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors shrink-0"
              :title="locale === 'zh' ? '返回画布 (Esc)' : 'Back to Canvas (Esc)'"
              :aria-label="locale === 'zh' ? '关闭面板' : 'Close panel'"
            >
              <X class="w-4 h-4" />
            </button>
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
