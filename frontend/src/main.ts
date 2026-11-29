import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './style.css'
import App from './App.vue'
import router from './router'

// Ensure newly deployed PWA service worker takes effect immediately without stale cache
if (typeof window !== 'undefined' && 'serviceWorker' in navigator) {
  let reloading = false
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (reloading) return
    reloading = true
    window.location.reload()
  })
}

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.mount('#app')
