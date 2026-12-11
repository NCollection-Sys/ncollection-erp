// Isolated Odoo 19 dev server (VPS private network, reached through an SSH tunnel). Never production.
import { defineConfig, devices } from '@playwright/test';
export default defineConfig({
  testDir: './tests/owner_directive',
  timeout: 420_000,
  expect: { timeout: 10_000 },
  workers: 1,
  reporter: [['list']],
  outputDir: './test-results/owner_directive',
  use: {
    baseURL: process.env.NC_DEV19_URL || 'http://localhost:8279',
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
    trace: 'off',
    actionTimeout: 15_000,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], channel: 'chrome', viewport: { width: 1440, height: 900 } } }],
});
