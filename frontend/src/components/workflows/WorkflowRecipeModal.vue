<script setup lang="ts">
import { ref } from 'vue'
import { getAuthToken } from '../../lib/jwt'
import { importWorkflowRecipe } from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import Modal from '../Modal.vue'

defineProps<{
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'imported'): void
}>()

const { locale } = useI18n()
const toast = useToast()

const recipePasteInput = ref('')
const recipeNameOverride = ref('')
const recipeImporting = ref(false)

const handleImportRecipeSubmit = async () => {
  const token = getAuthToken()
  const code = recipePasteInput.value.trim()
  if (!token || !code || recipeImporting.value) return
  recipeImporting.value = true
  try {
    const created = await importWorkflowRecipe(token, {
      recipe: code,
      name: recipeNameOverride.value.trim() || undefined,
      enabled: false,
    })
    recipePasteInput.value = ''
    recipeNameOverride.value = ''
    toast.success(
      locale.value === 'zh'
        ? `已导入「${created.name}」（默认暂停，请检查账号与目标后启用）`
        : `Imported "${created.name}" (paused by default)`
    )
    emit('imported')
    emit('close')
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '导入分享口令失败' : 'Recipe import failed'))
  } finally {
    recipeImporting.value = false
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '导入工作流分享口令' : 'Import Workflow Recipe'"
  >
    <div class="space-y-3 text-xs">
      <p class="text-[var(--tg-muted)] leading-relaxed">
        {{ locale === 'zh' ? '粘贴 tgsp-recipe:v1:... 开头的单行分享口令。导入后默认暂停并重置为通用账号，请确认目标与密钥后再启用。' : 'Paste a single-line tgsp-recipe:v1:... code. Imported workflows start paused with account bindings reset.' }}
      </p>
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '分享口令' : 'Recipe Code' }}</label>
        <textarea
          v-model="recipePasteInput"
          rows="4"
          placeholder="tgsp-recipe:v1:..."
          class="tg-input w-full p-2.5 rounded-md text-xs font-mono"
        ></textarea>
      </div>
      <div class="space-y-1">
        <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '自定义名称（选填）' : 'Custom Name (Optional)' }}</label>
        <input
          v-model="recipeNameOverride"
          type="text"
          :placeholder="locale === 'zh' ? '留空使用配方默认名称' : 'Leave blank to keep recipe name'"
          class="tg-input w-full h-8.5 px-2.5 rounded-md text-xs"
        />
      </div>
      <div class="flex justify-end gap-2 pt-2 border-t border-[var(--tg-border)]">
        <button
          type="button"
          @click="emit('close')"
          class="tg-btn-secondary h-8 px-3 rounded-md text-xs"
        >
          {{ locale === 'zh' ? '取消' : 'Cancel' }}
        </button>
        <button
          type="button"
          :disabled="recipeImporting || !recipePasteInput.trim()"
          @click="handleImportRecipeSubmit"
          class="tg-accent-btn h-8 px-3.5 rounded-md text-xs disabled:opacity-50"
        >
          {{ recipeImporting ? (locale === 'zh' ? '导入中...' : 'Importing...') : (locale === 'zh' ? '立即导入' : 'Import') }}
        </button>
      </div>
    </div>
  </Modal>
</template>
