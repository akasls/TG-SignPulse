<script setup lang="ts">
import { ref, watch } from 'vue'
import { getAuthToken } from '../../lib/jwt'
import { exportAccountVarsBatch, importAccountVarsBatch } from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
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

const rawText = ref('')
const overwrite = ref(true)
const loading = ref(false)
const saving = ref(false)

const loadExisting = async () => {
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

const handleImport = async () => {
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
    if (open && !rawText.value) {
      loadExisting()
    }
  }
)
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '批量导入 / 导出账号变量' : 'Batch Account Variables'"
  >
    <div class="space-y-3 text-xs">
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
          <button type="button" :disabled="loading" @click="loadExisting" class="tg-btn-secondary h-7 px-2.5 rounded text-[11px]">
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
          @click="handleImport"
          class="tg-accent-btn h-8 px-3.5 rounded-md text-xs disabled:opacity-50"
        >
          {{ saving ? (locale === 'zh' ? '导入中...' : 'Importing...') : (locale === 'zh' ? '批量保存' : 'Save Batch') }}
        </button>
      </div>
    </div>
  </Modal>
</template>
