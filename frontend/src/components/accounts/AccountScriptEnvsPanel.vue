<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { Plus, Trash2, Search, Upload } from 'lucide-vue-next'
import { getAuthToken } from '../../lib/jwt'
import {
  listScriptEnvs,
  createScriptEnv,
  updateScriptEnv,
  deleteScriptEnv,
  batchImportScriptEnvs,
  type ScriptEnvItem,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { useConfirm } from '../../composables/useConfirm'
import Modal from '../Modal.vue'

const { locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const loading = ref(true)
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

const filteredEnvs = computed(() => {
  const q = envSearch.value.trim().toLowerCase()
  if (!q) return envs.value
  return envs.value.filter(
    (e) => e.name.toLowerCase().includes(q) || (e.remark || '').toLowerCase().includes(q)
  )
})

const loadEnvs = async () => {
  const token = getAuthToken()
  if (!token) return
  loading.value = true
  try {
    const res = await listScriptEnvs(token)
    envs.value = res.items || []
  } catch (e: any) {
    toast.error(e?.message || 'Failed to load env vars')
  } finally {
    loading.value = false
  }
}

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
    await loadEnvs()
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
    await loadEnvs()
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

onMounted(loadEnvs)
</script>

<template>
  <div class="rounded-md tg-panel overflow-hidden">
    <div class="px-3.5 py-2.5 border-b border-[var(--tg-border)] flex flex-col sm:flex-row sm:items-center justify-between gap-2">
      <div class="relative w-full sm:w-64">
        <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
        <input
          v-model="envSearch"
          :placeholder="locale === 'zh' ? '搜索脚本环境变量名或备注...' : 'Search env name or remark...'"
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
          <span>{{ locale === 'zh' ? '批量导入 (.env)' : 'Batch Import' }}</span>
        </button>
        <button
          type="button"
          @click="openAddEnvModal"
          class="tg-accent-btn h-8 px-3 rounded-md text-xs inline-flex items-center gap-1.5"
        >
          <Plus class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? '新建变量' : 'Add Variable' }}</span>
        </button>
      </div>
    </div>

    <div v-if="loading" class="py-12 text-center text-xs text-[var(--tg-muted)]">Loading...</div>
    <div v-else-if="filteredEnvs.length === 0" class="py-12 text-center text-xs text-[var(--tg-muted)]">
      {{ locale === 'zh' ? '暂无脚本环境变量，点击右上角添加（如 WZW_ACCOUNT、PINGME_URL，支持多行账号并自动加密存储）。' : 'No script environment variables yet.' }}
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

    <!-- Add/Edit Env Var Modal -->
    <Modal :isOpen="showEnvModal" @close="showEnvModal = false" :title="editingEnvId ? (locale === 'zh' ? '编辑脚本环境变量' : 'Edit Env Var') : (locale === 'zh' ? '新建脚本环境变量' : 'Add Env Var')">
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
  </div>
</template>
