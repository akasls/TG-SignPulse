<script setup lang="ts">
import { watch, onUnmounted } from 'vue'
import { X } from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'

const { t } = useI18n()

const props = defineProps<{
  title: string
  isOpen: boolean
  maxWidthClass?: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const handleEscape = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && props.isOpen) {
    e.preventDefault()
    e.stopPropagation()
    emit('close')
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (typeof window === 'undefined') return
    if (open) {
      window.addEventListener('keydown', handleEscape)
    } else {
      window.removeEventListener('keydown', handleEscape)
    }
  },
  { immediate: true },
)

onUnmounted(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleEscape)
  }
})
</script>

<template>
  <Teleport to="body">
    <Transition name="modal">
      <div v-if="isOpen" data-tg-modal="open" class="fixed inset-0 z-[100] flex items-end sm:items-center justify-center p-0 sm:p-4">
        <!-- Backdrop -->
        <div class="absolute inset-0 bg-black/55" @click="$emit('close')"></div>

        <!-- Modal Panel -->
        <div
          role="dialog"
          aria-modal="true"
          :aria-label="title"
          :class="[
            'relative w-full max-h-[90dvh] rounded-t sm:rounded tg-glass overflow-hidden flex flex-col',
            maxWidthClass || 'max-w-md',
          ]"
        >
          <!-- Mobile Drag Handle -->
          <div class="flex justify-center pt-2 pb-0.5 sm:hidden shrink-0">
            <div class="w-9 h-1 rounded-full bg-[var(--tg-border-strong)]"></div>
          </div>

          <!-- Header -->
          <div class="flex items-center justify-between gap-2 px-3.5 sm:px-5 h-11 sm:h-12 border-b border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 shrink-0">
            <div class="flex items-center gap-2 sm:gap-3 min-w-0">
              <h3 class="text-[13px] sm:text-sm font-semibold text-[var(--tg-text)] truncate">{{ title }}</h3>
              <slot name="header-extra"></slot>
            </div>
            <button
              type="button"
              @click="$emit('close')"
              :aria-label="t('common.close')"
              :title="t('common.close')"
              class="w-7 h-7 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors shrink-0"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <!-- Content -->
          <div class="p-3.5 sm:p-5 overflow-y-auto flex-1 min-h-0 custom-scrollbar">
            <slot></slot>
          </div>

          <!-- Footer -->
          <div v-if="$slots.footer" class="px-3.5 sm:px-5 py-3 border-t border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 flex flex-wrap justify-end items-center gap-2 shrink-0">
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
