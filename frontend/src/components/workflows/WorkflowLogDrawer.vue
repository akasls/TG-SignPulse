<script setup lang="ts">
import { computed } from 'vue'
import {
  AlertTriangle,
  Crosshair,
  Maximize2,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Square,
  Terminal,
  X,
} from 'lucide-vue-next'
import CustomSelect from '../CustomSelect.vue'
import { useI18n } from '../../composables/useI18n'
import type {
  TaskHistoryLog,
  WorkflowDiagnosisReport,
  WorkflowDryRunResult,
  WorkflowHealthReport,
} from '../../lib/api'

const { locale } = useI18n()

const props = withDefaults(
  defineProps<{
    variant?: 'desktop' | 'mobile'
    workflowName: string
    hasSelectedWorkflow: boolean
    isDebugging: boolean
    drawerMode: 'logs' | 'check'
    logErrorsOnly: boolean
    logAccountFilter: string
    drawerAccountOptions: string[]
    runProgress: { done: number; total: number; percent: number }
    liveLogs: string[]
    filteredLiveLogs: string[]
    recentHistoryLogs: TaskHistoryLog[]
    filteredRecentHistoryLogs: TaskHistoryLog[]
    loadingRecentLogs: boolean
    failedStepId?: string | null
    hasFailedAccountsToRetry: boolean
    checkingHealth: boolean
    runningDryRun: boolean
    applyingPatchId: string | null
    healthReport: WorkflowHealthReport | null
    diagnosisReport: WorkflowDiagnosisReport | null
    dryRunResult: WorkflowDryRunResult | null
    isLogErrorLine: (line: string) => boolean
    formatLogTime: (ts?: string) => string
  }>(),
  {
    variant: 'desktop',
    failedStepId: null,
  }
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'toggle-check'): void
  (e: 'locate-failed'): void
  (e: 'stop-debug'): void
  (e: 'retry-failed'): void
  (e: 'refresh'): void
  (e: 'open-full-logs'): void
  (e: 'update:logErrorsOnly', val: boolean): void
  (e: 'update:logAccountFilter', val: string): void
  (e: 'dry-run'): void
  (e: 'apply-auto-fix', patchId: string): void
  (e: 'open-logs-page'): void
}>()

const accountFilterOptions = computed(() => [
  { value: '', label: locale.value === 'zh' ? '全部账号' : 'All Accounts' },
  ...props.drawerAccountOptions.map((acc) => ({ value: acc, label: acc })),
])
</script>

<template>
  <div
    :class="
      variant === 'mobile'
        ? 'md:hidden fixed inset-x-3 bottom-28 z-40 tg-glass rounded overflow-hidden'
        : 'pointer-events-auto w-[372px] max-w-[90vw] tg-glass rounded overflow-hidden'
    "
  >
    <!-- Header -->
    <div class="px-3 h-9 border-b border-[var(--tg-border)] flex items-center justify-between gap-2 bg-[var(--tg-subtle)]/60">
      <div class="flex items-center gap-1.5 text-xs font-medium text-[var(--tg-text)] min-w-0">
        <Terminal class="w-3.5 h-3.5 shrink-0" :class="isDebugging ? 'text-emerald-400 animate-pulse' : 'text-[var(--tg-muted)]'" />
        <span class="truncate">{{ workflowName || (locale === 'zh' ? '历史日志' : 'History Logs') }}</span>
      </div>
      <div class="flex items-center gap-1 shrink-0">
        <button
          v-if="hasSelectedWorkflow && !isDebugging"
          type="button"
          @click="emit('toggle-check')"
          class="h-6 px-2 rounded text-[11px] leading-none inline-flex items-center justify-center gap-1 transition-colors"
          :class="
            drawerMode === 'check'
              ? 'bg-emerald-500/15 text-emerald-400'
              : 'text-[var(--tg-muted)] hover:text-emerald-400 hover:bg-[var(--tg-subtle)]'
          "
          :title="locale === 'zh' ? '配置预检、失败诊断与模拟演练' : 'Health check, diagnosis & dry-run'"
        >
          <ShieldCheck class="w-3 h-3 shrink-0" />
          <span>{{ drawerMode === 'check' ? (locale === 'zh' ? '日志' : 'Logs') : (locale === 'zh' ? '预检' : 'Check') }}</span>
        </button>
        <button
          v-if="!isDebugging && failedStepId"
          type="button"
          @click="emit('locate-failed')"
          class="h-6 px-2 rounded text-[11px] leading-none text-rose-400 hover:bg-rose-500/15 inline-flex items-center justify-center gap-1 transition-colors"
          :title="locale === 'zh' ? '定位并选中画布中报错的步骤节点' : 'Locate failed node on canvas'"
        >
          <Crosshair class="w-3 h-3 shrink-0" />
          <span>{{ variant === 'mobile' ? (locale === 'zh' ? '定位' : 'Locate') : (locale === 'zh' ? '定位报错' : 'Locate') }}</span>
        </button>
        <button
          v-if="isDebugging"
          type="button"
          @click="emit('stop-debug')"
          class="h-6 px-2 rounded text-[11px] leading-none text-rose-400 hover:bg-rose-500/15 inline-flex items-center justify-center gap-1 transition-colors"
        >
          <Square class="w-2.5 h-2.5 fill-current shrink-0" />
          <span>{{ locale === 'zh' ? '停止' : 'Stop' }}</span>
        </button>
        <button
          v-else-if="hasFailedAccountsToRetry"
          type="button"
          @click="emit('retry-failed')"
          class="h-6 px-2 rounded text-[11px] leading-none text-amber-400 hover:bg-amber-500/15 inline-flex items-center justify-center gap-1 transition-colors"
          :title="locale === 'zh' ? '仅重试上次执行失败的账号' : 'Retry failed accounts only'"
        >
          <RotateCcw class="w-2.5 h-2.5 shrink-0" />
          <span>{{ variant === 'mobile' ? (locale === 'zh' ? '重试' : 'Retry') : (locale === 'zh' ? '重试失败' : 'Retry') }}</span>
        </button>
        <button
          type="button"
          @click="emit('refresh')"
          class="h-6 w-6 rounded text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] inline-flex items-center justify-center transition-colors"
          :title="locale === 'zh' ? '刷新日志' : 'Refresh'"
          :aria-label="locale === 'zh' ? '刷新日志' : 'Refresh'"
        >
          <RefreshCw class="w-3 h-3 shrink-0" :class="loadingRecentLogs ? 'animate-spin' : ''" />
        </button>
        <button
          type="button"
          @click="emit('open-full-logs')"
          class="h-6 px-2 rounded text-[11px] leading-none text-[var(--tg-muted)] hover:text-emerald-400 hover:bg-[var(--tg-subtle)] inline-flex items-center justify-center gap-1 transition-colors"
          :title="locale === 'zh' ? '查看全部历史日志' : 'View all history logs'"
        >
          <Maximize2 class="w-3 h-3 shrink-0" />
          <span>{{ locale === 'zh' ? '全部' : 'All' }}</span>
        </button>
        <button
          type="button"
          @click="emit('close')"
          class="h-6 w-6 rounded text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] inline-flex items-center justify-center transition-colors"
          :title="locale === 'zh' ? '收起 (Esc)' : 'Close (Esc)'"
          :aria-label="locale === 'zh' ? '收起日志' : 'Close logs'"
        >
          <X class="w-3.5 h-3.5 shrink-0" />
        </button>
      </div>
    </div>

    <!-- Live Progress -->
    <div
      v-if="isDebugging && runProgress.total > 0"
      class="px-3 py-1.5 border-b border-[var(--tg-border)] bg-emerald-500/[0.05]"
    >
      <div class="flex items-center justify-between text-[10px] font-mono text-[var(--tg-muted)] mb-1">
        <span>{{ locale === 'zh' ? `执行进度 ${runProgress.done}/${runProgress.total} 账号` : `Progress ${runProgress.done}/${runProgress.total}` }}</span>
        <span class="text-emerald-400">{{ runProgress.percent }}%</span>
      </div>
      <div class="h-1 w-full rounded-full bg-[var(--tg-subtle)] overflow-hidden">
        <div
          class="h-full rounded-full bg-emerald-500 transition-all duration-300"
          :style="{ width: `${Math.max(6, runProgress.percent)}%` }"
        ></div>
      </div>
    </div>

    <!-- Filter Bar -->
    <div
      v-if="drawerMode === 'logs' && (liveLogs.length > 0 || recentHistoryLogs.length > 0)"
      class="px-2.5 py-1 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/45 flex items-center justify-between gap-1.5 text-[10px]"
    >
      <button
        type="button"
        @click="emit('update:logErrorsOnly', !logErrorsOnly)"
        class="inline-flex items-center gap-1 h-5 px-2 rounded border transition-colors"
        :class="
          logErrorsOnly
            ? 'border-rose-500/45 bg-rose-500/15 text-rose-400 font-medium'
            : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
        "
      >
        <AlertTriangle class="w-2.5 h-2.5" />
        <span>{{ locale === 'zh' ? '仅看报错' : 'Errors Only' }}</span>
      </button>
      <CustomSelect
        v-if="drawerAccountOptions.length > 1"
        :modelValue="logAccountFilter"
        @update:modelValue="emit('update:logAccountFilter', String($event))"
        size="xs"
        className="w-32"
        triggerClass="!h-6 !px-2 !text-[10px]"
        :options="accountFilterOptions"
      />
    </div>

    <!-- Body -->
    <div
      class="p-2.5 overflow-y-auto text-[11px] text-[var(--tg-muted)]"
      :class="variant === 'mobile' ? 'h-44' : 'h-52'"
    >
      <!-- Check / Diagnose / Dry-run -->
      <div v-if="drawerMode === 'check'" class="space-y-2">
        <div class="flex items-center justify-between gap-2">
          <span class="text-[10px] font-medium text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '静态预检与历史失败诊断' : 'Health & Failure Diagnosis' }}
          </span>
          <button
            type="button"
            :disabled="runningDryRun"
            @click="emit('dry-run')"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[10px] text-[var(--tg-text)] hover:border-emerald-500/50 hover:text-emerald-400 disabled:opacity-50 transition-colors"
          >
            <Play class="w-2.5 h-2.5" />
            <span>{{ runningDryRun ? (locale === 'zh' ? '演练中...' : 'Running...') : (locale === 'zh' ? '模拟演练' : 'Dry Run') }}</span>
          </button>
        </div>

        <div v-if="checkingHealth" class="py-8 text-center">
          {{ locale === 'zh' ? '正在预检...' : 'Checking...' }}
        </div>
        <template v-else>
          <div v-if="healthReport?.checks?.length" class="space-y-1">
            <div
              v-for="(chk, cIdx) in healthReport.checks"
              :key="`chk_${cIdx}`"
              class="px-2 py-1.5 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/70"
            >
              <div class="flex items-center gap-1.5">
                <span
                  class="w-1.5 h-1.5 rounded-full shrink-0"
                  :class="chk.level === 'error' ? 'bg-rose-400' : chk.level === 'warning' ? 'bg-amber-400' : 'bg-emerald-400'"
                ></span>
                <span class="font-medium text-[var(--tg-text)]">{{ chk.title }}</span>
              </div>
              <div v-if="chk.detail" class="mt-0.5 pl-3 text-[10px]">{{ chk.detail }}</div>
            </div>
          </div>

          <div v-if="diagnosisReport?.findings?.length" class="space-y-1 pt-1 border-t border-[var(--tg-border)]">
            <div
              v-for="finding in diagnosisReport.findings"
              :key="finding.code"
              class="px-2 py-1.5 rounded border border-amber-500/25 bg-amber-500/5 space-y-1"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="font-medium text-amber-400">{{ finding.title }} ({{ finding.occurrences }})</span>
                <button
                  v-if="finding.patch_id"
                  type="button"
                  :disabled="applyingPatchId === finding.patch_id"
                  @click="emit('apply-auto-fix', finding.patch_id)"
                  class="px-1.5 py-0.5 rounded tg-accent-btn text-[10px] shrink-0 disabled:opacity-50"
                >
                  {{ finding.patch_label || (locale === 'zh' ? '一键修复' : 'Auto-fix') }}
                </button>
              </div>
              <div class="text-[10px]">{{ finding.explanation }}</div>
            </div>
          </div>

          <div v-if="dryRunResult" class="space-y-1 pt-1 border-t border-[var(--tg-border)]">
            <div class="text-[10px] font-medium text-emerald-400">
              {{ locale === 'zh' ? '模拟演练轨迹（不发送真实消息）' : 'Dry-Run Trace (No Messages Sent)' }}
            </div>
            <div
              v-for="st in dryRunResult.steps"
              :key="`dr_${st.index}`"
              class="px-2 py-1 rounded bg-[var(--tg-subtle)]/70 font-mono text-[10px] flex items-center justify-between gap-2"
            >
              <span class="truncate text-[var(--tg-text)]">#{{ st.index + 1 }} {{ st.summary || st.type }}</span>
              <span :class="st.status === 'error' ? 'text-rose-400' : st.status === 'stopped' ? 'text-amber-400' : 'text-emerald-400'">
                {{ st.status }}
              </span>
            </div>
          </div>
        </template>
      </div>

      <!-- Live Logs -->
      <div v-else-if="liveLogs.length > 0" class="font-mono space-y-1">
        <div
          v-for="(line, idx) in filteredLiveLogs"
          :key="idx"
          class="leading-relaxed break-all"
          :class="
            isLogErrorLine(line)
              ? 'text-rose-400'
              : line.includes('SUCCESS') || line.includes('成功')
                ? 'text-emerald-400'
                : 'text-[var(--tg-text)]/85'
          "
        >
          {{ line }}
        </div>
        <div v-if="filteredLiveLogs.length === 0" class="py-8 text-center font-sans">
          {{ locale === 'zh' ? '当前筛选条件下无匹配日志' : 'No matching log lines' }}
        </div>
      </div>

      <!-- Recent History -->
      <div v-else-if="recentHistoryLogs.length > 0" class="space-y-1">
        <button
          v-for="item in filteredRecentHistoryLogs"
          :key="item.id"
          type="button"
          @click="emit('open-logs-page')"
          class="w-full text-left px-2 py-1.5 rounded border border-transparent hover:border-[var(--tg-border)] hover:bg-[var(--tg-subtle)] transition-colors"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5 min-w-0">
              <span
                class="w-1.5 h-1.5 rounded-full shrink-0"
                :class="item.success ? 'bg-emerald-400' : 'bg-rose-400'"
              ></span>
              <span class="font-medium text-[var(--tg-text)] truncate">{{ item.task_name }}</span>
              <span class="text-[10px] font-mono truncate">{{ item.account_name }}</span>
            </div>
            <span class="text-[10px] font-mono shrink-0">{{ formatLogTime(item.created_at) }}</span>
          </div>
          <div class="mt-0.5 pl-3 text-[10px] truncate">
            {{ item.summary || item.message || (item.success ? (locale === 'zh' ? '执行成功' : 'Success') : (locale === 'zh' ? '执行失败' : 'Failed')) }}
          </div>
        </button>
        <div v-if="filteredRecentHistoryLogs.length === 0" class="py-8 text-center">
          {{ locale === 'zh' ? '当前筛选条件下无匹配记录' : 'No matching records' }}
        </div>
      </div>

      <div v-else-if="loadingRecentLogs" class="py-12 text-center">
        {{ locale === 'zh' ? '加载中...' : 'Loading...' }}
      </div>
      <div v-else class="py-12 text-center opacity-75">
        {{ locale === 'zh' ? '暂无历史执行记录' : 'No execution logs yet' }}
      </div>
    </div>
  </div>
</template>
