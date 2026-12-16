import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { isJwtTokenValid } from '../lib/jwt'

const TOKEN_KEY = 'tg-signer-token'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(localStorage.getItem(TOKEN_KEY))

  const isAuthenticated = computed(() => isJwtTokenValid(token.value))

  function setToken(newToken: string) {
    token.value = newToken
    localStorage.setItem(TOKEN_KEY, newToken)
  }

  function clearToken() {
    token.value = null
    localStorage.removeItem(TOKEN_KEY)
  }

  function logout() {
    clearToken()
    window.location.href = '/'
  }

  // Check token expiry (client-side only, server validates on each request)
  function isTokenExpired(): boolean {
    return !isJwtTokenValid(token.value)
  }

  return { token, isAuthenticated, setToken, clearToken, logout, isTokenExpired }
})
