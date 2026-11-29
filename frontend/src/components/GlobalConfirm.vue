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
          class="absolute inset-0 bg-black/40 dark:bg-black/65"
          @click="respond(false)"
        ></div>

        <div class="relative w-full max-w-sm bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800 shadow-xl p-5 space-y-4">
          <div class="space-y-1.5">
            <h3 class="text-sm font-medium text-gray-900 dark:text-gray-100">
              {{ confirmState.title || (locale === 'zh' ? '请确认操作' : 'Confirm Action') }}
            </h3>
            <p class="text-xs text-gray-500 dark:text-gray-400 leading-relaxed break-words">
              {{ confirmState.message }}
            </p>
          </div>

          <div class="flex items-center justify-end gap-2 pt-2 border-t border-gray-100 dark:border-gray-800">
            <button
              type="button"
              @click="respond(false)"
              class="px-3.5 py-1.5 text-xs text-gray-600 dark:text-gray-300 bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-700 hover:border-gray-400 transition-colors cursor-pointer"
            >
              {{ confirmState.cancelText || (locale === 'zh' ? '取消' : 'Cancel') }}
            </button>
            <button
              type="button"
              @click="respond(true)"
              class="px-3.5 py-1.5 text-xs font-medium transition-colors cursor-pointer"
              :class="
                confirmState.danger
                  ? 'bg-rose-600 hover:bg-rose-700 text-white'
                  : 'bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 hover:bg-gray-800 dark:hover:bg-white'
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
