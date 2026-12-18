<script setup lang="ts">
import { getAuthToken } from '../../lib/jwt'
import { ref, computed, onMounted } from 'vue'
import { Bot, Copy, KeyRound, Plus, ShieldCheck, Trash2 } from 'lucide-vue-next'
import CustomSelect from '../CustomSelect.vue'
import {
  listAgentTokens,
  createAgentToken,
  revokeAgentToken,
  listAgentAuditLogs,
  clearAgentAuditLogs,
  type AgentAuditLogItem,
  type AgentTokenInfo,
  type AgentTokenScope,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { useConfirm } from '../../composables/useConfirm'

const { locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const tokens = ref<AgentTokenInfo[]>([])
const auditLogs = ref<AgentAuditLogItem[]>([])
const loading = ref(false)
const creating = ref(false)

const newName = ref('')
const newScope = ref<AgentTokenScope>('control')
const newExpiresDays = ref<number>(0)
const newlyCreatedToken = ref<string>('')

const origin = computed(() => {
  if (typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin
  }
  return 'http://127.0.0.1:8080'
})

const mcpEndpoint = computed(() => `${origin.value}/mcp`)
const restBaseUrl = computed(() => `${origin.value}/api/agent`)
const openApiUrl = computed(() => `${origin.value}/api/agent/openapi.json`)

const mcpConfigJson = computed(() => {
  const tokenPlaceholder = newlyCreatedToken.value || 'tgsp_YOUR_API_KEY'
  return JSON.stringify(
    {
      mcpServers: {
        'tg-signpulse': {
          url: mcpEndpoint.value,
          headers: {
            Authorization: `Bearer ${tokenPlaceholder}`,
          },
        },
      },
    },
    null,
    2
  )
})

const scopeLabel = (scope: string) => {
  if (scope === 'write') return locale.value === 'zh' ? '完整编辑 (write)' : 'Write'
  if (scope === 'control') return locale.value === 'zh' ? '任务控制 (control)' : 'Control'
  return locale.value === 'zh' ? '仅查看 (read)' : 'Read'
}

const scopeBadgeClass = (scope: string) => {
  if (scope === 'write') return 'bg-amber-500/12 text-amber-300 border-amber-500/30'
  if (scope === 'control') return 'bg-blue-500/15 text-blue-300 border-blue-500/30'
  return 'bg-emerald-500/12 text-emerald-300 border-emerald-500/25'
}

const formatTime = (iso?: string | null) => {
  if (!iso) return locale.value === 'zh' ? '未使用' : 'Never'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(locale.value === 'zh' ? 'zh-CN' : 'en-US', { hour12: false })
}

const copyText = async (text: string, okMsg: string) => {
  try {
    await navigator.clipboard.writeText(text)
    toast.success(okMsg)
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败，请手动选中复制' : 'Copy failed')
  }
}

const loadTokens = async () => {
  const jwt = getAuthToken()
  if (!jwt) return
  loading.value = true
  try {
    const [rows, logs] = await Promise.all([
      listAgentTokens(jwt),
      listAgentAuditLogs(jwt, 20).catch(() => []),
    ])
    tokens.value = Array.isArray(rows) ? rows : []
    auditLogs.value = Array.isArray(logs) ? logs : []
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '加载 API 密钥失败' : 'Failed to load API keys'))
  } finally {
    loading.value = false
  }
}

const handleClearAudit = async () => {
  const jwt = getAuthToken()
  if (!jwt) return
  try {
    await clearAgentAuditLogs(jwt)
    auditLogs.value = []
    toast.success(locale.value === 'zh' ? '已清空 AI 调用审计日志' : 'Cleared AI audit logs')
  } catch (e: any) {
    toast.error(e?.message || 'Clear failed')
  }
}

const handleCreate = async () => {
  const jwt = getAuthToken()
  if (!jwt || creating.value) return
  const cleanName = newName.value.trim() || 'AI Agent'
  creating.value = true
  try {
    const res = await createAgentToken(jwt, {
      name: cleanName,
      scope: newScope.value,
      expires_days: Number(newExpiresDays.value || 0),
    })
    newlyCreatedToken.value = res.token
    newName.value = ''
    toast.success(locale.value === 'zh' ? '已生成 API 密钥，请立即复制保存' : 'API key created')
    await loadTokens()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '创建密钥失败' : 'Failed to create API key'))
  } finally {
    creating.value = false
  }
}

const handleRevoke = async (item: AgentTokenInfo) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '吊销 API 密钥' : 'Revoke API Key',
    message:
      locale.value === 'zh'
        ? `确定立即吊销「${item.name}」（${item.prefix}）吗？使用该密钥的 AI 客户端将立即失去访问权限。`
        : `Revoke "${item.name}" (${item.prefix}) immediately?`,
    confirmText: locale.value === 'zh' ? '确认吊销' : 'Revoke',
    danger: true,
  })
  if (!ok) return
  const jwt = getAuthToken()
  if (!jwt) return
  try {
    await revokeAgentToken(jwt, item.id)
    toast.success(locale.value === 'zh' ? '密钥已吊销' : 'API key revoked')
    await loadTokens()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '吊销失败' : 'Revoke failed'))
  }
}

onMounted(() => {
  loadTokens()
})
</script>

<template>
  <section class="rounded-lg tg-panel p-4 sm:p-5 space-y-4">
    <div class="border-b border-[var(--tg-border)] pb-3 flex flex-wrap items-start justify-between gap-2.5">
      <div class="flex items-start gap-2 min-w-0">
        <Bot class="w-4 h-4 text-blue-400 shrink-0 mt-0.5" />
        <div class="min-w-0">
          <h2 class="text-xs sm:text-sm font-semibold text-[var(--tg-text)]">
            {{ locale === 'zh' ? 'AI 智能体 API / MCP 接入' : 'AI Agent API & MCP Access' }}
          </h2>
          <p class="text-[11px] text-[var(--tg-muted)] mt-0.5">
            {{ locale === 'zh' ? '供 Claude / Cursor / Antigravity / Dify / n8n 等智能体安全查询运行状态与控制任务' : 'Connect Claude, Cursor, Antigravity, Dify, or custom agents via MCP & REST API' }}
          </p>
        </div>
      </div>
      <button
        type="button"
        @click="copyText(mcpConfigJson, locale === 'zh' ? '已复制 MCP 客户端配置 JSON' : 'MCP config copied')"
        class="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-md text-[11px] font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-blue-500/60 hover:text-blue-300 transition-colors shrink-0"
      >
        <Copy class="w-3 h-3" />
        <span>{{ locale === 'zh' ? '复制 MCP 配置' : 'Copy MCP Config' }}</span>
      </button>
    </div>

    <!-- Security Boundary Note -->
    <div class="p-2.5 rounded-md bg-emerald-500/8 border border-emerald-500/20 flex items-start sm:items-center gap-2 text-[11px] text-emerald-300">
      <ShieldCheck class="w-4 h-4 shrink-0 mt-0.5 sm:mt-0" />
      <span>{{ locale === 'zh' ? '权限隔离：API 密钥仅存 SHA-256 哈希，且永远无法导出 Telegram Session、修改管理密码或签发新密钥。' : 'Isolated: Keys are SHA-256 hashed and can never export Telegram sessions or alter admin credentials.' }}</span>
    </div>

    <!-- Endpoints Grid -->
    <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
      <div class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-between gap-2 min-w-0">
        <div class="min-w-0">
          <div class="text-[10px] text-[var(--tg-muted)]">MCP (Streamable HTTP)</div>
          <div class="text-[11px] font-mono text-[var(--tg-text)] truncate" :title="mcpEndpoint">{{ mcpEndpoint }}</div>
        </div>
        <button
          type="button"
          @click="copyText(mcpEndpoint, locale === 'zh' ? '已复制 MCP 地址' : 'MCP URL copied')"
          class="w-7 h-7 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-white/[0.06] shrink-0"
          :aria-label="locale === 'zh' ? '复制 MCP 地址' : 'Copy MCP URL'"
        >
          <Copy class="w-3.5 h-3.5" />
        </button>
      </div>
      <div class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-between gap-2 min-w-0">
        <div class="min-w-0">
          <div class="text-[10px] text-[var(--tg-muted)]">Agent REST API</div>
          <div class="text-[11px] font-mono text-[var(--tg-text)] truncate" :title="restBaseUrl">{{ restBaseUrl }}</div>
        </div>
        <button
          type="button"
          @click="copyText(restBaseUrl, locale === 'zh' ? '已复制 REST API 地址' : 'REST URL copied')"
          class="w-7 h-7 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-white/[0.06] shrink-0"
          :aria-label="locale === 'zh' ? '复制 REST API 地址' : 'Copy REST URL'"
        >
          <Copy class="w-3.5 h-3.5" />
        </button>
      </div>
      <div class="p-2.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-between gap-2 min-w-0">
        <div class="min-w-0">
          <div class="text-[10px] text-[var(--tg-muted)]">OpenAPI 3.1 Schema</div>
          <div class="text-[11px] font-mono text-[var(--tg-text)] truncate" :title="openApiUrl">{{ openApiUrl }}</div>
        </div>
        <button
          type="button"
          @click="copyText(openApiUrl, locale === 'zh' ? '已复制 OpenAPI 地址' : 'OpenAPI URL copied')"
          class="w-7 h-7 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-white/[0.06] shrink-0"
          :aria-label="locale === 'zh' ? '复制 OpenAPI 地址' : 'Copy OpenAPI URL'"
        >
          <Copy class="w-3.5 h-3.5" />
        </button>
      </div>
    </div>

    <!-- Newly Created One-Time Token Box -->
    <div
      v-if="newlyCreatedToken"
      class="p-3 rounded-md bg-blue-500/10 border border-blue-500/35 space-y-2"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-1.5 text-xs font-medium text-blue-300">
          <KeyRound class="w-3.5 h-3.5 shrink-0" />
          <span>{{ locale === 'zh' ? '新密钥仅展示这一次，请立即复制保存' : 'Copy your new API key now — shown only once' }}</span>
        </div>
        <button
          type="button"
          @click="newlyCreatedToken = ''"
          class="text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
        >
          {{ locale === 'zh' ? '我已保存' : 'Dismiss' }}
        </button>
      </div>
      <div class="flex flex-col sm:flex-row gap-2">
        <code class="flex-1 min-w-0 px-2.5 py-1.5 rounded bg-[var(--tg-surface)] border border-[var(--tg-border)] text-xs font-mono text-[var(--tg-text)] break-all select-all">
          {{ newlyCreatedToken }}
        </code>
        <div class="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            @click="copyText(newlyCreatedToken, locale === 'zh' ? '已复制 API 密钥' : 'API key copied')"
            class="flex-1 sm:flex-none h-8 px-3 rounded-md text-xs font-medium tg-accent-btn inline-flex items-center justify-center gap-1"
          >
            <Copy class="w-3 h-3" />
            <span>{{ locale === 'zh' ? '复制密钥' : 'Copy Key' }}</span>
          </button>
          <button
            type="button"
            @click="copyText(mcpConfigJson, locale === 'zh' ? '已复制含密钥的 MCP JSON 配置' : 'MCP JSON copied')"
            class="flex-1 sm:flex-none h-8 px-3 rounded-md text-xs border border-blue-500/40 bg-blue-500/15 text-blue-200 hover:bg-blue-500/25 inline-flex items-center justify-center gap-1 whitespace-nowrap shrink-0"
          >
            <span>{{ locale === 'zh' ? '复制 MCP JSON' : 'Copy MCP JSON' }}</span>
          </button>
        </div>
      </div>
    </div>

    <!-- Create Token Form -->
    <div class="grid grid-cols-1 md:grid-cols-12 gap-2 items-end">
      <div class="md:col-span-4 space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)] block whitespace-nowrap">{{ locale === 'zh' ? '密钥名称' : 'Key Name' }}</label>
        <input
          v-model="newName"
          type="text"
          maxlength="64"
          @keydown.enter.prevent="handleCreate"
          :placeholder="locale === 'zh' ? '如：Cursor / Claude / 巡检助手' : 'e.g. Cursor / Claude'"
          class="w-full h-9 px-3 rounded-md text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500"
        />
      </div>
      <div class="md:col-span-3 space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)] block whitespace-nowrap">{{ locale === 'zh' ? '权限范围' : 'Scope' }}</label>
        <CustomSelect
          v-model="newScope"
          size="sm"
          :options="[
            { value: 'read', label: locale === 'zh' ? '仅查看 (read)' : 'Read Only' },
            { value: 'control', label: locale === 'zh' ? '任务控制 (control)' : 'Control Tasks' },
            { value: 'write', label: locale === 'zh' ? '完整编辑 (write)' : 'Full Edit' },
          ]"
        />
      </div>
      <div class="md:col-span-3 space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)] block whitespace-nowrap">{{ locale === 'zh' ? '有效期' : 'Expiration' }}</label>
        <CustomSelect
          v-model="newExpiresDays"
          size="sm"
          :options="[
            { value: 0, label: locale === 'zh' ? '永不过期' : 'Never' },
            { value: 30, label: locale === 'zh' ? '30 天' : '30 days' },
            { value: 90, label: locale === 'zh' ? '90 天' : '90 days' },
            { value: 365, label: locale === 'zh' ? '365 天' : '365 days' },
          ]"
        />
      </div>
      <div class="md:col-span-2">
        <button
          type="button"
          @click="handleCreate"
          :disabled="creating"
          class="w-full h-9 px-3 rounded-md text-xs font-medium tg-accent-btn inline-flex items-center justify-center gap-1 disabled:opacity-50"
        >
          <Plus class="w-3.5 h-3.5" />
          <span>{{ creating ? '...' : (locale === 'zh' ? '生成' : 'Create') }}</span>
        </button>
      </div>
    </div>

    <!-- Active Keys List -->
    <div v-if="loading && tokens.length === 0" class="py-4 text-center text-xs text-[var(--tg-muted)]">
      {{ locale === 'zh' ? '加载密钥列表...' : 'Loading API keys...' }}
    </div>
    <div
      v-else-if="tokens.length === 0"
      class="rounded-md border border-dashed border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 px-3 py-4 text-center text-xs text-[var(--tg-muted)]"
    >
      {{ locale === 'zh' ? '尚未创建 AI 智能体密钥，点击上方「生成」即可一键接入 MCP / REST API。' : 'No API keys yet. Create one above to connect AI agents via MCP or REST API.' }}
    </div>
    <div v-else class="divide-y divide-[var(--tg-border)] rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 overflow-hidden">
      <div
        v-for="item in tokens"
        :key="item.id"
        class="px-3 py-2.5 flex flex-wrap items-center justify-between gap-2.5 hover:bg-[var(--tg-subtle)] transition-colors"
      >
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="text-xs font-medium text-[var(--tg-text)] truncate">{{ item.name }}</span>
            <span class="px-1.5 py-0.5 rounded text-[10px] font-mono border" :class="scopeBadgeClass(item.scope)">
              {{ scopeLabel(item.scope) }}
            </span>
            <span
              v-if="item.expired"
              class="px-1.5 py-0.5 rounded text-[10px] bg-rose-500/15 text-rose-400 border border-rose-500/30"
            >
              {{ locale === 'zh' ? '已过期' : 'Expired' }}
            </span>
          </div>
          <div class="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[10px] font-mono text-[var(--tg-muted)]">
            <span>{{ item.prefix }}</span>
            <span>·</span>
            <span>{{ locale === 'zh' ? `最近调用: ${formatTime(item.last_used_at)}` : `Last used: ${formatTime(item.last_used_at)}` }}</span>
            <template v-if="item.expires_at">
              <span>·</span>
              <span>{{ locale === 'zh' ? `到期: ${formatTime(item.expires_at)}` : `Expires: ${formatTime(item.expires_at)}` }}</span>
            </template>
          </div>
        </div>
        <button
          type="button"
          @click="handleRevoke(item)"
          class="h-7 px-2.5 rounded-md text-[11px] text-rose-400 bg-rose-500/10 border border-rose-500/20 hover:bg-rose-500/20 inline-flex items-center gap-1 shrink-0 transition-colors"
          :title="locale === 'zh' ? '立即吊销密钥' : 'Revoke key'"
        >
          <Trash2 class="w-3 h-3" />
          <span>{{ locale === 'zh' ? '吊销' : 'Revoke' }}</span>
        </button>
      </div>
    </div>

    <!-- Collapsible Quick Config Snippet -->
    <details class="rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 px-3 py-2">
      <summary class="text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none">
        {{ locale === 'zh' ? '查看 MCP 配置示例与 20 个内置工具清单' : 'View MCP Config Snippet & 20 Built-in Tools' }}
      </summary>
      <div class="mt-2.5 space-y-2.5">
        <pre class="p-2.5 rounded bg-[var(--tg-bg)] border border-[var(--tg-border)] text-[11px] font-mono text-[var(--tg-text)] overflow-x-auto leading-relaxed">{{ mcpConfigJson }}</pre>
        <div class="text-[11px] text-[var(--tg-muted)] leading-relaxed space-y-1">
          <div><span class="text-emerald-400 font-mono">read</span>：<code>get_system_overview</code> · <code>get_daily_briefing</code> · <code>list_workflows</code> · <code>get_workflow</code> · <code>get_workflow_run_status</code> · <code>get_workflow_history</code> · <code>list_accounts</code> · <code>get_recent_logs</code> · <code>get_points_ledger</code> · <code>validate_workflow</code> · <code>dry_run_workflow</code></div>
          <div><span class="text-blue-300 font-mono">control</span>：<code>run_workflow</code> · <code>stop_workflow</code> · <code>resume_human_verification</code> · <code>retry_failed_accounts</code> · <code>toggle_workflow</code> · <code>diagnose_workflow</code></div>
          <div><span class="text-amber-300 font-mono">write</span>：<code>create_workflow</code> · <code>update_workflow</code> · <code>delete_workflow</code></div>
        </div>
      </div>
    </details>

    <!-- Collapsible Agent Audit Log -->
    <details class="rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 px-3 py-2">
      <summary class="text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none flex items-center justify-between">
        <span>{{ locale === 'zh' ? `AI 调用审计记录 (${auditLogs.length})` : `AI Agent Audit Log (${auditLogs.length})` }}</span>
      </summary>
      <div class="mt-2.5 space-y-2">
        <div v-if="auditLogs.length === 0" class="text-[11px] text-[var(--tg-muted)] py-2">
          {{ locale === 'zh' ? '暂无 AI 智能体控制/修改操作记录。' : 'No agent control/write invocations yet.' }}
        </div>
        <template v-else>
          <div class="max-h-44 overflow-y-auto divide-y divide-[var(--tg-border)] rounded border border-[var(--tg-border)] bg-[var(--tg-bg)]/60">
            <div
              v-for="(entry, idx) in auditLogs"
              :key="`${entry.timestamp}_${idx}`"
              class="px-2.5 py-1.5 flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono"
            >
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="w-1.5 h-1.5 rounded-full shrink-0" :class="entry.ok ? 'bg-emerald-400' : 'bg-rose-400'"></span>
                <span class="px-1 rounded bg-white/[0.06] text-[var(--tg-muted)] uppercase">{{ entry.channel }}</span>
                <span class="text-[var(--tg-text)]">{{ entry.action }}</span>
                <span v-if="entry.target" class="text-blue-300 truncate max-w-[140px]">{{ entry.target }}</span>
              </div>
              <div class="flex items-center gap-2 text-[var(--tg-muted)] shrink-0">
                <span>{{ entry.actor }}</span>
                <span>{{ formatTime(entry.timestamp) }}</span>
              </div>
            </div>
          </div>
          <div class="flex justify-end">
            <button
              type="button"
              @click="handleClearAudit"
              class="text-[11px] text-[var(--tg-muted)] hover:text-rose-400 transition-colors"
            >
              {{ locale === 'zh' ? '清空审计记录' : 'Clear Audit Log' }}
            </button>
          </div>
        </template>
      </div>
    </details>
  </section>
</template>
