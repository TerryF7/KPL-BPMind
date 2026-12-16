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

const { teams, leagues } = JSON.parse(read("team-data/index.json"));
assert(teams.length > 0, "Missing team directory");
for (const team of teams) {
  const matches = JSON.parse(read(`team-data/${team.id}.json`));
  assert.equal(matches.length, team.matches);
  for (const match of matches) {
    for (const game of match.games) {
      const url = new URL(game.sourceUrl);
      if (game.battleId === null) {
        assert.equal(url.origin, "https://apps.game.qq.com");
        assert.equal(game.id, `report:${url.searchParams.get("id")}:${game.number}`);
      } else {
        assert.equal(url.origin, "https://prod.comp.smoba.qq.com");
        assert.equal(game.id, `api:${game.battleId}`);
        assert.equal(url.searchParams.get("battle_id"), game.battleId);
      }
    }
  }
}
const mark = read("index.html").match(/href="[^"]*?(assets\/mark-[\w-]+\.svg)"/)?.[1];
assert(mark, "Missing the simulator icon");
const required = new Set(["index.html", mark, "game-icons/honor-of-kings.png", catalog,
  "team-data/index.json", ...teams.map(team => "team-data/" + team.id + ".json")]);
const events = JSON.parse(read("analytics-data/index.json"));
assert(events.length && new Set(events.map(e => e.league)).size === events.length, "Invalid tournament index");
assert.deepEqual(new Set(events.map(e => e.league)), new Set(leagues.map(l => l.id)),
  "Tournament analytics must cover every league in team history");
required.add("analytics-data/index.json");
required.add("analytics-data/lanes.json");
const lanes = JSON.parse(read("analytics-data/lanes.json"));
const tournament = events.find(e => e.league === lanes.league);
assert(tournament && lanes.games > 0 && lanes.games <= tournament.regular, "Invalid lane sample");
assert(/^\d{4}年全年赛事$/.test(lanes.annual.name) && lanes.annual.games >= 0, "Invalid annual lane sample");
for (const sample of [lanes, lanes.annual]) {
  for (const lane of ["对抗路", "打野", "中路", "发育路", "游走"]) {
    assert.equal(Object.values(sample.counts).reduce((sum, counts) => sum + (counts[lane] ?? 0), 0), sample.games * 2);
  }
}
for (const event of events) {
  assert(/^\d+$/.test(event.league) && event.regular + event.blind === event.games &&
    event.blue >= 0 && event.blue <= event.games, "Invalid event: " + event.league);
  const file = "analytics-data/" + event.league + ".json";
  required.add(file);
  const data = JSON.parse(read(file));
  assert.deepEqual(Object.keys(data).sort(), ["allies", "heroes", "mastery", "opponents", "players", "teams"]);
  assert.equal(data.teams.length, event.entrants);
  assert.equal(new Set(data.teams.map(t => t.team)).size, event.entrants);
  assert.equal(data.teams.reduce((n, t) => n + t.series, 0), event.series * 2);
  assert.equal(data.teams.reduce((n, t) => n + t.series_wins, 0), event.series);
  assert.equal(data.teams.reduce((n, t) => n + t.games, 0), event.games * 2);
  assert.equal(data.players.reduce((n, p) => n + p.games, 0), event.games * 10);
  assert.equal(data.mastery.reduce((n, m) => n + m.games, 0), event.regular * 10);
  for (const team of data.teams) {
    assert(teams.some(t => t.id === team.team && (t.sourceName ?? t.name) === team.name),
      "Mismatched team directory entry for " + team.name);
    const roster = data.players.filter(p => p.team === team.team);
    assert.equal(roster.reduce((n, p) => n + p.games, 0), team.games * 5);
    assert.equal(roster.reduce((n, p) => n + p.wins, 0), team.wins * 5);
  }
  assert.equal(data.heroes.length, event.hero_count);
  const countsFile = "analytics-data/bp/" + event.league + ".json";
  required.add(countsFile);
  const counts = JSON.parse(read(countsFile));
  assert.equal(Object.keys(counts).length, event.hero_count);
  for (const h of data.heroes) assert.equal(counts[h.hero], h.picks + h.bans, countsFile + " hero " + h.hero);
  assert.equal(data.heroes.reduce((sum, h) => sum + h.picks, 0), event.regular * 10);
  assert.equal(data.heroes.reduce((sum, h) => sum + h.blind_picks, 0), event.blind * 10);
  assert.equal(data.allies.reduce((sum, pair) => sum + pair[2], 0), event.regular * 20);
  assert.equal(data.opponents.reduce((sum, pair) => sum + pair[2], 0), event.regular * 25);
}
const localOnly = /\/api\/ai\b|bpmind:ai-|X-BPMind-|api\.openai\.com|openrouter\.ai|api\.deepseek\.com|maas\.qianwenaiapi\.com|模型连接|API Key|BP 咨询|赛事问答|本手推荐|胜率预测|双选评审|多\s*Agent\s*评审|draftReview|pairReview|\.draft-review|\.pair-review|\.ai-workspace|\.bp-ai-dock|\.model-settings/i;

let hasLocalGuide = false;
for (const entry of readdirSync(dist, { recursive: true, withFileTypes: true })) {
  if (entry.isDirectory()) continue;
  const path = relative(dist, join(entry.parentPath, entry.name)).replaceAll("\\", "/");
  assert(entry.isFile(), "Unexpected link or device: " + path);
  assert(required.delete(path) || /^assets\/[\w.-]+\.(js|css)$/.test(path), "Unexpected Pages file: " + path);
  if (/\.(html|js|css)$/.test(path)) {
    const source = read(path);
    assert(!localOnly.test(source), "Local AI feature found in " + path);
    if (path.endsWith(".js") && source.includes("AI 辅助需在本地版运行") && source.includes("KPL-BPMind#快速开始")) {
      hasLocalGuide = true;
    }
  }
}
assert(hasLocalGuide, "Missing the local setup guide on Pages");
assert.equal(required.size, 0, "Missing Pages files: " + [...required].join(", "));
console.log("Verified the static simulator, %d heroes, %d team files and %d tournaments.", heroes.length, teams.length, events.length);
