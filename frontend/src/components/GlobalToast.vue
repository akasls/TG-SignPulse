<script setup lang="ts">
import { CheckCircle2, AlertCircle, Info, X } from 'lucide-vue-next'
import { useToast } from '../composables/useToast'

const { toasts, dismiss } = useToast()
</script>

<template>
  <Teleport to="body">
    <div class="fixed top-4 left-1/2 -translate-x-1/2 z-[9999] flex flex-col items-center gap-2 pointer-events-none w-full max-w-md px-3">
      <TransitionGroup
        enter-active-class="transition duration-200 ease-out"
        enter-from-class="opacity-0 -translate-y-1.5 scale-95"
        enter-to-class="opacity-100 translate-y-0 scale-100"
        leave-active-class="transition duration-150 ease-in"
        leave-from-class="opacity-100 translate-y-0 scale-100"
        leave-to-class="opacity-0 -translate-y-1.5 scale-95"
      >
        <div
          v-for="toast in toasts"
          :key="toast.id"
          @click="dismiss(toast.id)"
          class="pointer-events-auto cursor-pointer flex items-center gap-2 pl-3 pr-2.5 py-2 rounded-md text-xs font-medium tg-glass"
          :class="{
            'text-[var(--tg-text)]': toast.type === 'info',
            '!border-emerald-500/40 text-emerald-400': toast.type === 'success',
            '!border-rose-500/40 text-rose-400': toast.type === 'error',
          }"
        >
          <CheckCircle2 v-if="toast.type === 'success'" class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
          <AlertCircle v-else-if="toast.type === 'error'" class="w-3.5 h-3.5 text-rose-400 shrink-0" />
          <Info v-else class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
          <span class="leading-snug">{{ toast.message }}</span>
          <X class="w-3 h-3 opacity-50 hover:opacity-100 shrink-0 ml-1" />
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>
