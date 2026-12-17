import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import {
  AUTH_TOKEN_STORAGE_KEY,
  clearAuthToken,
  getAuthToken,
  isJwtTokenValid,
  setAuthToken,
} from '../lib/jwt'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(getAuthToken() || null)

  const isAuthenticated = computed(() => isJwtTokenValid(token.value))

  function setToken(newToken: string) {
    token.value = newToken
    setAuthToken(newToken)
  }

  function clearToken() {
    token.value = null
    clearAuthToken()
  }

  function logout() {
    clearToken()
    window.location.href = '/login'
  }

  function syncFromStorage() {
    token.value = getAuthToken() || null
  }

  // Cross-tab login/logout synchronization via browser storage events
  if (typeof window !== 'undefined') {
    window.addEventListener('storage', (e) => {
      if (e.key === AUTH_TOKEN_STORAGE_KEY) {
        syncFromStorage()
        if (!token.value && window.location.pathname !== '/login') {
          window.location.href = '/login'
        }
      }
    })
  }

  // Check token expiry (client-side only, server validates on each request)
  function isTokenExpired(): boolean {
    return !isJwtTokenValid(token.value)
  }

  return { token, isAuthenticated, setToken, clearToken, logout, syncFromStorage, isTokenExpired }
})
