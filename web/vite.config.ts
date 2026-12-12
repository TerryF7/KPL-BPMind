import { defineConfig } from "vite";
import { teamData } from "./teamData";

export default defineConfig({
  plugins: [teamData()],
  server: {
    proxy: {
      "/api/ai/": "http://127.0.0.1:8000",
    },
  },
  preview: { proxy: {} },
});
