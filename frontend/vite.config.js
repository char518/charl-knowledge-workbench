import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const proxy = { '/api': { target: 'http://127.0.0.1:8787', changeOrigin: true } }

export default defineConfig({
  plugins: [vue()],
  css: { postcss: { plugins: [] } },
  server: { port: 5173, proxy },
  preview: { port: 4173, proxy },
  build: { outDir: 'dist', chunkSizeWarningLimit: 1200 }
})
