import { defineConfig } from 'vite'

const server = 'http://127.0.0.1:7871'

export default defineConfig({
  build: { target: 'esnext' },
  server: {
    port: 5181,
    proxy: { '/c': server, '/api': server, '/rig': server, '/bg': server, '/music': server },
  },
})
