<script setup lang="ts">
import { computed, ref } from 'vue'
import { AlertTriangle, ChevronDown, ChevronUp } from 'lucide-vue-next'
import { useI18n } from '../../composables/useI18n'

export interface WorkflowVarChip {
  token: string
  tokenZh?: string
  labelZh: string
  labelEn: string
  descZh?: string
  descEn?: string
  group: 'common' | 'step' | 'advanced' | 'stored'
  quick?: boolean
}

const props = defineProps<{
  chips: WorkflowVarChip[]
  templateText?: string
}>()

const emit = defineEmits<{
  (e: 'select', token: string): void
}>()

const { locale } = useI18n()
const expanded = ref(false)

const VAR_TOKEN_RE = /\{([a-zA-Z_\u4e00-\u9fff][a-zA-Z0-9_.\u4e00-\u9fff]{0,63})(?:\|(url|json))?\}/g

const SAMPLE_VALUES: Record<string, string> = {
  账号: 'acc_1',
  account: 'acc_1',
  任务名: '每日签到',
  工作流: '每日签到',
  workflow: '每日签到',
  目标: '@demo_bot',
  target: '@demo_bot',
  日期: '2026-12-27',
  date: '2026-12-27',
  时间: '08:30:00',
  time: '08:30:00',
  提取值: '18.5',
  extracted: '18.5',
  最新回复: '签到成功！获得 18.5 积分',
  last_reply: '签到成功！获得 18.5 积分',
  关键词: '福利',
  keyword: '福利',
  正则提取: 'CODE-2026',
  口令: 'CODE-2026',
  group1: 'CODE-2026',
  消息内容: '今日口令 CODE-2026',
  原文: '今日口令 CODE-2026',
  text: '今日口令 CODE-2026',
  群名: '测试群',
  会话名: '测试群',
  chat_title: '测试群',
  发送者: 'Alice',
  sender: 'Alice',
  链接: 'https://t.me/demo/123',
  原消息链接: 'https://t.me/demo/123',
  url: 'https://t.me/demo/123',
  助力码: 'REF888',
  referral_code: 'REF888',
  助力来源: 'acc_0',
  referral_source: 'acc_0',
  接口状态码: '200',
  http_status: '200',
  接口响应: '{"ok":true}',
  http_body: '{"ok":true}',
  接口Cookie: 'sid=demo',
  http_cookies: 'sid=demo',
  小程序链接: 'https://mini.example.com',
  'webapp.url': 'https://mini.example.com',
  小程序凭证: 'user=1&hash=abc',
  'webapp.init_data': 'user=1&hash=abc',
  小程序正文: '验证通过',
  'webapp.page_text': '验证通过',
  小程序Cookie: 'cf=ok',
  'webapp.cookies': 'cf=ok',
  CF通行证: 'cf_token',
  'webapp.cf_clearance': 'cf_token',
  浏览器标识: 'Mozilla/5.0',
  'webapp.user_agent': 'Mozilla/5.0',
  人机令牌: 'ts_token',
  'webapp.turnstile_token': 'ts_token',
}

const stripBraces = (tok: string) => tok.trim().replace(/^\{|\}$/g, '')

const applyFilter = (val: string, filt?: string) => {
  if (filt === 'url') return encodeURIComponent(val)
  if (filt === 'json') return JSON.stringify(val).slice(1, -1)
  return val
}

const previewInfo = computed(() => {
  const raw = String(props.templateText || '')
  if (!raw || !raw.includes('{')) return null

  VAR_TOKEN_RE.lastIndex = 0
  if (!VAR_TOKEN_RE.test(raw)) return null
  VAR_TOKEN_RE.lastIndex = 0

  const chipKeys = new Set<string>()
  const realGlobalKeys = new Set<string>()
  const realAccountKeys = new Set<string>()
  for (const c of props.chips) {
    const enKey = stripBraces(c.token)
    if (enKey) chipKeys.add(enKey)
    if (c.tokenZh) {
      const zhKey = stripBraces(c.tokenZh)
      if (zhKey) chipKeys.add(zhKey)
    }
    if (enKey.startsWith('global.') && enKey !== 'global.key') {
      realGlobalKeys.add(enKey.slice('global.'.length))
    }
    if (enKey.startsWith('var.') && enKey !== 'var.uid') {
      realAccountKeys.add(enKey.slice('var.'.length))
    }
  }

  const unknownSet = new Set<string>()
  const rendered = raw.replace(VAR_TOKEN_RE, (full, key: string, filt?: string) => {
    if (key in SAMPLE_VALUES) {
      return applyFilter(SAMPLE_VALUES[key], filt)
    }
    if (key.startsWith('账号变量.') || key.startsWith('var.')) {
      const sub = key.startsWith('账号变量.') ? key.slice(5) : key.slice(4)
      if (sub) {
        if (realAccountKeys.size > 0 && !realAccountKeys.has(sub) && !chipKeys.has(`var.${sub}`)) {
          unknownSet.add(full)
          return full
        }
        return applyFilter(`示例值(${sub})`, filt)
      }
    }
    if (key.startsWith('全局变量.') || key.startsWith('global.')) {
      const sub = key.startsWith('全局变量.') ? key.slice(5) : key.slice(7)
      if (sub) {
        if (realGlobalKeys.size > 0 && !realGlobalKeys.has(sub)) {
          unknownSet.add(full)
          return full
        }
        return applyFilter(`***(${sub})`, filt)
      }
    }
    if (chipKeys.has(key)) {
      return applyFilter(`示例值(${key})`, filt)
    }
    unknownSet.add(full)
    return full
  })

  return {
    rendered,
    unknownTokens: Array.from(unknownSet),
  }
})

const resolveToken = (chip: WorkflowVarChip) =>
  locale.value === 'zh' ? (chip.tokenZh || chip.token) : chip.token

const resolveTitle = (chip: WorkflowVarChip) => {
  const tok = resolveToken(chip)
  const desc = locale.value === 'zh' ? chip.descZh : chip.descEn
  if (!desc) return tok
  return locale.value === 'zh' ? `${desc}（插入 ${tok}）` : `${desc} (${tok})`
}

const quickChips = computed(() => {
  const baseQuick = props.chips.filter((c) => c.quick && c.group === 'common')
  const customStep = props.chips.filter((c) => c.quick && c.group === 'step').slice(0, 3)
  const customStored = props.chips.filter((c) => c.quick && c.group === 'stored').slice(0, 2)
  return [...baseQuick, ...customStep, ...customStored]
})

const groupedChips = computed(() => {
  const defs: Array<{ key: WorkflowVarChip['group']; titleZh: string; titleEn: string }> = [
    { key: 'common', titleZh: '基础信息', titleEn: 'Basic' },
    { key: 'step', titleZh: '步骤与提取', titleEn: 'Step Outputs' },
    { key: 'stored', titleZh: '账号与全局变量', titleEn: 'Account & Global Vars' },
    { key: 'advanced', titleZh: '小程序 / 接口高级', titleEn: 'Mini App & HTTP' },
  ]
  return defs
    .map((d) => ({
      ...d,
      items: props.chips.filter((c) => c.group === d.key),
    }))
    .filter((g) => g.items.length > 0)
})

const hasMore = computed(() => props.chips.length > quickChips.value.length)

const pickChip = (chip: WorkflowVarChip) => {
  emit('select', resolveToken(chip))
}
</script>

<template>
  <div class="space-y-1.5">
    <div class="flex flex-wrap items-center gap-1">
      <button
        v-for="chip in quickChips"
        :key="`q_${chip.group}_${chip.token}`"
        type="button"
        @click="pickChip(chip)"
        :title="resolveTitle(chip)"
        class="px-1.5 py-0.5 rounded text-[10px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-[var(--tg-accent)] hover:text-[var(--tg-accent)] transition-colors cursor-pointer"
      >
        +{{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
      </button>
      <button
        v-if="hasMore"
        type="button"
        @click="expanded = !expanded"
        class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)]/80 hover:border-[var(--tg-border-strong)] hover:text-[var(--tg-text)] transition-colors cursor-pointer"
      >
        <span>{{ locale === 'zh' ? (expanded ? '收起变量' : '更多变量') : (expanded ? 'Hide vars' : 'More vars') }}</span>
        <ChevronUp v-if="expanded" class="w-3 h-3" />
        <ChevronDown v-else class="w-3 h-3" />
      </button>
    </div>

    <div
      v-if="previewInfo"
      class="px-2 py-1.5 rounded border space-y-1"
      :class="
        previewInfo.unknownTokens.length > 0
          ? 'border-rose-500/35 bg-rose-500/8'
          : 'border-[var(--tg-border)] bg-[var(--tg-subtle)]/50'
      "
    >
      <div class="flex items-start gap-1.5 text-[10px] leading-snug">
        <span class="text-[var(--tg-muted)] shrink-0">{{ locale === 'zh' ? '预览：' : 'Preview:' }}</span>
        <span class="font-mono text-[var(--tg-text)]/90 break-all line-clamp-2">{{ previewInfo.rendered }}</span>
      </div>
      <div
        v-if="previewInfo.unknownTokens.length > 0"
        class="flex items-center gap-1 text-[10px] text-rose-400 leading-snug"
      >
        <AlertTriangle class="w-3 h-3 shrink-0" />
        <span class="break-all">
          {{
            locale === 'zh'
              ? `未识别变量：${previewInfo.unknownTokens.join('、')}`
              : `Unknown variable(s): ${previewInfo.unknownTokens.join(', ')}`
          }}
        </span>
      </div>
    </div>

    <div
      v-if="expanded"
      class="p-2 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/70 space-y-2 max-h-56 overflow-y-auto"
    >
      <div v-for="grp in groupedChips" :key="grp.key" class="space-y-1">
        <div class="text-[10px] font-medium text-[var(--tg-muted)] px-0.5">
          {{ locale === 'zh' ? grp.titleZh : grp.titleEn }}
        </div>
        <div class="space-y-1">
          <button
            v-for="chip in grp.items"
            :key="`g_${grp.key}_${chip.token}`"
            type="button"
            @click="pickChip(chip)"
            class="w-full text-left px-2 py-1 rounded border border-[var(--tg-border)] bg-[var(--tg-surface)] hover:border-[var(--tg-accent)] transition-colors cursor-pointer group"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="text-[11px] font-medium text-[var(--tg-text)] group-hover:text-[var(--tg-accent)] truncate">
                {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
              </span>
              <code class="text-[10px] font-mono text-[var(--tg-muted)] shrink-0">
                {{ resolveToken(chip) }}
              </code>
            </div>
            <div
              v-if="locale === 'zh' ? chip.descZh : chip.descEn"
              class="text-[10px] text-[var(--tg-muted)] leading-snug mt-0.5"
            >
              {{ locale === 'zh' ? chip.descZh : chip.descEn }}
            </div>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
