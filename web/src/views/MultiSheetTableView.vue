<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Download, TopRight, VideoPlay } from '@element-plus/icons-vue'
import { useVideoStore } from '@/stores/modules/videoStore'
import {
  CATEGORY_OPTIONS,
  PLATFORM_LABEL_MAP,
  SLOT_LABEL_MAP,
  formatCompactNumber,
} from '@/constants/labels'

const videoStore = useVideoStore()
const activeSheet = ref('')
const videoEls = new Map<number, HTMLVideoElement>()

const filteredRows = computed(() => {
  if (!activeSheet.value) return videoStore.tableRows
  return videoStore.tableRows.filter((r) => r.category === activeSheet.value)
})

function setVideoRef(id: number, el: unknown) {
  if (el instanceof HTMLVideoElement) {
    videoEls.set(id, el)
  } else {
    videoEls.delete(id)
  }
}

function seekRowVideo(rowId: number, sec: number) {
  const v = videoEls.get(rowId)
  if (v) {
    v.currentTime = sec
    void v.play()
  } else {
    void videoStore.openVideoDetail(rowId)
  }
}

onMounted(() => {
  void videoStore.loadMultiSheetTable()
})
</script>

<template>
  <div class="vs-table-page">
    <header class="vs-table-page__header">
      <div>
        <h1 class="vs-table-page__title">结构化多维爆款总表</h1>
        <p class="vs-table-page__sub">
          行内直接播放本地 MP4 · 点击逐秒分镜联动跳转画面 · 100% 原始无损商品三视图与 App Store 官方资产对照
        </p>
      </div>

      <a
        :href="
          activeSheet
            ? `/api/v1/exports/excel?category=${encodeURIComponent(activeSheet)}`
            : '/api/v1/exports/excel'
        "
        class="vs-pill-btn vs-pill-btn--brand"
        style="text-decoration: none"
      >
        <el-icon><Download /></el-icon>
        <span>下载嵌图 Excel 报表 (.xlsx)</span>
      </a>
    </header>

    <div class="vs-sheet-tabs">
      <button
        v-for="cat in CATEGORY_OPTIONS"
        :key="cat.value"
        type="button"
        class="vs-pill-btn"
        :class="{ 'vs-pill-btn--active': activeSheet === cat.value }"
        @click="activeSheet = cat.value"
      >
        {{ cat.label }}
      </button>
    </div>

    <div class="vs-table-wrap">
      <el-skeleton v-if="videoStore.loadingTable" :rows="8" animated />

      <table v-else class="vs-grid-table">
        <thead>
          <tr>
            <th style="width: 96px">爆款评级</th>
            <th style="width: 248px">视频预览 & 标题</th>
            <th style="width: 128px">互动 / 投流指标</th>
            <th>爆款脚本公式 & 点击跳转分镜</th>
            <th style="width: 170px">锁定真实商品 / App</th>
            <th style="width: 230px">母版三视图 / 官方原图</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in filteredRows" :key="row.id">
            <td>
              <div class="vs-col-tier">
                <span class="vs-tier-badge" :class="`vs-tier-badge--${row.tier}`">
                  {{ row.tier }} · {{ row.score.toFixed(1) }}
                </span>
                <span class="vs-traffic-label">
                  {{ row.traffic_type === 'paid_ad' ? '商业投流' : '自然爆款' }}
                </span>
              </div>
            </td>

            <td>
              <div class="vs-col-media">
                <video
                  v-if="row.video_stream_url"
                  :ref="(el) => setVideoRef(row.id, el)"
                  :src="row.video_stream_url"
                  :poster="row.poster_url ?? undefined"
                  controls
                  playsinline
                  preload="metadata"
                  class="vs-inline-video"
                />
                <img
                  v-else-if="row.poster_url"
                  :src="row.poster_url"
                  :alt="row.title"
                  class="vs-inline-poster"
                  @click="videoStore.openVideoDetail(row.id)"
                />

                <button
                  type="button"
                  class="vs-title-link"
                  @click="videoStore.openVideoDetail(row.id)"
                >
                  {{ row.title }}
                </button>
                <div class="vs-meta-line">
                  <span>{{ PLATFORM_LABEL_MAP[row.platform] || row.platform }}</span>
                  <span v-if="row.duration_sec">· {{ row.duration_sec.toFixed(1) }}s</span>
                  <a :href="row.source_url" target="_blank" rel="noopener noreferrer">原链接 ↗</a>
                </div>
              </div>
            </td>

            <td>
              <div class="vs-col-metrics">
                <div v-if="row.views">播放：{{ formatCompactNumber(row.views) }}</div>
                <div v-if="row.likes">点赞：{{ formatCompactNumber(row.likes) }}</div>
                <div v-if="row.favorites">收藏：{{ formatCompactNumber(row.favorites) }}</div>
                <div v-if="row.active_ad_days">在投：{{ row.active_ad_days }} 天</div>
                <div v-if="row.impressions_range">曝光：{{ row.impressions_range }}</div>
                <div v-if="row.avg_shot_len_sec">ASL：{{ row.avg_shot_len_sec }}s/镜</div>
              </div>
            </td>

            <td>
              <div class="vs-col-formula">
                <div v-if="row.viral_formula" class="vs-col-formula__banner">
                  {{ row.viral_formula }}
                </div>
                <div class="vs-col-formula__segs">
                  <button
                    v-for="(seg, sIdx) in row.segment_items"
                    :key="sIdx"
                    type="button"
                    class="vs-seg-chip"
                    @click="seekRowVideo(row.id, seg.start_sec)"
                  >
                    <el-icon><VideoPlay /></el-icon>
                    <span>{{ seg.text }}</span>
                  </button>
                </div>
              </div>
            </td>

            <td>
              <div v-if="row.entity_name" class="vs-col-entity">
                <strong>{{ row.entity_name }}</strong>
                <span v-if="row.entity_brand">{{ row.entity_brand }}</span>
                <a
                  v-if="row.entity_url"
                  :href="row.entity_url"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  官网/商店 <el-icon><TopRight /></el-icon>
                </a>
              </div>
              <span v-else class="vs-muted">-</span>
            </td>

            <td>
              <div class="vs-thumb-strip">
                <button
                  v-for="(th, tIdx) in row.thumbs"
                  :key="tIdx"
                  type="button"
                  class="vs-mini-thumb"
                  @click="videoStore.openVideoDetail(row.id)"
                >
                  <img :src="th.url" :alt="th.slot" loading="lazy" />
                  <span>{{ SLOT_LABEL_MAP[th.slot] || th.slot }}</span>
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-table-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: 22px 26px 0;
  overflow: hidden;

  &__header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    padding-bottom: 14px;
  }

  &__title {
    margin: 0;
    font-size: 21px;
    font-weight: 700;
    color: $vs-text-primary;
  }

  &__sub {
    margin: 4px 0 0;
    font-size: 13px;
    color: $vs-text-secondary;
  }
}

.vs-sheet-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding-bottom: 14px;
  border-bottom: 1px solid $vs-border;
}

.vs-table-wrap {
  flex: 1;
  overflow: auto;
  padding: 12px 0 28px;
}

.vs-grid-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 13px;

  th {
    position: sticky;
    top: 0;
    z-index: 2;
    background-color: $vs-subtle-bg;
    color: $vs-text-secondary;
    font-weight: 600;
    font-size: 12px;
    text-align: left;
    padding: 11px 12px;
    border-bottom: 1px solid $vs-border;

    &:first-child {
      border-top-left-radius: 12px;
      border-bottom-left-radius: 12px;
    }
    &:last-child {
      border-top-right-radius: 12px;
      border-bottom-right-radius: 12px;
    }
  }

  td {
    vertical-align: top;
    padding: 14px 12px;
    border-bottom: 1px solid $vs-border;
  }
}

.vs-col-tier {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

.vs-traffic-label {
  font-size: 11px;
  color: $vs-text-muted;
}

.vs-col-media {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.vs-inline-video {
  width: 224px;
  height: 132px;
  border-radius: 12px;
  background: #0f142a;
  object-fit: contain;
}

.vs-inline-poster {
  width: 224px;
  height: 126px;
  border-radius: 12px;
  object-fit: cover;
  border: 1px solid $vs-border;
  cursor: pointer;
}

.vs-title-link {
  border: none;
  background: transparent;
  padding: 0;
  text-align: left;
  font-size: 13px;
  font-weight: 600;
  color: $vs-text-primary;
  line-height: 1.4;
  cursor: pointer;
  transition: color 0.18s ease;
}

@media (hover: hover) and (pointer: fine) {
  .vs-title-link:hover {
    color: $vs-primary;
  }
}

.vs-meta-line {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: $vs-text-muted;

  a {
    color: $vs-primary;
    text-decoration: none;
  }
}

.vs-col-metrics {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: $vs-text-secondary;
}

.vs-col-formula {
  display: flex;
  flex-direction: column;
  gap: 8px;

  &__banner {
    font-size: 12px;
    font-weight: 600;
    color: $vs-primary;
    background: $vs-primary-soft;
    padding: 7px 10px;
    border-radius: 10px;
    line-height: 1.45;
  }

  &__segs {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
}

.vs-seg-chip {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  border: 1px solid transparent;
  background: $vs-card-bg;
  border-radius: 8px;
  padding: 5px 8px;
  text-align: left;
  font-size: 12px;
  color: $vs-text-secondary;
  cursor: pointer;
  line-height: 1.4;
  transition: border-color 0.18s ease, color 0.18s ease;
}

@media (hover: hover) and (pointer: fine) {
  .vs-seg-chip:hover {
    border-color: $vs-primary;
    color: $vs-text-primary;
  }
}

.vs-col-entity {
  display: flex;
  flex-direction: column;
  gap: 4px;

  strong {
    font-size: 13px;
    color: $vs-text-primary;
  }

  span {
    font-size: 12px;
    color: $vs-text-secondary;
  }

  a {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    font-size: 12px;
    color: $vs-primary;
    text-decoration: none;
  }
}

.vs-thumb-strip {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}

.vs-mini-thumb {
  border: 1px solid $vs-border;
  background: #ffffff;
  border-radius: 10px;
  padding: 6px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  transition: border-color 0.18s ease;

  img {
    width: 100%;
    height: 64px;
    object-fit: contain;
  }

  span {
    font-size: 10px;
    color: $vs-text-secondary;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 100%;
  }
}

@media (hover: hover) and (pointer: fine) {
  .vs-mini-thumb:hover {
    border-color: $vs-primary;
  }
}

.vs-muted {
  color: $vs-text-muted;
}
</style>
