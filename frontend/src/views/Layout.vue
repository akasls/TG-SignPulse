<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Users,
  Settings,
  ScrollText,
  X,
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
let runtimePollTimer: ReturnType<typeof setInterval> | null = null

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
    if (document.querySelector('[data-tg-modal="open"]')) return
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
  runtimePollTimer = setInterval(() => {
    if (document.visibilityState === 'visible') {
      refreshRuntimeCounts(false)
    }
  }, 12_000)
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleGlobalShortcutKey)
  window.removeEventListener('tg-accounts-updated', handleAccountsUpdatedEvent)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  if (runtimePollTimer) {
    clearInterval(runtimePollTimer)
    runtimePollTimer = null
  }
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

    <!-- ==================== GLOBAL FLOATING HUMAN VERIFICATION ALERT PILL ==================== -->
    <Transition
      enter-active-class="transition duration-150 ease-out"
      enter-from-class="opacity-0 -translate-y-2"
      enter-to-class="opacity-100 translate-y-0"
      leave-active-class="transition duration-120 ease-in"
      leave-from-class="opacity-100 translate-y-0"
      leave-to-class="opacity-0 -translate-y-2"
    >
      <div
        v-if="waitingHumanList.length > 0"
        class="fixed bottom-14 left-2.5 right-2.5 sm:bottom-auto sm:top-3 sm:left-1/2 sm:right-auto sm:-translate-x-1/2 sm:w-auto sm:max-w-[500px] z-40 tg-glass rounded-lg border border-amber-500/40 bg-[#1a150b]/95 px-3 py-2 shadow-xl space-y-1.5"
      >
        <div
          v-for="item in waitingHumanList.slice(0, 2)"
          :key="`wh_${item.workflow_id}`"
          class="flex items-center justify-between gap-2.5 text-xs"
        >
          <button
            type="button"
            @click="focusWaitingWorkflow(item.workflow_id)"
            class="min-w-0 flex-1 flex items-center gap-2 text-left hover:opacity-90 transition-opacity"
          >
            <AlertTriangle class="w-3.5 h-3.5 text-amber-400 shrink-0" />
            <div class="min-w-0 flex-1">
              <div class="font-medium text-amber-200 truncate">
                {{ locale === 'zh' ? '等待人工验证' : 'Waiting Human' }} · {{ item.workflow_name || item.workflow_id }}
              </div>
              <div class="text-[10px] text-amber-200/75 truncate">
                {{ item.account_name || '' }} {{ item.target_label ? `· ${item.target_label}` : '' }}
              </div>
            </div>
          </button>
          <button
            type="button"
            :disabled="resumingHumanId === item.workflow_id"
            @click="handleGlobalResumeHuman(item)"
            class="h-7 px-2.5 rounded-md text-[11px] font-medium tg-accent-btn whitespace-nowrap shrink-0 disabled:opacity-50"
          >
            {{ resumingHumanId === item.workflow_id ? '...' : (locale === 'zh' ? '已完成，继续' : 'Resume') }}
          </button>
        </div>
        <div v-if="waitingHumanList.length > 2" class="text-[10px] text-amber-300/75 pl-5">
          {{ locale === 'zh' ? `另有 ${waitingHumanList.length - 2} 个任务等待人工验证` : `+${waitingHumanList.length - 2} more awaiting verification` }}
        </div>
      </div>
    </Transition>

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
        class="fixed inset-0 z-50 bg-black/70 backdrop-blur-[3px] flex items-end sm:items-center justify-center p-0 sm:p-5 md:p-7"
      >
        <div
          class="w-full h-[92dvh] sm:h-[86vh] max-h-[860px] tg-glass rounded-t-xl sm:rounded-lg border-t sm:border flex flex-col overflow-hidden"
          :class="overlayMeta.maxWidth"
        >
          <!-- Mobile Drag Handle -->
          <div class="flex justify-center pt-2 pb-0.5 sm:hidden shrink-0">
            <div class="w-9 h-1 rounded-full bg-white/15"></div>
          </div>

          <!-- Clean Overlay Header (Restrained Dark Style: Icon + Title + Close) -->
          <div class="px-3.5 sm:px-5 h-11 sm:h-12 border-b border-[var(--tg-border)] flex items-center justify-between gap-3 shrink-0 bg-white/[0.02]">
            <div class="flex items-center gap-2 min-w-0">
              <div class="w-6 h-6 rounded bg-[var(--tg-subtle)] text-[var(--tg-text)] border border-[var(--tg-border)] flex items-center justify-center shrink-0">
                <component :is="overlayMeta.icon" class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
              </div>
              <h2 class="text-[13px] sm:text-sm font-semibold text-[var(--tg-text)] truncate">{{ overlayMeta.title }}</h2>
            </div>

            <button
              type="button"
              @click="closeOverlay"
              class="w-7 h-7 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors shrink-0"
              :title="locale === 'zh' ? '返回画布 (Esc)' : 'Back to Canvas (Esc)'"
              :aria-label="locale === 'zh' ? '关闭面板' : 'Close panel'"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <!-- Overlay Scrollable Body -->
          <div class="flex-1 min-h-0 overflow-y-auto px-3 sm:px-5 py-3.5 sm:py-5">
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
