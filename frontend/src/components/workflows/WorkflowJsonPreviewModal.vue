<script setup lang="ts">
import { computed, onMounted, onUnmounted } from 'vue'
import { Copy, Download, Code2, X } from 'lucide-vue-next'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { redactDiagnosticText } from '../../lib/redact'

const { locale } = useI18n()
const toast = useToast()

const props = defineProps<{
  isOpen: boolean
  workflowName: string
  jsonPayload: Record<string, any>
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const onKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && props.isOpen) {
    emit('close')
  }
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))

const prettyJson = computed(() => {
  try {
    return redactDiagnosticText(JSON.stringify(props.jsonPayload, null, 2))
  } catch {
    return '{}'
  }
})

const copyJson = async () => {
  try {
    await navigator.clipboard.writeText(prettyJson.value)
    toast.success(locale.value === 'zh' ? '已复制脱敏工作流 JSON' : 'Copied redacted workflow JSON')
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败' : 'Copy failed')
  }
}

const downloadJson = () => {
  const blob = new Blob([prettyJson.value], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  const safeName = (props.workflowName || 'workflow').replace(/[\\/:*?"<>|]/g, '_').slice(0, 40)
  a.download = `workflow-${safeName}.json`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
  toast.success(locale.value === 'zh' ? '已下载脱敏 JSON' : 'Downloaded JSON')
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="isOpen"
      data-tg-modal="open"
      @click.self="emit('close')"
      class="fixed inset-0 z-[70] bg-slate-950/65 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div class="w-full max-w-2xl tg-glass rounded-md overflow-hidden shadow-2xl border border-[var(--tg-border)] flex flex-col max-h-[82vh]">
        <div class="px-4 h-11 border-b border-[var(--tg-border)] flex items-center justify-between gap-2 bg-[var(--tg-subtle)]/50">
          <div class="flex items-center gap-2 text-xs font-semibold text-[var(--tg-text)] min-w-0">
            <Code2 class="w-4 h-4 text-emerald-400 shrink-0" />
            <span class="truncate">
              {{ locale === 'zh' ? '工作流 JSON 源码（已自动脱敏）' : 'Workflow JSON (Redacted)' }}
            </span>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              @click="copyJson"
              class="h-7 px-2.5 rounded-md text-[11px] font-medium tg-accent-btn inline-flex items-center gap-1"
            >
              <Copy class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '复制' : 'Copy' }}</span>
            </button>
            <button
              type="button"
              @click="downloadJson"
              class="h-7 px-2.5 rounded-md text-[11px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-emerald-500/60/50 inline-flex items-center gap-1 transition-colors"
            >
              <Download class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '下载' : 'Download' }}</span>
            </button>
            <button
              type="button"
              @click="emit('close')"
              class="h-7 w-7 rounded-md text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] inline-flex items-center justify-center transition-colors"
              :aria-label="locale === 'zh' ? '关闭' : 'Close'"
            >
              <X class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
        <pre class="p-4 text-[11px] font-mono bg-[var(--tg-code-bg)] text-[var(--tg-text)] overflow-auto flex-1 leading-relaxed select-text">{{ prettyJson }}</pre>
      </div>
    </div>
  </Teleport>
</template>
