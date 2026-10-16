import { defineConfig } from '@playwright/test'
const backendPort = Number(process.env.E2E_BACKEND_PORT ?? 8002)
const frontendPort = Number(process.env.E2E_FRONTEND_PORT ?? 5176)
export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  workers: 1,
  timeout: 30000,
  reporter: 'list',
  use: {
    baseURL: `http://127.0.0.1:${frontendPort}`,
    viewport: { width: 1440, height: 1000 },
    headless: true,
    reducedMotion: 'reduce',
    trace: 'off',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      command: `E2E_PORT=${backendPort} ../backend/.venv/bin/python ../backend/tests/e2e_server.py`,
      url: `http://127.0.0.1:${backendPort}/api/v1/health`,
      reuseExistingServer: false,
      timeout: 60000,
    },
    {
      command: `npm run dev -- --port ${frontendPort} --strictPort`,
      env: { API_PROXY_TARGET: `http://127.0.0.1:${backendPort}` },
      url: `http://127.0.0.1:${frontendPort}`,
      reuseExistingServer: false,
    },
  ],
})
