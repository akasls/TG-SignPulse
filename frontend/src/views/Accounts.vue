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
} from 'lucide-vue-next'
import {
  listAccounts,
  deleteAccount,
  checkAccountsStatus,
  exportAccountSessionString,
  importAccountSessionString,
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
const showAddMenu = ref(false)
const initialMethod = ref<'code' | 'qr'>('code')
const initialAccountName = ref('')
const editingAccount = ref<any>(null)

const checkingAccount = ref('')
const batchChecking = ref(false)
const searchQuery = ref('')
const statusFilter = ref<'all' | 'active' | 'error'>('all')
const tagFilter = ref<string>('')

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
    const res = await listAccounts(token)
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
      </div>
    </div>

    <!-- Page Loading -->
    <div v-if="pageLoading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-gray-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
    </div>

    <!-- Empty State -->
    <div v-else-if="accounts.length === 0" class="flex flex-col items-center justify-center py-20 text-center">
      <div class="w-16 h-16 bg-gray-100 dark:bg-gray-900 border border-gray-200 dark:border-gray-800/60 flex items-center justify-center mb-4">
        <svg class="w-8 h-8 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z"/></svg>
      </div>
      <p class="text-sm text-gray-900 dark:text-gray-100 font-medium mb-1">{{ t('accounts.empty') }}</p>
      <p class="text-xs text-gray-500">{{ t('accounts.emptyHint') }}</p>
    </div>

    <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-4 pb-20">
      <div
        v-for="acc in filteredAccounts" :key="acc.id"
        class="group relative flex flex-col p-5 rounded-2xl tg-panel hover:border-[#0088cc]/50 dark:hover:border-[#5eb5f7]/50 transition-colors"
      >
        <div class="flex justify-between items-start mb-4">
          <div class="flex items-center gap-3 truncate max-w-[70%]">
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

        <!-- Actions -->
        <div class="mt-auto pt-3 border-t border-gray-100 dark:border-gray-800/40 grid grid-cols-6 gap-1">
          <button @click="goChat(acc.name)" class="flex flex-col items-center gap-0.5 py-1.5 text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50 rounded transition-colors" :title="locale === 'zh' ? '进入网页聊天' : 'Open Web Chat'">
            <MessageSquare class="w-3.5 h-3.5" />
            <span class="text-[10px]">{{ locale === 'zh' ? '聊天' : 'Chat' }}</span>
          </button>
          <button @click="handleCheck(acc.name)" :disabled="checkingAccount === acc.name" class="flex flex-col items-center gap-0.5 py-1.5 text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50 rounded transition-colors disabled:opacity-50" :title="t('accounts.checkStatus')">
            <svg v-if="checkingAccount === acc.name" class="animate-spin w-3.5 h-3.5" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
            <Play v-else class="w-3.5 h-3.5" />
            <span class="text-[10px]">{{ t('accounts.check') }}</span>
          </button>
          <button @click="goTasks(acc.name)" class="flex flex-col items-center gap-0.5 py-1.5 text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50 rounded transition-colors" :title="t('accounts.viewTasks')">
            <Zap class="w-3.5 h-3.5" />
            <span class="text-[10px]">{{ t('accounts.tasks') }}</span>
          </button>
          <button @click="goLogs(acc.name)" class="flex flex-col items-center gap-0.5 py-1.5 text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50 rounded transition-colors" :title="t('accounts.viewLogs')">
            <FileText class="w-3.5 h-3.5" />
            <span class="text-[10px]">{{ t('accounts.logs') }}</span>
          </button>
          <button @click="handleExportSession(acc.name)" class="flex flex-col items-center gap-0.5 py-1.5 text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50 rounded transition-colors" :title="locale === 'zh' ? '导出 Session String' : 'Export Session'">
            <KeyRound class="w-3.5 h-3.5" />
            <span class="text-[10px]">Session</span>
          </button>
          <div class="flex items-center justify-center gap-0.5">
            <button @click="openEdit(acc.raw)" class="p-1.5 text-gray-500 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50 rounded transition-colors" :title="t('accounts.edit')">
              <Edit2 class="w-3.5 h-3.5" />
            </button>
            <button @click="handleDelete(acc.name)" class="p-1.5 text-gray-500 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-500/10 rounded transition-colors" :title="t('accounts.deleteBtn')">
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>
    </div>
    
    <!-- FAB for Adding Account -->
    <div class="fixed bottom-6 right-6 lg:bottom-8 lg:right-8 z-40 flex flex-col items-end gap-2">
      <transition enter-active-class="transition duration-200 ease-out" enter-from-class="opacity-0 translate-y-2" enter-to-class="opacity-100 translate-y-0" leave-active-class="transition duration-150 ease-in" leave-from-class="opacity-100 translate-y-0" leave-to-class="opacity-0 translate-y-2">
        <div v-if="showAddMenu" class="flex flex-col gap-1.5 mb-2">
          <button @click="openAddModal('qr')" class="flex items-center gap-2.5 px-4 py-2.5 rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-lg text-xs font-medium text-[var(--tg-text)] hover:border-[#0088cc] transition-all">
            <QrCode class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" /> {{ t('accounts.qrLogin') }}
          </button>
          <button @click="openAddModal('code')" class="flex items-center gap-2.5 px-4 py-2.5 rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-lg text-xs font-medium text-[var(--tg-text)] hover:border-[#0088cc] transition-all">
            <Phone class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" /> {{ t('accounts.codeLogin') }}
          </button>
          <button @click="openImportSessionModal" class="flex items-center gap-2.5 px-4 py-2.5 rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-lg text-xs font-medium text-[var(--tg-text)] hover:border-[#0088cc] transition-all">
            <Upload class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" /> {{ locale === 'zh' ? 'Session String 导入' : 'Import Session String' }}
          </button>
        </div>
      </transition>

      <button
        @click="showAddMenu = !showAddMenu"
        :title="locale === 'zh' ? '添加 Telegram 账号' : 'Add Telegram account'"
        :aria-label="locale === 'zh' ? '添加 Telegram 账号' : 'Add Telegram account'"
        class="w-12 h-12 rounded-full flex items-center justify-center tg-accent-btn shadow-lg hover:shadow-xl hover:-translate-y-0.5 active:scale-95 transition-all duration-200"
      >
        <Plus class="w-5 h-5 transition-transform duration-200" :class="{ 'rotate-45': showAddMenu }" />
      </button>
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

    <!-- Modals -->
    <AddAccountModal :isOpen="showAddModal" :initialMethod="initialMethod" :initialAccountName="initialAccountName" @close="showAddModal = false" @success="loadAccounts" />
    <EditAccountModal :isOpen="showEditModal" :account="editingAccount" @close="showEditModal = false" @success="loadAccounts" @relogin="handleRelogin" />
  </div>
</template>
