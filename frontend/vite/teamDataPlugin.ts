import { statSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import type { Plugin } from "vite";
import { compareClubs, kplClubIds, matchTeams, seriesTeamKey, type HistoryGame, type HistoryMatch, type Lineup, type TeamIndex } from "../src/teams/teamHistoryModel.ts";
import teamProfiles from "../src/data/profiles/teams.json" with { type: "json" };

const laneOrder = ["对抗路", "上路", "打野", "中路", "发育路", "下路", "游走"];
function laneRank(lane: string | null) {
  const rank = lane ? laneOrder.indexOf(lane) : -1;
  return rank < 0 ? laneOrder.length : rank;
}

// Tencent's public schedule identifies each team_icon by team_id, including namesakes.
const profiles = new Map<string, { name: string; logo: string; pinyin?: string }>(Object.entries(teamProfiles));

function lineup(team: string | null, name: string | null): Lineup {
  return { team, name: !team && name ? name : undefined, picks: [], bans: [] };
}

// SQL projections from the pinned release, including null IDs on report-backed games.
type GameRow = {
  game_key: string; game_id: string | null; source_url: string; match_key: string; match_id: string | null;
  league_id: string; league_name: string; unregistered: string | null;
  stage_name: string | null; start_time: string | null; bo: number; game_number: number | null;
  blue_team_id: string | null; red_team_id: string | null;
  blue_team_name: string | null; red_team_name: string | null;
  win_camp: HistoryGame["winner"]; duration_ms: number | null; bp_status: HistoryGame["coverage"];
  order_status: string; pick_count: number; ban_count: number; incomplete: number;
};
type ActionRow = { game_key: string; camp: number; hero_id: string | null; hero_name: string | null };
type PickRow = ActionRow & {
  hero_id: string; hero_name: string; player_name: string | null; position_name: string | null;
};

function readHeroes(db: DatabaseSync) {
  // The release normally has one name per ID. Only aliases need the full export's
  // tie-break: the last named ban, falling back to the last lineup entry.
  const rows = db.prepare(`
    SELECT DISTINCT hero_id, hero_name FROM lineups
    UNION ALL
    SELECT DISTINCT hero_id, hero_name FROM bp_actions NOT INDEXED WHERE action = 'ban'
  `);
  const alias = db.prepare(`
    SELECT coalesce(
      (SELECT hero_name FROM bp_actions WHERE hero_id = ? AND action = 'ban' AND hero_name <> ''
       ORDER BY game_key DESC, order_min DESC LIMIT 1),
      (SELECT hero_name FROM lineups WHERE hero_id = ? ORDER BY rowid DESC LIMIT 1)
    ) AS name
  `);
  const heroes: Record<string, string> = {};
  for (const { hero_id, hero_name } of rows.iterate() as Iterable<Pick<ActionRow, "hero_id" | "hero_name">>) {
    if (!hero_id || !hero_name) continue;
    heroes[hero_id] = heroes[hero_id] && heroes[hero_id] !== hero_name
      ? alias.get(hero_id, hero_id)!.name as string : hero_name;
  }
  return heroes;
}

// Select whole series, including any inconsistent games that need to be flagged.
function readMatches(db: DatabaseSync, team?: string) {
  const games = new Map<string, HistoryGame>();
  const matches = new Map<string, HistoryMatch>();
  const leagues = new Map<string, string>();
  const names = new Map<string, string>();
  const series = team?.startsWith("series-") ? team.slice("series-".length).replace("-", ":") : undefined;
  const filter = series ? "WHERE m.match_key = ?" : team
    ? "WHERE m.match_key IN (SELECT match_key FROM games WHERE blue_team_id = ? OR red_team_id = ?)" : "";
  const params = series ? [series] : team ? [team, team] : [];
  // match_data_issues describes the original feed. Check the reviewed scores and official game numbers.
  const rows = db.prepare(`
    SELECT g.game_key, g.game_id, g.source_url, m.match_key, m.match_id,
           league_id, l.league_name, m.stage_name, m.start_time, m.bo, g.game_number,
           CASE WHEN m.team1_id IS NULL THEN m.team1_name
                WHEN m.team2_id IS NULL THEN m.team2_name END AS unregistered,
           g.blue_team_id, g.blue_team_name, g.red_team_id, g.red_team_name, g.win_camp, g.duration_ms,
           g.bp_status, g.order_status, g.pick_count, g.ban_count,
           (count(*) OVER series IS NOT (m.team1_score + m.team2_score)
            OR sum((CASE g.win_camp WHEN 1 THEN g.blue_team_id ELSE g.red_team_id END) IS m.team1_id)
               OVER series IS NOT m.team1_score
            OR NOT ((g.blue_team_id IS m.team1_id AND g.red_team_id IS m.team2_id)
                 OR (g.blue_team_id IS m.team2_id AND g.red_team_id IS m.team1_id))) AS incomplete
    FROM games g JOIN matches m USING (match_key) JOIN leagues l USING (league_id)
    ${filter}
    WINDOW series AS (PARTITION BY m.match_key)
    ORDER BY m.start_time DESC, m.match_key DESC, g.game_number IS NULL, g.game_number, g.game_key
  `);
  for (const row of rows.iterate(...params) as Iterable<GameRow>) {
    if (!leagues.has(row.league_id)) leagues.set(row.league_id, row.league_name);
    for (const [id, name] of [[row.blue_team_id, row.blue_team_name], [row.red_team_id, row.red_team_name]]) {
      if (id && name && !names.has(id)) names.set(id, name);
    }
    let match = matches.get(row.match_key);
    if (!match) {
      match = { id: row.match_key, matchId: row.match_id, unregisteredName: row.unregistered || undefined,
        league: row.league_id, stage: row.stage_name, date: row.start_time?.slice(0, 10) ?? "",
        bo: row.bo, flagged: false, games: [] };
      matches.set(row.match_key, match);
    }
    match.flagged ||= Boolean(row.incomplete);
    const source = new URL(row.source_url);
    const expectedOrigin = row.game_id ? "https://prod.comp.smoba.qq.com" : "https://apps.game.qq.com";
    if (source.origin !== expectedOrigin) throw new Error("无效的小局来源：" + row.game_key);
    const blind = row.order_status === "blind_pick"
      || (row.bp_status === "partial" && row.pick_count === 10 && row.ban_count === 0);
    const game: HistoryGame = {
      id: row.game_key, battleId: row.game_id, sourceUrl: source.href, number: row.game_number, winner: row.win_camp,
      seconds: row.duration_ms == null ? null : Math.floor(row.duration_ms / 1000),
      coverage: blind ? "blind_pick" : row.bp_status,
      bansOrdered: row.order_status === "turn_ranges",
      blue: lineup(row.blue_team_id, row.blue_team_name), red: lineup(row.red_team_id, row.red_team_name),
    };
    games.set(row.game_key, game);
    match.games.push(game);
  }
  return { games, matches, leagues, names };
}

function readLineups(db: DatabaseSync, games: Map<string, HistoryGame>, scoped: boolean) {
  const heroes: Record<string, string> = {};
  const filter = "game_key IN (SELECT value FROM json_each(?))";
  const params = scoped ? [JSON.stringify([...games.keys()])] : [];
  function side(id: string, camp: number) {
    const game = games.get(id)!;
    return camp === 1 ? game.blue : game.red;
  }
  const picks = db.prepare(`
    SELECT game_key, camp, hero_id, hero_name, player_name, position_name FROM lineups
    ${scoped ? "WHERE " + filter : ""} ORDER BY rowid
  `);
  for (const row of picks.iterate(...params) as Iterable<PickRow>) {
    heroes[row.hero_id] = row.hero_name;
    side(row.game_key, row.camp).picks.push([row.hero_id, row.player_name, row.position_name]);
  }
  // Ban ranges are singletons. Use hero IDs for stable display when no order is available.
  const bans = db.prepare(`
    SELECT game_key, camp, hero_id, hero_name FROM bp_actions WHERE action = 'ban'
    ${scoped ? "AND " + filter : ""} ORDER BY game_key, order_min, hero_id
  `);
  for (const row of bans.iterate(...params) as Iterable<ActionRow>) {
    if (row.hero_id && row.hero_name) heroes[row.hero_id] = row.hero_name;
    side(row.game_key, row.camp).bans.push(row.hero_id);
  }
  for (const game of games.values()) {
    for (const team of [game.blue, game.red]) {
      team.picks.sort((a, b) => laneRank(a[2]) - laneRank(b[2]));
    }
  }
  return heroes;
}

// Pages exports the entire release. Vite needs only the requested JSON file.
export function readTeamFiles(db: DatabaseSync, key?: string) {
  const team = key === "index" ? undefined : key;
  const { games, matches, leagues, names } = readMatches(db, team);
  const heroes = key === "index" ? readHeroes(db) : readLineups(db, games, team !== undefined);
  const byTeam = new Map<string, HistoryMatch[]>();
  const dates = [];
  for (const match of matches.values()) {
    if (match.date) dates.push(match.date);
    for (const id of matchTeams(match)) {
      if (match.unregisteredName && id === seriesTeamKey(match)) {
        if (!/^series-(api|report)-\d+$/.test(id)) throw new Error("无法识别战报场次：" + match.id);
        names.set(id, match.unregisteredName);
      }
      if (!byTeam.has(id)) byTeam.set(id, []);
      byTeam.get(id)!.push(match);
    }
  }
  const files = new Map<string, string>();
  if (team) {
    const history = byTeam.get(team);
    if (history) files.set(team, JSON.stringify(history));
    return files;
  }
  const duplicates = new Set<string>();
  const seen = new Set<string>();
  for (const name of names.values()) {
    if (seen.has(name)) duplicates.add(name);
    seen.add(name);
  }
  const teams = Array.from(byTeam, ([id, history]) => {
    if (!key) files.set(id, JSON.stringify(history));
    const name = names.get(id) ?? `战队 ${id}`;
    const profile = profiles.get(id);
    const identity = profile?.name === name ? profile : undefined;
    return {
      id, name: duplicates.has(name) ? `${name} · ${id.startsWith("series-") ? history[0].date : id}` : name,
      sourceName: duplicates.has(name) ? name : undefined,
      logo: identity?.logo, pinyin: identity?.pinyin,
      matches: history.length, kpl: kplClubIds.includes(id),
    };
  });
  const index: TeamIndex = {
    teams: teams.sort(compareClubs),
    leagues: Array.from(leagues, ([id, name]) => ({ id, name })), heroes,
    firstDay: dates.at(-1) ?? "", lastDay: dates[0] ?? "",
  };
  files.set("index", JSON.stringify(index));
  return files;
}

function releaseFiles(database: string, key?: string) {
  const db = new DatabaseSync(database, { readOnly: true });
  try { return readTeamFiles(db, key); }
  finally { db.close(); }
}

export function teamDataPlugin(prepareDatabase: () => string): Plugin {
  return {
    name: "kpl-team-data",
    configureServer(server) {
      let database = prepareDatabase();
      let modified = statSync(database).ctimeMs;
      const files = new Map<string, string>();
      server.middlewares.use(server.config.base + "team-data", (req, res, next) => {
        const key = /^\/(index|\d+|series-(?:api|report)-\d+)\.json(?:\?.*)?$/.exec(req.url ?? "")?.[1];
        if (!key) return next();
        if (statSync(database, { throwIfNoEntry: false })?.ctimeMs !== modified) {
          database = prepareDatabase();
          modified = statSync(database).ctimeMs;
          files.clear();
        }
        const json = files.get(key) ?? releaseFiles(database, key).get(key);
        if (!json) return next();
        files.set(key, json);
        res.setHeader("Content-Type", "application/json; charset=utf-8");
        res.setHeader("Cache-Control", "no-cache");
        res.end(json);
      });
    },
    generateBundle() {
      for (const [key, source] of releaseFiles(prepareDatabase())) {
        this.emitFile({ type: "asset", fileName: `team-data/${key}.json`, source });
      }
    },
  };
}
