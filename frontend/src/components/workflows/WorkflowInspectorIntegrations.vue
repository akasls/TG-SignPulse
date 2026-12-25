<script setup lang="ts">
import { ListChecks, X } from 'lucide-vue-next'
import CustomSelect from '../CustomSelect.vue'
import { useI18n } from '../../composables/useI18n'

const { t, locale } = useI18n()

defineProps<{
  selectedNode: Record<string, any>
  templateVarChips: Array<{ token: string; labelZh: string; labelEn: string }>
}>()

const emit = defineEmits<{
  (e: 'mark-dirty'): void
  (e: 'open-chat-picker', field: string, opts: { multi?: boolean; allowMe?: boolean; title: string }): void
  (e: 'append-var', field: 'text' | 'copy_prefix' | 'title' | 'body' | 'prompt' | 'value_template', token: string): void
}>()

const addWebappAction = (node: any) => {
  if (!Array.isArray(node.actions)) node.actions = []
  if (node.actions.length >= 10) return
  node.actions.push({ type: 'click_text', value: '', json_path: '', save_as: '', optional: true })
  emit('mark-dirty')
}

const removeWebappAction = (node: any, idx: number) => {
  if (!Array.isArray(node.actions)) return
  node.actions.splice(idx, 1)
  emit('mark-dirty')
}
</script>

<template>
  <!-- http_request -->
  <template v-if="selectedNode.type === 'http_request'">
    <div class="grid grid-cols-[92px_1fr] gap-2 items-end">
      <div class="space-y-1">
        <label class="text-xs font-medium text-[var(--tg-muted)] block">{{ locale === 'zh' ? '方法' : 'Method' }}</label>
        <CustomSelect
          v-model="selectedNode.method"
          size="sm"
          triggerClass="font-mono"
          :options="[
            { value: 'POST', label: 'POST' },
            { value: 'GET', label: 'GET' },
            { value: 'PUT', label: 'PUT' },
            { value: 'PATCH', label: 'PATCH' },
            { value: 'DELETE', label: 'DELETE' },
          ]"
        />
      </div>
      <div class="space-y-1">
        <label class="text-xs font-medium text-[var(--tg-muted)] block">URL</label>
        <input
          v-model="selectedNode.url"
          placeholder="https://example.com/api/hook"
          class="w-full h-9 px-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
    </div>

    <div v-if="selectedNode.method !== 'GET'" class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '请求体 (JSON / 文本)' : 'Request Body' }}</label>
      <textarea
        v-model="selectedNode.body"
        rows="3"
        placeholder='{"account": "{account}", "extracted": "{extracted}"}'
        class="w-full p-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      ></textarea>
      <div class="flex flex-wrap gap-1">
        <button
          v-for="chip in templateVarChips"
          :key="`http_${chip.token}`"
          type="button"
          @click="emit('append-var', 'body', chip.token)"
          class="px-1.5 py-0.5 rounded text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-emerald-500/60"
        >
          {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
        </button>
      </div>
    </div>

    <div class="grid grid-cols-2 gap-2 items-end">
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)] block truncate">{{ locale === 'zh' ? '响应提取 (JSON/Header/Cookie)' : 'Extract (JSON / Header / Cookie)' }}</label>
        <input
          v-model="selectedNode.extract_path"
          placeholder="data.code / header:X-Token / cookie:sid"
          class="w-full h-8 px-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)] block truncate">{{ locale === 'zh' ? '存入变量名' : 'Save As Var' }}</label>
        <input
          v-model="selectedNode.save_as"
          placeholder="http_value"
          class="w-full h-8 px-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
        />
      </div>
    </div>

    <details class="pt-2 border-t border-[var(--tg-border)]">
      <summary class="text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">{{ t('workflows.canvas.advanced') }}</summary>
      <div class="mt-3 space-y-2.5">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '自定义请求头 (每行 Key: Value 或 JSON)' : 'Headers (Key: Value or JSON)' }}</label>
          <textarea
            v-model="selectedNode.headers"
            rows="2"
            placeholder="Authorization: Bearer xxx&#10;Cookie: {http_cookies}"
            class="w-full p-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
          ></textarea>
          <p class="text-[10px] text-[var(--tg-muted)] leading-relaxed">
            {{
              locale === 'zh'
                ? '支持安全转义：URL 参数用 {webapp.init_data|url}，JSON 体内用 {webapp.init_data|json}；响应 Set-Cookie 会自动存入 {http_cookies}。'
                : 'Safe filters: use {var|url} in query strings and {var|json} inside JSON strings. Set-Cookie is saved to {http_cookies}.'
            }}
          </p>
        </div>
        <div class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '期望状态码' : 'Expect Status' }}</label>
            <input
              v-model="selectedNode.expect_status"
              placeholder="2xx / 200,201 / any"
              class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时 (秒)' : 'Timeout (s)' }}</label>
            <input
              v-model.number="selectedNode.timeout"
              type="number"
              min="1"
              max="30"
              class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
        </div>
      </div>
    </details>
  </template>

  <!-- push_notify -->
  <template v-else-if="selectedNode.type === 'push_notify'">
    <div class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '推送渠道' : 'Channel' }}</label>
      <CustomSelect
        v-model="selectedNode.channel"
        size="sm"
        :options="[
          { value: 'default', label: locale === 'zh' ? '跟随系统默认渠道' : 'System Default' },
          { value: 'telegram', label: 'Telegram Bot' },
          { value: 'bark', label: 'Bark' },
          { value: 'webhook', label: 'Webhook' },
        ]"
      />
    </div>
    <div class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '通知标题' : 'Title' }}</label>
      <input
        v-model="selectedNode.title"
        class="w-full h-9 px-2.5 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      />
    </div>
    <div class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '通知正文模板' : 'Body Template' }}</label>
      <textarea
        v-model="selectedNode.body"
        rows="3"
        class="w-full p-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      ></textarea>
      <div class="flex flex-wrap gap-1">
        <button
          v-for="chip in templateVarChips"
          :key="chip.token"
          type="button"
          @click="emit('append-var', 'body', chip.token)"
          class="px-1.5 py-0.5 rounded text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
        >
          {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
        </button>
      </div>
    </div>
    <label class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
      <input type="checkbox" v-model="selectedNode.include_url" class="accent-emerald-500" />
      <span>{{ locale === 'zh' ? '附带原消息直达链接' : 'Include message link' }}</span>
    </label>
  </template>

  <!-- ai_reply -->
  <template v-else-if="selectedNode.type === 'ai_reply'">
    <div class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? 'AI 处理指令（Prompt）' : 'AI Prompt' }}</label>
      <textarea
        v-model="selectedNode.prompt"
        rows="3"
        class="w-full p-2.5 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      ></textarea>
      <div class="flex flex-wrap gap-1">
        <button
          v-for="chip in templateVarChips"
          :key="chip.token"
          type="button"
          @click="emit('append-var', 'prompt', chip.token)"
          class="px-1.5 py-0.5 rounded text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:border-blue-600 hover:text-emerald-400 transition-colors"
        >
          {{ locale === 'zh' ? chip.labelZh : chip.labelEn }}
        </button>
      </div>
    </div>
    <div class="space-y-1.5">
      <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? 'AI 结果输出方式' : 'Output Action' }}</label>
      <CustomSelect
        v-model="selectedNode.action"
        size="sm"
        :options="[
          { value: 'push', label: locale === 'zh' ? '推送到通知中心' : 'Push Notification' },
          { value: 'forward', label: locale === 'zh' ? '发送到指定会话/收藏夹' : 'Send to Target Chat' },
          { value: 'reply', label: locale === 'zh' ? '直接回复到当前会话' : 'Reply in Current Chat' },
        ]"
      />
    </div>
    <div v-if="selectedNode.action === 'forward'" class="space-y-1.5">
      <div class="flex items-center justify-between gap-2">
        <label class="text-xs font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标会话' : 'Target Chat' }}</label>
        <button
          type="button"
          @click="emit('open-chat-picker', 'node_target_chat', { allowMe: true, title: locale === 'zh' ? '选择 AI 发送目标会话' : 'Pick AI Output Chat' })"
          class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[var(--tg-muted)] hover:text-emerald-400 border border-[var(--tg-border)] hover:border-blue-600 bg-[var(--tg-surface)] transition-colors"
        >
          <ListChecks class="w-3 h-3" />
          <span>{{ locale === 'zh' ? '选会话' : 'Pick' }}</span>
        </button>
      </div>
      <input
        v-model="selectedNode.target_chat"
        placeholder="me / @username / -100..."
        class="w-full h-9 px-2.5 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
      />
    </div>
    <label v-if="selectedNode.action === 'reply'" class="flex items-center gap-2 text-xs text-[var(--tg-text)] cursor-pointer">
      <input type="checkbox" v-model="selectedNode.quote_trigger" class="accent-emerald-500" />
      <span>{{ locale === 'zh' ? '引用原消息回复' : 'Quote triggered message' }}</span>
    </label>
  </template>

  <!-- open_webapp -->
  <template v-else-if="selectedNode.type === 'open_webapp'">
    <div class="space-y-2.5">
      <div class="p-2.5 rounded bg-cyan-500/10 border border-cyan-500/25 text-[11px] text-cyan-200/90 leading-relaxed">
        {{ locale === 'zh'
          ? '零配置开箱即用：自动识别验证小程序 → 过 Cloudflare/人机验证 → 自动点击「已验证，继续」；今日已验证则自动跳过。'
          : 'Zero-config ready: auto-detects verify Mini App -> solves CAPTCHA -> clicks confirm button; skips if already verified.' }}
      </div>
      <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
        <input type="checkbox" v-model="selectedNode.captcha_auto_solve" class="mt-0.5 accent-emerald-500" />
        <span class="leading-snug">{{ locale === 'zh' ? '自动过人机验证（Cloudflare Turnstile / reCAPTCHA / hCaptcha）' : 'Auto-pass CAPTCHA (Turnstile / reCAPTCHA / hCaptcha)' }}</span>
      </label>
      <label class="flex items-start gap-2 text-xs text-[var(--tg-text)] cursor-pointer select-none">
        <input type="checkbox" v-model="selectedNode.optional" class="mt-0.5 accent-emerald-500" />
        <span class="leading-snug">{{ locale === 'zh' ? '未弹出验证小程序时自动跳过（适合每日仅验证一次的机器人）' : 'Skip if no verification Mini App button appears' }}</span>
      </label>

      <details
        :open="Boolean(selectedNode.button_text || selectedNode.confirm_button_text || selectedNode.webapp_url || selectedNode.post_click_text || selectedNode.post_click_selector)"
        class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 p-2"
      >
        <summary class="text-[11px] font-medium text-[var(--tg-muted)] cursor-pointer select-none">
          {{ locale === 'zh' ? '自定义按钮文字与高级选项（一般无需填写）' : 'Custom button matching & advanced options (optional)' }}
        </summary>
        <div class="mt-2.5 space-y-2.5">
          <div class="space-y-1">
            <label class="text-[11px] font-medium text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '匹配小程序按钮文字（留空自动取首个，支持逗号分隔）' : 'Verify Mini App Button Text (blank = auto)' }}
            </label>
            <input
              v-model="selectedNode.button_text"
              :placeholder="locale === 'zh' ? '留空自动识别，如：立即验证, 安全验证' : 'Blank = auto, e.g. Verify Now'"
              class="w-full h-8 px-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] font-medium text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '验证通过后点击机器人确认按钮（留空自动识别「已验证/继续」）' : 'Post-Verify Bot Confirm Button (blank = auto)' }}
            </label>
            <input
              v-model="selectedNode.confirm_button_text"
              :placeholder="locale === 'zh' ? '留空自动识别，如：已验证，继续' : 'Blank = auto, e.g. Verified, Continue'"
              class="w-full h-8 px-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] font-medium text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '过验证后点击小程序页内按钮文字（纯网页签到用）' : 'In-Page Button Text after CAPTCHA' }}
            </label>
            <input
              v-model="selectedNode.post_click_text"
              :placeholder="locale === 'zh' ? '例如：立即签到 / 确认提交（留空不点击）' : 'e.g. Check-in / Submit'"
              class="w-full h-8 px-2 text-xs rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] font-medium text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '或页内元素 CSS 选择器' : 'Or CSS Selector' }}
            </label>
            <input
              v-model="selectedNode.post_click_selector"
              placeholder="#checkin-btn, button.submit"
              class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] font-medium text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '直连小程序链接（覆盖按钮自动识别）' : 'Direct Mini App URL' }}
            </label>
            <input
              v-model="selectedNode.webapp_url"
              placeholder="https://miniapp.example.com/verify"
              class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
            />
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div class="space-y-1">
              <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '保存变量前缀' : 'Var Prefix' }}</label>
              <input
                v-model="selectedNode.save_as"
                placeholder="webapp"
                class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '等待按钮出现(秒)' : 'Wait Button (s)' }}</label>
              <input
                v-model.number="selectedNode.wait_timeout"
                type="number"
                min="1"
                max="60"
                class="w-full h-8 px-2 text-xs font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-emerald-500/60"
              />
            </div>
          </div>
          <label class="flex items-center gap-2 text-[11px] text-[var(--tg-muted)] cursor-pointer select-none">
            <input type="checkbox" v-model="selectedNode.fetch_page" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '同时访问小程序首页检测状态' : 'Also fetch Mini App page (HTTP GET)' }}</span>
          </label>
          <div class="pt-2 border-t border-[var(--tg-border)] space-y-2">
            <div class="flex items-center justify-between">
              <span class="text-[11px] font-medium text-[var(--tg-muted)]">{{ locale === 'zh' ? '过验证后多步动作序列' : 'Post-Verify Actions' }}</span>
              <button
                type="button"
                @click="addWebappAction(selectedNode)"
                class="px-2 py-0.5 rounded text-[10px] tg-chip hover:border-emerald-500/60"
              >
                + {{ locale === 'zh' ? '添加动作' : 'Add' }}
              </button>
            </div>
            <div
              v-for="(act, aIdx) in (selectedNode.actions || [])"
              :key="`wa_act_${aIdx}`"
              class="p-2 rounded border border-[var(--tg-border)] bg-[var(--tg-surface)] space-y-1.5"
            >
              <div class="flex items-center gap-1.5">
                <CustomSelect
                  v-model="act.type"
                  size="xs"
                  className="flex-1"
                  :options="[
                    { value: 'click_text', label: locale === 'zh' ? '点击文字' : 'Click text' },
                    { value: 'click_selector', label: locale === 'zh' ? '点击选择器' : 'Click selector' },
                    { value: 'wait', label: locale === 'zh' ? '等待(秒)' : 'Wait (s)' },
                    { value: 'extract_text', label: locale === 'zh' ? '提取文本' : 'Extract text' },
                    { value: 'extract_api_json', label: locale === 'zh' ? '提取 API JSON' : 'Extract API JSON' },
                  ]"
                />
                <button
                  type="button"
                  @click="removeWebappAction(selectedNode, Number(aIdx))"
                  class="w-6 h-6 rounded inline-flex items-center justify-center text-[var(--tg-muted)] hover:text-rose-400"
                  :aria-label="locale === 'zh' ? '删除动作' : 'Remove action'"
                >
                  <X class="w-3 h-3" />
                </button>
              </div>
              <input
                v-model="act.value"
                :placeholder="act.type === 'wait' ? '2' : act.type === 'extract_api_json' ? '/api/checkin' : (locale === 'zh' ? '按钮文字 / CSS 选择器' : 'Text or selector')"
                class="w-full h-7 px-2 text-[11px] font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
              />
              <div v-if="act.type === 'extract_text' || act.type === 'extract_api_json'" class="grid grid-cols-2 gap-1.5">
                <input
                  v-if="act.type === 'extract_api_json'"
                  v-model="act.json_path"
                  placeholder="data.code"
                  class="w-full h-7 px-2 text-[11px] font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                />
                <input
                  v-model="act.save_as"
                  :class="act.type === 'extract_text' ? 'col-span-2' : ''"
                  placeholder="save_as var"
                  class="w-full h-7 px-2 text-[11px] font-mono rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none"
                />
              </div>
            </div>
            <label class="flex items-center gap-2 text-[11px] text-[var(--tg-text)] cursor-pointer pt-1">
              <input type="checkbox" v-model="selectedNode.save_to_vault" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '提取结果存入战利品/卡密库' : 'Save extracted result to Loot Vault' }}</span>
            </label>
          </div>
          <p class="text-[10px] text-[var(--tg-muted)] leading-relaxed">
            {{ locale === 'zh'
              ? '同时自动写入 {webapp.init_data} / {webapp.cookies} / {webapp.cf_clearance} / {webapp.user_agent} / {webapp.turnstile_token} / {webapp.page_text}，可供后续 Webhook 节点使用。'
              : 'Also populates {webapp.init_data} / {webapp.cookies} / {webapp.cf_clearance} / {webapp.user_agent} / {webapp.turnstile_token} / {webapp.page_text}.' }}
          </p>
        </div>
      </details>
    </div>
  </template>
</template>
