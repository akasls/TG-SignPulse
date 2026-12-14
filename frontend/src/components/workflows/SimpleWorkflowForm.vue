<script setup lang="ts">
import { ref, computed } from 'vue'
import {
  Sparkles,
  Clock,
  Radio,
  Hand,
  Plus,
  ArrowUp,
  ArrowDown,
  Trash2,
  X,
  ListChecks,
  SlidersHorizontal,
  Play,
  Save,
  ChevronDown,
  Loader2,
  MessageSquare,
} from 'lucide-vue-next'
import MultiSelect from '../MultiSelect.vue'
import CustomSelect from '../CustomSelect.vue'
import { getMeta, type NodeMeta, type StarterScenario } from './workflowNodeCatalog'
import type {
  WorkflowMonitorConfig,
  WorkflowStep,
  WorkflowStepType,
  WorkflowTriggerMode,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'

const { t, locale } = useI18n()

const props = defineProps<{
  triggerMode: WorkflowTriggerMode
  scheduleTime: string
  dailyTimesText: string
  rangeStart: string
  rangeEnd: string
  intervalMinutes: number
  scheduleQuietHours: string
  scheduleDays: number[]
  retryFailedAfterMinutes: number
  maxConsecutiveFailures: number
  webhookEnabled: boolean
  webhookTriggerUrl: string
  rotatingWebhook: boolean
  scheduleEnabled: boolean
  targetBots: string[]
  targetBotInput: string
  autoStartTarget: boolean
  monitorConfig: WorkflowMonitorConfig
  selectedAccounts: string[]
  allAccountsMode: boolean
  accountOptions: { label: string; value: string }[]
  accountInterval: string
  orderedNodes: WorkflowStep[]
  nodePalette: NodeMeta[]
  starterScenarios: StarterScenario[]
  canvasAiPrompt: string
  canvasAiLoading: boolean
  saving: boolean
  formatTargetChip: (raw: string) => string
  weekdayOptions: { id: number; zh: string; en: string }[]
}>()

const emit = defineEmits<{
  (e: 'update:triggerMode', val: WorkflowTriggerMode): void
  (e: 'update:scheduleTime', val: string): void
  (e: 'update:dailyTimesText', val: string): void
  (e: 'update:rangeStart', val: string): void
  (e: 'update:rangeEnd', val: string): void
  (e: 'update:intervalMinutes', val: number): void
  (e: 'update:scheduleQuietHours', val: string): void
  (e: 'update:retryFailedAfterMinutes', val: number): void
  (e: 'update:maxConsecutiveFailures', val: number): void
  (e: 'update:webhookEnabled', val: boolean): void
  (e: 'update:scheduleEnabled', val: boolean): void
  (e: 'update:targetBotInput', val: string): void
  (e: 'update:autoStartTarget', val: boolean): void
  (e: 'update:selectedAccounts', val: string[]): void
  (e: 'update:allAccountsMode', val: boolean): void
  (e: 'update:accountInterval', val: string): void
  (e: 'update:canvasAiPrompt', val: string): void
  (e: 'toggle-schedule-day', day: number): void
  (e: 'reset-schedule-days'): void
  (e: 'add-target'): void
  (e: 'paste-target', ev: ClipboardEvent): void
  (e: 'remove-target', idx: number): void
  (e: 'open-chat-picker', field: string, opts?: { multi?: boolean; allowMe?: boolean; title?: string }): void
  (e: 'apply-starter', scenario: StarterScenario): void
  (e: 'append-step', type: WorkflowStepType): void
  (e: 'move-step', idx: number, delta: -1 | 1): void
  (e: 'delete-step', id: string): void
  (e: 'open-step-in-canvas', id: string): void
  (e: 'run-ai-generate'): void
  (e: 'open-chat-drawer'): void
  (e: 'copy-webhook-url'): void
  (e: 'rotate-webhook-secret'): void
  (e: 'submit', runAfter: boolean): void
}>()

const showMoreSteps = ref(false)
const showAdvanced = ref(false)

const isScheduled = computed(() =>
  props.triggerMode === 'daily' || props.triggerMode === 'range' || props.triggerMode === 'interval'
)

const primaryTriggerGroup = computed<'scheduled' | 'monitor' | 'manual'>(() => {
  if (props.triggerMode === 'monitor') return 'monitor'
  if (props.triggerMode === 'manual') return 'manual'
  return 'scheduled'
})

const selectTriggerGroup = (group: 'scheduled' | 'monitor' | 'manual') => {
  if (group === 'monitor') {
    emit('update:triggerMode', 'monitor')
  } else if (group === 'manual') {
    emit('update:triggerMode', 'manual')
  } else if (!isScheduled.value) {
    emit('update:triggerMode', 'range')
  }
}

const commonStepTypes = computed<WorkflowStepType[]>(() =>
  props.triggerMode === 'monitor'
    ? ['forward_message', 'push_notify', 'reply_message', 'ai_reply', 'send_message']
    : ['click_button', 'send_message', 'verify_group', 'check_result', 'push_notify']
)

const primaryPalette = computed(() =>
  commonStepTypes.value
    .map((tp) => props.nodePalette.find((item) => item.type === tp))
    .filter((x): x is NodeMeta => Boolean(x))
)

const extraPalette = computed(() =>
  props.nodePalette.filter((item) => !commonStepTypes.value.includes(item.type))
)

const hasAdvancedCustomized = computed(() =>
  Boolean(
    props.dailyTimesText.trim() ||
      props.scheduleDays.length > 0 ||
      props.retryFailedAfterMinutes > 0 ||
      props.maxConsecutiveFailures > 0 ||
      props.webhookEnabled ||
      props.scheduleQuietHours.trim()
  )
)
</script>

<template>
  <div class="flex-1 overflow-y-auto bg-[var(--tg-bg)] px-3 sm:px-6 py-5">
    <div class="max-w-2xl mx-auto space-y-5 pb-10">
      <!-- Optional 1-Line AI Assistant Banner -->
      <div class="rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] p-3.5 shadow-xs space-y-2">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-1.5 text-xs font-semibold text-[var(--tg-text)]">
            <Sparkles class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
            <span>{{ locale === 'zh' ? '偷懒神器：一句话帮你填好下面全部配置' : 'AI Quick Fill' }}</span>
          </div>
          <button
            v-if="triggerMode !== 'monitor'"
            type="button"
            @click="emit('open-chat-drawer')"
            class="inline-flex items-center gap-1 text-[11px] text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
          >
            <MessageSquare class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '边聊边录步骤' : 'Record from Chat' }}</span>
          </button>
        </div>
        <div class="flex items-center gap-2">
          <input
            :value="canvasAiPrompt"
            @input="emit('update:canvasAiPrompt', ($event.target as HTMLInputElement).value)"
            @keydown.enter.prevent="emit('run-ai-generate')"
            :placeholder="locale === 'zh' ? '例如：每天早 8 点给 @emby_bot 点「签到」并推送结果' : 'e.g. Daily 8:00 click Check-in on @emby_bot'"
            class="flex-1 min-w-0 h-9 px-3 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
          />
          <button
            type="button"
            @click="emit('run-ai-generate')"
            :disabled="canvasAiLoading || !canvasAiPrompt.trim()"
            class="h-9 px-3.5 rounded-xl text-xs font-medium tg-accent-btn inline-flex items-center gap-1.5 shrink-0 disabled:opacity-45"
          >
            <Loader2 v-if="canvasAiLoading" class="w-3.5 h-3.5 animate-spin" />
            <Sparkles v-else class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '一键生成' : 'Generate' }}</span>
          </button>
        </div>
      </div>

      <!-- ==================== STEP 1: WHEN & WHO ==================== -->
      <section class="rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] p-4 sm:p-5 space-y-4 shadow-xs">
        <div class="flex items-center gap-2.5">
          <span class="w-6 h-6 rounded-full bg-[#0088cc] text-white text-xs font-bold flex items-center justify-center shrink-0">1</span>
          <div>
            <h3 class="text-sm font-semibold text-[var(--tg-text)]">
              {{ locale === 'zh' ? '什么时候执行 & 找谁执行' : 'When to Run & Target' }}
            </h3>
            <p class="text-[11px] text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '先选任务类型，再填目标机器人/群组即可' : 'Pick a trigger type and target bot or chat' }}
            </p>
          </div>
        </div>

        <!-- 3 Simple Scenario Cards -->
        <div class="grid grid-cols-3 gap-2">
          <button
            type="button"
            @click="selectTriggerGroup('scheduled')"
            class="p-3 rounded-xl border text-left transition-all space-y-1"
            :class="
              primaryTriggerGroup === 'scheduled'
                ? 'border-[#0088cc] bg-[#e5f3fb]/60 dark:bg-[#2b5278]/40 text-[#0077b5] dark:text-[#e8f4ff]'
                : 'border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 text-[var(--tg-text)] hover:border-[#0088cc]/50'
            "
          >
            <Clock class="w-4 h-4" />
            <div class="text-xs font-semibold">{{ locale === 'zh' ? '定时执行' : 'Scheduled' }}</div>
            <div class="text-[10px] opacity-75">{{ locale === 'zh' ? '每天自动签到打卡' : 'Daily or interval' }}</div>
          </button>

          <button
            type="button"
            @click="selectTriggerGroup('monitor')"
            class="p-3 rounded-xl border text-left transition-all space-y-1"
            :class="
              primaryTriggerGroup === 'monitor'
                ? 'border-[#0088cc] bg-[#e5f3fb]/60 dark:bg-[#2b5278]/40 text-[#0077b5] dark:text-[#e8f4ff]'
                : 'border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 text-[var(--tg-text)] hover:border-[#0088cc]/50'
            "
          >
            <Radio class="w-4 h-4" />
            <div class="text-xs font-semibold">{{ locale === 'zh' ? '关键词监控' : 'Monitor' }}</div>
            <div class="text-[10px] opacity-75">{{ locale === 'zh' ? '盯群消息自动触发' : 'Watch chat keywords' }}</div>
          </button>

          <button
            type="button"
            @click="selectTriggerGroup('manual')"
            class="p-3 rounded-xl border text-left transition-all space-y-1"
            :class="
              primaryTriggerGroup === 'manual'
                ? 'border-[#0088cc] bg-[#e5f3fb]/60 dark:bg-[#2b5278]/40 text-[#0077b5] dark:text-[#e8f4ff]'
                : 'border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 text-[var(--tg-text)] hover:border-[#0088cc]/50'
            "
          >
            <Hand class="w-4 h-4" />
            <div class="text-xs font-semibold">{{ locale === 'zh' ? '手动运行' : 'Manual' }}</div>
            <div class="text-[10px] opacity-75">{{ locale === 'zh' ? '需要时点一下执行' : 'Run on demand' }}</div>
          </button>
        </div>

        <!-- Schedule Time Config (only when Scheduled) -->
        <div v-if="primaryTriggerGroup === 'scheduled'" class="p-3 rounded-xl bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] space-y-3">
          <div class="flex flex-wrap items-center gap-1.5">
            <button
              v-for="sub in [
                { id: 'range', zh: '随机时段（推荐防风控）', en: 'Random Window' },
                { id: 'daily', zh: '每天固定时间', en: 'Fixed Time' },
                { id: 'interval', zh: '每隔几分钟/小时', en: 'Interval' },
              ]"
              :key="sub.id"
              type="button"
              @click="emit('update:triggerMode', sub.id as WorkflowTriggerMode)"
              class="px-2.5 py-1 rounded-lg text-[11px] font-medium transition-colors"
              :class="
                triggerMode === sub.id
                  ? 'bg-[#0088cc] text-white'
                  : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border border-[var(--tg-border)] hover:text-[var(--tg-text)]'
              "
            >
              {{ locale === 'zh' ? sub.zh : sub.en }}
            </button>
          </div>

          <div v-if="triggerMode === 'range'" class="grid grid-cols-2 gap-3">
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '最早开始时间' : 'Start' }}</label>
              <input
                :value="rangeStart"
                @input="emit('update:rangeStart', ($event.target as HTMLInputElement).value)"
                type="time"
                class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '最晚结束时间' : 'End' }}</label>
              <input
                :value="rangeEnd"
                @input="emit('update:rangeEnd', ($event.target as HTMLInputElement).value)"
                type="time"
                class="w-full h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>
          </div>

          <div v-else-if="triggerMode === 'daily'" class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '每天执行时间' : 'Daily Time' }}</label>
            <input
              :value="scheduleTime"
              @input="emit('update:scheduleTime', ($event.target as HTMLInputElement).value)"
              type="time"
              class="w-full sm:w-48 h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>

          <div v-else-if="triggerMode === 'interval'" class="flex flex-wrap items-center gap-2">
            <span class="text-xs text-[var(--tg-muted)]">{{ locale === 'zh' ? '每隔' : 'Every' }}</span>
            <input
              :value="intervalMinutes"
              @input="emit('update:intervalMinutes', Number(($event.target as HTMLInputElement).value || 60))"
              type="number"
              min="5"
              max="1440"
              class="w-24 h-9 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
            <span class="text-xs text-[var(--tg-muted)]">{{ locale === 'zh' ? '分钟执行一次' : 'minutes' }}</span>
            <div class="flex items-center gap-1 ml-auto">
              <button
                v-for="p in [30, 60, 120, 360]"
                :key="p"
                type="button"
                @click="emit('update:intervalMinutes', p)"
                class="px-2 py-1 rounded-lg text-[10px] font-mono border"
                :class="intervalMinutes === p ? 'bg-[#e5f3fb] dark:bg-[#2b5278] border-[#0088cc]/50 text-[#0077b5] dark:text-[#e8f4ff]' : 'bg-[var(--tg-surface)] border-[var(--tg-border)] text-[var(--tg-muted)]'"
              >
                {{ p >= 60 ? `${p / 60}h` : `${p}m` }}
              </button>
            </div>
          </div>
        </div>

        <!-- Monitor Rules (only when Monitor) -->
        <div v-if="primaryTriggerGroup === 'monitor'" class="space-y-3 p-3.5 rounded-xl bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)]">
          <div class="space-y-1.5">
            <div class="flex items-center justify-between gap-2">
              <label class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '监听哪些群/频道（留空=监听全部）' : 'Chats to Watch (empty = all)' }}</label>
              <button
                type="button"
                @click="emit('open-chat-picker', 'listen_chats', { multi: true, title: locale === 'zh' ? '选择要监听的群组/频道' : 'Pick Chats' })"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[#0088cc] dark:text-[#5eb5f7] border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:border-[#0088cc]"
              >
                <ListChecks class="w-3 h-3" />
                <span>{{ locale === 'zh' ? '从列表选' : 'Pick' }}</span>
              </button>
            </div>
            <input
              v-model="monitorConfig.listen_chats"
              :placeholder="locale === 'zh' ? '例如：@group1, -100123456789（留空监听全部会话）' : '@group1, -100...'"
              class="w-full h-9 px-3 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>
          <div class="space-y-1.5">
            <label class="text-xs font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '触发关键词（多个用逗号隔开）' : 'Trigger Keywords' }}</label>
            <input
              v-model="monitorConfig.keywords"
              :placeholder="locale === 'zh' ? '例如：抽奖, 红包, 兑换码, 限免' : 'e.g. giveaway, promo'"
              class="w-full h-9 px-3 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>
          <div class="space-y-1.5">
            <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '屏蔽关键词（选填，含这些词不触发）' : 'Exclude Keywords (optional)' }}</label>
            <input
              v-model="monitorConfig.exclude_keywords"
              :placeholder="locale === 'zh' ? '例如：广告, 已结束' : 'e.g. ad, expired'"
              class="w-full h-8 px-3 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>
        </div>

        <!-- Target Bot / Chat (when Scheduled or Manual) -->
        <div v-else class="space-y-2">
          <div class="flex items-center justify-between gap-2">
            <label class="text-xs font-medium text-[var(--tg-text)]">
              {{ locale === 'zh' ? '目标机器人 / 群组' : 'Target Bot / Chat' }}
            </label>
            <button
              type="button"
              @click="emit('open-chat-picker', 'targetBots', { multi: true, allowMe: true, title: locale === 'zh' ? '选择目标机器人 / 群组' : 'Pick Target' })"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] text-[#0088cc] dark:text-[#5eb5f7] border border-[var(--tg-border)] bg-[var(--tg-subtle)] hover:border-[#0088cc] transition-colors"
            >
              <ListChecks class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '从会话列表选' : 'Pick Chat' }}</span>
            </button>
          </div>

          <div v-if="targetBots.length > 0" class="flex flex-wrap gap-1.5">
            <span
              v-for="(tb, idx) in targetBots"
              :key="`stb_${idx}_${tb}`"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-mono bg-[#e5f3fb]/70 dark:bg-[#2b5278]/50 text-[#0077b5] dark:text-[#e8f4ff] border border-[#0088cc]/25"
            >
              <span>{{ formatTargetChip(tb) }}</span>
              <button type="button" @click="emit('remove-target', idx)" class="hover:text-rose-500">
                <X class="w-3 h-3" />
              </button>
            </span>
          </div>

          <div class="flex gap-2">
            <input
              :value="targetBotInput"
              @input="emit('update:targetBotInput', ($event.target as HTMLInputElement).value)"
              @keydown.enter.prevent="emit('add-target')"
              @paste="emit('paste-target', $event)"
              :placeholder="locale === 'zh' ? '输入 @机器人用户名 或群链接，回车添加（支持多个）' : 'Enter @bot or chat link, Enter to add'"
              class="flex-1 min-w-0 h-9 px-3 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
            <button
              type="button"
              @click="emit('add-target')"
              :disabled="!targetBotInput.trim()"
              class="h-9 px-3.5 rounded-xl text-xs font-medium border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] disabled:opacity-40"
            >
              {{ locale === 'zh' ? '添加' : 'Add' }}
            </button>
          </div>

          <label class="inline-flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer select-none pt-0.5">
            <input
              type="checkbox"
              :checked="autoStartTarget"
              @change="emit('update:autoStartTarget', ($event.target as HTMLInputElement).checked)"
              class="accent-[#0088cc] dark:accent-[#5eb5f7]"
            />
            <span>{{ locale === 'zh' ? '执行前自动先给机器人发一次 /start（需要唤醒菜单时勾选）' : 'Send /start before running steps' }}</span>
          </label>
        </div>

        <!-- Account Selector -->
        <div class="space-y-1.5 pt-2 border-t border-[var(--tg-border)]">
          <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '使用哪些 Telegram 账号执行' : 'Accounts to Run' }}</label>
          <MultiSelect
            :modelValue="selectedAccounts"
            @update:modelValue="emit('update:selectedAccounts', $event)"
            :options="accountOptions"
            :allMode="allAccountsMode"
            @update:allMode="emit('update:allAccountsMode', $event)"
          />
        </div>
      </section>

      <!-- ==================== STEP 2: ACTIONS LIST ==================== -->
      <section class="rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] p-4 sm:p-5 space-y-4 shadow-xs">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-2.5">
            <span class="w-6 h-6 rounded-full bg-[#0088cc] text-white text-xs font-bold flex items-center justify-center shrink-0">2</span>
            <div>
              <h3 class="text-sm font-semibold text-[var(--tg-text)]">
                {{ locale === 'zh' ? '依次要做什么动作' : 'Steps to Perform' }}
              </h3>
              <p class="text-[11px] text-[var(--tg-muted)]">
                {{ locale === 'zh' ? '按从上到下顺序执行，直接填写即可' : 'Executed from top to bottom' }}
              </p>
            </div>
          </div>
          <span v-if="orderedNodes.length > 0" class="text-[11px] font-mono text-[var(--tg-muted)]">
            {{ locale === 'zh' ? `共 ${orderedNodes.length} 步` : `${orderedNodes.length} steps` }}
          </span>
        </div>

        <!-- Empty Quick Starters -->
        <div v-if="orderedNodes.length === 0" class="space-y-2.5">
          <div class="text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '不知道怎么填？点下面任意一个常用场景一键铺好：' : 'Pick a starter scenario to fill steps automatically:' }}
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <button
              v-for="sc in starterScenarios"
              :key="`s_sc_${sc.id}`"
              type="button"
              @click="emit('apply-starter', sc)"
              class="p-3 rounded-xl bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] hover:border-[#0088cc] text-left transition-colors"
            >
              <div class="text-xs font-semibold text-[var(--tg-text)]">{{ locale === 'zh' ? sc.titleZh : sc.titleEn }}</div>
              <div class="text-[11px] text-[var(--tg-muted)] mt-0.5 leading-relaxed">{{ locale === 'zh' ? sc.descZh : sc.descEn }}</div>
            </button>
          </div>
        </div>

        <!-- Inline Step Cards -->
        <div v-else class="space-y-3">
          <div
            v-for="(node, idx) in orderedNodes"
            :key="`simple_${node.id}`"
            class="rounded-xl bg-[var(--tg-subtle)]/55 border border-[var(--tg-border)] p-3.5 space-y-3 transition-colors hover:border-[#0088cc]/40"
          >
            <!-- Card Header -->
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-2 min-w-0">
                <span class="w-5 h-5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[10px] font-mono font-semibold text-[var(--tg-muted)] flex items-center justify-center shrink-0">
                  {{ idx + 1 }}
                </span>
                <component :is="getMeta(node.type).icon" class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7] shrink-0" />
                <span class="text-xs font-semibold text-[var(--tg-text)] truncate">
                  {{ t(`workflows.step.${node.type}`) }}
                </span>
              </div>
              <div class="flex items-center gap-0.5 shrink-0">
                <button
                  type="button"
                  :disabled="idx === 0"
                  @click="emit('move-step', idx, -1)"
                  :title="locale === 'zh' ? '上移' : 'Up'"
                  class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-25"
                >
                  <ArrowUp class="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  :disabled="idx === orderedNodes.length - 1"
                  @click="emit('move-step', idx, 1)"
                  :title="locale === 'zh' ? '下移' : 'Down'"
                  class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-25"
                >
                  <ArrowDown class="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  @click="emit('open-step-in-canvas', node.id)"
                  :title="locale === 'zh' ? '在专业画布中调整更多高级参数' : 'More options in Pro Canvas'"
                  class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-[#0088cc]"
                >
                  <SlidersHorizontal class="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  @click="emit('delete-step', node.id)"
                  :title="locale === 'zh' ? '删除步骤' : 'Delete'"
                  class="p-1 rounded-lg text-[var(--tg-muted)] hover:text-rose-500"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            <!-- Inline Fields by Step Type -->
            <div v-if="node.type === 'click_button'" class="space-y-2">
              <input
                v-model="node.button_text"
                :placeholder="locale === 'zh' ? '填写按钮上的文字，如：签到、领取奖励' : 'Button text e.g. Check-in'"
                class="w-full h-9 px-3 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
              <label class="inline-flex items-center gap-2 text-[11px] text-[var(--tg-muted)] cursor-pointer">
                <input type="checkbox" v-model="node.optional" class="accent-[#0088cc]" />
                <span>{{ locale === 'zh' ? '找不到按钮时不报错，继续下一步' : 'Ignore if button not found' }}</span>
              </label>
            </div>

            <div v-else-if="node.type === 'send_message'" class="space-y-1.5">
              <textarea
                v-model="node.text"
                rows="2"
                :placeholder="locale === 'zh' ? '要发送的消息或命令，例如：/checkin 或 签到' : 'Message or command e.g. /checkin'"
                class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>

            <div v-else-if="node.type === 'verify_group'" class="flex items-center justify-between gap-2 text-xs text-[var(--tg-muted)]">
              <span>{{ locale === 'zh' ? '自动识别并完成按钮 / 算术 / AI 图形验证码' : 'Auto-solve button, math, or AI image captcha' }}</span>
              <label class="inline-flex items-center gap-1.5 shrink-0 cursor-pointer text-[var(--tg-text)]">
                <input type="checkbox" v-model="node.use_ai" class="accent-[#0088cc]" />
                <span>AI 识图</span>
              </label>
            </div>

            <div v-else-if="node.type === 'check_result'" class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div class="space-y-1">
                <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '成功关键词（逗号隔开）' : 'Success keywords' }}</label>
                <input
                  v-model="node.success_keywords"
                  placeholder="成功, 已签到, 积分"
                  class="w-full h-8 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
              <div class="space-y-1">
                <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '失败关键词（选填）' : 'Failure keywords' }}</label>
                <input
                  v-model="node.failure_keywords"
                  placeholder="失败, 错误"
                  class="w-full h-8 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
            </div>

            <div v-else-if="node.type === 'forward_message'" class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div class="space-y-1">
                <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '转发到哪里（me = 收藏夹）' : 'Forward to (me = Saved)' }}</label>
                <input
                  v-model="node.target_chat"
                  placeholder="me"
                  class="w-full h-8 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
                />
              </div>
              <div class="space-y-1">
                <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '转发方式' : 'Mode' }}</label>
                <CustomSelect
                  v-model="node.mode"
                  size="xs"
                  triggerClass="!bg-[var(--tg-surface)]"
                  :options="[
                    { value: 'forward', label: locale === 'zh' ? '原样转发' : 'Forward' },
                    { value: 'copy', label: locale === 'zh' ? '无来源复制' : 'Copy' },
                  ]"
                />
              </div>
            </div>

            <div v-else-if="node.type === 'push_notify'" class="space-y-2">
              <input
                v-model="node.title"
                :placeholder="locale === 'zh' ? '推送标题' : 'Notification title'"
                class="w-full h-8 px-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
              <textarea
                v-model="node.body"
                rows="2"
                :placeholder="locale === 'zh' ? '推送正文（支持 {account} {extracted} {text}）' : 'Notification body'"
                class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>

            <div v-else-if="node.type === 'reply_message'" class="space-y-2">
              <input
                v-model="node.text"
                :placeholder="locale === 'zh' ? '快捷回复内容（可用 {group1} 自动带出口令）' : 'Reply text'"
                class="w-full h-9 px-3 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>

            <div v-else-if="node.type === 'ai_reply'" class="space-y-2">
              <textarea
                v-model="node.prompt"
                rows="2"
                :placeholder="locale === 'zh' ? '告诉 AI 怎么处理消息，如：提取兑换码并总结' : 'AI prompt'"
                class="w-full p-2.5 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>

            <div v-else-if="node.type === 'join_chat'" class="space-y-1.5">
              <textarea
                v-model="node.targets"
                rows="2"
                :placeholder="locale === 'zh' ? '每行粘贴一个群组或频道链接（如 https://t.me/xxx）' : 'Paste group/channel links (one per line)'"
                class="w-full p-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>

            <div v-else-if="node.type === 'switch_target'" class="space-y-1.5">
              <input
                v-model="node.target"
                :placeholder="locale === 'zh' ? '切换到新目标（@bot / 群ID）' : 'Switch to @bot or chat ID'"
                class="w-full h-9 px-3 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>

            <div v-else-if="node.type === 'condition'" class="space-y-1.5">
              <input
                v-model="node.keywords"
                :placeholder="locale === 'zh' ? '判断关键词（如：已签到, 已经签到）' : 'Condition keywords'"
                class="w-full h-9 px-3 text-xs rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>

            <div v-else-if="node.type === 'http_request'" class="space-y-1.5">
              <input
                v-model="node.url"
                placeholder="https://example.com/api/hook"
                class="w-full h-9 px-3 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>

            <div v-else class="text-xs text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '点右上角调节按钮可在专业画布中查看详细参数' : 'Click tune icon for full options in Pro Canvas' }}
            </div>
          </div>
        </div>

        <!-- Add Next Step (Only 5 Beginner Actions + Collapsible More) -->
        <div class="pt-2 border-t border-[var(--tg-border)] space-y-2.5">
          <div class="flex items-center justify-between">
            <span class="text-xs font-medium text-[var(--tg-muted)] flex items-center gap-1">
              <Plus class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '添加下一步常用动作' : 'Add Common Step' }}</span>
            </span>
            <button
              v-if="extraPalette.length > 0"
              type="button"
              @click="showMoreSteps = !showMoreSteps"
              class="inline-flex items-center gap-1 text-[11px] text-[#0088cc] dark:text-[#5eb5f7] hover:underline"
            >
              <span>{{ showMoreSteps ? (locale === 'zh' ? '收起专业动作' : 'Less') : (locale === 'zh' ? '更多专业动作' : 'More Steps') }}</span>
              <ChevronDown class="w-3 h-3 transition-transform" :class="{ 'rotate-180': showMoreSteps }" />
            </button>
          </div>
          <div class="flex flex-wrap gap-2">
            <button
              v-for="item in primaryPalette"
              :key="`sp_${item.type}`"
              type="button"
              @click="emit('append-step', item.type)"
              class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors"
              :title="locale === 'zh' ? item.hintZh : item.hintEn"
            >
              <component :is="item.icon" class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
              <span>{{ t(`workflows.step.${item.type}`) }}</span>
            </button>
          </div>
          <div v-if="showMoreSteps" class="flex flex-wrap gap-1.5 pt-1">
            <button
              v-for="item in extraPalette"
              :key="`se_${item.type}`"
              type="button"
              @click="emit('append-step', item.type)"
              class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl text-[11px] bg-[var(--tg-surface)] border border-dashed border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
              :title="locale === 'zh' ? item.hintZh : item.hintEn"
            >
              <component :is="item.icon" class="w-3 h-3" />
              <span>{{ t(`workflows.step.${item.type}`) }}</span>
            </button>
          </div>
        </div>
      </section>

      <!-- ==================== STEP 3: COLLAPSIBLE ADVANCED SETTINGS ==================== -->
      <section class="rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] overflow-hidden shadow-xs">
        <button
          type="button"
          @click="showAdvanced = !showAdvanced"
          class="w-full px-4 sm:px-5 py-3.5 flex items-center justify-between text-left hover:bg-[var(--tg-subtle)]/50 transition-colors"
        >
          <div class="flex items-center gap-2">
            <SlidersHorizontal class="w-4 h-4 text-[var(--tg-muted)]" />
            <span class="text-xs font-semibold text-[var(--tg-text)]">
              {{ locale === 'zh' ? '更多高级设置（选填：熔断防风控 / 补跑 / 多时段 / Webhook）' : 'Advanced Settings (Optional)' }}
            </span>
            <span v-if="hasAdvancedCustomized" class="px-1.5 py-0.5 rounded-md text-[10px] bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#7dd3fc]">
              {{ locale === 'zh' ? '已配置' : 'Active' }}
            </span>
          </div>
          <ChevronDown class="w-4 h-4 text-[var(--tg-muted)] transition-transform" :class="{ 'rotate-180': showAdvanced }" />
        </button>

        <div v-if="showAdvanced" class="px-4 sm:px-5 pb-5 pt-2 border-t border-[var(--tg-border)] space-y-4">
          <div v-if="primaryTriggerGroup === 'scheduled'" class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '定时失败自动补跑' : 'Auto-Retry Failed' }}</label>
              <CustomSelect
                :modelValue="retryFailedAfterMinutes"
                @update:modelValue="emit('update:retryFailedAfterMinutes', Number($event))"
                size="xs"
                :options="[
                  { value: 0, label: locale === 'zh' ? '关闭自动补跑' : 'Off' },
                  { value: 10, label: locale === 'zh' ? '10 分钟后补跑 1 次' : 'After 10 min' },
                  { value: 15, label: locale === 'zh' ? '15 分钟后补跑 1 次' : 'After 15 min' },
                  { value: 30, label: locale === 'zh' ? '30 分钟后补跑 1 次' : 'After 30 min' },
                ]"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '连续失败自动熔断暂停' : 'Circuit Breaker' }}</label>
              <CustomSelect
                :modelValue="maxConsecutiveFailures"
                @update:modelValue="emit('update:maxConsecutiveFailures', Number($event))"
                size="xs"
                :options="[
                  { value: 0, label: locale === 'zh' ? '关闭熔断' : 'Off' },
                  { value: 2, label: locale === 'zh' ? '连续失败 2 次暂停' : 'Pause after 2' },
                  { value: 3, label: locale === 'zh' ? '连续失败 3 次暂停' : 'Pause after 3' },
                  { value: 5, label: locale === 'zh' ? '连续失败 5 次暂停' : 'Pause after 5' },
                ]"
              />
            </div>
          </div>

          <div v-if="triggerMode === 'daily'" class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '每日多时段（选填，逗号隔开，如 08:00, 12:30, 21:00）' : 'Multiple Daily Slots' }}</label>
            <input
              :value="dailyTimesText"
              @input="emit('update:dailyTimesText', ($event.target as HTMLInputElement).value)"
              placeholder="08:00, 12:30, 21:00"
              class="w-full h-8 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>

          <div v-if="triggerMode === 'interval'" class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '免打扰时段（选填，如 00:00-07:00）' : 'Quiet Hours' }}</label>
            <input
              :value="scheduleQuietHours"
              @input="emit('update:scheduleQuietHours', ($event.target as HTMLInputElement).value)"
              placeholder="00:00-07:00"
              class="w-full h-8 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>

          <div v-if="primaryTriggerGroup === 'scheduled'" class="space-y-1.5">
            <div class="flex items-center justify-between text-[11px] text-[var(--tg-muted)]">
              <span>{{ locale === 'zh' ? '每周执行日（不选默认每天）' : 'Weekdays (none = daily)' }}</span>
              <button v-if="scheduleDays.length > 0" type="button" @click="emit('reset-schedule-days')" class="underline">
                {{ locale === 'zh' ? '恢复每天' : 'Reset' }}
              </button>
            </div>
            <div class="grid grid-cols-7 gap-1">
              <button
                v-for="wd in weekdayOptions"
                :key="`swd_${wd.id}`"
                type="button"
                @click="emit('toggle-schedule-day', wd.id)"
                class="h-7 text-[11px] rounded-lg border transition-colors"
                :class="
                  scheduleDays.includes(wd.id)
                    ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/50 font-medium'
                    : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
                "
              >
                {{ locale === 'zh' ? wd.zh : wd.en }}
              </button>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '多账号切换随机间隔 (秒)' : 'Account Interval (s)' }}</label>
              <input
                :value="accountInterval"
                @input="emit('update:accountInterval', ($event.target as HTMLInputElement).value)"
                placeholder="2-5"
                class="w-full h-8 px-2.5 text-xs font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
              />
            </div>
            <div class="flex items-end pb-1">
              <label class="inline-flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  :checked="webhookEnabled"
                  @change="emit('update:webhookEnabled', ($event.target as HTMLInputElement).checked)"
                  class="accent-[#0088cc]"
                />
                <span>{{ locale === 'zh' ? '开启外部 Webhook 签名触发链接' : 'Enable Inbound Webhook' }}</span>
              </label>
            </div>
          </div>

          <div v-if="webhookEnabled && webhookTriggerUrl" class="flex items-center gap-2">
            <input :value="webhookTriggerUrl" readonly class="flex-1 h-8 px-2.5 text-[11px] font-mono rounded-xl border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] outline-none" />
            <button type="button" @click="emit('copy-webhook-url')" class="h-8 px-2.5 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:border-[#0088cc]">
              {{ locale === 'zh' ? '复制' : 'Copy' }}
            </button>
            <button type="button" @click="emit('rotate-webhook-secret')" :disabled="rotatingWebhook" class="h-8 px-2.5 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:border-amber-500/50 disabled:opacity-40">
              {{ locale === 'zh' ? '重置密钥' : 'Rotate' }}
            </button>
          </div>
        </div>
      </section>

      <!-- Bottom Clear Primary Actions -->
      <div class="flex items-center justify-end gap-2.5 pt-1">
        <button
          type="button"
          @click="emit('submit', false)"
          :disabled="saving"
          class="h-10 px-5 rounded-xl text-xs font-medium border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] inline-flex items-center gap-1.5 disabled:opacity-50 transition-colors"
        >
          <Save class="w-3.5 h-3.5" />
          <span>{{ saving ? t('workflows.saving') : (locale === 'zh' ? '仅保存任务' : 'Save Only') }}</span>
        </button>
        <button
          type="button"
          @click="emit('submit', triggerMode !== 'monitor')"
          :disabled="saving"
          class="h-10 px-6 rounded-xl text-xs font-medium tg-accent-btn inline-flex items-center gap-1.5 disabled:opacity-50"
        >
          <Radio v-if="triggerMode === 'monitor'" class="w-3.5 h-3.5" />
          <Play v-else class="w-3.5 h-3.5" />
          <span>{{ triggerMode === 'monitor' ? (locale === 'zh' ? '保存并启用监控' : 'Save & Monitor') : (locale === 'zh' ? '保存并立即试跑' : 'Save & Run') }}</span>
        </button>
      </div>
    </div>
  </div>
</template>
