import { ref, computed } from 'vue'

export type ThemeMode = 'dark' | 'light'

const STORAGE_KEY = 'tg_theme'

const readInitialTheme = (): ThemeMode => {
  if (typeof window === 'undefined') return 'dark'
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY)
    if (saved === 'light' || saved === 'dark') return saved
  } catch {}
  return 'dark'
}

const theme = ref<ThemeMode>(readInitialTheme())

export const applyTheme = (mode: ThemeMode) => {
  theme.value = mode
  if (typeof document !== 'undefined') {
    const root = document.documentElement
    root.classList.toggle('dark', mode === 'dark')
    root.classList.toggle('light', mode === 'light')
  }
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(STORAGE_KEY, mode)
    } catch {}
  }
}

export const initTheme = () => {
  applyTheme(readInitialTheme())
}

export const useTheme = () => {
  const isDark = computed(() => theme.value === 'dark')

  const setTheme = (mode: ThemeMode) => {
    applyTheme(mode)
  }

  const toggleTheme = () => {
    applyTheme(theme.value === 'dark' ? 'light' : 'dark')
  }

  return {
    theme,
    isDark,
    setTheme,
    toggleTheme,
  }
}
