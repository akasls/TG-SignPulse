<script setup lang="ts">
import { ref, watch } from 'vue'
import { Blocks, Plus, Trash2, Save, Loader2, Sparkles } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import {
  listWorkflowMacros,
  createWorkflowMacro,
  deleteWorkflowMacro,
  type WorkflowCategory,
  type WorkflowMacroItem,
  type WorkflowStep,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const props = defineProps<{
  isOpen: boolean
  currentSteps: WorkflowStep[]
  currentCategory: WorkflowCategory
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'insert-macro', macro: WorkflowMacroItem): void
}>()

const { locale, t } = useI18n()
const toast = useToast()

const activeTab = ref<'browse' | 'save'>('browse')
const loading = ref(false)
const saving = ref(false)
const macros = ref<WorkflowMacroItem[]>([])

const newName = ref('')
const newDesc = ref('')

const stepLabel = (type: string) => {
  const key = `workflows.step.${type}`
  const tr = t(key)
  return tr !== key ? tr : type
}

const loadMacros = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  loading.value = true
  try {
    const rows = await listWorkflowMacros(token)
    macros.value = Array.isArray(rows) ? rows : []
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '加载动作宏失败' : 'Failed to load macros'))
  } finally {
    loading.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open) {
      activeTab.value = 'browse'
      loadMacros()
    }
  }
)

const handleInsert = (macro: WorkflowMacroItem) => {
  emit('insert-macro', macro)
  emit('close')
}

const handleSaveCurrentAsMacro = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || saving.value) return
  if (!newName.value.trim()) {
    toast.error(locale.value === 'zh' ? '请填写动作宏名称' : 'Macro name is required')
    return
  }
  if (!props.currentSteps.length) {
    toast.error(locale.value === 'zh' ? '当前画布暂无步骤可保存' : 'No steps on canvas to save')
    return
  }
  saving.value = true
  try {
    await createWorkflowMacro(token, {
      name: newName.value.trim(),
      description: newDesc.value.trim(),
      category: props.currentCategory,
      steps: props.currentSteps,
    })
    toast.success(locale.value === 'zh' ? `已保存动作宏「${newName.value.trim()}」` : `Saved macro "${newName.value.trim()}"`)
    newName.value = ''
    newDesc.value = ''
    activeTab.value = 'browse'
    await loadMacros()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '保存动作宏失败' : 'Failed to save macro'))
  } finally {
    saving.value = false
  }
}

const handleDeleteMacro = async (macro: WorkflowMacroItem) => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token || macro.builtin) return
  try {
    await deleteWorkflowMacro(token, macro.id)
    toast.success(locale.value === 'zh' ? `已删除动作宏「${macro.name}」` : `Deleted macro "${macro.name}"`)
    await loadMacros()
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '删除失败' : 'Delete failed'))
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '可复用动作宏 / 节点组' : 'Reusable Action Macros'"
    maxWidthClass="max-w-2xl"
  >
    <div class="space-y-4">
      <!-- Mode Tabs -->
      <div class="flex items-center gap-1.5 border-b border-[var(--tg-border)] pb-2.5">
        <button
          type="button"
          @click="activeTab = 'browse'"
          class="px-3 py-1.5 rounded-full text-xs font-medium inline-flex items-center gap-1.5 transition-colors"
          :class="
            activeTab === 'browse'
              ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
          "
        >
          <Blocks class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? `插入动作宏 (${macros.length})` : `Insert Macro (${macros.length})` }}</span>
        </button>
        <button
          type="button"
          @click="activeTab = 'save'"
          class="px-3 py-1.5 rounded-full text-xs font-medium inline-flex items-center gap-1.5 transition-colors"
          :class="
            activeTab === 'save'
              ? 'bg-[#e5f3fb] dark:bg-[#2b5278] text-[#0077b5] dark:text-[#e8f4ff]'
              : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
          "
        >
          <Save class="w-3.5 h-3.5" />
          <span>{{ locale === 'zh' ? `存当前 ${currentSteps.length} 步为宏` : `Save Current (${currentSteps.length})` }}</span>
        </button>
      </div>

      <!-- Browse & Insert Tab -->
      <template v-if="activeTab === 'browse'">
        <div v-if="loading" class="flex items-center justify-center py-12">
          <Loader2 class="w-5 h-5 animate-spin text-[var(--tg-muted)]" />
        </div>
        <div v-else class="space-y-2.5 max-h-[52vh] overflow-y-auto pr-0.5">
          <div
            v-for="m in macros"
            :key="m.id"
            class="p-3.5 rounded-xl bg-[var(--tg-subtle)]/70 border border-[var(--tg-border)] hover:border-[#0088cc] dark:hover:border-[#5eb5f7] transition-colors flex flex-col gap-2.5"
          >
            <div class="flex items-start justify-between gap-3">
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <span class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ m.name }}</span>
                  <span
                    class="px-1.5 py-0.5 rounded-md text-[10px] font-medium shrink-0"
                    :class="
                      m.builtin
                        ? 'bg-[#e5f3fb] dark:bg-[#2b5278]/70 text-[#0077b5] dark:text-[#7dd3fc]'
                        : 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-400'
                    "
                  >
                    {{ m.builtin ? (locale === 'zh' ? '内置' : 'Built-in') : (locale === 'zh' ? '自定义' : 'Custom') }}
                  </span>
                </div>
                <p v-if="m.description" class="text-[11px] text-[var(--tg-muted)] mt-0.5 leading-relaxed">
                  {{ m.description }}
                </p>
              </div>
              <div class="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  @click="handleInsert(m)"
                  class="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-medium tg-accent-btn"
                >
                  <Plus class="w-3.5 h-3.5" />
                  <span>{{ locale === 'zh' ? '追加到画布' : 'Append' }}</span>
                </button>
                <button
                  v-if="!m.builtin"
                  type="button"
                  @click="handleDeleteMacro(m)"
                  :aria-label="locale === 'zh' ? '删除动作宏' : 'Delete macro'"
                  class="p-1.5 rounded-lg text-[var(--tg-muted)] hover:text-rose-500 hover:bg-rose-500/10 transition-colors"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            <!-- Step Chain Preview -->
            <div class="flex flex-wrap items-center gap-1">
              <template v-for="(step, idx) in m.steps" :key="idx">
                <span class="px-2 py-0.5 rounded-lg text-[10px] bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)]">
                  {{ idx + 1 }}. {{ stepLabel(step.type) }}
                </span>
                <span v-if="idx < m.steps.length - 1" class="text-[10px] text-[var(--tg-muted)]">→</span>
              </template>
            </div>
          </div>
        </div>
      </template>

      <!-- Save Current Steps As Macro Tab -->
      <div v-else class="space-y-4">
        <div class="p-3 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] flex items-start gap-2.5 text-xs">
          <Sparkles class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7] shrink-0 mt-0.5" />
          <div class="text-[var(--tg-muted)] leading-relaxed">
            {{
              locale === 'zh'
                ? `将把当前画布中的 ${currentSteps.length} 个步骤打包存为可复用宏。以后给新机器人编排任务时，点一次「追加到画布」即可复用整套节点。`
                : `Save the ${currentSteps.length} step(s) on your canvas as a reusable macro block for future workflows.`
            }}
          </div>
        </div>

        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '动作宏名称' : 'Macro Name' }}</label>
          <input
            v-model="newName"
            type="text"
            maxlength="60"
            :placeholder="locale === 'zh' ? '例如：我的机场签到+上报组' : 'e.g. Standard Check-in + Notify'"
            class="w-full px-3 py-2 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
          />
        </div>

        <div class="space-y-1.5">
          <label class="text-xs text-[var(--tg-muted)] block">{{ locale === 'zh' ? '说明备注（选填）' : 'Description (Optional)' }}</label>
          <input
            v-model="newDesc"
            type="text"
            maxlength="200"
            :placeholder="locale === 'zh' ? '简述这组节点的作用...' : 'What does this macro do?'"
            class="w-full px-3 py-2 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
          />
        </div>

        <div class="flex justify-end gap-2 pt-1">
          <button
            type="button"
            @click="activeTab = 'browse'"
            class="px-3.5 py-1.5 rounded-xl text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
          >
            {{ locale === 'zh' ? '返回列表' : 'Back' }}
          </button>
          <button
            type="button"
            @click="handleSaveCurrentAsMacro"
            :disabled="saving || !currentSteps.length"
            class="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-45"
          >
            <Loader2 v-if="saving" class="w-3.5 h-3.5 animate-spin" />
            <Save v-else class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '保存为动作宏' : 'Save Macro' }}</span>
          </button>
        </div>
      </div>
    </div>
  </Modal>
</template>
