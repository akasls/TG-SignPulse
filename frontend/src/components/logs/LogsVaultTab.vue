<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { Copy, CheckCircle2, Trash2, Plus, Download } from 'lucide-vue-next'
import { getAuthToken } from '../../lib/jwt'
import {
  listLootItems,
  createLootItem,
  updateLootItem,
  deleteLootItem,
  exportLootCsv,
  listLootRedeemRules,
  createLootRedeemRule,
  deleteLootRedeemRule,
  listWorkflows,
  type LootItem,
  type LootSummary,
  type LootRedeemRuleItem,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import Modal from '../Modal.vue'
import CustomSelect from '../CustomSelect.vue'

const props = defineProps<{
  accountOptions: Array<{ label: string; value: string }>
  filterAccount: string
  formatTime: (iso: string) => string
}>()

const emit = defineEmits<{
  (e: 'update:filterAccount', val: string): void
  (e: 'summary-change', summary: LootSummary): void
}>()

const { locale, t } = useI18n()
const toast = useToast()

const loading = ref(true)
const lootItems = ref<LootItem[]>([])
const lootSummary = ref<LootSummary>({ total: 0, unused: 0, used: 0, expired: 0, expiring_soon: 0 })
const lootStatusFilter = ref('')
const lootCategoryFilter = ref('')
const lootSearchQuery = ref('')
const showAddLootModal = ref(false)
const lootDraft = ref({ value: '', category: 'voucher', account_name: '', note: '', expire_days: 0 })
const lootSaving = ref(false)

const redeemRules = ref<LootRedeemRuleItem[]>([])
const newRedeemForm = ref({ name: '', category_filter: '', value_regex: '', target_workflow_id: '' })
const availableWfs = ref<Array<{ id: string; name: string }>>([])

let abortCtrl: AbortController | null = null
let reqSeq = 0

const loadVault = async (silent = false) => {
  const token = getAuthToken()
  if (!token) return
  if (abortCtrl) abortCtrl.abort()
  const ctrl = new AbortController()
  abortCtrl = ctrl
  const seq = ++reqSeq
  if (!silent) loading.value = true
  try {
    const [res, rRes, wRes] = await Promise.all([
      listLootItems(token, {
        status: lootStatusFilter.value || undefined,
        category: lootCategoryFilter.value || undefined,
        account_name: props.filterAccount || undefined,
        q: lootSearchQuery.value.trim() || undefined,
        signal: ctrl.signal,
      }),
      listLootRedeemRules(token),
      listWorkflows(token),
    ])
    if (seq !== reqSeq) return
    lootItems.value = Array.isArray(res.items) ? res.items : []
    lootSummary.value = res.summary || { total: 0, unused: 0, used: 0, expired: 0, expiring_soon: 0 }
    emit('summary-change', lootSummary.value)
    redeemRules.value = rRes.items || []
    availableWfs.value = (wRes || []).map((w) => ({ id: w.id, name: w.name }))
  } catch (e: any) {
    if (e?.name === 'AbortError') return
    console.error('Failed to load loot vault', e)
  } finally {
    if (seq === reqSeq && !silent) loading.value = false
  }
}

const handleAddLoot = async () => {
  const token = getAuthToken()
  if (!token || !lootDraft.value.value.trim() || lootSaving.value) return
  lootSaving.value = true
  try {
    await createLootItem(token, {
      value: lootDraft.value.value.trim(),
      category: lootDraft.value.category,
      account_name: lootDraft.value.account_name.trim(),
      note: lootDraft.value.note.trim(),
      expire_days: Math.max(0, Number(lootDraft.value.expire_days || 0)),
    })
    lootDraft.value = { value: '', category: 'voucher', account_name: '', note: '', expire_days: 0 }
    showAddLootModal.value = false
    toast.success(locale.value === 'zh' ? '已添加到战利品库' : 'Added to Loot Vault')
    await loadVault(true)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '添加失败' : 'Add failed'))
  } finally {
    lootSaving.value = false
  }
}

const handleCopyLoot = async (val: string) => {
  try {
    await navigator.clipboard.writeText(val)
    toast.success(locale.value === 'zh' ? '已复制凭证内容' : 'Copied')
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败' : 'Copy failed')
  }
}

const handleToggleLootStatus = async (item: LootItem) => {
  const token = getAuthToken()
  if (!token) return
  const nextStatus = item.status === 'used' ? 'unused' : 'used'
  try {
    await updateLootItem(token, item.id, { status: nextStatus })
    await loadVault(true)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '更新失败' : 'Update failed'))
  }
}

const handleDeleteLoot = async (item: LootItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await deleteLootItem(token, item.id)
    toast.success(locale.value === 'zh' ? '已删除记录' : 'Deleted')
    await loadVault(true)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '删除失败' : 'Delete failed'))
  }
}

const handleExportLootCsv = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    const csv = await exportLootCsv(token, {
      status: lootStatusFilter.value || undefined,
      category: lootCategoryFilter.value || undefined,
      q: lootSearchQuery.value.trim() || undefined,
    })
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `tg-signpulse-loot-${new Date().toISOString().slice(0, 10)}.csv`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '导出 CSV 失败' : 'CSV export failed'))
  }
}

const handleAddRedeemRule = async () => {
  const token = getAuthToken()
  if (!token || !newRedeemForm.value.target_workflow_id) return
  try {
    await createLootRedeemRule(token, {
      name: newRedeemForm.value.name.trim(),
      category_filter: newRedeemForm.value.category_filter,
      value_regex: newRedeemForm.value.value_regex.trim(),
      target_workflow_id: newRedeemForm.value.target_workflow_id,
      account_mode: 'same',
      auto_mark_used: true,
    })
    newRedeemForm.value = { name: '', category_filter: '', value_regex: '', target_workflow_id: '' }
    toast.success(locale.value === 'zh' ? '已添加自动核销规则' : 'Auto-redeem rule added')
    await loadVault(true)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  }
}

const handleDeleteRedeemRule = async (ruleId: number) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await deleteLootRedeemRule(token, ruleId)
    await loadVault(true)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  }
}

watch([() => props.filterAccount, lootStatusFilter, lootCategoryFilter], () => {
  loadVault(false)
})

onMounted(() => {
  loadVault(false)
})

onUnmounted(() => {
  if (abortCtrl) {
    abortCtrl.abort()
    abortCtrl = null
  }
})

defineExpose({
  refresh: (silent = false) => loadVault(silent),
  openAddModal: () => {
    showAddLootModal.value = true
  },
  exportCsv: handleExportLootCsv,
})
</script>

<template>
  <div>
    <div v-if="loading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-emerald-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
    </div>
    <template v-else>
      <div class="px-2.5 sm:px-3.5 py-2.5 sm:py-3 border-b border-[var(--tg-border)] grid grid-cols-4 gap-1.5 sm:gap-2.5">
        <div class="px-2 py-1.5 sm:px-3 sm:py-2 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
          <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '未使用' : 'Unused' }}</div>
          <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-emerald-400">{{ lootSummary.unused }}</div>
        </div>
        <div class="px-2 py-1.5 sm:px-3 sm:py-2 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
          <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '即将过期' : 'Soon' }}</div>
          <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-amber-400">{{ lootSummary.expiring_soon }}</div>
        </div>
        <div class="px-2 py-1.5 sm:px-3 sm:py-2 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
          <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '已核销' : 'Used' }}</div>
          <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-[var(--tg-text)]">{{ lootSummary.used }}</div>
        </div>
        <div class="px-2 py-1.5 sm:px-3 sm:py-2 rounded bg-[var(--tg-subtle)]/80 border border-[var(--tg-border)] min-w-0">
          <div class="text-[10px] sm:text-[11px] text-[var(--tg-muted)] truncate">{{ locale === 'zh' ? '已过期' : 'Expired' }}</div>
          <div class="text-sm sm:text-base font-semibold font-mono tabular-nums text-rose-400">{{ lootSummary.expired }}</div>
        </div>
      </div>
      <div class="px-2.5 sm:px-3.5 py-2 sm:py-2.5 border-b border-[var(--tg-border)] flex flex-col lg:flex-row lg:items-center gap-1.5 sm:gap-2">
        <div class="flex items-center gap-1.5 lg:flex-1 min-w-0">
          <input
            v-model="lootSearchQuery"
            @keydown.enter="loadVault(false)"
            :placeholder="locale === 'zh' ? '搜索卡密/备注/来源...' : 'Search code/note...'"
            class="tg-input h-8 sm:h-9 rounded px-2.5 sm:px-3 text-xs flex-1 min-w-0"
          />
          <div class="flex items-center gap-1.5 shrink-0 lg:hidden">
            <button
              type="button"
              @click="showAddLootModal = true"
              class="inline-flex items-center gap-1 px-2.5 h-8 rounded text-xs tg-accent-btn"
            >
              <Plus class="w-3.5 h-3.5 shrink-0" />
              <span>{{ locale === 'zh' ? '添加' : 'Add' }}</span>
            </button>
            <button
              type="button"
              @click="handleExportLootCsv"
              class="inline-flex items-center gap-1 px-2 h-8 rounded text-xs tg-btn-secondary"
              :title="'CSV'"
            >
              <Download class="w-3.5 h-3.5 shrink-0" />
            </button>
          </div>
        </div>
        <div class="grid grid-cols-3 lg:flex items-center gap-1.5 sm:gap-2 shrink-0">
          <CustomSelect
            v-model="lootStatusFilter"
            size="sm"
            className="w-full lg:w-28"
            :options="[
              { label: locale === 'zh' ? '全部状态' : 'All Status', value: '' },
              { label: locale === 'zh' ? '未使用' : 'Unused', value: 'unused' },
              { label: locale === 'zh' ? '已使用' : 'Used', value: 'used' },
              { label: locale === 'zh' ? '已过期' : 'Expired', value: 'expired' },
            ]"
          />
          <CustomSelect
            v-model="lootCategoryFilter"
            size="sm"
            className="w-full lg:w-28"
            :options="[
              { label: locale === 'zh' ? '全部分类' : 'All Categories', value: '' },
              { label: locale === 'zh' ? '卡券/兑换码' : 'Voucher', value: 'voucher' },
              { label: locale === 'zh' ? '激活码/CDK' : 'Code', value: 'code' },
              { label: locale === 'zh' ? '链接' : 'Link', value: 'link' },
              { label: locale === 'zh' ? '奖励' : 'Reward', value: 'reward' },
              { label: locale === 'zh' ? '其他' : 'Other', value: 'other' },
            ]"
          />
          <CustomSelect
            :modelValue="filterAccount"
            @update:modelValue="(v: string | number) => emit('update:filterAccount', String(v))"
            size="sm"
            className="w-full lg:w-32"
            :options="accountOptions"
          />
        </div>
        <div class="hidden lg:flex items-center justify-end gap-1.5 shrink-0">
          <button
            type="button"
            @click="showAddLootModal = true"
            class="inline-flex items-center gap-1 px-2.5 h-8 rounded text-xs tg-accent-btn"
          >
            <Plus class="w-3.5 h-3.5 shrink-0" />
            <span>{{ locale === 'zh' ? '添加' : 'Add' }}</span>
          </button>
          <button
            type="button"
            @click="handleExportLootCsv"
            class="inline-flex items-center gap-1 px-2.5 h-8 rounded text-xs tg-btn-secondary"
          >
            <Download class="w-3.5 h-3.5 shrink-0" />
            <span>CSV</span>
          </button>
        </div>
      </div>
      <div v-if="lootItems.length === 0" class="px-6 py-16 text-center text-xs text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '暂无战利品/卡密记录，可在节点中勾选「存入战利品库」或点击上方手动添加。' : 'No vault items yet. Enable "Save to Loot Vault" in workflow steps or add one manually.' }}
      </div>
      <div v-else class="divide-y divide-[var(--tg-divider)]">
        <div
          v-for="item in lootItems"
          :key="`loot_${item.id}`"
          class="px-3.5 sm:px-4 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2 hover:bg-[var(--tg-hover)] transition-colors text-xs"
        >
          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="px-1.5 py-0.5 rounded text-[10px] font-mono border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)]">{{ item.category }}</span>
              <span
                class="px-1.5 py-0.5 rounded text-[10px] font-mono"
                :class="item.status === 'unused' ? (item.expiring_soon ? 'bg-amber-500/15 text-amber-300' : 'bg-emerald-500/12 text-emerald-400') : item.status === 'used' ? 'bg-[var(--tg-subtle)] text-[var(--tg-muted)]' : 'bg-rose-500/12 text-rose-400'"
              >
                {{ item.status === 'unused' ? (item.expiring_soon ? (locale === 'zh' ? '即将过期' : 'Expiring') : (locale === 'zh' ? '未使用' : 'Unused')) : item.status === 'used' ? (locale === 'zh' ? '已使用' : 'Used') : (locale === 'zh' ? '已过期' : 'Expired') }}
              </span>
              <span v-if="item.account_name" class="text-[11px] font-mono text-[var(--tg-muted)]">@{{ item.account_name }}</span>
              <span v-if="item.workflow_name" class="text-[11px] text-[var(--tg-muted)] truncate">{{ item.workflow_name }}</span>
            </div>
            <div class="font-mono text-[var(--tg-text)] break-all">{{ item.value }}</div>
            <div v-if="item.note || item.expires_at" class="text-[11px] text-[var(--tg-muted)] flex flex-wrap gap-x-3">
              <span v-if="item.note" class="truncate max-w-md">{{ item.note }}</span>
              <span v-if="item.expires_at" class="font-mono">{{ locale === 'zh' ? '到期:' : 'Exp:' }} {{ formatTime(item.expires_at) }}</span>
            </div>
          </div>
          <div class="flex items-center gap-1 shrink-0">
            <button
              type="button"
              @click="handleCopyLoot(item.value)"
              class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center"
              :title="locale === 'zh' ? '复制' : 'Copy'"
            >
              <Copy class="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              @click="handleToggleLootStatus(item)"
              class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center"
              :class="item.status === 'used' ? 'text-emerald-400' : ''"
              :title="item.status === 'used' ? (locale === 'zh' ? '标记为未使用' : 'Mark unused') : (locale === 'zh' ? '标记为已使用' : 'Mark used')"
            >
              <CheckCircle2 class="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              @click="handleDeleteLoot(item)"
              class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center hover:!text-rose-400"
              :title="locale === 'zh' ? '删除' : 'Delete'"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>
      <details :open="redeemRules.length > 0" class="mx-3.5 my-3 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] p-3 space-y-2.5">
        <summary class="text-[11px] font-medium text-[var(--tg-text)] cursor-pointer select-none">
          {{ t('logs.autoRedeem') }} ({{ redeemRules.length }})
        </summary>
        <div class="mt-2 grid grid-cols-1 sm:grid-cols-4 gap-2">
          <input v-model="newRedeemForm.name" :placeholder="locale === 'zh' ? '规则名称' : 'Rule name'" class="tg-input h-8 px-2 rounded text-xs" />
          <input v-model="newRedeemForm.value_regex" :placeholder="locale === 'zh' ? '匹配正则（可选）' : 'Regex (optional)'" class="tg-input h-8 px-2 rounded text-xs font-mono" />
          <CustomSelect
            v-model="newRedeemForm.target_workflow_id"
            size="xs"
            :options="[
              { value: '', label: locale === 'zh' ? '选择核销工作流...' : 'Target workflow...' },
              ...availableWfs.map((w) => ({ value: w.id, label: w.name })),
            ]"
          />
          <button type="button" :disabled="!newRedeemForm.target_workflow_id" @click="handleAddRedeemRule" class="tg-accent-btn h-8 px-3 rounded text-xs disabled:opacity-40">
            {{ locale === 'zh' ? '新增规则' : 'Add Rule' }}
          </button>
        </div>
        <div v-if="redeemRules.length" class="divide-y divide-[var(--tg-divider)] rounded border border-[var(--tg-border)] bg-[var(--tg-surface)]">
          <div v-for="r in redeemRules" :key="r.id" class="px-3 py-2 flex items-center justify-between gap-2 text-[11px]">
            <div class="min-w-0 font-mono">
              <span class="font-sans font-medium text-[var(--tg-text)]">{{ r.name }}</span>
              <span v-if="r.value_regex" class="text-[var(--tg-muted)]"> · /{{ r.value_regex }}/</span>
              <span class="text-emerald-400"> → {{ r.target_workflow_id }}</span>
            </div>
            <button type="button" @click="handleDeleteRedeemRule(r.id)" class="text-rose-400 hover:underline text-[11px]">
              {{ locale === 'zh' ? '删' : 'Del' }}
            </button>
          </div>
        </div>
      </details>
    </template>

    <Modal :isOpen="showAddLootModal" @close="showAddLootModal = false" :title="locale === 'zh' ? '手动添加战利品 / 卡密' : 'Add Vault Item'">
      <div class="space-y-3 text-xs">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '卡密 / 兑换码 / 链接' : 'Code / Link / Value' }}</label>
          <textarea v-model="lootDraft.value" rows="2" class="tg-input w-full p-2.5 rounded font-mono text-xs"></textarea>
        </div>
        <div class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '分类' : 'Category' }}</label>
            <CustomSelect
              v-model="lootDraft.category"
              size="sm"
              :options="[
                { value: 'voucher', label: locale === 'zh' ? '卡券/兑换码' : 'Voucher' },
                { value: 'code', label: locale === 'zh' ? '激活码/CDK' : 'Code' },
                { value: 'link', label: locale === 'zh' ? '链接' : 'Link' },
                { value: 'reward', label: locale === 'zh' ? '奖励' : 'Reward' },
                { value: 'other', label: locale === 'zh' ? '其他' : 'Other' },
              ]"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '有效天数 (0=永不过期)' : 'Expires In Days (0=never)' }}</label>
            <input v-model.number="lootDraft.expire_days" type="number" min="0" max="3650" class="tg-input w-full h-9 px-2.5 rounded font-mono text-xs" />
          </div>
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '备注（选填）' : 'Note (Optional)' }}</label>
          <input v-model="lootDraft.note" type="text" class="tg-input w-full h-9 px-2.5 rounded text-xs" />
        </div>
        <div class="flex justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
          <button type="button" @click="showAddLootModal = false" class="tg-btn-secondary h-8 px-3 rounded text-xs">{{ locale === 'zh' ? '取消' : 'Cancel' }}</button>
          <button type="button" :disabled="lootSaving || !lootDraft.value.trim()" @click="handleAddLoot" class="tg-accent-btn h-8 px-3.5 rounded text-xs disabled:opacity-50">{{ locale === 'zh' ? '保存' : 'Save' }}</button>
        </div>
      </div>
    </Modal>
  </div>
</template>
