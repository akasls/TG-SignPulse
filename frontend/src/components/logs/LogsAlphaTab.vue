<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { Sparkles, Trash2 } from 'lucide-vue-next'
import CustomSelect from '../CustomSelect.vue'
import { getAuthToken } from '../../lib/jwt'
import {
  listAlphaDrops,
  ingestAlphaDrop,
  updateAlphaDrop,
  deleteAlphaDrop,
  draftWorkflowFromDrop,
  type AlphaDropItem,
} from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const { locale } = useI18n()
const router = useRouter()
const toast = useToast()

const loading = ref(true)
const alphaDrops = ref<AlphaDropItem[]>([])
const alphaStatusFilter = ref('')
const alphaPasteText = ref('')
const alphaIngesting = ref(false)
const draftingId = ref<number | null>(null)

let abortCtrl: AbortController | null = null
let reqSeq = 0

const loadAlpha = async (silent = false) => {
  const token = getAuthToken()
  if (!token) return
  if (abortCtrl) abortCtrl.abort()
  const ctrl = new AbortController()
  abortCtrl = ctrl
  const seq = ++reqSeq
  if (!silent) loading.value = true
  try {
    const res = await listAlphaDrops(token, {
      status: alphaStatusFilter.value || undefined,
      signal: ctrl.signal,
    })
    if (seq !== reqSeq) return
    alphaDrops.value = res.items || []
  } catch (e: any) {
    if (e?.name === 'AbortError') return
    console.error('Failed to load alpha drops', e)
  } finally {
    if (seq === reqSeq && !silent) loading.value = false
  }
}

const handleIngestAlpha = async () => {
  const token = getAuthToken()
  const txt = alphaPasteText.value.trim()
  if (!token || !txt || alphaIngesting.value) return
  alphaIngesting.value = true
  try {
    await ingestAlphaDrop(token, { text: txt, source_chat: 'manual' })
    alphaPasteText.value = ''
    toast.success(locale.value === 'zh' ? '已分析并入库' : 'Analyzed & saved')
    await loadAlpha(true)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  } finally {
    alphaIngesting.value = false
  }
}

const handleDraftFromAlpha = async (drop: AlphaDropItem) => {
  const token = getAuthToken()
  if (!token || draftingId.value !== null) return
  draftingId.value = drop.id
  try {
    const res = await draftWorkflowFromDrop(token, drop.id, true)
    const wfName = res.workflow?.name || res.draft?.name || drop.title
    if (res.workflow?.id) {
      toast.success(
        locale.value === 'zh'
          ? `已创建暂停态工作流「${wfName}」，正在前往工作流页`
          : `Created paused workflow "${wfName}", opening Workflows`
      )
      await loadAlpha(true)
      router.push('/tasks')
    } else {
      toast.success(
        locale.value === 'zh'
          ? `已生成草案「${wfName}」，前往工作流页可导入启用`
          : `Draft "${wfName}" ready`
      )
      await loadAlpha(true)
    }
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  } finally {
    draftingId.value = null
  }
}

const handleDismissAlpha = async (drop: AlphaDropItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await updateAlphaDrop(token, drop.id, 'dismissed')
    await loadAlpha(true)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  }
}

const handleDeleteAlpha = async (drop: AlphaDropItem) => {
  const token = getAuthToken()
  if (!token) return
  try {
    await deleteAlphaDrop(token, drop.id)
    await loadAlpha(true)
  } catch (e: any) {
    toast.error(e?.message || 'Failed')
  }
}

watch(alphaStatusFilter, () => {
  loadAlpha(false)
})

onMounted(() => {
  loadAlpha(false)
})

onUnmounted(() => {
  if (abortCtrl) {
    abortCtrl.abort()
    abortCtrl = null
  }
})

defineExpose({
  refresh: (silent = false) => loadAlpha(silent),
})
</script>

<template>
  <div>
    <div class="px-3.5 py-3 border-b border-[var(--tg-border)] flex flex-col sm:flex-row gap-2">
      <div class="w-full sm:w-36 shrink-0">
        <CustomSelect
          v-model="alphaStatusFilter"
          size="sm"
          :options="[
            { value: '', label: locale === 'zh' ? '全部状态' : 'All Status' },
            { value: 'new', label: locale === 'zh' ? '新发现' : 'New' },
            { value: 'drafted', label: locale === 'zh' ? '已建工作流' : 'Drafted' },
            { value: 'dismissed', label: locale === 'zh' ? '已忽略' : 'Dismissed' },
          ]"
        />
      </div>
      <input
        v-model="alphaPasteText"
        :placeholder="locale === 'zh' ? '粘贴线报文本手动分析入库（自动提炼 Bot 入口与评分）...' : 'Paste drop message to analyze & ingest...'"
        class="tg-input flex-1 h-8.5 px-3 rounded-md text-xs"
      />
      <button
        type="button"
        :disabled="alphaIngesting || !alphaPasteText.trim()"
        @click="handleIngestAlpha"
        class="tg-accent-btn h-8.5 px-3 rounded-md text-xs disabled:opacity-50 shrink-0"
      >
        {{ alphaIngesting ? (locale === 'zh' ? '分析中...' : 'Analyzing...') : (locale === 'zh' ? '分析入库' : 'Ingest') }}
      </button>
    </div>
    <div v-if="loading" class="flex items-center justify-center py-20">
      <svg class="animate-spin w-6 h-6 text-emerald-400" viewBox="0 0 24 24" fill="none"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
    </div>
    <div v-else-if="alphaDrops.length === 0" class="py-16 text-center text-sm text-[var(--tg-muted)]">
      {{ locale === 'zh' ? '暂无线报发现，可在系统设置开启「线报频道 AI 聚合雷达」或上方粘贴测试' : 'No alpha drops yet' }}
    </div>
    <div v-else class="divide-y divide-[var(--tg-divider)]">
      <div
        v-for="drop in alphaDrops"
        :key="drop.id"
        class="px-4 py-3 flex flex-col sm:flex-row sm:items-start justify-between gap-2.5 hover:bg-[var(--tg-subtle)]/40 transition-colors"
      >
        <div class="min-w-0 space-y-1">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold" :class="drop.score >= 8 ? 'bg-rose-500/15 text-rose-300' : drop.score >= 6 ? 'bg-amber-500/15 text-amber-300' : 'bg-[var(--tg-subtle)] text-[var(--tg-muted)]'">
              {{ drop.score }}/10
            </span>
            <span class="px-1.5 py-0.5 rounded text-[10px] bg-violet-500/12 text-violet-300">{{ drop.category }}</span>
            <span v-if="drop.status === 'drafted'" class="px-1.5 py-0.5 rounded text-[10px] bg-emerald-500/12 text-emerald-400">
              {{ locale === 'zh' ? '已建工作流' : 'Drafted' }}
            </span>
            <span class="text-xs font-semibold text-[var(--tg-text)]">{{ drop.title }}</span>
          </div>
          <p class="text-[11px] text-[var(--tg-muted)] leading-relaxed">{{ drop.summary }}</p>
          <div v-if="drop.bot_links?.length" class="flex flex-wrap gap-1">
            <span v-for="lnk in drop.bot_links" :key="lnk" class="px-1.5 py-0.5 rounded text-[10px] font-mono bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-emerald-400">
              {{ lnk }}
            </span>
          </div>
        </div>
        <div class="flex items-center gap-1 shrink-0">
          <button
            type="button"
            :disabled="draftingId !== null"
            @click="handleDraftFromAlpha(drop)"
            class="tg-btn-secondary h-7 px-2 rounded text-[11px] inline-flex items-center gap-1 disabled:opacity-50"
          >
            <Sparkles class="w-3 h-3 text-violet-400" />
            <span>{{ draftingId === drop.id ? (locale === 'zh' ? '创建中...' : 'Saving...') : (locale === 'zh' ? '生成草案' : 'Draft') }}</span>
          </button>
          <button
            v-if="drop.status === 'new'"
            type="button"
            @click="handleDismissAlpha(drop)"
            class="tg-dock-btn h-7 px-2 rounded text-[11px]"
          >
            {{ locale === 'zh' ? '忽略' : 'Skip' }}
          </button>
          <button
            type="button"
            @click="handleDeleteAlpha(drop)"
            class="tg-dock-btn w-7 h-7 rounded-md inline-flex items-center justify-center hover:!text-rose-400"
          >
            <Trash2 class="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
