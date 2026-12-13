<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import {
  Clock,
  Radio,
  Workflow,
  Search,
  Loader2,
  ChevronRight,
  Edit2,
  Plus,
  Layers,
} from 'lucide-vue-next'
import Modal from '../Modal.vue'
import {
  listWorkflowTemplates,
  createWorkflowFromTemplate,
  type WorkflowCategory,
  type WorkflowItem,
  type WorkflowTemplate,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const props = defineProps<{
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'created', wf: WorkflowItem): void
  (e: 'open-draft', draft: WorkflowItem): void
}>()

const { t, locale } = useI18n()
const toast = useToast()

const templates = ref<WorkflowTemplate[]>([])
const loading = ref(false)
const categoryFilter = ref<'all' | WorkflowCategory>('all')
const query = ref('')
const selectedTemplate = ref<WorkflowTemplate | null>(null)
const quickName = ref('')
const quickTarget = ref('')
const quickKeywords = ref('')
const quickTime = ref('08:30')
const creating = ref(false)

const filteredTemplates = computed(() => {
  const q = query.value.trim().toLowerCase()
  return templates.value.filter((tpl) => {
    const cat = tpl.category || (tpl.trigger_mode === 'monitor' ? 'monitor' : tpl.trigger_mode === 'manual' ? 'workflow' : 'scheduled')
    if (categoryFilter.value !== 'all' && cat !== categoryFilter.value) return false
    if (!q) return true
    const hay = `${tpl.name_zh} ${tpl.name_en} ${tpl.description_zh} ${tpl.description_en} ${(tpl.tags || []).join(' ')}`.toLowerCase()
    return hay.includes(q)
  })
})

const loadTemplates = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  loading.value = true
  try {
    const res = await listWorkflowTemplates(token)
    templates.value = Array.isArray(res) ? res : []
  } catch (e: any) {
    toast.error(e?.message || '加载模板失败')
  } finally {
    loading.value = false
  }
}

watch(
  () => props.isOpen,
  (open) => {
    if (open) {
      selectedTemplate.value = null
      query.value = ''
      categoryFilter.value = 'all'
      if (templates.value.length === 0) {
        loadTemplates()
      }
    }
  }
)

const selectTemplate = (tpl: WorkflowTemplate) => {
  selectedTemplate.value = tpl
  quickName.value = locale.value === 'zh' ? tpl.name_zh : tpl.name_en
  quickTarget.value = (tpl.target_bots && tpl.target_bots[0]) || tpl.target_bot || ''
  quickKeywords.value = tpl.monitor_config?.keywords || ''
  quickTime.value = tpl.schedule_time || tpl.range_start || '08:30'
}

const buildDraftFromTemplate = (tpl: WorkflowTemplate): WorkflowItem => {
  const targets = quickTarget.value
    .split(/[\n,，]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  const monCfg = tpl.monitor_config
    ? {
        ...tpl.monitor_config,
        keywords: quickKeywords.value.trim() || tpl.monitor_config.keywords,
      }
    : undefined
  return {
    id: '',
    name: quickName.value.trim() || (locale.value === 'zh' ? tpl.name_zh : tpl.name_en),
    description: locale.value === 'zh' ? tpl.description_zh : tpl.description_en,
    category: tpl.category || 'scheduled',
    target_bot: targets[0] || '',
    target_bots: targets,
    target_interval: '2-5',
    continue_on_target_error: true,
    auto_start_target: Boolean(tpl.auto_start_target),
    account_names: ['*'],
    account_interval: '2-5',
    trigger_mode: tpl.trigger_mode || 'manual',
    schedule_time: quickTime.value || tpl.schedule_time || '08:00',
    range_start: tpl.range_start || '08:00',
    range_end: tpl.range_end || '09:30',
    schedule_days: [],
    monitor_config: monCfg,
    enabled: true,
    steps: (tpl.steps || []).map((s, idx) => ({ ...s, id: s.id || `tpl_${idx + 1}` })),
    edges: [],
    created_at: '',
    updated_at: '',
    is_running: false,
  }
}

const handleOpenInCanvas = (tpl: WorkflowTemplate) => {
  if (selectedTemplate.value?.id !== tpl.id) {
    selectTemplate(tpl)
  }
  const draft = buildDraftFromTemplate(tpl)
  emit('open-draft', draft)
  emit('close')
}

const handleQuickCreate = async () => {
  const tpl = selectedTemplate.value
  if (!tpl || creating.value) return
  const token = localStorage.getItem('tg-signer-token') || ''
  if (!token) return
  creating.value = true
  try {
    const targets = quickTarget.value
      .split(/[\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    const created = await createWorkflowFromTemplate(token, tpl.id, {
      name: quickName.value.trim() || undefined,
      target_bots: targets.length ? targets : undefined,
      target_bot: targets[0] || undefined,
      schedule_time: tpl.trigger_mode === 'daily' ? quickTime.value : undefined,
      keywords: tpl.trigger_mode === 'monitor' ? quickKeywords.value.trim() : undefined,
    })
    toast.success(locale.value === 'zh' ? `已从模板创建「${created.name}」` : `Created "${created.name}"`)
    emit('created', created)
    emit('close')
  } catch (e: any) {
    toast.error(e?.message || '从模板创建失败')
  } finally {
    creating.value = false
  }
}

const catBadge = (tpl: WorkflowTemplate) => {
  const c = tpl.category || (tpl.trigger_mode === 'monitor' ? 'monitor' : tpl.trigger_mode === 'manual' ? 'workflow' : 'scheduled')
  if (c === 'monitor') return { label: locale.value === 'zh' ? '监控' : 'Monitor', icon: Radio, cls: 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-300' }
  if (c === 'workflow') return { label: locale.value === 'zh' ? '工作流' : 'Flow', icon: Workflow, cls: 'bg-slate-500/12 text-slate-700 dark:text-slate-300' }
  return { label: locale.value === 'zh' ? '定时' : 'Scheduled', icon: Clock, cls: 'bg-[#e5f3fb] dark:bg-[#2b5278]/80 text-[#0077b5] dark:text-[#7dd3fc]' }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? '自动化场景模板库' : 'Automation Template Gallery'"
    maxWidthClass="max-w-3xl"
  >
    <div class="space-y-4">
      <!-- Filter & Search -->
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="inline-flex items-center p-1 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] gap-0.5">
          <button
            v-for="tab in [
              { id: 'all', zh: '全部模板', en: 'All' },
              { id: 'scheduled', zh: '定时签到', en: 'Scheduled' },
              { id: 'monitor', zh: '关键词监控', en: 'Monitor' },
              { id: 'workflow', zh: '批量流程', en: 'Workflow' },
            ]"
            :key="tab.id"
            type="button"
            @click="categoryFilter = tab.id as any"
            class="px-2.5 py-1 rounded-lg text-xs font-medium transition-colors"
            :class="
              categoryFilter === tab.id
                ? 'bg-[var(--tg-surface)] text-[#0077b5] dark:text-[#7dd3fc] shadow-2xs'
                : 'text-[var(--tg-muted)] hover:text-[var(--tg-text)]'
            "
          >
            {{ locale === 'zh' ? tab.zh : tab.en }}
          </button>
        </div>

        <div class="relative flex-1 min-w-[180px] max-w-xs">
          <Search class="w-3.5 h-3.5 text-[var(--tg-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            v-model="query"
            type="text"
            :placeholder="locale === 'zh' ? '搜索场景、标签...' : 'Search templates...'"
            class="w-full h-8 pl-8 pr-3 rounded-full text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
          />
        </div>
      </div>

      <!-- Loading -->
      <div v-if="loading" class="py-12 flex items-center justify-center">
        <Loader2 class="w-5 h-5 animate-spin text-[#0088cc]" />
      </div>

      <!-- Template Grid -->
      <div
        v-else
        class="grid grid-cols-1 md:grid-cols-2 gap-3 overflow-y-auto pr-0.5 custom-scrollbar transition-all"
        :class="selectedTemplate ? 'max-h-[30vh]' : 'max-h-[52vh]'"
      >
        <div
          v-for="tpl in filteredTemplates"
          :key="tpl.id"
          @click="selectTemplate(tpl)"
          class="p-3.5 rounded-2xl border cursor-pointer transition-all flex flex-col justify-between gap-2.5"
          :class="
            selectedTemplate?.id === tpl.id
              ? 'border-[#0088cc] bg-[#e5f3fb]/45 dark:bg-[#2b5278]/35 ring-1 ring-[#0088cc]/30'
              : 'border-[var(--tg-border)] bg-[var(--tg-subtle)]/55 hover:border-[#0088cc]/50'
          "
        >
          <div class="space-y-1.5">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 min-w-0">
                <span
                  class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-medium shrink-0"
                  :class="catBadge(tpl).cls"
                >
                  <component :is="catBadge(tpl).icon" class="w-3 h-3" />
                  {{ catBadge(tpl).label }}
                </span>
                <h4 class="text-xs font-semibold text-[var(--tg-text)] truncate">
                  {{ locale === 'zh' ? tpl.name_zh : tpl.name_en }}
                </h4>
              </div>
            </div>
            <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed line-clamp-2">
              {{ locale === 'zh' ? tpl.description_zh : tpl.description_en }}
            </p>
          </div>

          <div class="flex flex-wrap items-center gap-1 pt-1 border-t border-[var(--tg-border)]/70">
            <template v-for="(s, idx) in tpl.steps" :key="s.id || idx">
              <span class="px-1.5 py-0.5 rounded-md text-[10px] bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-text)]">
                {{ t(`workflows.step.${s.type}`) }}
              </span>
              <ChevronRight v-if="idx < tpl.steps.length - 1" class="w-3 h-3 text-[var(--tg-muted)]" />
            </template>
          </div>
        </div>

        <div v-if="filteredTemplates.length === 0" class="col-span-full py-10 text-center text-xs text-[var(--tg-muted)]">
          {{ locale === 'zh' ? '没有匹配的模板' : 'No matching templates' }}
        </div>
      </div>

      <!-- Quick Parameter Configurator for Selected Template -->
      <div
        v-if="selectedTemplate"
        class="p-3.5 rounded-2xl bg-[var(--tg-surface)] border border-[#0088cc]/35 space-y-3"
      >
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-1.5 text-xs font-semibold text-[var(--tg-text)]">
            <Layers class="w-4 h-4 text-[#0088cc] dark:text-[#5eb5f7]" />
            <span>{{ locale === 'zh' ? '快速填写参数后一键创建' : 'Quick Configure & Instantiate' }}</span>
          </div>
          <span class="text-[11px] text-[var(--tg-muted)]">
            {{ selectedTemplate.steps.length }} {{ locale === 'zh' ? '个预设步骤' : 'steps' }}
          </span>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          <div class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '任务名称' : 'Task Name' }}</label>
            <input
              v-model="quickName"
              type="text"
              class="w-full h-8 px-3 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>

          <div v-if="selectedTemplate.trigger_mode === 'monitor'" class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '监控关键词' : 'Monitor Keywords' }}</label>
            <input
              v-model="quickKeywords"
              type="text"
              placeholder="抽奖, 红包, 兑换码"
              class="w-full h-8 px-3 rounded-xl text-xs bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>

          <div v-else class="space-y-1">
            <label class="text-[11px] text-[var(--tg-muted)]">{{ locale === 'zh' ? '目标机器人 / 群组（多个逗号分隔，可先留空）' : 'Target Bot / Chat (optional)' }}</label>
            <input
              v-model="quickTarget"
              type="text"
              placeholder="@emby_bot, @cloud_bot"
              class="w-full h-8 px-3 rounded-xl text-xs font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] outline-none focus:border-[#0088cc]"
            />
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-end gap-2 pt-1">
          <button
            type="button"
            @click="handleOpenInCanvas(selectedTemplate)"
            class="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-[#0088cc] transition-colors"
          >
            <Edit2 class="w-3.5 h-3.5" />
            <span>{{ locale === 'zh' ? '载入画布微调' : 'Open in Canvas' }}</span>
          </button>
          <button
            type="button"
            :disabled="creating"
            @click="handleQuickCreate"
            class="inline-flex items-center gap-1 px-4 py-1.5 rounded-xl text-xs font-medium tg-accent-btn disabled:opacity-50"
          >
            <Loader2 v-if="creating" class="w-3.5 h-3.5 animate-spin" />
            <Plus v-else class="w-3.5 h-3.5" />
            <span>{{ creating ? (locale === 'zh' ? '创建中...' : 'Creating...') : (locale === 'zh' ? '直接创建任务' : 'Create Task') }}</span>
          </button>
        </div>
      </div>
    </div>
  </Modal>
</template>
