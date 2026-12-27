import { describe, expect, it } from 'vitest'
import { allNodeMetas, createDefaultNode, getMeta } from '../components/workflows/workflowNodeCatalog'

describe('workflowNodeCatalog', () => {
  it('provides valid metadata and default factories for every catalog node type', () => {
    expect(allNodeMetas.length).toBeGreaterThanOrEqual(10)

    const seen = new Set<string>()
    for (const meta of allNodeMetas) {
      expect(seen.has(meta.type)).toBe(false)
      seen.add(meta.type)
      expect(meta.badge.length).toBeGreaterThan(0)
      expect(meta.hintZh.length).toBeGreaterThan(0)
      expect(meta.hintEn.length).toBeGreaterThan(0)
      expect(getMeta(meta.type).type).toBe(meta.type)

      const node = createDefaultNode(meta.type, 120, 240)
      expect(node.id).toBeTruthy()
      expect(node.type).toBe(meta.type)
      expect(node.x).toBe(120)
      expect(node.y).toBe(240)
      expect(node.enabled).toBe(true)
    }
  })

  it('creates condition nodes with sane defaults for branching', () => {
    const cond = createDefaultNode('condition', 300, 140)
    expect(cond.type).toBe('condition')
    expect(cond.operator).toBe('contains')
    expect(cond.keywords).toBeTruthy()
  })

  it('includes set_var node with persistent account defaults', () => {
    const node = createDefaultNode('set_var', 200, 180)
    expect(node.type).toBe('set_var')
    expect(node.var_name).toBe('累计积分')
    expect(node.value_template).toBe('{提取值}')
    expect(node.persist_to_account).toBe(true)

    const enNode = createDefaultNode('set_var', 200, 180, 'en')
    expect(enNode.var_name).toBe('points_total')
    expect(enNode.value_template).toBe('{extracted}')
  })

  it('includes run_workflow node with sane chaining defaults', () => {
    const node = createDefaultNode('run_workflow', 260, 180)
    expect(node.type).toBe('run_workflow')
    expect(node.pass_vars).toBe('*')
    expect(node.wait_completion).toBe(true)
  })
})
