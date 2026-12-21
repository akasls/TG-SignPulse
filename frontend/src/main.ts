import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './style.css'
import App from './App.vue'
import router from './router'
import { initTheme } from './composables/useTheme'

initTheme()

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

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.mount('#app')
