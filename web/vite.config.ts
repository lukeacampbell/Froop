import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import { versionPlugin } from "./scripts/served-version.mjs";

export default defineConfig({
  // WEB-T16 criterion 3: every build carries version.json, so a deploy can check what CloudFront serves.
  plugins: [react(), versionPlugin(process.env)],
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
