<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { CopyDocument, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useInsightsStore } from '@/stores/modules/insightsStore'
import { useVideoStore } from '@/stores/modules/videoStore'
import { CATEGORY_OPTIONS, PLATFORM_LABEL_MAP } from '@/constants/labels'

const insightsStore = useInsightsStore()
const videoStore = useVideoStore()

const saSharePct = computed(() => {
  const rep = insightsStore.report
  if (!rep || !rep.total_videos) return 0
  const sa = (rep.tier_counts?.S || 0) + (rep.tier_counts?.A || 0)
  return Math.round((sa / rep.total_videos) * 100)
})

async function copyMarkdownReport() {
  const md = insightsStore.report?.report_markdown
  if (!md) return
  await navigator.clipboard.writeText(md)
  ElMessage.success('已复制完整赛道爆款规律 Markdown 简报')
}

onMounted(() => {
  void insightsStore.loadInsights()
})
</script>

<template>
  <div class="vs-insights-page">
    <header class="vs-insights-page__header">
      <div>
        <h1 class="vs-insights-page__title">赛道爆款规律洞察 & 72h 涨速雷达</h1>
        <p class="vs-insights-page__sub">
          基于 FFmpeg 切镜频次、SenseVoice 实测语速与 1:N 商品聚类生成的量化二创复刻手册
        </p>
      </div>

      <div class="vs-insights-page__controls">
        <el-select
          v-model="insightsStore.selectedCategory"
          style="width: 168px"
          @change="insightsStore.loadInsights()"
        >
          <el-option
            v-for="c in CATEGORY_OPTIONS"
            :key="c.value"
            :label="c.label"
            :value="c.value"
          />
        </el-select>

        <button type="button" class="vs-pill-btn vs-pill-btn--brand" @click="copyMarkdownReport">
          <el-icon><CopyDocument /></el-icon>
          <span>复制 Markdown 简报</span>
        </button>
      </div>
    </header>

    <div class="vs-insights-scroll">
      <el-skeleton v-if="insightsStore.loading" :rows="10" animated />

      <template v-else-if="insightsStore.report">
        <!-- 5 Pacing DNA KPI Cards -->
        <section class="vs-dna-grid">
          <div class="vs-dna-card">
            <span class="vs-dna-card__label">统计样本总量</span>
            <strong class="vs-dna-card__val">{{ insightsStore.report.total_videos }} 条</strong>
            <span class="vs-dna-card__hint">S+A 高爆款占比 {{ saSharePct }}%</span>
          </div>
          <div class="vs-dna-card">
            <span class="vs-dna-card__label">前 3 秒平均切镜</span>
            <strong class="vs-dna-card__val">
              {{ insightsStore.report.pacing_benchmarks.avg_cuts_first_3s ?? '-' }} 次
            </strong>
            <span class="vs-dna-card__hint">开场黄金 3 秒视觉密度</span>
          </div>
          <div class="vs-dna-card">
            <span class="vs-dna-card__label">全片中位镜长 (ASL)</span>
            <strong class="vs-dna-card__val">
              {{
                insightsStore.report.pacing_benchmarks.median_asl_sec
                  ? `${insightsStore.report.pacing_benchmarks.median_asl_sec}s`
                  : '-'
              }}
            </strong>
            <span class="vs-dna-card__hint">快节奏实证剪辑基线</span>
          </div>
          <div class="vs-dna-card">
            <span class="vs-dna-card__label">实测口播中位语速</span>
            <strong class="vs-dna-card__val">
              {{
                insightsStore.report.pacing_benchmarks.median_speech_wpm
                  ? `${insightsStore.report.pacing_benchmarks.median_speech_wpm} WPM`
                  : '-'
              }}
            </strong>
            <span class="vs-dna-card__hint">SenseVoice 离线语音实测</span>
          </div>
          <div class="vs-dna-card">
            <span class="vs-dna-card__label">中位完播总时长</span>
            <strong class="vs-dna-card__val">
              {{
                insightsStore.report.pacing_benchmarks.median_duration_sec
                  ? `${insightsStore.report.pacing_benchmarks.median_duration_sec}s`
                  : '-'
              }}
            </strong>
            <span class="vs-dna-card__hint">避免前戏拖沓的最佳长度</span>
          </div>
        </section>

        <!-- High-Frequency Hooks & 1:N Entity Clusters -->
        <div class="vs-two-col">
          <section class="vs-panel">
            <div class="vs-panel__head">
              <h3>高频前 3 秒钩子与 S/A 级脚本公式</h3>
            </div>

            <div class="vs-hook-tags">
              <span
                v-for="ht in insightsStore.report.top_hook_types"
                :key="ht.hook_type"
                class="vs-hook-tag"
              >
                {{ ht.hook_type }} · {{ ht.count }}条
              </span>
            </div>

            <div class="vs-hook-list">
              <div
                v-for="(hk, idx) in insightsStore.report.top_hooks"
                :key="idx"
                class="vs-hook-item"
              >
                <div class="vs-hook-item__top">
                  <span class="vs-tier-badge" :class="`vs-tier-badge--${hk.tier}`">
                    {{ hk.tier }} · {{ hk.score.toFixed(1) }}
                  </span>
                  <strong>{{ hk.title }}</strong>
                  <span class="vs-hook-item__plat">
                    {{ PLATFORM_LABEL_MAP[hk.platform] || hk.platform }}
                  </span>
                </div>
                <div v-if="hk.hook_first_3s_desc" class="vs-hook-item__line">
                  前3秒钩子：{{ hk.hook_first_3s_desc }}
                </div>
                <div v-if="hk.viral_formula" class="vs-hook-item__formula">
                  {{ hk.viral_formula }}
                </div>
              </div>
            </div>
          </section>

          <section class="vs-panel">
            <div class="vs-panel__head">
              <h3>1:N 锁定真实商品 / App 爆款聚合榜</h3>
            </div>

            <div class="vs-cluster-list">
              <div
                v-for="cl in insightsStore.report.entity_clusters"
                :key="cl.entity_id"
                class="vs-cluster-card"
              >
                <div class="vs-cluster-card__head">
                  <div>
                    <strong>{{ cl.name }}</strong>
                    <span v-if="cl.brand" class="vs-cluster-card__brand"> · {{ cl.brand }}</span>
                  </div>
                  <span class="vs-cluster-card__count">
                    关联 {{ cl.video_count }} 条爆款 · {{ cl.approved_assets }} 张官方原图
                  </span>
                </div>
                <div class="vs-cluster-card__variants">
                  <button
                    v-for="hv in cl.hook_variants"
                    :key="hv.video_id"
                    type="button"
                    class="vs-variant-btn"
                    @click="videoStore.openVideoDetail(hv.video_id)"
                  >
                    [{{ hv.tier }} · {{ hv.score.toFixed(0) }}] {{ hv.title }}
                  </button>
                </div>
              </div>
            </div>
          </section>
        </div>

        <!-- 72h Dark-Horse Velocity Radar -->
        <section class="vs-panel">
          <div class="vs-panel__head">
            <div>
              <h3>72h 潜力黑马涨速雷达 (Hourly Engagement Slope)</h3>
              <p class="vs-panel__desc">
                对近 72 小时内新发或追踪队列样本追加实时互动快照，计算每小时加权互动斜率 dEw/hr
              </p>
            </div>
            <button
              type="button"
              class="vs-pill-btn"
              :disabled="insightsStore.refreshingWatch"
              @click="insightsStore.refreshWatchRadar()"
            >
              <el-icon><Refresh /></el-icon>
              <span>{{ insightsStore.refreshingWatch ? '刷新快照中...' : '立即轮询涨速快照' }}</span>
            </button>
          </div>

          <div v-if="insightsStore.watchRows.length > 0" class="vs-watch-table-wrap">
            <table class="vs-watch-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>评级</th>
                  <th>标题</th>
                  <th>快照次数</th>
                  <th>当前播放 (Δ增量)</th>
                  <th>每小时加权互动斜率</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="w in insightsStore.watchRows" :key="w.video_id">
                  <td>#{{ w.video_id }}</td>
                  <td>
                    <span class="vs-tier-badge" :class="`vs-tier-badge--${w.viral_tier}`">
                      {{ w.viral_tier }} · {{ w.viral_score.toFixed(1) }}
                    </span>
                  </td>
                  <td>
                    <button
                      type="button"
                      class="vs-link-btn"
                      @click="videoStore.openVideoDetail(w.video_id)"
                    >
                      {{ w.title }}
                    </button>
                  </td>
                  <td>{{ w.snapshots_count }}</td>
                  <td>{{ w.views_now.toLocaleString() }} ({{ w.delta_views >= 0 ? '+' : '' }}{{ w.delta_views }})</td>
                  <td class="vs-slope">+{{ w.ew_per_hour_slope.toFixed(1) }} / hr</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="vs-watch-hint">
            点击右上角「立即轮询涨速快照」即可拉取最新互动快照并输出涨速榜单。
          </div>
        </section>
      </template>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-insights-page {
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
    padding-bottom: 16px;
    border-bottom: 1px solid $vs-border;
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

  &__controls {
    display: flex;
    align-items: center;
    gap: 10px;
  }
}

.vs-insights-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 18px 4px 28px 0;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.vs-dna-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 14px;
}

.vs-dna-card {
  padding: 16px;
  border-radius: 18px;
  background: $vs-card-bg;
  border: 1px solid $vs-border;
  display: flex;
  flex-direction: column;
  gap: 6px;

  &__label {
    font-size: 12px;
    color: $vs-text-secondary;
    font-weight: 500;
  }

  &__val {
    font-size: 22px;
    font-weight: 700;
    color: $vs-text-primary;
  }

  &__hint {
    font-size: 11px;
    color: $vs-text-muted;
  }
}

.vs-two-col {
  display: grid;
  grid-template-columns: 1.15fr 1fr;
  gap: 16px;
}

.vs-panel {
  border-radius: 20px;
  border: 1px solid $vs-border;
  background: #ffffff;
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 14px;

  &__head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;

    h3 {
      margin: 0;
      font-size: 16px;
      font-weight: 700;
      color: $vs-text-primary;
    }
  }

  &__desc {
    margin: 4px 0 0;
    font-size: 12px;
    color: $vs-text-secondary;
  }
}

.vs-hook-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.vs-hook-tag {
  padding: 4px 10px;
  border-radius: 999px;
  background: $vs-primary-soft;
  color: $vs-primary;
  font-size: 12px;
  font-weight: 600;
}

.vs-hook-list,
.vs-cluster-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.vs-hook-item {
  padding: 12px;
  border-radius: 14px;
  background: $vs-card-bg;
  border: 1px solid $vs-border;
  display: flex;
  flex-direction: column;
  gap: 6px;

  &__top {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;

    strong {
      font-size: 13px;
      color: $vs-text-primary;
    }
  }

  &__plat {
    margin-left: auto;
    font-size: 11px;
    color: $vs-text-muted;
  }

  &__line {
    font-size: 12px;
    color: $vs-text-secondary;
  }

  &__formula {
    font-size: 12px;
    font-weight: 600;
    color: $vs-primary;
  }
}

.vs-cluster-card {
  padding: 12px;
  border-radius: 14px;
  background: $vs-card-bg;
  border: 1px solid $vs-border;
  display: flex;
  flex-direction: column;
  gap: 8px;

  &__head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;

    strong {
      font-size: 13px;
      color: $vs-text-primary;
    }
  }

  &__brand {
    font-size: 12px;
    color: $vs-text-secondary;
  }

  &__count {
    font-size: 11px;
    font-weight: 600;
    color: $vs-primary;
  }

  &__variants {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
}

.vs-variant-btn {
  border: none;
  background: #ffffff;
  border-radius: 8px;
  padding: 6px 10px;
  text-align: left;
  font-size: 12px;
  color: $vs-text-secondary;
  cursor: pointer;
  transition: color 0.18s ease;
}

@media (hover: hover) and (pointer: fine) {
  .vs-variant-btn:hover {
    color: $vs-primary;
  }
}

.vs-watch-table-wrap {
  overflow-x: auto;
}

.vs-watch-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;

  th {
    text-align: left;
    padding: 10px;
    background: $vs-subtle-bg;
    color: $vs-text-secondary;
    font-size: 12px;
  }

  td {
    padding: 10px;
    border-bottom: 1px solid $vs-border;
  }
}

.vs-link-btn {
  border: none;
  background: transparent;
  padding: 0;
  color: $vs-text-primary;
  font-weight: 600;
  cursor: pointer;
  text-align: left;
}

.vs-slope {
  font-weight: 700;
  color: $vs-tier-b;
}

.vs-watch-hint {
  font-size: 13px;
  color: $vs-text-muted;
  padding: 8px 0;
}
</style>
