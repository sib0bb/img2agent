import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  build: { outDir: 'dist/ui', target: 'es2024', modulePreload: false, assetsInlineLimit: 0, chunkSizeWarningLimit: 900 },
  test: { setupFiles: ['tests/unit/setup.ts'], include: ['tests/unit/**/*.test.{ts,tsx}'] },
})
