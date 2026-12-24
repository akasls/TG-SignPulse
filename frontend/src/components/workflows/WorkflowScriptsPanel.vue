<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import {
  Terminal,
  Play,
  Square,
  Save,
  Plus,
  Trash2,
  RefreshCw,
  Workflow,
  Search,
  Upload,
  FolderUp,
} from 'lucide-vue-next'
import { getAuthToken } from '../../lib/jwt'
import {
  getScriptsConfig,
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
  type ScriptsConfig,
  type ScriptFileItem,
  type ScriptAsyncRunState,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { useConfirm } from '../../composables/useConfirm'
import Modal from '../Modal.vue'

const emit = defineEmits<{
  (e: 'workflow-created'): void
}>()

const { locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const loading = ref(true)
const config = ref<ScriptsConfig | null>(null)
const files = ref<ScriptFileItem[]>([])
const includeNonRunnable = ref(false)
const fileSearch = ref('')
const folderFilter = ref('')
const selectedPath = ref('')
const editorContent = ref('')
const editorLoading = ref(false)
const editorSaving = ref(false)
const editorDirty = ref(false)

// New Script & Upload
const showNewFileModal = ref(false)
const newFilePath = ref('')
const uploadInputRef = ref<HTMLInputElement | null>(null)
const uploadFolderInputRef = ref<HTMLInputElement | null>(null)
const uploadingFile = ref(false)

// Async Test Run State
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

// Single & Batch Schedule Modals
const showCreateWfModal = ref(false)
const creatingWf = ref(false)
const wfForm = ref({
  name: '',
  trigger_mode: 'range' as 'range' | 'daily' | 'manual',
  schedule_time: '08:30',
  range_start: '08:00',
  range_end: '09:30',
  timeout_seconds: 180,
  enabled: true,
})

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

const loadFiles = async () => {
  const token = getAuthToken()
  if (!token) return
  loading.value = true
  try {
    const [cfg, filesRes] = await Promise.all([
      getScriptsConfig(token),
      listScriptFiles(token, includeNonRunnable.value),
    ])
    config.value = cfg
    files.value = filesRes.items || []
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '加载脚本列表失败' : 'Failed to load scripts'))
  } finally {
    loading.value = false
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
    await loadFiles()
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
    await loadFiles()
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
    await loadFiles()
  } catch (e: any) {
    toast.error(e?.message || 'Delete failed')
  }
}

const _ALLOWED_UPLOAD_EXTS = new Set(['.py', '.js', '.mjs', '.cjs', '.sh', '.json', '.txt', '.yaml', '.yml', '.ini', '.env'])

const handleUploadFilesSelected = async (evt: Event, preserveFolder: boolean) => {
  const input = evt.target as HTMLInputElement
  const selected = Array.from(input?.files || [])
  if (!selected.length) return
  const token = getAuthToken()
  if (!token) return
  uploadingFile.value = true
  let uploaded = 0
  let skipped = 0
  let lastUploadedPath = ''
  try {
    for (const file of selected) {
      const dotIdx = file.name.lastIndexOf('.')
      const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : ''
      if (!_ALLOWED_UPLOAD_EXTS.has(ext) || file.name.startsWith('.')) {
        skipped += 1
        continue
      }
      let relPath = ''
      if (preserveFolder) {
        const rawRel = String((file as any).webkitRelativePath || '').replace(/\\/g, '/')
        const parts = rawRel.split('/').filter(Boolean)
        if (parts.some((p) => p === '__pycache__' || p === '.git' || p === 'node_modules')) {
          skipped += 1
          continue
        }
        // Strip the outermost selected directory name (e.g. scripts/中转站签到/a.py -> 中转站签到/a.py)
        relPath = parts.length > 1 ? parts.slice(1).join('/') : file.name
      }
      try {
        const saved = await uploadScriptFile(token, file, preserveFolder ? '' : folderFilter.value, relPath)
        uploaded += 1
        lastUploadedPath = saved.path
      } catch {
        skipped += 1
      }
    }
    if (uploaded > 0) {
      toast.success(
        locale.value === 'zh'
          ? `上传完成：成功 ${uploaded} 个${skipped > 0 ? `，跳过 ${skipped} 个` : ''}`
          : `Uploaded ${uploaded} file(s)${skipped > 0 ? `, skipped ${skipped}` : ''}`
      )
      await loadFiles()
      if (lastUploadedPath) await openScriptFile(lastUploadedPath)
    } else {
      toast.error(locale.value === 'zh' ? '没有可上传的脚本文件（支持 .py/.js/.sh/.json）' : 'No supported script files uploaded')
    }
  } finally {
    uploadingFile.value = false
    if (input) input.value = ''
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
        ? `已创建定时脚本工作流「${created.name}」`
        : `Created workflow "${created.name}"`
    )
    emit('workflow-created')
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  } finally {
    creatingWf.value = false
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
      emit('workflow-created')
    }
  } catch (e: any) {
    toast.error(e?.message || 'Batch create failed')
  } finally {
    batchWfSaving.value = false
  }
}

onMounted(loadFiles)
onUnmounted(stopRunPolling)
</script>

<template>
  <div class="p-3.5 space-y-3">
    <!-- Hidden File / Folder Upload Inputs -->
    <input
      ref="uploadInputRef"
      type="file"
      multiple
      accept=".py,.js,.mjs,.cjs,.sh,.json,.txt,.yaml,.yml"
      class="hidden"
      @change="handleUploadFilesSelected($event, false)"
    />
    <input
      ref="uploadFolderInputRef"
      type="file"
      webkitdirectory
      multiple
      class="hidden"
      @change="handleUploadFilesSelected($event, true)"
    />

    <!-- Compact Top Action Strip (No root-dir input!) -->
    <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
      <div class="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
        <span v-if="config" class="px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
          Py {{ config.python_version }}
        </span>
        <span
          v-if="config"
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
          {{ files.length }} {{ locale === 'zh' ? '个脚本' : 'scripts' }}
        </span>
      </div>

      <div class="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          :disabled="uploadingFile"
          @click="uploadInputRef?.click()"
          class="tg-btn-secondary h-7.5 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
        >
          <Upload class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '上传文件' : 'Upload Files' }}</span>
        </button>
        <button
          type="button"
          :disabled="uploadingFile"
          @click="uploadFolderInputRef?.click()"
          class="tg-btn-secondary h-7.5 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
          :title="locale === 'zh' ? '上传整个脚本文件夹并保留子目录结构' : 'Upload folder preserving subfolders'"
        >
          <FolderUp class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '上传文件夹' : 'Upload Folder' }}</span>
        </button>
        <button
          type="button"
          @click="showNewFileModal = true"
          class="tg-accent-btn h-7.5 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
        >
          <Plus class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '新建脚本' : 'New Script' }}</span>
        </button>
        <button
          v-if="runnableFilteredFiles.length > 0"
          type="button"
          @click="showBatchWfModal = true"
          class="tg-btn-soft h-7.5 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
        >
          <Workflow class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? `批量建调度 (${runnableFilteredFiles.length})` : `Batch Schedule (${runnableFilteredFiles.length})` }}</span>
        </button>
        <button
          type="button"
          @click="loadFiles"
          class="tg-dock-btn w-7.5 h-7.5 rounded-md inline-flex items-center justify-center"
          :title="locale === 'zh' ? '刷新列表' : 'Refresh'"
        >
          <RefreshCw class="w-3.5 h-3.5" :class="loading ? 'animate-spin' : ''" />
        </button>
      </div>
    </div>

    <!-- Split Workspace: File Tree (left) + Online Editor & Runner (right) -->
    <div class="grid grid-cols-1 lg:grid-cols-12 gap-3">
      <!-- Left File Tree -->
      <div class="lg:col-span-4 rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/25 flex flex-col overflow-hidden max-h-[68vh]">
        <div class="p-2.5 border-b border-[var(--tg-border)] space-y-2">
          <div class="relative">
            <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              v-model="fileSearch"
              :placeholder="locale === 'zh' ? '搜索脚本名或路径...' : 'Search scripts...'"
              class="tg-input w-full h-7.5 pl-8 pr-2 rounded-md text-xs"
            />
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
          <label class="inline-flex items-center gap-1.5 text-[11px] text-[var(--tg-muted)] cursor-pointer">
            <input type="checkbox" v-model="includeNonRunnable" @change="loadFiles" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '显示配置/JSON 文件' : 'Show config/JSON' }}</span>
          </label>
        </div>

        <div class="flex-1 overflow-y-auto divide-y divide-[var(--tg-divider)]">
          <div v-if="filteredFiles.length === 0" class="p-8 text-center text-xs text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '暂无脚本，点击上方「上传文件 / 上传文件夹 / 新建脚本」' : 'No scripts yet. Upload or create one above.' }}
          </div>
          <button
            v-for="item in filteredFiles"
            :key="item.path"
            type="button"
            @click="openScriptFile(item.path)"
            class="w-full px-3 py-2 text-left hover:bg-[var(--tg-hover)] transition-colors flex items-center justify-between gap-2 cursor-pointer"
            :class="selectedPath === item.path ? 'bg-[var(--tg-accent)]/12' : ''"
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

      <!-- Right Online Editor + Async Runner -->
      <div class="lg:col-span-8 rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/15 flex flex-col overflow-hidden min-h-[58vh]">
        <div v-if="!selectedPath" class="flex-1 flex flex-col items-center justify-center p-12 text-center text-xs text-[var(--tg-muted)] gap-2">
          <Terminal class="w-8 h-8 opacity-40" />
          <p>{{ locale === 'zh' ? '选择左侧脚本即可在线编辑、试跑查看日志，或一键转为定时工作流。' : 'Select a script to edit, test-run, or schedule as a workflow.' }}</p>
        </div>
        <template v-else>
          <div class="px-3 py-2 border-b border-[var(--tg-border)] flex flex-wrap items-center justify-between gap-2">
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
                class="tg-btn-secondary h-7 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
              >
                <Save class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '保存' : 'Save' }}</span>
              </button>
              <button
                v-if="runningScript"
                type="button"
                :disabled="stoppingScript"
                @click="handleStopScript"
                class="h-7 px-2.5 rounded-md text-xs inline-flex items-center gap-1 bg-rose-500/15 text-rose-300 border border-rose-500/35 hover:bg-rose-500/25 disabled:opacity-50"
              >
                <Square class="w-3 h-3 fill-current" />
                <span>{{ stoppingScript ? '...' : (locale === 'zh' ? '停止' : 'Stop') }}</span>
              </button>
              <button
                v-else
                type="button"
                @click="handleRunScript"
                class="tg-accent-btn h-7 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
              >
                <Play class="w-3.5 h-3.5 fill-current" />
                <span>{{ locale === 'zh' ? '立即试跑' : 'Run Now' }}</span>
              </button>
              <button
                type="button"
                @click="openCreateWorkflowModal"
                class="tg-btn-soft h-7 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
              >
                <Workflow class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '转为定时工作流' : 'Schedule' }}</span>
              </button>
              <button
                type="button"
                @click="handleDeleteScript"
                class="tg-dock-btn w-7 h-7 rounded-md inline-flex items-center justify-center hover:!text-rose-400"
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
            class="w-full flex-1 min-h-[280px] p-3 font-mono text-xs bg-transparent text-[var(--tg-text)] outline-none resize-y leading-relaxed"
          ></textarea>

          <div class="border-t border-[var(--tg-border)] p-2.5 space-y-2 bg-[var(--tg-subtle)]/40">
            <div class="flex flex-wrap items-center gap-2 text-[11px]">
              <span class="text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时(秒):' : 'Timeout:' }}</span>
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
              <pre class="max-h-52 overflow-auto p-2.5 rounded-md bg-black/50 border border-[var(--tg-border)] text-[11px] font-mono text-slate-200 whitespace-pre-wrap break-all">{{ lastRunResult.output || (lastRunResult.status === 'running' ? '等待脚本输出...' : '(无输出)') }}</pre>
            </div>
          </div>
        </template>
      </div>
    </div>

    <!-- New Script File Modal -->
    <Modal :isOpen="showNewFileModal" @close="showNewFileModal = false" :title="locale === 'zh' ? '在线新建脚本' : 'New Script'">
      <div class="space-y-3 text-xs">
        <input
          v-model="newFilePath"
          type="text"
          :placeholder="locale === 'zh' ? '相对路径（可含子目录），如 中转站签到/my_task.py' : 'Relative path, e.g. my_task.py'"
          class="tg-input w-full h-9 px-2.5 rounded-md font-mono text-xs"
        />
        <div class="flex justify-end gap-2">
          <button type="button" @click="showNewFileModal = false" class="tg-btn-secondary h-8 px-3 rounded-md">{{ locale === 'zh' ? '取消' : 'Cancel' }}</button>
          <button type="button" @click="handleCreateNewFile" class="tg-accent-btn h-8 px-3.5 rounded-md">{{ locale === 'zh' ? '创建' : 'Create' }}</button>
        </div>
      </div>
    </Modal>

    <!-- Schedule Single Script Modal -->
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
              <option value="range">{{ locale === 'zh' ? '每日随机时段（推荐）' : 'Random Window' }}</option>
              <option value="daily">{{ locale === 'zh' ? '每日定时' : 'Daily Fixed' }}</option>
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

    <!-- Batch Schedule Filtered Scripts Modal -->
    <Modal :isOpen="showBatchWfModal" @close="showBatchWfModal = false" :title="locale === 'zh' ? '批量转为定时工作流（自动错峰）' : 'Batch Schedule Scripts'">
      <div class="space-y-3 text-xs">
        <p class="text-[var(--tg-muted)] leading-relaxed">
          {{
            locale === 'zh'
              ? `将为当前列表中的 ${runnableFilteredFiles.length} 个可执行脚本批量创建定时工作流（已建脚本自动跳过，并按步长自动错峰排期）。`
              : `Create staggered scheduled workflows for ${runnableFilteredFiles.length} scripts (already-scheduled scripts are skipped).`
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
