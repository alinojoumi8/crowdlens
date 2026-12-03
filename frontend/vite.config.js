import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// https://vite.dev/config/
export default defineConfig({
  base: process.env.VITE_DEMO_BASE || '/',
  plugins: [vue()],
  test: {
    environment: 'jsdom',
    include: ['src/**/*.component.test.js']
  },
  server: {
    port: 3000,
    open: false,
    proxy: {
      '/auth': {
        target: 'http://localhost:5001',
        changeOrigin: true,
        secure: false
      },
      '/api': {
        target: 'http://localhost:5001',
        changeOrigin: true,
        secure: false
      }
    }
  }
})
