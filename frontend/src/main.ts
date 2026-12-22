import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './style.css'
import App from './App.vue'
import router from './router'
import { initTheme } from './composables/useTheme'

initTheme()

const isChunkLoadError = (err: unknown): boolean => {
  const msg = String((err as any)?.message || err || '')
  return (
    msg.includes('ChunkLoadError') ||
    msg.includes('Failed to fetch dynamically imported module') ||
    msg.includes('Importing a module script failed') ||
    msg.includes('Loading chunk')
  )
}

const dispatchFatalError = (err: unknown) => {
  if (typeof window === 'undefined') return
  const message = String((err as any)?.message || err || 'Unknown error').slice(0, 300)
  window.dispatchEvent(
    new CustomEvent('tg-app-fatal-error', {
      detail: { message, isChunkError: isChunkLoadError(err) },
    }),
  )
}

// Actively retire legacy PWA Service Workers and purge stale precache entries
// so self-hosted upgrades always render the live frontend bundle immediately.
if (typeof window !== 'undefined' && 'serviceWorker' in navigator) {
  let reloading = false
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (reloading) return
    reloading = true
    window.location.reload()
  })
  navigator.serviceWorker.getRegistrations().then((regs) => {
    regs.forEach((reg) => {
      reg.unregister().catch(() => {})
    })
  }).catch(() => {})
  if ('caches' in window) {
    caches.keys().then((keys) => {
      keys
        .filter((k) => k.includes('workbox') || k.includes('precache'))
        .forEach((k) => {
          caches.delete(k).catch(() => {})
        })
    }).catch(() => {})
  }
}

if (typeof window !== 'undefined') {
  window.addEventListener('unhandledrejection', (event) => {
    if (isChunkLoadError(event.reason)) {
      event.preventDefault()
      dispatchFatalError(event.reason)
    }
  })
}

const app = createApp(App)
app.config.errorHandler = (err, _instance, info) => {
  console.error('[AppError]', info, err)
  if (isChunkLoadError(err)) {
    dispatchFatalError(err)
  }
}
app.use(createPinia())
app.use(router)
app.mount('#app')
