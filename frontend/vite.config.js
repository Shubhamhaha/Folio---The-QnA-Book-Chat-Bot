import { createReadStream, readdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, extname, join } from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

function pdfReaderAssets() {
  const require = createRequire(import.meta.url)
  const root = dirname(require.resolve('pdfjs-dist/package.json'))
  const files = new Map()
  for (const folder of ['wasm', 'cmaps', 'iccs', 'standard_fonts']) {
    const directory = join(root, folder)
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      if (entry.isFile()) files.set('pdfjs/' + folder + '/' + entry.name, join(directory, entry.name))
    }
  }
  return {
    name: 'folio-pdf-assets',
    configureServer(server) {
      const base = server.config.base
      server.middlewares.use((request, response, next) => {
        const path = request.url?.split('?')[0]
        const file = path?.startsWith(base) ? files.get(path.slice(base.length)) : undefined
        if (!file || request.method !== 'GET') return next()
        const mime = { '.wasm': 'application/wasm', '.js': 'text/javascript' }
        response.setHeader('Content-Type', mime[extname(file)] || 'application/octet-stream')
        createReadStream(file).on('error', next).pipe(response)
      })
    },
    generateBundle() {
      for (const [fileName, path] of files) {
        this.emitFile({ type: 'asset', fileName, source: readFileSync(path) })
      }
    },
  }
}

export default defineConfig({
  plugins: [react(), pdfReaderAssets()],
  server: {
    host: '127.0.0.1',
    port: 5174,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8002',
        changeOrigin: true,
      }
    }
  }
})
