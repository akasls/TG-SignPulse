<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { getAuthToken } from '../../lib/jwt'
import {
  listWorkflowTemplates,
  createWorkflowFromTemplate,
  type WorkflowItem,
  type WorkflowTemplate,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import Modal from '../Modal.vue'

const props = defineProps<{
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'created', workflow: WorkflowItem): void
}>()

const { locale } = useI18n()
const toast = useToast()

const templates = ref<WorkflowTemplate[]>([])
const loading = ref(false)
const creatingId = ref('')
const categoryFilter = ref<'all' | 'scheduled' | 'monitor' | 'workflow'>('all')
const targetInput = ref('')

const filteredTemplates = computed(() => {
  if (categoryFilter.value === 'all') return templates.value
  return templates.value.filter((tpl) => (tpl.category || 'scheduled') === categoryFilter.value)
})

const loadTemplates = async () => {
  const token = getAuthToken()
  if (!token || loading.value) return
  loading.value = true
  try {
    templates.value = (await listWorkflowTemplates(token)) || []
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '加载模板库失败' : 'Failed to load templates'))
  } finally {
    loading.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open && templates.value.length === 0) {
      loadTemplates()
    }
  },
  { immediate: true }
)

const handleUseTemplate = async (tpl: WorkflowTemplate) => {
  const token = getAuthToken()
  if (!token || creatingId.value) return
  creatingId.value = tpl.id
  try {
    const cleanTarget = targetInput.value.trim()
    const payload: Record<string, any> = {
      name:
        (locale.value === 'zh'
          ? tpl.name_zh || (tpl as any).name
          : tpl.name_en || tpl.name_zh || (tpl as any).name) || tpl.id,
      enabled: false,
    }
    if (cleanTarget) {
      if (tpl.trigger_mode === 'monitor') {
        payload.listen_chats = cleanTarget
      } else {
        payload.target_bot = cleanTarget
      }
    }
    const created = await createWorkflowFromTemplate(token, tpl.id, payload)
    toast.success(
      locale.value === 'zh'
        ? `已从模板创建「${created.name}」（默认暂停，可立即编辑目标与账号）`
        : `Created "${created.name}" from template (paused by default)`
    )
    emit('created', created)
    emit('close')
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '模板创建失败' : 'Template creation failed'))
  } finally {
    creatingId.value = ''
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '内置工作流模板库' : 'Built-in Workflow Templates'"
    maxWidthClass="max-w-3xl"
  >
    <div class="space-y-3 text-xs">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div class="flex items-center gap-1 flex-wrap">
          <button
            v-for="tab in [
              { id: 'all', zh: '全部', en: 'All' },
              { id: 'scheduled', zh: '定时签到/抢领', en: 'Scheduled' },
              { id: 'monitor', zh: '群聊监控', en: 'Monitor' },
              { id: 'workflow', zh: '工具流程', en: 'Utility' },
            ]"
            :key="tab.id"
            type="button"
            @click="categoryFilter = tab.id as any"
            class="h-7 px-2.5 rounded border text-[11px] transition-colors cursor-pointer"
            :class="
              categoryFilter === tab.id
                ? 'border-[var(--tg-accent)] bg-[var(--tg-accent)]/15 text-[var(--tg-accent)] font-medium'
                : 'border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
            "
          >
            {{ locale === 'zh' ? tab.zh : tab.en }}
          </button>
        </div>
        <input
          v-model="targetInput"
          type="text"
          :placeholder="locale === 'zh' ? '可选：预填目标 @Bot 或监控群' : 'Optional: target @Bot or chat'"
          class="tg-input h-7.5 px-2.5 rounded text-xs sm:w-56"
        />
      </div>

      <div v-if="loading" class="py-12 text-center text-[var(--tg-muted)]">
        {{ locale === 'zh' ? '正在加载模板...' : 'Loading templates...' }}
      </div>
      <div v-else class="grid grid-cols-1 sm:grid-cols-2 gap-2.5 max-h-[60vh] overflow-y-auto pr-1">
        <div
          v-for="tpl in filteredTemplates"
          :key="tpl.id"
          class="rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/50 p-3 flex flex-col gap-2 hover:border-[var(--tg-border-strong)] transition-colors"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <div class="text-[12.5px] font-medium text-[var(--tg-text)] leading-snug">
                {{ locale === 'zh' ? (tpl.name_zh || (tpl as any).name) : (tpl.name_en || tpl.name_zh || (tpl as any).name) }}
              </div>
              <p class="mt-1 text-[11px] text-[var(--tg-muted)] leading-relaxed">
                {{ locale === 'zh' ? (tpl.description_zh || (tpl as any).description) : (tpl.description_en || tpl.description_zh || (tpl as any).description) }}
              </p>
            </div>
            <span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)] shrink-0">
              {{ (tpl.steps || []).length }}{{ locale === 'zh' ? '步' : 's' }}
            </span>
          </div>

          <div class="mt-auto pt-2 border-t border-[var(--tg-border)]/60 flex items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-1 min-w-0">
              <span
                v-for="tag in (tpl.tags || []).slice(0, 3)"
                :key="tag"
                class="px-1.5 py-0.5 rounded text-[10px] bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
              >
                {{ tag }}
              </span>
            </div>
            <button
              type="button"
              :disabled="Boolean(creatingId)"
              @click="handleUseTemplate(tpl)"
              class="tg-accent-btn h-7 px-2.5 rounded text-[11px] shrink-0 disabled:opacity-50"
            >
              {{
                creatingId === tpl.id
                  ? (locale === 'zh' ? '创建中...' : 'Creating...')
                  : (locale === 'zh' ? '使用模板' : 'Use')
              }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </Modal>
</template>
