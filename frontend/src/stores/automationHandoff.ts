import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { WorkflowItem } from '../lib/api'

export interface ChatTargetHandoff {
  account?: string
  target: string
}

export const useAutomationHandoffStore = defineStore('automationHandoff', () => {
  const pendingDraft = ref<WorkflowItem | null>(null)
  const pendingDraftNotice = ref('')
  const pendingChatTarget = ref<ChatTargetHandoff | null>(null)

  const sendDraftToTasks = (draft: WorkflowItem, notice = '') => {
    pendingDraft.value = draft
    pendingDraftNotice.value = notice
  }

  const consumeDraftForTasks = (): { draft: WorkflowItem; notice: string } | null => {
    if (!pendingDraft.value) return null
    const draft = pendingDraft.value
    const notice = pendingDraftNotice.value
    pendingDraft.value = null
    pendingDraftNotice.value = ''
    return { draft, notice }
  }

  const openTargetInWebChat = (target: string, account?: string) => {
    const clean = (target || '').trim()
    if (!clean) return
    pendingChatTarget.value = { target: clean, account }
  }

  const consumeChatTarget = (): ChatTargetHandoff | null => {
    if (!pendingChatTarget.value) return null
    const data = pendingChatTarget.value
    pendingChatTarget.value = null
    return data
  }

  return {
    pendingDraft,
    pendingDraftNotice,
    pendingChatTarget,
    sendDraftToTasks,
    consumeDraftForTasks,
    openTargetInWebChat,
    consumeChatTarget,
  }
})
