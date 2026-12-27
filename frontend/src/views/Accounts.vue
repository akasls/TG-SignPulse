<script setup lang="ts">
import { getAuthToken } from '../lib/jwt'
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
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
  Tag,
  ShieldCheck,
  Globe,
  MoreHorizontal,
  Check,
} from 'lucide-vue-next'
import {
  listAccounts,
  deleteAccount,
  checkAccountsStatus,
  importAccountSessionString,
  importAccountSessionsBatch,
  getAccountsDiagnostics,
  updateAccountVars,
  checkAccountSpambot,
  unquarantineAccount,
  batchUpdateAccountTags,
  batchUnquarantineAccounts,
  autoAssignProxies,
  clearAssignedProxies,
  type AccountDiagnosticItem,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import AddAccountModal from '../components/accounts/AddAccountModal.vue'
import EditAccountModal from '../components/accounts/EditAccountModal.vue'
import AccountManageModals from '../components/accounts/AccountManageModals.vue'
import AsyncChunkFallback from '../components/AsyncChunkFallback.vue'

const AccountBatchVarsModal = defineAsyncComponent({
  loader: () => import('../components/accounts/AccountBatchVarsModal.vue'),
  loadingComponent: AsyncChunkFallback,
  delay: 100,
})

const route = useRoute()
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
    if (!/^[a-zA-Z_\u4e00-\u9fff][a-zA-Z0-9_\u4e00-\u9fff]{0,31}$/.test(k)) {
      toast.error(locale.value === 'zh' ? `变量名「${k}」仅支持中文、字母、数字与下划线` : `Invalid variable key: ${k}`)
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
const showBatchMenu = ref(false)
const batchMenuRef = ref<HTMLElement | null>(null)
const initialMethod = ref<'code' | 'qr'>('code')
const initialAccountName = ref('')
const editingAccount = ref<any>(null)

const checkingAccount = ref('')
const checkingSpambot = ref('')
const showBatchVarsModal = ref(false)
const showBatchTagPanel = ref(false)
const batchTagAdd = ref('')
const batchTagRemove = ref('')
const batchTagSaving = ref(false)
const showBatchProxyPanel = ref(false)
const batchProxyBusy = ref(false)
const batchReleasing = ref(false)
const selectedAccountNames = ref<string[]>([])

const isAccountSelected = (name: string) => selectedAccountNames.value.includes(name)

const toggleAccountSelection = (name: string) => {
  const idx = selectedAccountNames.value.indexOf(name)
  if (idx >= 0) {
    selectedAccountNames.value.splice(idx, 1)
  } else {
    selectedAccountNames.value.push(name)
  }
}

const allFilteredAccountsSelected = computed(
  () =>
    filteredAccounts.value.length > 0 &&
    filteredAccounts.value.every((a) => selectedAccountNames.value.includes(a.name))
)

const toggleSelectAllFilteredAccounts = () => {
  if (allFilteredAccountsSelected.value) {
    const visibleSet = new Set(filteredAccounts.value.map((a) => a.name))
    selectedAccountNames.value = selectedAccountNames.value.filter((n) => !visibleSet.has(n))
  } else {
    const merged = new Set([...selectedAccountNames.value, ...filteredAccounts.value.map((a) => a.name)])
    selectedAccountNames.value = Array.from(merged)
  }
}

const clearAccountSelection = () => {
  selectedAccountNames.value = []
}

watch(accounts, (list) => {
  const valid = new Set(list.map((a) => a.name))
  selectedAccountNames.value = selectedAccountNames.value.filter((n) => valid.has(n))
})

const handleBatchAssignProxies = async () => {
  const token = getAuthToken()
  const targets = [...selectedAccountNames.value]
  if (!token || batchProxyBusy.value) return
  if (targets.length === 0) {
    toast.error(locale.value === 'zh' ? '请先勾选要操作的账号（或点「全选当前」）' : 'Select account(s) first')
    return
  }
  batchProxyBusy.value = true
  try {
    const res = await autoAssignProxies(token, targets)
    toast.success(
      locale.value === 'zh'
        ? `已从代理池（${res.pool_size} 个节点）为 ${res.assigned_count} 个账号均衡分配代理`
        : `Assigned proxies to ${res.assigned_count} account(s) from ${res.pool_size} node(s)`
    )
    await loadAccounts()
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '批量分配代理失败' : 'Batch proxy assignment failed'))
  } finally {
    batchProxyBusy.value = false
  }
}

const handleBatchClearProxies = async () => {
  const token = getAuthToken()
  const targets = [...selectedAccountNames.value]
  if (!token || batchProxyBusy.value) return
  if (targets.length === 0) {
    toast.error(locale.value === 'zh' ? '请先勾选要操作的账号（或点「全选当前」）' : 'Select account(s) first')
    return
  }
  const ok = await ask({
    title: locale.value === 'zh' ? '清空绑定代理？' : 'Clear bound proxies?',
    message:
      locale.value === 'zh'
        ? `将解除已勾选的 ${targets.length} 个账号的独立代理绑定（全局代理配置不受影响）。`
        : `Unbind dedicated proxies from ${targets.length} selected account(s).`,
    confirmText: locale.value === 'zh' ? '确认清空' : 'Clear',
    danger: true,
  })
  if (!ok) return
  batchProxyBusy.value = true
  try {
    const res = await clearAssignedProxies(token, targets)
    toast.success(
      locale.value === 'zh'
        ? `已清空 ${res.cleared_count} 个账号的代理绑定`
        : `Cleared proxies for ${res.cleared_count} account(s)`
    )
    await loadAccounts()
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '清空代理失败' : 'Failed to clear proxies'))
  } finally {
    batchProxyBusy.value = false
  }
}

const quarantinedAccountsCount = computed(
  () => accounts.value.filter((a) => Boolean(a.raw?.is_quarantined)).length
)

const parseTagInput = (raw: string): string[] =>
  raw
    .split(/[,，\n]+/)
    .map((s) => s.trim())
    .filter(Boolean)

const handleBatchUpdateTags = async () => {
  const token = getAuthToken()
  if (!token || batchTagSaving.value) return
  const targetNames = [...selectedAccountNames.value]
  const addTags = parseTagInput(batchTagAdd.value)
  const removeTags = parseTagInput(batchTagRemove.value)
  if (!targetNames.length) {
    toast.error(locale.value === 'zh' ? '请先勾选要操作的账号（或点「全选当前」）' : 'Select account(s) first')
    return
  }
  if (!addTags.length && !removeTags.length) {
    toast.error(locale.value === 'zh' ? '请至少填写要添加或移除的标签' : 'Enter tags to add or remove')
    return
  }
  batchTagSaving.value = true
  try {
    let updated = 0
    if (removeTags.length > 0) {
      const res = await batchUpdateAccountTags(token, {
        account_names: targetNames,
        tags: removeTags,
        mode: 'remove',
      })
      updated = Math.max(updated, res.updated || 0)
    }
    if (addTags.length > 0) {
      const res = await batchUpdateAccountTags(token, {
        account_names: targetNames,
        tags: addTags,
        mode: 'add',
      })
      updated = Math.max(updated, res.updated || 0)
    }
    toast.success(
      locale.value === 'zh'
        ? `已批量更新 ${updated} 个账号的标签`
        : `Updated tags for ${updated} account(s)`
    )
    batchTagAdd.value = ''
    batchTagRemove.value = ''
    showBatchTagPanel.value = false
    await loadAccounts()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '操作失败' : 'Failed'))
  } finally {
    batchTagSaving.value = false
  }
}

const handleBatchUnquarantine = async () => {
  const token = getAuthToken()
  if (!token || batchReleasing.value) return
  batchReleasing.value = true
  try {
    const res = await batchUnquarantineAccounts(token, [])
    toast.success(
      locale.value === 'zh'
        ? `已解除 ${res.released} 个账号的隔离状态`
        : `Released ${res.released} account(s) from quarantine`
    )
    await loadAccounts()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '解除隔离失败' : 'Failed'))
  } finally {
    batchReleasing.value = false
  }
}

const handleUnquarantine = async (accountName: string) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await unquarantineAccount(token, accountName)
    const target = accounts.value.find((a) => a.name === accountName)
    if (target?.raw) {
      target.raw.is_quarantined = false
      target.raw.quarantined_until = null
      target.raw.quarantine_reason = ''
      target.raw.consecutive_failures = 0
    }
    toast.success(locale.value === 'zh' ? `已解除 ${accountName} 的隔离状态` : `Released ${accountName} from quarantine`)
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '解除隔离失败' : 'Failed'))
  }
}

const handleSpambotCheck = async (accountName: string) => {
  const token = getAuthToken()
  if (!token || checkingSpambot.value) return
  checkingSpambot.value = accountName
  try {
    const res = await checkAccountSpambot(token, accountName)
    const target = accounts.value.find((a) => a.name === accountName)
    if (target?.raw) {
      target.raw.spambot_status = res.status
      target.raw.spambot_message = res.message
    }
    if (res.status === 'clean') {
      toast.success(`@SpamBot [${accountName}]: ${locale.value === 'zh' ? '正常无限制' : 'Clean'}`)
    } else {
      toast.show(`@SpamBot [${accountName}] (${res.status}): ${res.message}`, 'info')
    }
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? 'SpamBot 检测失败' : 'SpamBot check failed'))
  } finally {
    checkingSpambot.value = ''
  }
}
const batchChecking = ref(false)
const searchQuery = ref('')
const statusFilter = ref<'all' | 'active' | 'error'>('all')
const tagFilter = ref('')
const diagnosticsMap = ref<Record<string, AccountDiagnosticItem>>({})

const allAccountTags = computed(() => {
  const seen = new Map<string, string>()
  for (const acc of accounts.value) {
    for (const rawTag of (acc.raw?.tags || []) as string[]) {
      const clean = String(rawTag || '').trim()
      if (!clean) continue
      const key = clean.toLowerCase()
      if (!seen.has(key)) seen.set(key, clean)
    }
  }
  return Array.from(seen.values()).sort((a, b) => a.localeCompare(b))
})

const errorAccountsCount = computed(() => accounts.value.filter((acc) => acc.status === 'error').length)

const statusFilterTabs = computed(() => [
  { id: 'all' as const, zh: '全部', en: 'All', count: accounts.value.length },
  { id: 'active' as const, zh: '正常', en: 'Active', count: accounts.value.length - errorAccountsCount.value },
  { id: 'error' as const, zh: '异常', en: 'Error', count: errorAccountsCount.value },
])

const filteredAccounts = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  const qTag = q.startsWith('#') ? q.slice(1) : q
  const selectedTag = tagFilter.value.trim().toLowerCase()
  return accounts.value.filter((acc) => {
    if (statusFilter.value === 'active' && acc.status !== 'active') return false
    if (statusFilter.value === 'error' && acc.status !== 'error') return false
    const accTags: string[] = Array.isArray(acc.raw?.tags) ? acc.raw.tags : []
    if (selectedTag && !accTags.some((tg) => String(tg || '').trim().toLowerCase() === selectedTag)) {
      return false
    }
    if (!q) return true
    return (
      String(acc.name || '').toLowerCase().includes(q) ||
      String(acc.remark || '').toLowerCase().includes(q) ||
      String(acc.raw?.proxy || '').toLowerCase().includes(q) ||
      accTags.some((tg) => String(tg || '').toLowerCase().includes(qTag))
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
const batchImportForm = ref({
  text: '',
  overwrite: false,
  auto_assign_proxy: true,
})

let avatarAbortController: AbortController | null = null
let loadAccountsSeq = 0
let reloginTimer: ReturnType<typeof setTimeout> | null = null
let accountsUnmounted = false

const revokeAvatarUrls = (keepNames?: Set<string>) => {
  if (avatarAbortController) {
    avatarAbortController.abort()
    avatarAbortController = null
  }
  for (const acc of accounts.value) {
    if (acc.avatarUrl && (!keepNames || !keepNames.has(acc.name))) {
      URL.revokeObjectURL(acc.avatarUrl)
      acc.avatarUrl = ''
    }
  }
}

const getAccountStatusLabel = (acc: any): string => {
  if (acc.statusKind === 'expired') return t('accounts.loginExpired')
  if (acc.statusKind === 'error') return locale.value === 'zh' ? '异常' : 'Error'
  if (acc.statusKind === 'checking') return t('accounts.checking')
  if (acc.statusKind === 'quota') return acc.customStatusLabel || ''
  return locale.value === 'zh' ? '正常' : 'Active'
}

const getAccountErrorMessage = (acc: any): string => {
  if (acc.rawMessage) return acc.rawMessage
  if (acc.statusKind === 'expired') return t('accounts.loginExpired')
  if (acc.statusKind === 'error') return locale.value === 'zh' ? '连接或检测异常' : 'Check failed'
  return ''
}

const localizeDiagnosticWarning = (warning: string): string => {
  if (warning === 'proxy_degraded') {
    return locale.value === 'zh' ? '代理健康度偏低' : 'Degraded proxy'
  }
  if (locale.value === 'zh') return warning
  if (warning === '登录已失效需重登') return 'Session expired'
  if (warning === '暂未绑定启用任务') return 'No active tasks'
  const lowRateMatch = warning.match(/(\d+)%/)
  if (warning.includes('成功率偏低') && lowRateMatch) {
    return `Low 7d rate (${lowRateMatch[1]}%)`
  }
  return warning
}

const loadAccounts = async () => {
  const token = getAuthToken()
  if (!token) return
  const seq = ++loadAccountsSeq

  // Start diagnostics in parallel without blocking initial account list render
  const diagPromise = getAccountsDiagnostics(token)
    .then((diagRes) => {
      if (seq === loadAccountsSeq) {
        diagnosticsMap.value = diagRes || {}
      }
    })
    .catch(() => {})

  try {
    const res = await listAccounts(token)
    if (seq !== loadAccountsSeq) return

    // Preserve already-loaded avatar blob URLs across refreshes to prevent flicker & duplicate fetches
    const existingAvatarMap = new Map<string, string>()
    for (const prev of accounts.value) {
      if (prev.avatarUrl) {
        existingAvatarMap.set(prev.name, prev.avatarUrl)
      }
    }
    const nextNames = new Set(res.accounts.map((acc) => acc.name))
    revokeAvatarUrls(nextNames)

    avatarAbortController = new AbortController()
    const signal = avatarAbortController.signal
    accounts.value = res.accounts.map((acc) => {
      let uiStatus: 'active' | 'empty' | 'error' = 'active'
      let statusKind: 'active' | 'expired' | 'error' | 'checking' | 'quota' = 'active'
      let customStatusLabel = ''
      let rawMessage = ''

      if (acc.needs_relogin || acc.status === 'invalid') {
        uiStatus = 'error'
        statusKind = 'expired'
        rawMessage = acc.status_message || ''
      } else if (acc.status === 'error' || acc.status === 'not_found') {
        uiStatus = 'error'
        statusKind = 'error'
        rawMessage = acc.status_message || ''
      } else if (acc.status === 'checking') {
        if (acc.status_message) {
          uiStatus = 'error'
          statusKind = 'error'
          rawMessage = acc.status_message
        } else {
          uiStatus = 'empty'
          statusKind = 'checking'
        }
      } else if (acc.status_message?.includes('流量') || acc.status_message?.includes('额度')) {
        uiStatus = 'empty'
        statusKind = 'quota'
        customStatusLabel = acc.status_message
        rawMessage = acc.status_message
      }

      const cachedAvatar = existingAvatarMap.get(acc.name) || ''
      const varsCount = acc.vars ? Object.keys(acc.vars).length : 0

      return {
        id: acc.name,
        name: acc.name,
        remark: acc.remark,
        tags: Array.isArray(acc.tags) ? acc.tags : [],
        status: uiStatus,
        statusKind,
        customStatusLabel,
        rawMessage,
        avatarUrl: cachedAvatar,
        avatarLoaded: Boolean(cachedAvatar),
        varsCount,
        raw: acc,
      }
    })
    pageLoading.value = false

    const pendingAvatars = accounts.value.filter((acc) => !acc.avatarLoaded)
    if (pendingAvatars.length > 0) {
      void loadAvatarsWithLimit(pendingAvatars, signal, 4)
    }
    void diagPromise
  } catch (e) {
    console.error('Failed to fetch accounts', e)
    pageLoading.value = false
  }
}

const NO_AVATAR_CACHE_KEY = 'tg-no-avatar-cache'
let noAvatarCacheMem: Set<string> | null = null

const getNoAvatarCache = (): Set<string> => {
  if (noAvatarCacheMem) return noAvatarCacheMem
  try {
    const raw = sessionStorage.getItem(NO_AVATAR_CACHE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    noAvatarCacheMem = new Set(Array.isArray(parsed) ? parsed : [])
  } catch {
    noAvatarCacheMem = new Set()
  }
  return noAvatarCacheMem
}

const markNoAvatar = (accountName: string) => {
  try {
    const set = getNoAvatarCache()
    if (set.has(accountName)) return
    set.add(accountName)
    sessionStorage.setItem(NO_AVATAR_CACHE_KEY, JSON.stringify([...set]))
  } catch {}
}

const loadAvatarsWithLimit = async (items: any[], signal: AbortSignal, concurrency = 4) => {
  let cursor = 0
  const worker = async () => {
    while (cursor < items.length && !signal.aborted) {
      const target = items[cursor++]
      if (target) {
        await loadAvatar(target, signal)
      }
    }
  }
  const workerCount = Math.min(concurrency, items.length)
  await Promise.all(Array.from({ length: workerCount }, () => worker()))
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
  if (showBatchMenu.value && batchMenuRef.value && !batchMenuRef.value.contains(e.target as Node)) {
    showBatchMenu.value = false
  }
}

const handleEscapeKey = (e: KeyboardEvent) => {
  if (e.key === 'Escape') {
    if (showAddMenu.value) showAddMenu.value = false
    if (showBatchMenu.value) showBatchMenu.value = false
  }
}

const syncActionFromRoute = () => {
  if (route.query.action === 'vars') {
    showBatchVarsModal.value = true
    router.replace({ path: '/accounts', query: { ...route.query, action: undefined } })
  }
}

watch(() => route.query.action, syncActionFromRoute)

onMounted(() => {
  accountsUnmounted = false
  loadAccounts()
  syncActionFromRoute()
  document.addEventListener('click', handleOutsideMenuClick)
  document.addEventListener('keydown', handleEscapeKey)
})

onUnmounted(() => {
  accountsUnmounted = true
  if (reloginTimer) {
    clearTimeout(reloginTimer)
    reloginTimer = null
  }
  document.removeEventListener('click', handleOutsideMenuClick)
  document.removeEventListener('keydown', handleEscapeKey)
  revokeAvatarUrls()
})

const handleDelete = async (name: string) => {
  if (!(await ask({ message: `${t('accounts.deleteConfirm')} ${name} ?`, danger: true }))) return
  const token = getAuthToken()
  try {
    await deleteAccount(token, name)
    toast.success(locale.value === 'zh' ? `已删除账号 ${name}` : `Deleted ${name}`)
    await loadAccounts()
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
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
      acc.statusKind = 'active'
      acc.customStatusLabel = ''
      acc.rawMessage = ''
      if (acc.raw) {
        acc.raw.status = 'connected'
        acc.raw.status_message = ''
        acc.raw.needs_relogin = false
      }
    } else {
      acc.status = 'error'
      acc.statusKind = r.needs_relogin || r.status === 'invalid' ? 'expired' : 'error'
      acc.customStatusLabel = ''
      acc.rawMessage = r.message || ''
      if (acc.raw) {
        acc.raw.status = r.status || 'error'
        acc.raw.status_message = r.message || ''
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
  batchImportForm.value = {
    text: '',
    overwrite: false,
    auto_assign_proxy: true,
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
    window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '导入失败' : 'Import failed'))
  } finally {
    importLoading.value = false
  }
}

const handleImportSessionsBatch = async () => {
  const token = getAuthToken()
  if (!token) return
  if (!batchImportForm.value.text.trim()) {
    toast.error(locale.value === 'zh' ? '请先粘贴批量 Session 文本' : 'Paste batch session lines first')
    return
  }
  importLoading.value = true
  try {
    const res = await importAccountSessionsBatch(token, {
      text: batchImportForm.value.text,
      overwrite: batchImportForm.value.overwrite,
      auto_assign_proxy: batchImportForm.value.auto_assign_proxy,
    })
    const zh = locale.value === 'zh'
    const proxySuffix = res.proxy_assigned_count > 0
      ? (zh ? ` · 分配代理 ${res.proxy_assigned_count}` : `, ${res.proxy_assigned_count} proxies assigned`)
      : ''
    const msg = zh
      ? `批量导入完成：成功 ${res.imported_count} · 跳过 ${res.skipped_count} · 失败 ${res.error_count}${proxySuffix}`
      : `Batch import done: ${res.imported_count} imported, ${res.skipped_count} skipped, ${res.error_count} failed${proxySuffix}`
    if (res.error_count > 0 && res.imported_count === 0) {
      toast.error(res.errors?.[0] ? `${msg}（${res.errors[0]}）` : msg)
    } else {
      toast.success(msg)
    }
    if (res.imported_count > 0) {
      showImportModal.value = false
      await loadAccounts()
      window.dispatchEvent(new CustomEvent('tg-accounts-updated'))
    }
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '批量导入失败' : 'Batch import failed'))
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
  if (reloginTimer) {
    clearTimeout(reloginTimer)
    reloginTimer = null
  }
  reloginTimer = setTimeout(() => {
    reloginTimer = null
    if (accountsUnmounted) return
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
  <div class="relative w-full space-y-2.5 sm:space-y-4">
    <!-- Single Integrated Toolbar: Search + Filters + Account Actions -->
    <div
      v-if="!pageLoading"
      class="rounded tg-panel px-2.5 sm:px-3.5 py-2 sm:py-2.5 flex flex-wrap xl:flex-nowrap items-center gap-2"
    >
      <!-- 1. Search Input -->
      <div class="order-1 relative flex-1 min-w-0 sm:flex-none sm:w-52 shrink-0">
        <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
        <input
          v-model="searchQuery"
          :placeholder="locale === 'zh' ? '搜索账号名、备注或 #标签...' : 'Search name, remark, or #tag...'"
          class="tg-input w-full h-8 pl-8 pr-2.5 rounded text-xs"
        />
      </div>

      <!-- 2. Status Filter Tabs -->
      <div class="order-3 w-full sm:w-auto sm:order-2 xl:flex-1 min-w-0 flex items-center gap-1 overflow-x-auto no-scrollbar">
        <button
          v-for="sf in statusFilterTabs"
          :key="sf.id"
          type="button"
          @click="statusFilter = sf.id"
          class="relative h-7.5 sm:h-8 px-2.5 text-xs whitespace-nowrap shrink-0 transition-colors cursor-pointer"
          :class="
            statusFilter === sf.id
              ? sf.id === 'error'
                ? 'text-rose-300 font-medium'
                : 'text-[var(--tg-text)] font-medium'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
          "
        >
          <span>{{ locale === 'zh' ? sf.zh : sf.en }}<span v-if="sf.count > 0" class="ml-1 font-mono tabular-nums text-[11px] opacity-70">{{ sf.count }}</span></span>
          <span
            v-if="statusFilter === sf.id"
            class="absolute bottom-0 inset-x-1.5 h-[2px]"
            :class="sf.id === 'error' ? 'bg-rose-500' : 'bg-[var(--tg-accent)]'"
          ></span>
        </button>
      </div>

      <!-- 3. Actions Group (mobile: compact ⋯ batch menu + Add; sm+: inline batch buttons + Add) -->
      <div class="order-2 sm:order-3 flex items-center gap-1.5 shrink-0">
        <!-- Desktop/Tablet Inline Batch Buttons -->
        <div class="hidden sm:flex items-center gap-1.5 shrink-0">
          <button
            v-if="quarantinedAccountsCount > 0"
            type="button"
            @click="handleBatchUnquarantine"
            :disabled="batchReleasing"
            class="inline-flex items-center justify-center gap-1.5 h-8 px-3 rounded text-xs border border-rose-500/35 bg-rose-500/12 text-rose-300 hover:bg-rose-500/20 transition-colors disabled:opacity-50"
          >
            <ShieldCheck class="w-3.5 h-3.5 shrink-0" />
            <span>{{ t('accounts.batchUnquarantine') }} ({{ quarantinedAccountsCount }})</span>
          </button>
          <button
            v-if="filteredAccounts.length > 0"
            type="button"
            @click="showBatchTagPanel = !showBatchTagPanel; if (showBatchTagPanel) showBatchProxyPanel = false"
            class="inline-flex items-center justify-center gap-1.5 h-8 px-3 rounded text-xs tg-btn-secondary"
            :class="showBatchTagPanel ? '!border-[var(--tg-accent)] text-[var(--tg-accent)]' : ''"
          >
            <Tag class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
            <span>{{ t('accounts.batchTag') }}</span>
          </button>
          <button
            v-if="filteredAccounts.length > 0"
            type="button"
            @click="showBatchProxyPanel = !showBatchProxyPanel; if (showBatchProxyPanel) showBatchTagPanel = false"
            class="inline-flex items-center justify-center gap-1.5 h-8 px-3 rounded text-xs tg-btn-secondary"
            :class="showBatchProxyPanel ? '!border-[var(--tg-accent)] text-[var(--tg-accent)]' : ''"
          >
            <Globe class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
            <span>{{ locale === 'zh' ? '批量代理' : 'Batch Proxy' }}</span>
          </button>
          <button
            type="button"
            @click="showBatchVarsModal = true"
            class="inline-flex items-center justify-center gap-1.5 h-8 px-3 rounded text-xs tg-btn-secondary"
          >
            <SlidersHorizontal class="w-3.5 h-3.5 text-[var(--tg-muted)]" />
            <span>{{ t('accounts.batchVars') }}</span>
          </button>
          <button
            v-if="accounts.length > 0"
            type="button"
            @click="handleBatchCheckAll"
            :disabled="batchChecking"
            class="inline-flex items-center justify-center gap-1.5 h-8 px-3 rounded text-xs tg-btn-secondary disabled:opacity-50"
          >
            <CheckCheck class="w-3.5 h-3.5 text-emerald-400" :class="{ 'animate-pulse': batchChecking }" />
            <span>{{ batchChecking ? (locale === 'zh' ? '检测中...' : 'Checking...') : (locale === 'zh' ? '检测状态' : 'Check All') }}</span>
          </button>
        </div>

        <!-- Mobile Compact Batch Actions Dropdown -->
        <div ref="batchMenuRef" class="sm:hidden relative shrink-0">
          <button
            type="button"
            @click="showBatchMenu = !showBatchMenu"
            aria-haspopup="menu"
            :aria-expanded="showBatchMenu"
            :aria-label="locale === 'zh' ? '批量操作' : 'Batch actions'"
            class="tg-btn-secondary h-8 w-8 rounded inline-flex items-center justify-center"
            :class="showBatchMenu ? '!border-emerald-500/50 !text-[var(--tg-text)]' : ''"
          >
            <MoreHorizontal class="w-4 h-4" />
          </button>
          <transition enter-active-class="transition duration-150 ease-out" enter-from-class="opacity-0 scale-95" enter-to-class="opacity-100 scale-100" leave-active-class="transition duration-100 ease-in" leave-from-class="opacity-100 scale-100" leave-to-class="opacity-0 scale-95">
            <div v-if="showBatchMenu" role="menu" class="absolute right-0 mt-1.5 w-44 rounded tg-glass p-1 z-50 flex flex-col gap-0.5 text-xs">
              <button
                v-if="quarantinedAccountsCount > 0"
                type="button"
                :disabled="batchReleasing"
                @click="showBatchMenu = false; handleBatchUnquarantine()"
                class="flex items-center gap-2 px-2.5 py-2 rounded text-left text-rose-300 hover:bg-rose-500/12 disabled:opacity-50"
              >
                <ShieldCheck class="w-3.5 h-3.5 shrink-0" />
                <span>{{ t('accounts.batchUnquarantine') }} ({{ quarantinedAccountsCount }})</span>
              </button>
              <button
                v-if="filteredAccounts.length > 0"
                type="button"
                @click="showBatchMenu = false; showBatchTagPanel = !showBatchTagPanel; if (showBatchTagPanel) showBatchProxyPanel = false"
                class="flex items-center gap-2 px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)]"
              >
                <Tag class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                <span>{{ t('accounts.batchTag') }}</span>
              </button>
              <button
                v-if="filteredAccounts.length > 0"
                type="button"
                @click="showBatchMenu = false; showBatchProxyPanel = !showBatchProxyPanel; if (showBatchProxyPanel) showBatchTagPanel = false"
                class="flex items-center gap-2 px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)]"
              >
                <Globe class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                <span>{{ locale === 'zh' ? '批量代理' : 'Batch Proxy' }}</span>
              </button>
              <button
                type="button"
                @click="showBatchMenu = false; showBatchVarsModal = true"
                class="flex items-center gap-2 px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)]"
              >
                <SlidersHorizontal class="w-3.5 h-3.5 text-[var(--tg-muted)] shrink-0" />
                <span>{{ t('accounts.batchVars') }}</span>
              </button>
              <button
                v-if="accounts.length > 0"
                type="button"
                :disabled="batchChecking"
                @click="showBatchMenu = false; handleBatchCheckAll()"
                class="flex items-center gap-2 px-2.5 py-2 rounded text-left text-[var(--tg-text)] hover:bg-[var(--tg-hover)] disabled:opacity-50"
              >
                <CheckCheck class="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                <span>{{ batchChecking ? (locale === 'zh' ? '检测中...' : 'Checking...') : (locale === 'zh' ? '检测全部状态' : 'Check All') }}</span>
              </button>
            </div>
          </transition>
        </div>

        <div ref="addMenuRef" class="relative shrink-0">
          <button
            type="button"
            @click="showAddMenu = !showAddMenu"
            class="inline-flex items-center justify-center gap-1 sm:gap-1.5 h-8 px-2.5 sm:px-3.5 rounded text-xs font-medium tg-accent-btn whitespace-nowrap"
          >
            <Plus class="w-3.5 h-3.5 transition-transform duration-150" :class="{ 'rotate-45': showAddMenu }" />
            <span class="sm:hidden">{{ locale === 'zh' ? '添加' : 'Add' }}</span>
            <span class="hidden sm:inline">{{ locale === 'zh' ? '添加账号' : 'Add Account' }}</span>
          </button>
          <transition enter-active-class="transition duration-150 ease-out" enter-from-class="opacity-0 scale-95" enter-to-class="opacity-100 scale-100" leave-active-class="transition duration-100 ease-in" leave-from-class="opacity-100 scale-100" leave-to-class="opacity-0 scale-95">
            <div v-if="showAddMenu" class="absolute right-0 mt-1.5 w-44 rounded tg-glass p-1 z-50 flex flex-col gap-0.5">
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

    <!-- Compact Selection Action Bar (shown when accounts are checked and no batch panel is open) -->
    <div
      v-if="selectedAccountNames.length > 0 && !showBatchProxyPanel && !showBatchTagPanel"
      class="rounded tg-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs !border-[var(--tg-accent)]/45 bg-[var(--tg-accent)]/[0.04]"
    >
      <div class="flex items-center gap-2.5">
        <span class="font-medium text-[var(--tg-text)]">
          {{ locale === 'zh' ? `已勾选 ${selectedAccountNames.length} 个账号` : `${selectedAccountNames.length} selected` }}
        </span>
        <button
          type="button"
          @click="toggleSelectAllFilteredAccounts"
          class="text-[11px] text-[var(--tg-accent)] hover:underline cursor-pointer"
        >
          {{ allFilteredAccountsSelected ? (locale === 'zh' ? '取消全选' : 'Deselect all') : (locale === 'zh' ? '全选当前' : 'Select all') }}
        </button>
      </div>
      <div class="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          @click="showBatchTagPanel = true; showBatchProxyPanel = false"
          class="h-7 px-2.5 rounded text-xs tg-btn-secondary inline-flex items-center gap-1 cursor-pointer"
        >
          <Tag class="w-3 h-3 text-[var(--tg-muted)]" />
          <span>{{ t('accounts.batchTag') }}</span>
        </button>
        <button
          type="button"
          @click="showBatchProxyPanel = true; showBatchTagPanel = false"
          class="h-7 px-2.5 rounded text-xs tg-btn-secondary inline-flex items-center gap-1 cursor-pointer"
        >
          <Globe class="w-3 h-3 text-[var(--tg-muted)]" />
          <span>{{ locale === 'zh' ? '批量代理' : 'Batch Proxy' }}</span>
        </button>
        <button
          type="button"
          @click="clearAccountSelection"
          class="h-7 px-2.5 rounded text-xs tg-dock-btn cursor-pointer"
        >
          {{ locale === 'zh' ? '清空勾选' : 'Clear' }}
        </button>
      </div>
    </div>

    <!-- Compact Batch Proxy Inline Panel -->
    <div
      v-if="showBatchProxyPanel"
      class="rounded tg-panel px-3 py-2.5 space-y-2.5 text-xs"
    >
      <div class="flex flex-wrap items-start justify-between gap-2">
        <div class="space-y-0.5 min-w-0">
          <div class="font-medium text-[var(--tg-text)]">
            {{ locale === 'zh' ? '批量分配独立代理' : 'Batch Assign Dedicated Proxies' }}
          </div>
          <div class="text-[11px] text-[var(--tg-muted)]">
            {{
              locale === 'zh'
                ? '从「系统设置 → 代理池」为勾选账号均衡分配独立代理，降低多号同 IP 关联风险；清空后恢复使用全局代理。'
                : 'Evenly assign proxies from Settings -> Proxy Pool to selected accounts to avoid same-IP correlation.'
            }}
          </div>
        </div>
        <div class="flex items-center gap-2 shrink-0 text-[11px]">
          <span class="font-mono text-[var(--tg-muted)]">
            {{ locale === 'zh' ? `已选 ${selectedAccountNames.length}/${filteredAccounts.length}` : `${selectedAccountNames.length}/${filteredAccounts.length}` }}
          </span>
          <button type="button" @click="toggleSelectAllFilteredAccounts" class="text-[var(--tg-accent)] hover:underline cursor-pointer">
            {{ allFilteredAccountsSelected ? (locale === 'zh' ? '取消全选' : 'None') : (locale === 'zh' ? '全选当前' : 'All') }}
          </button>
          <button v-if="selectedAccountNames.length > 0" type="button" @click="clearAccountSelection" class="text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer">
            {{ locale === 'zh' ? '清空' : 'Clear' }}
          </button>
          <button type="button" @click="router.push('/settings')" class="text-[var(--tg-muted)] hover:text-[var(--tg-accent)] underline cursor-pointer">
            {{ locale === 'zh' ? '去配代理池' : 'Proxy Pool' }}
          </button>
        </div>
      </div>
      <div class="flex flex-wrap items-center justify-end gap-2 pt-2 border-t border-[var(--tg-divider)]">
        <button
          type="button"
          :disabled="batchProxyBusy || selectedAccountNames.length === 0"
          @click="handleBatchAssignProxies"
          class="h-8 px-3 rounded text-xs font-medium tg-accent-btn disabled:opacity-50"
        >
          {{
            locale === 'zh'
              ? (batchProxyBusy ? '处理中...' : `均衡分配代理 (${selectedAccountNames.length})`)
              : (batchProxyBusy ? 'Working...' : `Auto-Assign (${selectedAccountNames.length})`)
          }}
        </button>
        <button
          type="button"
          :disabled="batchProxyBusy || selectedAccountNames.length === 0"
          @click="handleBatchClearProxies"
          class="h-8 px-3 rounded text-xs tg-btn-secondary !text-rose-400 hover:!border-rose-500/45 disabled:opacity-50"
        >
          {{ locale === 'zh' ? `清空绑定代理 (${selectedAccountNames.length})` : `Clear Proxies (${selectedAccountNames.length})` }}
        </button>
        <button
          type="button"
          @click="showBatchProxyPanel = false"
          class="h-8 px-2.5 rounded text-xs tg-btn-secondary"
        >
          {{ locale === 'zh' ? '收起' : 'Close' }}
        </button>
      </div>
    </div>

    <!-- Compact Batch Tagging Inline Panel -->
    <div
      v-if="showBatchTagPanel"
      class="rounded tg-panel px-3 py-2.5 space-y-2.5 text-xs"
    >
      <div class="flex flex-wrap items-start justify-between gap-2">
        <div class="space-y-0.5 min-w-0">
          <div class="font-medium text-[var(--tg-text)]">
            {{ locale === 'zh' ? '批量管理分组标签' : 'Batch Manage Account Tags' }}
          </div>
          <div class="text-[11px] text-[var(--tg-muted)]">
            {{
              locale === 'zh'
                ? '给勾选账号打 #分组标签（如 主力、美区），方便在工作流中直接按 #标签 批量绑定执行账号。'
                : 'Group selected accounts with #tags (e.g. main, us) to bind them in workflows at once.'
            }}
          </div>
        </div>
        <div class="flex items-center gap-2 shrink-0 text-[11px]">
          <span class="font-mono text-[var(--tg-muted)]">
            {{ locale === 'zh' ? `已选 ${selectedAccountNames.length}/${filteredAccounts.length}` : `${selectedAccountNames.length}/${filteredAccounts.length}` }}
          </span>
          <button type="button" @click="toggleSelectAllFilteredAccounts" class="text-[var(--tg-accent)] hover:underline cursor-pointer">
            {{ allFilteredAccountsSelected ? (locale === 'zh' ? '取消全选' : 'None') : (locale === 'zh' ? '全选当前' : 'All') }}
          </button>
          <button v-if="selectedAccountNames.length > 0" type="button" @click="clearAccountSelection" class="text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer">
            {{ locale === 'zh' ? '清空' : 'Clear' }}
          </button>
        </div>
      </div>
      <div class="flex flex-col sm:flex-row sm:items-center gap-2 pt-2 border-t border-[var(--tg-divider)]">
        <input
          v-model="batchTagAdd"
          type="text"
          :placeholder="locale === 'zh' ? '添加标签（逗号分隔，如：主力, 美区）' : 'Add tags (comma-separated)'"
          class="tg-input h-8 px-2.5 rounded text-xs flex-1 min-w-0"
        />
        <input
          v-model="batchTagRemove"
          type="text"
          :placeholder="locale === 'zh' ? '移除标签（逗号分隔，选填）' : 'Remove tags (optional)'"
          class="tg-input h-8 px-2.5 rounded text-xs flex-1 min-w-0"
        />
        <div class="flex items-center justify-end gap-1.5 shrink-0">
          <button
            type="button"
            @click="handleBatchUpdateTags"
            :disabled="batchTagSaving || selectedAccountNames.length === 0"
            class="h-8 px-3 rounded text-xs font-medium tg-accent-btn disabled:opacity-50"
          >
            {{
              locale === 'zh'
                ? (batchTagSaving ? '应用中...' : `应用到 ${selectedAccountNames.length} 个账号`)
                : (batchTagSaving ? 'Applying...' : `Apply (${selectedAccountNames.length})`)
            }}
          </button>
          <button
            type="button"
            @click="showBatchTagPanel = false"
            class="h-8 px-2.5 rounded text-xs tg-btn-secondary"
          >
            {{ locale === 'zh' ? '收起' : 'Close' }}
          </button>
        </div>
      </div>
    </div>

    <!-- Quick Tag Filter Strip (single scrollable row on mobile) -->
    <div
      v-if="allAccountTags.length > 0"
      class="flex items-center gap-1.5 overflow-x-auto no-scrollbar sm:flex-wrap px-0.5 text-[11px]"
    >
      <span class="text-[var(--tg-muted)] mr-0.5 shrink-0 whitespace-nowrap">{{ locale === 'zh' ? '标签:' : 'Tags:' }}</span>
      <button
        type="button"
        @click="tagFilter = ''"
        class="px-2 py-0.5 rounded border transition-colors cursor-pointer shrink-0 whitespace-nowrap"
        :class="
          !tagFilter
            ? 'border-[var(--tg-accent)] bg-[var(--tg-accent)]/15 text-[var(--tg-accent)] font-medium'
            : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
        "
      >
        {{ locale === 'zh' ? '全部' : 'All' }}
      </button>
      <button
        v-for="tg in allAccountTags"
        :key="`tf_${tg}`"
        type="button"
        @click="tagFilter = tagFilter.toLowerCase() === tg.toLowerCase() ? '' : tg"
        class="px-2 py-0.5 rounded border transition-colors cursor-pointer shrink-0 whitespace-nowrap"
        :class="
          tagFilter.toLowerCase() === tg.toLowerCase()
            ? 'border-[var(--tg-accent)] bg-[var(--tg-accent)]/15 text-[var(--tg-accent)] font-medium'
            : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
        "
      >
        #{{ tg }}
      </button>
    </div>

    <!-- Page Loading -->
    <div v-if="pageLoading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-emerald-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
    </div>

    <!-- Empty State -->
    <div v-else-if="accounts.length === 0" class="rounded tg-panel px-6 py-16 text-center text-xs text-[var(--tg-muted)]">
      {{ t('accounts.empty') }}
    </div>

    <!-- Empty Search/Filter State -->
    <div v-else-if="filteredAccounts.length === 0" class="rounded tg-panel px-6 py-14 text-center text-xs text-[var(--tg-muted)]">
      {{ locale === 'zh' ? '无匹配账号' : 'No matching accounts' }}
    </div>

    <!-- Account Grid (adaptive centered cards, crisp flat style) -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3 pb-4">
      <div
        v-for="acc in filteredAccounts" :key="acc.id"
        class="group relative flex flex-col p-3 sm:p-4 rounded tg-panel hover:border-[var(--tg-border-strong)] transition-all"
        :class="[
          isAccountSelected(acc.name)
            ? '!border-[var(--tg-accent)] bg-[var(--tg-accent)]/[0.03]'
            : acc.status === 'error' ? '!border-rose-500/40' : ''
        ]"
      >
        <div class="flex justify-between items-start gap-2 mb-2 sm:mb-3">
          <div class="flex items-center gap-2.5 min-w-0 flex-1">
            <button
              type="button"
              @click.stop="toggleAccountSelection(acc.name)"
              class="w-4 h-4 rounded border flex items-center justify-center transition-colors shrink-0 cursor-pointer"
              :class="
                isAccountSelected(acc.name)
                  ? 'bg-emerald-500 border-emerald-500 text-slate-950 opacity-100'
                  : (showBatchTagPanel || showBatchProxyPanel || selectedAccountNames.length > 0)
                    ? 'border-[var(--tg-border-strong)] opacity-100 hover:border-emerald-400'
                    : 'border-[var(--tg-border-strong)] opacity-45 group-hover:opacity-100 hover:border-emerald-400'
              "
              :aria-label="locale === 'zh' ? `选择账号 ${acc.name}` : `Select account ${acc.name}`"
              :aria-pressed="isAccountSelected(acc.name)"
            >
              <Check v-if="isAccountSelected(acc.name)" class="w-3 h-3 stroke-[3]" />
            </button>
            <div class="w-9 h-9 shrink-0 rounded bg-[var(--tg-subtle)] flex items-center justify-center text-xs text-emerald-400 font-semibold font-mono border border-[var(--tg-border)] overflow-hidden">
              <img 
                v-if="acc.avatarUrl" 
                :src="acc.avatarUrl" 
                :alt="acc.name"
                loading="lazy"
                decoding="async"
                class="w-full h-full object-cover"
              />
              <span v-else>{{ acc.name.substring(0, 2) }}</span>
            </div>
            <div class="min-w-0">
              <div class="text-[13px] font-medium text-[var(--tg-text)] truncate" :title="acc.name">{{ acc.name }}</div>
              <div v-if="acc.remark" class="text-[11px] text-[var(--tg-muted)] mt-0.5 font-mono truncate" :title="acc.remark">{{ acc.remark }}</div>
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
              <span>{{ getAccountStatusLabel(acc) }}</span>
            </span>
          </div>
        </div>

        <!-- Explicit Error Detail Banner (shown immediately when check fails or session expires) -->
        <div
          v-if="acc.status === 'error' && getAccountErrorMessage(acc)"
          class="mb-3 px-2.5 py-1.5 rounded bg-rose-500/[0.08] border border-rose-500/20 flex items-center justify-between gap-2 text-[11px] text-rose-300"
        >
          <span class="truncate font-mono" :title="getAccountErrorMessage(acc)">{{ getAccountErrorMessage(acc) }}</span>
          <button
            v-if="acc.raw?.needs_relogin"
            type="button"
            @click="handleRelogin(acc.name)"
            class="shrink-0 text-[10px] font-medium text-rose-400 underline hover:text-rose-300 cursor-pointer"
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
            class="px-1.5 py-0.5 rounded border truncate max-w-[140px]"
            :class="
              diagnosticsMap[acc.name].proxy_degraded
                ? 'bg-amber-500/12 border-amber-500/30 text-amber-300'
                : 'bg-[var(--tg-subtle)] border-[var(--tg-border)] text-[var(--tg-text)]/80'
            "
          >
            {{ diagnosticsMap[acc.name].proxy_label || 'Proxy' }}<template v-if="diagnosticsMap[acc.name].proxy_health_score !== null && diagnosticsMap[acc.name].proxy_health_score !== undefined"> · {{ diagnosticsMap[acc.name].proxy_health_score }}</template>
          </span>
          <span
            v-if="diagnosticsMap[acc.name].warnings?.length"
            :title="diagnosticsMap[acc.name].warnings.map(localizeDiagnosticWarning).join(' · ')"
            class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-500/12 text-amber-300 font-sans"
          >
            <AlertTriangle class="w-2.5 h-2.5 shrink-0" />
            <span class="truncate max-w-[110px]">{{ localizeDiagnosticWarning(diagnosticsMap[acc.name].warnings[0]) }}</span>
          </span>
          <span
            v-if="acc.raw?.spambot_status"
            :title="acc.raw?.spambot_message || ''"
            class="px-1.5 py-0.5 rounded border"
            :class="acc.raw.spambot_status === 'clean' ? 'bg-emerald-500/10 border-emerald-500/20 text-emerald-400' : acc.raw.spambot_status === 'limited' ? 'bg-amber-500/10 border-amber-500/20 text-amber-300' : acc.raw.spambot_status === 'banned' ? 'bg-rose-500/10 border-rose-500/20 text-rose-400' : 'bg-[var(--tg-subtle)] border-[var(--tg-border)] text-[var(--tg-muted)]'"
          >
            SpamBot: {{ acc.raw.spambot_status }}
          </span>
          <button
            v-for="tag in (acc.raw?.tags || [])"
            :key="tag"
            type="button"
            @click="tagFilter = tagFilter.toLowerCase() === String(tag).toLowerCase() ? '' : String(tag)"
            class="px-1.5 py-0.5 rounded bg-[var(--tg-accent)]/10 border border-[var(--tg-accent)]/25 text-[var(--tg-accent)] font-sans hover:bg-[var(--tg-accent)]/20 transition-colors cursor-pointer"
          >
            #{{ tag }}
          </button>
          <button
            v-if="acc.raw?.is_quarantined"
            type="button"
            @click="handleUnquarantine(acc.name)"
            :title="acc.raw?.quarantine_reason || ''"
            class="px-1.5 py-0.5 rounded border border-rose-500/35 bg-rose-500/12 text-rose-300 hover:bg-rose-500/25 transition-colors cursor-pointer"
          >
            {{ t('accounts.quarantined') }} · {{ t('accounts.unquarantine') }}
          </button>
        </div>

        <!-- Actions -->
        <div class="mt-auto pt-2.5 sm:pt-3 border-t border-[var(--tg-divider)] space-y-2">
          <div class="grid grid-cols-4 gap-1.5">
            <button @click="handleCheck(acc.name)" :disabled="checkingAccount === acc.name" class="tg-btn-secondary flex items-center justify-center gap-1 h-7.5 px-1.5 rounded text-[11px] disabled:opacity-50" :title="t('accounts.checkStatus')">
              <svg v-if="checkingAccount === acc.name" class="animate-spin w-3 h-3 shrink-0" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
              <Play v-else class="w-3 h-3 shrink-0 text-emerald-400" />
              <span>{{ t('accounts.check') }}</span>
            </button>
            <button @click="handleSpambotCheck(acc.name)" :disabled="checkingSpambot === acc.name" class="tg-btn-secondary flex items-center justify-center gap-1 h-7.5 px-1.5 rounded text-[11px] disabled:opacity-50" :title="locale === 'zh' ? '探测 @SpamBot 双向限制' : 'Check @SpamBot'">
              <span>{{ checkingSpambot === acc.name ? '...' : (locale === 'zh' ? '双向' : 'Spam') }}</span>
            </button>
            <button @click="goTasks(acc.name)" class="tg-btn-secondary flex items-center justify-center gap-1 h-7.5 px-1.5 rounded text-[11px]" :title="t('accounts.viewTasks')">
              <Zap class="w-3 h-3 shrink-0 text-[var(--tg-muted)]" />
              <span>{{ t('accounts.tasks') }}</span>
            </button>
            <button @click="goLogs(acc.name)" class="tg-btn-secondary flex items-center justify-center gap-1 h-7.5 px-1.5 rounded text-[11px]" :title="t('accounts.viewLogs')">
              <FileText class="w-3 h-3 shrink-0 text-[var(--tg-muted)]" />
              <span>{{ t('accounts.logs') }}</span>
            </button>
          </div>
          <div class="flex items-center justify-between gap-1.5">
            <button @click="openVarsModal(acc)" class="tg-dock-btn inline-flex items-center gap-1 h-7 px-2 text-[11px] rounded" :title="locale === 'zh' ? '配置账号自定义变量 ({var.键名})' : 'Account Custom Variables'">
              <SlidersHorizontal class="w-3 h-3" />
              <span>{{ locale === 'zh' ? '变量' : 'Vars' }}{{ acc.varsCount > 0 ? ` (${acc.varsCount})` : '' }}</span>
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
      :batchImportForm="batchImportForm"
      :importLoading="importLoading"
      :varsTargetAccount="varsTargetAccount"
      :varsRows="varsRows"
      :varsSaving="varsSaving"
      v-model:showImportModal="showImportModal"
      v-model:showVarsModal="showVarsModal"
      @import-session="handleImportSession"
      @import-sessions-batch="handleImportSessionsBatch"
      @add-var-row="addVarRow"
      @remove-var-row="removeVarRow"
      @save-account-vars="handleSaveAccountVars"
    />

    <!-- Modals -->
    <AddAccountModal :isOpen="showAddModal" :initialMethod="initialMethod" :initialAccountName="initialAccountName" @close="showAddModal = false" @success="loadAccounts" />
    <EditAccountModal :isOpen="showEditModal" :account="editingAccount" @close="showEditModal = false" @success="loadAccounts" @relogin="handleRelogin" />
    <AccountBatchVarsModal
      v-if="showBatchVarsModal"
      :isOpen="showBatchVarsModal"
      @close="showBatchVarsModal = false"
      @saved="loadAccounts"
    />
  </div>
</template>
