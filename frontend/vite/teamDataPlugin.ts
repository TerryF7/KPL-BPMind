import { existsSync, statSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import type { Plugin } from "vite";
import { compareClubs, matchTeams, type HistoryGame, type HistoryMatch, type Lineup, type TeamIndex } from "../src/teams/teamHistoryModel.ts";
import teamProfiles from "./teamProfiles.json" with { type: "json" };

const laneOrder = ["对抗路", "打野", "中路", "发育路", "游走"];
// Tencent's public schedule identifies each team_icon by team_id, including namesakes.
const profiles = new Map<string, { name: string; logo: string; pinyin?: string }>(Object.entries(teamProfiles));

function lineup(team: string | null): Lineup {
  return { team, picks: [], bans: [] };
}

// Read only the published tables. Local archives stay out of the site.
export function readTeamFiles(db: DatabaseSync) {
  const games = new Map<string, HistoryGame>();
  const matches = new Map<string, HistoryMatch>();
  const leagues = new Map<string, string>();
  const names = new Map<string, string>();
  const heroes: Record<string, string> = {};
  // Old releases have no review view. Keep their raw flags until the release is upgraded.
  const resolved = new Set<string>();
  if (db.prepare("SELECT 1 FROM sqlite_schema WHERE type='view' AND name='schedule_issues'").get()) {
    for (const row of db.prepare("SELECT game_id FROM schedule_issues WHERE resolved = 1").iterate()) {
      resolved.add(String(row.game_id));
    }
  }
  const rows = db.prepare(`
    SELECT game_id, match_id, league_id, league_name, stage, series_start, bo, game_number,
           blue_team_id, blue_team, red_team_id, red_team, win_camp, duration_ms,
           is_peak_showdown, bp_coverage, issue_flags
    FROM games ORDER BY series_start DESC, match_id DESC, game_number IS NULL, game_number, game_id
  `);
  for (const row of rows.iterate()) {
    if (!leagues.has(row.league_id)) leagues.set(row.league_id, row.league_name);
    for (const [id, name] of [[row.blue_team_id, row.blue_team], [row.red_team_id, row.red_team]]) {
      if (id && name && !names.has(id)) names.set(id, name);
    }
    let match = matches.get(row.match_id);
    if (!match) {
      match = { id: row.match_id, league: row.league_id, stage: row.stage, date: row.series_start?.slice(0, 10) ?? "",
        bo: row.bo, flagged: false, games: [] };
      matches.set(row.match_id, match);
    }
    if (row.issue_flags && !resolved.has(row.game_id)) match.flagged = true;
    const game: HistoryGame = {
      id: row.game_id, number: row.game_number, winner: row.win_camp,
      seconds: row.duration_ms == null ? null : Math.floor(row.duration_ms / 1000),
      coverage: row.is_peak_showdown ? "blind_pick" : row.bp_coverage,
      blue: lineup(row.blue_team_id), red: lineup(row.red_team_id),
    };
    games.set(game.id, game);
    match.games.push(game);
  }

  function side(id: string, camp: number) {
    const game = games.get(id)!;
    return camp === 1 ? game.blue : game.red;
  }
  for (const row of db.prepare("SELECT game_id, camp, hero_id, hero_name, player_name, position_name FROM lineups").iterate()) {
    heroes[row.hero_id] = row.hero_name;
    side(row.game_id, row.camp).picks.push([row.hero_id, row.player_name, row.position_name]);
  }
  // Group bans by camp. Source array indices do not certify lock order.
  for (const row of db.prepare("SELECT game_id, camp, hero_id, hero_name FROM bp_actions WHERE action = 'ban' ORDER BY game_id, hero_id").iterate()) {
    if (row.hero_id) heroes[row.hero_id] = row.hero_name;
    side(row.game_id, row.camp).bans.push(row.hero_id);
  }
  for (const game of games.values()) {
    for (const team of [game.blue, game.red]) {
      team.picks.sort((a, b) => (a[2] ? laneOrder.indexOf(a[2]) : 5) - (b[2] ? laneOrder.indexOf(b[2]) : 5));
    }
  }

  const byTeam = new Map<string, HistoryMatch[]>();
  const dates = [];
  for (const match of matches.values()) {
    if (match.date) dates.push(match.date);
    for (const id of matchTeams(match)) {
      if (!byTeam.has(id)) byTeam.set(id, []);
      byTeam.get(id)!.push(match);
    }
  }
  const files = new Map<string, string>();
  const duplicates = new Set<string>();
  const seen = new Set<string>();
  for (const name of names.values()) {
    if (seen.has(name)) duplicates.add(name);
    seen.add(name);
  }
  // A finals bracket covers only a subset of the latest regular-season field.
  const season = Array.from(leagues).find(([, name]) => /KPL.*[春夏秋冬]季赛$/.test(name));
  const teams = Array.from(byTeam, ([id, history]) => {
    files.set(id, JSON.stringify(history));
    const name = names.get(id) ?? `战队 ${id}`;
    const profile = profiles.get(id);
    const identity = profile?.name === name ? profile : undefined;
    return {
      id, name: duplicates.has(name) ? `${name} · ${id}` : name, logo: identity?.logo, pinyin: identity?.pinyin,
      matches: history.length, kpl: history.some(match => match.league === season?.[0]),
    };
  });
  const index: TeamIndex = {
    teams: teams.sort(compareClubs), kplSeason: season?.[1] ?? "",
    leagues: Array.from(leagues, ([id, name]) => ({ id, name })), heroes,
    firstDay: dates.at(-1) ?? "", lastDay: dates[0] ?? "",
  };
  files.set("index", JSON.stringify(index));
  return files;
}

function releaseFiles(database: string) {
  const db = new DatabaseSync(database, { readOnly: true });
  try { return readTeamFiles(db); }
  finally { db.close(); }
}

export function teamDataPlugin(database: string): Plugin {
  return {
    name: "kpl-team-data",
    buildStart() {
      if (!existsSync(database)) {
        this.error("缺少本地比赛库，请将 KPL v1.0.0 核验版放在 data/kpl-release/kpl-data.sqlite3");
      }
    },
    configureServer(server) {
      let cache: { modified: number; files: Map<string, string> } | undefined;
      server.middlewares.use(server.config.base + "team-data", (req, res, next) => {
        const key = /^\/(index|\d+)\.json(?:\?.*)?$/.exec(req.url ?? "")?.[1];
        if (!key) return next();
        const modified = statSync(database).mtimeMs;
        if (cache?.modified !== modified) cache = { modified, files: releaseFiles(database) };
        const json = cache.files.get(key);
        if (!json) return next();
        res.setHeader("Content-Type", "application/json; charset=utf-8");
        res.setHeader("Cache-Control", "no-cache");
        res.end(json);
      });
    },
    generateBundle() {
      for (const [key, source] of releaseFiles(database)) {
        this.emitFile({ type: "asset", fileName: `team-data/${key}.json`, source });
      }
    },
  };
}
