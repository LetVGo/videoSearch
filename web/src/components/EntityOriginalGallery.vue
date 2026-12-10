<script setup lang="ts">
import { computed, ref } from 'vue'
import { Hide, TopRight, View, ZoomIn } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import type { OriginalAssetItem, PromotedEntityDetail } from '@/types/api'
import { PROVENANCE_LABEL_MAP, SLOT_LABEL_MAP } from '@/constants/labels'
import { useVideoStore } from '@/stores/modules/videoStore'

const props = defineProps<{
  entity: PromotedEntityDetail
}>()

const videoStore = useVideoStore()
const showRejected = ref(false)

const approvedAssets = computed(() =>
  props.entity.assets.filter((a) => a.audit_status === 'approved'),
)
const rejectedAssets = computed(() =>
  props.entity.assets.filter((a) => a.audit_status !== 'approved'),
)

const displayedAssets = computed(() =>
  showRejected.value ? props.entity.assets : approvedAssets.value,
)

const packModeBadge = computed(() => {
  if (props.entity.entity_kind === 'physical_product') {
    return '实物母版原图包（官网三视图原图 + 场景实拍原图 · 100%未抠图无损原图）'
  }
  if (props.entity.entity_kind === 'short_drama') {
    return '短剧投流载体包（1024px 载体图标 + 剧集官方界面原图）'
  }
  return '移动应用官方资产包（App Store 1024px 图标 + 官方内部 UI 截图）'
})

async function handleToggleAudit(asset: OriginalAssetItem) {
  await videoStore.toggleAssetAuditStatus(asset)
  ElMessage.success(
    asset.audit_status === 'approved' ? '已恢复至母版原图画廊' : '已标记为非目标杂图并折叠',
  )
}
</script>

<template>
  <section class="vs-entity-card">
    <div class="vs-entity-card__header">
      <div class="vs-entity-card__title-wrap">
        <span class="vs-entity-card__kind">
          {{ entity.entity_kind === 'physical_product' ? '锁定真实商品 SKU' : '锁定官方 App / 短剧载体' }}
        </span>
        <h4 class="vs-entity-card__name">
          {{ entity.canonical_name }}
          <span v-if="entity.brand_or_developer" class="vs-entity-card__brand">
            · {{ entity.brand_or_developer }}
          </span>
        </h4>
      </div>

      <div class="vs-entity-card__actions">
        <span v-if="entity.seller_price_display" class="vs-price-pill">
          {{ entity.seller_price_display }}
        </span>
        <a
          v-if="entity.official_site_url || entity.primary_store_url"
          :href="(entity.official_site_url || entity.primary_store_url) ?? undefined"
          target="_blank"
          rel="noopener noreferrer"
          class="vs-pill-btn"
          style="text-decoration: none; height: 32px; padding: 0 12px; font-size: 12px"
        >
          <span>官方商品/商店页</span>
          <el-icon><TopRight /></el-icon>
        </a>
      </div>
    </div>

    <div v-if="entity.evidence_chain.length" class="vs-evidence">
      <span class="vs-evidence__label">反盲猜溯源证据链：</span>
      <span>{{ entity.evidence_chain.join(' → ') }}</span>
    </div>

    <div class="vs-gallery-toolbar">
      <span class="vs-gallery-toolbar__title">{{ packModeBadge }}</span>
      <button
        v-if="rejectedAssets.length > 0"
        type="button"
        class="vs-toggle-link"
        @click="showRejected = !showRejected"
      >
        <el-icon><View v-if="!showRejected" /><Hide v-else /></el-icon>
        <span>
          {{ showRejected ? '隐藏已筛除杂图' : `查看已筛除杂图 (${rejectedAssets.length})` }}
        </span>
      </button>
    </div>

    <div v-if="displayedAssets.length" class="vs-asset-grid">
      <div
        v-for="asset in displayedAssets"
        :key="asset.id"
        class="vs-asset-tile"
        :class="{ 'vs-asset-tile--rejected': asset.audit_status !== 'approved' }"
      >
        <div class="vs-asset-tile__thumb" @click="videoStore.openOriginalLightbox(asset)">
          <img
            v-if="asset.media_url && asset.verified"
            :src="asset.media_url"
            :alt="asset.asset_slot"
            loading="lazy"
          />
          <div v-else class="vs-asset-tile__broken">原图缺失</div>
          <span class="vs-asset-tile__zoom">
            <el-icon><ZoomIn /></el-icon>
            查看原图
          </span>
        </div>

        <div class="vs-asset-tile__info">
          <div class="vs-asset-tile__slot">
            {{ SLOT_LABEL_MAP[asset.asset_slot] || asset.asset_slot }}
          </div>
          <div class="vs-asset-tile__sub">
            <span>
              {{ asset.width_px && asset.height_px ? `${asset.width_px}×${asset.height_px}` : '原图' }}
            </span>
            <span>·</span>
            <span>{{ PROVENANCE_LABEL_MAP[asset.provenance] || '官方原图' }}</span>
          </div>
          <button
            type="button"
            class="vs-audit-btn"
            @click="handleToggleAudit(asset)"
          >
            {{ asset.audit_status === 'approved' ? '筛除杂图' : '恢复保留' }}
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-entity-card {
  padding: 18px;
  border-radius: 20px;
  background-color: $vs-card-bg;
  border: 1px solid $vs-border;
  display: flex;
  flex-direction: column;
  gap: 12px;

  &__header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }

  &__kind {
    display: inline-block;
    font-size: 11px;
    font-weight: 600;
    color: $vs-primary;
    background-color: $vs-primary-soft;
    padding: 2px 8px;
    border-radius: 999px;
    margin-bottom: 4px;
  }

  &__name {
    margin: 0;
    font-size: 16px;
    font-weight: 700;
    color: $vs-text-primary;
  }

  &__brand {
    font-weight: 500;
    color: $vs-text-secondary;
    font-size: 14px;
  }

  &__actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }
}

.vs-price-pill {
  height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  background: #ffffff;
  border: 1px solid $vs-border;
  font-size: 12px;
  font-weight: 600;
  color: $vs-text-primary;
  display: inline-flex;
  align-items: center;
}

.vs-evidence {
  font-size: 12px;
  color: $vs-text-secondary;
  background: #ffffff;
  border: 1px solid $vs-border;
  border-radius: 12px;
  padding: 8px 12px;
  line-height: 1.5;
  word-break: break-all;

  &__label {
    font-weight: 600;
    color: $vs-text-primary;
  }
}

.vs-gallery-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;

  &__title {
    font-size: 12px;
    font-weight: 600;
    color: $vs-text-primary;
  }
}

.vs-toggle-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: none;
  background: transparent;
  color: $vs-primary;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.vs-asset-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(156px, 1fr));
  gap: 12px;
}

.vs-asset-tile {
  border-radius: 14px;
  background: #ffffff;
  border: 1px solid $vs-border;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  transition: border-color 0.18s ease, box-shadow 0.18s ease, opacity 0.18s ease;

  &--rejected {
    opacity: 0.52;
    border-style: dashed;
  }

  &__thumb {
    position: relative;
    height: 142px;
    background: #ffffff;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 10px;
    cursor: pointer;
    border-bottom: 1px solid $vs-subtle-bg;

    img {
      max-width: 100%;
      max-height: 100%;
      object-fit: contain;
    }
  }

  &__zoom {
    position: absolute;
    right: 8px;
    bottom: 8px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 8px;
    border-radius: 999px;
    background: rgba(15, 20, 42, 0.72);
    color: #ffffff;
    font-size: 11px;
    opacity: 0;
    transition: opacity 0.18s ease;
  }

  &__broken {
    font-size: 12px;
    color: $vs-tier-s;
  }

  &__info {
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  &__slot {
    font-size: 12px;
    font-weight: 600;
    color: $vs-text-primary;
  }

  &__sub {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
    color: $vs-text-secondary;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
}

@media (hover: hover) and (pointer: fine) {
  .vs-asset-tile:hover {
    border-color: $vs-primary;
    box-shadow: $vs-shadow-card-hover;

    .vs-asset-tile__zoom {
      opacity: 1;
    }
  }
}

.vs-audit-btn {
  margin-top: 4px;
  align-self: flex-start;
  border: 1px solid $vs-border;
  background: $vs-subtle-bg;
  color: $vs-text-secondary;
  border-radius: 8px;
  padding: 2px 8px;
  font-size: 11px;
  cursor: pointer;
  transition: color 0.18s ease, border-color 0.18s ease;
}

@media (hover: hover) and (pointer: fine) {
  .vs-audit-btn:hover {
    color: $vs-primary;
    border-color: $vs-primary;
  }
}
</style>
