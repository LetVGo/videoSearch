<script setup lang="ts">
import { onMounted } from 'vue'
import { Download, Search, VideoPlay } from '@element-plus/icons-vue'
import { useVideoStore } from '@/stores/modules/videoStore'
import { useJobStore } from '@/stores/modules/jobStore'
import CardWallSkeleton from '@/components/CardWallSkeleton.vue'
import {
  CATEGORY_LABEL_MAP,
  CATEGORY_OPTIONS,
  PLATFORM_LABEL_MAP,
  formatCompactNumber,
} from '@/constants/labels'

const videoStore = useVideoStore()
const jobStore = useJobStore()

const tierFilters = [
  { value: '', label: '全部评级' },
  { value: 'S', label: 'S 级超爆' },
  { value: 'A', label: 'A 级强爆' },
  { value: 'B', label: 'B 级潜力' },
]

function selectCategory(cat: string) {
  videoStore.filterCategory = cat
  void videoStore.loadVideos()
}

function selectTier(tier: string) {
  videoStore.filterTier = tier
  void videoStore.loadVideos()
}

onMounted(() => {
  void videoStore.loadVideos()
})
</script>

<template>
  <div class="vs-page">
    <header class="vs-page__header">
      <div class="vs-page__title-group">
        <h1 class="vs-page__title">爆款视频灵感广场</h1>
        <p class="vs-page__subtitle">
          双轨归一化爆款评分 · 反盲猜锁定真实商品/App · 100% 未抠图官方母版原图与多模态拆解
        </p>
      </div>

      <div class="vs-page__actions">
        <div class="vs-search-box">
          <el-input
            v-model="videoStore.searchQuery"
            placeholder="全文检索标题 / 口播台词 / 商品型号 / 爆款公式..."
            clearable
            style="width: 320px"
            @keyup.enter="videoStore.loadVideos()"
            @clear="videoStore.loadVideos()"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
        </div>

        <a
          :href="
            videoStore.filterCategory
              ? `/api/v1/exports/excel?category=${encodeURIComponent(videoStore.filterCategory)}`
              : '/api/v1/exports/excel'
          "
          class="vs-pill-btn"
          style="text-decoration: none"
        >
          <el-icon><Download /></el-icon>
          <span>导出分表 Excel</span>
        </a>
      </div>
    </header>

    <div class="vs-filter-bar">
      <div class="vs-filter-bar__pills">
        <button
          v-for="cat in CATEGORY_OPTIONS"
          :key="cat.value"
          type="button"
          class="vs-pill-btn"
          :class="{ 'vs-pill-btn--active': videoStore.filterCategory === cat.value }"
          @click="selectCategory(cat.value)"
        >
          {{ cat.label }}
        </button>
      </div>

      <div class="vs-filter-bar__right">
        <button
          v-for="tf in tierFilters"
          :key="tf.value"
          type="button"
          class="vs-pill-btn"
          :class="{ 'vs-pill-btn--active': videoStore.filterTier === tf.value }"
          style="height: 32px; padding: 0 12px; font-size: 12px"
          @click="selectTier(tf.value)"
        >
          {{ tf.label }}
        </button>

        <el-select
          v-model="videoStore.filterTraffic"
          placeholder="流量类型"
          clearable
          style="width: 132px"
          @change="videoStore.loadVideos()"
        >
          <el-option label="自然爆款" value="organic_viral" />
          <el-option label="商业投流" value="paid_ad" />
        </el-select>
      </div>
    </div>

    <div class="vs-page__scroll">
      <CardWallSkeleton v-if="videoStore.loadingList" :count="6" />

      <div v-else-if="videoStore.videos.length === 0" class="vs-empty-state">
        <h3>当前筛选条件下暂无爆款样本</h3>
        <p>可切换赛道筛选条件，或立即发起一轮新的关键词漏斗采集。</p>
        <button
          type="button"
          class="vs-pill-btn vs-pill-btn--brand"
          @click="jobStore.dialogVisible = true"
        >
          发起爆款采集
        </button>
      </div>

      <div v-else class="vs-card-grid">
        <article
          v-for="item in videoStore.videos"
          :key="item.id"
          class="vs-video-card"
          tabindex="0"
          @click="videoStore.openVideoDetail(item.id)"
          @keyup.enter="videoStore.openVideoDetail(item.id)"
        >
          <div class="vs-video-card__cover">
            <img
              v-if="item.thumb_media_url"
              :src="item.thumb_media_url"
              :alt="item.title"
              loading="lazy"
            />
            <div v-else class="vs-video-card__placeholder">
              <span>{{ PLATFORM_LABEL_MAP[item.platform] || item.platform }}</span>
            </div>

            <div class="vs-video-card__top-badges">
              <span class="vs-tier-badge" :class="`vs-tier-badge--${item.viral_tier}`">
                {{ item.viral_tier }}级 · {{ item.viral_score.toFixed(1) }}
              </span>
              <span class="vs-cover-pill">
                {{ PLATFORM_LABEL_MAP[item.platform] || item.platform }}
              </span>
            </div>

            <div class="vs-video-card__bottom-badges">
              <span v-if="item.has_local_video" class="vs-play-pill">
                <el-icon><VideoPlay /></el-icon>
                本地高清 MP4
              </span>
              <span v-if="item.duration_sec" class="vs-cover-pill">
                {{ item.duration_sec.toFixed(1) }}s
              </span>
            </div>
          </div>

          <div class="vs-video-card__body">
            <div class="vs-video-card__cats">
              <span class="vs-cat-tag">
                {{ CATEGORY_LABEL_MAP[item.vertical_category] || item.vertical_category }}
              </span>
              <span v-if="item.traffic_type === 'paid_ad'" class="vs-cat-tag vs-cat-tag--ad">
                投流买量{{ item.active_ad_days ? ` · 在投${item.active_ad_days}天` : '' }}
              </span>
            </div>

            <h3 class="vs-video-card__title">{{ item.title }}</h3>

            <div v-if="item.entity" class="vs-entity-pill">
              <span class="vs-entity-pill__dot" />
              <span class="vs-entity-pill__text">
                {{ item.entity.kind === 'physical_product' ? '实物三视图原图' : 'App官方资产' }}：
                <strong>{{ item.entity.name }}</strong>
              </span>
            </div>

            <p v-if="item.viral_formula" class="vs-video-card__formula">
              {{ item.viral_formula }}
            </p>

            <div class="vs-video-card__footer">
              <span>
                播放 {{ formatCompactNumber(item.views) }} · 赞 {{ formatCompactNumber(item.likes) }}
              </span>
              <span v-if="item.avg_shot_len_sec">ASL {{ item.avg_shot_len_sec }}s</span>
            </div>
          </div>
        </article>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-page {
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
    flex-wrap: wrap;
    padding-bottom: 14px;
  }

  &__title {
    margin: 0;
    font-size: 21px;
    font-weight: 700;
    color: $vs-text-primary;
  }

  &__subtitle {
    margin: 4px 0 0;
    font-size: 13px;
    color: $vs-text-secondary;
  }

  &__actions {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  &__scroll {
    flex: 1;
    overflow-y: auto;
    padding-bottom: 28px;
    padding-right: 4px;
  }
}

.vs-filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding-bottom: 16px;
  border-bottom: 1px solid $vs-border;
  margin-bottom: 18px;

  &__pills,
  &__right {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }
}

.vs-card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(304px, 1fr));
  gap: 18px;
}

.vs-video-card {
  border-radius: $vs-radius-card;
  border: 1px solid $vs-border;
  background-color: #ffffff;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  cursor: pointer;
  transition: border-color 0.18s ease, box-shadow 0.18s ease;

  &__cover {
    position: relative;
    height: 182px;
    background-color: $vs-subtle-bg;
    overflow: hidden;

    img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }
  }

  &__placeholder {
    width: 100%;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    color: $vs-text-muted;
    font-weight: 600;
    font-size: 14px;
  }

  &__top-badges {
    position: absolute;
    top: 10px;
    left: 10px;
    right: 10px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }

  &__bottom-badges {
    position: absolute;
    bottom: 10px;
    left: 10px;
    right: 10px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }

  &__body {
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 9px;
    flex: 1;
  }

  &__cats {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }

  &__title {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    color: $vs-text-primary;
    line-height: 1.42;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }

  &__formula {
    margin: 0;
    font-size: 12px;
    color: $vs-text-secondary;
    line-height: 1.5;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }

  &__footer {
    margin-top: auto;
    padding-top: 8px;
    border-top: 1px solid $vs-subtle-bg;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 12px;
    color: $vs-text-muted;
  }
}

@media (hover: hover) and (pointer: fine) {
  .vs-video-card:hover {
    border-color: $vs-primary;
    box-shadow: $vs-shadow-card-hover;
  }
}

.vs-cover-pill {
  padding: 3px 9px;
  border-radius: 999px;
  background: rgba(15, 20, 42, 0.68);
  color: #ffffff;
  font-size: 11px;
  font-weight: 500;
}

.vs-play-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-radius: 999px;
  background: rgba(68, 62, 247, 0.9);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
}

.vs-cat-tag {
  font-size: 11px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  background: $vs-subtle-bg;
  color: $vs-text-secondary;

  &--ad {
    background: #fff4ed;
    color: #c4320a;
  }
}

.vs-entity-pill {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 10px;
  background: $vs-primary-soft;
  color: $vs-primary;
  font-size: 12px;

  &__dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: $vs-primary;
    flex-shrink: 0;
  }

  &__text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.vs-empty-state {
  padding: 64px 20px;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;

  h3 {
    margin: 0;
    font-size: 16px;
    color: $vs-text-primary;
  }

  p {
    margin: 0 0 8px;
    font-size: 13px;
    color: $vs-text-secondary;
  }
}
</style>
