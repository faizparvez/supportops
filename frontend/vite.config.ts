/// <reference types="vitest/config" />
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The API as uvicorn serves it. Not "localhost", which can resolve to IPv6 on Windows.
const API = 'http://127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  // The image serves the built SPA under /app (backend api/spa.py), so every built asset URL
  // must start with /app/. scripts/check_spa_base.sh checks the build for this. The API paths
  // below are absolute, which base doesn't rewrite.
  base: '/app/',
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': path.resolve(import.meta.dirname, './src') },
  },
  server: {
    port: 5173,
    strictPort: true, // fail instead of moving to a port the docs don't mention
    // The browser sees one origin, so the SameSite=Lax session cookie just works (ADR-0024).
    // These match by prefix, which is why the SPA's own pages live under /app.
    proxy: {
      '/auth': API,
      '/demo': API,
      '/orders': API,
      '/documents': API,
      '/health': API,
      '/conversations': API,
      '/chat': API,
      '/admin': API,
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
  },
})
