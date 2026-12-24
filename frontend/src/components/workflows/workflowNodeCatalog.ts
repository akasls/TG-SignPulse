import {
  Bot,
  Sparkles,
  UserPlus,
  ShieldCheck,
  Send,
  MousePointerClick,
  CheckCircle2,
  Clock,
  Forward,
  Bell,
  Reply,
  GitBranch,
  ArrowRightLeft,
  Globe,
  AppWindow,
  Database,
  Workflow,
  SmilePlus,
  Repeat,
  Terminal,
} from 'lucide-vue-next'
import type { WorkflowCategory, WorkflowStep, WorkflowStepType, WorkflowTriggerMode } from '../../lib/api'

export interface NodeMeta {
  type: WorkflowStepType
  icon: any
  badge: string
  badgeEn: string
  hex: string
  colorBar: string
  iconClass: string
  hintZh: string
  hintEn: string
}

export interface StarterScenario {
  id: string
  titleZh: string
  titleEn: string
  descZh: string
  descEn: string
  buildSteps: () => WorkflowStep[]
}

export const COL_GAP = 268
const NODE_ACCENT_BAR = 'bg-blue-500'
const NODE_ICON_CLS = 'rounded-md text-blue-400 bg-blue-500/15 border border-blue-500/30'

export const allNodeMetas: NodeMeta[] = [
  {
    type: 'smart_checkin',
    icon: Sparkles,
    badge: '智能签到',
    badgeEn: 'Smart',
    hex: '#10B981',
    colorBar: 'bg-emerald-500',
    iconClass: 'rounded-md text-emerald-400 bg-emerald-500/15 border border-emerald-500/30',
    hintZh: '一步闭环：自动发 /start、加群、过小程序/算术/AI验证、点签到并提积分',
    hintEn: 'All-in-one: auto /start, join, verify (Mini App/math/AI), check-in & extract',
  },
  {
    type: 'send_message',
    icon: Send,
    badge: '发消息',
    badgeEn: 'Send',
    hex: '#0EA5E9',
    colorBar: 'bg-sky-500',
    iconClass: 'rounded-md text-sky-400 bg-sky-500/15 border border-sky-500/30',
    hintZh: '发送 /start、/checkin 或任意消息（支持变量）',
    hintEn: 'Send /start, /checkin or any text',
  },
  {
    type: 'verify_group',
    icon: ShieldCheck,
    badge: '过验证',
    badgeEn: 'Verify',
    hex: '#3B82F6',
    colorBar: 'bg-blue-500',
    iconClass: 'rounded-md text-blue-400 bg-blue-500/15 border border-blue-500/30',
    hintZh: '自动过机器人签到验证及入群验证(AI/算术/按钮/小程序)',
    hintEn: 'Auto-solve bot check-in & group verification',
  },
  {
    type: 'click_button',
    icon: MousePointerClick,
    badge: '点按钮',
    badgeEn: 'Button',
    hex: '#06B6D4',
    colorBar: 'bg-cyan-500',
    iconClass: 'rounded-md text-cyan-400 bg-cyan-500/15 border border-cyan-500/30',
    hintZh: '点击机器人内联按钮或回复菜单',
    hintEn: 'Click bot inline or menu button',
  },
  {
    type: 'react_message',
    icon: SmilePlus,
    badge: '表情',
    badgeEn: 'React',
    hex: '#F59E0B',
    colorBar: 'bg-amber-500',
    iconClass: 'rounded-md text-amber-400 bg-amber-500/15 border border-amber-500/30',
    hintZh: '给最新消息或触发消息点表情互动并标记已读',
    hintEn: 'Send emoji reaction and mark chat read',
  },
  {
    type: 'loop',
    icon: Repeat,
    badge: '循环',
    badgeEn: 'Loop',
    hex: '#8B5CF6',
    colorBar: 'bg-violet-500',
    iconClass: 'rounded-md text-violet-400 bg-violet-500/15 border border-violet-500/30',
    hintZh: '有限次数回跳重跑前序节点，支持命中关键词提前终止',
    hintEn: 'Bounded loop back to an earlier step with optional break pattern',
  },
  {
    type: 'condition',
    icon: GitBranch,
    badge: '条件',
    badgeEn: 'Branch',
    hex: '#D946EF',
    colorBar: 'bg-fuchsia-500',
    iconClass: 'rounded-md text-fuchsia-400 bg-fuchsia-500/15 border border-fuchsia-500/30',
    hintZh: '按上一步回复关键词决定继续执行或跳过后续（如已签到直接结束）',
    hintEn: 'Continue or stop early based on reply/message keywords',
  },
  {
    type: 'check_result',
    icon: CheckCircle2,
    badge: '验结果',
    badgeEn: 'Check',
    hex: '#10B981',
    colorBar: 'bg-emerald-500',
    iconClass: 'rounded-md text-emerald-400 bg-emerald-500/15 border border-emerald-500/30',
    hintZh: '检查回复关键词判断任务成功还是失败，并可正则提取积分',
    hintEn: 'Verify reply keywords & extract values via regex',
  },
  {
    type: 'push_notify',
    icon: Bell,
    badge: '通知',
    badgeEn: 'Notify',
    hex: '#10B981',
    colorBar: 'bg-emerald-500',
    iconClass: 'rounded-md text-emerald-400 bg-emerald-500/15 border border-emerald-500/30',
    hintZh: '推送到 Telegram Bot / Bark / Webhook 通知中心',
    hintEn: 'Push alert via Telegram Bot, Bark, or Webhook',
  },
  {
    type: 'switch_target',
    icon: ArrowRightLeft,
    badge: '切目标',
    badgeEn: 'Target',
    hex: '#F59E0B',
    colorBar: 'bg-amber-500',
    iconClass: 'rounded-md text-amber-400 bg-amber-500/15 border border-amber-500/30',
    hintZh: '切换到另一个机器人、群组或频道，后续节点自动针对新目标执行',
    hintEn: 'Switch to another bot, group, or channel for subsequent steps',
  },
  {
    type: 'join_chat',
    icon: UserPlus,
    badge: '加群',
    badgeEn: 'Join',
    hex: '#F59E0B',
    colorBar: 'bg-amber-500',
    iconClass: 'rounded-md text-amber-400 bg-amber-500/15 border border-amber-500/30',
    hintZh: '加指定或机器人要求的群/频道，精准点自己验证消息与小程序',
    hintEn: 'Join groups/channels & pass own verification',
  },
  {
    type: 'forward_message',
    icon: Forward,
    badge: '转发',
    badgeEn: 'Forward',
    hex: '#6366F1',
    colorBar: 'bg-indigo-500',
    iconClass: 'rounded-md text-indigo-400 bg-indigo-500/15 border border-indigo-500/30',
    hintZh: '将命中消息或最新回复转发/复制到目标群、频道或 me 收藏夹',
    hintEn: 'Forward or copy message to target chat or Saved Messages (me)',
  },
  {
    type: 'reply_message',
    icon: Reply,
    badge: '回复',
    badgeEn: 'Reply',
    hex: '#0EA5E9',
    colorBar: 'bg-sky-500',
    iconClass: 'rounded-md text-sky-400 bg-sky-500/15 border border-sky-500/30',
    hintZh: '在当前会话直接回复触发消息（支持抢口令/跟发变量）',
    hintEn: 'Quickly reply to triggered message in current chat',
  },
  {
    type: 'ai_reply',
    icon: Sparkles,
    badge: 'AI',
    badgeEn: 'AI',
    hex: '#3B82F6',
    colorBar: 'bg-blue-500',
    iconClass: 'rounded-md text-blue-400 bg-blue-500/15 border border-blue-500/30',
    hintZh: '调用 AI 总结/提取信息或智能生成回复并转发/推送',
    hintEn: 'Process message with AI to reply, forward, or push',
  },
  {
    type: 'http_request',
    icon: Globe,
    badge: '接口',
    badgeEn: 'HTTP',
    hex: '#6366F1',
    colorBar: 'bg-indigo-500',
    iconClass: 'rounded-md text-indigo-400 bg-indigo-500/15 border border-indigo-500/30',
    hintZh: '请求外部 HTTP/Webhook API（支持传递变量、解析 JSON 路径并传给后续节点）',
    hintEn: 'Call external HTTP/Webhook API and extract JSON/regex variables',
  },
  {
    type: 'open_webapp',
    icon: AppWindow,
    badge: '小程序验证',
    badgeEn: 'MiniApp',
    hex: '#06B6D4',
    colorBar: 'bg-cyan-500',
    iconClass: 'rounded-md text-cyan-400 bg-cyan-500/15 border border-cyan-500/30',
    hintZh: '自动打开机器人弹出的安全验证小程序过 Cloudflare/人机验证，完成后自动点「已验证，继续」',
    hintEn: 'Auto-pass Mini App CAPTCHA verification and click the Bot confirm button afterwards',
  },
  {
    type: 'set_var',
    icon: Database,
    badge: '设变量',
    badgeEn: 'SetVar',
    hex: '#14B8A6',
    colorBar: 'bg-teal-500',
    iconClass: 'rounded-md text-teal-400 bg-teal-500/15 border border-teal-500/30',
    hintZh: '写入/累加持久化账号变量，支持跨天累计积分配合条件节点自动分流',
    hintEn: 'Save or increment a persistent account variable for multi-day branching',
  },
  {
    type: 'run_workflow',
    icon: Workflow,
    badge: '子工作流',
    badgeEn: 'SubFlow',
    hex: '#8B5CF6',
    colorBar: 'bg-violet-500',
    iconClass: 'rounded-md text-violet-400 bg-violet-500/15 border border-violet-500/30',
    hintZh: '级联触发另一个子工作流（如积分达标自动提现/兑换），防循环且限 3 层',
    hintEn: 'Chain another sub-workflow (e.g. auto-redeem on threshold), depth-capped at 3',
  },
  {
    type: 'run_script',
    icon: Terminal,
    badge: '执行脚本',
    badgeEn: 'Script',
    hex: '#10B981',
    colorBar: 'bg-emerald-500',
    iconClass: 'rounded-md text-emerald-400 bg-emerald-500/15 border border-emerald-500/30',
    hintZh: '运行脚本目录内的自写 Python / Node.js / Shell 脚本，自动注入加密环境变量',
    hintEn: 'Run a local Python / Node.js / Shell script with encrypted environment variables',
  },
]

export const legacyNodeMeta: Record<string, NodeMeta> = {
  start_bot: {
    type: 'start_bot',
    icon: Bot,
    badge: '启动',
    badgeEn: 'Start',
    hex: '#0EA5E9',
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '启动机器人',
    hintEn: 'Open bot',
  },
  auto_join_required: {
    type: 'auto_join_required',
    icon: Sparkles,
    badge: '加群',
    badgeEn: 'Join',
    hex: '#F59E0B',
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '自动加群并验证',
    hintEn: 'Auto join required chats',
  },
  wait: {
    type: 'wait',
    icon: Clock,
    badge: '等待',
    badgeEn: 'Wait',
    hex: '#64748B',
    colorBar: 'bg-slate-500',
    iconClass: NODE_ICON_CLS,
    hintZh: '等待延迟',
    hintEn: 'Wait seconds',
  },
}

export const getMeta = (type: WorkflowStepType): NodeMeta =>
  allNodeMetas.find((p) => p.type === type) || legacyNodeMeta[type] || allNodeMetas[0]

export const makeId = () => `n_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`

export const createDefaultNode = (type: WorkflowStepType, x = 296, y = 140, loc: string = 'zh'): WorkflowStep => {
  const isZh = loc === 'zh'
  const base: WorkflowStep = {
    id: makeId(),
    type,
    enabled: true,
    delay_after: '',
    retry_count: 0,
    on_error: 'stop',
    x,
    y,
  }
  switch (type) {
    case 'smart_checkin':
      return {
        ...base,
        target: '',
        action_hint: '',
        auto_join: true,
        auto_verify: true,
        success_keywords: '',
        failure_keywords: '',
        extract_regex: '',
        save_as: '',
        save_to_vault: false,
        vault_category: 'voucher',
        vault_expire_days: 0,
        max_rounds: 5,
        wait_timeout: 8,
      }
    case 'click_button':
      return { ...base, button_text: '', target: '', click_trigger_message: false, wait_timeout: 15, optional: false }
    case 'open_webapp':
      return {
        ...base,
        button_text: '',
        webapp_url: '',
        target: '',
        save_as: 'webapp',
        fetch_page: true,
        captcha_auto_solve: true,
        confirm_button_text: '',
        optional: true,
        post_click_text: '',
        post_click_selector: '',
        actions: [],
        save_to_vault: false,
        vault_category: 'voucher',
        vault_expire_days: 0,
        wait_timeout: 12,
      }
    case 'send_message':
      return { ...base, text: '', target: '', wait_reply_seconds: 2, reply_to_trigger: false }
    case 'forward_message':
      return { ...base, target_chat: 'me', mode: 'forward', copy_prefix: '' }
    case 'push_notify':
      return {
        ...base,
        channel: 'default',
        title: isZh ? 'TG-SignPulse 监控命中' : 'TG-SignPulse Monitor Alert',
        body: isZh
          ? '命中关键词「{keyword}」\n来源：{chat_title} / {sender}\n内容：{text}'
          : 'Matched "{keyword}"\nChat: {chat_title} / {sender}\nMessage: {text}',
        include_url: true,
      }
    case 'reply_message':
      return { ...base, text: '', quote_trigger: true }
    case 'ai_reply':
      return {
        ...base,
        prompt: isZh
          ? '请用简洁中文总结该消息核心信息，若包含兑换码/链接请一并提取：'
          : 'Summarize the key info concisely, and extract any redeem codes or links:',
        action: 'push',
        target_chat: 'me',
        quote_trigger: true,
      }
    case 'verify_group':
      return {
        ...base,
        target: '',
        verify_keywords: '',
        wait_timeout: 12,
        use_ai: true,
        ai_prompt: '',
        optional: true,
      }
    case 'join_chat':
      return {
        ...base,
        targets: '',
        auto_extract_from_reply: false,
        target: '',
        verify_button_text: '',
        resend_start_after_join: false,
        join_interval: '1-3',
        auto_verify_group: true,
        verify_timeout: 12,
        use_ai_verify: true,
        ignore_errors: true,
        ephemeral_keep_days: 0,
        auto_mute: false,
        auto_archive: false,
      }
    case 'check_result':
      return {
        ...base,
        target: '',
        success_keywords: isZh ? '成功, 已签到' : 'success, checked in',
        failure_keywords: isZh ? '失败, 错误' : 'failed, error',
        extract_regex: '',
        save_as: '',
        save_to_vault: false,
        vault_category: 'voucher',
        vault_expire_days: 0,
        wait_timeout: 8,
      }
    case 'http_request':
      return {
        ...base,
        method: 'POST',
        url: '',
        headers: '',
        body: '{"account": "{account}", "result": "{extracted}"}',
        timeout: 10,
        extract_path: '',
        save_as: 'http_value',
        expect_status: '2xx',
      }
    case 'start_bot':
      return { ...base, bot_url: '', wait_reply_seconds: 3 }
    case 'auto_join_required':
      return {
        ...base,
        target: '',
        verify_button_text: '',
        resend_start_after_join: true,
        auto_verify_group: true,
        verify_timeout: 12,
        use_ai_verify: true,
        join_interval: '1-3',
        wait_timeout: 10,
        max_joins: 10,
        ignore_errors: true,
        ephemeral_keep_days: 0,
        auto_mute: false,
        auto_archive: false,
      }
    case 'condition':
      return {
        ...base,
        operator: 'contains',
        keywords: isZh ? '已签到, 已经签到' : 'already checked in',
        source_template: '',
        on_match: 'stop_success',
        target: '',
        true_step_id: '',
        false_step_id: '',
      }
    case 'set_var':
      return {
        ...base,
        var_name: 'points_total',
        value_template: '{extracted}',
        persist_to_account: true,
        increment: false,
      }
    case 'run_workflow':
      return {
        ...base,
        target_workflow_id: '',
        pass_vars: '*',
        wait_completion: true,
      }
    case 'switch_target':
      return {
        ...base,
        target: '',
        auto_start: false,
        wait_reply_seconds: 2,
      }
    case 'wait':
      return { ...base, seconds: '2' }
    case 'react_message':
      return {
        ...base,
        target: '',
        emojis: '👍,🔥,🎉',
        count: 1,
        mark_read: true,
        react_trigger_message: false,
        optional: true,
      }
    case 'loop':
      return {
        ...base,
        max_iterations: 3,
        target_step_id: '',
        break_pattern: '',
        break_match_mode: 'contains',
        iteration_delay: '1',
      }
    case 'run_script':
      return {
        ...base,
        script_path: '',
        timeout_seconds: 180,
        extra_env: '',
        extract_regex: '',
        save_to_vault: false,
        vault_category: 'voucher',
        vault_expire_days: 0,
        optional: false,
      }
  }
}

export const delayPresets = [
  { label: '无', labelEn: 'None', value: '' },
  { label: '1s', labelEn: '1s', value: '1' },
  { label: '2s', labelEn: '2s', value: '2' },
  { label: '1-3s', labelEn: '1-3s', value: '1-3' },
  { label: '3-5s', labelEn: '3-5s', value: '3-5' },
]

export function getStarterScenarios(
  triggerMode: WorkflowTriggerMode,
  category: WorkflowCategory,
  loc: string = 'zh',
): StarterScenario[] {
  const isZh = loc === 'zh'
  const checkinBtn = isZh ? '签到' : 'Check-in'
  if (triggerMode === 'monitor' || category === 'monitor') {
    return [
      {
        id: 'mon_fwd_me',
        titleZh: '命中转发到收藏夹',
        titleEn: 'Forward hits to Saved Messages',
        descZh: '监听群组关键词，命中后自动转发至收藏夹 (me)',
        descEn: 'Watch keywords and forward matched messages to me',
        buildSteps: () => [
          { ...createDefaultNode('forward_message', 296, 140, loc), target_chat: 'me', mode: 'forward' },
        ],
      },
      {
        id: 'mon_push',
        titleZh: '命中推送提醒',
        titleEn: 'Push alert on match',
        descZh: '命中关键词后立刻通过 Telegram / Bark / Webhook 推送',
        descEn: 'Send push notification with link when matched',
        buildSteps: () => [createDefaultNode('push_notify', 296, 140, loc)],
      },
      {
        id: 'mon_reply',
        titleZh: '自动抢口令 / 跟发',
        titleEn: 'Auto reply / grab code',
        descZh: '命中关键词或正则后直接在群内快捷回复',
        descEn: 'Quickly reply in triggered chat using {group1}',
        buildSteps: () => [
          { ...createDefaultNode('reply_message', 296, 140, loc), text: '{group1}', quote_trigger: true },
        ],
      },
      {
        id: 'mon_ai',
        titleZh: 'AI 总结福利并推送',
        titleEn: 'AI summarize & push',
        descZh: '用 AI 提取消息重点/兑换码并推送到通知中心',
        descEn: 'Summarize matched message with AI and push alert',
        buildSteps: () => [createDefaultNode('ai_reply', 296, 140, loc)],
      },
    ]
  }
  if (category === 'scheduled' || triggerMode === 'daily' || triggerMode === 'range' || triggerMode === 'interval') {
    return [
      {
        id: 'sched_btn_sign',
        titleZh: 'Bot 按钮签到',
        titleEn: 'Bot Button Check-in',
        descZh: '打开机器人 → 点击「签到」按钮 → 验证回复关键词',
        descEn: 'Open bot -> Click check-in button -> Check result',
        buildSteps: () => [
          { ...createDefaultNode('click_button', 296, 140, loc), button_text: checkinBtn },
          createDefaultNode('check_result', 296 + COL_GAP, 140, loc),
        ],
      },
      {
        id: 'sched_msg_sign',
        titleZh: '发送命令签到',
        titleEn: 'Send Command Check-in',
        descZh: '定时发送 /checkin 或自定义消息 → 验证结果',
        descEn: 'Send /checkin on schedule -> Verify result',
        buildSteps: () => [
          { ...createDefaultNode('send_message', 296, 140, loc), text: '/checkin' },
          createDefaultNode('check_result', 296 + COL_GAP, 140, loc),
        ],
      },
      {
        id: 'sched_verify_sign',
        titleZh: '带验证的 Bot 签到',
        titleEn: 'Check-in with Smart Verify',
        descZh: '点击签到 → 智能过算术/AI验证码 → 验证结果',
        descEn: 'Click check-in -> Auto-solve captcha -> Check result',
        buildSteps: () => [
          { ...createDefaultNode('click_button', 296, 140, loc), button_text: checkinBtn },
          createDefaultNode('verify_group', 296 + COL_GAP, 140, loc),
          createDefaultNode('check_result', 296 + COL_GAP * 2, 140, loc),
        ],
      },
      {
        id: 'sched_miniapp_sign',
        titleZh: '小程序安全验证 + 签到',
        titleEn: 'Mini App Verify & Check-in',
        descZh: '自动过「立即验证」CF 小程序 → 点「已验证，继续」→ 签到（每天仅验一次时自动跳过）',
        descEn: 'Auto-pass Mini App CF verification -> Click Verified -> Check in (skips if already verified)',
        buildSteps: () => [
          {
            ...createDefaultNode('open_webapp', 296, 140, loc),
            button_text: '',
            confirm_button_text: '',
            captcha_auto_solve: true,
            optional: true,
          },
          { ...createDefaultNode('click_button', 296 + COL_GAP, 140, loc), button_text: checkinBtn, optional: true },
          createDefaultNode('check_result', 296 + COL_GAP * 2, 140, loc),
        ],
      },
    ]
  }
  return [
    {
      id: 'wf_bot_join',
      titleZh: '开 Bot 自动加群过验证',
      titleEn: 'Start Bot & Auto Join',
      descZh: '自动提取机器人要求的群/频道并加入过验证',
      descEn: 'Extract required chats from bot reply and verify',
      buildSteps: () => [
        { ...createDefaultNode('join_chat', 296, 140, loc), auto_extract_from_reply: true, auto_verify_group: true },
        createDefaultNode('verify_group', 296 + COL_GAP, 140, loc),
      ],
    },
    {
      id: 'wf_batch_join',
      titleZh: '批量加群过验证',
      titleEn: 'Batch Join & Verify',
      descZh: '粘贴多个群组链接批量加入并自动处理入群验证',
      descEn: 'Join multiple groups and auto-solve group guards',
      buildSteps: () => [
        { ...createDefaultNode('join_chat', 296, 140, loc), auto_extract_from_reply: false, auto_verify_group: true },
      ],
    },
  ]
}
