<script setup lang="ts">
import { ref, watch, defineAsyncComponent, type Component } from 'vue'
import { Clock, Code2, Copy, Eye, ListChecks, Loader2, Trash2, Upload, X } from 'lucide-vue-next'
import CustomSelect from '../CustomSelect.vue'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { getAuthToken } from '../../lib/jwt'
import { listScriptFiles, uploadScriptFile, type ScriptFileItem, type WorkflowInspectTargetResult } from '../../lib/api'

const ScriptCodeEditorModal = defineAsyncComponent(() => import('./ScriptCodeEditorModal.vue'))

const { t, locale } = useI18n()
const toast = useToast()

const props = defineProps<{
  selectedNode: Record<string, any>
  nodeIcon: Component
  targetBots: string[]
  showInspectTargetSelector: boolean
  inspectLoading: boolean
  inspectResult: WorkflowInspectTargetResult | null
  templateVarChips: Array<{ token: string; labelZh: string; labelEn: string }>
  regexQuickPresets: Array<{ labelZh: string; labelEn: string; pattern: string }>
  delayPresets: Array<{ label: string; labelEn?: string; value: string }>
  checkResultLivePreview: {
    verdict: string
    verdictText: string
    regexError: string | null
    extracted: string | null
    varToken: string
  } | null
  conditionBranchTargetOptions: Array<{ value: string; label: string }>
  availableWorkflows?: Array<{ id: string; name: string }>
  formatTargetChip: (raw: string) => string
}>()

const emit = defineEmits<{
  (e: 'duplicate', node: any): void
  (e: 'delete', nodeId: string): void
  (e: 'close'): void
  (e: 'mark-dirty'): void
  (e: 'inspect-target'): void
  (e: 'clear-inspect-result'): void
  (e: 'open-chat-picker', field: string, opts: { multi?: boolean; allowMe?: boolean; title: string }): void
  (e: 'append-var', field: 'text' | 'copy_prefix' | 'title' | 'body' | 'prompt' | 'value_template', token: string): void
  (e: 'sync-condition-branch', node: any, branch: 'true' | 'false', targetId: string): void
}>()

const addWebappAction = (node: any) => {
  if (!Array.isArray(node.actions)) node.actions = []
  if (node.actions.length >= 10) return
  node.actions.push({ type: 'click_text', value: '', json_path: '', save_as: '', optional: true })
  emit('mark-dirty')
}

const removeWebappAction = (node: any, idx: number) => {
  if (!Array.isArray(node.actions)) return
  node.actions.splice(idx, 1)
  emit('mark-dirty')
}

const availableScripts = ref<ScriptFileItem[]>([])
const loadingScripts = ref(false)
const loadAvailableScripts = async (force = false) => {
  if (!force && availableScripts.value.length > 0) return
  const token = getAuthToken()
  if (!token || loadingScripts.value) return
  loadingScripts.value = true
  try {
    const res = await listScriptFiles(token, false)
    availableScripts.value = res.items || []
  } catch {
    // ignore
  } finally {
    loadingScripts.value = false
  }
}

watch(
  () => props.selectedNode?.type,
  (t) => {
    if (t === 'run_script') {
      loadAvailableScripts(false)
    }
  },
  { immediate: true }
)

const showCodeEditorModal = ref(false)
const stepScriptUploadRef = ref<HTMLInputElement | null>(null)
const uploadingStepScript = ref(false)

const handleStepScriptUpload = async (evt: Event) => {
  const input = evt.target as HTMLInputElement
  const file = input?.files?.[0]
  if (!file) return
  const token = getAuthToken()
  if (!token) return
  uploadingStepScript.value = true
  try {
    const saved = await uploadScriptFile(token, file)
    props.selectedNode.script_path = saved.path
    emit('mark-dirty')
    await loadAvailableScripts(true)
    toast.success(locale.value === 'zh' ? `已上传并绑定 ${saved.path}` : `Uploaded & bound ${saved.path}`)
  } catch (e: any) {
    toast.error(e?.message || 'Upload failed')
  } finally {
    uploadingStepScript.value = false
    if (input) input.value = ''
  }
}

const inspectTargetChoice = defineModel<string>('inspectTargetChoice', { required: true })
const checkResultSampleText = defineModel<string>('checkResultSampleText', { required: true })
</script>

<template>
  <div class="flex items-center justify-between px-3 h-10 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 shrink-0">
    <div class="flex items-center gap-1.5 min-w-0">
      <component :is="nodeIcon" class="w-3.5 h-3.5 shrink-0 text-[var(--tg-text)]" />
      <span class="text-xs font-semibold text-[var(--tg-text)] truncate">
        {{ t(`workflows.step.${selectedNode.type}`) }}
      </span>
    </div>
    <div class="flex items-center gap-0.5 shrink-0">
      <button
        type="button"
        @click="emit('duplicate', selectedNode)"
        class="tg-dock-btn w-7 h-7 rounded-md inline-flex items-center justify-center"
        :title="t('workflows.duplicate')"
      >
        <Copy class="w-3.5 h-3.5" />
      </button>
      <button
        type="button"
        @click="emit('delete', selectedNode.id)"
        class="w-7 h-7 rounded-md inline-flex items-center justify-center text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/12 transition-colors"
        :title="t('workflows.delete')"
      >
        <Trash2 class="w-3.5 h-3.5" />
      </button>
      <button
        type="button"
        @click="emit('close')"
        class="tg-dock-btn w-7 h-7 rounded-md inline-flex items-center justify-center"
        :aria-label="locale === 'zh' ? '关闭配置面板' : 'Close inspector'"
      >
        <X class="w-3.5 h-3.5" />
      </button>
    </div>
  </div>

  <div class="p-3.5 pb-4 space-y-3.5 overflow-y-auto flex-1 text-left">
    <!-- 0. smart_checkin (All-in-one adaptive bot check-in) -->
    <template v-if="selectedNode.type === 'smart_checkin'">
      <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">
        {{
          locale === 'zh'
            ? '默认自动发送 /start、处理安全验证与加群、点击签到并提取积分，通常无需额外填写。'
            : 'Automatically handles /start, verification, channel joins, check-in, and reward extraction.'
        }}
      </p>

      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '签到按钮或指令（留空自动识别）' : 'Check-in Button / Command (Blank = Auto)' }}
        </label>
        <input
          v-model="selectedNode.action_hint"
          :placeholder="locale === 'zh' ? '留空自动识别，或填 签到 / /checkin' : 'Leave blank for auto, or type Check-in / /checkin'"
          class="tg-input w-full h-8.5 px-2.5 text-xs font-mono rounded-md"
        />
        <div class="flex flex-wrap gap-1">
          <button
            v-for="preset in (locale === 'zh'
              ? [
                  { label: '自动识别', val: '' },
                  { label: '签到', val: '签到' },
                  { label: '打卡', val: '打卡' },
                  { label: '/checkin', val: '/checkin' },
                  { label: '/sign', val: '/sign' },
                ]
              : [
                  { label: 'Auto', val: '' },
                  { label: 'Check-in', val: 'Check-in' },
                  { label: 'Sign', val: 'Sign' },
                  { label: '/checkin', val: '/checkin' },
                  { label: '/sign', val: '/sign' },
                ])"
            :key="preset.label"
            type="button"
            @click="selectedNode.action_hint = preset.val; emit('mark-dirty')"
            class="px-2 py-0.5 rounded text-[10px] font-mono"
            :class="(selectedNode.action_hint || '').trim() === preset.val ? 'tg-chip-active' : 'tg-chip'"
          >
            {{ preset.label }}
          </button>
        </div>
      </div>

      <div class="space-y-2 pt-1">
        <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
          <input type="checkbox" v-model="selectedNode.auto_verify" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '自动处理验证（小程序 CF / 算术 / AI 识图）' : 'Auto-solve captchas (Mini App / Math / AI)' }}</span>
        </label>
        <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
          <input type="checkbox" v-model="selectedNode.auto_join" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '要求先加频道/群组时自动加入' : 'Auto-join required channels/groups' }}</span>
        </label>
      </div>

      <details class="pt-2 border-t border-[var(--tg-border)]">
        <summary class="text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none">
          {{ locale === 'zh' ? '自定义成功词、提取正则与高级参数（选填）' : 'Custom Keywords, Regex & Advanced (Optional)' }}
        </summary>
        <div class="mt-3 space-y-3">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '成功关键词（留空用内置词库）' : 'Success Keywords (blank = default)' }}</label>
            <input
              v-model="selectedNode.success_keywords"
              :placeholder="locale === 'zh' ? '签到成功, 已签到, 获得, 积分' : 'checked in, success'"
              class="w-full h-8 px-2 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '失败关键词（留空用内置词库）' : 'Failure Keywords (blank = default)' }}</label>
            <input
              v-model="selectedNode.failure_keywords"
              :placeholder="locale === 'zh' ? '黑名单, 已封禁, 签到失败' : 'banned, failed'"
              class="w-full h-8 px-2 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '积分提取正则（留空自动提数字+积分/金币）' : 'Extract Regex (optional)' }}</label>
            <input
              v-model="selectedNode.extract_regex"
              :placeholder="locale === 'zh' ? '(\\d+(?:\\.\\d+)?)\\s*(?:积分|金币|分|GB|MB)' : '(\\d+(?:\\.\\d+)?)\\s*(?:points|coins|GB|MB)'"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '最大自愈轮次' : 'Max Rounds' }}</label>
              <input
                v-model.number="selectedNode.max_rounds"
                type="number"
                min="2"
                max="8"
                class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '覆盖目标（选填）' : 'Target Override' }}</label>
              <input
                v-model="selectedNode.target"
                :placeholder="t('workflows.field.targetOverridePlaceholder')"
                class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
          </div>
          <div class="pt-2 border-t border-[var(--tg-border)] space-y-2">
            <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
              <input type="checkbox" v-model="selectedNode.save_to_vault" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '提取结果自动存入战利品/卡密库' : 'Save extracted result to Loot Vault' }}</span>
            </label>
            <div v-if="selectedNode.save_to_vault" class="grid grid-cols-2 gap-2">
              <CustomSelect
                v-model="selectedNode.vault_category"
                size="xs"
                :options="[
                  { value: 'voucher', label: locale === 'zh' ? '卡券/兑换码' : 'Voucher' },
                  { value: 'code', label: locale === 'zh' ? '激活码/CDK' : 'Code' },
                  { value: 'link', label: locale === 'zh' ? '链接' : 'Link' },
                  { value: 'reward', label: locale === 'zh' ? '奖励' : 'Reward' },
                  { value: 'other', label: locale === 'zh' ? '其他' : 'Other' },
                ]"
              />
              <input
                v-model.number="selectedNode.vault_expire_days"
                type="number"
                min="0"
                max="3650"
                :placeholder="locale === 'zh' ? '有效天数(0永不过期)' : 'Expire days (0=never)'"
                class="w-full h-7.5 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
          </div>
        </div>
      </details>
    </template>

    <!-- 1. click_button -->
    <template v-else-if="selectedNode.type === 'click_button'">
      <div class="space-y-1.5">
        <div class="flex flex-wrap items-center justify-between gap-1.5">
          <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.buttonText') }}</label>
          <div class="flex items-center gap-1 ml-auto">
            <CustomSelect
              v-if="showInspectTargetSelector"
              v-model="inspectTargetChoice"
              size="xs"
              className="w-[108px]"
              triggerClass="!h-6 !px-1.5 !rounded-lg !text-[10px] font-mono"
              :options="targetBots.map((tb) => ({ value: tb, label: formatTargetChip(tb) }))"
            />
            <button
              type="button"
              @click="emit('inspect-target')"
              :disabled="inspectLoading"
              class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-subtle)] disabled:opacity-50 shrink-0 transition-colors"
            >
              <Loader2 v-if="inspectLoading" class="w-3 h-3 animate-spin" />
              <Eye v-else class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '读取最新按钮' : 'Inspect Buttons' }}</span>
            </button>
          </div>
        </div>
        <input
          v-model="selectedNode.button_text"
          :placeholder="t('workflows.field.buttonTextPlaceholder')"
          class="w-full h-9 px-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
        <div v-if="inspectResult" class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] space-y-1.5">
          <div class="flex items-center justify-between text-[10px] text-[var(--tg-muted)]">
            <span>{{ locale === 'zh' ? `点选填入按钮（${inspectResult.chat_title || inspectResult.username || inspectResult.chat_id}）` : `Pick button (${inspectResult.chat_title || inspectResult.username || inspectResult.chat_id})` }}</span>
            <button type="button" @click="emit('clear-inspect-result')" :aria-label="locale === 'zh' ? '关闭预览' : 'Close preview'" class="hover:text-[var(--tg-text)]">
              <X class="w-3 h-3" />
            </button>
          </div>
          <div v-if="inspectResult.buttons.length" class="flex flex-wrap gap-1">
            <button
              v-for="btn in inspectResult.buttons"
              :key="btn"
              type="button"
              @click="selectedNode.button_text = btn; emit('mark-dirty')"
              class="px-2 py-0.5 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
            >
              {{ btn }}
            </button>
          </div>
          <div v-else class="text-[11px] text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '最近 3 条机器人消息未发现按钮，可先发送 /start 再读取。' : 'No buttons found in recent messages.' }}
          </div>
        </div>
      </div>

      <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer select-none">
        <input type="checkbox" v-model="selectedNode.click_trigger_message" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '监控触发时优先直点原消息按钮（参与抽奖/领取）' : 'Prefer clicking trigger message button directly' }}</span>
      </label>

      <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer select-none">
        <input type="checkbox" :checked="selectedNode.follow_url !== false" @change="selectedNode.follow_url = ($event.target as HTMLInputElement).checked" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '命中链接按钮时自动跟进（t.me深链 / 安全HTTP GET）' : 'Auto-follow URL buttons (t.me deep-link / safe HTTP GET)' }}</span>
      </label>

      <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer select-none">
        <input type="checkbox" v-model="selectedNode.optional" class="accent-emerald-500" />
        <span>{{ t('workflows.field.optionalStep') }}</span>
      </label>

      <details class="pt-2 border-t border-[var(--tg-border)]">
        <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
        <div class="mt-3 space-y-3">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.timeout') }}</label>
            <input
              v-model.number="selectedNode.wait_timeout"
              type="number"
              min="1"
              max="120"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <div class="flex items-center justify-between gap-2">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.targetOverride') }}</label>
              <button
                type="button"
                @click="emit('open-chat-picker', 'node_target', { title: locale === 'zh' ? '选择本步目标会话' : 'Pick Step Target' })"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
              >
                <ListChecks class="w-2.5 h-2.5" /> {{ locale === 'zh' ? '选会话' : 'Pick' }}
              </button>
            </div>
            <input
              v-model="selectedNode.target"
              :placeholder="t('workflows.field.targetOverridePlaceholder')"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
        </div>
      </details>
    </template>

    <!-- 2. send_message -->
    <template v-else-if="selectedNode.type === 'send_message'">
      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.messageText') }}</label>
          <span class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '常用指令一键填入' : 'Quick fill' }}</span>
        </div>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="cmd in (locale === 'zh' ? ['/start', '/checkin', '/sign', '签到', '打卡'] : ['/start', '/checkin', '/sign', 'Check-in', 'Sign'])"
            :key="cmd"
            type="button"
            @click="selectedNode.text = cmd; emit('mark-dirty')"
            class="px-2 py-0.5 rounded-md text-[10px] font-mono"
            :class="(selectedNode.text || '').trim() === cmd ? 'tg-chip-active' : 'tg-chip'"
          >
            {{ cmd }}
          </button>
        </div>
        <textarea
          v-model="selectedNode.text"
          rows="3"
          :placeholder="t('workflows.field.messageTextPlaceholder')"
          class="w-full p-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
        <div class="flex flex-wrap gap-1">
          <button
            v-for="chip in templateVarChips"
            :key="chip.token"
            type="button"
            @click="emit('append-var', 'text', chip.token)"
            class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
          >
            {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
          </button>
        </div>
      </div>
      <details class="pt-2 border-t border-[var(--tg-border)]">
        <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
        <div class="mt-3 space-y-3">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.waitReply') }}</label>
            <input
              v-model.number="selectedNode.wait_reply_seconds"
              type="number"
              min="0"
              max="60"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <div class="flex items-center justify-between gap-2">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.targetOverride') }}</label>
              <button
                type="button"
                @click="emit('open-chat-picker', 'node_target', { allowMe: true, title: locale === 'zh' ? '选择本步目标会话' : 'Pick Step Target' })"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
              >
                <ListChecks class="w-2.5 h-2.5" /> {{ locale === 'zh' ? '选会话' : 'Pick' }}
              </button>
            </div>
            <input
              v-model="selectedNode.target"
              :placeholder="t('workflows.field.targetOverridePlaceholder')"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
        </div>
      </details>
    </template>

    <!-- 3. verify_group -->
    <template v-else-if="selectedNode.type === 'verify_group'">
      <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
        <input type="checkbox" v-model="selectedNode.use_ai" class="accent-emerald-500" />
        <span>{{ t('workflows.canvas.useAiVerify') }}</span>
      </label>

      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.canvas.verifyKeywords') }}</label>
        <input
          v-model="selectedNode.verify_keywords"
          :placeholder="t('workflows.canvas.verifyKeywordsPlaceholder')"
          class="w-full h-9 px-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>

      <details class="pt-2 border-t border-[var(--tg-border)]">
        <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
        <div class="mt-3 space-y-3 text-xs text-[var(--tg-muted)]">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.targetOverride') }}</label>
            <input
              v-model="selectedNode.target"
              :placeholder="t('workflows.field.targetOverridePlaceholder')"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.timeout') }}</label>
            <input
              v-model.number="selectedNode.wait_timeout"
              type="number"
              min="1"
              max="90"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.canvas.aiPrompt') }}</label>
            <input
              v-model="selectedNode.ai_prompt"
              class="w-full h-8 px-2 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <label class="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" v-model="selectedNode.optional" class="accent-emerald-500" />
            <span>{{ t('workflows.field.optionalStep') }}</span>
          </label>
        </div>
      </details>
    </template>

    <!-- 4. join_chat -->
    <template v-else-if="selectedNode.type === 'join_chat'">
      <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
        <input type="checkbox" v-model="selectedNode.auto_extract_from_reply" class="mt-0.5 accent-emerald-500" />
        <span>
          <span class="font-medium block">{{ t('workflows.field.autoExtractJoin') }}</span>
          <span class="text-[10px] text-[var(--tg-muted)] block mt-0.5">{{ t('workflows.field.autoJoinHint') }}</span>
        </span>
      </label>

      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-muted)]">
            {{ t('workflows.field.joinTargets') }}
            <span v-if="selectedNode.auto_extract_from_reply" class="text-[10px] text-[var(--tg-muted)] font-normal">({{ locale === 'zh' ? '选填，可额外补充' : 'optional extra' }})</span>
          </label>
          <button
            type="button"
            @click="emit('open-chat-picker', 'node_targets', { multi: true, title: locale === 'zh' ? '选择群组 / 频道' : 'Pick Chats' })"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
          >
            <ListChecks class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
          </button>
        </div>
        <textarea
          v-model="selectedNode.targets"
          rows="3"
          :placeholder="t('workflows.field.joinTargetsPlaceholder')"
          class="w-full p-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>

      <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
        <input type="checkbox" v-model="selectedNode.auto_verify_group" class="mt-0.5 accent-emerald-500" />
        <span>
          <span class="font-medium block">{{ t('workflows.canvas.autoVerifyGroup') }}</span>
          <span class="text-[10px] text-[var(--tg-muted)] block mt-0.5">{{ t('workflows.canvas.autoVerifyDesc') }}</span>
        </span>
      </label>

      <div v-if="selectedNode.auto_extract_from_reply" class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.verifyBtn') }}</label>
        <input
          v-model="selectedNode.verify_button_text"
          :placeholder="t('workflows.field.verifyBtnPlaceholder')"
          class="w-full h-9 px-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>

      <details class="pt-2 border-t border-[var(--tg-border)]">
        <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
        <div class="mt-3 space-y-3 text-xs text-[var(--tg-muted)]">
          <label class="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" v-model="selectedNode.use_ai_verify" class="accent-emerald-500" />
            <span>{{ t('workflows.canvas.useAiVerify') }}</span>
          </label>
          <label class="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" v-model="selectedNode.resend_start_after_join" class="accent-emerald-500" />
            <span>{{ t('workflows.field.resendStart') }}</span>
          </label>
          <label class="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" v-model="selectedNode.ignore_errors" class="accent-emerald-500" />
            <span>{{ t('workflows.field.ignoreErrors') }}</span>
          </label>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.joinInterval') }}</label>
            <input
              v-model="selectedNode.join_interval"
              placeholder="1-3"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="pt-1.5 border-t border-[var(--tg-border)] space-y-1.5">
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '临时群自动退群（天，0=不退）' : 'Auto-leave after (days, 0=keep)' }}</label>
              <input
                v-model.number="selectedNode.ephemeral_keep_days"
                type="number"
                min="0"
                max="365"
                placeholder="0"
                class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <label class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" v-model="selectedNode.auto_mute" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '加群后自动静音' : 'Auto-mute after join' }}</span>
            </label>
            <label class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" v-model="selectedNode.auto_archive" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '加群后自动归档' : 'Auto-archive after join' }}</span>
            </label>
          </div>
        </div>
      </details>
    </template>

    <!-- 5. check_result -->
    <template v-else-if="selectedNode.type === 'check_result'">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '不确定机器人回复文案？可读取参考' : 'Preview recent bot replies' }}</span>
        <div class="flex items-center gap-1 shrink-0">
          <CustomSelect
            v-if="showInspectTargetSelector"
            v-model="inspectTargetChoice"
            size="xs"
            className="w-[96px]"
            triggerClass="!h-6 !px-1.5 !rounded-lg !text-[10px] font-mono"
            :options="targetBots.map((tb) => ({ value: tb, label: formatTargetChip(tb) }))"
          />
          <button
            type="button"
            @click="emit('inspect-target')"
            :disabled="inspectLoading"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-subtle)] disabled:opacity-50 transition-colors"
          >
            <Loader2 v-if="inspectLoading" class="w-3 h-3 animate-spin" />
            <Eye v-else class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '读取最新回复' : 'Inspect' }}</span>
          </button>
        </div>
      </div>

      <div v-if="inspectResult?.messages?.length" class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] space-y-1.5 max-h-36 overflow-y-auto">
        <div class="flex items-center justify-between text-[10px] text-[var(--tg-muted)]">
          <span>{{ locale === 'zh' ? '最近回复（可供对照关键词）' : 'Recent bot replies' }}</span>
          <button type="button" @click="emit('clear-inspect-result')" :aria-label="locale === 'zh' ? '关闭回复预览' : 'Close reply preview'" class="hover:text-[var(--tg-text)]">
            <X class="w-3 h-3" />
          </button>
        </div>
        <div
          v-for="m in inspectResult.messages"
          :key="m.id"
          class="text-[11px] font-mono text-[var(--tg-text)] p-2 rounded-lg bg-[var(--tg-surface)] border border-[var(--tg-border)] whitespace-pre-wrap break-all"
        >
          {{ m.text || (locale === 'zh' ? '[无文本内容]' : '[No text]') }}
        </div>
      </div>

      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.successKeywords') }}</label>
        <textarea
          v-model="selectedNode.success_keywords"
          rows="2"
          :placeholder="t('workflows.field.successKeywordsPlaceholder')"
          class="w-full p-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>

      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.failureKeywords') }}</label>
        <textarea
          v-model="selectedNode.failure_keywords"
          rows="2"
          :placeholder="t('workflows.field.failureKeywordsPlaceholder')"
          class="w-full p-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>

      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '结果提取正则（可选）' : 'Extract Regex (Optional)' }}
        </label>
        <input
          v-model="selectedNode.extract_regex"
          :placeholder="locale === 'zh' ? '如：积分[:：]\\s*(\\d+)' : 'e.g. points:\\s*(\\d+)'"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
        <div class="flex flex-wrap gap-1">
          <button
            v-for="rp in regexQuickPresets"
            :key="rp.pattern"
            type="button"
            @click="selectedNode.extract_regex = rp.pattern; emit('mark-dirty')"
            class="px-2 py-0.5 rounded-lg text-[10px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
          >
            +{{ locale === 'zh' ? rp.labelZh : rp.labelEn }}
          </button>
        </div>
      </div>

      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '存为变量名（选填，供后续节点 {变量名} 引用）' : 'Save Extracted As Variable (Optional)' }}</label>
        <input
          v-model="selectedNode.save_as"
          placeholder="points"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>

      <div class="pt-1 space-y-2">
        <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
          <input type="checkbox" v-model="selectedNode.save_to_vault" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '提取结果自动存入战利品/卡密库' : 'Save extracted result to Loot Vault' }}</span>
        </label>
        <div v-if="selectedNode.save_to_vault" class="grid grid-cols-2 gap-2">
          <CustomSelect
            v-model="selectedNode.vault_category"
            size="xs"
            :options="[
              { value: 'voucher', label: locale === 'zh' ? '卡券/兑换码' : 'Voucher' },
              { value: 'code', label: locale === 'zh' ? '激活码/CDK' : 'Code' },
              { value: 'link', label: locale === 'zh' ? '链接' : 'Link' },
              { value: 'reward', label: locale === 'zh' ? '奖励' : 'Reward' },
              { value: 'other', label: locale === 'zh' ? '其他' : 'Other' },
            ]"
          />
          <input
            v-model.number="selectedNode.vault_expire_days"
            type="number"
            min="0"
            max="3650"
            :placeholder="locale === 'zh' ? '有效天数(0永不过期)' : 'Expire days (0=never)'"
            class="w-full h-7.5 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>

      <!-- Zero-Network Live Regex & Keyword Workbench -->
      <div class="p-3 rounded-md bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] space-y-2">
        <div class="flex items-center justify-between gap-2">
          <span class="text-[11px] font-semibold text-[var(--tg-text)]">
            {{ locale === 'zh' ? '实时关键词与正则提取测试' : 'Live Keyword & Regex Tester' }}
          </span>
          <span
            v-if="checkResultLivePreview"
            class="px-2 py-0.5 rounded-full text-[10px] font-medium"
            :class="
              checkResultLivePreview.verdict === 'pass'
                ? 'bg-emerald-500/15 text-emerald-300'
                : checkResultLivePreview.verdict === 'fail'
                  ? 'bg-rose-500/15 text-rose-400'
                  : 'bg-amber-500/15 text-amber-300'
            "
          >
            {{ checkResultLivePreview.verdictText }}
          </span>
        </div>
        <textarea
          v-model="checkResultSampleText"
          rows="2"
          :placeholder="locale === 'zh' ? '粘贴任意机器人回复文本，实时验证上方规则...' : 'Paste sample bot reply to test rules live...'"
          class="w-full p-2 text-[11px] font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
        <div v-if="checkResultLivePreview" class="text-[11px] flex flex-wrap items-center gap-1.5">
          <span v-if="checkResultLivePreview.regexError" class="text-rose-400 font-mono">
            {{ locale === 'zh' ? '正则语法错误：' : 'Regex error: ' }}{{ checkResultLivePreview.regexError }}
          </span>
          <template v-else-if="selectedNode.extract_regex">
            <span class="text-[var(--tg-muted)]">{{ locale === 'zh' ? '提取预览：' : 'Extracted:' }}</span>
            <span
              v-if="checkResultLivePreview.extracted !== null"
              class="px-2 py-0.5 rounded-lg font-mono bg-emerald-500/15 text-emerald-300"
            >
              {{ checkResultLivePreview.varToken }} = {{ checkResultLivePreview.extracted }}
            </span>
            <span v-else class="text-amber-400">
              {{ locale === 'zh' ? '当前正则未匹配到内容' : 'Regex did not match sample' }}
            </span>
          </template>
        </div>
      </div>

      <details class="pt-2 border-t border-[var(--tg-border)]">
        <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
        <div class="mt-3 space-y-3">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.timeout') }}</label>
            <input
              v-model.number="selectedNode.wait_timeout"
              type="number"
              min="1"
              max="60"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <div class="flex items-center justify-between gap-2">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.targetOverride') }}</label>
              <button
                type="button"
                @click="emit('open-chat-picker', 'node_target', { title: locale === 'zh' ? '选择本步目标会话' : 'Pick Step Target' })"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
              >
                <ListChecks class="w-2.5 h-2.5" /> {{ locale === 'zh' ? '选会话' : 'Pick' }}
              </button>
            </div>
            <input
              v-model="selectedNode.target"
              :placeholder="t('workflows.field.targetOverridePlaceholder')"
              class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
        </div>
      </details>
    </template>

    <!-- 5.5 http_request -->
    <template v-else-if="selectedNode.type === 'http_request'">
      <div class="grid grid-cols-[92px_1fr] gap-2 items-end">
        <div class="space-y-1">
          <label class="text-xs font-medium text-[var(--tg-muted)] block">{{ locale === 'zh' ? '方法' : 'Method' }}</label>
          <CustomSelect
            v-model="selectedNode.method"
            size="sm"
            triggerClass="font-mono"
            :options="[
              { value: 'POST', label: 'POST' },
              { value: 'GET', label: 'GET' },
              { value: 'PUT', label: 'PUT' },
              { value: 'PATCH', label: 'PATCH' },
              { value: 'DELETE', label: 'DELETE' },
            ]"
          />
        </div>
        <div class="space-y-1">
          <label class="text-xs font-medium text-[var(--tg-muted)] block">URL</label>
          <input
            v-model="selectedNode.url"
            placeholder="https://example.com/api/hook"
            class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>

      <div v-if="selectedNode.method !== 'GET'" class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '请求体 (JSON / 文本)' : 'Request Body' }}</label>
        <textarea
          v-model="selectedNode.body"
          rows="3"
          placeholder='{"account": "{account}", "extracted": "{extracted}"}'
          class="w-full p-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
        <div class="flex flex-wrap gap-1">
          <button
            v-for="chip in templateVarChips"
            :key="`http_${chip.token}`"
            type="button"
            @click="emit('append-var', 'body', chip.token)"
            class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-emerald-500/60"
          >
            {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
          </button>
        </div>
      </div>

      <div class="grid grid-cols-2 gap-2 items-end">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)] block truncate">{{ locale === 'zh' ? '响应提取 (JSON/Header/Cookie)' : 'Extract (JSON / Header / Cookie)' }}</label>
          <input
            v-model="selectedNode.extract_path"
            placeholder="data.code / header:X-Token / cookie:sid"
            class="w-full h-8 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)] block truncate">{{ locale === 'zh' ? '存入变量名' : 'Save As Var' }}</label>
          <input
            v-model="selectedNode.save_as"
            placeholder="http_value"
            class="w-full h-8 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
        </div>
      </div>

      <details class="pt-2 border-t border-[var(--tg-border)]">
        <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
        <div class="mt-3 space-y-2.5">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '自定义请求头 (每行 Key: Value 或 JSON)' : 'Headers (Key: Value or JSON)' }}</label>
            <textarea
              v-model="selectedNode.headers"
              rows="2"
              placeholder="Authorization: Bearer xxx&#10;Cookie: {http_cookies}"
              class="w-full p-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            ></textarea>
            <p class="text-[10px] text-[var(--tg-muted)] leading-relaxed">
              {{
                locale === 'zh'
                  ? '支持安全转义：URL 参数用 {webapp.init_data|url}，JSON 体内用 {webapp.init_data|json}；响应 Set-Cookie 会自动存入 {http_cookies}。'
                  : 'Safe filters: use {var|url} in query strings and {var|json} inside JSON strings. Set-Cookie is saved to {http_cookies}.'
              }}
            </p>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '期望状态码' : 'Expect Status' }}</label>
              <input
                v-model="selectedNode.expect_status"
                placeholder="2xx / 200,201 / any"
                class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时 (秒)' : 'Timeout (s)' }}</label>
              <input
                v-model.number="selectedNode.timeout"
                type="number"
                min="1"
                max="30"
                class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
          </div>
        </div>
      </details>
    </template>

    <!-- 6. forward_message -->
    <template v-else-if="selectedNode.type === 'forward_message'">
      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标会话' : 'Target Chat' }}</label>
          <button
            type="button"
            @click="emit('open-chat-picker', 'node_target_chat', { allowMe: true, title: locale === 'zh' ? '选择转发目标会话' : 'Pick Forward Target' })"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
          >
            <ListChecks class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
          </button>
        </div>
        <input
          v-model="selectedNode.target_chat"
          placeholder="me / @username / -1001234567890"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '转发方式' : 'Forward Mode' }}</label>
        <CustomSelect
          v-model="selectedNode.mode"
          size="sm"
          :options="[
            { value: 'forward', label: locale === 'zh' ? '原样转发（保留原来源）' : 'Forward (keep source)' },
            { value: 'copy', label: locale === 'zh' ? '无来源复制发送（支持自定义前缀）' : 'Copy without forward header' },
          ]"
        />
      </div>
      <div v-if="selectedNode.mode === 'copy'" class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '自定义前缀（选填）' : 'Prefix (Optional)' }}</label>
        <input
          v-model="selectedNode.copy_prefix"
          :placeholder="locale === 'zh' ? '【{chat_title}】{sender}:' : '[{chat_title}] {sender}:'"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
        <div class="flex flex-wrap gap-1">
          <button
            v-for="chip in templateVarChips"
            :key="chip.token"
            type="button"
            @click="emit('append-var', 'copy_prefix', chip.token)"
            class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
          >
            {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
          </button>
        </div>
      </div>
    </template>

    <!-- 7. push_notify -->
    <template v-else-if="selectedNode.type === 'push_notify'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '推送渠道' : 'Channel' }}</label>
        <CustomSelect
          v-model="selectedNode.channel"
          size="sm"
          :options="[
            { value: 'default', label: locale === 'zh' ? '跟随系统默认渠道' : 'System Default' },
            { value: 'telegram', label: 'Telegram Bot' },
            { value: 'bark', label: 'Bark' },
            { value: 'webhook', label: 'Webhook' },
          ]"
        />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '通知标题' : 'Title' }}</label>
        <input
          v-model="selectedNode.title"
          class="w-full h-9 px-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '通知正文模板' : 'Body Template' }}</label>
        <textarea
          v-model="selectedNode.body"
          rows="3"
          class="w-full p-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
        <div class="flex flex-wrap gap-1">
          <button
            v-for="chip in templateVarChips"
            :key="chip.token"
            type="button"
            @click="emit('append-var', 'body', chip.token)"
            class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
          >
            {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
          </button>
        </div>
      </div>
      <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
        <input type="checkbox" v-model="selectedNode.include_url" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '附带原消息直达链接' : 'Include message link' }}</span>
      </label>
    </template>

    <!-- 8. reply_message -->
    <template v-else-if="selectedNode.type === 'reply_message'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '回复内容' : 'Reply Text' }}</label>
        <textarea
          v-model="selectedNode.text"
          rows="3"
          :placeholder="locale === 'zh' ? '如：参与抽奖 或 {group1}' : 'e.g. Join or {group1}'"
          class="w-full p-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
        <div class="flex flex-wrap gap-1">
          <button
            v-for="chip in templateVarChips"
            :key="chip.token"
            type="button"
            @click="emit('append-var', 'text', chip.token)"
            class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
          >
            {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
          </button>
        </div>
      </div>
      <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
        <input type="checkbox" v-model="selectedNode.quote_trigger" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '引用原消息回复' : 'Quote triggered message' }}</span>
      </label>
    </template>

    <!-- 9. ai_reply -->
    <template v-else-if="selectedNode.type === 'ai_reply'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? 'AI 处理指令（Prompt）' : 'AI Prompt' }}</label>
        <textarea
          v-model="selectedNode.prompt"
          rows="3"
          class="w-full p-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
        <div class="flex flex-wrap gap-1">
          <button
            v-for="chip in templateVarChips"
            :key="chip.token"
            type="button"
            @click="emit('append-var', 'prompt', chip.token)"
            class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
          >
            {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
          </button>
        </div>
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? 'AI 结果输出方式' : 'Output Action' }}</label>
        <CustomSelect
          v-model="selectedNode.action"
          size="sm"
          :options="[
            { value: 'push', label: locale === 'zh' ? '推送到通知中心' : 'Push Notification' },
            { value: 'forward', label: locale === 'zh' ? '发送到指定会话/收藏夹' : 'Send to Target Chat' },
            { value: 'reply', label: locale === 'zh' ? '直接回复到当前会话' : 'Reply in Current Chat' },
          ]"
        />
      </div>
      <div v-if="selectedNode.action === 'forward'" class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标会话' : 'Target Chat' }}</label>
          <button
            type="button"
            @click="emit('open-chat-picker', 'node_target_chat', { allowMe: true, title: locale === 'zh' ? '选择 AI 发送目标会话' : 'Pick AI Output Chat' })"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
          >
            <ListChecks class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
          </button>
        </div>
        <input
          v-model="selectedNode.target_chat"
          placeholder="me / @username / -100..."
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <label v-if="selectedNode.action === 'reply'" class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
        <input type="checkbox" v-model="selectedNode.quote_trigger" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '引用原消息回复' : 'Quote triggered message' }}</span>
      </label>
    </template>

    <!-- 10. condition (Branch / Early Stop) -->
    <template v-else-if="selectedNode.type === 'condition'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '判断方式' : 'Operator' }}</label>
        <CustomSelect
          v-model="selectedNode.operator"
          size="sm"
          :options="[
            { value: 'contains', label: locale === 'zh' ? '包含以下任意关键词' : 'Contains any keyword' },
            { value: 'not_contains', label: locale === 'zh' ? '不包含以下关键词' : 'Does not contain' },
            { value: 'regex', label: locale === 'zh' ? '匹配正则表达式' : 'Matches regex' },
            { value: 'gte', label: locale === 'zh' ? '数值大于等于 (>=)' : 'Number >=' },
            { value: 'gt', label: locale === 'zh' ? '数值大于 (>)' : 'Number >' },
            { value: 'lte', label: locale === 'zh' ? '数值小于等于 (<=)' : 'Number <=' },
            { value: 'lt', label: locale === 'zh' ? '数值小于 (<)' : 'Number <' },
            { value: 'eq_num', label: locale === 'zh' ? '数值等于 (==)' : 'Number ==' },
          ]"
        />
      </div>
      <div v-if="['gte', 'lte', 'gt', 'lt', 'eq_num'].includes(selectedNode.operator)" class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '比较来源变量（留空取最近提取值）' : 'Left Value Template (optional)' }}</label>
        <input
          v-model="selectedNode.source_template"
          placeholder="{var.points_total} / {extracted}"
          class="w-full h-8 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">
          {{
            ['gte', 'lte', 'gt', 'lt', 'eq_num'].includes(selectedNode.operator)
              ? (locale === 'zh' ? '比较阈值（数字或变量）' : 'Numeric Threshold')
              : (locale === 'zh' ? '判断关键词（逗号或换行分隔）' : 'Keywords')
          }}
        </label>
        <textarea
          v-model="selectedNode.keywords"
          rows="2"
          :placeholder="
            ['gte', 'lte', 'gt', 'lt', 'eq_num'].includes(selectedNode.operator)
              ? '100'
              : (locale === 'zh' ? '例如：已签到, 已经签到, 明天再来' : 'e.g. already checked in')
          "
          class="w-full p-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        ></textarea>
      </div>
      <div class="p-2.5 rounded-md bg-[var(--tg-subtle)]/75 border border-[var(--tg-border)] space-y-2">
        <div class="text-[11px] font-semibold text-[var(--tg-text)]">
          {{ locale === 'zh' ? '分叉执行（也可直接在画布点 + 是 / + 否）' : 'True / False Branches' }}
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-emerald-400 font-medium block">
            {{ locale === 'zh' ? '条件满足 (是) → 跳转节点' : 'If True → Step' }}
          </label>
          <CustomSelect
            :modelValue="selectedNode.true_step_id || ''"
            @update:modelValue="emit('sync-condition-branch', selectedNode, 'true', String($event))"
            size="xs"
            triggerClass="!border-emerald-500/35 !bg-[var(--tg-surface)] focus:!border-emerald-500"
            :options="conditionBranchTargetOptions"
          />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-rose-400 font-medium block">
            {{ locale === 'zh' ? '条件不满足 (否) → 跳转节点' : 'If False → Step' }}
          </label>
          <CustomSelect
            :modelValue="selectedNode.false_step_id || ''"
            @update:modelValue="emit('sync-condition-branch', selectedNode, 'false', String($event))"
            size="xs"
            triggerClass="!border-rose-500/35 !bg-[var(--tg-surface)] focus:!border-rose-500"
            :options="conditionBranchTargetOptions"
          />
        </div>
      </div>
      <div v-if="!selectedNode.true_step_id && !selectedNode.false_step_id" class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '未连分支时的默认策略' : 'Default Fallback (No Branch)' }}</label>
        <CustomSelect
          v-model="selectedNode.on_match"
          size="sm"
          :options="[
            { value: 'stop_success', label: locale === 'zh' ? '命中时直接成功结束' : 'Stop as success when matched' },
            { value: 'continue', label: locale === 'zh' ? '命中才继续，否则结束' : 'Continue only when matched' },
          ]"
        />
      </div>
    </template>

    <!-- 10.5 set_var (Persistent Account Variable) -->
    <template v-else-if="selectedNode.type === 'set_var'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '变量名（引用为 {var.变量名}）' : 'Variable Name ({var.name})' }}</label>
        <input
          v-model="selectedNode.var_name"
          placeholder="points_total"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '写入值模板（或累加增量）' : 'Value / Increment Template' }}</label>
        <input
          v-model="selectedNode.value_template"
          placeholder="{extracted}"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
        <div class="flex flex-wrap gap-1">
          <button
            v-for="chip in templateVarChips"
            :key="`sv_${chip.token}`"
            type="button"
            @click="emit('append-var', 'value_template', chip.token)"
            class="px-1.5 py-0.5 rounded-lg text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-emerald-500/60"
          >
            {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
          </button>
        </div>
      </div>
      <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
        <input type="checkbox" v-model="selectedNode.persist_to_account" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '持久化保存到账号（跨天/跨任务保留）' : 'Persist to account (survives across runs)' }}</span>
      </label>
      <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
        <input type="checkbox" v-model="selectedNode.increment" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '数值累加模式（原值 + 本次值）' : 'Numeric increment (existing + value)' }}</span>
      </label>
    </template>

    <!-- 10.6 run_workflow (Chain Sub-Workflow) -->
    <template v-else-if="selectedNode.type === 'run_workflow'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '目标子工作流' : 'Target Sub-Workflow' }}
        </label>
        <CustomSelect
          :modelValue="selectedNode.target_workflow_id || ''"
          @update:modelValue="selectedNode.target_workflow_id = String($event || '')"
          size="xs"
          :options="[
            { value: '', label: locale === 'zh' ? '请选择子工作流...' : 'Select sub-workflow...' },
            ...(availableWorkflows || []).map((w) => ({ value: w.id, label: w.name })),
          ]"
        />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '透传变量（逗号分隔，* = 全部）' : 'Pass Variables (comma-separated, * = all)' }}
        </label>
        <input
          v-model="selectedNode.pass_vars"
          placeholder="*"
          class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
        <input type="checkbox" v-model="selectedNode.wait_completion" class="accent-emerald-500" />
        <span>{{ locale === 'zh' ? '同步等待子工作流完成（可回收提取值）' : 'Wait for sub-workflow completion' }}</span>
      </label>
    </template>

    <!-- 11. switch_target -->
    <template v-else-if="selectedNode.type === 'switch_target'">
      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs font-medium text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '切换到目标机器人 / 群组' : 'New Target Bot / Chat' }}
          </label>
          <button
            type="button"
            @click="emit('open-chat-picker', 'node_switch_target', { allowMe: true, title: locale === 'zh' ? '选择要切换的目标会话' : 'Pick Target to Switch To' })"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
          >
            <ListChecks class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
          </button>
        </div>
        <input
          v-model="selectedNode.target"
          :placeholder="locale === 'zh' ? '@用户名 / https://t.me/xxx_bot / 群ID / me' : '@username / t.me link / chat ID / me'"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
        <input type="checkbox" v-model="selectedNode.auto_start" class="mt-0.5 accent-emerald-500" />
        <span class="leading-snug">{{ locale === 'zh' ? '切换后自动发送 /start（适用于需要激活菜单的 Bot）' : 'Auto-send /start after switching' }}</span>
      </label>
      <div v-if="selectedNode.auto_start" class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ t('workflows.field.waitReply') }}</label>
        <input
          v-model.number="selectedNode.wait_reply_seconds"
          type="number"
          min="0"
          max="30"
          class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
    </template>

    <!-- Open Mini App / WebApp Verification -->
    <template v-else-if="selectedNode.type === 'open_webapp'">
      <div class="space-y-2.5">
        <div class="p-2.5 rounded-md bg-cyan-500/10 border border-cyan-500/25 text-[11px] text-cyan-200/90 leading-relaxed">
          {{ locale === 'zh'
            ? '零配置开箱即用：自动识别验证小程序 → 过 Cloudflare/人机验证 → 自动点击「已验证，继续」；今日已验证则自动跳过。'
            : 'Zero-config ready: auto-detects verify Mini App -> solves CAPTCHA -> clicks confirm button; skips if already verified.' }}
        </div>
        <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
          <input type="checkbox" v-model="selectedNode.captcha_auto_solve" class="mt-0.5 accent-emerald-500" />
          <span class="leading-snug">{{ locale === 'zh' ? '自动过人机验证（Cloudflare Turnstile / reCAPTCHA / hCaptcha）' : 'Auto-pass CAPTCHA (Turnstile / reCAPTCHA / hCaptcha)' }}</span>
        </label>
        <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
          <input type="checkbox" v-model="selectedNode.optional" class="mt-0.5 accent-emerald-500" />
          <span class="leading-snug">{{ locale === 'zh' ? '未弹出验证小程序时自动跳过（适合每日仅验证一次的机器人）' : 'Skip if no verification Mini App button appears' }}</span>
        </label>

        <details
          :open="Boolean(selectedNode.button_text || selectedNode.confirm_button_text || selectedNode.webapp_url || selectedNode.post_click_text || selectedNode.post_click_selector)"
          class="rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 p-2"
        >
          <summary class="text-[11px] font-medium text-[var(--tg-muted)] cursor-pointer select-none">
            {{ locale === 'zh' ? '自定义按钮文字与高级选项（一般无需填写）' : 'Custom button matching & advanced options (optional)' }}
          </summary>
          <div class="mt-2.5 space-y-2.5">
            <div class="space-y-1">
              <label class="text-[11px] font-medium text-[var(--tg-muted)]">
                {{ locale === 'zh' ? '匹配小程序按钮文字（留空自动取首个，支持逗号分隔）' : 'Verify Mini App Button Text (blank = auto)' }}
              </label>
              <input
                v-model="selectedNode.button_text"
                :placeholder="locale === 'zh' ? '留空自动识别，如：立即验证, 安全验证' : 'Blank = auto, e.g. Verify Now'"
                class="w-full h-8 px-2 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] font-medium text-[var(--tg-muted)]">
                {{ locale === 'zh' ? '验证通过后点击机器人确认按钮（留空自动识别「已验证/继续」）' : 'Post-Verify Bot Confirm Button (blank = auto)' }}
              </label>
              <input
                v-model="selectedNode.confirm_button_text"
                :placeholder="locale === 'zh' ? '留空自动识别，如：已验证，继续' : 'Blank = auto, e.g. Verified, Continue'"
                class="w-full h-8 px-2 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] font-medium text-[var(--tg-muted)]">
                {{ locale === 'zh' ? '过验证后点击小程序页内按钮文字（纯网页签到用）' : 'In-Page Button Text after CAPTCHA' }}
              </label>
              <input
                v-model="selectedNode.post_click_text"
                :placeholder="locale === 'zh' ? '例如：立即签到 / 确认提交（留空不点击）' : 'e.g. Check-in / Submit'"
                class="w-full h-8 px-2 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] font-medium text-[var(--tg-muted)]">
                {{ locale === 'zh' ? '或页内元素 CSS 选择器' : 'Or CSS Selector' }}
              </label>
              <input
                v-model="selectedNode.post_click_selector"
                placeholder="#checkin-btn, button.submit"
                class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] font-medium text-[var(--tg-muted)]">
                {{ locale === 'zh' ? '直连小程序链接（覆盖按钮自动识别）' : 'Direct Mini App URL' }}
              </label>
              <input
                v-model="selectedNode.webapp_url"
                placeholder="https://miniapp.example.com/verify"
                class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="grid grid-cols-2 gap-2">
              <div class="space-y-1">
                <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '保存变量前缀' : 'Var Prefix' }}</label>
                <input
                  v-model="selectedNode.save_as"
                  placeholder="webapp"
                  class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
                />
              </div>
              <div class="space-y-1">
                <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '等待按钮出现(秒)' : 'Wait Button (s)' }}</label>
                <input
                  v-model.number="selectedNode.wait_timeout"
                  type="number"
                  min="1"
                  max="60"
                  class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
                />
              </div>
            </div>
            <label class="flex items-center gap-2 text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">
              <input type="checkbox" v-model="selectedNode.fetch_page" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '同时访问小程序首页检测状态' : 'Also fetch Mini App page (HTTP GET)' }}</span>
            </label>
            <div class="pt-2 border-t border-[var(--tg-border)] space-y-2">
              <div class="flex items-center justify-between">
                <span class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '过验证后多步动作序列' : 'Post-Verify Actions' }}</span>
                <button
                  type="button"
                  @click="addWebappAction(selectedNode)"
                  class="px-2 py-0.5 rounded text-[10px] tg-chip hover:border-emerald-500/60"
                >
                  + {{ locale === 'zh' ? '添加动作' : 'Add' }}
                </button>
              </div>
              <div
                v-for="(act, aIdx) in (selectedNode.actions || [])"
                :key="`wa_act_${aIdx}`"
                class="p-2 rounded border border-[var(--tg-border)] bg-[var(--tg-surface)] space-y-1.5"
              >
                <div class="flex items-center gap-1.5">
                  <CustomSelect
                    v-model="act.type"
                    size="xs"
                    className="flex-1"
                    :options="[
                      { value: 'click_text', label: locale === 'zh' ? '点击文字' : 'Click text' },
                      { value: 'click_selector', label: locale === 'zh' ? '点击选择器' : 'Click selector' },
                      { value: 'wait', label: locale === 'zh' ? '等待(秒)' : 'Wait (s)' },
                      { value: 'extract_text', label: locale === 'zh' ? '提取文本' : 'Extract text' },
                      { value: 'extract_api_json', label: locale === 'zh' ? '提取 API JSON' : 'Extract API JSON' },
                    ]"
                  />
                  <button
                    type="button"
                    @click="removeWebappAction(selectedNode, Number(aIdx))"
                    class="w-6 h-6 rounded inline-flex items-center justify-center text-[var(--tg-muted)] hover:text-rose-400"
                    :aria-label="locale === 'zh' ? '删除动作' : 'Remove action'"
                  >
                    <X class="w-3 h-3" />
                  </button>
                </div>
                <input
                  v-model="act.value"
                  :placeholder="act.type === 'wait' ? '2' : act.type === 'extract_api_json' ? '/api/checkin' : (locale === 'zh' ? '按钮文字 / CSS 选择器' : 'Text or selector')"
                  class="w-full h-7 px-2 text-[11px] font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                />
                <div v-if="act.type === 'extract_text' || act.type === 'extract_api_json'" class="grid grid-cols-2 gap-1.5">
                  <input
                    v-if="act.type === 'extract_api_json'"
                    v-model="act.json_path"
                    placeholder="data.code"
                    class="w-full h-7 px-2 text-[11px] font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                  />
                  <input
                    v-model="act.save_as"
                    :class="act.type === 'extract_text' ? 'col-span-2' : ''"
                    placeholder="save_as var"
                    class="w-full h-7 px-2 text-[11px] font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                  />
                </div>
              </div>
              <label class="flex items-center gap-2 text-[11px] text-[var(--tg-text)] cursor-pointer pt-1">
                <input type="checkbox" v-model="selectedNode.save_to_vault" class="accent-emerald-500" />
                <span>{{ locale === 'zh' ? '提取结果存入战利品/卡密库' : 'Save extracted result to Loot Vault' }}</span>
              </label>
            </div>
            <p class="text-[10px] text-[var(--tg-muted)] leading-relaxed">
              {{ locale === 'zh'
                ? '同时自动写入 {webapp.init_data} / {webapp.cookies} / {webapp.cf_clearance} / {webapp.user_agent} / {webapp.turnstile_token} / {webapp.page_text}，可供后续 Webhook 节点使用。'
                : 'Also populates {webapp.init_data} / {webapp.cookies} / {webapp.cf_clearance} / {webapp.user_agent} / {webapp.turnstile_token} / {webapp.page_text}.' }}
            </p>
          </div>
        </details>
      </div>
    </template>

    <!-- Legacy node types support -->
    <template v-else-if="selectedNode.type === 'start_bot'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.botUrl') }}</label>
        <input
          v-model="selectedNode.bot_url"
          :placeholder="t('workflows.field.botUrlPlaceholder')"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
    </template>
    <template v-else-if="selectedNode.type === 'auto_join_required'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.verifyBtn') }}</label>
        <input
          v-model="selectedNode.verify_button_text"
          :placeholder="t('workflows.field.verifyBtnPlaceholder')"
          class="w-full h-9 px-2.5 text-xs rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <div class="space-y-1.5 pt-2 border-t border-[var(--tg-border)] text-xs text-[var(--tg-text)]">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '临时群自动退群（天，0=不退）' : 'Auto-leave after (days, 0=keep)' }}</label>
        <input
          v-model.number="selectedNode.ephemeral_keep_days"
          type="number"
          min="0"
          max="365"
          placeholder="0"
          class="w-full h-8 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" v-model="selectedNode.auto_mute" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '加群后自动静音' : 'Auto-mute after join' }}</span>
        </label>
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" v-model="selectedNode.auto_archive" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '加群后自动归档' : 'Auto-archive after join' }}</span>
        </label>
      </div>
    </template>
    <template v-else-if="selectedNode.type === 'react_message'">
      <div class="space-y-2.5 text-xs">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标频道/群组（留空使用当前目标）' : 'Target chat (optional)' }}</label>
          <input v-model="selectedNode.target" placeholder="@channel" class="w-full h-8.5 px-2.5 font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
        </div>
        <div class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '表情列表（逗号分隔随机选）' : 'Emojis (comma-separated)' }}</label>
            <input v-model="selectedNode.emojis" placeholder="👍,🔥,🎉" class="w-full h-8.5 px-2.5 rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '最近消息条数 (1-5)' : 'Message count (1-5)' }}</label>
            <input v-model.number="selectedNode.count" type="number" min="1" max="5" class="w-full h-8.5 px-2.5 font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
          </div>
        </div>
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" v-model="selectedNode.mark_read" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '互动前标记聊天已读' : 'Mark chat as read first' }}</span>
        </label>
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" v-model="selectedNode.react_trigger_message" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '监控触发时优先点赞原消息' : 'React to trigger message directly' }}</span>
        </label>
      </div>
    </template>
    <template v-else-if="selectedNode.type === 'loop'">
      <div class="space-y-2.5 text-xs">
        <div class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '最大循环次数 (1-20)' : 'Max iterations (1-20)' }}</label>
            <input v-model.number="selectedNode.max_iterations" type="number" min="1" max="20" class="w-full h-8.5 px-2.5 font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '每次间隔秒数' : 'Iteration delay (s)' }}</label>
            <input v-model="selectedNode.iteration_delay" placeholder="1-3" class="w-full h-8.5 px-2.5 font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
          </div>
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '回跳节点 ID（留空=上一节点）' : 'Target step ID (blank=prev)' }}</label>
          <input v-model="selectedNode.target_step_id" class="w-full h-8.5 px-2.5 font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '提前结束关键词/正则（可选）' : 'Break keyword/regex (optional)' }}</label>
          <input v-model="selectedNode.break_pattern" :placeholder="locale === 'zh' ? '如：今日次数已用完' : 'e.g. no attempts left'" class="w-full h-8.5 px-2.5 rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
        </div>
      </div>
    </template>
    <template v-else-if="selectedNode.type === 'run_script'">
      <div class="space-y-2.5 text-xs">
        <div class="space-y-1">
          <div class="flex items-center justify-between gap-2">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '脚本相对路径' : 'Script Relative Path' }}</label>
            <button
              type="button"
              @click="loadAvailableScripts(true)"
              class="text-[10px] text-emerald-400 hover:underline cursor-pointer"
            >
              {{ loadingScripts ? '...' : (locale === 'zh' ? '刷新列表' : 'Refresh') }}
            </button>
          </div>
          <select
            v-if="availableScripts.length > 0"
            :value="selectedNode.script_path || ''"
            @change="selectedNode.script_path = ($event.target as HTMLSelectElement).value; emit('mark-dirty')"
            class="w-full h-8.5 px-2 font-mono text-[11px] rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          >
            <option value="">{{ locale === 'zh' ? '-- 从脚本库选择 --' : '-- Pick from Scripts --' }}</option>
            <option v-for="sf in availableScripts" :key="sf.path" :value="sf.path">
              {{ sf.path }}
            </option>
          </select>
          <input
            v-model="selectedNode.script_path"
            @input="emit('mark-dirty')"
            placeholder="中转站签到/WONG中转站_签到.py"
            class="w-full h-8.5 px-2.5 font-mono text-[11px] rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
          <input
            ref="stepScriptUploadRef"
            type="file"
            accept=".py,.js,.mjs,.cjs,.sh"
            class="hidden"
            @change="handleStepScriptUpload"
          />
          <div class="grid grid-cols-2 gap-1.5 pt-0.5">
            <button
              type="button"
              @click="showCodeEditorModal = true"
              class="tg-btn-soft h-7.5 px-2 rounded-md text-[11px] inline-flex items-center justify-center gap-1"
            >
              <Code2 class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '编辑 / 新建代码' : 'Edit / New Code' }}</span>
            </button>
            <button
              type="button"
              :disabled="uploadingStepScript"
              @click="stepScriptUploadRef?.click()"
              class="tg-btn-secondary h-7.5 px-2 rounded-md text-[11px] inline-flex items-center justify-center gap-1 disabled:opacity-50"
            >
              <Upload class="w-3.5 h-3.5" />
              <span>{{ uploadingStepScript ? '...' : (locale === 'zh' ? '上传本地脚本' : 'Upload Script') }}</span>
            </button>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时时间（秒）' : 'Timeout (s)' }}</label>
            <input
              v-model.number="selectedNode.timeout_seconds"
              @input="emit('mark-dirty')"
              type="number"
              min="5"
              max="1800"
              class="w-full h-8.5 px-2.5 font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '输出提取正则（选填）' : 'Extract Regex (Optional)' }}</label>
            <input
              v-model="selectedNode.extract_regex"
              @input="emit('mark-dirty')"
              placeholder="当前额度[:：]\s*(\d+)"
              class="w-full h-8.5 px-2.5 font-mono text-[11px] rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]"
            />
          </div>
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '节点临时环境变量（每行 KEY=VALUE，覆盖全局加密变量）' : 'Step Env Overrides (KEY=VALUE per line)' }}</label>
          <textarea
            v-model="selectedNode.extra_env"
            @input="emit('mark-dirty')"
            rows="3"
            placeholder="ENABLE_RANDOM_DELAY=false"
            class="w-full p-2 font-mono text-[11px] rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          ></textarea>
        </div>
        <div class="flex flex-wrap items-center gap-4 pt-1">
          <label class="inline-flex items-center gap-1.5 text-[11px] text-[var(--tg-text)] cursor-pointer">
            <input type="checkbox" v-model="selectedNode.save_to_vault" @change="emit('mark-dirty')" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '产出存入战利品库' : 'Save output to Loot Vault' }}</span>
          </label>
          <label class="inline-flex items-center gap-1.5 text-[11px] text-[var(--tg-text)] cursor-pointer">
            <input type="checkbox" v-model="selectedNode.optional" @change="emit('mark-dirty')" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '失败时忽略继续' : 'Optional (ignore error)' }}</span>
          </label>
        </div>
      </div>
    </template>
    <template v-else-if="selectedNode.type === 'wait'">
      <div class="space-y-1.5">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ t('workflows.field.waitSeconds') }}</label>
        <input
          v-model="selectedNode.seconds"
          :placeholder="t('workflows.field.waitSecondsPlaceholder')"
          class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
    </template>

    <!-- Universal Per-Step Post-Delay & Fault Tolerance Section -->
    <details v-if="selectedNode.type !== 'wait'" class="pt-3 border-t border-[var(--tg-border)]">
      <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">
        {{ locale === 'zh' ? '高级容错与延迟（重试 / 忽略失败 / 延迟）' : 'Retries, Error Handling & Delay' }}
        <span v-if="(selectedNode.retry_count ?? 0) > 0 || selectedNode.on_error === 'continue' || selectedNode.delay_after" class="ml-1 text-emerald-400">· {{ locale === 'zh' ? '已配置' : 'Configured' }}</span>
      </summary>
      <div class="mt-3 space-y-3">
        <div class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)] block">{{ locale === 'zh' ? '失败重试次数' : 'Retries' }}</label>
            <CustomSelect
              :modelValue="selectedNode.retry_count ?? 0"
              @update:modelValue="selectedNode.retry_count = Number($event)"
              size="xs"
              triggerClass="font-mono"
              :options="[
                { value: 0, label: '0' },
                { value: 1, label: '1' },
                { value: 2, label: '2' },
                { value: 3, label: '3' },
              ]"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)] block">{{ locale === 'zh' ? '重试间隔 (秒, 0=自动)' : 'Retry delay (s)' }}</label>
            <input v-model.number="selectedNode.retry_delay" type="number" min="0" max="60" placeholder="0" class="w-full h-7.5 px-2 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)]" />
          </div>
          <div class="space-y-1 col-span-2">
            <label class="text-[11px] text-[var(--tg-muted)] block">{{ locale === 'zh' ? '失败处理' : 'On Error' }}</label>
            <CustomSelect
              :modelValue="selectedNode.on_error || 'stop'"
              @update:modelValue="selectedNode.on_error = ($event as 'stop' | 'continue')"
              size="xs"
              :options="[
                { value: 'stop', label: locale === 'zh' ? '中止任务' : 'Stop' },
                { value: 'continue', label: locale === 'zh' ? '忽略并继续' : 'Continue' },
              ]"
            />
          </div>
        </div>

        <div class="space-y-2">
          <label class="flex items-center gap-1.5 text-xs font-medium text-[var(--tg-text)]">
            <Clock class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
            <span>{{ t('workflows.field.delayAfter') }}</span>
          </label>
          <input
            v-model="selectedNode.delay_after"
            :placeholder="t('workflows.field.delayAfterPlaceholder')"
            class="w-full h-9 px-2.5 text-xs font-mono rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          />
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="preset in delayPresets"
              :key="preset.label"
              type="button"
              @click="selectedNode.delay_after = preset.value"
              class="px-2 py-0.5 text-[11px] font-mono border transition-colors"
              :class="
                (selectedNode.delay_after || '') === preset.value
                  ? 'rounded-md tg-chip-active font-medium'
                  : 'rounded-md tg-chip'
              "
            >
              {{ locale === 'zh' ? preset.label : (preset.labelEn || preset.label) }}
            </button>
          </div>
        </div>
      </div>
    </details>

    <ScriptCodeEditorModal
      v-if="showCodeEditorModal"
      :isOpen="showCodeEditorModal"
      :scriptPath="selectedNode.script_path || ''"
      @close="showCodeEditorModal = false"
      @update:scriptPath="selectedNode.script_path = $event; emit('mark-dirty')"
      @saved="loadAvailableScripts(true)"
    />
  </div>
</template>
