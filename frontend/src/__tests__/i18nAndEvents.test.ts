import { describe, expect, it, afterEach } from 'vitest'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import App from '../App.vue'
import zh from '../composables/locales/zh'
import en from '../composables/locales/en'
import { useI18n, loadLocale } from '../composables/useI18n'
import { createSseParser } from '../lib/events'

describe('i18n split dictionaries & async loader', () => {
  afterEach(() => {
    const { setLocale } = useI18n()
    setLocale('zh')
  })

  it('maintains exact zh/en key parity and zero CJK characters in en values', () => {
    const zhKeys = Object.keys(zh).sort()
    const enKeys = Object.keys(en).sort()
    const missingInEn = zhKeys.filter((k) => !(k in en))
    const extraInEn = enKeys.filter((k) => !(k in zh))
    expect(missingInEn).toEqual([])
    expect(extraInEn).toEqual([])

    const cjkInEn = enKeys.filter((k) => /[\u4e00-\u9fff]/.test(en[k]))
    expect(cjkInEn).toEqual([])
  })

  it('loads English dictionary lazily and translates reactively', async () => {
    const { locale, setLocale, t } = useI18n()
    expect(t('nav.workflows')).toBe('工作流')

    setLocale('en')
    await loadLocale('en')
    expect(locale.value).toBe('en')
    expect(t('nav.workflows')).toBe('Workflows')
    expect(t('nonexistent.key')).toBe('nonexistent.key')
  })
})

describe('SSE chunk parser', () => {
  it('handles fragmented chunks, CRLF, keep-alive comments, and multi-event frames', () => {
    const received: unknown[] = []
    const parser = createSseParser((payload) => received.push(payload))

    parser.push(': connected\r\n\r\n')
    parser.push('data: {"type":"workflow_status","workflow_id":"wf_1"')
    parser.push(',"state":"queued","queue_position":2}\r\n\r\n')
    parser.push(': keep-alive\n\n')
    parser.push('data: not-json\n\n')
    parser.push('data: {"type":"workflow_status","workflow_id":"wf_1","state":"finished"}\n\n')

    expect(received).toEqual([
      { type: 'workflow_status', workflow_id: 'wf_1', state: 'queued', queue_position: 2 },
      { type: 'workflow_status', workflow_id: 'wf_1', state: 'finished' },
    ])
  })
})

describe('App global error boundary', () => {
  it('SSR renders cleanly without triggering fatal error banner', async () => {
    const app = createSSRApp({ render: () => h(App) })
    app.use(createPinia())
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div class="ok-view">OK</div>' } }],
    })
    await router.push('/')
    await router.isReady()
    app.use(router)

    const html = await renderToString(app)
    expect(html).toContain('ok-view')
    expect(html).not.toContain('role="alert"')
  })
})
