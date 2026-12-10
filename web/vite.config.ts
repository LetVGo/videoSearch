import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import UnoCSS from 'unocss/vite'
import { presetUno } from 'unocss'

export default defineConfig({
  plugins: [
    vue(),
    UnoCSS({
      configFile: false,
      presets: [presetUno()],
      theme: {
        colors: {
          brand: '#443EF7',
          brandHover: '#5750F8',
          brandActive: '#2525CF',
          brandSoft: '#EBEFFF',
          canvas: '#EEF1F8',
          subtle: '#F1F2F9',
          cardBg: '#F7F9FC',
          ink: '#0F142A',
          inkSub: '#646B8B',
          inkMuted: '#949AB8',
          line: '#E2E4F0',
        },
      },
    }),
  ],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  css: {
    preprocessorOptions: {
      scss: {
        api: 'modern-compiler',
      },
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/media': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/readyz': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
  },
})
