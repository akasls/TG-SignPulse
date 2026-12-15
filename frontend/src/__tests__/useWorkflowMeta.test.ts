import { describe, expect, it } from 'vitest'
import {
  cleanTargetDisplay,
  collectWorkflowTargets,
  formatRelativeCountdown,
  resolveWorkflowCategory,
} from '../composables/useWorkflowMeta'
import type { WorkflowItem } from '../lib/api'

describe('useWorkflowMeta', () => {
  it('cleans Telegram bot URLs, @usernames, numeric chat IDs, and me', () => {
    expect(cleanTargetDisplay('https://t.me/my_sign_bot?start=abc')).toBe('@my_sign_bot')
    expect(cleanTargetDisplay('http://telegram.me/testbot')).toBe('@testbot')
    expect(cleanTargetDisplay('@@double_at')).toBe('@double_at')
    expect(cleanTargetDisplay('-1001234567890')).toBe('-1001234567890')
    expect(cleanTargetDisplay('ME')).toBe('me')
    expect(cleanTargetDisplay('   ')).toBe('')
  })

  it('collects and deduplicates targets across target_bots and enabled switch_target steps', () => {
    const wf: Partial<WorkflowItem> = {
      target_bots: ['https://t.me/alpha_bot?start=1', '@beta_bot'],
      steps: [
        { id: 's1', type: 'switch_target', target: '@ALPHA_BOT', enabled: true },
        { id: 's2', type: 'switch_target', target: '@gamma_bot', enabled: true },
        { id: 's3', type: 'switch_target', target: '@disabled_bot', enabled: false },
      ],
    }
    expect(collectWorkflowTargets(wf as WorkflowItem)).toEqual([
      '@alpha_bot',
      '@beta_bot',
      '@gamma_bot',
    ])
  })

  it('resolves workflow category from explicit field or trigger_mode fallback', () => {
    expect(resolveWorkflowCategory({ trigger_mode: 'range' } as WorkflowItem)).toBe('scheduled')
    expect(resolveWorkflowCategory({ trigger_mode: 'monitor' } as WorkflowItem)).toBe('monitor')
    expect(resolveWorkflowCategory({ trigger_mode: 'manual' } as WorkflowItem)).toBe('workflow')
    expect(
      resolveWorkflowCategory({ category: 'scheduled', trigger_mode: 'manual' } as WorkflowItem)
    ).toBe('scheduled')
  })

  it('formats relative countdowns for near and future timestamps', () => {
    const soon = new Date(Date.now() + 30_000).toISOString()
    expect(formatRelativeCountdown(soon, 'zh')).toBe('即将执行')
    expect(formatRelativeCountdown(soon, 'en')).toBe('soon')

    const twoHours = new Date(Date.now() + 125 * 60_000).toISOString()
    expect(formatRelativeCountdown(twoHours, 'zh')).toContain('2小时')
    expect(formatRelativeCountdown('not-a-date', 'zh')).toBe('')
  })
})
