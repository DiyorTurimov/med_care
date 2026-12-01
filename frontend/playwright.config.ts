import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.pw.ts',
  use: { baseURL: 'http://127.0.0.1:5193', channel: process.env.MEDCARE_BROWSER_CHANNEL || 'chromium', serviceWorkers: 'block' },
  webServer: {
    command: 'node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5193 --strictPort',
    url: 'http://127.0.0.1:5193',
    timeout: 30_000,
  },
})
