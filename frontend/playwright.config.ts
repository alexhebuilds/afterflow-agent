import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  workers: 1,
  timeout: 30000,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:5176',
    viewport: { width: 1440, height: 1000 },
    headless: true,
    reducedMotion: 'reduce',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      command: '../backend/.venv/bin/python ../backend/tests/e2e_server.py',
      url: 'http://127.0.0.1:8002/api/v1/health',
      reuseExistingServer: false,
      timeout: 60000,
    },
    {
      command: 'npm run dev -- --port 5176 --strictPort',
      env: { API_PROXY_TARGET: 'http://127.0.0.1:8002' },
      url: 'http://127.0.0.1:5176',
      reuseExistingServer: false,
    },
  ],
})
