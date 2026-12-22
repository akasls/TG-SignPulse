<script setup lang="ts">
import { Loader2 } from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'

const { locale } = useI18n()
</script>

<template>
  <div class="w-full min-h-[240px] flex flex-col items-center justify-center gap-2.5 text-[var(--tg-muted)] py-12">
    <Loader2 class="w-5 h-5 animate-spin text-emerald-400" />
    <span class="text-xs font-medium tracking-wide">{{ locale === 'zh' ? '正在加载模块...' : 'Loading module...' }}</span>
  </div>
</template>
