<script setup lang="ts">
import { computed } from 'vue'
import { Download, TopRight } from '@element-plus/icons-vue'
import { useVideoStore } from '@/stores/modules/videoStore'
import { PROVENANCE_LABEL_MAP, SLOT_LABEL_MAP } from '@/constants/labels'

const videoStore = useVideoStore()

const asset = computed(() => videoStore.lightboxAsset)
const slotLabel = computed(() =>
  asset.value ? SLOT_LABEL_MAP[asset.value.asset_slot] || asset.value.asset_slot : '',
)
const provenanceLabel = computed(() =>
  asset.value ? PROVENANCE_LABEL_MAP[asset.value.provenance] || asset.value.provenance : '',
)
</script>

<template>
  <el-dialog
    v-model="videoStore.lightboxVisible"
    width="860px"
    align-center
    append-to-body
    class="vs-lightbox-dialog"
    :title="asset ? `${slotLabel} · 100% 未裁切母版原图` : '母版原图预览'"
  >
    <div v-if="asset" class="vs-lightbox">
      <div class="vs-lightbox__stage">
        <img
          v-if="asset.media_url"
          :src="asset.media_url"
          :alt="slotLabel"
          class="vs-lightbox__img"
        />
      </div>

      <div class="vs-lightbox__meta">
        <div class="vs-lightbox__tags">
          <span class="vs-meta-tag vs-meta-tag--brand">{{ provenanceLabel }}</span>
          <span v-if="asset.width_px && asset.height_px" class="vs-meta-tag">
            {{ asset.width_px }} × {{ asset.height_px }} px
          </span>
          <span class="vs-meta-tag">未抠图 · 原始无损母版</span>
        </div>
        <p v-if="asset.note" class="vs-lightbox__note">{{ asset.note }}</p>
      </div>
    </div>

    <template #footer>
      <div v-if="asset" class="vs-lightbox__footer">
        <a
          v-if="asset.media_url"
          :href="asset.media_url"
          download
          class="vs-pill-btn vs-pill-btn--brand"
          style="text-decoration: none"
        >
          <el-icon><Download /></el-icon>
          <span>下载本地无损原图</span>
        </a>
        <a
          v-if="asset.original_source_url"
          :href="asset.original_source_url"
          target="_blank"
          rel="noopener noreferrer"
          class="vs-pill-btn"
          style="text-decoration: none"
        >
          <span>查看原始 CDN 源链接</span>
          <el-icon><TopRight /></el-icon>
        </a>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-lightbox {
  display: flex;
  flex-direction: column;
  gap: 14px;

  &__stage {
    width: 100%;
    max-height: 64vh;
    min-height: 300px;
    background-color: $vs-card-bg;
    border: 1px solid $vs-border;
    border-radius: 18px;
    padding: 16px;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: auto;
  }

  &__img {
    max-width: 100%;
    max-height: 58vh;
    object-fit: contain;
    border-radius: 10px;
  }

  &__meta {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  &__tags {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }

  &__note {
    margin: 0;
    font-size: 13px;
    color: $vs-text-secondary;
  }

  &__footer {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
  }
}

.vs-meta-tag {
  display: inline-flex;
  align-items: center;
  height: 26px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  background-color: $vs-subtle-bg;
  color: $vs-text-secondary;

  &--brand {
    background-color: $vs-primary-soft;
    color: $vs-primary;
  }
}
</style>
