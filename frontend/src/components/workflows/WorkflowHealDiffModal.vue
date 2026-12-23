<script setup lang="ts">
import type { WorkflowHealProposal } from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import Modal from '../Modal.vue'

defineProps<{
  isOpen: boolean
  loading: boolean
  applying: boolean
  proposal: WorkflowHealProposal | null
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'apply'): void
}>()

const { locale, t } = useI18n()
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="t('workflows.heal.title')"
  >
    <div v-if="loading" class="py-10 text-center text-xs text-[var(--tg-muted)]">
      {{ locale === 'zh' ? '正在分析失败快照并生成最小修复方案...' : 'Analyzing failure snapshot...' }}
    </div>
    <div v-else-if="proposal" class="space-y-3 text-xs">
      <div class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] space-y-1">
        <div class="flex items-center justify-between gap-2">
          <span class="font-semibold text-[var(--tg-text)]">{{ proposal.workflow_name }}</span>
          <span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-emerald-500/15 text-emerald-300">
            {{ proposal.mode === 'ai' ? 'AI' : (locale === 'zh' ? '本地规则' : 'Heuristic') }}
          </span>
        </div>
        <p class="text-[var(--tg-muted)] leading-relaxed">{{ proposal.summary }}</p>
      </div>

      <div v-if="proposal.snapshot?.messages?.length" class="space-y-1.5 max-h-36 overflow-y-auto">
        <div class="text-[11px] font-medium text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '捕获的 Bot 最新回复与按钮快照' : 'Captured Bot Snapshot' }}
        </div>
        <div
          v-for="(m, idx) in proposal.snapshot.messages"
          :key="idx"
          class="p-2 rounded bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] space-y-1"
        >
          <div v-if="m.text" class="text-[11px] font-mono whitespace-pre-wrap break-all text-[var(--tg-text)]">{{ m.text }}</div>
          <div v-if="m.buttons?.length" class="flex flex-wrap gap-1 pt-0.5">
            <span
              v-for="(b, bIdx) in m.buttons"
              :key="bIdx"
              class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)]"
            >
              {{ b.text }}<template v-if="b.has_webapp"> (MiniApp)</template>
            </span>
          </div>
        </div>
      </div>

      <div v-if="proposal.changes?.length" class="space-y-1.5">
        <div class="text-[11px] font-medium text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '建议变更对比' : 'Proposed Changes' }}
        </div>
        <div
          v-for="(ch, cIdx) in proposal.changes"
          :key="cIdx"
          class="p-2 rounded bg-[var(--tg-subtle)] border border-amber-500/30 font-mono text-[11px] space-y-0.5"
        >
          <div class="text-[var(--tg-text)] font-semibold">{{ ch.step_type }} · {{ ch.field }}</div>
          <div class="text-rose-400 break-all">- {{ ch.before || '(empty)' }}</div>
          <div class="text-emerald-400 break-all">+ {{ ch.after }}</div>
        </div>
      </div>
      <div v-else class="py-3 text-center text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '暂无可直接自动应用的字段差异，请结合快照在画布中微调。' : 'No automatic field diff suggested. Please inspect the snapshot in the editor.' }}
      </div>

      <div class="flex justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
        <button
          type="button"
          @click="emit('close')"
          class="tg-btn-secondary h-8 px-3 rounded-md text-xs"
        >
          {{ locale === 'zh' ? '关闭' : 'Close' }}
        </button>
        <button
          v-if="proposal.changes?.length"
          type="button"
          :disabled="applying"
          @click="emit('apply')"
          class="tg-accent-btn h-8 px-3.5 rounded-md text-xs disabled:opacity-50"
        >
          {{ applying ? (locale === 'zh' ? '应用中...' : 'Applying...') : (locale === 'zh' ? '一键应用修复' : 'Apply Fix') }}
        </button>
      </div>
    </div>
  </Modal>
</template>
