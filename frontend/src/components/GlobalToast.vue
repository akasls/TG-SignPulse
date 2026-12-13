<script setup lang="ts">
import { useToast } from '../composables/useToast'

const { toasts } = useToast()
</script>

<template>
  <Teleport to="body">
    <div class="fixed top-4 left-1/2 -translate-x-1/2 z-[9999] flex flex-col items-center gap-2 pointer-events-none w-full max-w-md px-3">
      <TransitionGroup
        enter-active-class="transition duration-200 ease-out"
        enter-from-class="opacity-0 translate-y-2 scale-95"
        enter-to-class="opacity-100 translate-y-0 scale-100"
        leave-active-class="transition duration-150 ease-in"
        leave-from-class="opacity-100 translate-y-0 scale-100"
        leave-to-class="opacity-0 translate-y-2 scale-95"
      >
        <div
          v-for="toast in toasts"
          :key="toast.id"
          class="pointer-events-auto px-4 py-2.5 rounded-xl text-xs font-medium shadow-lg border backdrop-blur-md"
          :class="{
            'bg-[var(--tg-surface)]/95 border-[var(--tg-border)] text-[var(--tg-text)]': toast.type === 'info',
            'bg-emerald-50/95 dark:bg-[#132a24]/95 border-emerald-200 dark:border-emerald-800/60 text-emerald-700 dark:text-emerald-300': toast.type === 'success',
            'bg-rose-50/95 dark:bg-[#2d1720]/95 border-rose-200 dark:border-rose-800/60 text-rose-700 dark:text-rose-300': toast.type === 'error',
          }"
        >
          {{ toast.message }}
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>
