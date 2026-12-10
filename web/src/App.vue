<script setup lang="ts">
import { onMounted } from 'vue'
import { RouterView } from 'vue-router'
import StudioSidebar from '@/components/StudioSidebar.vue'
import HuntJobDialog from '@/components/HuntJobDialog.vue'
import VideoBreakdownDrawer from '@/components/VideoBreakdownDrawer.vue'
import OriginalLightboxDialog from '@/components/OriginalLightboxDialog.vue'
import { useVideoStore } from '@/stores/modules/videoStore'

const videoStore = useVideoStore()

onMounted(() => {
  void videoStore.loadStatsAndHealth()
})
</script>

<template>
  <div class="vs-app-shell">
    <StudioSidebar />
    <main class="vs-workspace">
      <RouterView />
    </main>

    <HuntJobDialog />
    <VideoBreakdownDrawer />
    <OriginalLightboxDialog />
  </div>
</template>

<style scoped lang="scss">
@use '@/assets/style/vars' as *;

.vs-app-shell {
  display: flex;
  width: 100vw;
  height: 100vh;
  padding: 16px;
  gap: 16px;
  background-color: $vs-canvas-bg;
  overflow: hidden;
}

.vs-workspace {
  flex: 1;
  min-width: 0;
  height: 100%;
  background-color: $vs-workspace-bg;
  border-radius: $vs-radius-shell;
  box-shadow: $vs-shadow-shell;
  border: 1px solid rgba(226, 228, 240, 0.7);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
