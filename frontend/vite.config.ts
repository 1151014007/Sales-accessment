import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 18086,
    proxy: {
      '/api': process.env.API_ORIGIN || 'http://127.0.0.1:18006',
      '/health': process.env.API_ORIGIN || 'http://127.0.0.1:18006',
    },
  },
  test: { environment: 'jsdom', include: ['src/**/*.test.{ts,tsx}'], globals: true },
})
