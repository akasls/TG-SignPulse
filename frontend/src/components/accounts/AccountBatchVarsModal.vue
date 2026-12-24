<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { Plus, Trash2, Search, Upload } from 'lucide-vue-next'
import { getAuthToken } from '../../lib/jwt'
import {
  exportAccountVarsBatch,
  importAccountVarsBatch,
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

const props = defineProps<{
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'saved'): void
}>()

const { locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const activeTab = ref<'script_envs' | 'account_vars'>('script_envs')

// ---- Tab 1: Global Encrypted Script Env Vars ----
const envs = ref<ScriptEnvItem[]>([])
const envSearch = ref('')
const envsLoading = ref(false)
const envFormMode = ref<'none' | 'edit' | 'batch'>('none')
const editingEnvId = ref<string | null>(null)
const envForm = ref({ name: '', value: '', remark: '', enabled: true })
const envSaving = ref(false)
const batchEnvText = ref('')
const batchEnvOverwrite = ref(true)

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
  envsLoading.value = true
  try {
    const res = await listScriptEnvs(token)
    envs.value = res.items || []
  } catch (e: any) {
    toast.error(e?.message || 'Failed to load script env vars')
  } finally {
    envsLoading.value = false
  }
}

const openAddEnv = () => {
  editingEnvId.value = null
  envForm.value = { name: '', value: '', remark: '', enabled: true }
  envFormMode.value = 'edit'
}

const openEditEnv = (item: ScriptEnvItem) => {
  editingEnvId.value = item.id
  envForm.value = { name: item.name, value: '', remark: item.remark, enabled: item.enabled }
  envFormMode.value = 'edit'
}

const handleSaveEnv = async () => {
  const token = getAuthToken()
  if (!token || envSaving.value) return
  if (!envForm.value.name.trim()) {
    toast.error(locale.value === 'zh' ? '请填写变量名' : 'Variable name required')
    return
  }
  envSaving.value = true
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
    envFormMode.value = 'none'
    toast.success(locale.value === 'zh' ? '环境变量已加密保存' : 'Env var saved securely')
    await loadEnvs()
  } catch (e: any) {
    toast.error(e?.message || 'Save failed')
  } finally {
    envSaving.value = false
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
  if (!token || !batchEnvText.value.trim() || envSaving.value) return
  envSaving.value = true
  try {
    const res = await batchImportScriptEnvs(token, {
      raw_text: batchEnvText.value,
      overwrite: batchEnvOverwrite.value,
    })
    envFormMode.value = 'none'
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
    envSaving.value = false
  }
}

// ---- Tab 2: Batch TG Account Variables ({var.xxx}) ----
const rawText = ref('')
const overwrite = ref(true)
const loading = ref(false)
const saving = ref(false)

const loadExistingAccountVars = async () => {
  const token = getAuthToken()
  if (!token) return
  loading.value = true
  try {
    const res = await exportAccountVarsBatch(token)
    rawText.value = res.text || ''
  } catch (e: any) {
    toast.error(e?.message || 'Failed to load variables')
  } finally {
    loading.value = false
  }
}

const handleCopy = async () => {
  try {
    await navigator.clipboard.writeText(rawText.value)
    toast.success(locale.value === 'zh' ? '已复制变量文本' : 'Copied')
  } catch {
    toast.error(locale.value === 'zh' ? '复制失败' : 'Copy failed')
  }
}

const handleImportAccountVars = async () => {
  const token = getAuthToken()
  if (!token || !rawText.value.trim() || saving.value) return
  saving.value = true
  try {
    const res = await importAccountVarsBatch(token, {
      raw_text: rawText.value,
      overwrite: overwrite.value,
    })
    const msg =
      locale.value === 'zh'
        ? `已更新 ${res.updated_accounts} 个账号共 ${res.updated_vars} 项变量${res.errors.length ? `（${res.errors.length} 行错误）` : ''}`
        : `Updated ${res.updated_accounts} accounts (${res.updated_vars} vars)`
    toast.success(msg)
    emit('saved')
    if (!res.errors.length) {
      emit('close')
    }
  } catch (e: any) {
    toast.error(e?.message || 'Import failed')
  } finally {
    saving.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (!open) return
    envFormMode.value = 'none'
    loadEnvs()
    if (!rawText.value) loadExistingAccountVars()
  }
)
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '变量管理' : 'Variables Manager'"
    maxWidthClass="max-w-2xl"
  >
    <div class="space-y-3 text-xs">
      <!-- Internal Segmented Switcher -->
      <div class="inline-flex items-center p-0.5 rounded-md bg-[var(--tg-subtle)] border border-[var(--tg-border)]">
        <button
          type="button"
          @click="activeTab = 'script_envs'"
          class="h-7 px-3 rounded text-xs font-medium transition-colors cursor-pointer"
          :class="
            activeTab === 'script_envs'
              ? 'bg-[var(--tg-surface)] text-[var(--tg-text)] shadow-sm'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
          "
        >
          {{ locale === 'zh' ? `全局脚本变量（加密）${envs.length ? ` · ${envs.length}` : ''}` : `Script Env Vars${envs.length ? ` · ${envs.length}` : ''}` }}
        </button>
        <button
          type="button"
          @click="activeTab = 'account_vars'"
          class="h-7 px-3 rounded text-xs font-medium transition-colors cursor-pointer"
          :class="
            activeTab === 'account_vars'
              ? 'bg-[var(--tg-surface)] text-[var(--tg-text)] shadow-sm'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
          "
        >
          {{ locale === 'zh' ? 'TG 账号变量 ({var.xxx})' : 'TG Account Vars' }}
        </button>
      </div>

      <!-- TAB 1: Global Encrypted Script Env Vars -->
      <template v-if="activeTab === 'script_envs'">
        <!-- Inline Add / Edit Form -->
        <div
          v-if="envFormMode === 'edit'"
          class="rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/35 p-3 space-y-2.5"
        >
          <div class="flex items-center justify-between">
            <span class="font-medium text-[var(--tg-text)]">
              {{ editingEnvId ? (locale === 'zh' ? '编辑环境变量' : 'Edit Env Var') : (locale === 'zh' ? '新建环境变量' : 'New Env Var') }}
            </span>
            <button type="button" @click="envFormMode = 'none'" class="text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer">
              {{ locale === 'zh' ? '取消' : 'Cancel' }}
            </button>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <input
              v-model="envForm.name"
              type="text"
              placeholder="WZW_ACCOUNT"
              class="tg-input w-full h-8 px-2.5 rounded-md font-mono text-xs"
            />
            <input
              v-model="envForm.remark"
              type="text"
              :placeholder="locale === 'zh' ? '备注（选填）' : 'Remark (optional)'"
              class="tg-input w-full h-8 px-2.5 rounded-md text-xs"
            />
          </div>
          <textarea
            v-model="envForm.value"
            rows="4"
            :placeholder="
              editingEnvId
                ? (locale === 'zh' ? '留空保留原加密值；支持多行多账号' : 'Leave blank to keep existing value')
                : (locale === 'zh' ? '支持多行，一行一个账号或 Cookie' : 'Multi-line supported')
            "
            class="tg-input w-full p-2.5 rounded-md font-mono text-xs"
          ></textarea>
          <div class="flex items-center justify-between">
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input v-model="envForm.enabled" type="checkbox" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '启用' : 'Enabled' }}</span>
            </label>
            <button
              type="button"
              :disabled="envSaving"
              @click="handleSaveEnv"
              class="tg-accent-btn h-7.5 px-3 rounded-md text-xs disabled:opacity-50"
            >
              {{ envSaving ? '...' : (locale === 'zh' ? '加密保存' : 'Save') }}
            </button>
          </div>
        </div>

        <!-- Inline Batch .env Import Form -->
        <div
          v-else-if="envFormMode === 'batch'"
          class="rounded-md border border-[var(--tg-border)] bg-[var(--tg-subtle)]/35 p-3 space-y-2.5"
        >
          <div class="flex items-center justify-between">
            <span class="font-medium text-[var(--tg-text)]">{{ locale === 'zh' ? '批量导入 (.env)' : 'Batch Import (.env)' }}</span>
            <button type="button" @click="envFormMode = 'none'" class="text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] cursor-pointer">
              {{ locale === 'zh' ? '取消' : 'Cancel' }}
            </button>
          </div>
          <textarea
            v-model="batchEnvText"
            rows="6"
            placeholder='WZW_ACCOUNT="1001 user1 pass1\n1002 user2 pass2"'
            class="tg-input w-full p-2.5 rounded-md font-mono text-xs"
          ></textarea>
          <div class="flex items-center justify-between">
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input v-model="batchEnvOverwrite" type="checkbox" class="accent-emerald-500" />
              <span>{{ locale === 'zh' ? '覆盖同名变量' : 'Overwrite existing' }}</span>
            </label>
            <button
              type="button"
              :disabled="envSaving || !batchEnvText.trim()"
              @click="handleBatchImportEnvs"
              class="tg-accent-btn h-7.5 px-3 rounded-md text-xs disabled:opacity-50"
            >
              {{ envSaving ? '...' : (locale === 'zh' ? '开始导入' : 'Import') }}
            </button>
          </div>
        </div>

        <!-- List Toolbar -->
        <template v-else>
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div class="relative flex-1">
              <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                v-model="envSearch"
                :placeholder="locale === 'zh' ? '搜索变量名或备注...' : 'Search name or remark...'"
                class="tg-input w-full h-8 pl-8 pr-2.5 rounded-md text-xs"
              />
            </div>
            <div class="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                @click="envFormMode = 'batch'"
                class="tg-btn-secondary h-8 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
              >
                <Upload class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '批量导入' : 'Import .env' }}</span>
              </button>
              <button
                type="button"
                @click="openAddEnv"
                class="tg-accent-btn h-8 px-2.5 rounded-md text-xs inline-flex items-center gap-1"
              >
                <Plus class="w-3.5 h-3.5" />
                <span>{{ locale === 'zh' ? '新建' : 'Add' }}</span>
              </button>
            </div>
          </div>

          <div v-if="envsLoading" class="py-10 text-center text-[var(--tg-muted)]">Loading...</div>
          <div v-else-if="filteredEnvs.length === 0" class="py-10 text-center text-[var(--tg-muted)]">
            {{ locale === 'zh' ? '暂无脚本环境变量，点击「新建」或「批量导入」添加（自动 Fernet 加密存储）。' : 'No script environment variables yet.' }}
          </div>
          <div v-else class="max-h-[48vh] overflow-y-auto rounded-md border border-[var(--tg-border)] divide-y divide-[var(--tg-divider)]">
            <div
              v-for="item in filteredEnvs"
              :key="item.id"
              class="px-3 py-2 flex items-center justify-between gap-2 hover:bg-[var(--tg-hover)]/40"
            >
              <div class="min-w-0 space-y-0.5">
                <div class="flex items-center gap-1.5">
                  <span class="font-mono font-medium text-[var(--tg-text)]">{{ item.name }}</span>
                  <span
                    class="px-1.5 py-0.5 rounded text-[10px] font-mono"
                    :class="item.enabled ? 'bg-emerald-500/12 text-emerald-400' : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)]'"
                  >
                    {{ item.enabled ? (locale === 'zh' ? '启用' : 'On') : (locale === 'zh' ? '停用' : 'Off') }}
                  </span>
                  <span v-if="item.line_count > 1" class="text-[10px] font-mono text-[var(--tg-muted)]">
                    {{ item.line_count }}{{ locale === 'zh' ? '行' : 'L' }}
                  </span>
                </div>
                <div class="text-[11px] font-mono text-[var(--tg-muted)] truncate">
                  {{ item.value_masked }}<template v-if="item.remark"> · {{ item.remark }}</template>
                </div>
              </div>
              <div class="flex items-center gap-1 shrink-0">
                <button type="button" @click="handleToggleEnv(item)" class="tg-btn-secondary h-6.5 px-2 rounded text-[10.5px]">
                  {{ item.enabled ? (locale === 'zh' ? '停用' : 'Off') : (locale === 'zh' ? '启用' : 'On') }}
                </button>
                <button type="button" @click="openEditEnv(item)" class="tg-btn-secondary h-6.5 px-2 rounded text-[10.5px]">
                  {{ locale === 'zh' ? '编辑' : 'Edit' }}
                </button>
                <button
                  type="button"
                  @click="handleDeleteEnv(item)"
                  class="tg-dock-btn w-6.5 h-6.5 rounded inline-flex items-center justify-center hover:!text-rose-400"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>
        </template>
      </template>

      <!-- TAB 2: Batch TG Account Variables ({var.xxx}) -->
      <template v-else>
        <p class="text-[var(--tg-muted)] leading-relaxed">
          {{
            locale === 'zh'
              ? '每行格式：账号名,变量名=值[,变量2=值2]（支持 # 注释行）。适合批量配置 EVM/TON 钱包地址、UID、邮箱或邀请码。'
              : 'Format per line: account_name,key=value[,key2=value2] (# comments supported).'
          }}
        </p>
        <div class="flex items-center justify-between gap-2">
          <label class="flex items-center gap-2 cursor-pointer select-none">
            <input v-model="overwrite" type="checkbox" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '覆盖已存在同名变量' : 'Overwrite existing keys' }}</span>
          </label>
          <div class="flex items-center gap-1.5">
            <button type="button" :disabled="loading" @click="loadExistingAccountVars" class="tg-btn-secondary h-7 px-2.5 rounded text-[11px]">
              {{ loading ? '...' : (locale === 'zh' ? '拉取当前' : 'Load Current') }}
            </button>
            <button type="button" :disabled="!rawText.trim()" @click="handleCopy" class="tg-btn-secondary h-7 px-2.5 rounded text-[11px] disabled:opacity-40">
              {{ locale === 'zh' ? '复制' : 'Copy' }}
            </button>
          </div>
        </div>
        <textarea
          v-model="rawText"
          rows="8"
          placeholder="acc1,wallet=0x123...,email=a@b.com&#10;acc2,wallet=0x456...,ref_link=ABC"
          class="tg-input w-full p-2.5 rounded-md font-mono text-xs"
        ></textarea>
        <div class="flex justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
          <button type="button" @click="emit('close')" class="tg-btn-secondary h-8 px-3 rounded-md text-xs">
            {{ locale === 'zh' ? '取消' : 'Cancel' }}
          </button>
          <button
            type="button"
            :disabled="saving || !rawText.trim()"
            @click="handleImportAccountVars"
            class="tg-accent-btn h-8 px-3.5 rounded-md text-xs disabled:opacity-50"
          >
            {{ saving ? (locale === 'zh' ? '导入中...' : 'Importing...') : (locale === 'zh' ? '批量保存' : 'Save Batch') }}
          </button>
        </div>
      </template>
    </div>
  </Modal>
</template>
