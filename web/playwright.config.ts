import {defineConfig} from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  timeout: 45_000,
  use: {baseURL: process.env.SW_E2E_BASE_URL ?? "http://127.0.0.1:3000", browserName: "chromium"},
  reporter: "list",
});
