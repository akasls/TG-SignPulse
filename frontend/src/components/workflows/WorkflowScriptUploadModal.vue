<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { Upload, FolderUp, Workflow, ChevronDown, ChevronRight } from 'lucide-vue-next'
import { getAuthToken } from '../../lib/jwt'
import {
  listScriptFiles,
  uploadScriptFile,
  batchCreateWorkflowsFromScripts,
  type ScriptFileItem,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import Modal from '../Modal.vue'

const props = defineProps<{
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'created'): void
}>()

const { locale } = useI18n()
const toast = useToast()

const fileInputRef = ref<HTMLInputElement | null>(null)
const folderInputRef = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
const autoCreate = ref(true)
const triggerMode = ref<'range' | 'daily' | 'manual'>('range')
const startTime = ref('08:00')
const staggerMinutes = ref(5)
const windowMinutes = ref(60)
const timeoutSeconds = ref(180)
const subfolder = ref('')

const existingFiles = ref<ScriptFileItem[]>([])
const loadingExisting = ref(false)
const showExisting = ref(false)
const batchCreatingExisting = ref(false)

const _ALLOWED_UPLOAD_EXTS = new Set([
  '.py', '.js', '.mjs', '.cjs', '.sh', '.json', '.txt', '.yaml', '.yml', '.ini', '.env',
])
const _HELPER_FOLDER_PREFIXES = ['配置/', '报错调试/']

const isRunnableWorkflowCandidate = (path: string, ext: string): boolean => {
  if (!['.py', '.js', '.mjs', '.cjs', '.sh'].includes(ext.toLowerCase())) return false
  return !_HELPER_FOLDER_PREFIXES.some((prefix) => path.startsWith(prefix))
}

const existingRunnablePaths = computed(() =>
  existingFiles.value
    .filter((f) => isRunnableWorkflowCandidate(f.path, f.extension))
    .map((f) => f.path)
)

const loadExistingFiles = async () => {
  const token = getAuthToken()
  if (!token) return
  loadingExisting.value = true
  try {
    const res = await listScriptFiles(token, false)
    existingFiles.value = res.items || []
  } catch {
    // ignore
  } finally {
    loadingExisting.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open) loadExistingFiles()
  },
  { immediate: true }
)

const handleUpload = async (evt: Event, preserveFolder: boolean) => {
  const input = evt.target as HTMLInputElement
  const selected = Array.from(input?.files || [])
  if (!selected.length) return
  const token = getAuthToken()
  if (!token) return
  uploading.value = true
  const uploadedRunnable: string[] = []
  let uploadedCount = 0
  let skippedCount = 0

  try {
    for (const file of selected) {
      const dotIdx = file.name.lastIndexOf('.')
      const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : ''
      if (!_ALLOWED_UPLOAD_EXTS.has(ext) || file.name.startsWith('.')) {
        skippedCount += 1
        continue
      }
      let relPath = ''
      if (preserveFolder) {
        const rawRel = String((file as any).webkitRelativePath || '').replace(/\\/g, '/')
        const parts = rawRel.split('/').filter(Boolean)
        if (parts.some((p) => p === '__pycache__' || p === '.git' || p === 'node_modules')) {
          skippedCount += 1
          continue
        }
        relPath = parts.length > 1 ? parts.slice(1).join('/') : file.name
      }
      try {
        const saved = await uploadScriptFile(
          token,
          file,
          preserveFolder ? '' : subfolder.value.trim(),
          relPath
        )
        uploadedCount += 1
        if (isRunnableWorkflowCandidate(saved.path, saved.extension)) {
          uploadedRunnable.push(saved.path)
        }
      } catch {
        skippedCount += 1
      }
    }

    if (uploadedCount === 0) {
      toast.error(locale.value === 'zh' ? '未找到可上传的脚本文件' : 'No supported script files found')
      return
    }

    if (autoCreate.value && uploadedRunnable.length > 0) {
      const res = await batchCreateWorkflowsFromScripts(token, {
        paths: uploadedRunnable,
        trigger_mode: triggerMode.value,
        start_time: startTime.value,
        window_minutes: windowMinutes.value,
        stagger_minutes: staggerMinutes.value,
        timeout_seconds: timeoutSeconds.value,
        enabled: true,
      })
      toast.success(
        locale.value === 'zh'
          ? `上传 ${uploadedCount} 个文件，新增 ${res.created} 条工作流（跳过已建 ${res.skipped} 条）`
          : `Uploaded ${uploadedCount} files, created ${res.created} workflow(s)`
      )
      emit('created')
      emit('close')
    } else {
      toast.success(
        locale.value === 'zh'
          ? `上传完成：成功 ${uploadedCount} 个${skippedCount > 0 ? `，跳过 ${skippedCount} 个` : ''}`
          : `Uploaded ${uploadedCount} file(s)`
      )
      await loadExistingFiles()
    }
  } catch (e: any) {
    toast.error(e?.message || 'Upload failed')
  } finally {
    uploading.value = false
    if (input) input.value = ''
  }
}

const handleBatchCreateExisting = async () => {
  const token = getAuthToken()
  if (!token || !existingRunnablePaths.value.length || batchCreatingExisting.value) return
  batchCreatingExisting.value = true
  try {
    const res = await batchCreateWorkflowsFromScripts(token, {
      paths: existingRunnablePaths.value,
      trigger_mode: triggerMode.value,
      start_time: startTime.value,
      window_minutes: windowMinutes.value,
      stagger_minutes: staggerMinutes.value,
      timeout_seconds: timeoutSeconds.value,
      enabled: true,
    })
    toast.success(
      locale.value === 'zh'
        ? `批量补建完成：新增 ${res.created} 条，跳过已建 ${res.skipped} 条`
        : `Created ${res.created} workflow(s), skipped ${res.skipped}`
    )
    if (res.created > 0) {
      emit('created')
      emit('close')
    }
  } catch (e: any) {
    toast.error(e?.message || 'Batch create failed')
  } finally {
    batchCreatingExisting.value = false
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '上传脚本 / 文件夹' : 'Upload Scripts / Folder'"
    maxWidthClass="max-w-xl"
  >
    <div class="space-y-3.5 text-xs">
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

      <p class="text-[var(--tg-muted)] leading-relaxed">
        {{
          locale === 'zh'
            ? '支持多选上传脚本文件，或上传整个脚本文件夹（保留子目录结构，自动归档 配置/通用工具库.py 等依赖，忽略 __pycache__）。'
            : 'Upload multiple scripts or an entire folder while preserving subfolders and shared helper modules.'
        }}
      </p>

      <!-- Single Upload Optional Subfolder -->
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '文件上传目标子目录（选填，上传文件夹时自动保留原结构）' : 'Target subfolder for file upload (optional)' }}</label>
        <input
          v-model="subfolder"
          type="text"
          :placeholder="locale === 'zh' ? '例如 中转站签到' : 'e.g. checkin'"
          class="tg-input w-full h-8 px-2.5 rounded-md font-mono text-xs"
        />
      </div>

      <!-- Auto Schedule Options -->
      <div class="rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/35 p-3 space-y-2.5">
        <label class="flex items-center gap-2 cursor-pointer select-none font-medium text-[var(--tg-text)]">
          <input v-model="autoCreate" type="checkbox" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '自动为可执行脚本创建错峰定时工作流（跳过 配置/ 与已建脚本）' : 'Auto-create staggered workflows (skip helpers & existing)' }}</span>
        </label>
        <div v-if="autoCreate" class="grid grid-cols-2 sm:grid-cols-4 gap-2">
          <div class="space-y-1">
            <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '触发模式' : 'Mode' }}</label>
            <select v-model="triggerMode" class="tg-input w-full h-8 px-1.5 rounded text-[11px]">
              <option value="range">{{ locale === 'zh' ? '随机时段' : 'Random' }}</option>
              <option value="daily">{{ locale === 'zh' ? '每日定时' : 'Daily' }}</option>
              <option value="manual">{{ locale === 'zh' ? '手动' : 'Manual' }}</option>
            </select>
          </div>
          <div class="space-y-1">
            <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '起始时间' : 'Start' }}</label>
            <input v-model="startTime" type="text" class="tg-input w-full h-8 px-2 rounded font-mono text-[11px]" />
          </div>
          <div class="space-y-1">
            <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '错峰(分)' : 'Stagger' }}</label>
            <input v-model.number="staggerMinutes" type="number" min="0" max="60" class="tg-input w-full h-8 px-2 rounded font-mono text-[11px]" />
          </div>
          <div class="space-y-1">
            <label class="text-[10px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '超时(秒)' : 'Timeout' }}</label>
            <input v-model.number="timeoutSeconds" type="number" min="5" max="1800" class="tg-input w-full h-8 px-2 rounded font-mono text-[11px]" />
          </div>
        </div>
      </div>

      <!-- Primary Upload Buttons -->
      <div class="grid grid-cols-2 gap-2.5">
        <button
          type="button"
          :disabled="uploading"
          @click="fileInputRef?.click()"
          class="tg-btn-secondary h-10 px-3 rounded-md text-xs font-medium inline-flex items-center justify-center gap-1.5 disabled:opacity-50"
        >
          <Upload class="w-4 h-4 text-emerald-400" />
          <span>{{ uploading ? (locale === 'zh' ? '上传中...' : 'Uploading...') : (locale === 'zh' ? '选择脚本文件' : 'Select Files') }}</span>
        </button>
        <button
          type="button"
          :disabled="uploading"
          @click="folderInputRef?.click()"
          class="tg-accent-btn h-10 px-3 rounded-md text-xs font-medium inline-flex items-center justify-center gap-1.5 disabled:opacity-50"
        >
          <FolderUp class="w-4 h-4" />
          <span>{{ uploading ? (locale === 'zh' ? '上传中...' : 'Uploading...') : (locale === 'zh' ? '选择整个文件夹' : 'Select Folder') }}</span>
        </button>
      </div>

      <!-- Collapsible Existing Managed Scripts -->
      <div class="pt-2 border-t border-[var(--tg-border)]">
        <button
          type="button"
          @click="showExisting = !showExisting"
          class="w-full flex items-center justify-between text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer"
        >
          <span class="inline-flex items-center gap-1">
            <ChevronDown v-if="showExisting" class="w-3.5 h-3.5" />
            <ChevronRight v-else class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? `已托管脚本文件 (${existingFiles.length})` : `Managed script files (${existingFiles.length})` }}</span>
          </span>
          <span v-if="loadingExisting">...</span>
        </button>
        <div v-if="showExisting" class="mt-2 space-y-2">
          <div
            v-if="existingFiles.length === 0"
            class="py-3 text-center text-[11px] text-[var(--tg-muted)]"
          >
            {{ locale === 'zh' ? '当前暂无已托管脚本' : 'No managed scripts yet' }}
          </div>
          <template v-else>
            <div class="max-h-36 overflow-y-auto rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/25 divide-y divide-[var(--tg-divider)]">
              <div
                v-for="item in existingFiles"
                :key="item.path"
                class="px-2.5 py-1.5 font-mono text-[11px] text-[var(--tg-text)] truncate"
              >
                {{ item.path }}
              </div>
            </div>
            <button
              v-if="existingRunnablePaths.length > 0"
              type="button"
              :disabled="batchCreatingExisting"
              @click="handleBatchCreateExisting"
              class="tg-btn-soft w-full h-8 px-3 rounded-md text-xs inline-flex items-center justify-center gap-1.5 disabled:opacity-50"
            >
              <Workflow class="w-3.5 h-3.5" />
              <span>
                {{
                  batchCreatingExisting
                    ? '...'
                    : (locale === 'zh'
                        ? `为已存脚本批量补建工作流 (${existingRunnablePaths.length})`
                        : `Create workflows for existing (${existingRunnablePaths.length})`)
                }}
              </span>
            </button>
          </template>
        </div>
      </div>
    </div>
  </Modal>
</template>
