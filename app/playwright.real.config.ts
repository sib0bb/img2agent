import { defineConfig } from '@playwright/test'

export default defineConfig({ testDir: 'tests/real', timeout: 600_000, workers: 1, outputDir: 'dist/test-results', preserveOutput: 'never', reporter: [['list']] })
