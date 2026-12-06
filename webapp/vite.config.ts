import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 设计正本：docs/web-agent-platform-design.md v1.7 §6.1
// 开发态：后端 8300，前端 5173，/api 代理到后端（5173 Origin 在信任白名单内）。
export default defineConfig({
  plugins: [vue()],
  base: '/',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': 'http://127.0.0.1:8300'
    }
  }
})
