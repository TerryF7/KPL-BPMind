import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const dist = fileURLToPath(new URL("../dist/", import.meta.url));
const read = path => readFileSync(join(dist, path), "utf8");
const catalog = "hero-data/catalog.json";
const heroes = JSON.parse(read(catalog)).heroes;
assert(heroes.length && heroes.every(hero => hero.avatar.startsWith("https://game-1255653016.file.myqcloud.com/")),
  "The Pages catalog must use official portrait URLs");

const teams = JSON.parse(read("team-data/index.json")).teams;
assert(teams.length > 0, "Missing team directory");
const mark = read("index.html").match(/href="[^"]*?(assets\/mark-[\w-]+\.svg)"/)?.[1];
assert(mark, "Missing the simulator icon");
const required = new Set(["index.html", mark, "game-icons/honor-of-kings.png", catalog,
  "team-data/index.json", ...teams.map(team => "team-data/" + team.id + ".json")]);
const localOnly = /\/api\/ai\b|bpmind:ai-|X-BPMind-|api\.openai\.com|openrouter\.ai|#ai\b|\bhash["']?\s*:\s*["']ai["']|AI\s*辅助|BP 咨询|本手推荐|胜率预测|\.ai-workspace|\.bp-ai-dock|\.model-settings/i;

for (const entry of readdirSync(dist, { recursive: true, withFileTypes: true })) {
  if (entry.isDirectory()) continue;
  const path = relative(dist, join(entry.parentPath, entry.name)).replaceAll("\\", "/");
  assert(entry.isFile(), "Unexpected link or device: " + path);
  assert(required.delete(path) || /^assets\/[\w.-]+\.(js|css)$/.test(path), "Unexpected Pages file: " + path);
  if (/\.(html|js|css)$/.test(path)) assert(!localOnly.test(read(path)), "Local AI feature found in " + path);
}
assert.equal(required.size, 0, "Missing Pages files: " + [...required].join(", "));
console.log("Verified the static simulator, %d heroes and %d team files.", heroes.length, teams.length);
