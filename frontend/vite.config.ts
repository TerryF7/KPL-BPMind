import { execFile, execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import type { BPCounts, Report } from "./src/analytics/model.ts";
import { teamDataPlugin } from "./vite/teamDataPlugin.ts";

const asset = (path: string) => fileURLToPath(new URL(path, import.meta.url));
const catalog = "hero-data/catalog.json";

function simulatorAssets(localApp: boolean): Plugin {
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
        if (!localApp && id.includes("/src/assistant/")) this.error("Local assistant imported by the static site: " + id);
      }
      // Never copy a local portrait cache or an unrelated file from public/.
      const icon = "game-icons/honor-of-kings.png";
      this.emitFile({ type: "asset", fileName: catalog, source: readFileSync(asset("pages/" + catalog)) });
      this.emitFile({ type: "asset", fileName: icon, source: readFileSync(asset("public/" + icon)) });
    },
  };
}

const python = process.platform === "win32" ? "python" : "python3";

function bpCounts(report: Report): BPCounts {
  return Object.fromEntries(report.heroes.map(h => [h.hero, h.picks + h.bans]));
}

function tournamentData(): Plugin {
  const cwd = asset("../");
  const args = ["-X", "utf8", "-m", "analytics.web"];
  return {
    name: "kpl-tournament-data",
    configureServer(server) {
      server.middlewares.use(server.config.base + "analytics-data", (req, res) => {
        const path = req.url ?? "";
        const league = /^\/bp\/([0-9]{1,12})\.json$/.exec(path)?.[1];
        const key = league ?? /^\/(index|lanes|[0-9]{1,12})\.json$/.exec(path)?.[1];
        if (!key || req.method !== "GET") {
          res.writeHead(404).end();
          return;
        }
        const child = execFile(python, [...args, key],
          { cwd, encoding: "utf8", maxBuffer: 2 ** 21 }, (error, json) => {
            if (res.destroyed) return;
            res.setHeader("Content-Type", "application/json; charset=utf-8");
            res.setHeader("Cache-Control", "no-store");
            try {
              if (error) throw error;
              if (json.trim() === "null") return res.writeHead(404).end("null");
              res.end(league ? JSON.stringify(bpCounts(JSON.parse(json))) : json);
            } catch (cause) {
              server.config.logger.error(String(cause));
              res.writeHead(500).end("null");
            }
          });
        res.on("close", () => { if (!res.writableEnded) child.kill(); });
      });
    },
    generateBundle() {
      const json = execFileSync(python, [...args, "all"], {
        cwd, encoding: "utf8", maxBuffer: 32 * 1024 * 1024, stdio: ["ignore", "pipe", "inherit"],
      });
      for (const [key, data] of Object.entries(JSON.parse(json))) {
        this.emitFile({ type: "asset", fileName: `analytics-data/${key}.json`, source: JSON.stringify(data) });
        if (/^\d+$/.test(key)) {
          this.emitFile({ type: "asset", fileName: `analytics-data/bp/${key}.json`, source: JSON.stringify(bpCounts(data as Report)) });
        }
      }
    },
  };
}

function prepareDatabase() {
  return execFileSync(python, ["-X", "utf8", asset("../scripts/check_kpl.py"), "--print-path"], {
    encoding: "utf8", stdio: ["ignore", "pipe", "inherit"],
  }).trim();
}

export default defineConfig(({ mode }) => ({
  plugins: [teamDataPlugin(prepareDatabase), tournamentData(), simulatorAssets(mode === "local-app")],
  build: { copyPublicDir: false },
  server: {
    fs: { deny: [".env", ".env.*", "*.{crt,pem}", "**/.git/**", "**/data/**"] },
    proxy: { "/api/ai/": "http://127.0.0.1:8000" },
  },
  preview: { proxy: {} },
}));
