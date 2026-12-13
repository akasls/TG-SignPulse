<script setup lang="ts">
import { X } from 'lucide-vue-next'

defineProps<{
  title: string
  isOpen: boolean
  maxWidthClass?: string
}>()

defineEmits<{
  (e: 'close'): void
}>()
</script>

<template>
  <Teleport to="body">
    <Transition name="modal">
      <div v-if="isOpen" class="fixed inset-0 z-[100] flex items-center justify-center p-3 sm:p-4">
        <!-- Backdrop -->
        <div class="absolute inset-0 bg-slate-900/35 dark:bg-black/65 backdrop-blur-[2px]" @click="$emit('close')"></div>

        <!-- Modal Panel -->
        <div
          :class="[
            'relative w-full max-h-[90vh] rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-2xl overflow-hidden flex flex-col',
            maxWidthClass || 'max-w-md',
          ]"
        >
          <!-- Header -->
          <div class="flex items-center justify-between gap-2 px-4 sm:px-5 h-13 sm:h-14 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 shrink-0">
            <div class="flex items-center gap-2 sm:gap-3 min-w-0">
              <h3 class="text-sm font-semibold text-[var(--tg-text)] truncate">{{ title }}</h3>
              <slot name="header-extra"></slot>
            </div>
            <button
              type="button"
              @click="$emit('close')"
              aria-label="关闭"
              title="关闭"
              class="w-7 h-7 rounded-full flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-black/5 dark:hover:bg-white/10 transition-colors shrink-0"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <!-- Content -->
          <div class="p-4 sm:p-5 overflow-y-auto max-h-[75vh] custom-scrollbar">
            <slot></slot>
          </div>

          <!-- Footer -->
          <div v-if="$slots.footer" class="px-5 py-3.5 border-t border-[var(--tg-border)] bg-[var(--tg-subtle)]/60 flex justify-end gap-2.5">
            <slot name="footer"></slot>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.modal-enter-active,
.modal-leave-active {
  transition: all 0.18s cubic-bezier(0.2, 0.8, 0.2, 1);
}
.modal-enter-from,
.modal-leave-to {
  opacity: 0;
  transform: scale(0.97) translateY(4px);
}
</style>
