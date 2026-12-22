import { API_BASE } from './api'

export interface WorkflowStatusEvent {
  type: 'workflow_status'
  workflow_id: string
  run_id: string
  state: 'idle' | 'queued' | 'running' | 'finished' | 'cancelled' | string
  queue_position: number
  success?: boolean | null
  total_accounts: number
  success_count: number
  failed_count: number
  started_at?: string | null
  finished_at?: string | null
  duration_ms?: number | null
}

export type WorkflowEventListener = (event: WorkflowStatusEvent) => void
export type WorkflowStreamStatusListener = (connected: boolean) => void

export function createSseParser(onData: (payload: unknown) => void): {
  push: (chunk: string) => void
  reset: () => void
} {
  let buffer = ''
  let dataLines: string[] = []

  const flushEvent = () => {
    if (dataLines.length === 0) return
    const raw = dataLines.join('\n').trim()
    dataLines = []
    if (!raw) return
    try {
      onData(JSON.parse(raw))
    } catch {
      // Ignore malformed SSE payloads cleanly
    }
  }

  return {
    push(chunk: string) {
      buffer += chunk
      let nlIdx = buffer.indexOf('\n')
      while (nlIdx !== -1) {
        let line = buffer.slice(0, nlIdx)
        buffer = buffer.slice(nlIdx + 1)
        if (line.endsWith('\r')) line = line.slice(0, -1)
        if (line === '') {
          flushEvent()
        } else if (line.startsWith(':')) {
          // Keep-alive comment
        } else if (line.startsWith('data:')) {
          const val = line.slice(5)
          dataLines.push(val.startsWith(' ') ? val.slice(1) : val)
        }
        nlIdx = buffer.indexOf('\n')
      }
    },
    reset() {
      buffer = ''
      dataLines = []
    },
  }
}

// Singleton connection per browser tab so Layout + Tasks share ONE SSE stream
const eventListeners = new Set<WorkflowEventListener>()
const statusListeners = new Set<WorkflowStreamStatusListener>()
let activeToken = ''
let activeAbort: AbortController | null = null
let reconnectTimer: ReturnType<typeof setTimeout> | null = null
let reconnectDelayMs = 2000
let isConnected = false
let visibilityBound = false

const setConnected = (next: boolean) => {
  if (isConnected === next) return
  isConnected = next
  for (const listener of statusListeners) {
    try {
      listener(next)
    } catch {}
  }
}

const clearReconnect = () => {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
}

const stopStream = () => {
  clearReconnect()
  if (activeAbort) {
    try {
      activeAbort.abort()
    } catch {}
    activeAbort = null
  }
  setConnected(false)
}

const scheduleReconnect = () => {
  if (eventListeners.size === 0 || !activeToken) return
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
  clearReconnect()
  const delay = reconnectDelayMs
  reconnectDelayMs = Math.min(reconnectDelayMs * 2, 30_000)
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null
    startStream()
  }, delay)
}

const startStream = async () => {
  if (eventListeners.size === 0 || !activeToken) return
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
  if (typeof fetch !== 'function') return
  if (activeAbort) return

  const controller = new AbortController()
  activeAbort = controller
  const parser = createSseParser((raw) => {
    if (!raw || typeof raw !== 'object') return
    const evt = raw as Partial<WorkflowStatusEvent>
    if (evt.type !== 'workflow_status' || !evt.workflow_id) return
    const normalized = evt as WorkflowStatusEvent
    for (const listener of eventListeners) {
      try {
        listener(normalized)
      } catch {}
    }
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('tg-workflow-event', { detail: normalized }))
    }
  })

  try {
    const res = await fetch(`${API_BASE}/events/workflows`, {
      method: 'GET',
      headers: {
        Authorization: `Bearer ${activeToken}`,
        Accept: 'text/event-stream',
      },
      cache: 'no-store',
      signal: controller.signal,
    })
    if (!res.ok || !res.body) {
      throw new Error(`SSE HTTP ${res.status}`)
    }
    reconnectDelayMs = 2000
    setConnected(true)
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      if (value) {
        parser.push(decoder.decode(value, { stream: true }))
      }
    }
    parser.push(decoder.decode())
  } catch (err: any) {
    if (err?.name === 'AbortError') {
      return
    }
  } finally {
    if (activeAbort === controller) {
      activeAbort = null
      setConnected(false)
      if (!controller.signal.aborted) {
        scheduleReconnect()
      }
    }
  }
}

const onVisibilityChange = () => {
  if (typeof document === 'undefined') return
  if (document.visibilityState === 'hidden') {
    stopStream()
  } else if (eventListeners.size > 0 && activeToken) {
    reconnectDelayMs = 2000
    startStream()
  }
}

export function subscribeWorkflowEvents(
  token: string,
  onEvent: WorkflowEventListener,
  onStatusChange?: WorkflowStreamStatusListener,
): () => void {
  if (!token) return () => {}
  if (activeToken && activeToken !== token) {
    stopStream()
  }
  activeToken = token
  eventListeners.add(onEvent)
  if (onStatusChange) {
    statusListeners.add(onStatusChange)
    onStatusChange(isConnected)
  }
  if (!visibilityBound && typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisibilityChange)
    visibilityBound = true
  }
  startStream()

  return () => {
    eventListeners.delete(onEvent)
    if (onStatusChange) {
      statusListeners.delete(onStatusChange)
    }
    if (eventListeners.size === 0) {
      stopStream()
      activeToken = ''
      if (visibilityBound && typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', onVisibilityChange)
        visibilityBound = false
      }
    }
  }
}
