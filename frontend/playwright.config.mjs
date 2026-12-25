import { defineConfig } from '@playwright/test'

const baseURL = 'http://127.0.0.1:8765'
export default defineConfig({
  testDir: 'e2e',
  workers: 1,
  forbidOnly: !!process.env.CI,
  reporter: 'list',
  use: {
    baseURL,
    browserName: 'chromium',
    launchOptions: { executablePath: process.env.CHROMIUM_PATH },
    locale: 'ru-RU',
    viewport: { width: 390, height: 844 },
  },
  webServer: {
    command: 'cd ../web && python -m tests.miniapp_e2e',
    url: baseURL,
    timeout: 60000,
  },
})
