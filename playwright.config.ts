import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  timeout: 90000,
  expect: { timeout: 15000 },
  outputDir: '.cache/browser-tests',
  use: {
    baseURL: 'http://127.0.0.1:4287',
    browserName: 'chromium',
    channel: process.env.PLAYWRIGHT_CHANNEL,
  },
  webServer: {
    command: 'pnpm exec vite build --outDir .cache/e2e-dist && pnpm exec vite preview --outDir .cache/e2e-dist --host 127.0.0.1 --port 4287 --strictPort',
    url: 'http://127.0.0.1:4287',
    env: { VITE_API_BASE_URL: 'http://127.0.0.1:4287/mock' },
    timeout: 150000,
  },
})
