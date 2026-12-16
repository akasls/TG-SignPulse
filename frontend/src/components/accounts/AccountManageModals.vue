<script setup lang="ts">
import { Trash2 } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import { useI18n } from '../../composables/useI18n'

const { t, locale } = useI18n()

defineProps<{
  selectedCount: number
  importForm: {
    account_name: string
    session_string: string
    remark: string
    proxy: string
    overwrite: boolean
  }
  importLoading: boolean
  batchTagLoading: boolean
  batchProxyLoading: boolean
  varsTargetAccount: string
  varsRows: Array<{ key: string; value: string }>
  varsSaving: boolean
}>()

const showImportModal = defineModel<boolean>('showImportModal', { required: true })
const showBatchTagModal = defineModel<boolean>('showBatchTagModal', { required: true })
const batchTagMode = defineModel<'add' | 'set' | 'remove'>('batchTagMode', { required: true })
const batchTagInput = defineModel<string>('batchTagInput', { required: true })
const showBatchProxyModal = defineModel<boolean>('showBatchProxyModal', { required: true })
const batchProxyInput = defineModel<string>('batchProxyInput', { required: true })
const showVarsModal = defineModel<boolean>('showVarsModal', { required: true })

const emit = defineEmits<{
  (e: 'import-session'): void
  (e: 'apply-batch-tags'): void
  (e: 'apply-batch-proxy', clear: boolean): void
  (e: 'add-var-row'): void
  (e: 'remove-var-row', index: number): void
  (e: 'save-account-vars'): void
}>()
</script>

<template>
  <!-- Import Session String Modal -->
  <Modal :isOpen="showImportModal" @close="showImportModal = false" :title="locale === 'zh' ? '导入 Session String' : 'Import Session String'">
    <div class="space-y-4">
      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '账号名称' : 'Account Name' }}</label>
        <input v-model="importForm.account_name" type="text" placeholder="my_account" class="w-full px-3 py-2 rounded-md text-sm bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500" />
      </div>
      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">Pyrogram Session String</label>
        <textarea v-model="importForm.session_string" rows="4" placeholder="1BQA..." class="w-full px-3 py-2 rounded-md text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500 break-all"></textarea>
      </div>
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '备注（选填）' : 'Remark (Optional)' }}</label>
          <input v-model="importForm.remark" type="text" class="w-full px-3 py-2 rounded-md text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500" />
        </div>
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '独立代理（选填）' : 'Proxy (Optional)' }}</label>
          <input v-model="importForm.proxy" type="text" placeholder="socks5://127.0.0.1:1080" class="w-full px-3 py-2 rounded-md text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500" />
        </div>
      </div>
      <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer">
        <input type="checkbox" v-model="importForm.overwrite" class="accent-blue-600" />
        <span>{{ locale === 'zh' ? '同名账号已存在时覆盖' : 'Overwrite if account exists' }}</span>
      </label>
    </div>
    <template #footer>
      <button @click="showImportModal = false" class="px-4 py-2 rounded-md text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
      <button @click="emit('import-session')" :disabled="importLoading" class="px-4 py-2 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-50">
        {{ importLoading ? (locale === 'zh' ? '导入中...' : 'Importing...') : (locale === 'zh' ? '确认导入' : 'Import') }}
      </button>
    </template>
  </Modal>

  <!-- Batch Tag Modal -->
  <Modal :isOpen="showBatchTagModal" @close="showBatchTagModal = false" :title="locale === 'zh' ? `批量编辑分组标签（已选 ${selectedCount} 个）` : `Batch Tags (${selectedCount})`">
    <div class="space-y-4">
      <div class="grid grid-cols-3 gap-1.5">
        <button
          v-for="m in [
            { id: 'add', zh: '追加标签', en: 'Add' },
            { id: 'set', zh: '覆盖替换', en: 'Replace' },
            { id: 'remove', zh: '移除标签', en: 'Remove' },
          ]"
          :key="m.id"
          type="button"
          @click="batchTagMode = m.id as 'add' | 'set' | 'remove'"
          class="py-1.5 rounded-md text-xs border transition-colors"
          :class="
            batchTagMode === m.id
              ? 'bg-blue-50 dark:bg-blue-600 text-blue-700 dark:text-blue-100 border-blue-600/40 font-medium'
              : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)] border-[var(--tg-border)]'
          "
        >
          {{ locale === 'zh' ? m.zh : m.en }}
        </button>
      </div>
      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '标签名（逗号或空格分隔，用于任务 @tag:分组 绑定）' : 'Tags (comma or space separated)' }}</label>
        <input
          v-model="batchTagInput"
          type="text"
          placeholder="主号, Emby, 抽奖"
          class="w-full px-3 py-2 rounded-md text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500"
        />
      </div>
    </div>
    <template #footer>
      <button @click="showBatchTagModal = false" class="px-4 py-2 rounded-md text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
      <button @click="emit('apply-batch-tags')" :disabled="batchTagLoading" class="px-4 py-2 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-50">
        {{ batchTagLoading ? (locale === 'zh' ? '应用中...' : 'Saving...') : (locale === 'zh' ? '确认应用' : 'Apply') }}
      </button>
    </template>
  </Modal>

  <!-- Batch Proxy Modal -->
  <Modal :isOpen="showBatchProxyModal" @close="showBatchProxyModal = false" :title="locale === 'zh' ? `批量配置独立代理（已选 ${selectedCount} 个）` : `Batch Proxy (${selectedCount})`">
    <div class="space-y-3">
      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '代理地址（socks5 / http / https）' : 'Proxy URL (socks5 / http / https)' }}</label>
        <input
          v-model="batchProxyInput"
          type="text"
          placeholder="socks5://127.0.0.1:1080"
          class="w-full px-3 py-2 rounded-md text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500"
        />
      </div>
      <p class="text-[11px] text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '可为选中的多个账号统一绑定独立代理，或点击「清除独立代理」恢复使用全局代理。' : 'Assign one proxy to all selected accounts, or clear to fall back to the global proxy.' }}
      </p>
    </div>
    <template #footer>
      <button @click="emit('apply-batch-proxy', true)" :disabled="batchProxyLoading" class="px-3 py-2 rounded-md text-xs text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 disabled:opacity-50">
        {{ locale === 'zh' ? '清除独立代理' : 'Clear Proxy' }}
      </button>
      <button @click="showBatchProxyModal = false" class="px-3 py-2 rounded-md text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
      <button @click="emit('apply-batch-proxy', false)" :disabled="batchProxyLoading" class="px-4 py-2 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-50">
        {{ batchProxyLoading ? (locale === 'zh' ? '应用中...' : 'Saving...') : (locale === 'zh' ? '应用代理' : 'Apply Proxy') }}
      </button>
    </template>
  </Modal>

  <!-- Per-Account Custom Variables Modal -->
  <Modal
    :isOpen="showVarsModal"
    @close="showVarsModal = false"
    :title="locale === 'zh' ? `账号自定义变量 · ${varsTargetAccount}` : `Account Variables · ${varsTargetAccount}`"
  >
    <div class="space-y-3">
      <p class="text-[11px] text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '在消息模板中用 {var.键名} 自动替换。' : 'Use {var.key} in workflow templates.' }}
      </p>
      <div class="space-y-2 max-h-64 overflow-y-auto custom-scrollbar pr-1">
        <div v-for="(row, idx) in varsRows" :key="idx" class="flex items-center gap-2">
          <input
            v-model="row.key"
            type="text"
            placeholder="uid"
            class="w-32 px-2.5 py-1.5 rounded-md text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500"
          />
          <input
            v-model="row.value"
            type="text"
            :placeholder="locale === 'zh' ? '对应取值' : 'Value'"
            class="flex-1 min-w-0 px-2.5 py-1.5 rounded-md text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-blue-500"
          />
          <button
            type="button"
            @click="emit('remove-var-row', idx)"
            :aria-label="locale === 'zh' ? '删除变量' : 'Remove variable'"
            class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-rose-500 hover:bg-rose-500/10"
          >
            <Trash2 class="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
      <button
        type="button"
        @click="emit('add-var-row')"
        class="w-full py-1.5 rounded-md text-xs text-[var(--tg-muted)] hover:text-blue-600 border border-dashed border-[var(--tg-border)] hover:border-blue-600 transition-colors"
      >
        + {{ locale === 'zh' ? '添加变量' : 'Add Variable' }}
      </button>
    </div>
    <template #footer>
      <button @click="showVarsModal = false" class="px-3 py-2 rounded-md text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
      <button @click="emit('save-account-vars')" :disabled="varsSaving" class="px-4 py-2 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-50">
        {{ varsSaving ? (locale === 'zh' ? '保存中...' : 'Saving...') : t('common.save') }}
      </button>
    </template>
  </Modal>
</template>
