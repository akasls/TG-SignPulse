<script setup lang="ts">
import { getAuthToken } from '../../lib/jwt'
import { ref, onMounted } from 'vue'
import { History, RotateCcw, Trash2, Archive, HardDrive, Sparkles, ShieldCheck, Database } from 'lucide-vue-next'
import {
  exportAllConfigs,
  importAllConfigs,
  listConfigSnapshots,
  createConfigSnapshot,
  restoreConfigSnapshot,
  deleteConfigSnapshot,
  listSqliteBackups,
  triggerSqliteBackup,
  deleteSqliteBackup,
  restoreSqliteBackup,
  getStorageStats,
  runStorageCleanup,
  type ConfigSnapshotItem,
  type SqliteBackupItem,
  type StorageStatsResponse,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { useConfirm } from '../../composables/useConfirm'

const props = defineProps<{
  logDays: number
}>()

const emit = defineEmits<{
  (e: 'restored'): void
}>()

const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const dataLoading = ref(false)
const snapshots = ref<ConfigSnapshotItem[]>([])
const snapshotsLoading = ref(false)
const snapshotCreating = ref(false)
const snapshotRestoringId = ref<string | null>(null)
const snapshotLabel = ref('')

const sqliteBackups = ref<SqliteBackupItem[]>([])
const sqliteBackingUp = ref(false)
const sqliteRestoringFile = ref<string | null>(null)
const sqliteDeletingFile = ref<string | null>(null)

const storageStats = ref<StorageStatsResponse | null>(null)
const storageCleaning = ref(false)

const formatSnapshotTime = (iso: string) => {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(locale.value === 'zh' ? 'zh-CN' : 'en-US', { hour12: false })
}

const formatBytes = (bytes: number) => {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`
  return `${(bytes / 1024).toFixed(1)} KB`
}

const storageBarColor = (key: string) => {
  switch (key) {
    case 'sessions':
      return 'bg-blue-500'
    case 'logs_history':
      return 'bg-emerald-500'
    case 'backups':
      return 'bg-amber-500'
    case 'cache':
      return 'bg-rose-400'
    default:
      return 'bg-slate-500'
  }
}

const loadSnapshots = async () => {
  const token = getAuthToken()
  if (!token) return
  snapshotsLoading.value = true
  try {
    const rows = await listConfigSnapshots(token)
    snapshots.value = Array.isArray(rows) ? rows : []
  } catch (e) {
    console.error('Failed to load config snapshots', e)
  } finally {
    snapshotsLoading.value = false
  }
}

const loadSqliteBackups = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    const rows = await listSqliteBackups(token)
    sqliteBackups.value = Array.isArray(rows) ? rows : []
  } catch (e) {
    console.error('Failed to load sqlite backups', e)
  }
}

const loadStorageStats = async () => {
  const token = getAuthToken()
  if (!token) return
  try {
    storageStats.value = await getStorageStats(token)
  } catch (e) {
    console.error('Failed to load storage stats', e)
  }
}

const handleTriggerSqliteBackup = async () => {
  const token = getAuthToken()
  if (!token || sqliteBackingUp.value) return
  sqliteBackingUp.value = true
  try {
    const res = await triggerSqliteBackup(token)
    sqliteBackups.value = Array.isArray(res.items) ? res.items : sqliteBackups.value
    toast.success(
      res.created
        ? (locale.value === 'zh' ? `已创建数据库热备：${res.created.filename}` : `Database backup created: ${res.created.filename}`)
        : (locale.value === 'zh' ? '数据库热备已完成' : 'Database backup completed')
    )
    await loadStorageStats()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '数据库热备失败' : 'Database backup failed'))
  } finally {
    sqliteBackingUp.value = false
  }
}

const handleRestoreSqliteBackup = async (item: SqliteBackupItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '确认回滚 SQLite 数据库？' : 'Restore SQLite database?',
    message:
      locale.value === 'zh'
        ? `即将使用热备「${item.filename}」覆盖当前数据库（系统会先自动备份当前库以防误操作）。`
        : `Restore database from "${item.filename}"? A safety backup of the current DB will be created first.`,
    confirmText: locale.value === 'zh' ? '确认回滚' : 'Restore',
    danger: true,
  })
  if (!ok) return
  const token = getAuthToken()
  if (!token || sqliteRestoringFile.value) return
  sqliteRestoringFile.value = item.filename
  try {
    const res = await restoreSqliteBackup(token, item.filename)
    sqliteBackups.value = Array.isArray(res.items) ? res.items : sqliteBackups.value
    toast.success(
      locale.value === 'zh'
        ? `已恢复数据库：${res.restored}`
        : `Database restored from ${res.restored}`
    )
    emit('restored')
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '数据库回滚失败' : 'Database restore failed'))
  } finally {
    sqliteRestoringFile.value = null
  }
}

const handleDeleteSqliteBackup = async (item: SqliteBackupItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '删除数据库热备？' : 'Delete SQLite backup?',
    message: locale.value === 'zh' ? `确认删除热备文件「${item.filename}」？` : `Delete backup file "${item.filename}"?`,
    confirmText: locale.value === 'zh' ? '确认删除' : 'Delete',
    danger: true,
  })
  if (!ok) return
  const token = getAuthToken()
  if (!token || sqliteDeletingFile.value) return
  sqliteDeletingFile.value = item.filename
  try {
    const res = await deleteSqliteBackup(token, item.filename)
    sqliteBackups.value = Array.isArray(res.items) ? res.items : sqliteBackups.value.filter((x) => x.filename !== item.filename)
    toast.success(locale.value === 'zh' ? '已删除热备文件' : 'Backup deleted')
    await loadStorageStats()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '删除失败' : 'Delete failed'))
  } finally {
    sqliteDeletingFile.value = null
  }
}

const handleCreateSnapshot = async () => {
  const token = getAuthToken()
  if (!token || snapshotCreating.value) return
  snapshotCreating.value = true
  try {
    await createConfigSnapshot(token, snapshotLabel.value.trim())
    snapshotLabel.value = ''
    toast.success(locale.value === 'zh' ? '已创建配置快照' : 'Configuration snapshot created')
    await loadSnapshots()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '创建快照失败' : 'Failed to create snapshot'))
  } finally {
    snapshotCreating.value = false
  }
}

const handleRestoreSnapshot = async (snap: ConfigSnapshotItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '回滚配置快照' : 'Restore Snapshot',
    message:
      locale.value === 'zh'
        ? `确定要回滚到「${snap.label || snap.id}」（${formatSnapshotTime(snap.created_at)}）吗？当前同名工作流与全局设置将被覆盖。`
        : `Restore snapshot "${snap.label || snap.id}"? Matching workflows and global settings will be overwritten.`,
    danger: true,
  })
  if (!ok) return
  const token = getAuthToken()
  if (!token) return
  snapshotRestoringId.value = snap.id
  try {
    const res = await restoreConfigSnapshot(token, snap.id)
    toast.success(res.message || (locale.value === 'zh' ? '快照已回滚' : 'Snapshot restored'))
    emit('restored')
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '回滚失败' : 'Restore failed'))
  } finally {
    snapshotRestoringId.value = null
  }
}

const handleDeleteSnapshot = async (snap: ConfigSnapshotItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '删除配置快照' : 'Delete Snapshot',
    message:
      locale.value === 'zh'
        ? `确定删除快照「${snap.label || snap.id}」吗？`
        : `Delete snapshot "${snap.label || snap.id}"?`,
    danger: true,
  })
  if (!ok) return
  const token = getAuthToken()
  if (!token) return
  try {
    await deleteConfigSnapshot(token, snap.id)
    toast.success(locale.value === 'zh' ? '已删除快照' : 'Snapshot deleted')
    await loadSnapshots()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '删除快照失败' : 'Failed to delete snapshot'))
  }
}

const handleExport = async () => {
  const token = getAuthToken()
  dataLoading.value = true
  try {
    const jsonStr = await exportAllConfigs(token)
    const blob = new Blob([jsonStr], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `tg-signpulse-export-${new Date().toISOString().split('T')[0]}.json`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    toast.success(t('settings.exportSuccess'))
  } catch (e: any) {
    toast.error(e.message || t('settings.exportFailed'))
  } finally {
    dataLoading.value = false
  }
}

const handleImport = async (e: Event) => {
  const target = e.target as HTMLInputElement
  if (!target.files || !target.files[0]) return
  const file = target.files[0]
  target.value = ''
  if (file.size > 2 * 1024 * 1024) {
    toast.error(locale.value === 'zh' ? '导入文件不能超过 2MB' : 'Import file exceeds 2MB limit')
    return
  }
  const reader = new FileReader()
  reader.onload = async (ev) => {
    const jsonStr = ev.target?.result as string
    const token = getAuthToken()
    dataLoading.value = true
    try {
      await importAllConfigs(token, jsonStr, true)
      toast.success(t('settings.importSuccess'))
      emit('restored')
    } catch (err: any) {
      toast.error(err.message || t('settings.importFailed'))
    } finally {
      dataLoading.value = false
    }
  }
  reader.readAsText(file)
}

const handleStorageCleanup = async () => {
  const token = getAuthToken()
  if (!token || storageCleaning.value) return
  storageCleaning.value = true
  try {
    const res = await runStorageCleanup(token, {
      clear_cache: true,
      trim_history_days: props.logDays || 30,
      vacuum_db: true,
    })
    storageStats.value = res.stats
    const freedKb = (res.freed_bytes / 1024).toFixed(1)
    toast.success(
      locale.value === 'zh'
        ? `瘦身完成：清理缓存 ${res.removed_files} 项、过期日志 ${res.pruned_entries} 条，释放 ${freedKb} KB`
        : `Cleanup done: ${res.removed_files} cache file(s), ${res.pruned_entries} log(s), freed ${freedKb} KB`
    )
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '存储瘦身失败' : 'Storage cleanup failed'))
  } finally {
    storageCleaning.value = false
  }
}

onMounted(() => {
  Promise.all([loadSnapshots(), loadSqliteBackups(), loadStorageStats()])
})
</script>

<template>
  <section class="rounded-lg tg-panel p-4 sm:p-5 space-y-5">
    <div class="p-2.5 sm:p-3 rounded-md bg-emerald-500/8 border border-emerald-500/20 flex items-start sm:items-center gap-2 text-[11px] sm:text-xs text-emerald-300">
      <ShieldCheck class="w-4 h-4 shrink-0 mt-0.5 sm:mt-0" />
      <span>{{ locale === 'zh' ? '安全保护：导出的配置 JSON 已自动脱敏，不包含账号 Session 凭据、API 密钥或代理密码。' : 'Security: Exported config JSON is scrubbed and never includes account sessions, API keys, or proxy passwords.' }}</span>
    </div>

    <div class="border-b border-[var(--tg-border)] pb-3 flex flex-wrap items-center justify-between gap-2.5">
      <div class="min-w-0">
        <h2 class="text-xs sm:text-sm font-semibold text-[var(--tg-text)]">{{ t('settings.dataManagement') }}</h2>
        <p class="text-[11px] text-[var(--tg-muted)] mt-0.5">{{ t('settings.dataManagementDesc') }}</p>
      </div>
      <div class="flex flex-wrap items-center gap-2 w-full sm:w-auto">
        <button
          @click="handleExport"
          :disabled="dataLoading"
          class="flex-1 sm:flex-none h-8 px-3.5 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-50"
        >
          {{ dataLoading ? t('settings.processing') : t('settings.exportJson') }}
        </button>

        <label
          class="flex-1 sm:flex-none inline-flex items-center justify-center h-8 px-3.5 rounded-md text-xs font-medium text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-[var(--tg-border-strong)] transition-colors cursor-pointer"
          :class="dataLoading ? 'opacity-50 pointer-events-none' : ''"
        >
          <span>{{ t('settings.importJson') }}</span>
          <input
            type="file"
            accept="application/json"
            @change="handleImport"
            class="hidden"
            :disabled="dataLoading"
          />
        </label>
      </div>
    </div>

    <!-- 本地配置快照与一键回滚 -->
    <div class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <History class="w-4 h-4 text-blue-400" />
          <div>
            <h3 class="text-xs font-semibold text-[var(--tg-text)]">
              {{ locale === 'zh' ? '配置快照与一键回滚（最多保留 10 份）' : 'Configuration Snapshots & Rollback (Last 10)' }}
            </h3>
            <p class="text-[11px] text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '批量修改任务前留存一份快照，出问题可秒级恢复全部工作流与设置。' : 'Save a point-in-time snapshot before bulk edits for instant rollback.' }}
            </p>
          </div>
        </div>
        <div class="flex items-center gap-2 w-full sm:w-auto">
          <input
            v-model="snapshotLabel"
            type="text"
            maxlength="80"
            :placeholder="locale === 'zh' ? '快照备注（可选，如：批量修改前）' : 'Optional note (e.g. before edits)'"
            @keydown.enter.prevent="handleCreateSnapshot"
            class="flex-1 sm:w-64 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-1.5 text-xs outline-none focus:border-blue-500"
          />
          <button
            type="button"
            @click="handleCreateSnapshot"
            :disabled="snapshotCreating"
            class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md text-xs font-medium tg-accent-btn shrink-0 disabled:opacity-50"
          >
            <Archive class="w-3.5 h-3.5" />
            <span>{{ snapshotCreating ? (locale === 'zh' ? '创建中...' : 'Saving...') : (locale === 'zh' ? '创建快照' : 'Create Snapshot') }}</span>
          </button>
        </div>
      </div>

      <div v-if="snapshotsLoading" class="py-6 text-center text-xs text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '正在加载本地快照...' : 'Loading snapshots...' }}
      </div>

      <div
        v-else-if="snapshots.length === 0"
        class="rounded-md border border-dashed border-[var(--tg-border)] bg-[var(--tg-subtle)]/60 px-4 py-5 text-center text-xs text-[var(--tg-muted)]"
      >
        {{ locale === 'zh' ? '暂无本地配置快照，点击右上角「创建快照」即可备份当前全部工作流与系统设置。' : 'No snapshots yet. Click "Create Snapshot" to save a recovery point.' }}
      </div>

      <div v-else class="divide-y divide-[var(--tg-border)] rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 overflow-hidden">
        <div
          v-for="snap in snapshots"
          :key="snap.id"
          class="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 hover:bg-[var(--tg-subtle)] transition-colors"
        >
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-xs font-medium text-[var(--tg-text)] truncate">
                {{ snap.label || (locale === 'zh' ? '手动配置快照' : 'Manual Snapshot') }}
              </span>
              <span class="text-[10px] font-mono px-1.5 py-0.5 rounded-md bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
                {{ snap.id }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-2.5 mt-1 text-[11px] text-[var(--tg-muted)]">
              <span class="font-mono">{{ formatSnapshotTime(snap.created_at) }}</span>
              <span>·</span>
              <span>{{ locale === 'zh' ? `工作流 ${snap.workflows_count}` : `${snap.workflows_count} workflows` }}</span>
              <span v-if="snap.sign_tasks_count > 0">· {{ locale === 'zh' ? `旧签到 ${snap.sign_tasks_count}` : `${snap.sign_tasks_count} legacy` }}</span>
              <span>· {{ formatBytes(snap.size_bytes) }}</span>
            </div>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              @click="handleRestoreSnapshot(snap)"
              :disabled="snapshotRestoringId === snap.id"
              class="inline-flex items-center gap-1 h-7 px-2.5 rounded-md text-[11px] font-medium bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-blue-500 hover:text-blue-400 transition-colors disabled:opacity-50"
            >
              <RotateCcw class="w-3 h-3" />
              <span>{{ snapshotRestoringId === snap.id ? (locale === 'zh' ? '回滚中...' : 'Restoring...') : (locale === 'zh' ? '一键回滚' : 'Restore') }}</span>
            </button>
            <button
              type="button"
              @click="handleDeleteSnapshot(snap)"
              :aria-label="locale === 'zh' ? '删除快照' : 'Delete snapshot'"
              class="h-7 w-7 inline-flex items-center justify-center rounded-md text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/10 transition-colors"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- SQLite 轮转热备 -->
    <div class="pt-5 border-t border-[var(--tg-border)] space-y-2.5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <Database class="w-4 h-4 text-blue-400" />
          <div>
            <h3 class="text-xs font-semibold text-[var(--tg-text)]">
              {{ locale === 'zh' ? 'SQLite 数据库自动热备（保留最近 7 份）' : 'SQLite Rolling Backups (Last 7)' }}
            </h3>
            <p class="text-[11px] text-[var(--tg-muted)] font-mono">
              <template v-if="sqliteBackups.length > 0">
                {{ locale === 'zh'
                  ? `最近热备：${formatSnapshotTime(sqliteBackups[0].modified_at)} · ${formatBytes(sqliteBackups[0].size_bytes)}（共 ${sqliteBackups.length} 份）`
                  : `Latest: ${formatSnapshotTime(sqliteBackups[0].modified_at)} · ${formatBytes(sqliteBackups[0].size_bytes)} (${sqliteBackups.length} total)` }}
              </template>
              <template v-else>
                {{ locale === 'zh' ? '每日 03:00 自动执行在线热备，也可在升级前手动触发' : 'Auto-runs daily at 03:00, or trigger manually before upgrades' }}
              </template>
            </p>
          </div>
        </div>
        <button
          type="button"
          @click="handleTriggerSqliteBackup"
          :disabled="sqliteBackingUp"
          class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md text-xs font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-blue-500 hover:text-blue-400 transition-colors disabled:opacity-50"
        >
          <Database class="w-3.5 h-3.5" />
          <span>{{ sqliteBackingUp ? (locale === 'zh' ? '热备中...' : 'Backing up...') : (locale === 'zh' ? '立即热备' : 'Backup Now') }}</span>
        </button>
      </div>
      <div
        v-if="sqliteBackups.length > 0"
        class="rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40 divide-y divide-[var(--tg-border)] max-h-44 overflow-y-auto"
      >
        <div
          v-for="item in sqliteBackups"
          :key="item.filename"
          class="px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs"
        >
          <div class="min-w-0">
            <div class="font-mono text-[11px] text-[var(--tg-text)] truncate">{{ item.filename }}</div>
            <div class="text-[10px] font-mono text-[var(--tg-muted)]">
              {{ formatSnapshotTime(item.modified_at) }} · {{ formatBytes(item.size_bytes) }}
            </div>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              @click="handleRestoreSqliteBackup(item)"
              :disabled="sqliteRestoringFile === item.filename"
              class="inline-flex items-center gap-1 h-7 px-2.5 rounded-md text-[11px] font-medium bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-blue-500 hover:text-blue-400 transition-colors disabled:opacity-50"
            >
              <RotateCcw class="w-3 h-3" />
              <span>{{ sqliteRestoringFile === item.filename ? (locale === 'zh' ? '恢复中...' : 'Restoring...') : (locale === 'zh' ? '恢复' : 'Restore') }}</span>
            </button>
            <button
              type="button"
              @click="handleDeleteSqliteBackup(item)"
              :disabled="sqliteDeletingFile === item.filename"
              :aria-label="locale === 'zh' ? '删除热备' : 'Delete backup'"
              class="h-7 w-7 inline-flex items-center justify-center rounded-md text-[var(--tg-muted)] hover:text-rose-400 hover:bg-rose-500/10 transition-colors disabled:opacity-50"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- VPS 存储空间分析与一键瘦身 -->
    <div
      v-if="storageStats"
      class="pt-5 border-t border-[var(--tg-border)] space-y-3"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <HardDrive class="w-4 h-4 text-blue-400" />
          <div>
            <h3 class="text-xs font-semibold text-[var(--tg-text)]">
              {{ locale === 'zh' ? 'VPS 存储空间占用与一键瘦身' : 'VPS Storage Footprint & Cleanup' }}
            </h3>
            <p class="text-[11px] text-[var(--tg-muted)] font-mono">
              {{ locale === 'zh' ? `总计 ${storageStats.total_mb} MB（${storageStats.file_count} 个文件）` : `Total ${storageStats.total_mb} MB (${storageStats.file_count} files)` }}
            </p>
          </div>
        </div>
        <button
          type="button"
          @click="handleStorageCleanup"
          :disabled="storageCleaning"
          class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md text-xs font-medium bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] hover:border-blue-600 hover:text-blue-400 transition-colors disabled:opacity-50"
        >
          <Sparkles class="w-3.5 h-3.5" />
          <span>{{ storageCleaning ? (locale === 'zh' ? '瘦身中...' : 'Cleaning...') : (locale === 'zh' ? '清理缓存并压缩数据库' : 'Clean Cache & Vacuum DB') }}</span>
        </button>
      </div>

      <div class="h-2.5 w-full rounded-full overflow-hidden bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex">
        <div
          v-for="cat in storageStats.categories"
          :key="cat.key"
          v-show="cat.bytes > 0"
          :title="`${cat.label}: ${formatBytes(cat.bytes)} (${cat.file_count})`"
          :class="storageBarColor(cat.key)"
          :style="{ width: `${Math.max(2, (cat.bytes / Math.max(storageStats.total_bytes, 1)) * 100)}%` }"
          class="h-full transition-all"
        />
      </div>

      <div class="grid grid-cols-2 sm:grid-cols-5 gap-2">
        <div
          v-for="cat in storageStats.categories"
          :key="cat.key"
          class="px-2.5 py-2 rounded-md bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] flex flex-col gap-0.5"
        >
          <div class="flex items-center gap-1.5 text-[11px] text-[var(--tg-muted)]">
            <span class="w-2 h-2 rounded-full shrink-0" :class="storageBarColor(cat.key)" />
            <span class="truncate">{{ cat.label }}</span>
          </div>
          <div class="text-xs font-semibold font-mono text-[var(--tg-text)]">
            {{ formatBytes(cat.bytes) }}
            <span class="text-[10px] font-normal text-[var(--tg-muted)]">({{ cat.file_count }})</span>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
