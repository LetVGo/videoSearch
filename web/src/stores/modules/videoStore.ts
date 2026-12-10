import { defineStore } from 'pinia'
import { ref } from 'vue'
import { fetchJson } from '@/request/client'
import type {
  AssetHealthReport,
  LibraryStats,
  OriginalAssetItem,
  TableVideoRow,
  VideoDetail,
  VideoSummary,
} from '@/types/api'

export const useVideoStore = defineStore('videoStore', () => {
  const stats = ref<LibraryStats | null>(null)
  const assetHealth = ref<AssetHealthReport | null>(null)
  const videos = ref<VideoSummary[]>([])
  const tableRows = ref<TableVideoRow[]>([])
  const loadingList = ref(false)
  const loadingTable = ref(false)

  // Filter state
  const filterCategory = ref('')
  const filterTier = ref('')
  const filterTraffic = ref('')
  const searchQuery = ref('')

  // Active drawer detail
  const drawerVisible = ref(false)
  const loadingDetail = ref(false)
  const activeDetail = ref<VideoDetail | null>(null)

  // Lightbox preview for authentic original master image
  const lightboxVisible = ref(false)
  const lightboxAsset = ref<OriginalAssetItem | null>(null)

  async function loadStatsAndHealth() {
    const [st, hl] = await Promise.all([
      fetchJson<LibraryStats>('/api/v1/stats'),
      fetchJson<AssetHealthReport>('/api/v1/health/assets'),
    ])
    stats.value = st
    assetHealth.value = hl
  }

  async function loadVideos() {
    loadingList.value = true
    try {
      const params = new URLSearchParams()
      if (filterCategory.value) params.set('category', filterCategory.value)
      if (filterTier.value) params.set('tier', filterTier.value)
      if (filterTraffic.value) params.set('traffic_type', filterTraffic.value)
      if (searchQuery.value.trim()) params.set('q', searchQuery.value.trim())
      const qs = params.toString()
      videos.value = await fetchJson<VideoSummary[]>(`/api/v1/videos${qs ? `?${qs}` : ''}`)
    } finally {
      loadingList.value = false
    }
  }

  async function loadMultiSheetTable() {
    loadingTable.value = true
    try {
      tableRows.value = await fetchJson<TableVideoRow[]>('/api/v1/videos-table')
    } finally {
      loadingTable.value = false
    }
  }

  async function openVideoDetail(videoId: number) {
    drawerVisible.value = true
    loadingDetail.value = true
    try {
      activeDetail.value = await fetchJson<VideoDetail>(`/api/v1/videos/${videoId}`)
    } finally {
      loadingDetail.value = false
    }
  }

  async function toggleAssetAuditStatus(asset: OriginalAssetItem) {
    const nextStatus = asset.audit_status === 'approved' ? 'rejected_non_product' : 'approved'
    const nextReason =
      nextStatus === 'approved' ? '人工核验保留母版原图' : '人工标记剔除非目标商品杂图'
    await fetchJson(`/api/v1/assets/${asset.id}/audit`, {
      method: 'POST',
      body: JSON.stringify({
        audit_status: nextStatus,
        audit_reason: nextReason,
      }),
    })
    asset.audit_status = nextStatus
    asset.audit_reason = nextReason
  }

  async function runAssetSelfHeal() {
    assetHealth.value = await fetchJson<AssetHealthReport>('/api/v1/health/verify-assets', {
      method: 'POST',
    })
  }

  function openOriginalLightbox(asset: OriginalAssetItem) {
    lightboxAsset.value = asset
    lightboxVisible.value = true
  }

  return {
    stats,
    assetHealth,
    videos,
    tableRows,
    loadingList,
    loadingTable,
    filterCategory,
    filterTier,
    filterTraffic,
    searchQuery,
    drawerVisible,
    loadingDetail,
    activeDetail,
    lightboxVisible,
    lightboxAsset,
    loadStatsAndHealth,
    loadVideos,
    loadMultiSheetTable,
    openVideoDetail,
    toggleAssetAuditStatus,
    runAssetSelfHeal,
    openOriginalLightbox,
  }
})
