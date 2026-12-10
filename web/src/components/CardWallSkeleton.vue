<script setup lang="ts">
defineProps<{
  count?: number
}>()
</script>

<template>
  <div class="vs-skeleton-grid">
    <div v-for="i in count ?? 6" :key="i" class="vs-skeleton-card">
      <div class="vs-skeleton-card__cover" />
      <div class="vs-skeleton-card__body">
        <div class="vs-skeleton-line vs-skeleton-line--w80" />
        <div class="vs-skeleton-line vs-skeleton-line--w55" />
        <div class="vs-skeleton-line vs-skeleton-line--w90" />
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

@keyframes vsPulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.45;
  }
}

.vs-skeleton-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 18px;
}

.vs-skeleton-card {
  border-radius: $vs-radius-card;
  border: 1px solid $vs-border;
  background: #ffffff;
  overflow: hidden;

  &__cover {
    height: 176px;
    background: $vs-subtle-bg;
    animation: vsPulse 1.5s ease-in-out infinite;
  }

  &__body {
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
}

.vs-skeleton-line {
  height: 12px;
  border-radius: 6px;
  background: $vs-subtle-bg;
  animation: vsPulse 1.5s ease-in-out infinite;

  &--w80 {
    width: 80%;
  }
  &--w55 {
    width: 55%;
  }
  &--w90 {
    width: 90%;
  }
}
</style>
