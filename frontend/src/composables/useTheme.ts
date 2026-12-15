import { ref } from 'vue'

// Permanently enforce dark mode across the entire application
const isDark = ref(true)
document.documentElement.classList.add('dark')
try {
  localStorage.removeItem('theme')
} catch {}

export const useTheme = () => {
  const toggleTheme = () => {
    isDark.value = true
    document.documentElement.classList.add('dark')
  }
  return { isDark, toggleTheme }
}
