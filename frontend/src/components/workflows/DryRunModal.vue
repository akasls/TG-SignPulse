<script setup lang="ts">
import { ref, watch } from 'vue'
import {
  FlaskConical,
  Play,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  SkipForward,
  Loader2,
} from 'lucide-vue-next'
import Modal from '../Modal.vue'
import {
  dryRunWorkflow,
  type WorkflowDryRunResult,
  type WorkflowItem,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const props = defineProps<{
  isOpen: boolean
  workflow: WorkflowItem | null
  accounts: string[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const { t, locale } = useI18n()
const toast = useToast()

const sampleReply = ref('签到成功，今日获得 68 积分，当前余额 520 积分')
const selectedAccount = ref('')
const running = ref(false)
const result = ref<WorkflowDryRunResult | null>(null)

const samplePresets = [
  { labelZh: '签到成功+积分', labelEn: 'Check-in OK', text: '签到成功，今日获得 68 积分，当前余额 520 积分' },
  { labelZh: '已签到提示', labelEn: 'Already Signed', text: '您今天已经签到过了，请明天再来！' },
  { labelZh: '群内口令福利', labelEn: 'Group Code', text: '限时福利抽奖！口令：TG2026 先到先得' },
  { labelZh: '失败/上限', labelEn: 'Failed Reply', text: '操作失败，今日次数已达上限' },
]

const runSimulation = async () => {
  if (!props.workflow || running.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  running.value = true
  try {
    result.value = await dryRunWorkflow(token, props.workflow.id, {
      sample_reply: sampleReply.value,
      account_name: selectedAccount.value || undefined,
    })
  } catch (e: any) {
    toast.error(e?.message || '模拟演练失败')
  } finally {
    running.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open && props.workflow) {
      result.value = null
      selectedAccount.value = props.accounts[0] || ''
      if (props.workflow.trigger_mode === 'monitor') {
        sampleReply.value = '限时福利抽奖！口令：TG2026 先到先得'
      } else {
        sampleReply.value = '签到成功，今日获得 68 积分，当前余额 520 积分'
      }
      runSimulation()
    }
  }
)
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="workflow ? `${locale === 'zh' ? '模拟演练沙箱' : 'Dry-Run Simulator'} · ${workflow.name}` : 'Dry-Run'"
    maxWidthClass="max-w-2xl"
  >
    <div class="space-y-4">
      <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-xs text-[var(--tg-muted)] leading-relaxed">
        {{ locale === 'zh' ? '沙箱模式不会连接 Telegram 或真正发消息/请求外部接口，可用于提前验证关键词、正则提取、条件分支和变量替换效果。' : 'Sandbox mode simulates every step locally without sending real Telegram messages or HTTP calls.' }}
      </div>

      <!-- Sample Reply Input + Presets -->
      <div class="space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-text)]">
            {{ workflow?.trigger_mode === 'monitor' ? (locale === 'zh' ? '模拟收到的群组/频道消息' : 'Sample Incoming Group Message') : (locale === 'zh' ? '模拟机器人回复内容' : 'Sample Bot Reply') }}
          </label>
          <div class="flex flex-wrap gap-1">
            <button
              v-for="sp in samplePresets"
              :key="sp.labelEn"
              type="button"
              @click="sampleReply = sp.text; runSimulation()"
              class="px-2 py-0.5 rounded-full text-[11px] bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-[#0088cc] hover:border-[#0088cc]/50 transition-colors"
            >
              {{ locale === 'zh' ? sp.labelZh : sp.labelEn }}
            </button>
          </div>
        </div>

        <textarea
          v-model="sampleReply"
          rows="2"
          class="w-full p-2.5 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
        ></textarea>

        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '模拟账号' : 'Account' }}</span>
            <select
              v-model="selectedAccount"
              class="py-1 px-2.5 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            >
              <option value="">{{ locale === 'zh' ? '自动选择' : 'Auto' }}</option>
              <option v-for="acc in accounts" :key="acc" :value="acc">{{ acc }}</option>
            </select>
          </div>

          <button
            type="button"
            @click="runSimulation"
            :disabled="running"
            class="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
          >
            <Loader2 v-if="running" class="w-3.5 h-3.5 animate-spin" />
            <Play v-else class="w-3.5 h-3.5" />
            <span>{{ running ? (locale === 'zh' ? '演练中...' : 'Running...') : (locale === 'zh' ? '开始模拟演练' : 'Run Dry-Run') }}</span>
          </button>
        </div>
      </div>

      <!-- Trace Output -->
      <div v-if="result" class="space-y-3">
        <!-- Trigger Banner -->
        <div
          class="p-3 rounded-2xl border flex items-start gap-2.5"
          :class="
            result.ok
              ? 'bg-emerald-500/8 border-emerald-500/25 text-emerald-800 dark:text-emerald-300'
              : 'bg-amber-500/10 border-amber-500/30 text-amber-800 dark:text-amber-300'
          "
        >
          <FlaskConical class="w-4 h-4 shrink-0 mt-0.5" />
          <div class="min-w-0 flex-1 text-xs">
            <div class="font-semibold">
              {{ result.triggered ? (result.ok ? (locale === 'zh' ? '演练通过' : 'Dry-Run Passed') : (locale === 'zh' ? '演练发现异常或中断' : 'Dry-Run Stopped / Failed')) : (locale === 'zh' ? '示例消息未触发规则' : 'Trigger Did Not Match') }}
            </div>
            <div class="opacity-85 mt-0.5">{{ result.trigger_summary }}</div>
          </div>
        </div>

        <!-- Step-by-Step Trace -->
        <div class="space-y-2 max-h-[38vh] overflow-y-auto pr-0.5 custom-scrollbar">
          <div
            v-for="st in result.steps"
            :key="st.id"
            class="p-3 rounded-xl border bg-[var(--tg-subtle)]/65 space-y-1.5"
            :class="
              st.status === 'pass'
                ? 'border-emerald-500/25'
                : st.status === 'error'
                  ? 'border-rose-500/35'
                  : st.status === 'stopped'
                    ? 'border-amber-500/35'
                    : 'border-[var(--tg-border)] opacity-65'
            "
          >
            <div class="flex items-center justify-between gap-2 text-xs">
              <div class="flex items-center gap-1.5 min-w-0 font-semibold text-[var(--tg-text)]">
                <CheckCircle2 v-if="st.status === 'pass'" class="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                <XCircle v-else-if="st.status === 'error'" class="w-3.5 h-3.5 text-rose-500 shrink-0" />
                <AlertTriangle v-else-if="st.status === 'stopped'" class="w-3.5 h-3.5 text-amber-500 shrink-0" />
                <SkipForward v-else class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                <span class="font-mono text-[11px] text-[#0088cc] dark:text-[#5eb5f7]">#{{ st.index }}</span>
                <span class="truncate">{{ t(`workflows.step.${st.type}`) }}</span>
              </div>
              <span v-if="st.target" class="text-[10px] font-mono text-[var(--tg-muted)] truncate max-w-[160px]">
                {{ st.target }}
              </span>
            </div>

            <div class="text-xs text-[var(--tg-text)]">{{ st.summary }}</div>
            <div v-if="st.detail" class="text-[11px] text-[var(--tg-muted)]">{{ st.detail }}</div>
            <div
              v-if="st.rendered_preview"
              class="p-2 rounded-lg bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[11px] font-mono text-[var(--tg-text)] whitespace-pre-wrap break-all"
            >
              {{ st.rendered_preview }}
            </div>
          </div>
        </div>

        <!-- Final Variables Strip -->
        <div v-if="Object.keys(result.final_vars || {}).length > 0" class="pt-2 border-t border-[var(--tg-border)] space-y-1.5">
          <div class="text-[11px] font-medium text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '演练结束时的可用变量' : 'Resolved Runtime Variables' }}
          </div>
          <div class="flex flex-wrap gap-1.5">
            <span
              v-for="(val, key) in result.final_vars"
              :key="key"
              class="px-2 py-0.5 rounded-lg text-[10px] font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] max-w-[240px] truncate"
              :title="`{${key}} = ${val}`"
            >
              <span class="text-[#0088cc] dark:text-[#5eb5f7]">{{"{" + key + "}"}}</span>={{ val }}
            </span>
          </div>
        </div>
      </div>
    </div>
  </Modal>
</template>
