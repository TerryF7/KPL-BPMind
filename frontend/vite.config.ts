import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import { teamDataPlugin } from "./vite/teamDataPlugin.ts";

const asset = (path: string) => fileURLToPath(new URL(path, import.meta.url));
const catalog = "hero-data/catalog.json";

function simulatorAssets(): Plugin {
  return {
    name: "kpl-simulator-assets",
    configureServer(server) {
      server.middlewares.use(server.config.base + catalog, (_req, res, next) => {
        if (existsSync(asset("public/" + catalog))) return next();
        res.setHeader("Content-Type", "application/json; charset=utf-8");
        res.end(readFileSync(asset("pages/" + catalog)));
      });
    },
    generateBundle() {
      for (const id of this.getModuleIds()) {
        if (id.includes("/src/assistant/")) this.error("Local assistant imported by the static site: " + id);
      }
      // Never copy a local portrait cache or an unrelated file from public/.
      const icon = "game-icons/honor-of-kings.png";
      this.emitFile({ type: "asset", fileName: catalog, source: readFileSync(asset("pages/" + catalog)) });
      this.emitFile({ type: "asset", fileName: icon, source: readFileSync(asset("public/" + icon)) });
    },
  };
}

function prepareDatabase() {
  const python = process.platform === "win32" ? "python" : "python3";
  return execFileSync(python, ["-X", "utf8", asset("../scripts/check_kpl.py"), "--print-path"], {
    encoding: "utf8", stdio: ["ignore", "pipe", "inherit"],
  }).trim();
}

export default defineConfig({
  plugins: [teamDataPlugin(prepareDatabase), simulatorAssets()],
  build: { copyPublicDir: false },
  server: {
    fs: { deny: [".env", ".env.*", "*.{crt,pem}", "**/.git/**", "**/data/**"] },
    proxy: { "/api/ai/": "http://127.0.0.1:8000" },
  },
  preview: { proxy: {} },
});
