/**
 * Pure graph ordering, cycle detection, and Bézier geometry utilities
 * extracted from WorkflowCanvasEditor.vue for clarity and unit testability.
 */
import type { WorkflowEdge, WorkflowStep } from '../../lib/api'

export function buildLinearEdges(list: WorkflowStep[]): WorkflowEdge[] {
  const res: WorkflowEdge[] = []
  let prev = 'trigger'
  for (const n of list) {
    res.push({ id: `e_${prev}_${n.id}`, source: prev, target: n.id })
    prev = n.id
  }
  return res
}

export function getOrderedWorkflowNodes(
  nodes: WorkflowStep[],
  edges: WorkflowEdge[]
): WorkflowStep[] {
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const adj = new Map<string, string[]>()
  for (const e of edges) {
    const arr = adj.get(e.source) || []
    arr.push(e.target)
    adj.set(e.source, arr)
  }
  const ordered: WorkflowStep[] = []
  const visited = new Set<string>()
  const queue = [...(adj.get('trigger') || [])]
  while (queue.length > 0) {
    const id = queue.shift()!
    if (visited.has(id)) continue
    visited.add(id)
    const node = byId.get(id)
    if (node) ordered.push(node)
    for (const nextId of adj.get(id) || []) {
      if (!visited.has(nextId)) queue.push(nextId)
    }
  }
  for (const n of nodes) {
    if (!visited.has(n.id)) ordered.push(n)
  }
  return ordered
}

export function wouldEdgeCreateCycle(
  edges: WorkflowEdge[],
  src: string,
  tgt: string
): boolean {
  if (src === tgt) return true
  const adj = new Map<string, string[]>()
  for (const e of edges) {
    const list = adj.get(e.source) || []
    list.push(e.target)
    adj.set(e.source, list)
  }
  const visited = new Set<string>()
  const stack = [tgt]
  while (stack.length) {
    const cur = stack.pop()!
    if (cur === src) return true
    if (visited.has(cur)) continue
    visited.add(cur)
    for (const nxt of adj.get(cur) || []) stack.push(nxt)
  }
  return false
}

export function makeBezierPath(x1: number, y1: number, x2: number, y2: number): string {
  const dx = Math.max(52, Math.abs(x2 - x1) * 0.45)
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
}

export function getBranchPortY(
  box: { y: number; h: number },
  branch?: 'true' | 'false' | null
): number {
  if (branch === 'true') return box.y + Math.round(box.h * 0.3)
  if (branch === 'false') return box.y + Math.round(box.h * 0.72)
  return box.y + box.h / 2
}
