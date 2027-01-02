import { defineConfig, devices } from "@playwright/test"

// Layout checks in a real browser (jsdom has no layout). The app is built as prod and the API is mocked
// in the tests, so no backend is needed. The port is not one of the developer's running environments.
const URL = "http://127.0.0.1:5199"

export default defineConfig({
  testDir: "./e2e",
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? "github" : "list",
  use: { ...devices["Desktop Chrome"], baseURL: URL },
  webServer: {
    command: "vite build --outDir e2e-dist && vite preview --outDir e2e-dist --host 127.0.0.1 --port 5199 --strictPort",
    url: URL,
    env: { VITE_STAGE: "prod", VITE_BACKEND_API_URL: URL },
    reuseExistingServer: false,
    timeout: 180_000,
  },
})
