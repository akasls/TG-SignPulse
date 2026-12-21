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
  AlertTriangle,
  SlidersHorizontal,
} from 'lucide-vue-next'
import {
  listAccounts,
  deleteAccount,
  checkAccountsStatus,
  importAccountSessionString,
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
const diagnosticsMap = ref<Record<string, AccountDiagnosticItem>>({})

const errorAccountsCount = computed(() => accounts.value.filter((acc) => acc.status === 'error').length)

const filteredAccounts = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return accounts.value.filter((acc) => {
    if (statusFilter.value === 'active' && acc.status !== 'active') return false
    if (statusFilter.value === 'error' && acc.status !== 'error') return false
    if (!q) return true
    return (
      String(acc.name || '').toLowerCase().includes(q) ||
      String(acc.remark || '').toLowerCase().includes(q) ||
      String(acc.raw?.proxy || '').toLowerCase().includes(q)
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
      let uiStatus: 'active' | 'empty' | 'error' = 'active'
      let statusLabel = locale.value === 'zh' ? '正常' : 'Active'
      let message = ''

      if (acc.needs_relogin || acc.status === 'invalid') {
        uiStatus = 'error'
        statusLabel = t('accounts.loginExpired')
        message = acc.status_message || t('accounts.loginExpired')
      } else if (acc.status === 'error' || acc.status === 'not_found') {
        uiStatus = 'error'
        statusLabel = locale.value === 'zh' ? '异常' : 'Error'
        message = acc.status_message || (locale.value === 'zh' ? '连接或检测异常' : 'Check failed')
      } else if (acc.status === 'checking') {
        if (acc.status_message) {
          uiStatus = 'error'
          statusLabel = locale.value === 'zh' ? '异常' : 'Error'
          message = acc.status_message
        } else {
          uiStatus = 'empty'
          statusLabel = t('accounts.checking')
        }
      } else if (acc.status_message?.includes('流量') || acc.status_message?.includes('额度')) {
        uiStatus = 'empty'
        statusLabel = acc.status_message
        message = acc.status_message
      }

      return {
        id: acc.name,
        name: acc.name,
        remark: acc.remark,
        tags: Array.isArray(acc.tags) ? acc.tags : [],
        status: uiStatus,
        statusLabel,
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

const applyCheckResultsToList = (results?: Array<{ account_name: string; ok: boolean; status?: string; message?: string; needs_relogin?: boolean }>) => {
  if (!Array.isArray(results) || results.length === 0) return
  const byName = new Map(results.map((r) => [r.account_name, r]))
  for (const acc of accounts.value) {
    const r = byName.get(acc.name)
    if (!r) continue
    if (r.ok) {
      acc.status = 'active'
      acc.statusLabel = locale.value === 'zh' ? '正常' : 'Active'
      acc.message = ''
      if (acc.raw) {
        acc.raw.status = 'connected'
        acc.raw.status_message = ''
        acc.raw.needs_relogin = false
      }
    } else {
      acc.status = 'error'
      acc.statusLabel = r.needs_relogin || r.status === 'invalid'
        ? t('accounts.loginExpired')
        : (locale.value === 'zh' ? '异常' : 'Error')
      acc.message = r.message || acc.statusLabel
      if (acc.raw) {
        acc.raw.status = r.status || 'error'
        acc.raw.status_message = acc.message
        acc.raw.needs_relogin = Boolean(r.needs_relogin)
      }
    }
  }
}

const handleCheck = async (name: string) => {
  const token = getAuthToken()
  checkingAccount.value = name
  try {
    const res = await checkAccountsStatus(token, { account_names: [name] })
    await loadAccounts()
    applyCheckResultsToList(res.results)
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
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
    applyCheckResultsToList(res.results)
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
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
  <div class="relative w-full space-y-3.5">
    <!-- Single Integrated Toolbar: Search + Filters (left) + Account Actions (right) -->
    <div
      v-if="!pageLoading"
      class="rounded-md tg-panel px-3.5 py-2.5 flex flex-col lg:flex-row lg:items-center justify-between gap-2.5"
    >
      <div class="flex flex-col sm:flex-row sm:items-center gap-2.5 flex-1 min-w-0">
        <div class="relative w-full sm:w-56 shrink-0">
          <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            v-model="searchQuery"
            :placeholder="locale === 'zh' ? '搜索账号名或备注...' : 'Search account or remark...'"
            class="tg-input w-full h-8 pl-8 pr-2.5 rounded-md text-xs"
          />
        </div>
        <div class="flex items-center gap-1 overflow-x-auto no-scrollbar">
          <button
            v-for="sf in [
              { id: 'all', zh: '全部', en: 'All', count: accounts.length },
              { id: 'active', zh: '正常', en: 'Active', count: accounts.length - errorAccountsCount },
              { id: 'error', zh: '异常', en: 'Error', count: errorAccountsCount },
            ]"
            :key="sf.id"
            type="button"
            @click="statusFilter = sf.id as any"
            class="relative h-8 px-2.5 text-xs whitespace-nowrap shrink-0 transition-colors cursor-pointer"
            :class="
              statusFilter === sf.id
                ? sf.id === 'error'
                  ? 'text-rose-300 font-medium'
                  : 'text-[var(--tg-text)] font-medium'
                : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
            "
          >
            <span>{{ locale === 'zh' ? sf.zh : sf.en }}<template v-if="sf.count > 0"> <span class="font-mono tabular-nums text-[11px] opacity-70">{{ sf.count }}</span></template></span>
            <span
              v-if="statusFilter === sf.id"
              class="absolute bottom-0 inset-x-1.5 h-[2px] rounded-t-full"
              :class="sf.id === 'error' ? 'bg-rose-500' : 'bg-[var(--tg-accent)]'"
            ></span>
          </button>
        </div>
      </div>

      <div class="flex items-center gap-2 w-full sm:w-auto shrink-0">
        <button
          v-if="accounts.length > 0"
          type="button"
          @click="handleBatchCheckAll"
          :disabled="batchChecking"
          class="flex-1 sm:flex-none inline-flex items-center justify-center gap-1.5 h-8 px-2.5 sm:px-3 rounded-md text-xs tg-btn-secondary disabled:opacity-50"
        >
          <CheckCheck class="w-3.5 h-3.5 text-emerald-400" :class="{ 'animate-pulse': batchChecking }" />
          <span>{{ batchChecking ? (locale === 'zh' ? '检测中...' : 'Checking...') : (locale === 'zh' ? '检测状态' : 'Check All') }}</span>
        </button>
        <div ref="addMenuRef" class="relative flex-1 sm:flex-none">
          <button
            type="button"
            @click="showAddMenu = !showAddMenu"
            class="w-full sm:w-auto inline-flex items-center justify-center gap-1.5 h-8 px-3.5 rounded-md text-xs font-medium tg-accent-btn"
          >
            <Plus class="w-3.5 h-3.5 transition-transform duration-150" :class="{ 'rotate-45': showAddMenu }" />
            <span>{{ locale === 'zh' ? '添加账号' : 'Add Account' }}</span>
          </button>
          <transition enter-active-class="transition duration-150 ease-out" enter-from-class="opacity-0 scale-95" enter-to-class="opacity-100 scale-100" leave-active-class="transition duration-100 ease-in" leave-from-class="opacity-100 scale-100" leave-to-class="opacity-0 scale-95">
            <div v-if="showAddMenu" class="absolute right-0 mt-1.5 w-44 rounded-md tg-glass p-1 z-50 flex flex-col gap-0.5">
              <button type="button" @click="openAddModal('qr')" class="flex items-center gap-2 px-2.5 py-2 rounded text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-hover)] transition-colors text-left">
                <QrCode class="w-3.5 h-3.5 text-emerald-400" />
                <span>{{ t('accounts.qrLogin') }}</span>
              </button>
              <button type="button" @click="openAddModal('code')" class="flex items-center gap-2 px-2.5 py-2 rounded text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-hover)] transition-colors text-left">
                <Phone class="w-3.5 h-3.5 text-emerald-400" />
                <span>{{ t('accounts.codeLogin') }}</span>
              </button>
              <button type="button" @click="showAddMenu = false; openImportSessionModal()" class="flex items-center gap-2 px-2.5 py-2 rounded text-xs font-medium text-[var(--tg-text)] hover:bg-[var(--tg-hover)] transition-colors text-left">
                <Upload class="w-3.5 h-3.5 text-emerald-400" />
                <span>{{ locale === 'zh' ? 'Session 导入' : 'Import Session' }}</span>
              </button>
            </div>
          </transition>
        </div>
      </div>
    </div>

    <!-- Page Loading -->
    <div v-if="pageLoading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-emerald-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
    </div>

    <!-- Empty State -->
    <div v-else-if="accounts.length === 0" class="rounded-md tg-panel px-6 py-16 text-center text-xs text-[var(--tg-muted)]">
      {{ t('accounts.empty') }}
    </div>

    <!-- Empty Search/Filter State -->
    <div v-else-if="filteredAccounts.length === 0" class="rounded-md tg-panel px-6 py-14 text-center text-xs text-[var(--tg-muted)]">
      {{ locale === 'zh' ? '无匹配账号' : 'No matching accounts' }}
    </div>

    <!-- Account Grid (aligned to 1360px container, crisp 6px cards) -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3.5 pb-4">
      <div
        v-for="acc in filteredAccounts" :key="acc.id"
        class="group relative flex flex-col p-4 rounded-md tg-panel hover:border-[var(--tg-border-strong)] transition-all"
        :class="acc.status === 'error' ? '!border-rose-500/40' : ''"
      >
        <div class="flex justify-between items-start gap-2 mb-3">
          <div class="flex items-center gap-2.5 min-w-0 flex-1">
            <div class="w-9 h-9 shrink-0 rounded-md bg-[var(--tg-subtle)] flex items-center justify-center text-xs text-emerald-400 font-semibold font-mono border border-[var(--tg-border)] overflow-hidden">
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
              class="px-1.5 py-0.5 rounded text-[10px] font-mono inline-flex items-center gap-1.5"
              :class="
                acc.status === 'active'
                  ? 'text-emerald-400 bg-emerald-500/10'
                  : acc.status === 'empty'
                    ? 'text-amber-300 bg-amber-500/10'
                    : 'text-rose-300 bg-rose-500/15 border border-rose-500/25'
              "
            >
              <span
                class="w-1.5 h-1.5 rounded-full shrink-0"
                :class="{
                  'bg-emerald-400': acc.status === 'active',
                  'bg-amber-400': acc.status === 'empty',
                  'bg-rose-400': acc.status === 'error'
                }"
              ></span>
              <span>{{ acc.statusLabel || (acc.status === 'active' ? (locale === 'zh' ? '正常' : 'Active') : (locale === 'zh' ? '异常' : 'Error')) }}</span>
            </span>
          </div>
        </div>

        <!-- Explicit Error Detail Banner (shown immediately when check fails or session expires) -->
        <div
          v-if="acc.status === 'error' && acc.message"
          class="mb-3 px-2.5 py-1.5 rounded bg-rose-500/[0.08] border border-rose-500/20 flex items-center justify-between gap-2 text-[11px] text-rose-300"
        >
          <span class="truncate font-mono" :title="acc.message">{{ acc.message }}</span>
          <button
            v-if="acc.raw?.needs_relogin"
            type="button"
            @click="handleRelogin(acc.name)"
            class="shrink-0 text-[10px] font-medium text-rose-200 underline hover:text-white cursor-pointer"
          >
            {{ locale === 'zh' ? '重登' : 'Relogin' }}
          </button>
        </div>

        <!-- Account Diagnostics Metrics Strip -->
        <div
          v-if="diagnosticsMap[acc.name]"
          class="flex flex-wrap items-center gap-1.5 mb-3 text-[10px] font-mono"
        >
          <span class="px-1.5 py-0.5 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
            {{ locale === 'zh' ? `任务 ${diagnosticsMap[acc.name].bound_workflows}` : `Tasks ${diagnosticsMap[acc.name].bound_workflows}` }}
          </span>
          <span
            v-if="diagnosticsMap[acc.name].success_rate !== null"
            class="px-1.5 py-0.5 rounded border"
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
            class="px-1.5 py-0.5 rounded bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)]/80 truncate max-w-[140px]"
          >
            {{ diagnosticsMap[acc.name].proxy_label || 'Proxy' }}
          </span>
          <span
            v-if="diagnosticsMap[acc.name].warnings?.length"
            :title="diagnosticsMap[acc.name].warnings.join(' · ')"
            class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-500/12 text-amber-300 font-sans"
          >
            <AlertTriangle class="w-2.5 h-2.5 shrink-0" />
            <span class="truncate max-w-[110px]">{{ diagnosticsMap[acc.name].warnings[0] }}</span>
          </span>
        </div>

        <!-- Actions -->
        <div class="mt-auto pt-3 border-t border-[var(--tg-divider)] space-y-2">
          <div class="grid grid-cols-3 gap-1.5">
            <button @click="handleCheck(acc.name)" :disabled="checkingAccount === acc.name" class="tg-btn-secondary flex items-center justify-center gap-1 h-7.5 px-1.5 rounded-md text-[11px] disabled:opacity-50" :title="t('accounts.checkStatus')">
              <svg v-if="checkingAccount === acc.name" class="animate-spin w-3 h-3 shrink-0" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
              <Play v-else class="w-3 h-3 shrink-0 text-emerald-400" />
              <span>{{ t('accounts.check') }}</span>
            </button>
            <button @click="goTasks(acc.name)" class="tg-btn-secondary flex items-center justify-center gap-1 h-7.5 px-1.5 rounded-md text-[11px]" :title="t('accounts.viewTasks')">
              <Zap class="w-3 h-3 shrink-0 text-[var(--tg-muted)]" />
              <span>{{ t('accounts.tasks') }}</span>
            </button>
            <button @click="goLogs(acc.name)" class="tg-btn-secondary flex items-center justify-center gap-1 h-7.5 px-1.5 rounded-md text-[11px]" :title="t('accounts.viewLogs')">
              <FileText class="w-3 h-3 shrink-0 text-[var(--tg-muted)]" />
              <span>{{ t('accounts.logs') }}</span>
            </button>
          </div>
          <div class="flex items-center justify-between gap-1.5">
            <button @click="openVarsModal(acc)" class="tg-dock-btn inline-flex items-center gap-1 h-7 px-2 text-[11px] rounded" :title="locale === 'zh' ? '配置账号自定义变量 ({var.键名})' : 'Account Custom Variables'">
              <SlidersHorizontal class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '变量' : 'Vars' }}{{ Object.keys(acc.raw?.vars || {}).length > 0 ? ` (${Object.keys(acc.raw?.vars || {}).length})` : '' }}</span>
            </button>
            <div class="flex items-center gap-0.5">
              <button @click="openEdit(acc.raw)" class="tg-dock-btn w-7 h-7 inline-flex items-center justify-center rounded" :title="t('accounts.edit')" :aria-label="t('accounts.edit')">
                <Edit2 class="w-3.5 h-3.5" />
              </button>
              <button @click="handleDelete(acc.name)" class="tg-dock-btn w-7 h-7 inline-flex items-center justify-center rounded hover:!text-rose-400 hover:!bg-rose-500/10" :title="t('accounts.deleteBtn')" :aria-label="t('accounts.deleteBtn')">
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Management Modals -->
    <AccountManageModals
      :importForm="importForm"
      :importLoading="importLoading"
      :varsTargetAccount="varsTargetAccount"
      :varsRows="varsRows"
      :varsSaving="varsSaving"
      v-model:showImportModal="showImportModal"
      v-model:showVarsModal="showVarsModal"
      @import-session="handleImportSession"
      @add-var-row="addVarRow"
      @remove-var-row="removeVarRow"
      @save-account-vars="handleSaveAccountVars"
    />

    <!-- Modals -->
    <AddAccountModal :isOpen="showAddModal" :initialMethod="initialMethod" :initialAccountName="initialAccountName" @close="showAddModal = false" @success="loadAccounts" />
    <EditAccountModal :isOpen="showEditModal" :account="editingAccount" @close="showEditModal = false" @success="loadAccounts" @relogin="handleRelogin" />
  </div>
</template>
