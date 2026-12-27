import { describe, expect, it } from 'vitest'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { Clock, GitBranch, MousePointerClick } from 'lucide-vue-next'
import MultiSelect from '../components/MultiSelect.vue'
import BrandLogo from '../components/BrandLogo.vue'
import Profile from '../views/Profile.vue'
import ChatPickerModal from '../components/workflows/ChatPickerModal.vue'
import { useTheme } from '../composables/useTheme'
import WorkflowTriggerInspector from '../components/workflows/WorkflowTriggerInspector.vue'
import WorkflowStepInspector from '../components/workflows/WorkflowStepInspector.vue'
import WorkflowJsonPreviewModal from '../components/workflows/WorkflowJsonPreviewModal.vue'
import WorkflowMobileFlowView from '../components/workflows/WorkflowMobileFlowView.vue'
import WorkflowStarterCards from '../components/workflows/WorkflowStarterCards.vue'
import WorkflowCanvasContextMenu from '../components/workflows/WorkflowCanvasContextMenu.vue'
import WorkflowStudioSidebar from '../components/workflows/WorkflowStudioSidebar.vue'
import WorkflowVarPicker from '../components/workflows/WorkflowVarPicker.vue'
import TelegramLoginForm from '../components/TelegramLoginForm.vue'
import WorkflowLogDrawer from '../components/workflows/WorkflowLogDrawer.vue'
import WorkflowVersionsModal from '../components/workflows/WorkflowVersionsModal.vue'
import WorkflowScheduleTimelineModal from '../components/workflows/WorkflowScheduleTimelineModal.vue'
import AccountManageModals from '../components/accounts/AccountManageModals.vue'
import CommandPalette from '../components/CommandPalette.vue'
import { getStarterScenarios, allNodeMetas } from '../components/workflows/workflowNodeCatalog'
import SettingsBackupSection from '../components/settings/SettingsBackupSection.vue'
import SettingsAgentApiSection from '../components/settings/SettingsAgentApiSection.vue'
import { redactDiagnosticText } from '../lib/redact'
import { decodeJwtPayload, isJwtTokenValid } from '../lib/jwt'
import { base64urlToBytes, bytesToBase64url } from '../lib/webauthn'
import {
  buildLinearEdges,
  getOrderedWorkflowNodes,
  wouldEdgeCreateCycle,
} from '../components/workflows/workflowGraphUtils'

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

    // Trigger mode appears at the top without a duplicate task name input
    expect(html).not.toContain('任务名称')
    expect(html).toContain('触发方式')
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
    // Enable toggle is top-level; low-frequency advanced options stay collapsed by default
    expect(html).toContain('开启定时自动运行')
    expect(html).toContain('一键探测并自动生成步骤')
    expect(html).not.toContain('允许被脚本调用')
    expect(html).toContain('<details')
    expect(html).not.toMatch(/<details[^>]*open/)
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

    const webappHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            selectedNode: {
              id: 'web_1',
              type: 'open_webapp',
              button_text: '打开签到',
              save_as: 'webapp',
              fetch_page: true,
              captcha_auto_solve: true,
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
    expect(webappHtml).toContain('匹配小程序按钮文字')
    expect(webappHtml).toContain('验证通过后点击机器人确认按钮')
    expect(webappHtml).toContain('{小程序凭证}')
    expect(webappHtml).not.toContain('人工接管')
  })

  it('renders WorkflowJsonPreviewModal with redacted JSON and flat backdrop', async () => {
    const fakeKey = ['sk-proj', '1234567890abcdef123456'].join('-')
    const ctx: Record<string, any> = {}
    const app = createSSRApp({
      render: () =>
        h(WorkflowJsonPreviewModal, {
          isOpen: true,
          workflowName: 'Demo Flow',
          jsonPayload: { name: 'Demo Flow', api_key: fakeKey },
        }),
    })
    await renderToString(app, ctx)
    const teleported = String(ctx.teleports?.body || '')
    expect(teleported).toContain('Demo Flow')
    expect(teleported).not.toContain('1234567890abcdef')
    expect(teleported).not.toContain('backdrop-blur')
  })

  it('redacts sensitive tokens and proxy credentials from diagnostic summaries', () => {
    // Construct synthetic test fixtures dynamically to avoid triggering static secret scanners
    const fakeBotToken = ['123456789', 'AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw'].join(':')
    const fakeOpenAiKey = ['sk-proj', '1234567890abcdef123456'].join('-')
    const raw = [
      'Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc.def',
      'AgentKey: tgsp_abc1234567890_DEFGHIJK_0123456789',
      'Webhook: https://panel.example.com/api/workflows/webhook/wf_123/secretToken9876543210',
      `Bot: ${fakeBotToken}`,
      `OpenAI: ${fakeOpenAiKey}`,
      'Cipher: enc:v1:gAAAAABk_fake_fernet_blob_123456',
      'Proxy: socks5://alice:supersecret@10.0.0.2:1080',
    ].join('\n')
    const safe = redactDiagnosticText(raw)
    expect(safe).not.toContain('eyJhbGci')
    expect(safe).not.toContain('tgsp_abc123')
    expect(safe).not.toContain('secretToken9876543210')
    expect(safe).not.toContain('AAHdqTcv')
    expect(safe).not.toContain('1234567890abcdef')
    expect(safe).not.toContain('gAAAAABk')
    expect(safe).not.toContain('supersecret')
    expect(safe).toContain('tgsp_[REDACTED]')
    expect(safe).toContain('/api/workflows/webhook/wf_123/[REDACTED]')
    expect(safe).toContain('[REDACTED]')
    expect(safe).toContain('[BOT_TOKEN_REDACTED]')
  })

  it('decodes Base64URL JWT payloads containing - and _ without padding', () => {
    // Construct a payload whose base64url encoding contains '-' and '_' and no '=' padding
    const futureExp = Math.floor(Date.now() / 1000) + 3600
    const payloadObj = { sub: 'admin?>>_test', exp: futureExp }
    const b64url = btoa(JSON.stringify(payloadObj))
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/g, '')
    const token = `eyJhbGciOiJIUzI1NiJ9.${b64url}.sig`
    expect(decodeJwtPayload(token)?.sub).toBe('admin?>>_test')
    expect(isJwtTokenValid(token)).toBe(true)
    expect(isJwtTokenValid('malformed.not_base64!!!.sig')).toBe(false)
  })

  it('renders SettingsBackupSection with SQLite rolling backup controls', async () => {
    const html = await renderToString(
      createSSRApp({
        render: () => h(SettingsBackupSection, { logDays: 7 }),
      })
    )
    expect(html).toContain('SQLite 数据库自动热备')
    expect(html).toContain('立即热备')
    expect(html).toContain('安全保护')
  })

  it('renders SettingsAgentApiSection with MCP endpoint, REST API, and scoped key form', async () => {
    const html = await renderToString(
      createSSRApp({
        render: () => h(SettingsAgentApiSection),
      })
    )
    expect(html).toContain('AI 智能体 API / MCP 接入')
    expect(html).toContain('/mcp')
    expect(html).toContain('/api/agent')
    expect(html).toContain('复制 MCP 配置')
    expect(html).toContain('AI 调用审计记录')
  })

  it('orders workflow graph nodes and detects cycles cleanly', () => {
    const steps: any[] = [
      { id: 'n1', type: 'send_message', enabled: true },
      { id: 'n2', type: 'click_button', enabled: true },
      { id: 'n3', type: 'check_result', enabled: true },
    ]
    const edges = buildLinearEdges(steps)
    expect(getOrderedWorkflowNodes(steps, edges).map((s) => s.id)).toEqual(['n1', 'n2', 'n3'])
    expect(wouldEdgeCreateCycle(edges, 'n3', 'n1')).toBe(true)
    expect(wouldEdgeCreateCycle(edges, 'n1', 'n1')).toBe(true)
    expect(wouldEdgeCreateCycle(edges, 'n1', 'n3')).toBe(false)
  })

  it('renders 3-second starter templates on empty WorkflowMobileFlowView and hides them when nodes exist', async () => {
    const scenarios = getStarterScenarios('range', 'scheduled').slice(0, 4)
    expect(scenarios.length).toBe(2)
    expect(scenarios.some((s) => s.id === 'sched_miniapp_sign')).toBe(true)

    const baseProps = {
      nodePalette: allNodeMetas,
      selectedNodeId: 'trigger',
      workflowName: '未命名任务',
      triggerIcon: Clock,
      triggerTargetDisplay: '@demo_bot',
      triggerScheduleLabel: '08:00-09:30',
      triggerAccountSummary: '全部账号',
      autoStartTarget: false,
      starterScenarios: scenarios,
      getMeta: (type: string) => allNodeMetas.find((m) => m.type === type) || allNodeMetas[0],
      getNodeSummary: (s: any) => ({ text: s.text || s.type, needsConfig: false }),
    }

    const emptyHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowMobileFlowView, {
            ...baseProps,
            orderedNodes: [],
          }),
      })
    )
    expect(emptyHtml).toContain('3 秒套用常用模板')
    expect(emptyHtml).toContain(scenarios[0].titleZh)

    const populatedHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowMobileFlowView, {
            ...baseProps,
            selectedNodeId: 's1',
            orderedNodes: [{ id: 's1', type: 'send_message', text: '/checkin', enabled: true }],
          }),
      })
    )
    expect(populatedHtml).not.toContain('3 秒套用常用模板')
    expect(populatedHtml).toContain('/checkin')
    // Ensure mobile zoom bar sits above mobile h-14 bottom nav bar and bottom scroll clears it
    expect(populatedHtml).toContain('bottom-16 left-3')
    expect(populatedHtml).toContain('pb-32')
  })

  it('renders extracted WorkflowStarterCards and WorkflowCanvasContextMenu cleanly', async () => {
    const scenarios = getStarterScenarios('range', 'scheduled').slice(0, 4)
    const starterHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStarterCards, {
            scenarios,
            left: 320,
            top: 120,
          }),
      })
    )
    expect(starterHtml).toContain('3 秒套用常用模板')
    expect(starterHtml).toContain(scenarios[0].titleZh)

    const nodeMenuHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowCanvasContextMenu, {
            x: 100,
            y: 120,
            nodeId: 'step_1',
            nodeEnabled: true,
            hasCopiedNode: false,
          }),
      })
    )
    expect(nodeMenuHtml).toContain('复制节点')
    expect(nodeMenuHtml).toContain('禁用节点')

    const canvasMenuHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowCanvasContextMenu, {
            x: 100,
            y: 120,
            nodeId: null,
            nodeEnabled: true,
            hasCopiedNode: true,
          }),
      })
    )
    expect(canvasMenuHtml).toContain('粘贴节点')
    expect(canvasMenuHtml).toContain('一键自动对齐')
  })

  it('renders WorkflowStudioSidebar with all 11 Telegram nodes expanded and no collapse group', async () => {
    const html = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStudioSidebar, {
            nodePalette: allNodeMetas,
          }),
      })
    )
    expect(html).not.toContain('<details')
    expect(html).not.toContain('更多 TG')
    expect(html).not.toContain('More TG')
    // Previously collapsed Telegram nodes must be directly visible
    expect(html).toContain('切换目标')
    expect(html).toContain('转发消息')
    expect(html).toContain('快捷回复')
    expect(html).toContain('表情互动')
    expect(html).toContain('自动投票')
    expect(html).toContain('频道评论跟评')
    expect(html).toContain('批量启动 Bot')
    expect(html).toContain('退群 / 取关')
    expect(html).toContain('删除 / 拉黑会话')
    expect(html).toContain('扫描清理会话')
    // Telegram group appears before Flow & Integration
    const idxTg = html.indexOf('Telegram')
    const idxFlow = html.indexOf('流程与集成')
    expect(idxTg).toBeGreaterThan(-1)
    expect(idxFlow).toBeGreaterThan(idxTg)
  })

  it('renders WorkflowLogDrawer in both logs and check modes cleanly', async () => {
    const baseProps = {
      workflowName: 'Daily Bot',
      hasSelectedWorkflow: true,
      isDebugging: false,
      logErrorsOnly: false,
      logAccountFilter: '',
      drawerAccountOptions: ['acc1', 'acc2'],
      runProgress: { done: 0, total: 0, percent: 0 },
      liveLogs: ['[10:00:00] [acc1] ERROR timeout'],
      filteredLiveLogs: ['[10:00:00] [acc1] ERROR timeout'],
      recentHistoryLogs: [],
      filteredRecentHistoryLogs: [],
      loadingRecentLogs: false,
      failedStepId: 'step_2',
      hasFailedAccountsToRetry: true,
      checkingHealth: false,
      runningDryRun: false,
      applyingPatchId: '',
      healthReport: { ok: true, checks: [{ level: 'ok' as const, code: 'target', title: '目标已配置', detail: '' }] },
      diagnosisReport: { workflow_id: 'wf1', analyzed_runs: 0, failed_samples: 0, healthy: true, findings: [] },
      dryRunResult: null,
      isLogErrorLine: (l: string) => l.includes('ERROR'),
      formatLogTime: (s?: string) => s || '',
    }

    const logHtml = await renderToString(
      createSSRApp({
        render: () => h(WorkflowLogDrawer, { ...baseProps, variant: 'desktop' as const, drawerMode: 'logs' as const }),
      })
    )
    expect(logHtml).toContain('Daily Bot')
    expect(logHtml).toContain('定位报错')
    expect(logHtml).toContain('重试失败')
    expect(logHtml).toContain('ERROR timeout')

    const checkHtml = await renderToString(
      createSSRApp({
        render: () => h(WorkflowLogDrawer, { ...baseProps, variant: 'mobile' as const, drawerMode: 'check' as const }),
      })
    )
    expect(checkHtml).toContain('模拟演练')
    expect(checkHtml).toContain('目标已配置')
  })

  it('renders BrandLogo emblem and toggles light/dark theme cleanly', async () => {
    const logoHtml = await renderToString(
      createSSRApp({
        render: () => h(BrandLogo, { size: 'sm' }),
      })
    )
    expect(logoHtml).toContain('<svg')
    expect(logoHtml).toContain('#10B981')

    const { theme, isDark, setTheme, toggleTheme } = useTheme()
    setTheme('dark')
    expect(theme.value).toBe('dark')
    expect(isDark.value).toBe(true)
    toggleTheme()
    expect(theme.value).toBe('light')
    expect(isDark.value).toBe(false)
    toggleTheme()
    expect(theme.value).toBe('dark')
  })

  it('renders dedicated Profile view with security tabs and logout actions', async () => {
    const app = createSSRApp({
      render: () => h(Profile),
    })
    app.use(createPinia())
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/profile', name: 'profile', component: Profile },
        { path: '/login', name: 'login', component: { template: '<div />' } },
      ],
    })
    await router.push('/profile')
    await router.isReady()
    app.use(router)

    const profileHtml = await renderToString(app)
    expect(profileHtml).toContain('个人中心')
    expect(profileHtml).toContain('注销全部设备')
    expect(profileHtml).toContain('退出登录')
    expect(profileHtml).toContain('修改用户名')
    expect(profileHtml).toContain('修改密码')
  })

  it('renders ChatPickerModal with folder/archived scopes and without Saved Messages bar', async () => {
    const ctx: Record<string, any> = {}
    const app = createSSRApp({
      render: () =>
        h(ChatPickerModal, {
          isOpen: true,
          accounts: ['demo_acc'],
          defaultAccount: 'demo_acc',
          multi: true,
          allowMe: true,
          title: '选择目标会话',
        }),
    })
    const html = await renderToString(app, ctx)
    const teleported = String(ctx.teleports?.body || '')
    const combined = `${html}\n${teleported}`
    expect(combined).toContain('全部会话')
    expect(combined).toContain('已归档')
    expect(combined).not.toContain('Saved Messages')
    expect(combined).not.toContain('收藏夹 (Saved Messages)')
  })

  it('renders vote_poll and comment_post step inspectors plus versions & timeline modals cleanly', async () => {
    const pollHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            selectedNode: { id: 'p1', type: 'vote_poll', option_text: 'Yes', option_index: 1, strategy: 'match_or_first', optional: true },
            nodeIcon: MousePointerClick,
            targetBots: ['@demo_chan'],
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
    expect(pollHtml).toContain('匹配选项关键词')

    const cmtHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            selectedNode: { id: 'c1', type: 'comment_post', text: 'Nice!', use_ai: false, optional: true },
            nodeIcon: MousePointerClick,
            targetBots: ['@demo_chan'],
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
    expect(cmtHtml).toContain('评论口令')

    const verCtx: Record<string, any> = {}
    await renderToString(
      createSSRApp({
        render: () => h(WorkflowVersionsModal, { isOpen: true, workflowId: 'wf1', workflowName: 'Demo' }),
      }),
      verCtx
    )
    expect(String(verCtx.teleports?.body || '')).toContain('历史版本')

    const tlCtx: Record<string, any> = {}
    await renderToString(
      createSSRApp({
        render: () => h(WorkflowScheduleTimelineModal, { isOpen: true }),
      }),
      tlCtx
    )
    expect(String(tlCtx.teleports?.body || '')).toContain('24 小时排期时间轴')
  })

  it('renders AccountManageModals batch import tab and CommandPalette timeline quick action', async () => {
    const accCtx: Record<string, any> = {}
    await renderToString(
      createSSRApp({
        render: () =>
          h(AccountManageModals, {
            importForm: {
              account_name: '',
              session_string: '',
              remark: '',
              proxy: '',
              overwrite: false,
            },
            batchImportForm: {
              text: '',
              overwrite: false,
              auto_assign_proxy: true,
            },
            importLoading: false,
            varsTargetAccount: 'demo',
            varsRows: [],
            varsSaving: false,
            showImportModal: true,
            showVarsModal: false,
          }),
      }),
      accCtx
    )
    const accHtml = String(accCtx.teleports?.body || '')
    expect(accHtml).toContain('单个导入')
    expect(accHtml).toContain('批量导入')

    const cpCtx: Record<string, any> = {}
    const cpApp = createSSRApp({
      render: () => h(CommandPalette, { isOpen: true }),
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div />' } }],
    })
    cpApp.use(router)
    await renderToString(cpApp, cpCtx)
    const cpHtml = String(cpCtx.teleports?.body || '')
    expect(cpHtml).toContain('24 小时排期时间轴')
    expect(cpHtml).toContain('role="listbox"')
  })

  it('renders start_bot, leave_chat, and manage_chat batch TG step inspectors cleanly', async () => {
    const commonProps = {
      nodeIcon: MousePointerClick,
      targetBots: [],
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
    }

    const startBotHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            ...commonProps,
            selectedNode: { id: 'sb1', type: 'start_bot', targets: '@demo_bot', join_interval: '1-3', wait_reply_seconds: 2 },
          }),
      })
    )
    expect(startBotHtml).toContain('机器人列表')
    expect(startBotHtml).toContain('启动后自动静音')

    const leaveHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            ...commonProps,
            selectedNode: { id: 'lc1', type: 'leave_chat', targets: '@old_group', delete_history: false, interval: '1-3' },
          }),
      })
    )
    expect(leaveHtml).toContain('群组 / 频道列表')
    expect(leaveHtml).toContain('退群同时删除本地对话历史')

    const manageHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            ...commonProps,
            selectedNode: { id: 'mc1', type: 'manage_chat', targets: '@spam_bot', action: 'delete_and_block', revoke: false, interval: '1-3' },
          }),
      })
    )
    expect(manageHtml).toContain('批量操作类型')
    expect(manageHtml).toContain('删除对话并拉黑')

    const cleanupHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowStepInspector, {
            ...commonProps,
            selectedNode: {
              id: 'cd1',
              type: 'cleanup_dialogs',
              chat_types: ['group', 'channel', 'deleted'],
              action: 'leave',
              inactive_days: 30,
              max_count: 20,
              scan_limit: 200,
              dry_run: true,
              exclude_pinned: true,
            },
          }),
      })
    )
    expect(cleanupHtml).toContain('仅预览匹配名单')
    expect(cleanupHtml).toContain('白名单排除关键词')
    expect(cleanupHtml).toContain('已注销账号')

    const trigHtml = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowTriggerInspector, {
            triggerIcon: Clock,
            triggerMode: 'manual',
            targetBots: [],
            accountOptions: [],
            weekdayOptions: [],
            webhookTriggerUrl: '',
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
            tagsText: '机场签到, 空投',
          }),
      })
    )
    expect(trigHtml).toContain('任务分组标签')
  })

  it('renders WorkflowVarPicker with quick Chinese labels, live preview, and typo warning', async () => {
    const html = await renderToString(
      createSSRApp({
        render: () =>
          h(WorkflowVarPicker, {
            templateText: '账号={账号}，异常={拼错变量}',
            chips: [
              { token: '{account}', tokenZh: '{账号}', labelZh: '账号', labelEn: 'account', descZh: '当前账号名', group: 'common', quick: true },
              { token: '{webapp.cf_clearance}', tokenZh: '{CF通行证}', labelZh: 'CF通行证', labelEn: 'cf_clearance', descZh: 'Cloudflare 通行证', group: 'advanced', quick: false },
            ],
          }),
      })
    )
    expect(html).toContain('+账号')
    expect(html).toContain('更多变量')
    expect(html).toContain('账号=acc_1')
    expect(html).toContain('未识别变量：{拼错变量}')
    expect(html).not.toContain('webapp.cf_clearance')
  })

  it('renders TelegramLoginForm initial request form cleanly', async () => {
    const app = createSSRApp({
      render: () => h(TelegramLoginForm, { initialUsername: 'admin' }),
    })
    app.use(createPinia())
    const html = await renderToString(app)
    expect(html).toContain('管理员用户名')
    expect(html).toContain('发送 Telegram 审批请求')
    expect(html).toContain('临时会话登录')
  })

  it('round-trips WebAuthn base64url helpers and renders Profile Passkey & Sessions tabs', async () => {
    const sample = new Uint8Array([0, 1, 2, 250, 251, 252, 253, 254, 255])
    const encoded = bytesToBase64url(sample)
    expect(encoded).not.toMatch(/[+/=]/)
    expect(Array.from(base64urlToBytes(encoded))).toEqual(Array.from(sample))

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: Profile }],
    })
    const app = createSSRApp(Profile)
    app.use(createPinia())
    await router.push('/')
    await router.isReady()
    app.use(router)
    const html = await renderToString(app)
    expect(html).toContain('Passkey')
    expect(html).toContain('活跃设备')
  })
})
