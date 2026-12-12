import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => ({
  plugins: [react(), {
    name: 'legacy-review-entry',
    apply: 'build',
    transformIndexHtml: {
      order: 'pre',
      handler(html, { path }) {
        if (mode !== 'legacy' || path !== '/index.html') return html
        return html
          .replace('<meta name="local-console" content="true" />', '')
          .replace('src="/console/local.jsx"', 'src="/src/main.tsx"')
      },
    },
  }],
  build: { rollupOptions: { input: ['index.html', 'console/index.html'] } },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test-setup.ts',
    css: true,
  },
}))
