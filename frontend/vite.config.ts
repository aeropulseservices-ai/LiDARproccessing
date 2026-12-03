import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, proxy API and tiles to a running stack (docker compose up).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://localhost:8080",
      "/tiles": "http://localhost:8080",
    },
  },
});
