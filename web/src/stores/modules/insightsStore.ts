import { defineStore } from 'pinia'
import { ref } from 'vue'
import { fetchJson } from '@/request/client'
import type { InsightsReport, WatchRadarItem } from '@/types/api'

export const useInsightsStore = defineStore('insightsStore', () => {
  const loading = ref(false)
  const refreshingWatch = ref(false)
  const selectedCategory = ref('')
  const minTier = ref('C')
  const report = ref<InsightsReport | null>(null)
  const watchRows = ref<WatchRadarItem[]>([])

  async function loadInsights() {
    loading.value = true
    try {
      const params = new URLSearchParams()
      if (selectedCategory.value) params.set('category', selectedCategory.value)
      if (minTier.value) params.set('min_tier', minTier.value)
      const qs = params.toString()
      report.value = await fetchJson<InsightsReport>(
        `/api/v1/insights/synthesize${qs ? `?${qs}` : ''}`,
      )
    } finally {
      loading.value = false
    }
  }

  async function refreshWatchRadar() {
    refreshingWatch.value = true
    try {
      const res = await fetchJson<{ items: WatchRadarItem[] }>('/api/v1/watch/refresh', {
        method: 'POST',
      })
      watchRows.value = res.items || []
    } finally {
      refreshingWatch.value = false
    }
  }

  return {
    loading,
    refreshingWatch,
    selectedCategory,
    minTier,
    report,
    watchRows,
    loadInsights,
    refreshWatchRadar,
  }
})
