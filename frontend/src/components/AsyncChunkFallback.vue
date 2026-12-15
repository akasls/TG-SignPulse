<script setup lang="ts">
import { Loader2 } from 'lucide-vue-next'
</script>

<template>
  <div class="w-full min-h-[240px] flex flex-col items-center justify-center gap-2.5 text-[var(--tg-muted)] py-12">
    <Loader2 class="w-5 h-5 animate-spin text-violet-600 dark:text-violet-400" />
    <span class="text-xs font-medium tracking-wide">正在加载模块...</span>
  </div>
</template>
