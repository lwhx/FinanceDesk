import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { version } from './package.json'

const sha = process.env.FINANCEDESK_REVISION || ''
const revision = /^[0-9a-f]{40}$/.test(sha) ? sha : null
export default defineConfig({
  define: { __BUILD_REVISION__: JSON.stringify(revision) },
  plugins: [vue(), {
    name: 'financedesk-build-info',
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: 'build-info.json', source: JSON.stringify({ version, revision }) })
    },
  }],
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  build: {
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/echarts') || id.includes('node_modules/zrender')) return 'vendor-echarts'
          if (id.includes('node_modules/naive-ui')) return 'vendor-naive'
          if (id.includes('node_modules/vue') || id.includes('node_modules/@vue')) return 'vendor-vue'
        }
      }
    }
  }
})
