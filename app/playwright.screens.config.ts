// Screenshots for docs/screens, with made-up data only.
import { defineConfig } from '@playwright/test'

export default defineConfig({ testDir: 'tests/screens', timeout: 240_000, workers: 2, fullyParallel: true, outputDir: 'dist/test-results', reporter: [['list']] })
