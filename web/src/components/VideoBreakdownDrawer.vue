<script setup lang="ts">
import { computed, ref } from 'vue'
import { FolderOpened, Microphone, TopRight, VideoPlay } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useVideoStore } from '@/stores/modules/videoStore'
import { fetchJson } from '@/request/client'
import EntityOriginalGallery from './EntityOriginalGallery.vue'
import {
  CATEGORY_LABEL_MAP,
  PLATFORM_LABEL_MAP,
  formatCompactNumber,
} from '@/constants/labels'

const videoStore = useVideoStore()
const playerRef = ref<HTMLVideoElement | null>(null)
const runningAsr = ref(false)
const exportingKit = ref(false)

const detail = computed(() => videoStore.activeDetail)
const keyframes = computed(() =>
  (detail.value?.video_assets || []).filter((a) => a.asset_type === 'video_keyframe'),
)

function seekVideoTo(sec: number) {
  if (!playerRef.value) return
  playerRef.value.currentTime = sec
  void playerRef.value.play()
}

async function handleRunTranscribe() {
  if (!detail.value) return
  runningAsr.value = true
  try {
    await fetchJson(`/api/v1/videos/${detail.value.id}/transcribe`, { method: 'POST' })
    await videoStore.openVideoDetail(detail.value.id)
    ElMessage.success('已完成 SenseVoice 语音转写 + RapidOCR + 二维码扫描')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '转写失败')
  } finally {
    runningAsr.value = false
  }
}

async function handleExportRemakeKit() {
  if (!detail.value) return
  exportingKit.value = true
  try {
    const res = await fetchJson<{ kit_dir: string }>(
      `/api/v1/videos/${detail.value.id}/remake-kit`,
      { method: 'POST' },
    )
    ElMessage.success(`二创复刻资产包已导出至：${res.kit_dir}`)
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '导出失败')
  } finally {
    exportingKit.value = false
  }
}
</script>

<template>
  <el-drawer
    v-model="videoStore.drawerVisible"
    size="780px"
    append-to-body
    :title="detail ? `${detail.title}` : '爆款深度拆解与母版原图'"
  >
    <div v-if="videoStore.loadingDetail" class="vs-drawer-loading">
      <el-skeleton :rows="10" animated />
    </div>

    <div v-else-if="detail" class="vs-drawer-body">
      <!-- Top Header Tags & Actions -->
      <div class="vs-drawer-toolbar">
        <div class="vs-drawer-toolbar__badges">
          <span v-if="detail.viral" class="vs-tier-badge" :class="`vs-tier-badge--${detail.viral.tier}`">
            {{ detail.viral.tier }}级 · {{ detail.viral.score.toFixed(1) }}分
          </span>
          <span class="vs-chip">{{ PLATFORM_LABEL_MAP[detail.platform] || detail.platform }}</span>
          <span class="vs-chip">
            {{ CATEGORY_LABEL_MAP[detail.vertical_category] || detail.vertical_category }}
          </span>
          <span class="vs-chip">
            {{ detail.traffic_type === 'paid_ad' ? '商业买量投流' : '自然爆款内容' }}
          </span>
        </div>

        <div class="vs-drawer-toolbar__btns">
          <button
            v-if="detail.video_stream_url"
            type="button"
            class="vs-pill-btn"
            :disabled="runningAsr"
            @click="handleRunTranscribe"
          >
            <el-icon><Microphone /></el-icon>
            <span>{{ runningAsr ? '识别中...' : 'ASR + OCR 重扫' }}</span>
          </button>
          <button
            type="button"
            class="vs-pill-btn vs-pill-btn--brand"
            :disabled="exportingKit"
            @click="handleExportRemakeKit"
          >
            <el-icon><FolderOpened /></el-icon>
            <span>导出二创复刻包</span>
          </button>
          <a
            :href="detail.source_url"
            target="_blank"
            rel="noopener noreferrer"
            class="vs-pill-btn"
            style="text-decoration: none"
          >
            <span>原视频</span>
            <el-icon><TopRight /></el-icon>
          </a>
        </div>
      </div>

      <!-- Video Player + Quantitative Pacing DNA -->
      <div class="vs-media-split">
        <div class="vs-player-box">
          <video
            v-if="detail.video_stream_url"
            ref="playerRef"
            :src="detail.video_stream_url"
            controls
            playsinline
            preload="metadata"
            class="vs-player-box__video"
          />
          <div v-else class="vs-player-box__empty">
            <span>当前条目为仅元数据记录（未缓存本地 MP4）</span>
            <a :href="detail.source_url" target="_blank" rel="noopener noreferrer">
              前往源平台观看 ↗
            </a>
          </div>
        </div>

        <div class="vs-pacing-panel">
          <div class="vs-pacing-panel__title">量化节奏与互动指标</div>
          <div class="vs-kpi-mini-grid">
            <div class="vs-kpi-mini">
              <span>总时长</span>
              <strong>{{ detail.duration_sec ? `${detail.duration_sec.toFixed(1)}s` : '-' }}</strong>
            </div>
            <div class="vs-kpi-mini">
              <span>前3秒切镜</span>
              <strong>{{ detail.pacing.cuts_first_3s ?? '-' }} 次</strong>
            </div>
            <div class="vs-kpi-mini">
              <span>平均镜长 ASL</span>
              <strong>{{ detail.pacing.avg_shot_len_sec ? `${detail.pacing.avg_shot_len_sec}s` : '-' }}</strong>
            </div>
            <div class="vs-kpi-mini">
              <span>实测语速</span>
              <strong>{{ detail.pacing.speech_wpm ? `${detail.pacing.speech_wpm} WPM` : '-' }}</strong>
            </div>
            <div class="vs-kpi-mini">
              <span>播放/曝光</span>
              <strong>{{ detail.metrics.impressions_range || formatCompactNumber(detail.metrics.views) }}</strong>
            </div>
            <div class="vs-kpi-mini">
              <span>点赞 / 收藏</span>
              <strong>{{ formatCompactNumber(detail.metrics.likes) }} / {{ formatCompactNumber(detail.metrics.favorites) }}</strong>
            </div>
          </div>

          <div v-if="detail.viral?.reasons?.length" class="vs-reasons">
            <span v-for="(r, idx) in detail.viral.reasons" :key="idx" class="vs-reasons__tag">
              ✓ {{ r }}
            </span>
          </div>
        </div>
      </div>

      <!-- Grounded Authentic Original Master Gallery (No Cutout) -->
      <EntityOriginalGallery v-if="detail.entity" :entity="detail.entity" />

      <!-- Viral Formula & Multimodal Breakdown -->
      <section v-if="detail.analysis" class="vs-section-card">
        <div class="vs-section-card__head">
          <h4>爆款脚本公式与前 3 秒钩子</h4>
          <span class="vs-model-tag">{{ detail.analysis.model_name }}</span>
        </div>

        <div class="vs-formula-banner">
          {{ detail.analysis.viral_formula }}
        </div>

        <div class="vs-analysis-grid">
          <div class="vs-analysis-item">
            <span class="vs-analysis-item__label">前 3 秒注意力钩子 ({{ detail.analysis.hook_type }})</span>
            <p>{{ detail.analysis.hook_first_3s_desc }}</p>
          </div>
          <div class="vs-analysis-item">
            <span class="vs-analysis-item__label">核心利益主张 & 实证机制</span>
            <p>{{ detail.analysis.value_proposition }} · {{ detail.analysis.proof_mechanism }}</p>
          </div>
        </div>

        <div v-if="detail.analysis.transcript_full_text" class="vs-transcript-box">
          <div class="vs-transcript-box__label">实测口播全文 (SenseVoice / 原生字幕)</div>
          <p>{{ detail.analysis.transcript_full_text }}</p>
        </div>

        <div v-if="detail.analysis.ocr_highlights_text" class="vs-transcript-box">
          <div class="vs-transcript-box__label">画面关键帧花字/型号词 (RapidOCR)</div>
          <p>{{ detail.analysis.ocr_highlights_text }}</p>
        </div>
      </section>

      <!-- Click-to-Seek Segment Timeline -->
      <section v-if="detail.segments.length" class="vs-section-card">
        <div class="vs-section-card__head">
          <h4>逐秒分镜结构拆解（点击时间轴联动跳转播放）</h4>
        </div>
        <div class="vs-segment-list">
          <button
            v-for="seg in detail.segments"
            :key="seg.seq"
            type="button"
            class="vs-segment-row"
            @click="seekVideoTo(seg.start_sec)"
          >
            <span class="vs-segment-row__time">
              <el-icon><VideoPlay /></el-icon>
              {{ seg.start_sec.toFixed(1) }}s - {{ seg.end_sec.toFixed(1) }}s
            </span>
            <span class="vs-segment-row__role">{{ seg.role }}</span>
            <div class="vs-segment-row__content">
              <div class="vs-segment-row__vis">{{ seg.visual_description }}</div>
              <div v-if="seg.dialogue_or_caption" class="vs-segment-row__cap">
                「{{ seg.dialogue_or_caption }}」
              </div>
            </div>
          </button>
        </div>
      </section>

      <!-- Video Keyframes -->
      <section v-if="keyframes.length" class="vs-section-card">
        <div class="vs-section-card__head">
          <h4>FFmpeg 高清视频关键帧 ({{ keyframes.length }})</h4>
        </div>
        <div class="vs-kf-strip">
          <div
            v-for="kf in keyframes"
            :key="kf.id"
            class="vs-kf-item"
            @click="videoStore.openOriginalLightbox(kf)"
          >
            <img v-if="kf.media_url" :src="kf.media_url" :alt="kf.asset_slot" loading="lazy" />
            <span v-if="kf.timestamp_sec !== null">{{ kf.timestamp_sec?.toFixed(1) }}s</span>
          </div>
        </div>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-drawer-loading {
  padding: 16px;
}

.vs-drawer-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding-bottom: 24px;
}

.vs-drawer-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;

  &__badges,
  &__btns {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }
}

.vs-chip {
  height: 24px;
  padding: 0 10px;
  border-radius: 999px;
  background: $vs-subtle-bg;
  color: $vs-text-secondary;
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
}

.vs-media-split {
  display: grid;
  grid-template-columns: 1.05fr 1fr;
  gap: 14px;
}

.vs-player-box {
  border-radius: 18px;
  background: #0f142a;
  overflow: hidden;
  min-height: 230px;
  display: flex;
  align-items: center;
  justify-content: center;

  &__video {
    width: 100%;
    max-height: 300px;
    display: block;
  }

  &__empty {
    padding: 20px;
    text-align: center;
    color: #cbd0e3;
    font-size: 13px;
    display: flex;
    flex-direction: column;
    gap: 8px;

    a {
      color: #9692fb;
      text-decoration: none;
    }
  }
}

.vs-pacing-panel {
  border-radius: 18px;
  background: $vs-card-bg;
  border: 1px solid $vs-border;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;

  &__title {
    font-size: 13px;
    font-weight: 700;
    color: $vs-text-primary;
  }
}

.vs-kpi-mini-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.vs-kpi-mini {
  background: #ffffff;
  border: 1px solid $vs-border;
  border-radius: 12px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;

  span {
    font-size: 11px;
    color: $vs-text-muted;
  }

  strong {
    font-size: 14px;
    color: $vs-text-primary;
  }
}

.vs-reasons {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;

  &__tag {
    font-size: 11px;
    color: $vs-tier-b;
    background: $vs-tier-b-bg;
    padding: 3px 8px;
    border-radius: 999px;
  }
}

.vs-section-card {
  border-radius: 20px;
  border: 1px solid $vs-border;
  background: #ffffff;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;

  &__head {
    display: flex;
    align-items: center;
    justify-content: space-between;

    h4 {
      margin: 0;
      font-size: 15px;
      font-weight: 700;
      color: $vs-text-primary;
    }
  }
}

.vs-model-tag {
  font-size: 11px;
  color: $vs-text-muted;
  background: $vs-subtle-bg;
  padding: 2px 8px;
  border-radius: 999px;
}

.vs-formula-banner {
  padding: 10px 14px;
  border-radius: 12px;
  background: $vs-primary-soft;
  color: $vs-primary;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.5;
}

.vs-analysis-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.vs-analysis-item {
  background: $vs-card-bg;
  border-radius: 12px;
  padding: 10px 12px;

  &__label {
    font-size: 11px;
    font-weight: 600;
    color: $vs-text-secondary;
  }

  p {
    margin: 6px 0 0;
    font-size: 13px;
    color: $vs-text-primary;
    line-height: 1.55;
  }
}

.vs-transcript-box {
  background: $vs-card-bg;
  border-radius: 12px;
  padding: 10px 12px;

  &__label {
    font-size: 11px;
    font-weight: 600;
    color: $vs-primary;
    margin-bottom: 4px;
  }

  p {
    margin: 0;
    font-size: 12px;
    color: $vs-text-secondary;
    line-height: 1.6;
  }
}

.vs-segment-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.vs-segment-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  text-align: left;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid $vs-border;
  background: $vs-card-bg;
  cursor: pointer;
  transition: border-color 0.18s ease, background-color 0.18s ease;

  &__time {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    font-weight: 600;
    color: $vs-primary;
    white-space: nowrap;
    flex-shrink: 0;
  }

  &__role {
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    background: #ffffff;
    border: 1px solid $vs-border;
    color: $vs-text-secondary;
    flex-shrink: 0;
  }

  &__content {
    flex: 1;
    min-width: 0;
  }

  &__vis {
    font-size: 13px;
    color: $vs-text-primary;
    line-height: 1.45;
  }

  &__cap {
    margin-top: 4px;
    font-size: 12px;
    color: $vs-text-secondary;
  }
}

@media (hover: hover) and (pointer: fine) {
  .vs-segment-row:hover {
    border-color: $vs-primary;
    background: #ffffff;
  }
}

.vs-kf-strip {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 10px;
}

.vs-kf-item {
  position: relative;
  height: 84px;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid $vs-border;
  cursor: pointer;

  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }

  span {
    position: absolute;
    right: 6px;
    bottom: 6px;
    padding: 1px 6px;
    border-radius: 999px;
    background: rgba(15, 20, 42, 0.72);
    color: #ffffff;
    font-size: 10px;
  }
}
</style>
