<script setup lang="ts">
import { ref } from 'vue'
import { Trash2 } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import { useI18n } from '../../composables/useI18n'

const { t, locale } = useI18n()

defineProps<{
  importForm: {
    account_name: string
    session_string: string
    remark: string
    proxy: string
    overwrite: boolean
  }
  batchImportForm: {
    text: string
    overwrite: boolean
    auto_assign_proxy: boolean
  }
  importLoading: boolean
  varsTargetAccount: string
  varsRows: Array<{ key: string; value: string }>
  varsSaving: boolean
}>()

const importTab = ref<'single' | 'batch'>('single')

const showImportModal = defineModel<boolean>('showImportModal', { required: true })
const showVarsModal = defineModel<boolean>('showVarsModal', { required: true })

const emit = defineEmits<{
  (e: 'import-session'): void
  (e: 'import-sessions-batch'): void
  (e: 'add-var-row'): void
  (e: 'remove-var-row', index: number): void
  (e: 'save-account-vars'): void
}>()
</script>

<template>
  <!-- Import Session String Modal -->
  <Modal :isOpen="showImportModal" @close="showImportModal = false" :title="locale === 'zh' ? '导入 Session String' : 'Import Session String'">
    <div class="space-y-4">
      <div class="grid grid-cols-2 border border-[var(--tg-border)] rounded bg-[var(--tg-subtle)] p-0.5 text-xs">
        <button
          type="button"
          @click="importTab = 'single'"
          class="h-7.5 rounded font-medium transition-colors"
          :class="importTab === 'single' ? 'bg-[var(--tg-panel)] text-[var(--tg-text)] border border-[var(--tg-border)]' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
        >
          {{ locale === 'zh' ? '单个导入' : 'Single' }}
        </button>
        <button
          type="button"
          @click="importTab = 'batch'"
          class="h-7.5 rounded font-medium transition-colors"
          :class="importTab === 'batch' ? 'bg-[var(--tg-panel)] text-[var(--tg-text)] border border-[var(--tg-border)]' : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'"
        >
          {{ locale === 'zh' ? '批量导入' : 'Batch Import' }}
        </button>
      </div>

      <template v-if="importTab === 'single'">
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '账号名称' : 'Account Name' }}</label>
          <input v-model="importForm.account_name" type="text" placeholder="my_account" class="tg-input w-full h-9 px-3 rounded text-xs" />
        </div>
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">Pyrogram Session String</label>
          <textarea v-model="importForm.session_string" rows="4" placeholder="1BQA..." class="tg-input w-full px-3 py-2 rounded text-xs font-mono break-all"></textarea>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div class="space-y-1.5">
            <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '备注（选填）' : 'Remark (Optional)' }}</label>
            <input v-model="importForm.remark" type="text" class="tg-input w-full h-9 px-3 rounded text-xs" />
          </div>
          <div class="space-y-1.5">
            <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '独立代理（选填）' : 'Proxy (Optional)' }}</label>
            <input v-model="importForm.proxy" type="text" placeholder="socks5://127.0.0.1:1080" class="tg-input w-full h-9 px-3 rounded text-xs font-mono" />
          </div>
        </div>
        <label class="flex items-center gap-2 text-xs text-[var(--tg-muted)] cursor-pointer">
          <input type="checkbox" v-model="importForm.overwrite" class="accent-emerald-500" />
          <span>{{ locale === 'zh' ? '同名账号已存在时覆盖' : 'Overwrite if account exists' }}</span>
        </label>
      </template>

      <template v-else>
        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">
            {{ locale === 'zh' ? '每行一个：账号名 | SessionString | 可选代理 | 可选#标签 | 可选备注（最多 100 行）' : 'One per line: name | SessionString | optional proxy | optional #tag | optional remark (max 100)' }}
          </label>
          <textarea
            v-model="batchImportForm.text"
            rows="6"
            placeholder="acc_01 | 1BQA... | socks5://127.0.0.1:1080 | #主力 #美区 | 备用备注"
            class="tg-input w-full px-3 py-2 rounded text-xs font-mono"
          ></textarea>
        </div>
        <div class="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-[var(--tg-muted)]">
          <label class="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" v-model="batchImportForm.overwrite" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '覆盖同名账号' : 'Overwrite existing' }}</span>
          </label>
          <label class="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" v-model="batchImportForm.auto_assign_proxy" class="accent-emerald-500" />
            <span>{{ locale === 'zh' ? '未填代理时自动从代理池分配' : 'Auto-assign proxy from pool' }}</span>
          </label>
        </div>
      </template>
    </div>
    <template #footer>
      <button @click="showImportModal = false" class="px-4 py-2 rounded text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
      <button
        @click="importTab === 'single' ? emit('import-session') : emit('import-sessions-batch')"
        :disabled="importLoading"
        class="px-4 py-2 rounded text-xs font-medium tg-accent-btn disabled:opacity-50"
      >
        {{ importLoading ? (locale === 'zh' ? '导入中...' : 'Importing...') : (importTab === 'batch' ? (locale === 'zh' ? '批量导入' : 'Import Batch') : (locale === 'zh' ? '确认导入' : 'Import')) }}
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
      <div class="space-y-2 max-h-64 overflow-y-auto pr-1">
        <div v-for="(row, idx) in varsRows" :key="idx" class="flex items-center gap-2">
          <input
            v-model="row.key"
            type="text"
            placeholder="uid"
            class="tg-input w-32 h-8.5 px-2.5 rounded text-xs font-mono"
          />
          <input
            v-model="row.value"
            type="text"
            :placeholder="locale === 'zh' ? '对应取值' : 'Value'"
            class="tg-input flex-1 min-w-0 h-8.5 px-2.5 rounded text-xs font-mono"
          />
          <button
            type="button"
            @click="emit('remove-var-row', idx)"
            :aria-label="locale === 'zh' ? '删除变量' : 'Remove variable'"
            class="p-1.5 rounded text-[var(--tg-muted)] hover:text-rose-500 hover:bg-rose-500/10"
          >
            <Trash2 class="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
      <button
        type="button"
        @click="emit('add-var-row')"
        class="w-full py-1.5 rounded text-xs text-[var(--tg-muted)] hover:text-emerald-400 border border-dashed border-[var(--tg-border)] hover:border-emerald-500/60 transition-colors"
      >
        + {{ locale === 'zh' ? '添加变量' : 'Add Variable' }}
      </button>
    </div>
    <template #footer>
      <button @click="showVarsModal = false" class="px-3 py-2 rounded text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]">{{ t('common.cancel') }}</button>
      <button @click="emit('save-account-vars')" :disabled="varsSaving" class="px-4 py-2 rounded text-xs font-medium tg-accent-btn disabled:opacity-50">
        {{ varsSaving ? (locale === 'zh' ? '保存中...' : 'Saving...') : t('common.save') }}
      </button>
    </template>
  </Modal>
</template>
