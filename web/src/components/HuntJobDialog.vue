<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useJobStore } from '@/stores/modules/jobStore'
import { useVideoStore } from '@/stores/modules/videoStore'
import { CATEGORY_OPTIONS } from '@/constants/labels'

const jobStore = useJobStore()
const videoStore = useVideoStore()

const activeMode = ref<'hunt' | 'url'>('hunt')

const huntForm = reactive({
  source: 'bilibili',
  query: '',
  category: '',
  min_tier: 'B',
  limit: 6,
  max_harvest: 3,
  max_rounds: 2,
  download_media: true,
})

const urlForm = reactive({
  video_url: '',
  category: '',
  landing_url: '',
})

const sourceOptions = [
  { value: 'bilibili', label: 'B站 (免 Key 官方流直采)' },
  { value: 'youtube', label: 'YouTube / Shorts (内置 yt-dlp + Node + 智能代理分流)' },
  { value: 'meta_ads', label: 'Meta Ad Library (自研无头 GraphQL / MP4 视频流捕获)' },
  { value: 'tiktok_ads', label: 'TikTok Creative Center (Top Ads 无头流捕获)' },
  { value: 'xiaohongshu', label: '小红书 (OpenCLI / 自研 __INITIAL_STATE__ 无水印流双轨)' },
  { value: 'douyin', label: '抖音 (OpenCLI / 开源 API / 自研去水印流多轨)' },
  { value: 'tiktok', label: 'TikTok 社媒爆款 (yt-dlp + 自研解析双轨)' },
]

const activeChannelHint = computed(() => {
  const ch = jobStore.connectorsStatus?.channels
  if (!ch) return ''
  return ch[huntForm.source] || ''
})

watch(
  () => jobStore.dialogVisible,
  (vis) => {
    if (vis) {
      void jobStore.loadConnectorsStatus()
    }
  },
)

async function handleSubmit() {
  try {
    if (activeMode.value === 'hunt') {
      if (!huntForm.query.trim()) {
        ElMessage.warning('请输入检索关键词或品类词')
        return
      }
      await jobStore.startHuntJob(
        {
          query: huntForm.query.trim(),
          source: huntForm.source,
          category: huntForm.category || null,
          limit: huntForm.limit,
          max_harvest: huntForm.max_harvest,
          min_tier: huntForm.min_tier,
          max_rounds: huntForm.max_rounds,
          download_media: huntForm.download_media,
        },
        async () => {
          await Promise.all([
            videoStore.loadStatsAndHealth(),
            videoStore.loadVideos(),
            videoStore.loadMultiSheetTable(),
          ])
          ElMessage.success('爆款采集与母版原图溯源已完成')
        },
      )
    } else {
      if (!urlForm.video_url.trim().startsWith('http')) {
        ElMessage.warning('请输入合法的 http/https 视频链接')
        return
      }
      await jobStore.startUrlIngestJob(
        {
          video_url: urlForm.video_url.trim(),
          category: urlForm.category || null,
          landing_url: urlForm.landing_url.trim() || null,
        },
        async () => {
          await Promise.all([
            videoStore.loadStatsAndHealth(),
            videoStore.loadVideos(),
            videoStore.loadMultiSheetTable(),
          ])
          ElMessage.success('单链接视频入库与商品原图溯源已完成')
        },
      )
    }
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '任务提交失败')
  }
}
</script>

<template>
  <el-dialog
    v-model="jobStore.dialogVisible"
    title="发起爆款采集与商品原图溯源"
    width="680px"
    align-center
    append-to-body
  >
    <div class="vs-hunt-modal">
      <div class="vs-mode-tabs">
        <button
          type="button"
          class="vs-mode-tabs__btn"
          :class="{ 'vs-mode-tabs__btn--active': activeMode === 'hunt' }"
          @click="activeMode = 'hunt'"
        >
          关键词漏斗猎手 (Hunter)
        </button>
        <button
          type="button"
          class="vs-mode-tabs__btn"
          :class="{ 'vs-mode-tabs__btn--active': activeMode === 'url' }"
          @click="activeMode = 'url'"
        >
          单视频链接直采 (URL Ingest)
        </button>
      </div>

      <el-form v-if="activeMode === 'hunt'" label-position="top" class="vs-form">
        <div class="vs-form__grid2">
          <el-form-item label="采集渠道">
            <el-select v-model="huntForm.source" style="width: 100%">
              <el-option
                v-for="s in sourceOptions"
                :key="s.value"
                :label="s.label"
                :value="s.value"
              />
            </el-select>
          </el-form-item>

          <el-form-item label="预设赛道分类（可选）">
            <el-select v-model="huntForm.category" style="width: 100%">
              <el-option
                v-for="c in CATEGORY_OPTIONS"
                :key="c.value"
                :label="c.label"
                :value="c.value"
              />
            </el-select>
          </el-form-item>
        </div>

        <el-form-item label="搜索关键词 / 爆款主题词">
          <el-input
            v-model="huntForm.query"
            placeholder="例如：自带线充电宝 测评 / 矮轴机械键盘 / 消费贷防坑"
            clearable
          />
        </el-form-item>

        <div class="vs-form__grid3">
          <el-form-item label="最低爆款门槛">
            <el-select v-model="huntForm.min_tier" style="width: 100%">
              <el-option label="S 级 (≥82分 超级爆款)" value="S" />
              <el-option label="A 级 (≥66分 强爆款)" value="A" />
              <el-option label="B 级 (≥48分 潜力爆款)" value="B" />
              <el-option label="C 级 (全量入库)" value="C" />
            </el-select>
          </el-form-item>

          <el-form-item label="发现候选数">
            <el-input-number v-model="huntForm.limit" :min="1" :max="25" style="width: 100%" />
          </el-form-item>

          <el-form-item label="下载精拆上限">
            <el-input-number v-model="huntForm.max_harvest" :min="1" :max="12" style="width: 100%" />
          </el-form-item>
        </div>

        <el-checkbox v-model="huntForm.download_media">
          下载真实 MP4 视频流并运行本地 SenseVoice 语音转写 + RapidOCR + 母版原图溯源
        </el-checkbox>

        <div v-if="activeChannelHint" class="vs-route-banner">
          <span class="vs-route-banner__tag">当前通道技术路线 & 反爬保护</span>
          <span>{{ activeChannelHint }}（令牌桶限流 + 随机抖动 + 429/验证码自动熔断已启用）</span>
        </div>
      </el-form>

      <el-form v-else label-position="top" class="vs-form">
        <el-form-item label="多平台短视频直链（支持 B站 / YouTube / 小红书 xhslink / 抖音分享链 / TikTok / Meta Ads）">
          <el-input
            v-model="urlForm.video_url"
            placeholder="https://www.bilibili.com/video/BV..."
            clearable
          />
        </el-form-item>

        <div class="vs-form__grid2">
          <el-form-item label="卖家官网 / 独立站商品页链接（可选，直通三视图原图提取）">
            <el-input
              v-model="urlForm.landing_url"
              placeholder="https://sharge.com/products/..."
              clearable
            />
          </el-form-item>

          <el-form-item label="赛道分类（可选）">
            <el-select v-model="urlForm.category" style="width: 100%">
              <el-option
                v-for="c in CATEGORY_OPTIONS"
                :key="c.value"
                :label="c.label"
                :value="c.value"
              />
            </el-select>
          </el-form-item>
        </div>
      </el-form>

      <div v-if="jobStore.sseEvents.length > 0 || jobStore.jobRunning" class="vs-sse-console">
        <div class="vs-sse-console__head">
          <span>SSE 实时流水线事件流 ({{ jobStore.activeJobId }})</span>
          <span class="vs-sse-console__badge" :class="{ 'vs-sse-console__badge--done': !jobStore.jobRunning }">
            {{ jobStore.jobRunning ? '执行中...' : '已完成' }}
          </span>
        </div>
        <ul class="vs-sse-console__list">
          <li v-for="(ev, idx) in jobStore.sseEvents" :key="idx" class="vs-sse-console__item">
            <span class="vs-sse-console__stage">[{{ ev.stage || ev.event }}]</span>
            <span>{{ ev.message }}</span>
          </li>
        </ul>
      </div>
    </div>

    <template #footer>
      <div class="vs-dialog-footer">
        <button type="button" class="vs-pill-btn" @click="jobStore.dialogVisible = false">
          关闭
        </button>
        <button
          type="button"
          class="vs-pill-btn vs-pill-btn--brand"
          :disabled="jobStore.submitting || jobStore.jobRunning"
          @click="handleSubmit"
        >
          {{ jobStore.jobRunning ? '流水线运行中...' : '立即启动采集流水线' }}
        </button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-hunt-modal {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.vs-mode-tabs {
  display: inline-flex;
  padding: 4px;
  border-radius: 14px;
  background-color: $vs-subtle-bg;
  gap: 4px;
  align-self: flex-start;

  &__btn {
    height: 34px;
    padding: 0 16px;
    border-radius: 10px;
    border: none;
    background: transparent;
    color: $vs-text-secondary;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: background-color 0.18s ease, color 0.18s ease;

    &--active {
      background: #ffffff;
      color: $vs-primary;
      box-shadow: 0 2px 8px rgba(15, 20, 42, 0.06);
    }
  }
}

.vs-form {
  &__grid2 {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
  }

  &__grid3 {
    display: grid;
    grid-template-columns: 1.2fr 1fr 1fr;
    gap: 14px;
  }
}

.vs-sse-console {
  border-radius: 16px;
  background-color: #f7f9fc;
  border: 1px solid $vs-border;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;

  &__head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 12px;
    font-weight: 600;
    color: $vs-text-primary;
  }

  &__badge {
    padding: 2px 8px;
    border-radius: 999px;
    background: $vs-primary-soft;
    color: $vs-primary;
    font-size: 11px;

    &--done {
      background: $vs-tier-b-bg;
      color: $vs-tier-b;
    }
  }

  &__list {
    margin: 0;
    padding: 0;
    list-style: none;
    max-height: 160px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 12px;
    color: $vs-text-secondary;
  }

  &__item {
    display: flex;
    gap: 8px;
    line-height: 1.45;
  }

  &__stage {
    color: $vs-primary;
    font-weight: 600;
    flex-shrink: 0;
  }
}

.vs-dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

.vs-route-banner {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 12px;
  background-color: $vs-primary-soft;
  color: $vs-text-primary;
  font-size: 12px;
  line-height: 1.5;
  display: flex;
  flex-direction: column;
  gap: 4px;

  &__tag {
    font-weight: 700;
    color: $vs-primary;
    font-size: 11px;
  }
}
</style>
