<script setup lang="ts">
import { Zap } from 'lucide-vue-next'
import type { StarterScenario } from './workflowNodeCatalog'
import { useI18n } from '../../composables/useI18n'

const { locale } = useI18n()

defineProps<{
  scenarios: StarterScenario[]
  left: number
  top: number
}>()

const emit = defineEmits<{
  (e: 'apply', scenario: StarterScenario): void
}>()
</script>

<template>
  <div
    @pointerdown.stop
    class="absolute z-20 w-[348px] rounded-lg bg-[#141722]/90 backdrop-blur-md border border-white/10 p-3 shadow-xl space-y-2"
    :style="{
      left: `${left}px`,
      top: `${top}px`,
    }"
  >
    <div class="flex items-center justify-between gap-2 text-[11px] text-[var(--tg-muted)]">
      <span class="inline-flex items-center gap-1.5 font-medium text-[var(--tg-text)]">
        <Zap class="w-3.5 h-3.5 text-amber-400" />
        <span>{{ locale === 'zh' ? '3 秒套用常用模板' : 'Quick-Start Templates' }}</span>
      </span>
      <span class="text-[10px]">{{ locale === 'zh' ? '点 + 也可自建' : 'or click +' }}</span>
    </div>
    <div class="grid grid-cols-2 gap-1.5">
      <button
        v-for="sc in scenarios"
        :key="sc.id"
        type="button"
        @click="emit('apply', sc)"
        class="text-left p-2 rounded-md border border-[var(--tg-border)] bg-white/[0.03] hover:bg-emerald-500/10 hover:border-emerald-500/60/40 transition-colors space-y-0.5"
      >
        <div class="text-[11px] font-medium text-[var(--tg-text)] truncate">
          {{ locale === 'zh' ? sc.titleZh : sc.titleEn }}
        </div>
        <div class="text-[10px] text-[var(--tg-muted)] line-clamp-2 leading-snug">
          {{ locale === 'zh' ? sc.descZh : sc.descEn }}
        </div>
      </button>
    </div>
  </div>
</template>
