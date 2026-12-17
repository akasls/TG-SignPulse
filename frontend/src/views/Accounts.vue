<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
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
  CheckCheck,
  Upload,
  Search,
  CheckSquare,
  Tag,
  Globe,
  AlertTriangle,
  SlidersHorizontal,
  ShieldCheck,
} from 'lucide-vue-next'
import {
  listAccounts,
  deleteAccount,
  checkAccountsStatus,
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
import AddAccountModal from '../components/accounts/AddAccountModal.vue'
import EditAccountModal from '../components/accounts/EditAccountModal.vue'
import AccountManageModals from '../components/accounts/AccountManageModals.vue'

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
  const token = getAuthToken()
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
const addMenuRef = ref<HTMLElement | null>(null)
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
  const token = getAuthToken()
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
  const token = getAuthToken()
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

const errorAccountsCount = computed(() => accounts.value.filter((acc) => acc.status === 'error').length)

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

// Session String Import Modal (Export intentionally disabled for account security)
const showImportModal = ref(false)
const importLoading = ref(false)
const importForm = ref({
  account_name: '',
  session_string: '',
  remark: '',
  proxy: '',
  overwrite: false,
})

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
  const token = getAuthToken()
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

const NO_AVATAR_CACHE_KEY = 'tg-no-avatar-cache'

const getNoAvatarCache = (): Set<string> => {
  try {
    const raw = sessionStorage.getItem(NO_AVATAR_CACHE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return new Set(Array.isArray(parsed) ? parsed : [])
  } catch {
    return new Set()
  }
}

const markNoAvatar = (accountName: string) => {
  try {
    const set = getNoAvatarCache()
    set.add(accountName)
    sessionStorage.setItem(NO_AVATAR_CACHE_KEY, JSON.stringify([...set]))
  } catch {}
}

const loadAvatar = async (acc: any, signal?: AbortSignal) => {
  if (getNoAvatarCache().has(acc.name)) {
    acc.avatarLoaded = true
    return
  }
  const token = getAuthToken()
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
    } else if (res.status === 204) {
      markNoAvatar(acc.name)
    }
  } catch {
    // Keep initials fallback
  }
  acc.avatarLoaded = true
}

const handleOutsideMenuClick = (e: MouseEvent) => {
  if (showAddMenu.value && addMenuRef.value && !addMenuRef.value.contains(e.target as Node)) {
    showAddMenu.value = false
  }
}

onMounted(() => {
  loadAccounts()
  document.addEventListener('click', handleOutsideMenuClick)
})

onUnmounted(() => {
  document.removeEventListener('click', handleOutsideMenuClick)
  revokeAvatarUrls()
})

const handleDelete = async (name: string) => {
  if (!(await ask({ message: `${t('accounts.deleteConfirm')} ${name} ?`, danger: true }))) return
  const token = getAuthToken()
  try {
    await deleteAccount(token, name)
    toast.success(locale.value === 'zh' ? `已删除账号 ${name}` : `Deleted ${name}`)
    await loadAccounts()
  } catch (e: any) {
    toast.error(e.message || t('accounts.deleteFailed'))
  }
}

const handleCheck = async (name: string) => {
  const token = getAuthToken()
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
  const token = getAuthToken()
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
  const token = getAuthToken()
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

const goLogs = (name: string) => {
  router.push({ name: 'logs', query: { account: name } })
}

const goTasks = (name: string) => {
  router.push({ name: 'tasks', query: { account: name } })
}
</script>

<template>
  <div class="relative max-w-6xl mx-auto">
    <!-- Compact Action Bar (Title lives in Glass Overlay Header) -->
    <div v-if="!pageLoading" class="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 mb-3.5">
      <div class="flex flex-wrap items-center gap-2 text-xs text-[var(--tg-muted)]">
        <span class="font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? `共 ${accounts.length} 个账号` : `${accounts.length} accounts` }}</span>
        <span class="opacity-40">·</span>
        <span class="inline-flex items-center gap-1 text-emerald-400">
          <ShieldCheck class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '仅存本机' : 'Local-only' }}</span>
        </span>
        <button
          v-if="errorAccountsCount > 0"
          type="button"
          @click="statusFilter = statusFilter === 'error' ? 'all' : 'error'"
          class="inline-flex items-center gap-1 h-6 px-2 rounded-md text-[11px] font-medium border transition-colors"
          :class="
            statusFilter === 'error'
              ? 'bg-rose-500/20 text-rose-300 border-rose-500/45'
              : 'bg-rose-500/10 text-rose-300 border-rose-500/30 hover:bg-rose-500/15'
          "
        >
          <AlertTriangle class="w-3 h-3 shrink-0" />
          <span>{{ locale === 'zh' ? `仅看异常 (${errorAccountsCount})` : `Errors (${errorAccountsCount})` }}</span>
        </button>
      </div>

      <div class="flex flex-wrap items-center gap-1.5 sm:gap-2">
        <button
          v-if="accounts.length > 0"
          type="button"
          @click="batchSelectMode = !batchSelectMode; if (!batchSelectMode) selectedAccounts = []"
          class="flex-1 sm:flex-none inline-flex items-center justify-center gap-1.5 h-8 px-2.5 sm:px-3 rounded-md text-xs border transition-colors"
          :class="
            batchSelectMode
              ? 'border-blue-500/40 bg-blue-500/15 text-blue-300 font-medium'
              : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[var(--tg-border-strong)]'
          "
        >
          <CheckSquare class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '批量' : 'Batch' }}</span>
        </button>
        <button
          v-if="accounts.length > 0"
          type="button"
          @click="handleBatchCheckAll"
          :disabled="batchChecking"
          class="flex-1 sm:flex-none inline-flex items-center justify-center gap-1.5 h-8 px-2.5 sm:px-3 rounded-md text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[var(--tg-border-strong)] transition-colors disabled:opacity-50"
        >
          <CheckCheck class="w-3.5 h-3.5 text-blue-400" :class="{ 'animate-pulse': batchChecking }" />
          <span>{{ batchChecking ? (locale === 'zh' ? '检测中...' : 'Checking...') : (locale === 'zh' ? '检测状态' : 'Check All') }}</span>
        </button>
        <div ref="addMenuRef" class="relative flex-1 sm:flex-none">
          <button
            type="button"
            @click="showAddMenu = !showAddMenu"
            class="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 h-8 px-3 rounded-md text-xs font-medium tg-accent-btn"
          >
            <Plus class="w-3.5 h-3.5 transition-transform duration-150" :class="{ 'rotate-45': showAddMenu }" />
            <span>{{ locale === 'zh' ? '添加账号' : 'Add Account' }}</span>
          </button>
          <transition enter-active-class="transition duration-150 ease-out" enter-from-class="opacity-0 scale-95" enter-to-class="opacity-100 scale-100" leave-active-class="transition duration-100 ease-in" leave-from-class="opacity-100 scale-100" leave-to-class="opacity-0 scale-95">
            <div v-if="showAddMenu" class="absolute right-0 mt-1.5 w-44 rounded-md tg-glass p-1 z-50 flex flex-col gap-0.5">
              <button type="button" @click="openAddModal('qr')" class="flex items-center gap-2 px-2.5 py-2 rounded text-xs font-medium text-[var(--tg-text)] hover:bg-white/[0.06] transition-colors text-left">
                <QrCode class="w-3.5 h-3.5 text-blue-400" />
                <span>{{ t('accounts.qrLogin') }}</span>
              </button>
              <button type="button" @click="openAddModal('code')" class="flex items-center gap-2 px-2.5 py-2 rounded text-xs font-medium text-[var(--tg-text)] hover:bg-white/[0.06] transition-colors text-left">
                <Phone class="w-3.5 h-3.5 text-blue-400" />
                <span>{{ t('accounts.codeLogin') }}</span>
              </button>
              <button type="button" @click="showAddMenu = false; openImportSessionModal()" class="flex items-center gap-2 px-2.5 py-2 rounded text-xs font-medium text-[var(--tg-text)] hover:bg-white/[0.06] transition-colors text-left">
                <Upload class="w-3.5 h-3.5 text-blue-400" />
                <span>{{ locale === 'zh' ? 'Session 导入' : 'Import Session' }}</span>
              </button>
            </div>
          </transition>
        </div>
      </div>
    </div>

    <!-- Search & Filter Bar -->
    <div v-if="!pageLoading && accounts.length > 0" class="flex flex-col sm:flex-row sm:flex-wrap sm:items-center gap-2 mb-3.5">
      <div class="relative w-full sm:w-56">
        <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
        <input
          v-model="searchQuery"
          :placeholder="locale === 'zh' ? '搜索账号名或备注...' : 'Search account or remark...'"
          class="w-full h-8 pl-8 pr-2.5 rounded-md text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none focus:border-blue-500"
        />
      </div>
      <div class="flex flex-wrap items-center gap-1">
        <button
          v-for="sf in [
            { id: 'all', zh: '全部', en: 'All' },
            { id: 'active', zh: '正常', en: 'Active' },
            { id: 'error', zh: '异常', en: 'Error' },
          ]"
          :key="sf.id"
          type="button"
          @click="statusFilter = sf.id as any"
          class="h-7 px-2.5 rounded-md text-xs border transition-colors"
          :class="
            statusFilter === sf.id
              ? 'bg-blue-500/15 text-blue-300 border-blue-500/35 font-medium'
              : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:text-[var(--tg-text)]'
          "
        >
          {{ locale === 'zh' ? sf.zh : sf.en }}<template v-if="sf.id === 'error' && errorAccountsCount > 0"> ({{ errorAccountsCount }})</template>
        </button>
      </div>
      <div v-if="availableTags.length > 0" class="flex flex-wrap items-center gap-1">
        <button
          type="button"
          @click="tagFilter = ''"
          class="h-7 px-2 rounded-md text-[11px] border transition-colors"
          :class="
            tagFilter === ''
              ? 'bg-blue-500/15 text-blue-300 border-blue-500/35 font-medium'
              : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:text-[var(--tg-text)]'
          "
        >
          {{ locale === 'zh' ? '全部分组' : 'All Tags' }}
        </button>
        <button
          v-for="tg in availableTags"
          :key="tg"
          type="button"
          @click="tagFilter = tagFilter === tg ? '' : tg"
          class="h-7 px-2 rounded-md text-[11px] border transition-colors"
          :class="
            tagFilter === tg
              ? 'bg-blue-500/15 text-blue-300 border-blue-500/35 font-medium'
              : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)] hover:text-[var(--tg-text)]'
          "
        >
          #{{ tg }}
        </button>
      </div>
    </div>

    <!-- Batch Management Strip -->
    <div
      v-if="batchSelectMode && accounts.length > 0"
      class="mb-4 px-3.5 py-2.5 rounded-lg tg-panel flex flex-wrap items-center justify-between gap-2 text-xs"
    >
      <div class="flex items-center gap-3">
        <button type="button" @click="toggleSelectAllAccounts" class="font-medium text-blue-400 hover:underline">
          {{ locale === 'zh' ? `全选可见 (${selectedAccounts.length}/${filteredAccounts.length})` : `Select Visible (${selectedAccounts.length}/${filteredAccounts.length})` }}
        </button>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          :disabled="!selectedAccounts.length"
          @click="showBatchTagModal = true"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-blue-500 disabled:opacity-45"
        >
          <Tag class="w-3.5 h-3.5 text-blue-400" />
          <span>{{ locale === 'zh' ? '批量标签' : 'Batch Tags' }}</span>
        </button>
        <button
          type="button"
          :disabled="!selectedAccounts.length"
          @click="showBatchProxyModal = true"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-blue-500 disabled:opacity-45"
        >
          <Globe class="w-3.5 h-3.5 text-blue-400" />
          <span>{{ locale === 'zh' ? '批量代理' : 'Batch Proxy' }}</span>
        </button>
      </div>
    </div>

    <!-- Page Loading -->
    <div v-if="pageLoading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-blue-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
    </div>

    <!-- Empty State -->
    <div v-else-if="accounts.length === 0" class="flex flex-col items-center justify-center py-14 sm:py-20 text-center">
      <div class="w-12 h-12 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-center justify-center mb-3.5">
        <svg class="w-6 h-6 text-[var(--tg-muted)]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z"/></svg>
      </div>
      <p class="text-sm text-[var(--tg-text)] font-medium mb-1">{{ t('accounts.empty') }}</p>
      <p class="text-xs text-[var(--tg-muted)] max-w-xs">{{ t('accounts.emptyHint') }}</p>
    </div>

    <!-- Empty Search/Filter State -->
    <div v-else-if="filteredAccounts.length === 0" class="flex flex-col items-center justify-center py-12 text-center space-y-2">
      <p class="text-sm text-[var(--tg-text)] font-medium">{{ locale === 'zh' ? '没有匹配的账号' : 'No matching accounts' }}</p>
      <button
        type="button"
        @click="searchQuery = ''; statusFilter = 'all'; tagFilter = ''"
        class="px-3 py-1.5 rounded-md text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-blue-400 hover:border-blue-500 transition-colors"
      >
        {{ locale === 'zh' ? '清除筛选条件' : 'Reset filters' }}
      </button>
    </div>

    <div v-else class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 pb-4">
      <div
        v-for="acc in filteredAccounts" :key="acc.id"
        @click="batchSelectMode ? toggleSelectAccount(acc.name) : undefined"
        class="group relative flex flex-col p-3.5 sm:p-4 rounded-lg tg-panel hover:border-[var(--tg-border-strong)] transition-colors"
        :class="[
          batchSelectMode ? 'cursor-pointer' : '',
          batchSelectMode && selectedAccounts.includes(acc.name) ? 'ring-1 ring-blue-500 border-blue-500/50' : '',
        ]"
      >
        <div class="flex justify-between items-start gap-2 mb-3">
          <div class="flex items-center gap-2.5 min-w-0 flex-1">
            <input
              v-if="batchSelectMode"
              type="checkbox"
              :checked="selectedAccounts.includes(acc.name)"
              @click.stop
              @change="toggleSelectAccount(acc.name)"
              class="w-3.5 h-3.5 accent-blue-500 shrink-0"
            />
            <div class="w-9 h-9 shrink-0 rounded-md bg-[var(--tg-subtle)] flex items-center justify-center text-xs text-blue-300 font-semibold font-mono border border-[var(--tg-border)] overflow-hidden">
              <img 
                v-if="acc.avatarUrl" 
                :src="acc.avatarUrl" 
                :alt="acc.name"
                class="w-full h-full object-cover"
              />
              <span v-else>{{ acc.name.substring(0, 2) }}</span>
            </div>
            <div class="min-w-0">
              <div class="text-[13px] font-medium text-[var(--tg-text)] truncate" :title="acc.name">{{ acc.name }}</div>
              <div class="text-[11px] text-[var(--tg-muted)] mt-0.5 font-mono truncate" :title="acc.remark || t('accounts.noRemark')">{{ acc.remark || t('accounts.noRemark') }}</div>
            </div>
          </div>
          
          <!-- Status Indicator -->
          <div class="flex items-center gap-1.5 shrink-0">
            <span
              class="text-[10px]"
              :class="
                acc.status === 'active'
                  ? 'text-emerald-400'
                  : acc.status === 'empty'
                    ? 'text-amber-400/80'
                    : 'text-rose-400'
              "
            >
              {{ acc.status === 'active' ? (locale === 'zh' ? '正常' : 'Active') : acc.message }}
            </span>
            <div 
              class="w-1.5 h-1.5 rounded-full"
              :class="{
                'bg-emerald-500 ': acc.status === 'active',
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
                ? 'bg-emerald-500/10 border-emerald-500/20 text-emerald-400'
                : 'bg-amber-500/10 border-amber-500/20 text-amber-300'
            "
          >
            {{ locale === 'zh' ? `7日 ${diagnosticsMap[acc.name].success_rate}%` : `7d ${diagnosticsMap[acc.name].success_rate}%` }}
          </span>
          <span
            v-if="diagnosticsMap[acc.name].has_proxy"
            :title="diagnosticsMap[acc.name].proxy_label"
            class="px-2 py-0.5 rounded-md bg-blue-500/15 text-blue-300 truncate max-w-[140px]"
          >
            {{ diagnosticsMap[acc.name].proxy_label || 'Proxy' }}
          </span>
          <span
            v-if="diagnosticsMap[acc.name].warnings?.length"
            :title="diagnosticsMap[acc.name].warnings.join(' · ')"
            class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-amber-500/12 text-amber-300 font-sans"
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
            @click.stop="tagFilter = tagFilter === tg ? '' : tg"
            class="px-2 py-0.5 rounded-full text-[10px] font-medium bg-blue-500/15 text-blue-300 hover:opacity-85 transition-opacity"
          >
            #{{ tg }}
          </button>
        </div>

        <!-- Actions (2-row balanced layout: 4 primary + compact tools bar) -->
        <div @click.stop class="mt-auto pt-3 border-t border-[var(--tg-border)] space-y-2">
          <div class="grid grid-cols-3 gap-1.5">
            <button @click="handleCheck(acc.name)" :disabled="checkingAccount === acc.name" class="flex items-center justify-center gap-1 py-1.5 text-[var(--tg-text)] hover:text-blue-400 bg-[var(--tg-subtle)]/65 hover:bg-[var(--tg-subtle)] rounded-md transition-colors disabled:opacity-50" :title="t('accounts.checkStatus')">
              <svg v-if="checkingAccount === acc.name" class="animate-spin w-3.5 h-3.5" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
              <Play v-else class="w-3.5 h-3.5" />
              <span class="text-[11px] font-medium">{{ t('accounts.check') }}</span>
            </button>
            <button @click="goTasks(acc.name)" class="flex items-center justify-center gap-1 py-1.5 text-[var(--tg-text)] hover:text-blue-400 bg-[var(--tg-subtle)]/65 hover:bg-[var(--tg-subtle)] rounded-md transition-colors" :title="t('accounts.viewTasks')">
              <Zap class="w-3.5 h-3.5" />
              <span class="text-[11px] font-medium">{{ t('accounts.tasks') }}</span>
            </button>
            <button @click="goLogs(acc.name)" class="flex items-center justify-center gap-1 py-1.5 text-[var(--tg-text)] hover:text-blue-400 bg-[var(--tg-subtle)]/65 hover:bg-[var(--tg-subtle)] rounded-md transition-colors" :title="t('accounts.viewLogs')">
              <FileText class="w-3.5 h-3.5" />
              <span class="text-[11px] font-medium">{{ t('accounts.logs') }}</span>
            </button>
          </div>
          <div class="flex items-center justify-between gap-1.5 pt-0.5">
            <div class="flex items-center gap-1">
              <button @click="openVarsModal(acc)" class="inline-flex items-center gap-1 px-2 py-1 text-[11px] text-[var(--tg-muted)] hover:text-blue-400 hover:bg-[var(--tg-subtle)] rounded transition-colors" :title="locale === 'zh' ? '配置账号自定义变量 ({var.键名})' : 'Account Custom Variables'">
                <SlidersHorizontal class="w-3 h-3" />
                <span>{{ locale === 'zh' ? '变量' : 'Vars' }}{{ Object.keys(acc.raw?.vars || {}).length > 0 ? ` (${Object.keys(acc.raw?.vars || {}).length})` : '' }}</span>
              </button>
            </div>
            <div class="flex items-center gap-0.5">
              <button @click="openEdit(acc.raw)" class="p-1.5 text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] rounded transition-colors" :title="t('accounts.edit')" :aria-label="t('accounts.edit')">
                <Edit2 class="w-3.5 h-3.5" />
              </button>
              <button @click="handleDelete(acc.name)" class="p-1.5 text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/10 rounded transition-colors" :title="t('accounts.deleteBtn')" :aria-label="t('accounts.deleteBtn')">
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Management Modals -->
    <AccountManageModals
      :selectedCount="selectedAccounts.length"
      :importForm="importForm"
      :importLoading="importLoading"
      :batchTagLoading="batchTagLoading"
      :batchProxyLoading="batchProxyLoading"
      :varsTargetAccount="varsTargetAccount"
      :varsRows="varsRows"
      :varsSaving="varsSaving"
      v-model:showImportModal="showImportModal"
      v-model:showBatchTagModal="showBatchTagModal"
      v-model:batchTagMode="batchTagMode"
      v-model:batchTagInput="batchTagInput"
      v-model:showBatchProxyModal="showBatchProxyModal"
      v-model:batchProxyInput="batchProxyInput"
      v-model:showVarsModal="showVarsModal"
      @import-session="handleImportSession"
      @apply-batch-tags="handleApplyBatchTags"
      @apply-batch-proxy="handleApplyBatchProxy"
      @add-var-row="addVarRow"
      @remove-var-row="removeVarRow"
      @save-account-vars="handleSaveAccountVars"
    />

    <!-- Modals -->
    <AddAccountModal :isOpen="showAddModal" :initialMethod="initialMethod" :initialAccountName="initialAccountName" @close="showAddModal = false" @success="loadAccounts" />
    <EditAccountModal :isOpen="showEditModal" :account="editingAccount" @close="showEditModal = false" @success="loadAccounts" @relogin="handleRelogin" />
  </div>
</template>
