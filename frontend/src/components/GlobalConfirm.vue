<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'
import { useConfirm } from '../composables/useConfirm'
import { useI18n } from '../composables/useI18n'

const { confirmState, respond } = useConfirm()
const { locale } = useI18n()

const onKeydown = (e: KeyboardEvent) => {
  if (!confirmState.value.isOpen) return
  if (e.key === 'Escape') respond(false)
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <Teleport to="body">
    <Transition name="confirm-fade">
      <div
        v-if="confirmState.isOpen"
        class="fixed inset-0 z-[150] flex items-center justify-center p-4"
      >
        <div
          class="absolute inset-0 bg-slate-900/40 dark:bg-black/65 backdrop-blur-[2px]"
          @click="respond(false)"
        ></div>

        <div class="relative w-full max-w-sm rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-2xl p-5 space-y-4">
          <div class="space-y-1.5">
            <h3 class="text-sm font-semibold text-[var(--tg-text)]">
              {{ confirmState.title || (locale === 'zh' ? '请确认操作' : 'Confirm Action') }}
            </h3>
            <p class="text-xs text-[var(--tg-muted)] leading-relaxed break-words">
              {{ confirmState.message }}
            </p>
          </div>

          <div class="flex items-center justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
            <button
              type="button"
              @click="respond(false)"
              class="px-3.5 py-1.5 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] transition-colors cursor-pointer"
            >
              {{ confirmState.cancelText || (locale === 'zh' ? '取消' : 'Cancel') }}
            </button>
            <button
              type="button"
              @click="respond(true)"
              class="px-3.5 py-1.5 rounded-xl text-xs font-medium transition-colors cursor-pointer"
              :class="
                confirmState.danger
                  ? 'bg-rose-600 hover:bg-rose-700 text-white'
                  : 'tg-accent-btn'
              "
            >
              {{ confirmState.confirmText || (locale === 'zh' ? '确认' : 'Confirm') }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.confirm-fade-enter-active,
.confirm-fade-leave-active {
  transition: opacity 0.15s ease;
}
.confirm-fade-enter-from,
.confirm-fade-leave-to {
  opacity: 0;
}
</style>
