import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { VitePWA } from 'vite-plugin-pwa'

export default defineConfig({
  plugins: [
    vue(),
    VitePWA({
      selfDestroying: true,
      injectRegister: null,
      includeAssets: ['favicon.svg', 'favicon.ico'],
      manifest: {
        name: 'TG-SignPulse',
        short_name: 'SignPulse',
        description: 'Telegram Automation Panel',
        theme_color: '#090b10',
        background_color: '#0b0d12',
        display: 'standalone',
        start_url: '/',
        icons: [
          {
            src: '/pwa-192x192.png',
            sizes: '192x192',
            type: 'image/png'
          },
          {
            src: '/pwa-512x512.png',
            sizes: '512x512',
            type: 'image/png'
          }
        ]
      }
    })
  ],
  build: {
    target: 'es2022',
    cssCodeSplit: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          const normalized = id.replace(/\\/g, '/')
          if (
            normalized.includes('node_modules/vue/') ||
            normalized.includes('node_modules/vue-router/') ||
            normalized.includes('node_modules/pinia/') ||
            normalized.includes('node_modules/@vue/')
          ) {
            return 'vue-vendor'
          }
          if (normalized.includes('node_modules/lucide-vue-next/')) {
            return 'lucide-icons'
          }
        },
      },
    },
  },
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8080',
        changeOrigin: true,
        ws: true,
      },
      '/mcp': {
        target: 'http://127.0.0.1:8080',
        changeOrigin: true,
      },
    }
  }
})
