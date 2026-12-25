<script setup lang="ts">
import { ref, watch } from 'vue'
import { History, Loader2, RotateCcw } from 'lucide-vue-next'
import Modal from '../Modal.vue'
import { getAuthToken } from '../../lib/jwt'
import {
  listWorkflowVersions,
  rollbackWorkflowVersion,
  type WorkflowItem,
  type WorkflowVersionItem,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'
import { useConfirm } from '../../composables/useConfirm'

const props = defineProps<{
  isOpen: boolean
  workflowId: string
  workflowName: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'rolled-back', workflow: WorkflowItem): void
}>()

const { t, locale } = useI18n()
const toast = useToast()
const { ask } = useConfirm()

const loading = ref(false)
const rollingBackId = ref<string | null>(null)
const versions = ref<WorkflowVersionItem[]>([])

const loadVersions = async () => {
  const token = getAuthToken()
  if (!token || !props.workflowId) return
  loading.value = true
  try {
    const res = await listWorkflowVersions(token, props.workflowId)
    versions.value = Array.isArray(res.items) ? res.items : []
  } catch (e: any) {
    versions.value = []
    toast.error(e?.message || (locale.value === 'zh' ? '加载历史版本失败' : 'Failed to load versions'))
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.isOpen, props.workflowId],
  ([open]) => {
    if (open && props.workflowId) {
      loadVersions()
    }
  },
  { immediate: true }
)

const formatTime = (iso: string) => {
  if (!iso) return '-'
  try {
    const d = new Date(iso)
    const mo = String(d.getMonth() + 1).padStart(2, '0')
    const da = String(d.getDate()).padStart(2, '0')
    const ho = String(d.getHours()).padStart(2, '0')
    const mi = String(d.getMinutes()).padStart(2, '0')
    const se = String(d.getSeconds()).padStart(2, '0')
    return `${mo}/${da} ${ho}:${mi}:${se}`
  } catch {
    return iso.slice(0, 19)
  }
}

const reasonLabel = (reason: string) => {
  if (reason === 'before_rollback') {
    return locale.value === 'zh' ? '回滚前快照' : 'Before Rollback'
  }
  return locale.value === 'zh' ? '保存前快照' : 'Before Save'
}

const handleRollback = async (ver: WorkflowVersionItem) => {
  const ok = await ask({
    title: locale.value === 'zh' ? '确认回滚到此版本？' : 'Rollback to this version?',
    message:
      locale.value === 'zh'
        ? `当前配置会自动备份为「回滚前快照」，并恢复至 ${formatTime(ver.created_at)}（${ver.steps_count} 步）。`
        : `Current config will be backed up before restoring ${formatTime(ver.created_at)} (${ver.steps_count} steps).`,
    confirmText: locale.value === 'zh' ? '立即回滚' : 'Rollback',
  })
  if (!ok) return
  const token = getAuthToken()
  if (!token) return
  rollingBackId.value = ver.version_id
  try {
    const restored = await rollbackWorkflowVersion(token, props.workflowId, ver.version_id)
    toast.success(locale.value === 'zh' ? '已回滚到历史版本' : 'Rolled back successfully')
    emit('rolled-back', restored)
    emit('close')
  } catch (e: any) {
    toast.error(e?.message || (locale.value === 'zh' ? '回滚失败' : 'Rollback failed'))
  } finally {
    rollingBackId.value = null
  }
}
</script>

<template>
  <Modal
    :isOpen="isOpen"
    @close="emit('close')"
    :title="locale === 'zh' ? `历史版本 · ${workflowName}` : `Versions · ${workflowName}`"
    maxWidthClass="max-w-2xl"
  >
    <div class="space-y-3 min-h-[240px]">
      <p class="text-[11px] text-[var(--tg-muted)]">
        {{
          locale === 'zh'
            ? '每次修改保存时自动留存最近 10 份配置快照；回滚前也会自动备份当前状态，随时可恢复。'
            : 'Up to 10 snapshots are automatically saved on edit. Rolling back also backs up the current config.'
        }}
      </p>

      <div v-if="loading" class="flex items-center justify-center py-12">
        <Loader2 class="w-5 h-5 animate-spin text-emerald-400" />
      </div>

      <div v-else-if="versions.length === 0" class="py-12 text-center text-xs text-[var(--tg-muted)] space-y-2">
        <History class="w-6 h-6 mx-auto opacity-40" />
        <p>{{ locale === 'zh' ? '暂无历史快照，修改并保存后将自动生成。' : 'No snapshots yet. Edit and save to create one.' }}</p>
      </div>

      <div v-else class="divide-y divide-[var(--tg-divider)] rounded border border-[var(--tg-border)] bg-[var(--tg-subtle)]/40">
        <div
          v-for="ver in versions"
          :key="ver.version_id"
          class="p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 text-xs"
        >
          <div class="min-w-0 space-y-1">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="font-mono text-[11px] text-[var(--tg-text)]">{{ formatTime(ver.created_at) }}</span>
              <span
                class="px-1.5 py-0.5 rounded text-[10px] border"
                :class="
                  ver.reason === 'before_rollback'
                    ? 'bg-amber-500/12 text-amber-300 border-amber-500/25'
                    : 'bg-[var(--tg-surface)] text-[var(--tg-muted)] border-[var(--tg-border)]'
                "
              >
                {{ reasonLabel(ver.reason) }}
              </span>
              <span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
                {{ ver.steps_count }}{{ locale === 'zh' ? '步' : ' steps' }}
              </span>
              <span class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-surface)] border border-[var(--tg-border)] text-[var(--tg-muted)]">
                {{ ver.trigger_mode }}
              </span>
            </div>
            <div v-if="ver.summary" class="text-[11px] text-[var(--tg-text)]/85 truncate">{{ ver.summary }}</div>
            <div v-if="ver.step_types?.length" class="flex flex-wrap gap-1">
              <span
                v-for="(stp, sIdx) in ver.step_types.slice(0, 6)"
                :key="`${ver.version_id}_${sIdx}`"
                class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-surface)] text-[var(--tg-muted)]"
              >
                {{ t(`workflows.step.${stp}`) }}
              </span>
              <span v-if="ver.step_types.length > 6" class="text-[10px] text-[var(--tg-muted)] self-center">
                +{{ ver.step_types.length - 6 }}
              </span>
            </div>
          </div>

          <button
            type="button"
            :disabled="rollingBackId !== null"
            @click="handleRollback(ver)"
            class="tg-btn-secondary h-7.5 px-3 rounded text-[11px] inline-flex items-center justify-center gap-1 shrink-0 disabled:opacity-50"
          >
            <Loader2 v-if="rollingBackId === ver.version_id" class="w-3 h-3 animate-spin" />
            <RotateCcw v-else class="w-3 h-3 text-emerald-400" />
            <span>{{ locale === 'zh' ? '回滚' : 'Rollback' }}</span>
          </button>
        </div>
      </div>
    </div>
  </Modal>
</template>
