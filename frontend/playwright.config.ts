import { defineConfig } from '@playwright/test'

// CHROMIUM_PATH points at an installed browser when it is older than the one Playwright asks for.
export default defineConfig({
  testDir: 'tests',
  outputDir: 'node_modules/.cache/playwright',
  fullyParallel: true,
  workers: 2,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  use: {
    baseURL: 'http://localhost:5198',
    viewport: { width: 1280, height: 800 },
    // The silk stands still, so the tests measure behaviour and not the software renderer.
    contextOptions: { reducedMotion: 'reduce' },
    permissions: ['microphone'],
    launchOptions: {
      executablePath: process.env.CHROMIUM_PATH || undefined,
      args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
    },
  },
  // The built app, not the dev server: a cold dev server reloads the page in the middle of a test.
  webServer: {
    command: 'npx vite build --mode fixtures --outDir node_modules/.cache/fixtures --emptyOutDir && npx vite preview --outDir node_modules/.cache/fixtures --port 5198 --strictPort',
    url: 'http://localhost:5198',
    timeout: 180_000,
  },
})
