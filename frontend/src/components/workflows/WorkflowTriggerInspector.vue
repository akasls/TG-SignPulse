<script setup lang="ts">
import { type Component } from 'vue'
import { ListChecks, Sparkles, X } from 'lucide-vue-next'
import CustomSelect from '../CustomSelect.vue'
import MultiSelect from '../MultiSelect.vue'
import { useI18n } from '../../composables/useI18n'
import type { WorkflowMonitorConfig, WorkflowTriggerMode } from '../../lib/api'

const { t, locale } = useI18n()

const props = defineProps<{
  triggerIcon: Component
  triggerMode: WorkflowTriggerMode
  targetBots: string[]
  accountOptions: Array<{ label: string; value: string }>
  accountTagCounts?: Array<{ tag: string; count: number }>
  weekdayOptions: Array<{ id: number; zh: string; en: string }>
  webhookTriggerUrl: string
  rotatingWebhook: boolean
  autoProbeLoading?: boolean
  formatTargetChip: (raw: string) => string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'select-trigger-mode', mode: WorkflowTriggerMode): void
  (e: 'open-chat-picker', field: string, opts: { multi?: boolean; allowMe?: boolean; title: string }): void
  (e: 'toggle-schedule-day', dayId: number): void
  (e: 'add-targets'): void
  (e: 'remove-target', index: number): void
  (e: 'paste-targets', ev: ClipboardEvent): void
  (e: 'auto-probe-bot'): void
  (e: 'copy-webhook-url'): void
  (e: 'rotate-webhook-secret'): void
}>()

const monitorConfig = defineModel<WorkflowMonitorConfig>('monitorConfig', { required: true })
const rangeStart = defineModel<string>('rangeStart', { required: true })
const rangeEnd = defineModel<string>('rangeEnd', { required: true })
const scheduleTime = defineModel<string>('scheduleTime', { required: true })
const intervalMinutes = defineModel<number>('intervalMinutes', { required: true })
const scheduleQuietHours = defineModel<string>('scheduleQuietHours', { required: true })
const scheduleDays = defineModel<number[]>('scheduleDays', { required: true })
const targetBotInput = defineModel<string>('targetBotInput', { required: true })
const selectedAccounts = defineModel<string[]>('selectedAccounts', { required: true })
const allAccountsMode = defineModel<boolean>('allAccountsMode', { required: true })
const scheduleEnabled = defineModel<boolean>('scheduleEnabled', { required: true })
const dailyTimesText = defineModel<string>('dailyTimesText', { required: true })
const targetInterval = defineModel<string>('targetInterval', { required: true })
const continueOnTargetError = defineModel<boolean>('continueOnTargetError', { required: true })
const retryFailedAfterMinutes = defineModel<number>('retryFailedAfterMinutes', { required: true })
const maxConsecutiveFailures = defineModel<number>('maxConsecutiveFailures', { required: true })
const accountInterval = defineModel<string>('accountInterval', { required: true })
const shuffleAccounts = defineModel<boolean>('shuffleAccounts', { required: false, default: false })
const maxAccountsPerRun = defineModel<number>('maxAccountsPerRun', { required: false, default: 0 })
const referralMode = defineModel<'off' | 'star' | 'ring'>('referralMode', { required: false, default: 'off' })
const referralVar = defineModel<string>('referralVar', { required: false, default: 'ref_link' })
const autoRescheduleCooldown = defineModel<boolean>('autoRescheduleCooldown', { required: false, default: false })
const snipeEnabled = defineModel<boolean>('snipeEnabled', { required: false, default: false })
const snipeTime = defineModel<string>('snipeTime', { required: false, default: '' })
const tagsText = defineModel<string>('tagsText', { required: false, default: '' })
const webhookEnabled = defineModel<boolean>('webhookEnabled', { required: true })

const toggleTagGroup = (tag: string) => {
  const token = `@tag:${tag}`
  if (allAccountsMode.value) {
    allAccountsMode.value = false
    selectedAccounts.value = [token]
    return
  }
  const idx = selectedAccounts.value.findIndex((x) => x.toLowerCase() === token.toLowerCase())
  if (idx >= 0) {
    const next = [...selectedAccounts.value]
    next.splice(idx, 1)
    selectedAccounts.value = next
    if (next.length === 0) allAccountsMode.value = true
  } else {
    selectedAccounts.value = [...selectedAccounts.value, token]
  }
}

const isTagSelected = (tag: string) =>
  !allAccountsMode.value &&
  selectedAccounts.value.some((x) => x.toLowerCase() === `@tag:${tag}`.toLowerCase())
</script>

<template>
  <div class="flex items-center justify-between px-3.5 h-10 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 shrink-0">
    <div class="flex items-center gap-2 min-w-0">
      <component :is="triggerIcon" class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
      <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ t('workflows.trigger.title') }}</span>
    </div>
    <button
      type="button"
      @click="emit('close')"
      class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center"
      :aria-label="locale === 'zh' ? '关闭配置面板' : 'Close inspector'"
    >
      <X class="w-3.5 h-3.5" />
    </button>
  </div>

  <div class="p-3.5 pb-4 space-y-3.5 overflow-y-auto flex-1 text-left">
    <!-- 1. Trigger Mode -->
    <div class="space-y-1">
      <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '触发方式' : 'Trigger' }}</label>
      <CustomSelect
        :modelValue="triggerMode"
        @update:modelValue="emit('select-trigger-mode', $event as WorkflowTriggerMode)"
        size="xs"
        :options="[
          { value: 'range', label: locale === 'zh' ? '随机时段' : 'Random Window' },
          { value: 'daily', label: locale === 'zh' ? '每日定时' : 'Daily' },
          { value: 'interval', label: locale === 'zh' ? '间隔循环' : 'Interval' },
          { value: 'monitor', label: locale === 'zh' ? '关键词监控' : 'Keyword Monitor' },
          { value: 'manual', label: locale === 'zh' ? '手动执行' : 'Manual' },
        ]"
      />
    </div>

    <!-- Workflow Group Tags -->
    <div class="space-y-1">
      <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '任务分组标签（可选，逗号分隔）' : 'Workflow Tags (optional)' }}</label>
      <input
        v-model="tagsText"
        :placeholder="locale === 'zh' ? '如：机场签到, 空投, 运维清理' : 'e.g. checkin, airdrop, cleanup'"
        class="w-full h-8 px-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      />
    </div>

    <!-- 2A. Monitor Trigger Core Fields -->
    <template v-if="triggerMode === 'monitor'">
      <div class="space-y-2.5">
        <div class="space-y-1">
          <div class="flex items-center justify-between gap-2">
            <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '监听群组 / 频道' : 'Listen Chats' }}</label>
            <button
              type="button"
              @click="emit('open-chat-picker', 'listen_chats', { multi: true, title: locale === 'zh' ? '选择监听目标' : 'Pick Chats' })"
              class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-emerald-500/60 bg-[var(--tg-surface)] transition-colors"
            >
              <ListChecks class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
            </button>
          </div>
          <textarea
            v-model="monitorConfig.listen_chats"
            rows="2"
            :placeholder="locale === 'zh' ? '@群名或ID，留空监听全部' : '@chat or ID, blank = all'"
            class="w-full p-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          ></textarea>
        </div>

        <div class="space-y-1">
          <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '触发关键词' : 'Keywords' }}</label>
          <textarea
            v-model="monitorConfig.keywords"
            rows="2"
            :placeholder="locale === 'zh' ? '逗号分隔，如：抽奖, 红包' : 'Comma separated keywords'"
            class="w-full p-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          ></textarea>
        </div>
      </div>
    </template>

    <!-- 2B. Scheduled / Manual Core Fields -->
    <template v-else>
      <div v-if="triggerMode === 'range'" class="grid grid-cols-2 gap-2">
        <div class="space-y-1">
          <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ t('workflows.trigger.startTime') }}</label>
          <input
            v-model="rangeStart"
            type="time"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ t('workflows.trigger.endTime') }}</label>
          <input
            v-model="rangeEnd"
            type="time"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>

      <div v-else-if="triggerMode === 'daily'" class="space-y-1">
        <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ t('workflows.trigger.time') }}</label>
        <input
          v-model="scheduleTime"
          type="time"
          class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>

      <div v-else-if="triggerMode === 'interval'" class="grid grid-cols-2 gap-2">
        <div class="space-y-1">
          <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '间隔 (分钟)' : 'Interval (min)' }}</label>
          <input
            v-model.number="intervalMinutes"
            type="number"
            min="5"
            max="1440"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '免打扰' : 'Quiet' }}</label>
          <input
            v-model="scheduleQuietHours"
            placeholder="00:00-07:00"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>

      <!-- Repeat Weekdays Directly Below Time Range / Daily Time -->
      <div v-if="triggerMode === 'daily' || triggerMode === 'range'" class="space-y-1">
        <div class="flex items-center justify-between text-[11px] text-[var(--tg-muted)]">
          <span>{{ locale === 'zh' ? '重复周期' : 'Weekdays' }}</span>
          <button v-if="scheduleDays.length > 0" type="button" @click="scheduleDays = []" class="text-[10px] underline hover:text-[var(--tg-text)]">
            {{ locale === 'zh' ? '重置为每天' : 'Reset daily' }}
          </button>
        </div>
        <div class="grid grid-cols-7 gap-1">
          <button
            v-for="wd in weekdayOptions"
            :key="wd.id"
            type="button"
            @click="emit('toggle-schedule-day', wd.id)"
            class="h-7 text-[10px] rounded font-medium"
            :class="scheduleDays.includes(wd.id) ? 'tg-chip-active' : 'tg-chip'"
          >
            {{ locale === 'zh' ? wd.zh : wd.en }}
          </button>
        </div>
      </div>

      <div class="space-y-2">
        <div class="flex items-center justify-between gap-2">
          <label class="text-[11px] font-medium text-[var(--tg-muted)] whitespace-nowrap">
            {{ locale === 'zh' ? '目标机器人 / 群组' : 'Target Bot / Chat' }}
          </label>
          <button
            type="button"
            @click="emit('open-chat-picker', 'targetBots', { multi: true, allowMe: true, title: locale === 'zh' ? '选择目标会话' : 'Pick Target' })"
            class="tg-btn-secondary inline-flex items-center gap-1 h-6 px-2 rounded text-[10px] shrink-0"
          >
            <ListChecks class="w-3 h-3 text-[var(--tg-muted)]" />
            <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
          </button>
        </div>

        <div v-if="targetBots.length > 0" class="flex flex-wrap gap-1.5">
          <span
            v-for="(tb, tbIdx) in targetBots"
            :key="`tb_${tbIdx}_${tb}`"
            class="inline-flex items-center gap-1 max-w-full px-2 py-0.5 rounded text-[11px] font-mono bg-[var(--tg-subtle)] text-[var(--tg-text)] border border-[var(--tg-border)]"
            :title="tb"
          >
            <span class="truncate max-w-[180px]">{{ formatTargetChip(tb) }}</span>
            <button
              type="button"
              @click="emit('remove-target', tbIdx)"
              class="text-[var(--tg-muted)] hover:text-rose-400 shrink-0"
              :aria-label="locale === 'zh' ? '移除目标' : 'Remove target'"
            >
              <X class="w-3 h-3" />
            </button>
          </span>
        </div>

        <div class="flex gap-1.5">
          <input
            v-model="targetBotInput"
            @keydown.enter.prevent="emit('add-targets')"
            @paste="emit('paste-targets', $event)"
            :placeholder="locale === 'zh' ? '输入 @bot 或群 ID' : '@bot or Chat ID'"
            class="tg-input flex-1 min-w-0 h-8 px-2.5 text-xs font-mono rounded"
          />
          <button
            type="button"
            @click="emit('add-targets')"
            :disabled="!targetBotInput.trim()"
            class="tg-btn-secondary h-8 px-3 rounded text-xs shrink-0 disabled:opacity-40"
          >
            {{ locale === 'zh' ? '添加' : 'Add' }}
          </button>
        </div>

        <button
          v-if="targetBots.length > 0 || targetBotInput.trim()"
          type="button"
          @click="emit('auto-probe-bot')"
          :disabled="autoProbeLoading"
          class="tg-btn-soft w-full h-8 px-2.5 rounded text-[11px] inline-flex items-center justify-center gap-1.5 disabled:opacity-50"
        >
          <Sparkles class="w-3.5 h-3.5 shrink-0" />
          <span>
            {{
              autoProbeLoading
                ? (locale === 'zh' ? '正在发送 /start 并探测机器人菜单...' : 'Probing bot menu...')
                : (locale === 'zh' ? '一键探测并自动生成步骤' : 'Auto-Probe & Build Steps')
            }}
          </span>
        </button>
      </div>
    </template>

    <!-- 3. Account Multi-Select -->
    <div class="space-y-1">
      <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ t('workflows.linkedAccounts') }}</label>
      <MultiSelect
        v-model="selectedAccounts"
        :options="accountOptions"
        :allMode="allAccountsMode"
        @update:allMode="allAccountsMode = $event"
      />
      <div v-if="accountTagCounts?.length" class="pt-1 space-y-1">
        <div class="flex flex-wrap items-center gap-1">
          <button
            v-for="tg in accountTagCounts"
            :key="`dyn_tag_${tg.tag}`"
            type="button"
            @click="toggleTagGroup(tg.tag)"
            class="px-1.5 py-0.5 rounded text-[10px] font-mono border transition-colors cursor-pointer"
            :class="
              isTagSelected(tg.tag)
                ? 'border-[var(--tg-accent)] bg-[var(--tg-accent-soft)] text-[var(--tg-accent)] font-medium'
                : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
            "
          >
            #{{ tg.tag }} ({{ tg.count }})
          </button>
        </div>
        <p class="text-[10px] text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '点击标签可动态绑定，新号打标签后自动纳入调度。' : 'Click a #tag for dynamic binding; newly tagged accounts join automatically.' }}
        </p>
      </div>
    </div>

    <!-- Enable Toggle (Top-Level, Clean) -->
    <label
      v-if="triggerMode !== 'manual'"
      class="flex items-center justify-between gap-2 pt-2 border-t border-[var(--tg-border)] text-xs text-[var(--tg-text)] cursor-pointer select-none"
    >
      <span>{{ triggerMode === 'monitor' ? (locale === 'zh' ? '启用实时监控' : 'Enable monitor') : t('workflows.trigger.enabled') }}</span>
      <input type="checkbox" v-model="scheduleEnabled" class="accent-emerald-500 w-3.5 h-3.5" />
    </label>

    <!-- Advanced Settings (Collapsed by Default) -->
    <details class="pt-2 border-t border-[var(--tg-border)]">
      <summary class="text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none">
        {{ locale === 'zh' ? '高级选项（补跑、熔断、Webhook 等）' : 'Advanced (Retry, Webhook, etc.)' }}
      </summary>
      <div class="mt-2.5 space-y-2.5">

        <!-- Daily Multi-Slots -->
        <div v-if="triggerMode === 'daily'" class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '每日多时段（选填）' : 'Multiple Slots' }}</label>
          <input
            v-model="dailyTimesText"
            placeholder="08:00, 12:30, 21:00"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>

        <!-- Monitor Advanced -->
        <template v-if="triggerMode === 'monitor'">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '屏蔽关键词' : 'Exclude Keywords' }}</label>
            <input
              v-model="monitorConfig.exclude_keywords"
              :placeholder="locale === 'zh' ? '广告, 已结束' : 'ads, ended'"
              class="w-full h-8 px-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="grid grid-cols-2 gap-2">
            <CustomSelect
              v-model="monitorConfig.match_mode"
              size="xs"
              :options="[
                { value: 'contains', label: locale === 'zh' ? '包含' : 'Contains' },
                { value: 'exact', label: locale === 'zh' ? '精确' : 'Exact' },
                { value: 'regex', label: locale === 'zh' ? '正则' : 'Regex' },
              ]"
            />
            <input
              v-model.number="monitorConfig.cooldown_seconds"
              type="number"
              min="0"
              max="3600"
              :placeholder="locale === 'zh' ? '冷却(秒)' : 'Cooldown(s)'"
              class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="flex flex-wrap gap-x-3 gap-y-1.5 text-[11px] text-[var(--tg-text)]">
            <label class="flex items-center gap-1 cursor-pointer">
              <input type="checkbox" v-model="monitorConfig.ignore_self" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '忽略自己' : 'Ignore self' }}</span>
            </label>
            <label class="flex items-center gap-1 cursor-pointer">
              <input type="checkbox" v-model="monitorConfig.ignore_bots" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '忽略机器人' : 'Ignore bots' }}</span>
            </label>
          </div>
          <div class="grid grid-cols-2 gap-2 pt-1">
            <div class="space-y-1">
              <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '跨群去重(分钟)' : 'Dedup (min)' }}</label>
              <input
                v-model.number="monitorConfig.dedup_window_minutes"
                type="number"
                min="0"
                max="10080"
                placeholder="0"
                class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '去重提取正则' : 'Dedup Regex' }}</label>
              <input
                v-model="monitorConfig.dedup_regex"
                :placeholder="locale === 'zh' ? '可选，如兑换码' : 'Optional code regex'"
                class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
          </div>
          <div class="grid grid-cols-2 gap-1.5 pt-1">
            <div class="space-y-1">
              <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '多号分发策略' : 'Dispatch Mode' }}</label>
              <CustomSelect
                :modelValue="monitorConfig.dispatch_mode || 'all'"
                @update:modelValue="monitorConfig.dispatch_mode = ($event as 'all' | 'race' | 'round_robin')"
                size="xs"
                :options="[
                  { value: 'all', label: locale === 'zh' ? '全部触发' : 'All' },
                  { value: 'race', label: locale === 'zh' ? '竞速抢码' : 'Race' },
                  { value: 'round_robin', label: locale === 'zh' ? '轮询分摊' : 'Round-Robin' },
                ]"
              />
            </div>
            <div v-if="monitorConfig.dispatch_mode === 'race'" class="space-y-1">
              <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '并发抢码号数' : 'Max Racers' }}</label>
              <input
                v-model.number="monitorConfig.race_max_accounts"
                type="number"
                min="1"
                max="10"
                placeholder="3"
                class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <label v-else-if="monitorConfig.dispatch_mode === 'round_robin'" class="flex items-end pb-1.5 gap-1.5 text-[11px] text-[var(--tg-text)] cursor-pointer select-none">
              <input type="checkbox" v-model="monitorConfig.rr_once_per_day" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '每号每日限1次' : 'Once/day/acc' }}</span>
            </label>
          </div>
        </template>

        <!-- Multi-target interval -->
        <div v-if="targetBots.length > 1" class="space-y-1.5 pt-1 border-t border-[var(--tg-border)]">
          <input
            v-model="targetInterval"
            :placeholder="locale === 'zh' ? '多目标间隔(秒) 如 2-5' : 'Target delay (s)'"
            class="w-full h-8 px-2 rounded text-xs font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
          <label class="flex items-center gap-1.5 text-[11px] text-[var(--tg-text)] cursor-pointer">
            <input type="checkbox" v-model="continueOnTargetError" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '单目标失败继续下一个' : 'Continue on error' }}</span>
          </label>
        </div>

        <!-- Retry & Circuit Breaker -->
        <div v-if="triggerMode === 'daily' || triggerMode === 'range'" class="grid grid-cols-2 gap-1.5">
          <CustomSelect
            v-model="retryFailedAfterMinutes"
            size="xs"
            :options="[
              { value: 0, label: locale === 'zh' ? '不补跑' : 'No retry' },
              { value: 10, label: locale === 'zh' ? '10分补跑' : 'Retry 10m' },
              { value: 30, label: locale === 'zh' ? '30分补跑' : 'Retry 30m' },
            ]"
          />
          <CustomSelect
            v-model="maxConsecutiveFailures"
            size="xs"
            :options="[
              { value: 0, label: locale === 'zh' ? '不熔断' : 'No pause' },
              { value: 3, label: locale === 'zh' ? '连错3次停' : 'Pause 3x' },
              { value: 5, label: locale === 'zh' ? '连错5次停' : 'Pause 5x' },
            ]"
          />
        </div>

        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.accountInterval') }}</label>
          <input
            v-model="accountInterval"
            :placeholder="t('workflows.accountIntervalPlaceholder')"
            class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
          <label class="flex items-center gap-2 pt-1 text-[11px] text-[var(--tg-text)] cursor-pointer select-none">
            <input type="checkbox" v-model="shuffleAccounts" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '多号乱序执行（防风控特征）' : 'Shuffle account order per run' }}</span>
          </label>
          <div class="flex items-center gap-2 pt-1 text-[11px]">
            <label class="text-[var(--tg-muted)] shrink-0">{{ locale === 'zh' ? '单波次最多执行号数（0=全量）' : 'Max accounts per run (0=all)' }}</label>
            <input v-model.number="maxAccountsPerRun" type="number" min="0" max="500" class="w-20 h-7 px-2 font-mono text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
          </div>
          <div class="grid grid-cols-2 gap-1.5 pt-1">
            <div class="space-y-1">
              <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '多号互助编排' : 'Referral Matrix' }}</label>
              <CustomSelect
                v-model="referralMode"
                size="xs"
                :options="[
                  { value: 'off', label: locale === 'zh' ? '关闭' : 'Off' },
                  { value: 'star', label: locale === 'zh' ? '星型助主号' : 'Star (Master)' },
                  { value: 'ring', label: locale === 'zh' ? '环形互助' : 'Ring' },
                ]"
              />
            </div>
            <div v-if="referralMode !== 'off'" class="space-y-1">
              <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '助力码变量名' : 'Referral Var' }}</label>
              <input
                v-model="referralVar"
                :placeholder="locale === 'zh' ? '例如：助力码' : 'ref_link'"
                class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
          </div>
          <label class="flex items-center gap-2 pt-1 text-[11px] text-[var(--tg-text)] cursor-pointer select-none">
            <input type="checkbox" v-model="autoRescheduleCooldown" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '动态冷却自动预约（解析 Bot 倒计时）' : 'Auto-reschedule on Bot cooldown' }}</span>
          </label>
          <div v-if="triggerMode === 'daily'" class="space-y-1 pt-1">
            <label class="flex items-center gap-2 text-[11px] text-[var(--tg-text)] cursor-pointer select-none">
              <input type="checkbox" v-model="snipeEnabled" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '精准卡点抢兑（提前 5s 预热）' : 'Precision Snipe (5s pre-warm)' }}</span>
            </label>
            <input
              v-if="snipeEnabled"
              v-model="snipeTime"
              placeholder="00:00:00"
              class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
        </div>

        <!-- Inbound Signed Webhook Trigger -->
        <div class="pt-1.5 border-t border-[var(--tg-border)] space-y-1.5">
          <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
            <input type="checkbox" v-model="webhookEnabled" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? 'Webhook 外部触发' : 'Inbound Webhook' }}</span>
          </label>
          <div v-if="webhookEnabled && webhookTriggerUrl" class="flex items-center gap-1">
            <button
              type="button"
              @click="emit('copy-webhook-url')"
              class="flex-1 h-7 rounded text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-emerald-500/60 transition-colors"
            >
              {{ locale === 'zh' ? '复制地址' : 'Copy URL' }}
            </button>
            <button
              type="button"
              @click="emit('rotate-webhook-secret')"
              :disabled="rotatingWebhook"
              class="h-7 px-2 rounded text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-muted)] hover:text-amber-400 transition-colors"
            >
              {{ rotatingWebhook ? '...' : (locale === 'zh' ? '轮换' : 'Rotate') }}
            </button>
          </div>
        </div>
      </div>
    </details>
  </div>
</template>
