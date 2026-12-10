import type { JobSseEvent } from '@/types/api'

export async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const headers: HeadersInit = {
    Accept: 'application/json',
    ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
    ...(init?.headers ?? {}),
  }
  const resp = await fetch(url, { ...init, headers })
  if (!resp.ok) {
    let errText = `HTTP ${resp.status}`
    try {
      const data = (await resp.json()) as { detail?: string }
      if (data?.detail) errText = data.detail
    } catch {
      // ignore non-json body
    }
    throw new Error(errText)
  }
  return (await resp.json()) as T
}

export function subscribeJobEventsSse(
  jobId: string,
  onEvent: (ev: JobSseEvent) => void,
  onComplete?: () => void,
  onError?: (err: string) => void,
): () => void {
  const es = new EventSource(`/api/v1/jobs/${encodeURIComponent(jobId)}/events`)
  const eventNames = [
    'job_created',
    'hunter_discovery',
    'viral_gate',
    'media_download',
    'asr_ocr_qr',
    'entity_grounding',
    'progress',
    'job_completed',
    'job_failed',
  ]

  const handlePayload = (raw: MessageEvent<string>) => {
    try {
      const parsed = JSON.parse(raw.data) as JobSseEvent
      onEvent(parsed)
      if (parsed.event === 'job_completed') {
        es.close()
        onComplete?.()
      } else if (parsed.event === 'job_failed') {
        es.close()
        onError?.(parsed.message || '任务执行失败')
      }
    } catch {
      // ignore malformed frame
    }
  }

  for (const name of eventNames) {
    es.addEventListener(name, handlePayload as EventListener)
  }
  es.onmessage = handlePayload

  es.onerror = () => {
    es.close()
  }

  return () => {
    es.close()
  }
}
