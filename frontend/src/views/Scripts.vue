<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import {
  Terminal,
  FolderOpen,
  Play,
  Square,
  Save,
  Plus,
  Trash2,
  RefreshCw,
  KeyRound,
  Workflow,
  Search,
  Upload,
} from 'lucide-vue-next'
import { getAuthToken } from '../lib/jwt'
import {
  getScriptsConfig,
  updateScriptsConfig,
  listScriptFiles,
  readScriptFile,
  saveScriptFile,
  deleteScriptFile,
  startScriptRun,
  getScriptRunStatus,
  stopScriptRun,
  uploadScriptFile,
  createWorkflowFromScript,
  batchCreateWorkflowsFromScripts,
  listScriptEnvs,
  createScriptEnv,
  updateScriptEnv,
  deleteScriptEnv,
  batchImportScriptEnvs,
  type ScriptsConfig,
  type ScriptFileItem,
  type ScriptAsyncRunState,
  type ScriptEnvItem,
} from '../lib/api'
import { useI18n } from '../composables/useI18n'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import Modal from '../components/Modal.vue'

const router = useRouter()
const { locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const activeTab = ref<'files' | 'envs'>('files')
const loading = ref(true)
const config = ref<ScriptsConfig | null>(null)
const dirInput = ref('')
const savingDir = ref(false)

// Script Files State
const files = ref<ScriptFileItem[]>([])
const includeNonRunnable = ref(false)
const fileSearch = ref('')
const folderFilter = ref('')
const selectedPath = ref('')
const editorContent = ref('')
const editorLoading = ref(false)
const editorSaving = ref(false)
const editorDirty = ref(false)

// New Script Modal & Upload
const showNewFileModal = ref(false)
const newFilePath = ref('')
const uploadInputRef = ref<HTMLInputElement | null>(null)
const uploadingFile = ref(false)

// Async Test Run State (polling + stop)
const runningScript = ref(false)
const activeRunId = ref('')
const stoppingScript = ref(false)
const runTimeout = ref(180)
const runExtraEnv = ref('')
const lastRunResult = ref<ScriptAsyncRunState | null>(null)
let runPollTimer: ReturnType<typeof setInterval> | null = null

const stopRunPolling = () => {
  if (runPollTimer) {
    clearInterval(runPollTimer)
    runPollTimer = null
  }
}

// Batch Schedule Modal
const showBatchWfModal = ref(false)
const batchWfSaving = ref(false)
const batchWfForm = ref({
  trigger_mode: 'range' as 'range' | 'daily' | 'manual',
  start_time: '08:00',
  window_minutes: 60,
  stagger_minutes: 5,
  timeout_seconds: 180,
  enabled: true,
})

// Create Scheduled Workflow Modal
const showCreateWfModal = ref(false)
const wfForm = ref({
  name: '',
  trigger_mode: 'range' as 'range' | 'daily' | 'manual',
  schedule_time: '08:30',
  range_start: '08:00',
  range_end: '09:30',
  timeout_seconds: 180,
  enabled: true,
})
const creatingWf = ref(false)

// Env Vars State
const envs = ref<ScriptEnvItem[]>([])
const envSearch = ref('')
const showEnvModal = ref(false)
const editingEnvId = ref<string | null>(null)
const envForm = ref({ name: '', value: '', remark: '', enabled: true })
const savingEnv = ref(false)
const showBatchEnvModal = ref(false)
const batchEnvText = ref('')
const batchEnvOverwrite = ref(true)
const batchEnvSaving = ref(false)

const folders = computed(() => {
  const set = new Set<string>()
  for (const f of files.value) {
    if (f.folder) set.add(f.folder)
  }
  return Array.from(set).sort()
})

const filteredFiles = computed(() => {
  const q = fileSearch.value.trim().toLowerCase()
  return files.value.filter((f) => {
    if (folderFilter.value && f.folder !== folderFilter.value) return false
    if (!q) return true
    return f.path.toLowerCase().includes(q)
  })
})

const runnableFilteredFiles = computed(() => filteredFiles.value.filter((f) => f.runnable))

const filteredEnvs = computed(() => {
  const q = envSearch.value.trim().toLowerCase()
  if (!q) return envs.value
  return envs.value.filter(
    (e) => e.name.toLowerCase().includes(q) || (e.remark || '').toLowerCase().includes(q)
  )
})

const loadAll = async () => {
  const token = getAuthToken()
  if (!token) return
  loading.value = true
  try {
    const [cfg, filesRes, envsRes] = await Promise.all([
      getScriptsConfig(token),
      listScriptFiles(token, includeNonRunnable.value),
      listScriptEnvs(token),
    ])
    config.value = cfg
    dirInput.value = cfg.custom_scripts_dir || cfg.scripts_dir || ''
    files.value = filesRes.items || []
    envs.value = envsRes.items || []
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '加载脚本配置失败' : 'Failed to load scripts'))
  } finally {
    loading.value = false
  }
}

const handleSaveDir = async () => {
  const token = getAuthToken()
  if (!token || savingDir.value) return
  savingDir.value = true
  try {
    const cfg = await updateScriptsConfig(token, dirInput.value.trim())
    config.value = cfg
    dirInput.value = cfg.custom_scripts_dir || cfg.scripts_dir || ''
    selectedPath.value = ''
    editorContent.value = ''
    editorDirty.value = false
    const filesRes = await listScriptFiles(token, includeNonRunnable.value)
    files.value = filesRes.items || []
    toast.success(
      locale.value === 'zh'
        ? `脚本目录已更新（共发现 ${files.value.length} 个脚本）`
        : `Scripts dir updated (${files.value.length} scripts)`
    )
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  } finally {
    savingDir.value = false
  }
}

const openScriptFile = async (relPath: string) => {
  const token = getAuthToken()
  if (!token) return
  selectedPath.value = relPath
  editorLoading.value = true
  lastRunResult.value = null
  try {
    const detail = await readScriptFile(token, relPath)
    editorContent.value = detail.content
    editorDirty.value = false
  } catch (e: any) {
    toast.error(e?.message || 'Read failed')
  } finally {
    editorLoading.value = false
  }
}

const handleSaveScript = async () => {
  const token = getAuthToken()
  if (!token || !selectedPath.value || editorSaving.value) return
  editorSaving.value = true
  try {
    await saveScriptFile(token, selectedPath.value, editorContent.value)
    editorDirty.value = false
    toast.success(locale.value === 'zh' ? `已保存 ${selectedPath.value}` : `Saved ${selectedPath.value}`)
    const filesRes = await listScriptFiles(token, includeNonRunnable.value)
    files.value = filesRes.items || []
  } catch (e: any) {
    toast.error(e?.message || 'Save failed')
  } finally {
    editorSaving.value = false
  }
}

const handleCreateNewFile = async () => {
  const token = getAuthToken()
  const rel = newFilePath.value.trim().replace(/\\/g, '/')
  if (!token || !rel) return
  try {
    const stub = rel.endsWith('.py')
      ? '#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\nimport os\n\nprint("Hello from TG-SignPulse script")\n'
      : rel.endsWith('.js')
        ? '// TG-SignPulse Node.js Script\nconsole.log("Hello from TG-SignPulse script");\n'
        : '#!/bin/sh\necho "Hello from TG-SignPulse script"\n'
    await saveScriptFile(token, rel, stub)
    showNewFileModal.value = false
    newFilePath.value = ''
    await loadAll()
    await openScriptFile(rel)
    toast.success(locale.value === 'zh' ? `已创建 ${rel}` : `Created ${rel}`)
  } catch (e: any) {
    toast.error(e?.message || 'Create failed')
  }
}

const handleDeleteScript = async () => {
  const token = getAuthToken()
  if (!token || !selectedPath.value) return
  const ok = await ask({
    message:
      locale.value === 'zh'
        ? `确定永久删除脚本文件「${selectedPath.value}」？`
        : `Delete script "${selectedPath.value}" permanently?`,
    danger: true,
  })
  if (!ok) return
  try {
    await deleteScriptFile(token, selectedPath.value)
    toast.success(locale.value === 'zh' ? '已删除脚本' : 'Script deleted')
    selectedPath.value = ''
    editorContent.value = ''
    editorDirty.value = false
    await loadAll()
  } catch (e: any) {
    toast.error(e?.message || 'Delete failed')
  }
}

const handleRunScript = async () => {
  const token = getAuthToken()
  if (!token || !selectedPath.value || runningScript.value) return
  if (editorDirty.value) {
    await handleSaveScript()
  }
  stopRunPolling()
  runningScript.value = true
  stoppingScript.value = false
  lastRunResult.value = null
  try {
    const started = await startScriptRun(token, {
      path: selectedPath.value,
      timeout_seconds: runTimeout.value,
      extra_env_text: runExtraEnv.value,
    })
    activeRunId.value = started.run_id
    lastRunResult.value = started

    const pollOnce = async () => {
      const tk = getAuthToken()
      if (!tk || !activeRunId.value) return
      try {
        const st = await getScriptRunStatus(tk, activeRunId.value)
        lastRunResult.value = st
        if (st.status !== 'running') {
          stopRunPolling()
          runningScript.value = false
          stoppingScript.value = false
          if (st.ok) {
            toast.success(
              locale.value === 'zh'
                ? `执行成功 (${st.duration_ms}ms)`
                : `Succeeded (${st.duration_ms}ms)`
            )
          } else if (st.status === 'cancelled') {
            toast.show(locale.value === 'zh' ? '已中止脚本执行' : 'Script cancelled', 'info')
          } else {
            toast.error(st.error || `Exit code ${st.exit_code}`)
          }
        }
      } catch {
        stopRunPolling()
        runningScript.value = false
      }
    }

    runPollTimer = setInterval(pollOnce, 900)
  } catch (e: any) {
    runningScript.value = false
    toast.error(e?.message || 'Run failed')
  }
}

const handleStopScript = async () => {
  const token = getAuthToken()
  if (!token || !activeRunId.value || stoppingScript.value) return
  stoppingScript.value = true
  try {
    const st = await stopScriptRun(token, activeRunId.value)
    lastRunResult.value = st
    stopRunPolling()
    runningScript.value = false
    toast.show(locale.value === 'zh' ? '已强制终止脚本进程树' : 'Script process terminated', 'info')
  } catch (e: any) {
    toast.error(e?.message || 'Stop failed')
  } finally {
    stoppingScript.value = false
  }
}

const handleUploadFileSelected = async (evt: Event) => {
  const input = evt.target as HTMLInputElement
  const file = input?.files?.[0]
  if (!file) return
  const token = getAuthToken()
  if (!token) return
  uploadingFile.value = true
  try {
    const saved = await uploadScriptFile(token, file, folderFilter.value)
    toast.success(locale.value === 'zh' ? `已上传 ${saved.path}` : `Uploaded ${saved.path}`)
    await loadAll()
    await openScriptFile(saved.path)
  } catch (e: any) {
    toast.error(e?.message || 'Upload failed')
  } finally {
    uploadingFile.value = false
    if (input) input.value = ''
  }
}

const handleBatchCreateWorkflows = async () => {
  const token = getAuthToken()
  const paths = runnableFilteredFiles.value.map((f) => f.path)
  if (!token || !paths.length || batchWfSaving.value) return
  batchWfSaving.value = true
  try {
    const res = await batchCreateWorkflowsFromScripts(token, {
      paths,
      trigger_mode: batchWfForm.value.trigger_mode,
      start_time: batchWfForm.value.start_time,
      window_minutes: batchWfForm.value.window_minutes,
      stagger_minutes: batchWfForm.value.stagger_minutes,
      timeout_seconds: batchWfForm.value.timeout_seconds,
      enabled: batchWfForm.value.enabled,
    })
    showBatchWfModal.value = false
    toast.success(
      locale.value === 'zh'
        ? `批量创建完成：新增 ${res.created} 条，跳过已建 ${res.skipped} 条`
        : `Created ${res.created} workflow(s), skipped ${res.skipped}`
    )
    if (res.created > 0) {
      router.push({ name: 'tasks' })
    }
  } catch (e: any) {
    toast.error(e?.message || 'Batch create failed')
  } finally {
    batchWfSaving.value = false
  }
}

const openCreateWorkflowModal = () => {
  if (!selectedPath.value) return
  const base = selectedPath.value.split('/').pop() || selectedPath.value
  wfForm.value = {
    name: base.replace(/\.[^.]+$/, ''),
    trigger_mode: 'range',
    schedule_time: '08:30',
    range_start: '08:00',
    range_end: '09:30',
    timeout_seconds: runTimeout.value || 180,
    enabled: true,
  }
  showCreateWfModal.value = true
}

const handleCreateWorkflow = async () => {
  const token = getAuthToken()
  if (!token || !selectedPath.value || creatingWf.value) return
  creatingWf.value = true
  try {
    const created = await createWorkflowFromScript(token, {
      path: selectedPath.value,
      name: wfForm.value.name.trim() || undefined,
      trigger_mode: wfForm.value.trigger_mode,
      schedule_time: wfForm.value.schedule_time,
      range_start: wfForm.value.range_start,
      range_end: wfForm.value.range_end,
      timeout_seconds: wfForm.value.timeout_seconds,
      extra_env_text: runExtraEnv.value,
      enabled: wfForm.value.enabled,
    })
    showCreateWfModal.value = false
    toast.success(
      locale.value === 'zh'
        ? `已创建定时脚本工作流「${created.name}」，可前往工作流页编排/调度`
        : `Created workflow "${created.name}"`
    )
    router.push({ name: 'tasks' })
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  } finally {
    creatingWf.value = false
  }
}

// Env Var Handlers
const openAddEnvModal = () => {
  editingEnvId.value = null
  envForm.value = { name: '', value: '', remark: '', enabled: true }
  showEnvModal.value = true
}

const openEditEnvModal = (item: ScriptEnvItem) => {
  editingEnvId.value = item.id
  envForm.value = { name: item.name, value: '', remark: item.remark, enabled: item.enabled }
  showEnvModal.value = true
}

const handleSaveEnv = async () => {
  const token = getAuthToken()
  if (!token || savingEnv.value) return
  if (!envForm.value.name.trim()) {
    toast.error(locale.value === 'zh' ? '请填写变量名' : 'Variable name required')
    return
  }
  savingEnv.value = true
  try {
    if (editingEnvId.value) {
      await updateScriptEnv(token, editingEnvId.value, {
        name: envForm.value.name.trim(),
        value: envForm.value.value || undefined,
        remark: envForm.value.remark,
        enabled: envForm.value.enabled,
      })
    } else {
      await createScriptEnv(token, {
        name: envForm.value.name.trim(),
        value: envForm.value.value,
        remark: envForm.value.remark,
        enabled: envForm.value.enabled,
      })
    }
    showEnvModal.value = false
    toast.success(locale.value === 'zh' ? '环境变量已加密保存' : 'Env var saved securely')
    const envsRes = await listScriptEnvs(token)
    envs.value = envsRes.items || []
  } catch (e: any) {
    toast.error(e?.message || 'Save failed')
  } finally {
    savingEnv.value = false
  }
}

const handleToggleEnv = async (item: ScriptEnvItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await updateScriptEnv(token, item.id, {
      name: item.name,
      remark: item.remark,
      enabled: !item.enabled,
    })
    item.enabled = !item.enabled
  } catch (e: any) {
    toast.error(e?.message || 'Update failed')
  }
}

const handleDeleteEnv = async (item: ScriptEnvItem) => {
  const token = getAuthToken()
  if (!token) return
  const ok = await ask({
    message:
      locale.value === 'zh'
        ? `确定删除环境变量「${item.name}」？`
        : `Delete environment variable "${item.name}"?`,
    danger: true,
  })
  if (!ok) return
  try {
    await deleteScriptEnv(token, item.id)
    envs.value = envs.value.filter((e) => e.id !== item.id)
    toast.success(locale.value === 'zh' ? '已删除变量' : 'Deleted')
  } catch (e: any) {
    toast.error(e?.message || 'Delete failed')
  }
}

const handleBatchImportEnvs = async () => {
  const token = getAuthToken()
  if (!token || !batchEnvText.value.trim() || batchEnvSaving.value) return
  batchEnvSaving.value = true
  try {
    const res = await batchImportScriptEnvs(token, {
      raw_text: batchEnvText.value,
      overwrite: batchEnvOverwrite.value,
    })
    showBatchEnvModal.value = false
    batchEnvText.value = ''
    const envsRes = await listScriptEnvs(token)
    envs.value = envsRes.items || []
    toast.success(
      locale.value === 'zh'
        ? `导入完成：新增/更新 ${res.imported} 条，跳过 ${res.skipped} 条`
        : `Imported ${res.imported}, skipped ${res.skipped}`
    )
  } catch (e: any) {
    toast.error(e?.message || 'Import failed')
  } finally {
    batchEnvSaving.value = false
  }
}

onMounted(loadAll)
onUnmounted(stopRunPolling)
</script>

<template>
  <div class="space-y-4">
    <!-- Top Scripts Directory & Runtime Capabilities Bar -->
    <div class="rounded-md tg-panel p-3.5 space-y-2.5">
      <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-2.5">
        <div class="flex items-center gap-2 min-w-0">
          <Terminal class="w-4 h-4 text-emerald-400 shrink-0" />
          <h1 class="text-sm font-semibold text-[var(--tg-text)]">
            {{ locale === 'zh' ? '本地脚本库与环境变量' : 'Local Scripts & Env Vars' }}
          </h1>
          <div v-if="config" class="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
            <span class="px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
              Py {{ config.python_version }}
            </span>
            <span
              class="px-1.5 py-0.5 rounded border"
              :class="
                config.node_available
                  ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                  : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
              "
            >
              Node {{ config.node_available ? '✓' : '×' }}
            </span>
            <span class="px-1.5 py-0.5 rounded bg-[var(--tg-subtle)] text-[var(--tg-muted)] border border-[var(--tg-border)]">
              {{ files.length }} {{ locale === 'zh' ? '脚本' : 'scripts' }} · {{ envs.length }} {{ locale === 'zh' ? '变量' : 'envs' }}
            </span>
          </div>
        </div>

        <div class="flex items-center gap-1.5">
          <button
            type="button"
            @click="activeTab = 'files'"
            class="h-8 px-3 rounded-md text-xs inline-flex items-center gap-1.5 border transition-colors cursor-pointer"
            :class="
              activeTab === 'files'
                ? 'border-[var(--tg-accent)] bg-[var(--tg-accent)]/15 text-[var(--tg-accent)] font-medium'
                : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
            "
          >
            <FolderOpen class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '脚本文件' : 'Scripts' }}</span>
          </button>
          <button
            type="button"
            @click="activeTab = 'envs'"
            class="h-8 px-3 rounded-md text-xs inline-flex items-center gap-1.5 border transition-colors cursor-pointer"
            :class="
              activeTab === 'envs'
                ? 'border-[var(--tg-accent)] bg-[var(--tg-accent)]/15 text-[var(--tg-accent)] font-medium'
                : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
            "
          >
            <KeyRound class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '环境变量' : 'Env Vars' }}</span>
          </button>
        </div>
      </div>

      <div class="flex flex-col sm:flex-row sm:items-center gap-2 text-xs">
        <span class="text-[var(--tg-muted)] shrink-0">{{ locale === 'zh' ? '脚本根目录:' : 'Scripts Dir:' }}</span>
        <input
          v-model="dirInput"
          type="text"
          :placeholder="locale === 'zh' ? '如 D:\\开发\\自建\\白虎面板脚本\\scripts 或 /data/scripts' : '/data/scripts'"
          class="tg-input h-8 px-2.5 rounded-md text-xs font-mono flex-1 min-w-0"
        />
        <button
          type="button"
          :disabled="savingDir"
          @click="handleSaveDir"
          class="tg-btn-secondary h-8 px-3 rounded-md text-xs shrink-0"
        >
          {{ savingDir ? '...' : (locale === 'zh' ? '保存目录' : 'Set Dir') }}
        </button>
        <button
          type="button"
          @click="loadAll"
          class="tg-dock-btn w-8 h-8 rounded-md inline-flex items-center justify-center shrink-0"
          :title="locale === 'zh' ? '刷新' : 'Refresh'"
        >
          <RefreshCw class="w-3.5 h-3.5" :class="loading ? 'animate-spin' : ''" />
        </button>
      </div>
    </div>

    <!-- ==================== TAB 1: SCRIPT FILES + EDITOR + RUNNER ==================== -->
    <div v-if="activeTab === 'files'" class="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
      <!-- Left File Tree List -->
      <div class="lg:col-span-4 rounded-md tg-panel flex flex-col overflow-hidden max-h-[72vh]">
        <div class="p-2.5 border-b border-[var(--tg-border)] space-y-2">
          <div class="flex items-center gap-1.5">
            <input
              ref="uploadInputRef"
              type="file"
              accept=".py,.js,.mjs,.cjs,.sh,.json,.txt,.yaml,.yml"
              class="hidden"
              @change="handleUploadFileSelected"
            />
            <div class="relative flex-1 min-w-0">
              <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                v-model="fileSearch"
                :placeholder="locale === 'zh' ? '搜索脚本路径...' : 'Search scripts...'"
                class="tg-input w-full h-7.5 pl-8 pr-2 rounded-md text-xs"
              />
            </div>
            <button
              type="button"
              :disabled="uploadingFile"
              @click="uploadInputRef?.click()"
              class="tg-btn-secondary h-7.5 px-2 rounded-md text-xs inline-flex items-center gap-1 shrink-0"
              :title="locale === 'zh' ? '上传本地脚本文件到当前目录' : 'Upload script file'"
            >
              <Upload class="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              @click="showNewFileModal = true"
              class="tg-accent-btn h-7.5 px-2.5 rounded-md text-xs inline-flex items-center gap-1 shrink-0"
            >
              <Plus class="w-3.5 h-3.5" />
              <span>{{ locale === 'zh' ? '新建' : 'New' }}</span>
            </button>
          </div>
          <div v-if="folders.length > 0" class="flex flex-wrap items-center gap-1 text-[10px]">
            <button
              type="button"
              @click="folderFilter = ''"
              class="px-1.5 py-0.5 rounded border cursor-pointer"
              :class="!folderFilter ? 'border-[var(--tg-accent)] bg-[var(--tg-accent)]/15 text-[var(--tg-accent)]' : 'border-[var(--tg-border)] text-[var(--tg-muted)]'"
            >
              {{ locale === 'zh' ? '全部' : 'All' }}
            </button>
            <button
              v-for="fd in folders"
              :key="fd"
              type="button"
              @click="folderFilter = folderFilter === fd ? '' : fd"
              class="px-1.5 py-0.5 rounded border cursor-pointer truncate max-w-[130px]"
              :class="folderFilter === fd ? 'border-[var(--tg-accent)] bg-[var(--tg-accent)]/15 text-[var(--tg-accent)]' : 'border-[var(--tg-border)] text-[var(--tg-muted)]'"
            >
              {{ fd }}
            </button>
          </div>
          <div class="flex items-center justify-between gap-2">
            <label class="inline-flex items-center gap-1.5 text-[11px] text-[var(--tg-muted)] cursor-pointer">
              <input type="checkbox" v-model="includeNonRunnable" @change="loadAll" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '显示配置/JSON' : 'Show config' }}</span>
            </label>
            <button
              v-if="runnableFilteredFiles.length > 0"
              type="button"
              @click="showBatchWfModal = true"
              class="text-[11px] text-emerald-400 hover:underline inline-flex items-center gap-1 cursor-pointer"
            >
              <Workflow class="w-3 h-3" />
              <span>{{ locale === 'zh' ? `批量建工作流 (${runnableFilteredFiles.length})` : `Batch Schedule (${runnableFilteredFiles.length})` }}</span>
            </button>
          </div>
        </div>

        <div class="flex-1 overflow-y-auto divide-y divide-[var(--tg-divider)]">
          <div v-if="filteredFiles.length === 0" class="p-8 text-center text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '当前目录下暂无脚本文件' : 'No scripts found' }}
          </div>
          <button
            v-for="item in filteredFiles"
            :key="item.path"
            type="button"
            @click="openScriptFile(item.path)"
            class="w-full px-3 py-2 text-left hover:bg-[var(--tg-hover)] transition-colors flex items-center justify-between gap-2 cursor-pointer"
            :class="selectedPath === item.path ? 'bg-[var(--tg-accent)]/10' : ''"
          >
            <div class="min-w-0">
              <div class="text-xs font-medium text-[var(--tg-text)] truncate">{{ item.name }}</div>
              <div class="text-[10px] font-mono text-[var(--tg-muted)] truncate">{{ item.folder || '/' }}</div>
            </div>
            <span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-subtle)] text-[var(--tg-muted)] border border-[var(--tg-border)] shrink-0">
              {{ item.extension }}
            </span>
          </button>
        </div>
      </div>

      <!-- Right Editor + Runner Output -->
      <div class="lg:col-span-8 rounded-md tg-panel flex flex-col overflow-hidden min-h-[60vh]">
        <div v-if="!selectedPath" class="flex-1 flex flex-col items-center justify-center p-12 text-center text-xs text-[var(--tg-muted)] gap-2">
          <Terminal class="w-8 h-8 opacity-40" />
          <p>{{ locale === 'zh' ? '从左侧选择一个脚本进行编辑、试跑，或一键包装成定时工作流。' : 'Pick a script to edit, test-run, or wrap into a scheduled workflow.' }}</p>
        </div>
        <template v-else>
          <div class="px-3.5 py-2.5 border-b border-[var(--tg-border)] flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2 min-w-0">
              <span class="text-xs font-mono font-medium text-[var(--tg-text)] truncate">{{ selectedPath }}</span>
              <span v-if="editorDirty" class="px-1.5 py-0.5 rounded text-[10px] bg-amber-500/15 text-amber-300">
                {{ locale === 'zh' ? '未保存' : 'Unsaved' }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                :disabled="editorSaving"
                @click="handleSaveScript"
                class="tg-btn-secondary h-7.5 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
              >
                <Save class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '保存' : 'Save' }}</span>
              </button>
              <button
                v-if="runningScript"
                type="button"
                :disabled="stoppingScript"
                @click="handleStopScript"
                class="h-7.5 px-3 rounded-md text-xs inline-flex items-center gap-1 bg-rose-500/15 text-rose-300 border border-rose-500/35 hover:bg-rose-500/25 disabled:opacity-50"
              >
                <Square class="w-3 h-3 fill-current" />
                <span>{{ stoppingScript ? '...' : (locale === 'zh' ? '停止' : 'Stop') }}</span>
              </button>
              <button
                v-else
                type="button"
                @click="handleRunScript"
                class="tg-accent-btn h-7.5 px-3 rounded-md text-xs inline-flex items-center gap-1"
              >
                <Play class="w-3.5 h-3.5 fill-current" />
                <span>{{ locale === 'zh' ? '立即试跑' : 'Run Now' }}</span>
              </button>
              <button
                type="button"
                @click="openCreateWorkflowModal"
                class="tg-btn-soft h-7.5 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
              >
                <Workflow class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '转为定时工作流' : 'Schedule as Workflow' }}</span>
              </button>
              <button
                type="button"
                @click="handleDeleteScript"
                class="tg-dock-btn w-7.5 h-7.5 rounded-md inline-flex items-center justify-center hover:!text-rose-400"
                :title="locale === 'zh' ? '删除脚本' : 'Delete'"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <div v-if="editorLoading" class="p-10 text-center text-xs text-[var(--tg-muted)]">Loading...</div>
          <textarea
            v-else
            v-model="editorContent"
            @input="editorDirty = true"
            spellcheck="false"
            class="w-full flex-1 min-h-[300px] p-3 font-mono text-xs bg-transparent text-[var(--tg-text)] outline-none resize-y leading-relaxed"
          ></textarea>

          <!-- Compact Run Options + Output Terminal -->
          <div class="border-t border-[var(--tg-border)] p-3 space-y-2 bg-[var(--tg-subtle)]/40">
            <div class="flex flex-wrap items-center gap-2 text-[11px]">
              <span class="text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时(秒):' : 'Timeout(s):' }}</span>
              <input v-model.number="runTimeout" type="number" min="5" max="1800" class="tg-input h-7 w-20 px-2 rounded text-xs font-mono" />
              <input
                v-model="runExtraEnv"
                type="text"
                :placeholder="locale === 'zh' ? '临时覆写变量，如 ENABLE_RANDOM_DELAY=false' : 'Temp env override: KEY=VAL'"
                class="tg-input h-7 px-2 rounded text-xs font-mono flex-1 min-w-[200px]"
              />
            </div>

            <div v-if="lastRunResult" class="space-y-1">
              <div class="flex items-center justify-between text-[11px] font-mono">
                <span :class="lastRunResult.status === 'running' ? 'text-amber-300 animate-pulse' : lastRunResult.ok ? 'text-emerald-400' : 'text-rose-400'">
                  {{
                    lastRunResult.status === 'running'
                      ? (locale === 'zh' ? '● 运行中...' : '● RUNNING...')
                      : lastRunResult.ok
                        ? '✓ EXIT 0'
                        : `× ${lastRunResult.status.toUpperCase()} (${lastRunResult.exit_code ?? -1})`
                  }}
                  · {{ lastRunResult.interpreter }} · {{ lastRunResult.duration_ms }}ms
                </span>
                <span v-if="lastRunResult.error" class="text-rose-300 truncate max-w-[60%]">{{ lastRunResult.error }}</span>
              </div>
              <pre class="max-h-56 overflow-auto p-2.5 rounded-md bg-black/50 border border-[var(--tg-border)] text-[11px] font-mono text-slate-200 whitespace-pre-wrap break-all">{{ lastRunResult.output || (lastRunResult.status === 'running' ? '等待脚本输出...' : '(无输出)') }}</pre>
            </div>
          </div>
        </template>
      </div>
    </div>

    <!-- ==================== TAB 2: ENCRYPTED ENV VARS ==================== -->
    <div v-else class="rounded-md tg-panel overflow-hidden">
      <div class="px-3.5 py-2.5 border-b border-[var(--tg-border)] flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div class="relative w-full sm:w-64">
          <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            v-model="envSearch"
            :placeholder="locale === 'zh' ? '搜索变量名或备注...' : 'Search env name or remark...'"
            class="tg-input w-full h-8 pl-8 pr-2.5 rounded-md text-xs"
          />
        </div>
        <div class="flex items-center gap-2">
          <button
            type="button"
            @click="showBatchEnvModal = true"
            class="tg-btn-secondary h-8 px-3 rounded-md text-xs inline-flex items-center gap-1.5"
          >
            <Upload class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '批量导入' : 'Batch Import' }}</span>
          </button>
          <button
            type="button"
            @click="openAddEnvModal"
            class="tg-accent-btn h-8 px-3 rounded-md text-xs inline-flex items-center gap-1.5"
          >
            <Plus class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '新建变量' : 'Add Env Var' }}</span>
          </button>
        </div>
      </div>

      <div v-if="filteredEnvs.length === 0" class="py-12 text-center text-xs text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '暂无脚本环境变量，点击右上角添加（如 WZW_ACCOUNT、PINGME_URL，支持多行）。' : 'No script env vars yet.' }}
      </div>
      <div v-else class="divide-y divide-[var(--tg-divider)]">
        <div
          v-for="item in filteredEnvs"
          :key="item.id"
          class="px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs hover:bg-[var(--tg-hover)]/40"
        >
          <div class="min-w-0 space-y-0.5">
            <div class="flex items-center gap-2">
              <span class="font-mono font-medium text-[var(--tg-text)]">{{ item.name }}</span>
              <span
                class="px-1.5 py-0.5 rounded text-[10px] font-mono"
                :class="item.enabled ? 'bg-emerald-500/12 text-emerald-400' : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)]'"
              >
                {{ item.enabled ? (locale === 'zh' ? '启用' : 'On') : (locale === 'zh' ? '停用' : 'Off') }}
              </span>
              <span v-if="item.line_count > 1" class="text-[10px] font-mono text-[var(--tg-muted)]">
                {{ item.line_count }} {{ locale === 'zh' ? '行' : 'lines' }}
              </span>
            </div>
            <div class="text-[11px] font-mono text-[var(--tg-muted)] truncate">
              {{ item.value_masked }}<template v-if="item.remark"> · {{ item.remark }}</template>
            </div>
          </div>

          <div class="flex items-center gap-1.5 shrink-0">
            <button type="button" @click="handleToggleEnv(item)" class="tg-btn-secondary h-7 px-2 rounded text-[11px]">
              {{ item.enabled ? (locale === 'zh' ? '停用' : 'Disable') : (locale === 'zh' ? '启用' : 'Enable') }}
            </button>
            <button type="button" @click="openEditEnvModal(item)" class="tg-btn-secondary h-7 px-2 rounded text-[11px]">
              {{ locale === 'zh' ? '编辑' : 'Edit' }}
            </button>
            <button
              type="button"
              @click="handleDeleteEnv(item)"
              class="tg-dock-btn w-7 h-7 rounded inline-flex items-center justify-center hover:!text-rose-400"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- New File Modal -->
    <Modal :isOpen="showNewFileModal" @close="showNewFileModal = false" :title="locale === 'zh' ? '新建脚本文件' : 'New Script File'">
      <div class="space-y-3 text-xs">
        <input
          v-model="newFilePath"
          type="text"
          :placeholder="locale === 'zh' ? '相对路径，如 应用签到/my_checkin.py' : 'Relative path, e.g. my_checkin.py'"
          class="tg-input w-full h-9 px-2.5 rounded-md font-mono text-xs"
        />
        <div class="flex justify-end gap-2">
          <button type="button" @click="showNewFileModal = false" class="tg-btn-secondary h-8 px-3 rounded-md">{{ locale === 'zh' ? '取消' : 'Cancel' }}</button>
          <button type="button" @click="handleCreateNewFile" class="tg-accent-btn h-8 px-3.5 rounded-md">{{ locale === 'zh' ? '创建' : 'Create' }}</button>
        </div>
      </div>
    </Modal>

    <!-- Create Scheduled Workflow Modal -->
    <Modal :isOpen="showCreateWfModal" @close="showCreateWfModal = false" :title="locale === 'zh' ? '转为定时工作流' : 'Schedule Script as Workflow'">
      <div class="space-y-3 text-xs">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '工作流名称' : 'Workflow Name' }}</label>
          <input v-model="wfForm.name" type="text" class="tg-input w-full h-8.5 px-2.5 rounded-md text-xs" />
        </div>
        <div class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '触发模式' : 'Trigger Mode' }}</label>
            <select v-model="wfForm.trigger_mode" class="tg-input w-full h-8.5 px-2 rounded-md text-xs">
              <option value="range">{{ locale === 'zh' ? '每日随机时段（推荐防风控）' : 'Daily Random Window' }}</option>
              <option value="daily">{{ locale === 'zh' ? '每日定时' : 'Daily Fixed Time' }}</option>
              <option value="manual">{{ locale === 'zh' ? '手动运行' : 'Manual' }}</option>
            </select>
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时（秒）' : 'Timeout (s)' }}</label>
            <input v-model.number="wfForm.timeout_seconds" type="number" min="5" max="1800" class="tg-input w-full h-8.5 px-2.5 rounded-md text-xs font-mono" />
          </div>
        </div>
        <div v-if="wfForm.trigger_mode === 'range'" class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '开始时间' : 'Window Start' }}</label>
            <input v-model="wfForm.range_start" type="text" class="tg-input w-full h-8.5 px-2.5 rounded-md text-xs font-mono" />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '结束时间' : 'Window End' }}</label>
            <input v-model="wfForm.range_end" type="text" class="tg-input w-full h-8.5 px-2.5 rounded-md text-xs font-mono" />
          </div>
        </div>
        <div v-else-if="wfForm.trigger_mode === 'daily'" class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '执行时间' : 'Time (HH:MM)' }}</label>
          <input v-model="wfForm.schedule_time" type="text" class="tg-input w-full h-8.5 px-2.5 rounded-md text-xs font-mono" />
        </div>
        <div class="flex justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
          <button type="button" @click="showCreateWfModal = false" class="tg-btn-secondary h-8 px-3 rounded-md">{{ locale === 'zh' ? '取消' : 'Cancel' }}</button>
          <button type="button" :disabled="creatingWf" @click="handleCreateWorkflow" class="tg-accent-btn h-8 px-3.5 rounded-md">
            {{ creatingWf ? '...' : (locale === 'zh' ? '创建并调度' : 'Create') }}
          </button>
        </div>
      </div>
    </Modal>

    <!-- Add/Edit Env Var Modal -->
    <Modal :isOpen="showEnvModal" @close="showEnvModal = false" :title="editingEnvId ? (locale === 'zh' ? '编辑环境变量' : 'Edit Env Var') : (locale === 'zh' ? '新建环境变量' : 'Add Env Var')">
      <div class="space-y-3 text-xs">
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '变量名' : 'Name' }}</label>
          <input v-model="envForm.name" type="text" placeholder="WZW_ACCOUNT" class="tg-input w-full h-8.5 px-2.5 rounded-md font-mono text-xs" />
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">
            {{
              editingEnvId
                ? (locale === 'zh' ? '变量值（留空保留原加密值，支持多行多账号）' : 'Value (leave blank to keep existing, multi-line supported)')
                : (locale === 'zh' ? '变量值（支持多行，一行一个账号）' : 'Value (multi-line supported)')
            }}
          </label>
          <textarea v-model="envForm.value" rows="5" class="tg-input w-full p-2.5 rounded-md font-mono text-xs"></textarea>
        </div>
        <div class="space-y-1">
          <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '备注（选填）' : 'Remark (Optional)' }}</label>
          <input v-model="envForm.remark" type="text" class="tg-input w-full h-8.5 px-2.5 rounded-md text-xs" />
        </div>
        <label class="inline-flex items-center gap-1.5 text-xs cursor-pointer">
          <input type="checkbox" v-model="envForm.enabled" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '启用该环境变量' : 'Enabled' }}</span>
        </label>
        <div class="flex justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
          <button type="button" @click="showEnvModal = false" class="tg-btn-secondary h-8 px-3 rounded-md">{{ locale === 'zh' ? '取消' : 'Cancel' }}</button>
          <button type="button" :disabled="savingEnv" @click="handleSaveEnv" class="tg-accent-btn h-8 px-3.5 rounded-md">
            {{ savingEnv ? '...' : (locale === 'zh' ? '加密保存' : 'Save') }}
          </button>
        </div>
      </div>
    </Modal>

    <!-- Batch Import Env Modal -->
    <Modal :isOpen="showBatchEnvModal" @close="showBatchEnvModal = false" :title="locale === 'zh' ? '批量导入环境变量 (.env)' : 'Batch Import Env Vars'">
      <div class="space-y-3 text-xs">
        <p class="text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '每行一条 KEY=VALUE（支持 export 前缀与双引号内的 \\n 换行符），所有值将自动 Fernet 加密存储。' : 'One KEY=VALUE per line (supports export prefix and quoted \\n).' }}
        </p>
        <textarea v-model="batchEnvText" rows="7" placeholder="WZW_ACCOUNT=&quot;1001 user1 pass1\n1002 user2 pass2&quot;" class="tg-input w-full p-2.5 rounded-md font-mono text-xs"></textarea>
        <label class="inline-flex items-center gap-1.5 text-xs cursor-pointer">
          <input type="checkbox" v-model="batchEnvOverwrite" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '同名变量覆盖旧值' : 'Overwrite existing keys' }}</span>
        </label>
        <div class="flex justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
          <button type="button" @click="showBatchEnvModal = false" class="tg-btn-secondary h-8 px-3 rounded-md">{{ locale === 'zh' ? '取消' : 'Cancel' }}</button>
          <button type="button" :disabled="batchEnvSaving" @click="handleBatchImportEnvs" class="tg-accent-btn h-8 px-3.5 rounded-md">
            {{ batchEnvSaving ? '...' : (locale === 'zh' ? '开始导入' : 'Import') }}
          </button>
        </div>
      </div>
    </Modal>

    <!-- Batch Create Workflows from Filtered Scripts Modal -->
    <Modal :isOpen="showBatchWfModal" @close="showBatchWfModal = false" :title="locale === 'zh' ? '批量转为定时工作流（自动错峰）' : 'Batch Schedule Scripts'">
      <div class="space-y-3 text-xs">
        <p class="text-[var(--tg-muted)] leading-relaxed">
          {{
            locale === 'zh'
              ? `将为当前列表中的 ${runnableFilteredFiles.length} 个可执行脚本批量创建本地定时工作流（已绑定工作流的脚本会自动跳过，并按步长自动错峰排期）。`
              : `Create staggered scheduled workflows for ${runnableFilteredFiles.length} scripts (existing script workflows are skipped automatically).`
          }}
        </p>
        <div class="grid grid-cols-2 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '触发模式' : 'Trigger Mode' }}</label>
            <select v-model="batchWfForm.trigger_mode" class="tg-input w-full h-8.5 px-2 rounded-md text-xs">
              <option value="range">{{ locale === 'zh' ? '每日随机时段（推荐）' : 'Random Window' }}</option>
              <option value="daily">{{ locale === 'zh' ? '每日定时' : 'Daily Fixed' }}</option>
              <option value="manual">{{ locale === 'zh' ? '手动运行' : 'Manual' }}</option>
            </select>
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '起始时间 (HH:MM)' : 'Start Time' }}</label>
            <input v-model="batchWfForm.start_time" type="text" class="tg-input w-full h-8.5 px-2.5 rounded-md font-mono text-xs" />
          </div>
        </div>
        <div class="grid grid-cols-3 gap-2">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '错峰间隔(分)' : 'Stagger (m)' }}</label>
            <input v-model.number="batchWfForm.stagger_minutes" type="number" min="0" max="60" class="tg-input w-full h-8.5 px-2 rounded-md font-mono text-xs" />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '随机窗口(分)' : 'Window (m)' }}</label>
            <input v-model.number="batchWfForm.window_minutes" type="number" min="10" max="360" class="tg-input w-full h-8.5 px-2 rounded-md font-mono text-xs" />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时(秒)' : 'Timeout (s)' }}</label>
            <input v-model.number="batchWfForm.timeout_seconds" type="number" min="5" max="1800" class="tg-input w-full h-8.5 px-2 rounded-md font-mono text-xs" />
          </div>
        </div>
        <div class="flex justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
          <button type="button" @click="showBatchWfModal = false" class="tg-btn-secondary h-8 px-3 rounded-md">{{ locale === 'zh' ? '取消' : 'Cancel' }}</button>
          <button type="button" :disabled="batchWfSaving" @click="handleBatchCreateWorkflows" class="tg-accent-btn h-8 px-3.5 rounded-md">
            {{ batchWfSaving ? '...' : (locale === 'zh' ? '立即批量创建' : 'Create All') }}
          </button>
        </div>
      </div>
    </Modal>
  </div>
</template>
