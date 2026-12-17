import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'DEJAOPS_')
  const proxy = {
    '/api': {
      target: env.DEJAOPS_PROXY_TARGET || 'http://127.0.0.1:8000',
      rewrite: (path: string) => path.replace(/^\/api(?=\/|$)/, ''),
    },
  }
  return { plugins: [react()], server: { proxy }, preview: { proxy } }
})
