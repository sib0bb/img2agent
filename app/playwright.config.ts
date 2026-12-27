import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: 'tests/e2e', fullyParallel: true, workers: process.env.WORKERS ? Number(process.env.WORKERS) : 6, timeout: 60_000, expect: { timeout: 8_000 },
  outputDir: 'dist/test-results', reporter: [['list']],
})
