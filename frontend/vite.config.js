import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import tailwindcss from '@tailwindcss/vite'

const BUILD_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self';"

function cspMetaPlugin() {
  return {
    name: 'meetflow-build-csp',
    apply: 'build',
    transformIndexHtml() {
      return [
        {
          tag: 'meta',
          attrs: {
            'http-equiv': 'Content-Security-Policy',
            content: BUILD_CSP,
          },
          injectTo: 'head',
        },
      ]
    },
  }
}

const API_PROXY_TARGET = process.env.BACKEND_PROXY_TARGET || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss(), cspMetaPlugin()],
  server: {
    proxy: {
      '/health': API_PROXY_TARGET,
      '/api': API_PROXY_TARGET,
    },
  },
})
