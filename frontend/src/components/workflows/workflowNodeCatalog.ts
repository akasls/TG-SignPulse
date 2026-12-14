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
} from 'lucide-vue-next'
import type { WorkflowCategory, WorkflowStep, WorkflowStepType, WorkflowTriggerMode } from '../../lib/api'

export interface NodeMeta {
  type: WorkflowStepType
  icon: any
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

export const COL_GAP = 256
const NODE_ACCENT_BAR = 'bg-[#0088cc] dark:bg-[#5eb5f7]'
const NODE_ICON_CLS = 'rounded-xl text-[#0088cc] dark:text-[#5eb5f7] bg-[var(--tg-subtle)] border border-[var(--tg-border)]'

export const allNodeMetas: NodeMeta[] = [
  {
    type: 'click_button',
    icon: MousePointerClick,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '点击机器人内联按钮或回复菜单',
    hintEn: 'Click bot inline or menu button',
  },
  {
    type: 'send_message',
    icon: Send,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '发送 /start、/checkin 或任意消息（支持变量）',
    hintEn: 'Send /start, /checkin or any text',
  },
  {
    type: 'forward_message',
    icon: Forward,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '将命中消息或最新回复转发/复制到目标群、频道或 me 收藏夹',
    hintEn: 'Forward or copy message to target chat or Saved Messages (me)',
  },
  {
    type: 'push_notify',
    icon: Bell,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '推送到 Telegram Bot / Bark / Webhook 通知中心',
    hintEn: 'Push alert via Telegram Bot, Bark, or Webhook',
  },
  {
    type: 'reply_message',
    icon: Reply,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '在当前会话直接回复触发消息（支持抢口令/跟发变量）',
    hintEn: 'Quickly reply to triggered message in current chat',
  },
  {
    type: 'ai_reply',
    icon: Sparkles,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '调用 AI 总结/提取信息或智能生成回复并转发/推送',
    hintEn: 'Process message with AI to reply, forward, or push',
  },
  {
    type: 'verify_group',
    icon: ShieldCheck,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '自动过机器人签到验证及入群验证(AI/算术/按钮/小程序)',
    hintEn: 'Auto-solve bot check-in & group verification',
  },
  {
    type: 'join_chat',
    icon: UserPlus,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '加指定或机器人要求的群/频道，精准点自己验证消息与小程序',
    hintEn: 'Join groups/channels & pass own verification',
  },
  {
    type: 'check_result',
    icon: CheckCircle2,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '检查回复关键词判断任务成功还是失败，并可正则提取积分',
    hintEn: 'Verify reply keywords & extract values via regex',
  },
  {
    type: 'condition',
    icon: GitBranch,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '按上一步回复关键词决定继续执行或跳过后续（如已签到直接结束）',
    hintEn: 'Continue or stop early based on reply/message keywords',
  },
  {
    type: 'switch_target',
    icon: ArrowRightLeft,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '切换到另一个机器人、群组或频道，后续节点自动针对新目标执行',
    hintEn: 'Switch to another bot, group, or channel for subsequent steps',
  },
  {
    type: 'http_request',
    icon: Globe,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '请求外部 HTTP/Webhook API（支持传递变量、解析 JSON 路径并传给后续节点）',
    hintEn: 'Call external HTTP/Webhook API and extract JSON/regex variables',
  },
]

export const legacyNodeMeta: Record<string, NodeMeta> = {
  start_bot: {
    type: 'start_bot',
    icon: Bot,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '启动机器人',
    hintEn: 'Open bot',
  },
  auto_join_required: {
    type: 'auto_join_required',
    icon: Sparkles,
    colorBar: NODE_ACCENT_BAR,
    iconClass: NODE_ICON_CLS,
    hintZh: '自动加群并验证',
    hintEn: 'Auto join required chats',
  },
  wait: {
    type: 'wait',
    icon: Clock,
    colorBar: 'bg-[var(--tg-muted)]',
    iconClass: NODE_ICON_CLS,
    hintZh: '等待延迟',
    hintEn: 'Wait seconds',
  },
}

export const getMeta = (type: WorkflowStepType): NodeMeta =>
  allNodeMetas.find((p) => p.type === type) || legacyNodeMeta[type] || allNodeMetas[0]

export const makeId = () => `n_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`

export const createDefaultNode = (type: WorkflowStepType, x = 296, y = 140): WorkflowStep => {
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
    case 'click_button':
      return { ...base, button_text: '', target: '', wait_timeout: 15, optional: false }
    case 'send_message':
      return { ...base, text: '', target: '', wait_reply_seconds: 2, reply_to_trigger: false }
    case 'forward_message':
      return { ...base, target_chat: 'me', mode: 'forward', copy_prefix: '' }
    case 'push_notify':
      return {
        ...base,
        channel: 'default',
        title: 'TG-SignPulse 监控命中',
        body: '命中关键词「{keyword}」\n来源：{chat_title} / {sender}\n内容：{text}',
        include_url: true,
      }
    case 'reply_message':
      return { ...base, text: '', quote_trigger: true }
    case 'ai_reply':
      return {
        ...base,
        prompt: '请用简洁中文总结该消息核心信息，若包含兑换码/链接请一并提取：',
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
      }
    case 'check_result':
      return {
        ...base,
        target: '',
        success_keywords: '成功, 已签到',
        failure_keywords: '失败, 错误',
        extract_regex: '',
        save_as: '',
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
      }
    case 'condition':
      return {
        ...base,
        operator: 'contains',
        keywords: '已签到, 已经签到',
        on_match: 'stop_success',
        target: '',
        true_step_id: '',
        false_step_id: '',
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
  }
}

export const delayPresets = [
  { label: '无', value: '' },
  { label: '1s', value: '1' },
  { label: '2s', value: '2' },
  { label: '1-3s', value: '1-3' },
  { label: '3-5s', value: '3-5' },
]

export function getStarterScenarios(triggerMode: WorkflowTriggerMode, category: WorkflowCategory): StarterScenario[] {
  if (triggerMode === 'monitor' || category === 'monitor') {
    return [
      {
        id: 'mon_fwd_me',
        titleZh: '命中转发到收藏夹',
        titleEn: 'Forward hits to Saved Messages',
        descZh: '监听群组关键词，命中后自动转发至收藏夹 (me)',
        descEn: 'Watch keywords and forward matched messages to me',
        buildSteps: () => [
          { ...createDefaultNode('forward_message', 296, 140), target_chat: 'me', mode: 'forward' },
        ],
      },
      {
        id: 'mon_push',
        titleZh: '命中推送提醒',
        titleEn: 'Push alert on match',
        descZh: '命中关键词后立刻通过 Telegram / Bark / Webhook 推送',
        descEn: 'Send push notification with link when matched',
        buildSteps: () => [createDefaultNode('push_notify', 296, 140)],
      },
      {
        id: 'mon_reply',
        titleZh: '自动抢口令 / 跟发',
        titleEn: 'Auto reply / grab code',
        descZh: '命中关键词或正则后直接在群内快捷回复',
        descEn: 'Quickly reply in triggered chat using {group1}',
        buildSteps: () => [
          { ...createDefaultNode('reply_message', 296, 140), text: '{group1}', quote_trigger: true },
        ],
      },
      {
        id: 'mon_ai',
        titleZh: 'AI 总结福利并推送',
        titleEn: 'AI summarize & push',
        descZh: '用 AI 提取消息重点/兑换码并推送到通知中心',
        descEn: 'Summarize matched message with AI and push alert',
        buildSteps: () => [createDefaultNode('ai_reply', 296, 140)],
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
          { ...createDefaultNode('click_button', 296, 140), button_text: '签到' },
          createDefaultNode('check_result', 296 + COL_GAP, 140),
        ],
      },
      {
        id: 'sched_msg_sign',
        titleZh: '发送命令签到',
        titleEn: 'Send Command Check-in',
        descZh: '定时发送 /checkin 或自定义消息 → 验证结果',
        descEn: 'Send /checkin on schedule -> Verify result',
        buildSteps: () => [
          { ...createDefaultNode('send_message', 296, 140), text: '/checkin' },
          createDefaultNode('check_result', 296 + COL_GAP, 140),
        ],
      },
      {
        id: 'sched_verify_sign',
        titleZh: '带验证的 Bot 签到',
        titleEn: 'Check-in with Smart Verify',
        descZh: '点击签到 → 智能过算术/AI验证码 → 验证结果',
        descEn: 'Click check-in -> Auto-solve captcha -> Check result',
        buildSteps: () => [
          { ...createDefaultNode('click_button', 296, 140), button_text: '签到' },
          createDefaultNode('verify_group', 296 + COL_GAP, 140),
          createDefaultNode('check_result', 296 + COL_GAP * 2, 140),
        ],
      },
      {
        id: 'sched_multi_bot',
        titleZh: '多机器人一条龙签到',
        titleEn: 'Multi-Bot Chain Check-in',
        descZh: '先操作第 1 个 Bot → 切换目标到第 2 个 Bot → 继续执行不同步骤',
        descEn: 'Run step on Bot A -> Switch Target to Bot B -> Continue workflow',
        buildSteps: () => [
          { ...createDefaultNode('click_button', 296, 140), button_text: '签到' },
          createDefaultNode('switch_target', 296 + COL_GAP, 140),
          { ...createDefaultNode('click_button', 296 + COL_GAP * 2, 140), button_text: '签到' },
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
        { ...createDefaultNode('join_chat', 296, 140), auto_extract_from_reply: true, auto_verify_group: true },
        createDefaultNode('verify_group', 296 + COL_GAP, 140),
      ],
    },
    {
      id: 'wf_batch_join',
      titleZh: '批量加群过验证',
      titleEn: 'Batch Join & Verify',
      descZh: '粘贴多个群组链接批量加入并自动处理入群验证',
      descEn: 'Join multiple groups and auto-solve group guards',
      buildSteps: () => [
        { ...createDefaultNode('join_chat', 296, 140), auto_extract_from_reply: false, auto_verify_group: true },
      ],
    },
  ]
}
