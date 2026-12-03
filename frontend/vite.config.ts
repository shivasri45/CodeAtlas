import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const backend = process.env.CODEATLAS_DEV_BACKEND || 'http://127.0.0.1:8000'
const proxy = { '/api': backend, '/health': backend }

export default defineConfig({
  plugins: [react()],
  server: { proxy },
  preview: { proxy },
  // Monaco is loaded only when Intelligence opens and has a standalone worker.
  build: { chunkSizeWarningLimit: 2400 },
})
