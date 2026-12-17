<script setup lang="ts">
import { ref, type Component } from 'vue'
import { ArrowDown, ArrowUp, Plus, Trash2, Zap, ZoomIn, ZoomOut } from 'lucide-vue-next'
import type { WorkflowStep, WorkflowStepType } from '../../lib/api'
import type { NodeMeta, StarterScenario } from './workflowNodeCatalog'
import { useI18n } from '../../composables/useI18n'

const { t, locale } = useI18n()

defineProps<{
  orderedNodes: WorkflowStep[]
  nodePalette: NodeMeta[]
  selectedNodeId: string | null
  isRunning?: boolean
  activeStepId?: string | null
  failedStepId?: string | null
  completedStepIds?: string[]
  workflowName?: string
  triggerIcon: Component
  triggerTargetDisplay: string
  triggerScheduleLabel: string
  triggerAccountSummary: string
  autoStartTarget: boolean
  starterScenarios?: StarterScenario[]
  getMeta: (type: WorkflowStepType) => NodeMeta
  getNodeSummary: (node: WorkflowStep) => { text: string; needsConfig: boolean }
}>()

const emit = defineEmits<{
  (e: 'select-node', id: string): void
  (e: 'insert-at', index: number, type: WorkflowStepType): void
  (e: 'move-order', index: number, delta: -1 | 1): void
  (e: 'delete-node', id: string): void
  (e: 'append-step', type: WorkflowStepType): void
  (e: 'append-branch', sourceId: string, branch: 'true' | 'false', type: WorkflowStepType): void
  (e: 'apply-starter', scenario: StarterScenario): void
}>()

const mobileInsertIndex = ref<number | null>(null)
const mobileBranchPicker = ref<{ nodeId: string; branch: 'true' | 'false' } | null>(null)
const mobileZoom = ref(1)

const zoomOutMobile = () => {
  mobileZoom.value = Math.max(0.7, Number((mobileZoom.value - 0.1).toFixed(2)))
}
const zoomInMobile = () => {
  mobileZoom.value = Math.min(1.2, Number((mobileZoom.value + 0.1).toFixed(2)))
}
const resetMobileZoom = () => {
  mobileZoom.value = 1
}

const handleInsertAt = (idx: number, type: WorkflowStepType) => {
  mobileInsertIndex.value = null
  emit('insert-at', idx, type)
}

const toggleBranchPicker = (nodeId: string, branch: 'true' | 'false') => {
  if (mobileBranchPicker.value?.nodeId === nodeId && mobileBranchPicker.value.branch === branch) {
    mobileBranchPicker.value = null
  } else {
    mobileBranchPicker.value = { nodeId, branch }
  }
}

const handlePickBranchNode = (type: WorkflowStepType) => {
  if (!mobileBranchPicker.value) return
  const { nodeId, branch } = mobileBranchPicker.value
  mobileBranchPicker.value = null
  emit('append-branch', nodeId, branch, type)
}
</script>

<template>
  <div class="md:hidden relative flex-1 min-h-0 flex flex-col overflow-hidden">
    <div class="flex-1 overflow-y-auto overflow-x-auto canvas-grid px-3 py-4 pb-20">
      <div
        class="mx-auto w-full max-w-md flex flex-col items-center transition-[zoom] duration-120"
        :style="{ zoom: mobileZoom }"
      >
        <!-- Mobile Trigger Card (Scheme A Dark Glow) -->
        <button
          type="button"
          @click="emit('select-node', 'trigger')"
          class="w-full text-left rounded-lg bg-[#141722]/95 backdrop-blur-md border p-3.5 shadow-lg transition-all space-y-2"
          :class="[
            isRunning ? 'node-running-glow' : '',
            selectedNodeId === 'trigger'
              ? 'border-blue-500 shadow-[0_0_0_1px_rgba(59,130,246,0.5)]'
              : 'border-white/10',
          ]"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-8 h-8 rounded-md bg-amber-500/15 text-amber-400 border border-amber-500/35 flex items-center justify-center shrink-0">
                <component :is="triggerIcon" class="w-4 h-4" />
              </div>
              <div class="min-w-0">
                <div class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ (workflowName || '').trim() || triggerTargetDisplay }}</div>
                <div class="text-[10px] font-mono text-[var(--tg-muted)] truncate">{{ (workflowName || '').trim() ? triggerTargetDisplay : (locale === 'zh' ? '触发起点' : 'Start') }}</div>
              </div>
            </div>
            <span class="px-2 py-0.5 rounded text-[10px] font-mono bg-blue-500/12 text-blue-300 border border-blue-500/25 shrink-0">
              {{ triggerScheduleLabel }}
            </span>
          </div>
          <div class="pt-2 border-t border-white/[0.06] flex items-center justify-between gap-2 text-[11px] font-mono text-[var(--tg-muted)]">
            <span class="truncate">{{ triggerAccountSummary }}{{ autoStartTarget ? ' · /start' : '' }}</span>
            <span class="text-emerald-400 shrink-0">{{ locale === 'zh' ? '点此配置' : 'Configure' }}</span>
          </div>
        </button>

    <!-- Mobile Connected Steps -->
    <template v-for="(node, idx) in orderedNodes" :key="`m_${node.id}`">
      <!-- Vertical Wire + Insert (+) -->
      <div class="flex flex-col items-center my-0.5">
        <div class="w-px h-3.5 bg-white/15"></div>
        <button
          type="button"
          @click="mobileInsertIndex = mobileInsertIndex === idx ? null : idx"
          class="w-6 h-6 rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-blue-400 hover:border-blue-500 flex items-center justify-center shadow-xs"
          :title="t('workflows.canvas.insertNode')"
        >
          <Plus class="w-3 h-3" />
        </button>
        <div class="w-px h-3.5 bg-white/15"></div>
      </div>

      <!-- Inline Insert Picker for Mobile -->
      <div
        v-if="mobileInsertIndex === idx"
        class="w-full max-w-md mb-2 p-2.5 rounded-lg tg-glass grid grid-cols-2 gap-1.5"
      >
        <button
          v-for="item in nodePalette"
          :key="`mins_${idx}_${item.type}`"
          type="button"
          @click="handleInsertAt(idx, item.type)"
          class="flex items-center gap-2 px-2.5 py-2 rounded-md text-xs text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-blue-500/50"
        >
          <span class="w-2 h-2 rounded-full shrink-0" :style="{ background: item.hex }"></span>
          <span class="truncate">{{ t(`workflows.step.${item.type}`) }}</span>
        </button>
      </div>

      <!-- Mobile Step Card (Scheme A Dark Glow) -->
      <div class="w-full max-w-md">
        <div
          @click="emit('select-node', node.id)"
          class="relative rounded-lg bg-[#141722]/95 backdrop-blur-md border p-3.5 shadow-md active:scale-[0.99] transition-all cursor-pointer space-y-2"
          :class="[
            activeStepId === node.id
              ? 'node-running-glow border-blue-400 ring-1 ring-blue-400/60'
              : failedStepId === node.id
                ? 'border-rose-500 ring-1 ring-rose-500/50'
                : isRunning && !activeStepId && node.enabled !== false
                  ? 'node-running-glow'
                  : '',
            selectedNodeId === node.id
              ? 'border-blue-500 shadow-[0_0_0_1px_rgba(59,130,246,0.5)]'
              : completedStepIds?.includes(node.id) && failedStepId !== node.id
                ? 'border-emerald-500/50'
                : 'border-white/10',
            !node.enabled ? 'opacity-45' : '',
          ]"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2.5 min-w-0">
              <div
                class="w-8 h-8 rounded-md flex items-center justify-center shrink-0"
                :style="{
                  background: `${getMeta(node.type).hex}20`,
                  color: getMeta(node.type).hex,
                  border: `1px solid ${getMeta(node.type).hex}45`,
                }"
              >
                <component :is="getMeta(node.type).icon" class="w-4 h-4" />
              </div>
              <div class="min-w-0">
                <div class="flex items-center gap-1.5">
                  <span class="text-xs font-semibold text-[var(--tg-text)] truncate">
                    {{ t(`workflows.step.${node.type}`) }}
                  </span>
                  <span
                    class="w-1.5 h-1.5 rounded-full shrink-0"
                    :class="getNodeSummary(node).needsConfig ? 'bg-amber-400' : 'bg-emerald-400'"
                  ></span>
                </div>
                <div class="text-[10px] font-mono text-[var(--tg-muted)]">
                  {{ getMeta(node.type).badge }} · #{{ String(idx + 1).padStart(2, '0') }}
                </div>
              </div>
            </div>

            <!-- Quick Mobile Reorder & Delete -->
            <div @click.stop class="flex items-center gap-0.5 shrink-0">
              <button
                type="button"
                :disabled="idx === 0"
                @click="emit('move-order', idx, -1)"
                :aria-label="locale === 'zh' ? '上移步骤' : 'Move step up'"
                class="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-25"
              >
                <ArrowUp class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                :disabled="idx === orderedNodes.length - 1"
                @click="emit('move-order', idx, 1)"
                :aria-label="locale === 'zh' ? '下移步骤' : 'Move step down'"
                class="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-25"
              >
                <ArrowDown class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                @click="emit('delete-node', node.id)"
                :aria-label="locale === 'zh' ? '删除步骤' : 'Delete step'"
                class="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--tg-muted)] hover:text-rose-400"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <div class="pt-2 border-t border-white/[0.06] flex items-center justify-between gap-2">
            <span
              class="text-[11px] truncate font-mono"
              :class="getNodeSummary(node).needsConfig ? 'text-amber-400' : 'text-[var(--tg-muted)]'"
            >
              {{ getNodeSummary(node).text }}
            </span>
            <span
              v-if="node.delay_after"
              class="px-2 py-0.5 rounded-full text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30 shrink-0"
            >
              {{ node.delay_after }}s
            </span>
          </div>
          <div
            v-if="node.type === 'condition'"
            @click.stop
            class="flex flex-wrap items-center gap-1.5 pt-1 text-[10px] font-mono"
          >
            <span
              v-if="node.true_step_id"
              class="px-1.5 py-0.5 rounded bg-emerald-500/12 text-emerald-400 border border-emerald-500/30"
            >
              {{ locale === 'zh' ? '是 →' : 'True →' }} #{{ String(orderedNodes.findIndex((x) => x.id === node.true_step_id) + 1).padStart(2, '0') }}
            </span>
            <button
              v-else
              type="button"
              @click="toggleBranchPicker(node.id, 'true')"
              class="px-1.5 py-0.5 rounded border border-dashed border-emerald-500/50 text-emerald-400 hover:bg-emerald-500/15 inline-flex items-center gap-0.5 transition-colors"
            >
              <Plus class="w-2.5 h-2.5" />
              <span>{{ locale === 'zh' ? '是分支' : 'True' }}</span>
            </button>

            <span
              v-if="node.false_step_id"
              class="px-1.5 py-0.5 rounded bg-rose-500/12 text-rose-400 border border-rose-500/30"
            >
              {{ locale === 'zh' ? '否 →' : 'False →' }} #{{ String(orderedNodes.findIndex((x) => x.id === node.false_step_id) + 1).padStart(2, '0') }}
            </span>
            <button
              v-else
              type="button"
              @click="toggleBranchPicker(node.id, 'false')"
              class="px-1.5 py-0.5 rounded border border-dashed border-rose-500/50 text-rose-400 hover:bg-rose-500/15 inline-flex items-center gap-0.5 transition-colors"
            >
              <Plus class="w-2.5 h-2.5" />
              <span>{{ locale === 'zh' ? '否分支' : 'False' }}</span>
            </button>
          </div>
        </div>

        <!-- Inline Mobile Branch Picker for Condition True / False -->
        <div
          v-if="mobileBranchPicker && mobileBranchPicker.nodeId === node.id"
          class="mt-2 p-2.5 rounded-lg tg-glass space-y-2"
        >
          <div
            class="text-[11px] font-medium"
            :class="mobileBranchPicker.branch === 'true' ? 'text-emerald-400' : 'text-rose-400'"
          >
            {{
              mobileBranchPicker.branch === 'true'
                ? (locale === 'zh' ? '选择「条件满足 (是)」后执行的节点' : 'Pick True branch step')
                : (locale === 'zh' ? '选择「条件不满足 (否)」后执行的节点' : 'Pick False branch step')
            }}
          </div>
          <div class="grid grid-cols-2 gap-1.5">
            <button
              v-for="item in nodePalette"
              :key="`mbr_${node.id}_${item.type}`"
              type="button"
              @click="handlePickBranchNode(item.type)"
              class="flex items-center gap-2 px-2.5 py-2 rounded-md text-xs text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-blue-500/50"
            >
              <span class="w-2 h-2 rounded-full shrink-0" :style="{ background: item.hex }"></span>
              <span class="truncate">{{ t(`workflows.step.${item.type}`) }}</span>
            </button>
          </div>
        </div>
      </div>
    </template>

    <!-- Bottom Connector into Mobile Add Grid -->
    <div class="w-px h-5 bg-white/15 my-1"></div>

    <!-- Mobile Quick-Start Templates when 0 steps exist -->
    <div
      v-if="orderedNodes.length === 0 && starterScenarios?.length"
      class="w-full max-w-md rounded-lg tg-glass p-3 mb-2.5 space-y-2"
    >
      <div class="text-[11px] font-medium text-[var(--tg-text)] flex items-center gap-1.5">
        <Zap class="w-3.5 h-3.5 text-amber-400" />
        <span>{{ locale === 'zh' ? '3 秒套用常用模板' : 'Quick-Start Templates' }}</span>
      </div>
      <div class="grid grid-cols-2 gap-1.5">
        <button
          v-for="sc in starterScenarios"
          :key="`msc_${sc.id}`"
          type="button"
          @click="emit('apply-starter', sc)"
          class="text-left p-2 rounded-md border border-[var(--tg-border)] bg-white/[0.03] hover:border-blue-500/45 transition-colors space-y-0.5"
        >
          <div class="text-[11px] font-medium text-[var(--tg-text)] truncate">{{ locale === 'zh' ? sc.titleZh : sc.titleEn }}</div>
          <div class="text-[10px] text-[var(--tg-muted)] line-clamp-2 leading-snug">{{ locale === 'zh' ? sc.descZh : sc.descEn }}</div>
        </button>
      </div>
    </div>

    <div class="w-full max-w-md rounded-lg tg-glass p-3 space-y-2.5">
      <div class="text-[11px] font-medium text-[var(--tg-muted)] flex items-center gap-1.5">
        <Plus class="w-3.5 h-3.5 text-blue-400" />
        <span>{{ locale === 'zh' ? '添加动作节点' : t('workflows.addStep') }}</span>
      </div>
        <div class="grid grid-cols-2 gap-1.5">
          <button
            v-for="item in nodePalette"
            :key="`m_add_${item.type}`"
            type="button"
            @click="emit('append-step', item.type)"
            class="flex items-center gap-2 px-2.5 py-2 rounded-md text-left bg-white/[0.04] border border-[var(--tg-border)] hover:border-blue-500/50 transition-colors"
          >
            <span class="w-2 h-2 rounded-full shrink-0" :style="{ background: item.hex }"></span>
            <span class="text-xs font-medium text-[var(--tg-text)] truncate">
              + {{ t(`workflows.step.${item.type}`) }}
            </span>
          </button>
        </div>
      </div>
      </div>
    </div>

    <!-- Mobile Bottom-Left Zoom Controls (h-9 = 36px, mirrors desktop zoom & mobile bottom-right dock) -->
    <div class="fixed bottom-3 left-2 sm:left-3 z-30 h-9 p-1 rounded-md tg-glass flex items-center text-[11px] text-[var(--tg-text)] shadow-xl">
      <button
        type="button"
        @click="zoomOutMobile"
        :disabled="mobileZoom <= 0.7"
        class="w-6 h-7 sm:w-7 rounded hover:bg-[var(--tg-subtle)] flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-30 transition-colors"
        :aria-label="locale === 'zh' ? '缩小视图' : 'Zoom out'"
        :title="locale === 'zh' ? '缩小视图' : 'Zoom out'"
      >
        <ZoomOut class="w-3.5 h-3.5" />
      </button>
      <button
        type="button"
        @click="resetMobileZoom"
        class="h-7 px-1 rounded hover:bg-[var(--tg-subtle)] font-mono text-[10px] sm:text-[11px] text-[var(--tg-muted)] hover:text-[var(--tg-text)] min-w-[34px] sm:min-w-[38px] inline-flex items-center justify-center transition-colors"
        :title="locale === 'zh' ? '点击重置缩放为 100%' : 'Reset zoom to 100%'"
      >
        {{ Math.round(mobileZoom * 100) }}%
      </button>
      <button
        type="button"
        @click="zoomInMobile"
        :disabled="mobileZoom >= 1.2"
        class="w-6 h-7 sm:w-7 rounded hover:bg-[var(--tg-subtle)] flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-30 transition-colors"
        :aria-label="locale === 'zh' ? '放大视图' : 'Zoom in'"
        :title="locale === 'zh' ? '放大视图' : 'Zoom in'"
      >
        <ZoomIn class="w-3.5 h-3.5" />
      </button>
    </div>
  </div>
</template>
