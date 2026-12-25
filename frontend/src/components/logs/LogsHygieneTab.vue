<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { UserMinus, BookmarkCheck, Trash2 } from 'lucide-vue-next'
import { getAuthToken } from '../../lib/jwt'
import {
  listEphemeralJoins,
  cleanupEphemeralJoins,
  keepEphemeralJoin,
  leaveEphemeralJoinNow,
  deleteEphemeralJoin,
  type EphemeralJoinItem,
  type EphemeralJoinSummary,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import CustomSelect from '../CustomSelect.vue'

const props = defineProps<{
  filterAccount: string
  formatTime: (iso: string) => string
}>()

const emit = defineEmits<{
  (e: 'summary-change', summary: EphemeralJoinSummary): void
}>()

const { locale } = useI18n()
const toast = useToast()

const loading = ref(true)
const hygieneItems = ref<EphemeralJoinItem[]>([])
const hygieneSummary = ref<EphemeralJoinSummary>({ total: 0, active: 0, due: 0, left: 0, kept: 0 })
const hygieneStatusFilter = ref('')
const hygieneCleaning = ref(false)

let abortCtrl: AbortController | null = null
let reqSeq = 0

const loadHygiene = async (silent = false) => {
  const token = getAuthToken()
  if (!token) return
  if (abortCtrl) abortCtrl.abort()
  const ctrl = new AbortController()
  abortCtrl = ctrl
  const seq = ++reqSeq
  if (!silent) loading.value = true
  try {
    const res = await listEphemeralJoins(token, {
      status: hygieneStatusFilter.value || undefined,
      account_name: props.filterAccount || undefined,
      signal: ctrl.signal,
    })
    if (seq !== reqSeq) return
    hygieneItems.value = res.items || []
    hygieneSummary.value = res.summary || { total: 0, active: 0, due: 0, left: 0, kept: 0 }
    emit('summary-change', hygieneSummary.value)
  } catch (e: any) {
    if (e?.name === 'AbortError') return
    console.error('Failed to load ephemeral joins', e)
  } finally {
    if (seq === reqSeq && !silent) loading.value = false
  }
}

const handleCleanupHygiene = async () => {
  const token = getAuthToken()
  if (!token || hygieneCleaning.value) return
  hygieneCleaning.value = true
  try {
    const res = await cleanupEphemeralJoins(token)
    toast.success(
      locale.value === 'zh'
        ? `清理完成：检查 ${res.checked} 个，已退群 ${res.left} 个，失败 ${res.failed} 个`
        : `Cleanup done: checked ${res.checked}, left ${res.left}, failed ${res.failed}`
    )
    await loadHygiene(true)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '清理失败' : 'Cleanup failed'))
  } finally {
    hygieneCleaning.value = false
  }
}

const handleKeepJoin = async (item: EphemeralJoinItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await keepEphemeralJoin(token, item.id)
    toast.success(locale.value === 'zh' ? '已标记为长期保留' : 'Marked as kept')
    await loadHygiene(true)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  }
}

const handleLeaveJoinNow = async (item: EphemeralJoinItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    const res = await leaveEphemeralJoinNow(token, item.id)
    toast.success(
      res.left > 0
        ? (locale.value === 'zh' ? '已退出该临时群组' : 'Left chat')
        : (locale.value === 'zh' ? '退群失败，请查看错误详情' : 'Leave failed')
    )
    await loadHygiene(true)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  }
}

const handleDeleteJoinRecord = async (item: EphemeralJoinItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await deleteEphemeralJoin(token, item.id)
    await loadHygiene(true)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  }
}

watch([() => props.filterAccount, hygieneStatusFilter], () => {
  loadHygiene(false)
})

onMounted(() => {
  loadHygiene(false)
})

onUnmounted(() => {
  if (abortCtrl) {
    abortCtrl.abort()
    abortCtrl = null
  }
})

defineExpose({
  refresh: (silent = false) => loadHygiene(silent),
  runCleanup: handleCleanupHygiene,
})
</script>

<template>
  <div>
    <div v-if="loading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-emerald-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
    </div>
    <template v-else>
      <div class="px-2.5 sm:px-3.5 py-2.5 sm:py-3 border-b border-[var(--tg-border)] grid grid-cols-4 gap-1.5 sm:gap-2.5">
        <div class="px-2 py-1.5 sm:px-3 sm:py-2 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
          <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '追踪中' : 'Active' }}</div>
          <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-sky-400">{{ hygieneSummary.active }}</div>
        </div>
        <div class="px-2 py-1.5 sm:px-3 sm:py-2 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
          <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '待清理' : 'Due' }}</div>
          <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-amber-400">{{ hygieneSummary.due }}</div>
        </div>
        <div class="px-2 py-1.5 sm:px-3 sm:py-2 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
          <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '已退群' : 'Left' }}</div>
          <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-emerald-400">{{ hygieneSummary.left }}</div>
        </div>
        <div class="px-2 py-1.5 sm:px-3 sm:py-2 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
          <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '已保留' : 'Kept' }}</div>
          <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-[var(--tg-text)]">{{ hygieneSummary.kept }}</div>
        </div>
      </div>
      <div class="px-3.5 py-2.5 border-b border-[var(--tg-border)] flex flex-wrap items-center justify-between gap-2">
        <CustomSelect
          v-model="hygieneStatusFilter"
          size="xs"
          className="w-36"
          :options="[
            { value: '', label: locale === 'zh' ? '全部状态' : 'All Status' },
            { value: 'due', label: locale === 'zh' ? '已到期' : 'Due' },
            { value: 'active', label: locale === 'zh' ? '追踪中' : 'Active' },
            { value: 'left', label: locale === 'zh' ? '已退群' : 'Left' },
            { value: 'kept', label: locale === 'zh' ? '已保留' : 'Kept' },
            { value: 'failed', label: locale === 'zh' ? '退群失败' : 'Failed' },
          ]"
        />
        <button
          type="button"
          :disabled="hygieneCleaning"
          @click="handleCleanupHygiene"
          class="inline-flex items-center gap-1 px-2.5 h-8 rounded text-xs tg-accent-btn disabled:opacity-50"
        >
          <UserMinus class="w-3.5 h-3.5 shrink-0" />
          <span>{{ hygieneCleaning ? (locale === 'zh' ? '清理中...' : 'Cleaning...') : (locale === 'zh' ? '清理到期群' : 'Clean Due') }}</span>
        </button>
      </div>
      <div v-if="hygieneItems.length === 0" class="py-16 text-center text-sm text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '暂无临时加群记录' : 'No ephemeral join records' }}
      </div>
      <div v-else class="divide-y divide-[var(--tg-divider)]">
        <div
          v-for="item in hygieneItems"
          :key="item.id"
          class="px-3 sm:px-4 py-2.5 flex items-center justify-between gap-2 hover:bg-[var(--tg-subtle)]/40 transition-colors"
        >
          <div class="min-w-0 space-y-1">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ item.chat_title || item.chat_username || item.chat_id }}</span>
              <span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)]">{{ item.account_name }}</span>
              <span
                class="px-1.5 py-0.5 rounded text-[10px]"
                :class="item.is_due ? 'bg-amber-500/15 text-amber-300' : item.status === 'left' ? 'bg-emerald-500/12 text-emerald-400' : item.status === 'failed' ? 'bg-rose-500/15 text-rose-400' : 'bg-sky-500/12 text-sky-300'"
              >
                {{ item.is_due ? (locale === 'zh' ? '待退群' : 'Due') : item.status }}
              </span>
              <span v-if="item.auto_muted" class="text-[10px] text-[var(--tg-muted)]">🔇</span>
              <span v-if="item.auto_archived" class="text-[10px] text-[var(--tg-muted)]">📦</span>
            </div>
            <div class="text-[11px] font-mono text-[var(--tg-muted)]">
              {{ item.workflow_name || '-' }}
              <template v-if="item.leave_after_at"> · {{ locale === 'zh' ? '到期' : 'Leave' }}: {{ formatTime(item.leave_after_at) }}</template>
              <span v-if="item.last_error" class="text-rose-400"> · {{ item.last_error }}</span>
            </div>
          </div>
          <div class="flex items-center gap-1 shrink-0">
            <button
              v-if="item.status === 'active' || item.status === 'failed'"
              type="button"
              @click="handleKeepJoin(item)"
              class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center"
              :title="locale === 'zh' ? '长期保留' : 'Keep'"
            >
              <BookmarkCheck class="w-3.5 h-3.5" />
            </button>
            <button
              v-if="item.status === 'active' || item.status === 'failed'"
              type="button"
              @click="handleLeaveJoinNow(item)"
              class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center hover:!text-amber-400"
              :title="locale === 'zh' ? '立即退群' : 'Leave Now'"
            >
              <UserMinus class="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              @click="handleDeleteJoinRecord(item)"
              class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center hover:!text-rose-400"
              :title="locale === 'zh' ? '删除记录' : 'Delete'"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
