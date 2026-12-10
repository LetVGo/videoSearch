import { defineStore } from 'pinia'
import { ref } from 'vue'
import { fetchJson, subscribeJobEventsSse } from '@/request/client'
import type { CollectionJobDto, ConnectorsRuntimeStatus, JobSseEvent } from '@/types/api'

export const useJobStore = defineStore('jobStore', () => {
  const dialogVisible = ref(false)
  const submitting = ref(false)
  const activeJobId = ref<string | null>(null)
  const jobRunning = ref(false)
  const sseEvents = ref<JobSseEvent[]>([])
  const recentJobs = ref<CollectionJobDto[]>([])
  const connectorsStatus = ref<ConnectorsRuntimeStatus | null>(null)

  let unsubscribeFn: (() => void) | null = null

  async function loadConnectorsStatus() {
    try {
      connectorsStatus.value = await fetchJson<ConnectorsRuntimeStatus>('/api/v1/health/connectors')
    } catch {
      // ignore offline probe error
    }
  }

  async function loadRecentJobs() {
    const res = await fetchJson<{ db_jobs: CollectionJobDto[] }>('/api/v1/jobs')
    recentJobs.value = res.db_jobs || []
  }

  function stopStream() {
    if (unsubscribeFn) {
      unsubscribeFn()
      unsubscribeFn = null
    }
  }

  async function startHuntJob(
    payload: {
      query: string
      source: string
      category: string | null
      limit: number
      max_harvest: number
      min_tier: string
      max_rounds: number
      download_media: boolean
    },
    onFinished?: () => void,
  ) {
    stopStream()
    submitting.value = true
    sseEvents.value = []
    try {
      const res = await fetchJson<{ job_id: string }>('/api/v1/jobs/hunt', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      activeJobId.value = res.job_id
      jobRunning.value = true
      unsubscribeFn = subscribeJobEventsSse(
        res.job_id,
        (ev) => {
          sseEvents.value.push(ev)
        },
        () => {
          jobRunning.value = false
          void loadRecentJobs()
          onFinished?.()
        },
        () => {
          jobRunning.value = false
          void loadRecentJobs()
        },
      )
    } finally {
      submitting.value = false
    }
  }

  async function startUrlIngestJob(
    payload: {
      video_url: string
      category: string | null
      landing_url: string | null
    },
    onFinished?: () => void,
  ) {
    stopStream()
    submitting.value = true
    sseEvents.value = []
    try {
      const res = await fetchJson<{ job_id: string }>('/api/v1/jobs/ingest-url', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      activeJobId.value = res.job_id
      jobRunning.value = true
      unsubscribeFn = subscribeJobEventsSse(
        res.job_id,
        (ev) => {
          sseEvents.value.push(ev)
        },
        () => {
          jobRunning.value = false
          void loadRecentJobs()
          onFinished?.()
        },
        () => {
          jobRunning.value = false
          void loadRecentJobs()
        },
      )
    } finally {
      submitting.value = false
    }
  }

  return {
    dialogVisible,
    submitting,
    activeJobId,
    jobRunning,
    sseEvents,
    recentJobs,
    connectorsStatus,
    loadConnectorsStatus,
    loadRecentJobs,
    startHuntJob,
    startUrlIngestJob,
    stopStream,
  }
})
