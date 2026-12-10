
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// The UI always calls /api/*. In dev, Vite proxies that to the backend; in the container,
// nginx does the same. So there is one origin and no CORS to configure.
const backend = process.env.CAREFLOW_BACKEND_URL ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.FRONTEND_PORT ?? 5173),
    strictPort: true,
    proxy: { "/api": { target: backend, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, "") } },
  },
  test: { environment: "jsdom", globals: true, setupFiles: ["./src/test/setup.ts"], css: false },
});
