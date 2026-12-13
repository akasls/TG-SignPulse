<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { CalendarClock, AlertTriangle, Shuffle, Clock, Sparkles, Loader2, RefreshCw } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import {
  getWorkflowScheduleOverview,
  staggerWorkflowSchedules,
  type ScheduleOverviewResponse,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { formatRelativeCountdown } from '../../composables/useWorkflowMeta'

const props = defineProps<{ isOpen: boolean }>()
const emit = defineEmits<{
  (e: 'close'): void
  (e: 'select-workflow', workflowId: string): void
  (e: 'staggered'): void
}>()

const { locale } = useI18n()
const toast = useToast()

const loading = ref(false)
const staggering = ref(false)
const gapMinutes = ref(5)
const selectedHour = ref<number | null>(null)
const overview = ref<ScheduleOverviewResponse | null>(null)

const loadOverview = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  loading.value = true
  try {
    overview.value = await getWorkflowScheduleOverview(token)
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '加载排程失败' : 'Failed to load schedule'))
  } finally {
    loading.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open) {
      selectedHour.value = null
      loadOverview()
    }
  }
)

const maxHourCount = computed(() => {
  const hrs = overview.value?.hours || []
  return Math.max(1, ...hrs.map((h) => h.count))
})

const conflictWorkflowIds = computed(() => {
  const set = new Set<string>()
  for (const c of overview.value?.conflicts || []) {
    for (const id of c.workflow_ids) set.add(id)
  }
  return set
})

const filteredItems = computed(() => {
  const list = overview.value?.items || []
  if (selectedHour.value === null) return list
  return list.filter((it) => it.hour === selectedHour.value)
})

const handleStagger = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || staggering.value) return
  staggering.value = true
  try {
    const res = await staggerWorkflowSchedules(token, gapMinutes.value)
    if (res.updated_count > 0) {
      const preview = res.changes
        .slice(0, 2)
        .map((c) => `${c.name}: ${c.before}→${c.after}`)
        .join('，')
      toast.success(
        locale.value === 'zh'
          ? `已错峰调整 ${res.updated_count} 条定时任务（${preview}${res.changes.length > 2 ? '…' : ''}）`
          : `Staggered ${res.updated_count} scheduled workflows`
      )
      emit('staggered')
      await loadOverview()
    } else {
      toast.info(
        locale.value === 'zh'
          ? `当前定时任务间隔均已达到 ${gapMinutes.value} 分钟，无需调整`
          : `All daily tasks are already spaced by at least ${gapMinutes.value} min`
      )
    }
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '错峰调整失败' : 'Stagger failed'))
  } finally {
    staggering.value = false
  }
}

const selectItem = (id: string) => {
  emit('select-workflow', id)
  emit('close')
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '24h 排程时间轴与智能错峰' : '24h Schedule Timeline & Smart Stagger'"
    maxWidthClass="max-w-3xl"
  >
    <template #header-extra>
      <button
        type="button"
        @click="loadOverview"
        :disabled="loading"
        class="p-1.5 rounded-xl text-[var(--tg-muted)] hover:text-[#0088cc] hover:bg-[var(--tg-subtle)] transition-colors disabled:opacity-50"
        :title="locale === 'zh' ? '刷新排程' : 'Refresh'"
      >
        <RefreshCw class="w-4 h-4" :class="{ 'animate-spin': loading }" />
      </button>
    </template>

    <div v-if="loading && !overview" class="flex items-center justify-center py-16">
      <Loader2 class="w-6 h-6 animate-spin text-[var(--tg-muted)]" />
    </div>

    <div v-else-if="overview" class="space-y-4">
      <!-- Summary KPI Strip -->
      <div class="grid grid-cols-3 gap-2.5">
        <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
          <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '已启用定时任务' : 'Active Scheduled' }}</div>
          <div class="text-base font-semibold font-mono text-[var(--tg-text)] mt-0.5">
            {{ overview.total_scheduled }}
            <span class="text-[11px] font-normal text-[var(--tg-muted)]">
              ({{ overview.daily_count }} {{ locale === 'zh' ? '定点' : 'fixed' }} / {{ overview.range_count }} {{ locale === 'zh' ? '随机' : 'range' }})
            </span>
          </div>
        </div>
        <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
          <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '峰值触发时段' : 'Peak Hour' }}</div>
          <div class="text-base font-semibold font-mono text-[var(--tg-text)] mt-0.5">
            {{ overview.peak_hour !== null ? `${String(overview.peak_hour).padStart(2, '0')}:00` : '-' }}
            <span v-if="overview.peak_count > 0" class="text-[11px] font-normal text-[var(--tg-muted)]">
              ({{ overview.peak_count }} {{ locale === 'zh' ? '条' : 'tasks' }})
            </span>
          </div>
        </div>
        <div
          class="p-3 rounded-xl border"
          :class="
            overview.conflicts.length > 0
              ? 'bg-amber-500/10 border-amber-500/30'
              : 'bg-[var(--tg-subtle)] border-[var(--tg-border)]'
          "
        >
          <div class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '扎堆冲突窗口' : 'Burst Conflicts' }}</div>
          <div
            class="text-base font-semibold font-mono mt-0.5"
            :class="overview.conflicts.length > 0 ? 'text-amber-600 dark:text-amber-400' : 'text-emerald-600 dark:text-emerald-400'"
          >
            {{ overview.conflicts.length }}
          </div>
        </div>
      </div>

      <!-- Conflict Alert + 1-Click Smart Stagger -->
      <div
        class="p-3.5 rounded-xl border flex flex-wrap items-center justify-between gap-3"
        :class="
          overview.conflicts.length > 0
            ? 'bg-amber-500/10 border-amber-500/30'
            : 'bg-[var(--tg-subtle)] border-[var(--tg-border)]'
        "
      >
        <div class="flex items-start gap-2.5 min-w-0 flex-1">
          <AlertTriangle
            v-if="overview.conflicts.length > 0"
            class="w-4 h-4 text-amber-500 shrink-0 mt-0.5"
          />
          <Sparkles v-else class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7] shrink-0 mt-0.5" />
          <div class="min-w-0">
            <div class="text-xs font-semibold text-[var(--tg-text)]">
              <template v-if="overview.conflicts.length > 0">
                {{
                  locale === 'zh'
                    ? `检测到 ${overview.conflicts.length} 组定点任务扎堆触发（${overview.conflicts[0].window} 共 ${overview.conflicts[0].count} 条）`
                    : `${overview.conflicts.length} overlapping daily schedule cluster(s) detected`
                }}
              </template>
              <template v-else>
                {{ locale === 'zh' ? '当前定时排程分布平稳，支持随时按间隔重新错峰' : 'Schedule spread looks balanced. You can still stagger by custom interval.' }}
              </template>
            </div>
            <p class="text-[11px] text-[var(--tg-muted)] mt-0.5">
              {{ locale === 'zh' ? '将同时间扎堆的定点任务自动顺延错开，降低低配 VPS 内存峰值与 Telegram FloodWait 风险。' : 'Automatically space colliding daily tasks to avoid RAM spikes and FloodWait.' }}
            </p>
          </div>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <select
            v-model.number="gapMinutes"
            :aria-label="locale === 'zh' ? '错峰间隔分钟' : 'Stagger interval'"
            class="h-8 px-2.5 py-1 leading-normal rounded-xl text-xs bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none"
          >
            <option :value="5">{{ locale === 'zh' ? '间隔 5 分钟' : '5m gap' }}</option>
            <option :value="10">{{ locale === 'zh' ? '间隔 10 分钟' : '10m gap' }}</option>
            <option :value="15">{{ locale === 'zh' ? '间隔 15 分钟' : '15m gap' }}</option>
            <option :value="30">{{ locale === 'zh' ? '间隔 30 分钟' : '30m gap' }}</option>
          </select>
          <button
            type="button"
            @click="handleStagger"
            :disabled="staggering || overview.daily_count < 2"
            class="h-8 px-3 rounded-xl text-xs font-medium tg-accent-btn inline-flex items-center gap-1.5 disabled:opacity-45"
          >
            <Loader2 v-if="staggering" class="w-3.5 h-3.5 animate-spin" />
            <CalendarClock v-else class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '一键智能错峰' : 'Smart Stagger' }}</span>
          </button>
        </div>
      </div>

      <!-- 24-Hour Distribution Bar Chart -->
      <div class="p-3.5 rounded-xl bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] space-y-2">
        <div class="flex items-center justify-between text-[11px]">
          <span class="font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '24 小时触发密度分布（点击柱条按小时筛选）' : '24-Hour Trigger Density (Click bar to filter)' }}</span>
          <button
            v-if="selectedHour !== null"
            type="button"
            @click="selectedHour = null"
            class="text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
          >
            {{ locale === 'zh' ? `清除筛选 (${String(selectedHour).padStart(2, '0')}:00)` : `Clear (${String(selectedHour).padStart(2, '0')}:00)` }}
          </button>
        </div>
        <div class="grid grid-cols-12 sm:grid-cols-24 gap-1 items-end h-20 pt-2">
          <button
            v-for="h in overview.hours"
            :key="h.hour"
            type="button"
            @click="selectedHour = selectedHour === h.hour ? null : h.hour"
            :title="`${h.label}: ${h.count} ${locale === 'zh' ? '条任务' : 'tasks'}`"
            class="flex flex-col items-center justify-end h-full gap-1 group focus:outline-none"
          >
            <div class="w-full flex-1 flex items-end justify-center">
              <div
                class="w-full max-w-[14px] rounded-t transition-all"
                :class="[
                  h.count === 0
                    ? 'bg-[var(--tg-border)]/70 h-[3px]'
                    : selectedHour === h.hour
                      ? 'bg-[#0088cc] dark:bg-[#5eb5f7]'
                      : h.count >= 2
                        ? 'bg-amber-500/80 group-hover:bg-amber-500'
                        : 'bg-[#0088cc]/70 dark:bg-[#5eb5f7]/75 group-hover:bg-[#0088cc]',
                ]"
                :style="
                  h.count > 0
                    ? { height: `${Math.max(18, Math.round((h.count / maxHourCount) * 100))}%` }
                    : undefined
                "
              />
            </div>
            <span
              class="text-[9px] font-mono leading-none"
              :class="selectedHour === h.hour ? 'text-[#0088cc] dark:text-[#5eb5f7] font-semibold' : 'text-[var(--tg-muted)]'"
            >
              {{ String(h.hour).padStart(2, '0') }}
            </span>
          </button>
        </div>
      </div>

      <!-- Chronological Scheduled List -->
      <div class="space-y-1.5 max-h-64 overflow-y-auto pr-0.5">
        <div
          v-if="filteredItems.length === 0"
          class="py-10 text-center text-xs text-[var(--tg-muted)] rounded-xl border border-dashed border-[var(--tg-border)]"
        >
          {{ locale === 'zh' ? '该时段暂无已启用的定时任务' : 'No enabled scheduled workflows in this window' }}
        </div>
        <button
          v-for="it in filteredItems"
          :key="it.id"
          type="button"
          @click="selectItem(it.id)"
          class="w-full text-left flex items-center justify-between gap-3 px-3 py-2.5 rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors"
        >
          <div class="flex items-center gap-2.5 min-w-0">
            <span
              class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] font-mono shrink-0"
              :class="
                conflictWorkflowIds.has(it.id)
                  ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                  : 'bg-[#e5f3fb] dark:bg-[#2b5278]/70 text-[#0077b5] dark:text-[#7dd3fc]'
              "
            >
              <Shuffle v-if="it.trigger_mode === 'range'" class="w-3 h-3" />
              <Clock v-else class="w-3 h-3" />
              <span>{{ it.trigger_mode === 'range' ? `${it.range_start}-${it.range_end}` : it.schedule_time }}</span>
            </span>
            <div class="min-w-0">
              <div class="text-xs font-medium text-[var(--tg-text)] truncate">{{ it.name }}</div>
              <div class="text-[10px] text-[var(--tg-muted)] mt-0.5">
                {{ locale === 'zh' ? `${it.targets_count} 个目标 · ${it.accounts_count} 组账号` : `${it.targets_count} target(s) · ${it.accounts_count} account binding(s)` }}
              </div>
            </div>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <span
              v-if="it.next_run_at && formatRelativeCountdown(it.next_run_at, locale)"
              class="px-2 py-0.5 rounded-full text-[10px] bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)]"
            >
              {{ formatRelativeCountdown(it.next_run_at, locale) }}
            </span>
          </div>
        </button>
      </div>
    </div>
  </Modal>
</template>
