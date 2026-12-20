<script setup lang="ts">
import { getAuthToken } from '../../lib/jwt'
import { ref } from 'vue'
import { Loader2, Sparkles } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import { aiGenerateWorkflow, type WorkflowCategory, type WorkflowItem } from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const { locale } = useI18n()
const toast = useToast()

const props = defineProps<{
  isOpen: boolean
  preferredCategory: WorkflowCategory
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'generated', draft: WorkflowItem, summary: string, warnings?: string[]): void
}>()

const promptText = ref('')
const loading = ref(false)

const quickExamples = [
  {
    zh: '每天 8 点给 @EmbyBot 发 /checkin 签到',
    en: 'Daily 08:00 send /checkin to @EmbyBot',
  },
  {
    zh: '发 /sign 后点击「每日签到」并检查成功',
    en: 'Send /sign, click Check In button, verify success',
  },
  {
    zh: '监控群内「红包」关键词并推送通知',
    en: 'Monitor group for giveaway keyword & push alert',
  },
]

const handleGenerate = async () => {
  const prompt = promptText.value.trim()
  if (!prompt || loading.value) return
  const token = getAuthToken()
  loading.value = true
  try {
    const res = await aiGenerateWorkflow(token, {
      prompt,
      preferred_category: props.preferredCategory,
    })
    const summary =
      locale.value === 'zh'
        ? `${res.mode === 'ai' ? 'AI' : '智能解析'}已生成：${res.summary}`
        : `Generated: ${res.summary}`
    emit('generated', res.draft, summary, res.warnings)
    promptText.value = ''
    emit('close')
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '生成失败' : 'Generation failed'))
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? 'AI 一句话建任务' : 'AI Flow Generator'"
  >
    <div class="space-y-3">
      <textarea
        v-model="promptText"
        rows="3"
        @keydown.ctrl.enter.prevent="handleGenerate"
        @keydown.meta.enter.prevent="handleGenerate"
        :placeholder="
          locale === 'zh'
            ? '说说你想自动做什么，如：每天 8 点给 @SignBot 发 /checkin...'
            : 'Describe what to automate, e.g. Daily 08:00 send /checkin to @SignBot...'
        "
        class="w-full p-3 rounded-md text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60 resize-none leading-relaxed"
      ></textarea>

      <div class="flex flex-wrap gap-1.5">
        <button
          v-for="(ex, idx) in quickExamples"
          :key="idx"
          type="button"
          @click="promptText = locale === 'zh' ? ex.zh : ex.en"
          class="px-2.5 py-1 rounded-lg text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] bg-[var(--tg-subtle)] hover:bg-emerald-500/10 border border-[var(--tg-border)] hover:border-emerald-500/60/35 transition-colors text-left"
        >
          {{ locale === 'zh' ? ex.zh : ex.en }}
        </button>
      </div>
    </div>
    <template #footer>
      <button
        type="button"
        @click="emit('close')"
        class="px-3.5 py-2 rounded-md text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
      >
        {{ locale === 'zh' ? '取消' : 'Cancel' }}
      </button>
      <button
        type="button"
        @click="handleGenerate"
        :disabled="loading || !promptText.trim()"
        class="inline-flex items-center gap-1.5 px-4 py-2 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-45"
      >
        <Loader2 v-if="loading" class="w-3.5 h-3.5 animate-spin" />
        <Sparkles v-else class="w-3.5 h-3.5" />
        <span>{{
          loading
            ? locale === 'zh'
              ? '生成中...'
              : 'Generating...'
            : locale === 'zh'
              ? '立即生成'
              : 'Generate'
        }}</span>
      </button>
    </template>
  </Modal>
</template>
