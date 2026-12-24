<script setup lang="ts">
import { ref, watch } from 'vue'
import { FolderOpen, Save, Upload, Plus, Trash2, FolderUp } from 'lucide-vue-next'
import { getAuthToken } from '../../lib/jwt'
import {
  listScriptFiles,
  readScriptFile,
  saveScriptFile,
  deleteScriptFile,
  uploadScriptFile,
  type ScriptFileItem,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { useConfirm } from '../../composables/useConfirm'
import Modal from '../Modal.vue'

const props = defineProps<{
  isOpen: boolean
  scriptPath: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'update:scriptPath', path: string): void
  (e: 'saved', path: string): void
}>()

const { locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const scriptPathInput = ref('')
const content = ref('')
const loading = ref(false)
const saving = ref(false)
const uploading = ref(false)
const dirty = ref(false)
const isNewDraft = ref(false)
const showFileDrawer = ref(false)
const files = ref<ScriptFileItem[]>([])
const loadingFiles = ref(false)
const fileInputRef = ref<HTMLInputElement | null>(null)
const folderInputRef = ref<HTMLInputElement | null>(null)

const _ALLOWED_UPLOAD_EXTS = new Set([
  '.py', '.js', '.mjs', '.cjs', '.sh', '.json', '.txt', '.yaml', '.yml', '.ini', '.env',
])

const starterForPath = (rel: string): string => {
  const low = rel.toLowerCase()
  if (low.endsWith('.js') || low.endsWith('.mjs') || low.endsWith('.cjs')) {
    return '// Script entry\nconsole.log("OK");\n'
  }
  if (low.endsWith('.sh')) {
    return '#!/bin/sh\necho "OK"\n'
  }
  if (low.endsWith('.json')) {
    return '{}\n'
  }
  return '#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\nimport os\n\nprint("OK")\n'
}

const loadFileList = async () => {
  const token = getAuthToken()
  if (!token) return
  loadingFiles.value = true
  try {
    const res = await listScriptFiles(token, true)
    files.value = res.items || []
  } catch {
    // ignore
  } finally {
    loadingFiles.value = false
  }
}

const openPath = async (rel: string) => {
  const clean = rel.trim().replace(/\\/g, '/').replace(/^\/+/, '')
  scriptPathInput.value = clean
  if (!clean) {
    content.value = starterForPath('custom.py')
    isNewDraft.value = true
    dirty.value = false
    return
  }
  const token = getAuthToken()
  if (!token) return
  loading.value = true
  try {
    const detail = await readScriptFile(token, clean)
    content.value = detail.content
    isNewDraft.value = false
    dirty.value = false
  } catch {
    // Path does not exist yet -> treat seamlessly as a new inline script
    content.value = starterForPath(clean)
    isNewDraft.value = true
    dirty.value = true
  } finally {
    loading.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (!open) return
    const initial = (props.scriptPath || '').trim() || `custom_${Date.now().toString(36)}.py`
    openPath(initial)
    if (showFileDrawer.value) loadFileList()
  },
  { immediate: true }
)

const toggleFileDrawer = () => {
  showFileDrawer.value = !showFileDrawer.value
  if (showFileDrawer.value && files.value.length === 0) {
    loadFileList()
  }
}

const handleNewBlank = () => {
  const suggested = `custom_${Date.now().toString(36)}.py`
  scriptPathInput.value = suggested
  content.value = starterForPath(suggested)
  isNewDraft.value = true
  dirty.value = true
}

const handleSave = async () => {
  const token = getAuthToken()
  const clean = scriptPathInput.value.trim().replace(/\\/g, '/').replace(/^\/+/, '')
  if (!token || !clean || saving.value) return
  saving.value = true
  try {
    const saved = await saveScriptFile(token, clean, content.value)
    scriptPathInput.value = saved.path
    isNewDraft.value = false
    dirty.value = false
    emit('update:scriptPath', saved.path)
    emit('saved', saved.path)
    toast.success(locale.value === 'zh' ? `已保存 ${saved.path}` : `Saved ${saved.path}`)
    if (showFileDrawer.value) loadFileList()
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '保存失败' : 'Save failed'))
  } finally {
    saving.value = false
  }
}

const handleUpload = async (evt: Event, preserveFolder: boolean) => {
  const input = evt.target as HTMLInputElement
  const selected = Array.from(input?.files || [])
  if (!selected.length) return
  const token = getAuthToken()
  if (!token) return
  uploading.value = true
  let uploaded = 0
  let lastPath = ''
  try {
    for (const file of selected) {
      const dotIdx = file.name.lastIndexOf('.')
      const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : ''
      if (!_ALLOWED_UPLOAD_EXTS.has(ext) || file.name.startsWith('.')) continue
      let relPath = ''
      if (preserveFolder) {
        const rawRel = String((file as any).webkitRelativePath || '').replace(/\\/g, '/')
        const parts = rawRel.split('/').filter(Boolean)
        if (parts.some((p) => p === '__pycache__' || p === '.git' || p === 'node_modules')) continue
        relPath = parts.length > 1 ? parts.slice(1).join('/') : file.name
      }
      try {
        const saved = await uploadScriptFile(token, file, '', relPath)
        uploaded += 1
        lastPath = saved.path
      } catch {
        // skip unsupported or oversized file
      }
    }
    if (uploaded > 0) {
      toast.success(
        locale.value === 'zh' ? `已上传 ${uploaded} 个文件` : `Uploaded ${uploaded} file(s)`
      )
      await loadFileList()
      if (lastPath) {
        await openPath(lastPath)
        emit('update:scriptPath', lastPath)
        emit('saved', lastPath)
      }
    } else {
      toast.error(locale.value === 'zh' ? '未上传有效脚本文件' : 'No valid script uploaded')
    }
  } finally {
    uploading.value = false
    if (input) input.value = ''
  }
}

const handleDeleteFile = async (rel: string) => {
  const token = getAuthToken()
  if (!token) return
  const ok = await ask({
    message:
      locale.value === 'zh'
        ? `确定删除文件「${rel}」？`
        : `Delete "${rel}" permanently?`,
    danger: true,
  })
  if (!ok) return
  try {
    await deleteScriptFile(token, rel)
    toast.success(locale.value === 'zh' ? '已删除' : 'Deleted')
    await loadFileList()
    emit('saved', '')
    if (scriptPathInput.value === rel) {
      handleNewBlank()
    }
  } catch (e: any) {
    toast.error(e?.message || 'Delete failed')
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '在线编辑 / 新建脚本代码' : 'Edit / Create Script Code'"
    maxWidthClass="max-w-4xl"
  >
    <div class="space-y-2.5 text-xs">
      <input
        ref="fileInputRef"
        type="file"
        multiple
        accept=".py,.js,.mjs,.cjs,.sh,.json,.txt,.yaml,.yml,.ini,.env"
        class="hidden"
        @change="handleUpload($event, false)"
      />
      <input
        ref="folderInputRef"
        type="file"
        webkitdirectory
        multiple
        class="hidden"
        @change="handleUpload($event, true)"
      />

      <!-- Top Bar -->
      <div class="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          @click="toggleFileDrawer"
          class="tg-btn-secondary h-8 px-2.5 rounded-md text-xs inline-flex items-center gap-1 shrink-0"
          :class="showFileDrawer ? '!border-[var(--tg-accent)] text-[var(--tg-accent)]' : ''"
        >
          <FolderOpen class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '文件列表' : 'Files' }}</span>
        </button>
        <input
          v-model="scriptPathInput"
          type="text"
          @input="dirty = true"
          :placeholder="locale === 'zh' ? '相对路径（如 中转站签到/my_task.py）' : 'Relative path (e.g. my_task.py)'"
          class="tg-input h-8 px-2.5 rounded-md font-mono text-xs flex-1 min-w-[180px]"
        />
        <span
          v-if="isNewDraft"
          class="px-1.5 py-0.5 rounded text-[10px] bg-sky-500/15 text-sky-300 border border-sky-500/25 shrink-0"
        >
          {{ locale === 'zh' ? '新建' : 'New' }}
        </span>
        <span
          v-else-if="dirty"
          class="px-1.5 py-0.5 rounded text-[10px] bg-amber-500/15 text-amber-300 shrink-0"
        >
          {{ locale === 'zh' ? '未保存' : 'Unsaved' }}
        </span>
        <button
          type="button"
          :disabled="uploading"
          @click="fileInputRef?.click()"
          class="tg-btn-secondary h-8 px-2.5 rounded-md text-xs inline-flex items-center gap-1 shrink-0"
        >
          <Upload class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '上传' : 'Upload' }}</span>
        </button>
        <button
          type="button"
          :disabled="saving || !scriptPathInput.trim()"
          @click="handleSave"
          class="tg-accent-btn h-8 px-3 rounded-md text-xs inline-flex items-center gap-1 shrink-0 disabled:opacity-50"
        >
          <Save class="w-3.5 h-3.5" />
          <span>{{ saving ? '...' : (locale === 'zh' ? '保存并绑定' : 'Save & Bind') }}</span>
        </button>
      </div>

      <!-- Body -->
      <div class="grid grid-cols-1 gap-2.5" :class="showFileDrawer ? 'md:grid-cols-12' : ''">
        <!-- Optional Compact File Drawer -->
        <div
          v-if="showFileDrawer"
          class="md:col-span-4 rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/35 flex flex-col max-h-[58vh] overflow-hidden"
        >
          <div class="px-2.5 py-2 border-b border-[var(--tg-border)] flex items-center justify-between gap-1.5">
            <span class="text-[11px] font-medium text-[var(--tg-muted)]">
              {{ locale === 'zh' ? `全部文件 (${files.length})` : `Files (${files.length})` }}
            </span>
            <div class="flex items-center gap-1">
              <button
                type="button"
                @click="folderInputRef?.click()"
                class="tg-dock-btn w-6 h-6 rounded inline-flex items-center justify-center"
                :title="locale === 'zh' ? '上传整个文件夹（保留子目录与依赖库）' : 'Upload folder'"
              >
                <FolderUp class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                @click="handleNewBlank"
                class="tg-dock-btn w-6 h-6 rounded inline-flex items-center justify-center"
                :title="locale === 'zh' ? '新建空白脚本' : 'New blank script'"
              >
                <Plus class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
          <div class="flex-1 overflow-y-auto divide-y divide-[var(--tg-divider)]">
            <div v-if="loadingFiles" class="p-6 text-center text-[11px] text-[var(--tg-muted)]">...</div>
            <div v-else-if="files.length === 0" class="p-6 text-center text-[11px] text-[var(--tg-muted)]">
              {{ locale === 'zh' ? '暂无文件' : 'No files' }}
            </div>
            <div
              v-for="item in files"
              :key="item.path"
              class="px-2.5 py-1.5 flex items-center justify-between gap-1.5 hover:bg-[var(--tg-hover)] transition-colors"
              :class="scriptPathInput === item.path ? 'bg-[var(--tg-accent)]/12' : ''"
            >
              <button
                type="button"
                @click="openPath(item.path)"
                class="min-w-0 flex-1 text-left cursor-pointer"
              >
                <div class="text-[11px] font-medium text-[var(--tg-text)] truncate">{{ item.name }}</div>
                <div v-if="item.folder" class="text-[10px] font-mono text-[var(--tg-muted)] truncate">{{ item.folder }}</div>
              </button>
              <button
                type="button"
                @click="handleDeleteFile(item.path)"
                class="tg-dock-btn w-6 h-6 rounded inline-flex items-center justify-center hover:!text-rose-400 shrink-0"
                :title="locale === 'zh' ? '删除' : 'Delete'"
              >
                <Trash2 class="w-3 h-3" />
              </button>
            </div>
          </div>
        </div>

        <!-- Code Editor -->
        <div
          class="rounded-md border border-[var(--tg-border)] bg-black/25 overflow-hidden flex flex-col"
          :class="showFileDrawer ? 'md:col-span-8' : ''"
        >
          <div v-if="loading" class="h-[54vh] flex items-center justify-center text-[var(--tg-muted)]">
            Loading...
          </div>
          <textarea
            v-else
            v-model="content"
            @input="dirty = true"
            spellcheck="false"
            class="w-full h-[54vh] p-3 font-mono text-xs bg-transparent text-[var(--tg-text)] outline-none resize-y leading-relaxed"
          ></textarea>
        </div>
      </div>

      <p class="text-[10.5px] text-[var(--tg-muted)]">
        {{
          locale === 'zh'
            ? '保存后点击画布顶部的「运行」即可直接执行并查看实时日志；敏感环境变量请在「账号 → 变量管理」中统一加密配置。'
            : 'After saving, click Run on the canvas to execute and stream live logs. Manage encrypted env vars under Accounts → Variables.'
        }}
      </p>
    </div>
  </Modal>
</template>
