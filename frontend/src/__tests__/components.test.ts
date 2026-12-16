import { describe, expect, it } from 'vitest'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { Clock, GitBranch, MousePointerClick } from 'lucide-vue-next'
import MultiSelect from '../components/MultiSelect.vue'
import WorkflowTriggerInspector from '../components/workflows/WorkflowTriggerInspector.vue'
import WorkflowStepInspector from '../components/workflows/WorkflowStepInspector.vue'

describe('Core UI Component SSR Smoke & Contract Tests', () => {
  it('renders MultiSelect all-accounts mode and specific-selection mode cleanly', async () => {
    const allHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(MultiSelect, {
            modelValue: [],
            allMode: true,
            options: [
              { label: 'acc_alpha', value: 'acc_alpha' },
              { label: 'acc_beta', value: 'acc_beta' },
            ],
          }),
      })
    )
    expect(allHtml).toContain('全部账号')

    const pickedHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(MultiSelect, {
            modelValue: ['acc_alpha', 'acc_beta'],
            allMode: false,
            options: [
              { label: 'acc_alpha', value: 'acc_alpha' },
              { label: 'acc_beta', value: 'acc_beta' },
            ],
          }),
      })
    )
    expect(pickedHtml).toContain('acc_alpha')
    expect(pickedHtml).toContain('acc_beta')
  })

  it('renders WorkflowTriggerInspector with random window order, expanded more settings, and no auto-/start checkbox', async () => {
    const html = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowTriggerInspector, {
            triggerIcon: Clock,
            triggerMode: 'range',
            targetBots: ['@demo_bot'],
            accountOptions: [{ label: 'main', value: 'main' }],
            weekdayOptions: [
              { id: 1, zh: '一', en: 'M' },
              { id: 2, zh: '二', en: 'T' },
            ],
            webhookTriggerUrl: 'http://127.0.0.1:8080/api/workflows/webhook/wf1/sec',
            rotatingWebhook: false,
            formatTargetChip: (raw: string) => raw,
            monitorConfig: {
              listen_chats: '',
              keywords: '',
              exclude_keywords: '',
              match_mode: 'contains',
              case_sensitive: false,
              ignore_self: true,
              ignore_bots: false,
              cooldown_seconds: 10,
            },
            rangeStart: '08:00',
            rangeEnd: '09:30',
            scheduleTime: '08:00',
            intervalMinutes: 60,
            scheduleQuietHours: '',
            scheduleDays: [],
            targetBotInput: '',
            selectedAccounts: [],
            allAccountsMode: true,
            scheduleEnabled: true,
            dailyTimesText: '',
            targetInterval: '2-5',
            continueOnTargetError: true,
            retryFailedAfterMinutes: 0,
            maxConsecutiveFailures: 0,
            accountInterval: '2-5',
            webhookEnabled: false,
          }),
      })
    )

    // Trigger mode is a combobox dropdown, not legacy presets
    expect(html).toContain('随机时段')
    expect(html).not.toContain('常用时间预设')
    expect(html).not.toContain('开始时自动发送 /start')
    // Time range & weekdays appear BEFORE target bot input
    const idxStart = html.indexOf('开始时间')
    const idxRepeat = html.indexOf('重复周期')
    const idxTarget = html.indexOf('目标机器人 / 群组')
    expect(idxStart).toBeGreaterThan(-1)
    expect(idxRepeat).toBeGreaterThan(idxStart)
    expect(idxTarget).toBeGreaterThan(idxRepeat)
    // More settings expanded by default
    expect(html).toMatch(/<details[^>]*open/)
  })

  it('renders WorkflowStepInspector for condition branching and click_button steps', async () => {
    const condHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            selectedNode: {
              id: 'cond_1',
              type: 'condition',
              operator: 'contains',
              keywords: '已签到',
              true_step_id: 'step_ok',
              false_step_id: 'step_retry',
            },
            nodeIcon: GitBranch,
            targetBots: ['@demo_bot'],
            showInspectTargetSelector: false,
            inspectLoading: false,
            inspectResult: null,
            templateVarChips: [],
            regexQuickPresets: [],
            delayPresets: [{ label: '1-3s', value: '1-3' }],
            checkResultLivePreview: null,
            conditionBranchTargetOptions: [
              { value: '', label: '不跳转' },
              { value: 'step_ok', label: '#1 发送消息' },
              { value: 'step_retry', label: '#2 点击按钮' },
            ],
            formatTargetChip: (raw: string) => raw,
            inspectTargetChoice: '',
            checkResultSampleText: '',
          }),
      })
    )
    expect(condHtml).toContain('条件满足 (是)')
    expect(condHtml).toContain('条件不满足 (否)')

    const clickHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            selectedNode: {
              id: 'btn_1',
              type: 'click_button',
              button_text: '每日签到',
              optional: false,
              wait_timeout: 15,
            },
            nodeIcon: MousePointerClick,
            targetBots: ['@demo_bot'],
            showInspectTargetSelector: false,
            inspectLoading: false,
            inspectResult: null,
            templateVarChips: [],
            regexQuickPresets: [],
            delayPresets: [],
            checkResultLivePreview: null,
            conditionBranchTargetOptions: [],
            formatTargetChip: (raw: string) => raw,
            inspectTargetChoice: '',
            checkResultSampleText: '',
          }),
      })
    )
    expect(clickHtml).toContain('读取最新按钮')
    expect(clickHtml).toContain('每日签到')
  })
})
