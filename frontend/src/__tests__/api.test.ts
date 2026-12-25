import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  clearReadCache,
  createWorkflow,
  getRuntimeStatus,
  listWorkflows,
  updateWorkflow,
} from '../lib/api'

describe('api client caching, deduplication, and timeout handling', () => {
  beforeEach(() => {
    clearReadCache()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('caches /config/runtime-status and /workflows GET responses and clears cache on mutation', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/workflows') && (!init?.method || init.method === 'GET')) {
        return new Response(JSON.stringify([{ id: 'wf_1', name: 'Demo' }]), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.endsWith('/config/runtime-status')) {
        return new Response(JSON.stringify({ rss_mb: 88 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      return new Response(JSON.stringify({ id: 'wf_2', name: 'Created' }), {
        status: 201,
        headers: { 'Content-Type': 'application/json' },
      })
    })
    vi.stubGlobal('fetch', fetchMock)

    // Two sequential reads of /config/runtime-status hit fetch only once (3s micro-cache)
    const r1 = await getRuntimeStatus('tok_a')
    const r2 = await getRuntimeStatus('tok_a')
    expect(r1).toEqual({ rss_mb: 88 })
    expect(r2).toEqual({ rss_mb: 88 })
    expect(fetchMock).toHaveBeenCalledTimes(1)

    // Workflows cached as well
    await listWorkflows('tok_a')
    await listWorkflows('tok_a')
    expect(fetchMock).toHaveBeenCalledTimes(2)

    // Mutation clears short read cache
    await createWorkflow('tok_a', {
      name: 'New',
      account_names: ['*'],
      steps: [{ id: 's1', type: 'wait', enabled: true }],
    })
    await listWorkflows('tok_a')
    expect(fetchMock).toHaveBeenCalledTimes(4)
  })

  it('coalesces concurrent identical GET requests', async () => {
    let resolveFetch!: (val: Response) => void
    const fetchMock = vi.fn().mockImplementation(
      () =>
        new Promise<Response>((resolve) => {
          resolveFetch = resolve
        })
    )
    vi.stubGlobal('fetch', fetchMock)

    const p1 = listWorkflows('tok_concurrent')
    const p2 = listWorkflows('tok_concurrent')
    expect(fetchMock).toHaveBeenCalledTimes(1)

    resolveFetch(
      new Response(JSON.stringify([]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    )
    const [a, b] = await Promise.all([p1, p2])
    expect(a).toEqual([])
    expect(b).toEqual([])
  })

  it('converts aborted timeout fetches into a friendly REQUEST_TIMEOUT error', async () => {
    const abortErr = new Error('The operation was aborted')
    abortErr.name = 'AbortError'
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(abortErr))

    await expect(listWorkflows('tok_timeout')).rejects.toMatchObject({
      code: 'REQUEST_TIMEOUT',
    })
  })

  it('invalidates workflow cache after updateWorkflow mutation', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/workflows/wf_1') && (init?.method === 'PUT' || init?.method === 'PATCH')) {
        return new Response(
          JSON.stringify({ id: 'wf_1', name: 'Demo', enabled: false }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      }
      return new Response(JSON.stringify([{ id: 'wf_1', name: 'Demo', enabled: true }]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' }
      })
    })
    vi.stubGlobal('fetch', fetchMock)

    await listWorkflows('tok_cache')
    await listWorkflows('tok_cache')
    expect(fetchMock).toHaveBeenCalledTimes(1)

    const updated = await updateWorkflow('tok_cache', 'wf_1', { enabled: false })
    expect(updated.enabled).toBe(false)

    await listWorkflows('tok_cache')
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })
})
