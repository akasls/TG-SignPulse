<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import {
  Play,
  FileText,
  Edit2,
  Trash2,
  Plus,
  QrCode,
  Phone,
  Zap,
  MessageSquare,
  KeyRound,
  Copy,
  CheckCheck,
  Upload,
  Search,
  CheckSquare,
  Tag,
  Globe,
  AlertTriangle,
  SlidersHorizontal,
} from 'lucide-vue-next'
import {
  listAccounts,
  deleteAccount,
  checkAccountsStatus,
  exportAccountSessionString,
  importAccountSessionString,
  batchUpdateAccountTags,
  batchUpdateAccountProxy,
  getAccountsDiagnostics,
  updateAccountVars,
  type AccountDiagnosticItem,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import Modal from '../components/Modal.vue'
import AddAccountModal from '../components/accounts/AddAccountModal.vue'
import EditAccountModal from '../components/accounts/EditAccountModal.vue'

const router = useRouter()
const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const accounts = ref<any[]>([])
const pageLoading = ref(true)
const showAddModal = ref(false)
const showEditModal = ref(false)
const showVarsModal = ref(false)
const varsTargetAccount = ref('')
const varsRows = ref<Array<{ key: string; value: string }>>([])
const varsSaving = ref(false)

const openVarsModal = (acc: any) => {
  varsTargetAccount.value = acc.name
  const raw = (acc.raw?.vars || acc.vars || {}) as Record<string, string>
  const entries = Object.entries(raw).map(([key, value]) => ({ key, value: String(value ?? '') }))
  varsRows.value = entries.length ? entries : [{ key: '', value: '' }]
  showVarsModal.value = true
}

const addVarRow = () => {
  if (varsRows.value.length >= 30) return
  varsRows.value.push({ key: '', value: '' })
}

const removeVarRow = (idx: number) => {
  varsRows.value.splice(idx, 1)
  if (!varsRows.value.length) varsRows.value.push({ key: '', value: '' })
}

const handleSaveAccountVars = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !varsTargetAccount.value || varsSaving.value) return
  const payload: Record<string, string> = {}
  for (const row of varsRows.value) {
    const k = row.key.trim()
    if (!k) continue
    if (!/^[a-zA-Z_][a-zA-Z0-9_]{0,31}$/.test(k)) {
      toast.error(locale.value === 'zh' ? `变量名「${k}」仅支持字母、数字与下划线` : `Invalid variable key: ${k}`)
      return
    }
    payload[k] = row.value.trim()
  }
  varsSaving.value = true
  try {
    await updateAccountVars(token, varsTargetAccount.value, payload)
    toast.success(locale.value === 'zh' ? '账号自定义变量已保存' : 'Account variables saved')
    showVarsModal.value = false
    await loadAccounts()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '保存失败' : 'Save failed'))
  } finally {
    varsSaving.value = false
  }
}
const showAddMenu = ref(false)
const initialMethod = ref<'code' | 'qr'>('code')
const initialAccountName = ref('')
const editingAccount = ref<any>(null)

const checkingAccount = ref('')
const batchChecking = ref(false)
const searchQuery = ref('')
const statusFilter = ref<'all' | 'active' | 'error'>('all')
const tagFilter = ref<string>('')
const diagnosticsMap = ref<Record<string, AccountDiagnosticItem>>({})

// Multi-select batch management (Tags & Proxy)
const batchSelectMode = ref(false)
const selectedAccounts = ref<string[]>([])
const showBatchTagModal = ref(false)
const batchTagInput = ref('')
const batchTagMode = ref<'add' | 'set' | 'remove'>('add')
const batchTagLoading = ref(false)

const showBatchProxyModal = ref(false)
const batchProxyInput = ref('')
const batchProxyLoading = ref(false)

const toggleSelectAccount = (name: string) => {
  if (selectedAccounts.value.includes(name)) {
    selectedAccounts.value = selectedAccounts.value.filter((x) => x !== name)
  } else {
    selectedAccounts.value = [...selectedAccounts.value, name]
  }
}

const toggleSelectAllAccounts = () => {
  const vis = filteredAccounts.value.map((a) => a.name)
  if (vis.length > 0 && vis.every((n) => selectedAccounts.value.includes(n))) {
    selectedAccounts.value = selectedAccounts.value.filter((n) => !vis.includes(n))
  } else {
    selectedAccounts.value = Array.from(new Set([...selectedAccounts.value, ...vis]))
  }
}

const handleApplyBatchTags = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !selectedAccounts.value.length || batchTagLoading.value) return
  const tags = batchTagInput.value
    .split(/[,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  if (!tags.length && batchTagMode.value !== 'set') {
    toast.error(locale.value === 'zh' ? '请至少输入一个标签名' : 'Enter at least one tag')
    return
  }
  batchTagLoading.value = true
  try {
    const res = await batchUpdateAccountTags(token, {
      account_names: selectedAccounts.value,
      tags,
      mode: batchTagMode.value,
    })
    toast.success(
      locale.value === 'zh'
        ? `已批量更新 ${res.updated} 个账号分组标签`
        : `Updated tags on ${res.updated} account(s)`
    )
    showBatchTagModal.value = false
    batchTagInput.value = ''
    await loadAccounts()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '批量更新标签失败' : 'Failed to update tags'))
  } finally {
    batchTagLoading.value = false
  }
}

const handleApplyBatchProxy = async (clearProxy = false) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || !selectedAccounts.value.length || batchProxyLoading.value) return
  const proxyVal = clearProxy ? null : batchProxyInput.value.trim() || null
  if (!clearProxy && !proxyVal) {
    toast.error(locale.value === 'zh' ? '请填写代理地址或点击清除代理' : 'Enter a proxy URL or clear it')
    return
  }
  batchProxyLoading.value = true
  try {
    const res = await batchUpdateAccountProxy(token, {
      account_names: selectedAccounts.value,
      proxy: proxyVal,
    })
    toast.success(
      locale.value === 'zh'
        ? clearProxy
          ? `已清除 ${res.updated} 个账号的独立代理`
          : `已为 ${res.updated} 个账号批量设置代理`
        : clearProxy
          ? `Cleared proxy on ${res.updated} account(s)`
          : `Updated proxy on ${res.updated} account(s)`
    )
    showBatchProxyModal.value = false
    batchProxyInput.value = ''
    await loadAccounts()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '批量设置代理失败' : 'Failed to update proxy'))
  } finally {
    batchProxyLoading.value = false
  }
}

const availableTags = computed(() => {
  const set = new Set<string>()
  for (const acc of accounts.value) {
    for (const tag of acc.tags || []) {
      set.add(tag)
    }
  }
  return Array.from(set).sort()
})

const filteredAccounts = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return accounts.value.filter((acc) => {
    if (statusFilter.value === 'active' && acc.status !== 'active') return false
    if (statusFilter.value === 'error' && acc.status !== 'error') return false
    if (tagFilter.value && !(acc.tags || []).includes(tagFilter.value)) return false
    if (!q) return true
    return (
      String(acc.name || '').toLowerCase().includes(q) ||
      String(acc.remark || '').toLowerCase().includes(q) ||
      String(acc.raw?.proxy || '').toLowerCase().includes(q) ||
      (acc.tags || []).some((tg: string) => tg.toLowerCase().includes(q))
    )
  })
})

// Session String Import / Export Modals
const showImportModal = ref(false)
const importLoading = ref(false)
const importForm = ref({
  account_name: '',
  session_string: '',
  remark: '',
  proxy: '',
  overwrite: false,
})

const showExportModal = ref(false)
const exportedSession = ref<{ account_name: string; session_string: string } | null>(null)

let avatarAbortController: AbortController | null = null

const revokeAvatarUrls = () => {
  if (avatarAbortController) {
    avatarAbortController.abort()
    avatarAbortController = null
  }
  for (const acc of accounts.value) {
    if (acc.avatarUrl) {
      URL.revokeObjectURL(acc.avatarUrl)
      acc.avatarUrl = ''
    }
  }
}

const loadAccounts = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return

  try {
    const [res, diagRes] = await Promise.all([
      listAccounts(token),
      getAccountsDiagnostics(token).catch(() => ({})),
    ])
    diagnosticsMap.value = diagRes || {}
    revokeAvatarUrls()
    avatarAbortController = new AbortController()
    const signal = avatarAbortController.signal
    accounts.value = res.accounts.map((acc) => {
      let uiStatus = 'active'
      let message = ''

      if (acc.needs_relogin || acc.status === 'invalid') {
        uiStatus = 'error'
        message = t('accounts.loginExpired')
      } else if (acc.status === 'error') {
        uiStatus = 'error'
        message = acc.status_message || ''
      } else if (acc.status === 'checking') {
        uiStatus = 'empty'
        message = t('accounts.checking')
      } else if (acc.status_message?.includes('流量') || acc.status_message?.includes('额度')) {
        uiStatus = 'empty'
        message = acc.status_message
      }

      return {
        id: acc.name,
        name: acc.name,
        remark: acc.remark,
        tags: Array.isArray(acc.tags) ? acc.tags : [],
        status: uiStatus,
        message,
        avatarUrl: '',
        avatarLoaded: false,
        raw: acc,
      }
    })
    for (const acc of accounts.value) {
      loadAvatar(acc, signal)
    }
  } catch (e) {
    console.error('Failed to fetch accounts', e)
  } finally {
    pageLoading.value = false
  }
}

const loadAvatar = async (acc: any, signal?: AbortSignal) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const res = await fetch(`/api/accounts/${encodeURIComponent(acc.name)}/avatar`, {
      headers: { Authorization: `Bearer ${token}` },
      signal,
    })
    if (res.status === 200) {
      const blob = await res.blob()
      if (!signal?.aborted && blob.size > 0) {
        acc.avatarUrl = URL.createObjectURL(blob)
      }
    }
  } catch {
    // Keep initials fallback
  }
  acc.avatarLoaded = true
}

onMounted(() => {
  loadAccounts()
})

onUnmounted(() => {
  revokeAvatarUrls()
})

const handleDelete = async (name: string) => {
  if (!(await ask({ message: `${t('accounts.deleteConfirm')} ${name} ?`, danger: true }))) return
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    await deleteAccount(token, name)
    toast.success(locale.value === 'zh' ? `已删除账号 ${name}` : `Deleted ${name}`)
    await loadAccounts()
  } catch (e: any) {
    toast.error(e.message || t('accounts.deleteFailed'))
  }
}

const handleCheck = async (name: string) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  checkingAccount.value = name
  try {
    const res = await checkAccountsStatus(token, { account_names: [name] })
    await loadAccounts()
    const result = res.results?.[0]
    if (result) {
      if (result.ok) {
        toast.success(`${name}: ${t('accounts.checkOk')}`)
      } else {
        toast.error(`${name}: ${result.message || t('accounts.loginExpired')}`)
      }
    }
  } catch (e: any) {
    toast.error(e.message || t('accounts.checkFailed'))
  } finally {
    checkingAccount.value = ''
  }
}

const handleBatchCheckAll = async () => {
  if (accounts.value.length === 0 || batchChecking.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  batchChecking.value = true
  try {
    const res = await checkAccountsStatus(token, {
      account_names: accounts.value.map((a) => a.name),
    })
    await loadAccounts()
    const total = res.results?.length || 0
    const okCount = (res.results || []).filter((r) => r.ok).length
    const failCount = total - okCount
    if (failCount === 0) {
      toast.success(
        locale.value === 'zh'
          ? `批量检测完成：全部 ${okCount}/${total} 个账号正常`
          : `All ${okCount}/${total} accounts healthy`
      )
    } else {
      toast.error(
        locale.value === 'zh'
          ? `批量检测完成：正常 ${okCount}，异常 ${failCount}`
          : `Checked: ${okCount} OK, ${failCount} failed`
      )
    }
  } catch (e: any) {
    toast.error(e.message || t('accounts.checkFailed'))
  } finally {
    batchChecking.value = false
  }
}

const handleExportSession = async (name: string) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  try {
    const res = await exportAccountSessionString(token, name)
    exportedSession.value = res
    showExportModal.value = true
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '导出 Session 失败' : 'Failed to export session'))
  }
}

const copyExportedSession = async () => {
  if (!exportedSession.value?.session_string) return
  try {
    await navigator.clipboard.writeText(exportedSession.value.session_string)
    toast.success(locale.value === 'zh' ? '已复制 Session String' : 'Copied Session String')
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败，请手动选中复制' : 'Copy failed')
  }
}

const openImportSessionModal = () => {
  showAddMenu.value = false
  importForm.value = {
    account_name: '',
    session_string: '',
    remark: '',
    proxy: '',
    overwrite: false,
  }
  showImportModal.value = true
}

const handleImportSession = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  if (!importForm.value.account_name.trim() || !importForm.value.session_string.trim()) {
    toast.error(locale.value === 'zh' ? '请填写账号名称与 Session String' : 'Account name and Session String are required')
    return
  }
  importLoading.value = true
  try {
    await importAccountSessionString(token, {
      account_name: importForm.value.account_name.trim(),
      session_string: importForm.value.session_string.trim(),
      remark: importForm.value.remark.trim() || null,
      proxy: importForm.value.proxy.trim() || null,
      overwrite: importForm.value.overwrite,
    })
    toast.success(locale.value === 'zh' ? '账号导入成功' : 'Account imported')
    showImportModal.value = false
    await loadAccounts()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '导入失败' : 'Import failed'))
  } finally {
    importLoading.value = false
  }
}

const openEdit = (acc: any) => {
  editingAccount.value = acc
  showEditModal.value = true
}

const handleRelogin = (name: string) => {
  showEditModal.value = false
  setTimeout(() => {
    initialAccountName.value = name
    initialMethod.value = 'code'
    showAddModal.value = true
  }, 300)
}

const openAddModal = (method: 'code' | 'qr') => {
  initialAccountName.value = ''
  initialMethod.value = method
  showAddMenu.value = false
  showAddModal.value = true
}

const goChat = (name: string) => {
  router.push({ name: 'chat', query: { account: name } })
}

const goLogs = (name: string) => {
  router.push({ name: 'logs', query: { account: name } })
}

const goTasks = (name: string) => {
  router.push({ name: 'tasks', query: { account: name } })
}
</script>

<template>
  <div class="relative min-h-[80vh]">
    <!-- Top Compact Toolbar -->
    <div v-if="!pageLoading" class="flex flex-wrap items-center justify-between gap-2 mb-4">
      <div class="flex flex-wrap items-center gap-2 flex-1 min-w-[200px]">
        <div v-if="accounts.length > 0" class="relative flex-1 min-w-[160px] max-w-xs">
          <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            v-model="searchQuery"
            :placeholder="locale === 'zh' ? '搜索账号名或备注...' : 'Search account or remark...'"
            class="w-full h-9 pl-8 pr-3 rounded-full text-xs border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
          />
        </div>
        <div v-if="accounts.length > 0" class="flex items-center gap-1">
          <button
            v-for="sf in [
              { id: 'all', zh: '全部', en: 'All' },
              { id: 'active', zh: '正常', en: 'Active' },
              { id: 'error', zh: '异常', en: 'Error' },
            ]"
            :key="sf.id"
            type="button"
            @click="statusFilter = sf.id as any"
            class="px-3 py-1 rounded-full text-xs transition-colors"
            :class="
              statusFilter === sf.id
                ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] font-medium'
                : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border border-[var(--tg-border)] hover:text-[var(--tg-text)]'
            "
          >
            {{ locale === 'zh' ? sf.zh : sf.en }}
          </button>
        </div>
        <div v-if="availableTags.length > 0" class="flex flex-wrap items-center gap-1">
          <button
            type="button"
            @click="tagFilter = ''"
            class="px-2.5 py-1 rounded-full text-[11px] transition-colors"
            :class="
              tagFilter === ''
                ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] font-medium'
                : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border border-[var(--tg-border)] hover:text-[var(--tg-text)]'
            "
          >
            {{ locale === 'zh' ? '全部分组' : 'All Tags' }}
          </button>
          <button
            v-for="tg in availableTags"
            :key="tg"
            type="button"
            @click="tagFilter = tagFilter === tg ? '' : tg"
            class="px-2.5 py-1 rounded-full text-[11px] transition-colors"
            :class="
              tagFilter === tg
                ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] font-medium'
                : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border border-[var(--tg-border)] hover:text-[var(--tg-text)]'
            "
          >
            #{{ tg }}
          </button>
        </div>
        <div class="text-xs font-mono text-[var(--tg-muted)]">
          {{ locale === 'zh' ? `${filteredAccounts.length}/${accounts.length}` : `${filteredAccounts.length}/${accounts.length}` }}
        </div>
      </div>
      <div class="flex items-center gap-2">
        <button
          v-if="accounts.length > 0"
          type="button"
          @click="batchSelectMode = !batchSelectMode; if (!batchSelectMode) selectedAccounts = []"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs border transition-colors"
          :class="
            batchSelectMode
              ? 'border-[#0088cc] bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] font-medium'
              : 'border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc]'
          "
        >
          <CheckSquare class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '批量分组/代理' : 'Batch Manage' }}</span>
        </button>
        <button
          v-if="accounts.length > 0"
          type="button"
          @click="handleBatchCheckAll"
          :disabled="batchChecking"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors disabled:opacity-50"
        >
          <CheckCheck class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" :class="{ 'animate-pulse': batchChecking }" />
          <span>{{ batchChecking ? (locale === 'zh' ? '检测中...' : 'Checking...') : (locale === 'zh' ? '一键检测全部' : 'Check All') }}</span>
        </button>
        <button
          type="button"
          @click="openImportSessionModal"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-surface)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
        >
          <Upload class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '导入 Session' : 'Import Session' }}</span>
        </button>
        <div class="relative">
          <button
            type="button"
            @click="showAddMenu = !showAddMenu"
            class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-medium tg-accent-btn"
          >
            <Plus class="w-3.5 h-3.5 transition-transform duration-150" :class="{ 'rotate-45': showAddMenu }" />
            <span>{{ locale === 'zh' ? '添加账号' : 'Add Account' }}</span>
          </button>
          <transition enter-active-class="transition duration-150 ease-out" enter-from-class="opacity-0 scale-95" enter-to-class="opacity-100 scale-100" leave-active-class="transition duration-100 ease-in" leave-from-class="opacity-100 scale-100" leave-to-class="opacity-0 scale-95">
            <div v-if="showAddMenu" class="absolute right-0 mt-2 w-48 rounded-2xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl p-1.5 z-50 flex flex-col gap-1">
              <button type="button" @click="openAddModal('qr')" class="flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors text-left">
                <QrCode class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
                <span>{{ t('accounts.qrLogin') }}</span>
              </button>
              <button type="button" @click="openAddModal('code')" class="flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors text-left">
                <Phone class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
                <span>{{ t('accounts.codeLogin') }}</span>
              </button>
              <button type="button" @click="showAddMenu = false; openImportSessionModal()" class="flex items-center gap-2.5 px-3 py-2 rounded-xl text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors text-left">
                <Upload class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
                <span>{{ locale === 'zh' ? 'Session String 导入' : 'Import Session String' }}</span>
              </button>
            </div>
          </transition>
        </div>
      </div>
    </div>

    <!-- Batch Management Strip -->
    <div
      v-if="batchSelectMode && accounts.length > 0"
      class="mb-4 px-3.5 py-2.5 rounded-2xl tg-panel flex flex-wrap items-center justify-between gap-2 text-xs"
    >
      <div class="flex items-center gap-3">
        <button type="button" @click="toggleSelectAllAccounts" class="font-medium text-[#0088cc] dark:text-[#5eb5f7] hover:underline">
          {{ locale === 'zh' ? `全选可见 (${selectedAccounts.length}/${filteredAccounts.length})` : `Select Visible (${selectedAccounts.length}/${filteredAccounts.length})` }}
        </button>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          :disabled="!selectedAccounts.length"
          @click="showBatchTagModal = true"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] disabled:opacity-45"
        >
          <Tag class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
          <span>{{ locale === 'zh' ? '批量标签' : 'Batch Tags' }}</span>
        </button>
        <button
          type="button"
          :disabled="!selectedAccounts.length"
          @click="showBatchProxyModal = true"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-[#0088cc] disabled:opacity-45"
        >
          <Globe class="w-3.5 h-3.5 text-[#0088cc] dark:text-[#5eb5f7]" />
          <span>{{ locale === 'zh' ? '批量代理' : 'Batch Proxy' }}</span>
        </button>
      </div>
    </div>

    <!-- Page Loading -->
    <div v-if="pageLoading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-[#0088cc] dark:text-[#5eb5f7]" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
    </div>

    <!-- Empty State -->
    <div v-else-if="accounts.length === 0" class="flex flex-col items-center justify-center py-20 text-center">
      <div class="w-16 h-16 rounded-2xl tg-panel flex items-center justify-center mb-4">
        <svg class="w-8 h-8 text-[var(--tg-muted)]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z"/></svg>
      </div>
      <p class="text-sm text-[var(--tg-text)] font-medium mb-1">{{ t('accounts.empty') }}</p>
      <p class="text-xs text-[var(--tg-muted)]">{{ t('accounts.emptyHint') }}</p>
    </div>

    <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-4 pb-20">
      <div
        v-for="acc in filteredAccounts" :key="acc.id"
        @click="batchSelectMode ? toggleSelectAccount(acc.name) : undefined"
        class="group relative flex flex-col p-5 rounded-2xl tg-panel hover:border-[#0088cc]/50 dark:hover:border-[#5eb5f7]/50 transition-colors"
        :class="[
          batchSelectMode ? 'cursor-pointer' : '',
          batchSelectMode && selectedAccounts.includes(acc.name) ? 'ring-2 ring-[#0088cc] dark:ring-[#5eb5f7]' : '',
        ]"
      >
        <div class="flex justify-between items-start mb-3">
          <div class="flex items-center gap-3 truncate max-w-[72%]">
            <input
              v-if="batchSelectMode"
              type="checkbox"
              :checked="selectedAccounts.includes(acc.name)"
              @click.stop
              @change="toggleSelectAccount(acc.name)"
              class="w-4 h-4 accent-[#0088cc] dark:accent-[#5eb5f7] shrink-0"
            />
            <div class="w-10 h-10 shrink-0 rounded-full bg-[#e5f3fb] dark:bg-[#233245] flex items-center justify-center text-xs text-[#0077b5] dark:text-[#7dd3fc] font-semibold font-mono border border-[var(--tg-border)] overflow-hidden">
              <img 
                v-if="acc.avatarUrl" 
                :src="acc.avatarUrl" 
                :alt="acc.name"
                class="w-full h-full object-cover"
              />
              <span v-else>{{ acc.name.substring(0, 2) }}</span>
            </div>
            <div class="truncate">
              <div class="text-sm font-medium text-[var(--tg-text)] truncate" :title="acc.name">{{ acc.name }}</div>
              <div class="text-xs text-[var(--tg-muted)] mt-0.5 font-mono truncate" :title="acc.remark || t('accounts.noRemark')">{{ acc.remark || t('accounts.noRemark') }}</div>
            </div>
          </div>
          
          <!-- Status Indicator -->
          <div class="flex items-center gap-1.5 shrink-0">
            <span
              class="text-[10px]"
              :class="
                acc.status === 'active'
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : acc.status === 'empty'
                    ? 'text-amber-600 dark:text-amber-500/70'
                    : 'text-rose-600 dark:text-rose-500'
              "
            >
              {{ acc.status === 'active' ? (locale === 'zh' ? '正常' : 'Active') : acc.message }}
            </span>
            <div 
              class="w-1.5 h-1.5 rounded-full"
              :class="{
                'bg-emerald-500 shadow-[0_0_8px_rgba(16,185,129,0.4)]': acc.status === 'active',
                'bg-amber-500/60': acc.status === 'empty',
                'bg-rose-500': acc.status === 'error'
              }"
            ></div>
          </div>
        </div>

        <!-- Account Diagnostics Metrics Strip -->
        <div
          v-if="diagnosticsMap[acc.name]"
          class="flex flex-wrap items-center gap-1.5 mb-3 text-[10px] font-mono"
        >
          <span class="px-2 py-0.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
            {{ locale === 'zh' ? `任务 ${diagnosticsMap[acc.name].bound_workflows}` : `Tasks ${diagnosticsMap[acc.name].bound_workflows}` }}
          </span>
          <span
            v-if="diagnosticsMap[acc.name].success_rate !== null"
            class="px-2 py-0.5 rounded-md border"
            :class="
              (diagnosticsMap[acc.name].success_rate ?? 0) >= 80
                ? 'bg-emerald-500/10 border-emerald-500/20 text-emerald-700 dark:text-emerald-400'
                : 'bg-amber-500/10 border-amber-500/20 text-amber-700 dark:text-amber-300'
            "
          >
            {{ locale === 'zh' ? `7日 ${diagnosticsMap[acc.name].success_rate}%` : `7d ${diagnosticsMap[acc.name].success_rate}%` }}
          </span>
          <span
            v-if="diagnosticsMap[acc.name].has_proxy"
            :title="diagnosticsMap[acc.name].proxy_label"
            class="px-2 py-0.5 rounded-md bg-[#e5f3fb]/70 dark:bg-[#2b5278]/50 text-[#0077b5] dark:text-[#7dd3fc] truncate max-w-[140px]"
          >
            {{ diagnosticsMap[acc.name].proxy_label || 'Proxy' }}
          </span>
          <span
            v-if="diagnosticsMap[acc.name].warnings?.length"
            :title="diagnosticsMap[acc.name].warnings.join(' · ')"
            class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-amber-500/12 text-amber-700 dark:text-amber-300 font-sans"
          >
            <AlertTriangle class="w-2.5 h-2.5 shrink-0" />
            <span class="truncate max-w-[110px]">{{ diagnosticsMap[acc.name].warnings[0] }}</span>
          </span>
        </div>

        <!-- Account Tags Strip -->
        <div v-if="acc.tags && acc.tags.length > 0" class="flex flex-wrap gap-1 mb-3">
          <button
            v-for="tg in acc.tags"
            :key="tg"
            type="button"
            @click="tagFilter = tagFilter === tg ? '' : tg"
            class="px-2 py-0.5 rounded-full text-[10px] font-medium bg-[#e5f3fb]/80 dark:bg-[#2b5278]/60 text-[#0077b5] dark:text-[#7dd3fc] hover:opacity-85 transition-opacity"
          >
            #{{ tg }}
          </button>
        </div>

        <!-- Actions (2-row balanced layout: 4 primary + compact tools bar) -->
        <div class="mt-auto pt-3 border-t border-[var(--tg-border)] space-y-2">
          <div class="grid grid-cols-4 gap-1">
            <button @click="goChat(acc.name)" class="flex items-center justify-center gap-1 py-1.5 text-[var(--tg-text)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] bg-[var(--tg-subtle)]/65 hover:bg-[var(--tg-subtle)] rounded-xl transition-colors" :title="locale === 'zh' ? '进入网页聊天' : 'Open Web Chat'">
              <MessageSquare class="w-3.5 h-3.5" />
              <span class="text-[11px] font-medium">{{ locale === 'zh' ? '聊天' : 'Chat' }}</span>
            </button>
            <button @click="handleCheck(acc.name)" :disabled="checkingAccount === acc.name" class="flex items-center justify-center gap-1 py-1.5 text-[var(--tg-text)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] bg-[var(--tg-subtle)]/65 hover:bg-[var(--tg-subtle)] rounded-xl transition-colors disabled:opacity-50" :title="t('accounts.checkStatus')">
              <svg v-if="checkingAccount === acc.name" class="animate-spin w-3.5 h-3.5" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
              <Play v-else class="w-3.5 h-3.5" />
              <span class="text-[11px] font-medium">{{ t('accounts.check') }}</span>
            </button>
            <button @click="goTasks(acc.name)" class="flex items-center justify-center gap-1 py-1.5 text-[var(--tg-text)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] bg-[var(--tg-subtle)]/65 hover:bg-[var(--tg-subtle)] rounded-xl transition-colors" :title="t('accounts.viewTasks')">
              <Zap class="w-3.5 h-3.5" />
              <span class="text-[11px] font-medium">{{ t('accounts.tasks') }}</span>
            </button>
            <button @click="goLogs(acc.name)" class="flex items-center justify-center gap-1 py-1.5 text-[var(--tg-text)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] bg-[var(--tg-subtle)]/65 hover:bg-[var(--tg-subtle)] rounded-xl transition-colors" :title="t('accounts.viewLogs')">
              <FileText class="w-3.5 h-3.5" />
              <span class="text-[11px] font-medium">{{ t('accounts.logs') }}</span>
            </button>
          </div>
          <div class="flex items-center justify-between gap-1.5 pt-0.5">
            <div class="flex items-center gap-1">
              <button @click="openVarsModal(acc)" class="inline-flex items-center gap-1 px-2 py-1 text-[11px] text-[var(--tg-muted)] hover:text-[#0088cc] dark:hover:text-[#5eb5f7] hover:bg-[var(--tg-subtle)] rounded-lg transition-colors" :title="locale === 'zh' ? '配置账号自定义变量 ({var.键名})' : 'Account Custom Variables'">
                <SlidersHorizontal class="w-3 h-3" />
                <span>{{ locale === 'zh' ? '变量' : 'Vars' }}{{ Object.keys(acc.raw?.vars || {}).length > 0 ? ` (${Object.keys(acc.raw?.vars || {}).length})` : '' }}</span>
              </button>
              <button @click="handleExportSession(acc.name)" class="inline-flex items-center gap-1 px-2 py-1 text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] rounded-lg transition-colors" :title="locale === 'zh' ? '导出 Session String' : 'Export Session'">
                <KeyRound class="w-3 h-3" />
                <span>Session</span>
              </button>
            </div>
            <div class="flex items-center gap-0.5">
              <button @click="openEdit(acc.raw)" class="p-1.5 text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] rounded-lg transition-colors" :title="t('accounts.edit')" :aria-label="t('accounts.edit')">
                <Edit2 class="w-3.5 h-3.5" />
              </button>
              <button @click="handleDelete(acc.name)" class="p-1.5 text-[var(--tg-muted)] hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-500/10 rounded-lg transition-colors" :title="t('accounts.deleteBtn')" :aria-label="t('accounts.deleteBtn')">
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Import Session String Modal -->
    <Modal :isOpen="showImportModal" @close="showImportModal = false" :title="locale === 'zh' ? '导入 Session String' : 'Import Session String'">
      <div class="space-y-4">
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '账号名称' : 'Account Name' }}</label>
          <input v-model="importForm.account_name" type="text" placeholder="my_account" class="w-full px-3 py-2 rounded-xl text-sm bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]" />
        </div>
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">Pyrogram Session String</label>
          <textarea v-model="importForm.session_string" rows="4" placeholder="1BQA..." class="w-full px-3 py-2 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc] break-all"></textarea>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div class="space-y-1.5">
            <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '备注（选填）' : 'Remark (Optional)' }}</label>
            <input v-model="importForm.remark" type="text" class="w-full px-3 py-2 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]" />
          </div>
          <div class="space-y-1.5">
            <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '独立代理（选填）' : 'Proxy (Optional)' }}</label>
            <input v-model="importForm.proxy" type="text" placeholder="socks5://127.0.0.1:1080" class="w-full px-3 py-2 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]" />
          </div>
        </div>
        <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer">
          <input type="checkbox" v-model="importForm.overwrite" class="accent-[#0088cc]" />
          <span>{{ locale === 'zh' ? '同名账号已存在时覆盖' : 'Overwrite if account exists' }}</span>
        </label>
      </div>
      <template #footer>
        <button @click="showImportModal = false" class="px-4 py-2 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
        <button @click="handleImportSession" :disabled="importLoading" class="px-4 py-2 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50">
          {{ importLoading ? (locale === 'zh' ? '导入中...' : 'Importing...') : (locale === 'zh' ? '确认导入' : 'Import') }}
        </button>
      </template>
    </Modal>

    <!-- Export Session String Modal -->
    <Modal :isOpen="showExportModal" @close="showExportModal = false" :title="`${exportedSession?.account_name || ''} · Session String`">
      <div v-if="exportedSession" class="space-y-3">
        <p class="text-xs text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '请妥善保管该 Session String，持有它即可直接登录对应 Telegram 账号。' : 'Keep this Session String secret. Anyone with it can access this Telegram account.' }}
        </p>
        <textarea readonly :value="exportedSession.session_string" rows="5" class="w-full p-2.5 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] break-all outline-none"></textarea>
      </div>
      <template #footer>
        <button @click="showExportModal = false" class="px-4 py-2 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.close') }}</button>
        <button @click="copyExportedSession" class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-medium tg-accent-btn">
          <Copy class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '复制' : 'Copy' }}</span>
        </button>
      </template>
    </Modal>

    <!-- Batch Tag Modal -->
    <Modal :isOpen="showBatchTagModal" @close="showBatchTagModal = false" :title="locale === 'zh' ? `批量编辑分组标签（已选 ${selectedAccounts.length} 个）` : `Batch Tags (${selectedAccounts.length})`">
      <div class="space-y-4">
        <div class="grid grid-cols-3 gap-1.5">
          <button
            v-for="m in [
              { id: 'add', zh: '追加标签', en: 'Add' },
              { id: 'set', zh: '覆盖替换', en: 'Replace' },
              { id: 'remove', zh: '移除标签', en: 'Remove' },
            ]"
            :key="m.id"
            type="button"
            @click="batchTagMode = m.id as any"
            class="py-1.5 rounded-xl text-xs border transition-colors"
            :class="
              batchTagMode === m.id
                ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff] border-[#0088cc]/40 font-medium'
                : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
            "
          >
            {{ locale === 'zh' ? m.zh : m.en }}
          </button>
        </div>
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '标签名（逗号或空格分隔，用于任务 @tag:分组 绑定）' : 'Tags (comma or space separated)' }}</label>
          <input
            v-model="batchTagInput"
            type="text"
            placeholder="主号, Emby, 抽奖"
            class="w-full px-3 py-2 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
          />
        </div>
      </div>
      <template #footer>
        <button @click="showBatchTagModal = false" class="px-4 py-2 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
        <button @click="handleApplyBatchTags" :disabled="batchTagLoading" class="px-4 py-2 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50">
          {{ batchTagLoading ? (locale === 'zh' ? '应用中...' : 'Saving...') : (locale === 'zh' ? '确认应用' : 'Apply') }}
        </button>
      </template>
    </Modal>

    <!-- Batch Proxy Modal -->
    <Modal :isOpen="showBatchProxyModal" @close="showBatchProxyModal = false" :title="locale === 'zh' ? `批量配置独立代理（已选 ${selectedAccounts.length} 个）` : `Batch Proxy (${selectedAccounts.length})`">
      <div class="space-y-3">
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '代理地址（socks5 / http / https）' : 'Proxy URL (socks5 / http / https)' }}</label>
          <input
            v-model="batchProxyInput"
            type="text"
            placeholder="socks5://127.0.0.1:1080"
            class="w-full px-3 py-2 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
          />
        </div>
        <p class="text-[11px] text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '可为选中的多个账号统一绑定独立代理，或点击「清除独立代理」恢复使用全局代理。' : 'Assign one proxy to all selected accounts, or clear to fall back to the global proxy.' }}
        </p>
      </div>
      <template #footer>
        <button @click="handleApplyBatchProxy(true)" :disabled="batchProxyLoading" class="px-3 py-2 rounded-xl text-xs text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 disabled:opacity-50">
          {{ locale === 'zh' ? '清除独立代理' : 'Clear Proxy' }}
        </button>
        <button @click="showBatchProxyModal = false" class="px-3 py-2 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
        <button @click="handleApplyBatchProxy(false)" :disabled="batchProxyLoading" class="px-4 py-2 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50">
          {{ batchProxyLoading ? (locale === 'zh' ? '应用中...' : 'Saving...') : (locale === 'zh' ? '应用代理' : 'Apply Proxy') }}
        </button>
      </template>
    </Modal>

    <!-- Per-Account Custom Variables Modal -->
    <Modal
      :isOpen="showVarsModal"
      @close="showVarsModal = false"
      :title="locale === 'zh' ? `账号自定义变量 · ${varsTargetAccount}` : `Account Variables · ${varsTargetAccount}`"
    >
      <div class="space-y-3">
        <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">
          {{ locale === 'zh' ? '配置当前账号专属参数（如 uid、invite_code、wallet）。在工作流任意消息/Webhook/通知模板中填写 {var.键名} 即可自动替换，实现一套流程多号复用。' : 'Set account-specific key/value pairs (e.g. uid, code). Reference them in any workflow template via {var.key}.' }}
        </p>
        <div class="space-y-2 max-h-64 overflow-y-auto custom-scrollbar pr-1">
          <div v-for="(row, idx) in varsRows" :key="idx" class="flex items-center gap-2">
            <input
              v-model="row.key"
              type="text"
              placeholder="uid"
              class="w-32 px-2.5 py-1.5 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
            <input
              v-model="row.value"
              type="text"
              :placeholder="locale === 'zh' ? '对应取值' : 'Value'"
              class="flex-1 min-w-0 px-2.5 py-1.5 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
            <button
              type="button"
              @click="removeVarRow(idx)"
              :aria-label="locale === 'zh' ? '删除变量' : 'Remove variable'"
              class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-rose-500 hover:bg-rose-500/10"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
        <button
          type="button"
          @click="addVarRow"
          class="w-full py-1.5 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[#0088cc] border border-dashed border-[var(--tg-border)] hover:border-[#0088cc] transition-colors"
        >
          + {{ locale === 'zh' ? '添加变量' : 'Add Variable' }}
        </button>
      </div>
      <template #footer>
        <button @click="showVarsModal = false" class="px-3 py-2 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
        <button @click="handleSaveAccountVars" :disabled="varsSaving" class="px-4 py-2 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50">
          {{ varsSaving ? (locale === 'zh' ? '保存中...' : 'Saving...') : t('common.save') }}
        </button>
      </template>
    </Modal>

    <!-- Modals -->
    <AddAccountModal :isOpen="showAddModal" :initialMethod="initialMethod" :initialAccountName="initialAccountName" @close="showAddModal = false" @success="loadAccounts" />
    <EditAccountModal :isOpen="showEditModal" :account="editingAccount" @close="showEditModal = false" @success="loadAccounts" @relogin="handleRelogin" />
  </div>
</template>
