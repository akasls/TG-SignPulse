<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ChevronRight } from 'lucide-vue-next'
import { getAuthToken } from '../../lib/jwt'
import {
  listProxyNodes,
  bulkImportProxies,
  checkAllProxies,
  checkProxyNode,
  autoAssignProxies,
  reassignDegradedProxies,
  deleteProxyNode,
  type ProxyNodeItem,
  type ProxyPoolSummary,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const { t, locale } = useI18n()
const toast = useToast()

const proxyNodes = ref<ProxyNodeItem[]>([])
const proxySummary = ref<ProxyPoolSummary>({ total: 0, enabled: 0, healthy: 0, dead: 0, degraded: 0, unknown: 0 })
const proxyImportText = ref('')
const proxyPoolLoading = ref(false)
const proxyCheckingAll = ref(false)
const proxyAssigning = ref(false)
const proxyReassigning = ref(false)

const loadProxyPool = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    const res = await listProxyNodes(token)
    proxyNodes.value = res.items || []
    proxySummary.value = res.summary || { total: 0, enabled: 0, healthy: 0, dead: 0, unknown: 0 }
  } catch (e) {
    console.error('Failed to load proxy pool', e)
  }
}

const handleImportProxies = async () => {
  const token = getAuthToken()
  const txt = proxyImportText.value.trim()
  if (!token || !txt || proxyPoolLoading.value) return
  proxyPoolLoading.value = true
  try {
    const res = await bulkImportProxies(token, txt)
    proxyImportText.value = ''
    toast.success(
      locale.value === 'zh'
        ? `导入完成：新增 ${res.added}，跳过 ${res.skipped}${res.errors.length ? `，失败 ${res.errors.length}` : ''}`
        : `Imported ${res.added}, skipped ${res.skipped}`
    )
    await loadProxyPool()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '导入代理失败' : 'Import failed'))
  } finally {
    proxyPoolLoading.value = false
  }
}

const handleCheckAllProxies = async () => {
  const token = getAuthToken()
  if (!token || proxyCheckingAll.value) return
  proxyCheckingAll.value = true
  try {
    const res = await checkAllProxies(token)
    toast.success(
      locale.value === 'zh'
        ? `测活完成：共 ${res.checked} 个，健康 ${res.healthy}，失效 ${res.dead}`
        : `Checked ${res.checked}: ${res.healthy} healthy, ${res.dead} dead`
    )
    await loadProxyPool()
  } catch (e: any) {
    toast.error(e.message || 'Check failed')
  } finally {
    proxyCheckingAll.value = false
  }
}

const handleCheckOneProxy = async (nodeId: number) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await checkProxyNode(token, nodeId)
    await loadProxyPool()
  } catch (e: any) {
    toast.error(e.message || 'Check failed')
  }
}

const handleAutoAssignProxies = async () => {
  const token = getAuthToken()
  if (!token || proxyAssigning.value) return
  proxyAssigning.value = true
  try {
    const res = await autoAssignProxies(token)
    toast.success(
      locale.value === 'zh'
        ? `已将 ${res.pool_size} 个代理均衡分配给 ${res.assigned_count} 个账号`
        : `Assigned ${res.pool_size} proxies across ${res.assigned_count} accounts`
    )
    await loadProxyPool()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '分配失败' : 'Assign failed'))
  } finally {
    proxyAssigning.value = false
  }
}

const handleReassignDegraded = async () => {
  const token = getAuthToken()
  if (!token || proxyReassigning.value) return
  proxyReassigning.value = true
  try {
    const res = await reassignDegradedProxies(token)
    if (res.reassigned_count === 0) {
      toast.success(locale.value === 'zh' ? '暂无需要切换的异常代理账号' : 'No accounts on degraded proxies')
    } else {
      toast.success(
        locale.value === 'zh'
          ? `已将 ${res.reassigned_count} 个受影响账号切换至健康代理`
          : `Reassigned ${res.reassigned_count} account(s) to healthy proxies`
      )
    }
    await loadProxyPool()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '重分配失败' : 'Reassign failed'))
  } finally {
    proxyReassigning.value = false
  }
}

const handleDeleteProxyNode = async (nodeId: number) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await deleteProxyNode(token, nodeId)
    await loadProxyPool()
  } catch (e: any) {
    toast.error(e.message || 'Delete failed')
  }
}

onMounted(() => {
  loadProxyPool()
})
</script>

<template>
  <details :open="proxyNodes.length > 0" class="group rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] p-3 space-y-2.5">
    <summary class="text-[11px] font-medium text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer select-none flex items-center justify-between gap-2 list-none">
      <span class="inline-flex items-center gap-1.5">
        <ChevronRight class="w-3.5 h-3.5 shrink-0 transition-transform group-open:rotate-90" />
        <span>{{ t('settings.proxyPool') }} ({{ proxySummary.healthy }}/{{ proxySummary.total }})</span>
      </span>
      <span
        v-if="(proxySummary.degraded || 0) > 0"
        class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30"
      >
        {{ locale === 'zh' ? `${proxySummary.degraded} 异常` : `${proxySummary.degraded} degraded` }}
      </span>
    </summary>
    <div class="mt-2.5 space-y-2.5">
      <div class="flex flex-col sm:flex-row gap-2">
        <textarea
          v-model="proxyImportText"
          rows="2"
          :placeholder="locale === 'zh' ? '每行一个：socks5://user:pass@host:port 或 host:port:user:pass' : 'One per line: socks5://user:pass@host:port or host:port:user:pass'"
          class="tg-input flex-1 p-2 rounded text-[11px] font-mono"
        ></textarea>
        <div class="flex sm:flex-col gap-1.5 shrink-0">
          <button
            type="button"
            :disabled="proxyPoolLoading || !proxyImportText.trim()"
            @click="handleImportProxies"
            class="tg-btn-secondary h-7.5 px-2.5 rounded text-[11px] disabled:opacity-40"
          >
            {{ locale === 'zh' ? '导入' : 'Import' }}
          </button>
          <button
            type="button"
            :disabled="proxyCheckingAll || proxyNodes.length === 0"
            @click="handleCheckAllProxies"
            class="tg-btn-secondary h-7.5 px-2.5 rounded text-[11px] disabled:opacity-40"
          >
            {{ proxyCheckingAll ? (locale === 'zh' ? '测活中...' : 'Checking...') : (locale === 'zh' ? '全部测活' : 'Check All') }}
          </button>
          <button
            type="button"
            :disabled="proxyAssigning || proxyNodes.length === 0"
            @click="handleAutoAssignProxies"
            class="tg-btn-secondary h-7.5 px-2.5 rounded text-[11px] disabled:opacity-40"
          >
            {{ locale === 'zh' ? '均衡分配' : 'Auto Assign' }}
          </button>
          <button
            v-if="(proxySummary.degraded || 0) > 0 || proxySummary.dead > 0"
            type="button"
            :disabled="proxyReassigning"
            @click="handleReassignDegraded"
            class="h-7.5 px-2.5 rounded text-[11px] border border-amber-500/35 bg-amber-500/12 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40"
          >
            {{ proxyReassigning ? (locale === 'zh' ? '切换中...' : '...') : (locale === 'zh' ? '重分配异常' : 'Reassign Bad') }}
          </button>
        </div>
      </div>
      <div v-if="proxyNodes.length" class="max-h-48 overflow-y-auto divide-y divide-[var(--tg-divider)] rounded border border-[var(--tg-border)] bg-[var(--tg-surface)]">
        <div
          v-for="node in proxyNodes"
          :key="node.id"
          class="px-2.5 py-2 flex items-center justify-between gap-2 text-[11px]"
        >
          <div class="min-w-0">
            <div class="flex items-center gap-1.5">
              <span
                class="w-1.5 h-1.5 rounded-full shrink-0"
                :class="node.degraded || node.status === 'dead' ? 'bg-rose-400' : node.status === 'healthy' ? 'bg-emerald-400' : 'bg-slate-400'"
              ></span>
              <span class="font-mono text-[var(--tg-text)] truncate">{{ node.masked_url }}</span>
              <span
                v-if="node.health_score !== undefined"
                class="px-1 py-0 rounded text-[10px] font-mono border shrink-0"
                :class="
                  node.health_score >= 80
                    ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/25'
                    : node.health_score >= 60
                      ? 'bg-amber-500/12 text-amber-300 border-amber-500/25'
                      : 'bg-rose-500/12 text-rose-400 border-rose-500/25'
                "
              >
                {{ node.health_score }}{{ locale === 'zh' ? '分' : '' }}
              </span>
              <span
                v-if="(node.flood_count || 0) > 0"
                class="px-1 py-0 rounded text-[10px] font-mono bg-amber-500/12 text-amber-300 shrink-0"
              >
                FW×{{ node.flood_count }}
              </span>
            </div>
            <div class="text-[10px] font-mono text-[var(--tg-muted)] mt-0.5">
              <template v-if="node.latency_ms !== null && node.latency_ms !== undefined">{{ node.latency_ms }}ms · </template>
              <template v-if="node.success_rate !== null && node.success_rate !== undefined">{{ node.success_rate }}% · </template>
              <template v-if="node.exit_ip">{{ node.exit_ip }} · </template>
              {{ locale === 'zh' ? `绑定 ${node.assigned_count} 号` : `${node.assigned_count} accts` }}
            </div>
          </div>
          <div class="flex items-center gap-1 shrink-0">
            <button type="button" @click="handleCheckOneProxy(node.id)" class="px-1.5 py-0.5 rounded border border-[var(--tg-border)] hover:border-emerald-500/50 text-[10px]">
              {{ locale === 'zh' ? '测' : 'Test' }}
            </button>
            <button type="button" @click="handleDeleteProxyNode(node.id)" class="px-1.5 py-0.5 rounded border border-[var(--tg-border)] hover:border-rose-500/50 hover:text-rose-400 text-[10px]">
              {{ locale === 'zh' ? '删' : 'Del' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </details>
</template>
