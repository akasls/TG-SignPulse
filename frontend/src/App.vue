<script setup lang="ts">
import { ref, onErrorCaptured, onMounted, onUnmounted } from 'vue'
import GlobalToast from './components/GlobalToast.vue'
import GlobalConfirm from './components/GlobalConfirm.vue'
import { useI18n } from './composables/useI18n'

const { locale } = useI18n()
const fatalError = ref<{ message: string; isChunkError: boolean } | null>(null)

const detectChunkError = (err: unknown): boolean => {
  const msg = String((err as any)?.message || err || '')
  return (
    msg.includes('ChunkLoadError') ||
    msg.includes('Failed to fetch dynamically imported module') ||
    msg.includes('Importing a module script failed') ||
    msg.includes('Loading chunk')
  )
}

onErrorCaptured((err) => {
  const message = String((err as any)?.message || err || 'Unexpected error').slice(0, 300)
  const isChunkError = detectChunkError(err)
  if (isChunkError) {
    fatalError.value = { message, isChunkError: true }
    return false
  }
  console.error('[ErrorBoundary]', err)
  fatalError.value = { message, isChunkError: false }
  return false
})

const onGlobalFatalError = (event: Event) => {
  const detail = (event as CustomEvent)?.detail || {}
  fatalError.value = {
    message: String(detail.message || 'Unexpected error').slice(0, 300),
    isChunkError: Boolean(detail.isChunkError),
  }
}

const reloadPage = () => {
  if (typeof window !== 'undefined') {
    window.location.reload()
  }
}

const dismissError = () => {
  fatalError.value = null
}

onMounted(() => {
  window.addEventListener('tg-app-fatal-error', onGlobalFatalError)
})

onUnmounted(() => {
  window.removeEventListener('tg-app-fatal-error', onGlobalFatalError)
})
</script>

<template>
  <div
    v-if="fatalError"
    role="alert"
    class="fixed inset-x-0 top-0 z-[120] p-4 flex justify-center pointer-events-none"
  >
    <div
      class="pointer-events-auto w-full max-w-lg rounded-lg border border-rose-500/35 bg-[var(--tg-surface)]/95 backdrop-blur-md shadow-xl p-4 flex flex-col gap-2.5 text-sm"
    >
      <div class="font-semibold text-rose-400">
        {{
          fatalError.isChunkError
            ? locale === 'zh'
              ? '检测到前端资源已更新'
              : 'App resources updated'
            : locale === 'zh'
              ? '页面渲染遇到异常'
              : 'Something went wrong'
        }}
      </div>
      <p class="text-xs text-[var(--tg-muted)] break-words">
        {{
          fatalError.isChunkError
            ? locale === 'zh'
              ? '服务可能刚刚升级，请刷新页面加载最新版本。'
              : 'A new version may have been deployed. Please reload the page.'
            : fatalError.message
        }}
      </p>
      <div class="flex items-center justify-end gap-2 pt-1">
        <button
          type="button"
          @click="dismissError"
          class="tg-btn-secondary h-8 px-3 rounded-md text-xs cursor-pointer"
        >
          {{ locale === 'zh' ? '忽略' : 'Dismiss' }}
        </button>
        <button
          type="button"
          @click="reloadPage"
          class="tg-accent-btn h-8 px-3 rounded-md text-xs cursor-pointer"
        >
          {{ locale === 'zh' ? '刷新页面' : 'Reload' }}
        </button>
      </div>
    </div>
  </div>
  <router-view />
  <GlobalToast />
  <GlobalConfirm />
</template>
