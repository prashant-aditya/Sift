import react from '@vitejs/plugin-react'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

/**
 * One proxy entry per backend: /svc/<id>/* -> <ID>_UPSTREAM/*.
 * The Origin header is removed so the backend sees a same-origin call and
 * needs no CORS change for local work.
 */
const UPSTREAMS: Record<string, { env: string; fallback: string }> = {
  sift: { env: 'SIFT_UPSTREAM', fallback: 'http://localhost:8000' },
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const proxy = Object.fromEntries(
    Object.entries(UPSTREAMS).map(([id, upstream]) => [
      `/svc/${id}`,
      {
        target: env[upstream.env] || upstream.fallback,
        changeOrigin: true,
        rewrite: (path: string) => path.slice(`/svc/${id}`.length) || '/',
        configure: (server: { on: (event: 'proxyReq', fn: (req: { removeHeader: (name: string) => void }) => void) => void }) => {
          server.on('proxyReq', (req) => req.removeHeader('origin'))
        },
      },
    ]),
  )
  return {
    plugins: [react()],
    server: { port: 5174, strictPort: false, proxy },
    preview: { port: 4174, proxy },
    test: {
      environment: 'node',
      include: ['src/**/*.test.{ts,tsx}'],
    },
  }
})
