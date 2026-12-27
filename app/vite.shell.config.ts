// Electron main process and preload script.
import { defineConfig } from 'vite'

export default defineConfig({
  build: {
    outDir: 'dist/shell', target: 'node24', ssr: true, minify: false, copyPublicDir: false,
    rollupOptions: {
      input: { main: 'electron/main.ts', preload: 'electron/preload.ts' },
      external: ['electron', /^node:/],
      output: { format: 'cjs', entryFileNames: '[name].cjs' },
    },
  },
})
