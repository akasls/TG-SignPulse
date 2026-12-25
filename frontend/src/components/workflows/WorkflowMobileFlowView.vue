<script setup lang="ts">
import { computed, ref, type Component } from 'vue'
import { ArrowDown, ArrowUp, Plus, Trash2, Zap, ZoomIn, ZoomOut } from 'lucide-vue-next'
import type { WorkflowStep, WorkflowStepType } from '../../lib/api'
import type { NodeMeta, StarterScenario } from './workflowNodeCatalog'
import { useI18n } from '../../composables/useI18n'

const { t, locale } = useI18n()

const props = defineProps<{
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

const TELEGRAM_ORDER: WorkflowStepType[] = [
  'smart_checkin',
  'send_message',
  'click_button',
  'check_result',
  'join_chat',
  'verify_group',
  'open_webapp',
  'switch_target',
  'forward_message',
  'reply_message',
  'react_message',
  'vote_poll',
  'comment_post',
]
const FLOW_ORDER: WorkflowStepType[] = [
  'condition',
  'loop',
  'set_var',
  'run_workflow',
  'http_request',
  'ai_reply',
  'push_notify',
]

const findPaletteNode = (type: WorkflowStepType): NodeMeta | undefined =>
  props.nodePalette.find((n) => n.type === type)

const paletteGroups = computed(() =>
  [
    {
      id: 'telegram',
      label: 'Telegram',
      items: TELEGRAM_ORDER.map(findPaletteNode).filter((n): n is NodeMeta => Boolean(n)),
    },
    {
      id: 'flow',
      label: locale.value === 'zh' ? '流程与集成' : 'Flow & Integration',
      items: FLOW_ORDER.map(findPaletteNode).filter((n): n is NodeMeta => Boolean(n)),
    },
  ].filter((g) => g.items.length > 0)
)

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
    <div class="flex-1 overflow-y-auto overflow-x-auto canvas-grid px-2.5 py-3 pb-32">
      <div
        class="mx-auto w-full max-w-md flex flex-col items-center transition-[zoom] duration-120"
        :style="{ zoom: mobileZoom }"
      >
        <!-- Mobile Trigger Card -->
        <button
          type="button"
          @click="emit('select-node', 'trigger')"
          class="relative overflow-hidden w-full text-left rounded tg-node border p-2.5 pt-3 transition-colors space-y-1.5"
          :class="[
            isRunning ? 'node-running-glow' : '',
            selectedNodeId === 'trigger'
              ? 'border-emerald-500 ring-1 ring-emerald-500/25'
              : 'border-[var(--tg-border)]',
          ]"
        >
          <div class="absolute inset-x-0 top-0 h-[2px] bg-amber-500 pointer-events-none"></div>
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-8 h-8 rounded bg-amber-500/15 text-amber-400 border border-amber-500/35 flex items-center justify-center shrink-0">
                <component :is="triggerIcon" class="w-4 h-4" />
              </div>
              <div class="min-w-0">
                <div class="text-xs font-semibold text-[var(--tg-text)] truncate">{{ (workflowName || '').trim() || triggerTargetDisplay }}</div>
                <div class="text-[10px] font-mono text-[var(--tg-muted)] truncate">{{ (workflowName || '').trim() ? triggerTargetDisplay : (locale === 'zh' ? '触发起点' : 'Start') }}</div>
              </div>
            </div>
            <span class="px-2 py-0.5 rounded text-[10px] font-mono bg-emerald-500/10 text-emerald-300 border border-emerald-500/20 shrink-0">
              {{ triggerScheduleLabel }}
            </span>
          </div>
          <div class="pt-2 border-t border-[var(--tg-divider)] flex items-center text-[11px] font-mono text-[var(--tg-muted)]">
            <span class="truncate">{{ triggerAccountSummary }}{{ autoStartTarget ? ' · /start' : '' }}</span>
          </div>
        </button>

    <!-- Mobile Connected Steps -->
    <template v-for="(node, idx) in orderedNodes" :key="`m_${node.id}`">
      <!-- Vertical Wire + Insert (+) -->
      <div class="flex flex-col items-center my-0.5">
        <div class="w-px h-2.5 bg-[var(--tg-border-strong)]"></div>
        <button
          type="button"
          @click="mobileInsertIndex = mobileInsertIndex === idx ? null : idx"
          class="w-6 h-6 rounded-full bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-emerald-400 hover:border-emerald-500 flex items-center justify-center shadow-xs"
          :title="t('workflows.canvas.insertNode')"
        >
          <Plus class="w-3 h-3" />
        </button>
        <div class="w-px h-2.5 bg-[var(--tg-border-strong)]"></div>
      </div>

      <!-- Inline Insert Picker for Mobile (mirrors PC 2-group palette) -->
      <div
        v-if="mobileInsertIndex === idx"
        class="w-full max-w-md mb-2 p-2.5 rounded tg-glass space-y-2.5"
      >
        <section
          v-for="(grp, gIdx) in paletteGroups"
          :key="`mins_grp_${idx}_${grp.id}`"
          :class="gIdx > 0 ? 'pt-2 border-t border-[var(--tg-divider)] space-y-1.5' : 'space-y-1.5'"
        >
          <div class="px-1 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-[var(--tg-muted)]">
            <span>{{ grp.label }}</span>
            <span class="font-mono font-normal opacity-65">{{ grp.items.length }}</span>
          </div>
          <div class="grid grid-cols-2 gap-1.5">
            <button
              v-for="item in grp.items"
              :key="`mins_${idx}_${item.type}`"
              type="button"
              @click="handleInsertAt(idx, item.type)"
              class="flex items-center gap-2 px-2 py-1.5 rounded text-xs text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-emerald-500/50 text-left transition-colors"
            >
              <span
                class="w-5 h-5 rounded-sm flex items-center justify-center shrink-0"
                :style="{ background: `${item.hex}18`, color: item.hex }"
              >
                <component :is="item.icon" class="w-3 h-3 shrink-0" />
              </span>
              <span class="truncate">{{ t(`workflows.step.${item.type}`) }}</span>
            </button>
          </div>
        </section>
      </div>

      <!-- Mobile Step Card (matches PC top accent bar) -->
      <div class="w-full max-w-md">
        <div
          @click="emit('select-node', node.id)"
          class="relative overflow-hidden rounded tg-node border p-2.5 pt-3 transition-colors cursor-pointer space-y-1.5"
          :class="[
            activeStepId === node.id
              ? 'node-running-glow border-emerald-500 ring-1 ring-emerald-500/35'
              : failedStepId === node.id
                ? 'border-rose-500 ring-1 ring-rose-500/35'
                : isRunning && !activeStepId && node.enabled !== false
                  ? 'node-running-glow'
                  : '',
            selectedNodeId === node.id
              ? 'border-emerald-500 ring-1 ring-emerald-500/25'
              : completedStepIds?.includes(node.id) && failedStepId !== node.id
                ? 'border-emerald-500/45'
                : 'border-[var(--tg-border)]',
            !node.enabled ? 'opacity-45' : '',
          ]"
        >
          <div
            class="absolute inset-x-0 top-0 h-[2px] pointer-events-none"
            :style="{ backgroundColor: getMeta(node.type).hex }"
          ></div>
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2.5 min-w-0">
              <div
                class="w-8 h-8 rounded flex items-center justify-center shrink-0"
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
                  {{ locale === 'zh' ? getMeta(node.type).badge : getMeta(node.type).badgeEn }} · #{{ String(idx + 1).padStart(2, '0') }}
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
                class="w-7 h-7 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-25"
              >
                <ArrowUp class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                :disabled="idx === orderedNodes.length - 1"
                @click="emit('move-order', idx, 1)"
                :aria-label="locale === 'zh' ? '下移步骤' : 'Move step down'"
                class="w-7 h-7 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-[var(--tg-text)] disabled:opacity-25"
              >
                <ArrowDown class="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                @click="emit('delete-node', node.id)"
                :aria-label="locale === 'zh' ? '删除步骤' : 'Delete step'"
                class="w-7 h-7 rounded flex items-center justify-center text-[var(--tg-muted)] hover:text-rose-400"
              >
                <Trash2 class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <div class="pt-2 border-t border-[var(--tg-divider)] flex items-center justify-between gap-2">
            <span
              class="text-[11px] truncate font-mono"
              :class="getNodeSummary(node).needsConfig ? 'text-amber-400' : 'text-[var(--tg-muted)]'"
            >
              {{ getNodeSummary(node).text }}
            </span>
            <span
              v-if="node.delay_after"
              class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/15 text-amber-300 border border-amber-500/30 shrink-0"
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
          class="mt-2 p-2.5 rounded tg-glass space-y-2"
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
          <section
            v-for="(grp, gIdx) in paletteGroups"
            :key="`mbr_grp_${node.id}_${grp.id}`"
            :class="gIdx > 0 ? 'pt-2 border-t border-[var(--tg-divider)] space-y-1.5' : 'space-y-1.5'"
          >
            <div class="px-1 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-[var(--tg-muted)]">
              <span>{{ grp.label }}</span>
              <span class="font-mono font-normal opacity-65">{{ grp.items.length }}</span>
            </div>
            <div class="grid grid-cols-2 gap-1.5">
              <button
                v-for="item in grp.items"
                :key="`mbr_${node.id}_${item.type}`"
                type="button"
                @click="handlePickBranchNode(item.type)"
                class="flex items-center gap-2 px-2 py-1.5 rounded text-xs text-[var(--tg-text)] bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-emerald-500/50 text-left transition-colors"
              >
                <span
                  class="w-5 h-5 rounded-sm flex items-center justify-center shrink-0"
                  :style="{ background: `${item.hex}18`, color: item.hex }"
                >
                  <component :is="item.icon" class="w-3 h-3 shrink-0" />
                </span>
                <span class="truncate">{{ t(`workflows.step.${item.type}`) }}</span>
              </button>
            </div>
          </section>
        </div>
      </div>
    </template>

    <!-- Bottom Connector into Mobile Add Grid -->
    <div class="w-px h-5 bg-[var(--tg-border-strong)] my-1"></div>

    <!-- Mobile Quick-Start Templates when 0 steps exist -->
    <div
      v-if="orderedNodes.length === 0 && starterScenarios?.length"
      class="w-full max-w-md rounded tg-glass p-3 mb-2.5 space-y-2"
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
          class="text-left p-2 rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)] hover:border-emerald-500/45 transition-colors space-y-0.5"
        >
          <div class="text-[11px] font-medium text-[var(--tg-text)] truncate">{{ locale === 'zh' ? sc.titleZh : sc.titleEn }}</div>
          <div class="text-[10px] text-[var(--tg-muted)] line-clamp-2 leading-snug">{{ locale === 'zh' ? sc.descZh : sc.descEn }}</div>
        </button>
      </div>
    </div>

    <div class="w-full max-w-md rounded tg-glass p-3 space-y-2.5">
      <div class="text-[11px] font-medium text-[var(--tg-muted)] flex items-center gap-1.5">
        <Plus class="w-3.5 h-3.5 text-emerald-400" />
        <span>{{ locale === 'zh' ? '添加动作节点' : t('workflows.addStep') }}</span>
      </div>
      <section
        v-for="(grp, gIdx) in paletteGroups"
        :key="`m_add_grp_${grp.id}`"
        :class="gIdx > 0 ? 'pt-2.5 border-t border-[var(--tg-divider)] space-y-1.5' : 'space-y-1.5'"
      >
        <div class="px-1 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-[var(--tg-muted)]">
          <span>{{ grp.label }}</span>
          <span class="font-mono font-normal opacity-65">{{ grp.items.length }}</span>
        </div>
        <div class="grid grid-cols-2 gap-1.5">
          <button
            v-for="item in grp.items"
            :key="`m_add_${item.type}`"
            type="button"
            @click="emit('append-step', item.type)"
            class="flex items-center gap-2 px-2 py-1.5 rounded text-left bg-[var(--tg-subtle)] border border-[var(--tg-border)] hover:border-emerald-500/50 transition-colors"
          >
            <span
              class="w-5 h-5 rounded-sm flex items-center justify-center shrink-0"
              :style="{ background: `${item.hex}18`, color: item.hex }"
            >
              <component :is="item.icon" class="w-3 h-3 shrink-0" />
            </span>
            <span class="text-xs font-medium text-[var(--tg-text)] truncate">
              {{ t(`workflows.step.${item.type}`) }}
            </span>
          </button>
        </div>
      </section>
    </div>
      </div>
    </div>

    <!-- Mobile Bottom-Left Zoom Controls (sits cleanly above mobile h-14 bottom bar, matches h-8 Logs button) -->
    <div class="fixed bottom-16 left-3 z-30 h-8 p-1 rounded tg-glass flex items-center text-[11px] text-[var(--tg-text)]">
      <button
        type="button"
        @click="zoomOutMobile"
        :disabled="mobileZoom <= 0.7"
        class="tg-dock-btn w-6 h-6 rounded flex items-center justify-center disabled:opacity-30"
        :aria-label="locale === 'zh' ? '缩小视图' : 'Zoom out'"
        :title="locale === 'zh' ? '缩小视图' : 'Zoom out'"
      >
        <ZoomOut class="w-3.5 h-3.5" />
      </button>
      <button
        type="button"
        @click="resetMobileZoom"
        class="tg-dock-btn h-6 px-1.5 rounded font-mono text-[10px] min-w-[36px] inline-flex items-center justify-center"
        :title="locale === 'zh' ? '点击重置缩放为 100%' : 'Reset zoom to 100%'"
      >
        {{ Math.round(mobileZoom * 100) }}%
      </button>
      <button
        type="button"
        @click="zoomInMobile"
        :disabled="mobileZoom >= 1.2"
        class="tg-dock-btn w-6 h-6 rounded flex items-center justify-center disabled:opacity-30"
        :aria-label="locale === 'zh' ? '放大视图' : 'Zoom in'"
        :title="locale === 'zh' ? '放大视图' : 'Zoom in'"
      >
        <ZoomIn class="w-3.5 h-3.5" />
      </button>
    </div>
  </div>
</template>
