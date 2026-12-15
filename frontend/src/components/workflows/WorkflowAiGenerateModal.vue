<script setup lang="ts">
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

const handleGenerate = async () => {
  const prompt = promptText.value.trim()
  if (!prompt || loading.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  loading.value = true
  try {
    const res = await aiGenerateWorkflow(token, {
      prompt,
      preferred_category: props.preferredCategory,
    })
    const summary =
      locale.value === 'zh'
        ? `${res.mode === 'ai' ? 'AI' : '智能解析'}已生成流程：${res.summary}`
        : `Generated: ${res.summary}`
    emit('generated', res.draft, summary, res.warnings)
    promptText.value = ''
    emit('close')
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? 'AI 生成失败' : 'Generation failed'))
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? 'AI 生成任务流' : 'AI Workflow Generator'"
  >
    <div class="space-y-3">
      <p class="text-xs text-[var(--tg-muted)] leading-relaxed">
        {{
          locale === 'zh'
            ? '用白话描述你想自动执行的签到或监控需求，AI 会直接生成完整画布节点与连线（生成后可在画布微调）。'
            : 'Describe your automation in plain language and AI will build the workflow nodes on the canvas.'
        }}
      </p>
      <textarea
        v-model="promptText"
        rows="4"
        @keydown.ctrl.enter.prevent="handleGenerate"
        @keydown.meta.enter.prevent="handleGenerate"
        :placeholder="
          locale === 'zh'
            ? '例如：每天早上 8:00 给 @EmbySignBot 发送 /checkin，然后点击「每日签到」按钮，检查回复包含「签到成功」'
            : 'e.g. Daily at 08:00 send /checkin to @EmbySignBot, click Check In button, verify success'
        "
        class="w-full p-3 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-violet-500 resize-none leading-relaxed"
      ></textarea>
      <div class="text-[11px] text-[var(--tg-muted)]">
        {{
          locale === 'zh'
            ? '提示：按 Ctrl + Enter 可直接生成；未配置 AI API 时会自动使用本地智能解析。'
            : 'Tip: Press Ctrl + Enter to generate.'
        }}
      </div>
    </div>
    <template #footer>
      <button
        type="button"
        @click="emit('close')"
        class="px-3.5 py-2 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
      >
        {{ locale === 'zh' ? '取消' : 'Cancel' }}
      </button>
      <button
        type="button"
        @click="handleGenerate"
        :disabled="loading || !promptText.trim()"
        class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-45"
      >
        <Loader2 v-if="loading" class="w-3.5 h-3.5 animate-spin" />
        <Sparkles v-else class="w-3.5 h-3.5" />
        <span>{{
          loading
            ? locale === 'zh'
              ? '生成中...'
              : 'Generating...'
            : locale === 'zh'
              ? '生成任务流'
              : 'Generate Flow'
        }}</span>
      </button>
    </template>
  </Modal>
</template>
