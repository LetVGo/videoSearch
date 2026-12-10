<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  CircleCheck,
  DataAnalysis,
  Grid,
  Plus,
  Refresh,
  VideoCamera,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useVideoStore } from '@/stores/modules/videoStore'
import { useJobStore } from '@/stores/modules/jobStore'

const route = useRoute()
const router = useRouter()
const videoStore = useVideoStore()
const jobStore = useJobStore()

const navItems = [
  { path: '/', name: 'plaza', label: '灵感广场', sub: '爆款卡片与原图溯源', icon: VideoCamera },
  { path: '/table', name: 'table', label: '多维总表', sub: '在线播放 · 分镜跳转', icon: Grid },
  { path: '/insights', name: 'insights', label: '规律洞察', sub: 'Pacing DNA · 72h雷达', icon: DataAnalysis },
]

const healthOk = computed(() => (videoStore.assetHealth?.broken_assets ?? 0) === 0)

async function handleSelfHeal() {
  await videoStore.runAssetSelfHeal()
  ElMessage.success('已完成本地 MP4 与母版原图完整性自检')
}
</script>

<template>
  <aside class="vs-sidebar">
    <div class="vs-brand">
      <div class="vs-brand__logo">VS</div>
      <div class="vs-brand__meta">
        <div class="vs-brand__title">VideoSearch</div>
        <div class="vs-brand__desc">爆款检索与母版原图引擎</div>
      </div>
    </div>

    <button type="button" class="vs-create-btn" @click="jobStore.dialogVisible = true">
      <el-icon><Plus /></el-icon>
      <span>发起爆款采集</span>
    </button>

    <nav class="vs-nav" aria-label="主导航">
      <button
        v-for="item in navItems"
        :key="item.path"
        type="button"
        class="vs-nav__item"
        :class="{ 'vs-nav__item--active': route.path === item.path }"
        @click="router.push(item.path)"
      >
        <el-icon class="vs-nav__icon" :size="18">
          <component :is="item.icon" />
        </el-icon>
        <div class="vs-nav__text">
          <span class="vs-nav__label">{{ item.label }}</span>
          <span class="vs-nav__sub">{{ item.sub }}</span>
        </div>
      </button>
    </nav>

    <div class="vs-sidebar__spacer" />

    <div v-if="videoStore.stats" class="vs-stat-panel">
      <div class="vs-stat-panel__row">
        <span>已沉淀爆款</span>
        <strong>{{ videoStore.stats.total_videos }} 条</strong>
      </div>
      <div class="vs-stat-panel__row">
        <span>已锁定商品/App</span>
        <strong>{{ videoStore.stats.total_entities }} 个</strong>
      </div>
      <div class="vs-stat-panel__tiers">
        <span class="vs-tier-badge vs-tier-badge--S">S {{ videoStore.stats.by_tier.S }}</span>
        <span class="vs-tier-badge vs-tier-badge--A">A {{ videoStore.stats.by_tier.A }}</span>
        <span class="vs-tier-badge vs-tier-badge--B">B {{ videoStore.stats.by_tier.B }}</span>
      </div>
    </div>

    <div v-if="videoStore.assetHealth" class="vs-health-card">
      <div class="vs-health-card__head">
        <span class="vs-health-card__status" :class="{ 'vs-health-card__status--warn': !healthOk }">
          <el-icon><CircleCheck v-if="healthOk" /><WarningFilled v-else /></el-icon>
          {{ healthOk ? '母版原图校验正常' : `异常资产 ${videoStore.assetHealth.broken_assets}` }}
        </span>
        <button type="button" class="vs-icon-btn" aria-label="重新校验本地资产" @click="handleSelfHeal">
          <el-icon><Refresh /></el-icon>
        </button>
      </div>
      <div class="vs-health-card__detail">
        无损原图 {{ videoStore.assetHealth.valid_assets }}/{{ videoStore.assetHealth.total_assets }} ·
        三视图齐备 {{ videoStore.assetHealth.complete_3view_entities }}/{{ videoStore.assetHealth.total_physical_entities }}
      </div>
    </div>
  </aside>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-sidebar {
  width: 244px;
  flex-shrink: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 14px;
  background-color: $vs-workspace-bg;
  border-radius: 28px;
  box-shadow: $vs-shadow-shell;
  border: 1px solid rgba(226, 228, 240, 0.7);
}

.vs-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 4px 6px;

  &__logo {
    width: 40px;
    height: 40px;
    border-radius: 14px;
    background: $vs-brand-gradient;
    color: #ffffff;
    font-weight: 700;
    font-size: 15px;
    display: flex;
    align-items: center;
    justify-content: center;
    letter-spacing: 0.5px;
    flex-shrink: 0;
  }

  &__title {
    font-size: 16px;
    font-weight: 700;
    color: $vs-text-primary;
    line-height: 1.25;
  }

  &__desc {
    font-size: 12px;
    color: $vs-text-secondary;
    margin-top: 2px;
  }
}

.vs-create-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 44px;
  width: 100%;
  border: none;
  border-radius: 14px;
  background: $vs-brand-gradient;
  color: #ffffff;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  transition: box-shadow 0.18s ease, opacity 0.18s ease;
}

@media (hover: hover) and (pointer: fine) {
  .vs-create-btn:hover {
    box-shadow: 0 8px 20px rgba(68, 62, 247, 0.28);
  }
}

.vs-nav {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 4px;

  &__item {
    display: flex;
    align-items: center;
    gap: 12px;
    width: 100%;
    padding: 11px 12px;
    border-radius: 14px;
    border: 1px solid transparent;
    background-color: transparent;
    color: $vs-text-secondary;
    text-align: left;
    cursor: pointer;
    transition: background-color 0.18s ease, color 0.18s ease, border-color 0.18s ease;

    &--active {
      background-color: $vs-primary-soft;
      border-color: rgba(68, 62, 247, 0.18);
      color: $vs-primary;

      .vs-nav__sub {
        color: rgba(68, 62, 247, 0.78);
      }
    }
  }

  &__icon {
    flex-shrink: 0;
  }

  &__text {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }

  &__label {
    font-size: 14px;
    font-weight: 600;
    line-height: 1.3;
  }

  &__sub {
    font-size: 11px;
    color: $vs-text-muted;
    margin-top: 2px;
  }
}

@media (hover: hover) and (pointer: fine) {
  .vs-nav__item:not(.vs-nav__item--active):hover {
    background-color: $vs-subtle-bg;
    color: $vs-text-primary;
  }
}

.vs-sidebar__spacer {
  flex: 1;
}

.vs-stat-panel {
  padding: 12px 14px;
  border-radius: 16px;
  background-color: $vs-card-bg;
  border: 1px solid $vs-border;
  display: flex;
  flex-direction: column;
  gap: 8px;

  &__row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 12px;
    color: $vs-text-secondary;

    strong {
      font-size: 13px;
      color: $vs-text-primary;
    }
  }

  &__tiers {
    display: flex;
    align-items: center;
    gap: 6px;
    padding-top: 4px;
  }
}

.vs-health-card {
  padding: 11px 12px;
  border-radius: 14px;
  background-color: $vs-subtle-bg;
  display: flex;
  flex-direction: column;
  gap: 6px;

  &__head {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  &__status {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 12px;
    font-weight: 600;
    color: $vs-tier-b;

    &--warn {
      color: $vs-tier-s;
    }
  }

  &__detail {
    font-size: 11px;
    color: $vs-text-secondary;
    line-height: 1.4;
  }
}

.vs-icon-btn {
  width: 26px;
  height: 26px;
  border-radius: 8px;
  border: 1px solid $vs-border;
  background: #ffffff;
  color: $vs-text-secondary;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: color 0.18s ease, border-color 0.18s ease;
}

@media (hover: hover) and (pointer: fine) {
  .vs-icon-btn:hover {
    color: $vs-primary;
    border-color: $vs-primary;
  }
}
</style>
