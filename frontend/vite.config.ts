import { defineConfig } from "vitest/config";
import { loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => ({
  // FastAPI serves the build under /static/; a standalone host (Vercel, Netlify) sets VITE_BASE=/.
  base: loadEnv(mode, ".", "VITE_").VITE_BASE || "/static/",
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("/node_modules/react/") || id.includes("/node_modules/react-dom/") || id.includes("/node_modules/scheduler/")) return "react";
          if (id.includes("/node_modules/")) return "charts";
        },
      },
    },
  },
  test: { environment: "jsdom", globals: true },
}));
