<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { AlertTriangle, Clock, Loader2, SlidersHorizontal } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import CustomSelect from '../CustomSelect.vue'
import { getAuthToken } from '../../lib/jwt'
import {
  getWorkflowScheduleOverview,
  staggerWorkflowSchedules,
  type ScheduleOverviewResponse,
  type StaggerSchedulesResponse,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const props = defineProps<{
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'applied'): void
}>()

const { locale } = useI18n()
const toast = useToast()

const loading = ref(false)
const overview = ref<ScheduleOverviewResponse | null>(null)
const selectedHour = ref<number | null>(null)
const gapMinutes = ref<number>(5)
const previewLoading = ref(false)
const applying = ref(false)
const previewResult = ref<StaggerSchedulesResponse | null>(null)

const loadOverview = async () => {
  const token = getAuthToken()
  if (!token) return
  loading.value = true
  try {
    overview.value = await getWorkflowScheduleOverview(token)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '加载排期失败' : 'Failed to load timeline'))
  } finally {
    loading.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open) {
      selectedHour.value = null
      previewResult.value = null
      loadOverview()
    }
  },
  { immediate: true }
)

const maxHourCount = computed(() => {
  const hs = overview.value?.hours || []
  return Math.max(1, ...hs.map((h) => h.count))
})

const quietHoursSet = computed(() => {
  const set = new Set<number>()
  const raw = String(overview.value?.global_quiet_hours || '').trim()
  if (!raw || !raw.includes('-')) return set
  const [s, e] = raw.split('-', 2)
  const sh = Number((s || '').split(':')[0])
  const eh = Number((e || '').split(':')[0])
  if (!Number.isFinite(sh) || !Number.isFinite(eh) || sh === eh) return set
  if (sh < eh) {
    for (let h = sh; h < eh; h++) set.add(h)
  } else {
    for (let h = sh; h < 24; h++) set.add(h)
    for (let h = 0; h < eh; h++) set.add(h)
  }
  return set
})

const visibleItems = computed(() => {
  const list = overview.value?.items || []
  if (selectedHour.value === null) return list
  return list.filter((it) => it.hour === selectedHour.value)
})

const formatCooldown = (iso: string) => {
  try {
    const d = new Date(iso)
    return `${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  } catch {
    return iso.slice(0, 16)
  }
}

const handlePreviewStagger = async () => {
  const token = getAuthToken()
  if (!token) return
  previewLoading.value = true
  try {
    previewResult.value = await staggerWorkflowSchedules(token, gapMinutes.value, true)
    if (previewResult.value.updated_count === 0) {
      toast.success(locale.value === 'zh' ? '当前排期已错开，无需调整' : 'No overlaps found')
    }
  } catch (e: any) {
    toast.error(e?.message || 'Preview failed')
  } finally {
    previewLoading.value = false
  }
}

const handleApplyStagger = async () => {
  const token = getAuthToken()
  if (!token) return
  applying.value = true
  try {
    const res = await staggerWorkflowSchedules(token, gapMinutes.value, false)
    toast.success(
      locale.value === 'zh'
        ? `已错峰调整 ${res.updated_count} 个工作流`
        : `Staggered ${res.updated_count} workflow(s)`
    )
    previewResult.value = null
    await loadOverview()
    emit('applied')
  } catch (e: any) {
    toast.error(e?.message || 'Apply failed')
  } finally {
    applying.value = false
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '24 小时排期时间轴与拥堵预览' : '24h Schedule Timeline'"
    maxWidthClass="max-w-4xl"
  >
    <div v-if="loading && !overview" class="flex items-center justify-center py-14">
      <Loader2 class="w-5 h-5 animate-spin text-emerald-400" />
    </div>

    <div v-else-if="overview" class="space-y-4">
      <!-- Summary Strip -->
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
        <div class="px-3 py-2 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
          <div class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '定时触发项' : 'Scheduled' }}</div>
          <div class="text-base font-semibold font-mono tabular-nums text-[var(--tg-text)]">
            {{ overview.total_scheduled }}
            <span v-if="overview.interval_count" class="text-[10px] font-normal text-[var(--tg-muted)]">
              +{{ overview.interval_count }} {{ locale === 'zh' ? '循环' : 'int' }}
            </span>
          </div>
        </div>
        <div class="px-3 py-2 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
          <div class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '并发峰值' : 'Peak Hour' }}</div>
          <div class="text-base font-semibold font-mono tabular-nums text-amber-400">
            {{ overview.peak_hour !== null ? `${String(overview.peak_hour).padStart(2, '0')}:00 (${overview.peak_count})` : '—' }}
          </div>
        </div>
        <div class="px-3 py-2 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
          <div class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '5 分钟冲突簇' : 'Conflicts' }}</div>
          <div
            class="text-base font-semibold font-mono tabular-nums"
            :class="overview.conflicts.length > 0 ? 'text-rose-400' : 'text-emerald-400'"
          >
            {{ overview.conflicts.length }}
          </div>
        </div>
        <div class="px-3 py-2 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
          <div class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '夜间免打扰' : 'Quiet Hours' }}</div>
          <div class="text-sm font-semibold font-mono tabular-nums text-[var(--tg-text)] mt-0.5">
            {{ overview.global_quiet_hours || (locale === 'zh' ? '未开启' : 'Off') }}
          </div>
        </div>
      </div>

      <!-- 24h Distribution Bar Chart -->
      <div class="p-3 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 space-y-2">
        <div class="flex items-center justify-between gap-2 text-[11px]">
          <span class="font-medium text-[var(--tg-text)]">
            {{ locale === 'zh' ? '全天 24 小时触发分布（点击柱体筛选时段）' : 'Hourly distribution (click to filter)' }}
          </span>
          <button
            v-if="selectedHour !== null"
            type="button"
            @click="selectedHour = null"
            class="text-[10px] text-emerald-400 hover:underline cursor-pointer"
          >
            {{ locale === 'zh' ? `清除筛选 (${String(selectedHour).padStart(2, '0')}:00)` : `Clear (${String(selectedHour).padStart(2, '0')}:00)` }}
          </button>
        </div>
        <div class="overflow-x-auto no-scrollbar pb-1">
          <div class="grid grid-cols-[repeat(24,minmax(0,1fr))] gap-1 items-end h-28 min-w-[520px]">
            <button
              v-for="b in overview.hours"
              :key="`hr_${b.hour}`"
              type="button"
              @click="selectedHour = selectedHour === b.hour ? null : b.hour"
              class="h-full flex flex-col items-center justify-end gap-1 group cursor-pointer"
              :title="`${b.label} · ${b.count}${quietHoursSet.has(b.hour) ? (locale === 'zh' ? ' (免打扰)' : ' (Quiet)') : ''}`"
            >
              <span v-if="b.count > 0" class="text-[9px] font-mono tabular-nums text-[var(--tg-muted)] group-hover:text-[var(--tg-text)]">
                {{ b.count }}
              </span>
              <div
                class="w-full rounded-t-sm transition-all border border-transparent"
                :class="[
                  selectedHour === b.hour ? 'border-[var(--tg-accent)]' : '',
                  b.count === 0
                    ? quietHoursSet.has(b.hour)
                      ? 'bg-sky-500/15 h-1.5'
                      : 'bg-[var(--tg-border)]/50 h-1'
                    : b.hour === overview.peak_hour && b.count >= 3
                      ? 'bg-rose-500/80'
                      : b.count >= 2
                        ? 'bg-amber-500/80'
                        : 'bg-emerald-500/75',
                ]"
                :style="b.count > 0 ? { height: `${Math.max(14, Math.round((b.count / maxHourCount) * 80))}px` } : undefined"
              ></div>
              <span
                class="text-[9px] font-mono tabular-nums"
                :class="
                  selectedHour === b.hour
                    ? 'text-[var(--tg-accent)] font-semibold'
                    : quietHoursSet.has(b.hour)
                      ? 'text-sky-400/80'
                      : 'text-[var(--tg-muted)]'
                "
              >
                {{ String(b.hour).padStart(2, '0') }}
              </span>
            </button>
          </div>
        </div>
      </div>

      <!-- Conflict Alert + Stagger Preview Bar -->
      <div class="p-3 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 space-y-2.5">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-1.5 text-xs">
            <AlertTriangle v-if="overview.conflicts.length > 0" class="w-3.5 h-3.5 text-amber-400 shrink-0" />
            <SlidersHorizontal v-else class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
            <span class="font-medium text-[var(--tg-text)]">
              {{
                overview.conflicts.length > 0
                  ? (locale === 'zh'
                      ? `检测到 ${overview.conflicts.length} 处并发拥堵窗口`
                      : `${overview.conflicts.length} overlapping cluster(s)`)
                  : (locale === 'zh' ? '当前无 5 分钟内扎堆的每日定时任务' : 'No colliding daily slots')
              }}
            </span>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <CustomSelect
              v-model="gapMinutes"
              size="xs"
              className="w-24"
              :options="[
                { value: 3, label: locale === 'zh' ? '间隔 3m' : '3m gap' },
                { value: 5, label: locale === 'zh' ? '间隔 5m' : '5m gap' },
                { value: 10, label: locale === 'zh' ? '间隔 10m' : '10m gap' },
                { value: 15, label: locale === 'zh' ? '间隔 15m' : '15m gap' },
              ]"
            />
            <button
              type="button"
              :disabled="previewLoading || overview.daily_count < 2"
              @click="handlePreviewStagger"
              class="tg-btn-secondary h-7.5 px-2.5 rounded text-[11px] disabled:opacity-40"
            >
              {{ previewLoading ? (locale === 'zh' ? '计算中...' : '...') : (locale === 'zh' ? '预览错峰' : 'Preview') }}
            </button>
            <button
              type="button"
              :disabled="applying || (previewResult !== null && previewResult.updated_count === 0) || overview.daily_count < 2"
              @click="handleApplyStagger"
              class="tg-accent-btn h-7.5 px-2.5 rounded text-[11px] disabled:opacity-40"
            >
              {{ applying ? (locale === 'zh' ? '应用中...' : 'Applying...') : (locale === 'zh' ? '应用错峰' : 'Apply') }}
            </button>
          </div>
        </div>

        <!-- Stagger Preview Diff List -->
        <div v-if="previewResult && previewResult.changes.length > 0" class="rounded border border-emerald-500/30 bg-emerald-500/[0.05] p-2.5 space-y-1 text-[11px] font-mono">
          <div class="text-emerald-400 font-sans font-medium mb-1">
            {{ locale === 'zh' ? `将调整 ${previewResult.changes.length} 个工作流（尚未写入）：` : `Previewing ${previewResult.changes.length} shift(s):` }}
          </div>
          <div v-for="ch in previewResult.changes" :key="`chg_${ch.id}`" class="flex items-center justify-between gap-2">
            <span class="truncate text-[var(--tg-text)]">{{ ch.name }}</span>
            <span class="shrink-0 text-[var(--tg-muted)]">
              {{ ch.before }} <span class="text-emerald-400">→ {{ ch.after }}</span>
            </span>
          </div>
        </div>
      </div>

      <!-- Pending Cooldown Slots -->
      <div v-if="overview.cooldown_slots?.length" class="p-2.5 rounded border border-cyan-500/25 bg-cyan-500/[0.05] space-y-1.5">
        <div class="flex items-center gap-1.5 text-[11px] font-medium text-cyan-300">
          <Clock class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '冷却预约唤醒队列' : 'Pending Cooldown Runs' }}</span>
        </div>
        <div class="flex flex-wrap gap-1.5 text-[11px] font-mono">
          <span
            v-for="cd in overview.cooldown_slots"
            :key="`cd_${cd.workflow_id}`"
            class="px-2 py-0.5 rounded bg-[var(--tg-surface)] border border-cyan-500/25 text-cyan-300"
          >
            {{ cd.workflow_name }} · {{ formatCooldown(cd.run_at) }}
          </span>
        </div>
      </div>

      <!-- Scheduled Items List -->
      <div class="max-h-56 overflow-y-auto divide-y divide-[var(--tg-divider)] rounded border border-[var(--tg-border)]">
        <div v-if="visibleItems.length === 0" class="py-8 text-center text-xs text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '该时段暂无定时工作流' : 'No scheduled workflows in this hour' }}
        </div>
        <div
          v-for="(it, idx) in visibleItems"
          :key="`sch_${it.id}_${idx}`"
          class="px-3 py-2 flex items-center justify-between gap-2 text-xs hover:bg-[var(--tg-hover)]"
        >
          <div class="min-w-0 flex items-center gap-2">
            <span class="px-1.5 py-0.5 rounded text-[10px] font-mono border shrink-0" :class="it.trigger_mode === 'daily' ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/25' : 'bg-sky-500/10 text-sky-300 border-sky-500/25'">
              {{ it.trigger_mode === 'daily' ? it.schedule_time : `${it.range_start}-${it.range_end}` }}
            </span>
            <span class="font-medium text-[var(--tg-text)] truncate">{{ it.name }}</span>
          </div>
          <span class="text-[10px] font-mono text-[var(--tg-muted)] shrink-0">
            {{ it.accounts_count }}{{ locale === 'zh' ? '项' : ' acc' }} · {{ it.targets_count }}{{ locale === 'zh' ? '目标' : ' tgt' }}
          </span>
        </div>
      </div>
    </div>
  </Modal>
</template>
