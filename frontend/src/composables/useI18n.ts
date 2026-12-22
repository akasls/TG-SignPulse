import { ref } from 'vue'
import zhMessages from './locales/zh'

export type Locale = 'zh' | 'en'

const STORAGE_KEY = 'tg-signer-locale'

const readInitialLocale = (): Locale => {
  if (typeof localStorage !== 'undefined' && typeof localStorage.getItem === 'function') {
    try {
      const saved = localStorage.getItem(STORAGE_KEY)
      if (saved === 'en' || saved === 'zh') return saved
    } catch {}
  }
  return 'zh'
}

const syncDocumentLang = (lang: Locale) => {
  if (typeof document !== 'undefined' && document.documentElement) {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en'
  }
}

const locale = ref<Locale>(readInitialLocale())
const dictVersion = ref(0)
const loadedMessages: Partial<Record<Locale, Record<string, string>>> = {
  zh: zhMessages,
}
const pendingLoads: Partial<Record<Locale, Promise<void>>> = {}

syncDocumentLang(locale.value)

export async function loadLocale(lang: Locale): Promise<void> {
  if (loadedMessages[lang]) return
  if (pendingLoads[lang]) {
    await pendingLoads[lang]
    return
  }
  const task = (async () => {
    try {
      if (lang === 'en') {
        const mod = await import('./locales/en')
        loadedMessages.en = mod.default
        dictVersion.value += 1
      }
    } finally {
      delete pendingLoads[lang]
    }
  })()
  pendingLoads[lang] = task
  await task
}

// Preload English immediately if user persisted 'en' as their preferred locale
if (locale.value === 'en') {
  void loadLocale('en')
}

export function useI18n() {
  const setLocale = (next: Locale) => {
    const normalized: Locale = next === 'en' ? 'en' : 'zh'
    if (normalized !== 'zh' && !loadedMessages[normalized]) {
      void loadLocale(normalized)
    }
    locale.value = normalized
    if (typeof localStorage !== 'undefined' && typeof localStorage.setItem === 'function') {
      try {
        localStorage.setItem(STORAGE_KEY, normalized)
      } catch {}
    }
    syncDocumentLang(normalized)
  }

  const toggleLocale = () => {
    setLocale(locale.value === 'zh' ? 'en' : 'zh')
  }

  const toggleLanguage = toggleLocale

  function t(key: string): string {
    // Access dictVersion so Vue tracks async dictionary arrival reactively
    void dictVersion.value
    return loadedMessages[locale.value]?.[key] || loadedMessages.zh?.[key] || key
  }

  return { locale, setLocale, toggleLocale, toggleLanguage, loadLocale, t }
}
