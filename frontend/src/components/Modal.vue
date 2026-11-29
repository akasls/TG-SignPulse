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
        <div class="absolute inset-0 bg-gray-900/40 dark:bg-black/60 backdrop-blur-sm" @click="$emit('close')"></div>
        
        <!-- Modal Panel -->
        <div :class="['relative w-full max-h-[90vh] bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 shadow-xl overflow-hidden flex flex-col', maxWidthClass || 'max-w-md']">
          <!-- Header -->
          <div class="flex items-center justify-between gap-2 px-4 sm:px-5 h-13 sm:h-14 border-b border-gray-200 dark:border-gray-800/60 bg-gray-50 dark:bg-gray-900 shrink-0">
            <div class="flex items-center gap-2 sm:gap-3 min-w-0">
              <h3 class="text-sm font-medium text-gray-900 dark:text-gray-100 truncate">{{ title }}</h3>
              <slot name="header-extra"></slot>
            </div>
            <button @click="$emit('close')" class="text-gray-400 hover:text-gray-900 dark:hover:text-gray-100 transition-colors shrink-0 p-1">
              <X class="w-4 h-4" />
            </button>
          </div>
          
          <!-- Content -->
          <div class="p-4 sm:p-5 overflow-y-auto max-h-[75vh] custom-scrollbar">
            <slot></slot>
          </div>
          
          <!-- Footer -->
          <div v-if="$slots.footer" class="px-5 py-4 border-t border-gray-200 dark:border-gray-800/60 bg-gray-50 dark:bg-gray-900 flex justify-end gap-3">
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
  transition: all 0.2s ease;
}
.modal-enter-from,
.modal-leave-to {
  opacity: 0;
  transform: scale(0.98);
}
</style>
