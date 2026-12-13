import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { readTeamFiles } from "../vite/teamDataPlugin.ts";
import {
  allMatches, compareClubs, filterMatches, matchesClub, percent, summarize, teamMatches,
  type Club, type HistoryGame, type HistoryMatch, type TeamIndex,
} from "../src/teams/teamHistoryModel.ts";

// Synthetic BO3. The same team switches sides and wins a mirrored decider.
function game(number: number, winner: 1 | 2, swapped: boolean): HistoryGame {
  const own = { team: "1", picks: [["101", "示例甲", "打野"]], bans: ["202", null] } as HistoryGame["blue"];
  const rival = { team: "2", picks: [["105", null, null]], bans: ["203"] } as HistoryGame["red"];
  return { id: String(number), number, winner, seconds: null, coverage: "count_complete",
    blue: swapped ? rival : own, red: swapped ? own : rival };
}
function series(): HistoryMatch {
  const games = [game(1, 1, false), game(2, 1, true), game(3, 2, true)];
  games[1].red.bans = [null];
  games[1].red.picks[0][0] = "102";
  games[2].blue.picks[0][0] = "101";
  games[2].red.bans = games[2].blue.bans = [];
  games[2].coverage = "blind_pick";
  return { id: "a", league: "10", stage: "样例", date: "2026-04-01", bo: 3, flagged: false, games };
}

test("history follows team IDs through side swaps and excludes unknown bans from the denominator", () => {
  const match = series();
  const [a] = teamMatches([match], "1");
  assert.equal(a.opponent, "2");
  assert.equal(a.valid, true);
  const stats = summarize([a]);
  assert.deepEqual(stats.series, { count: 1, wins: 1 });
  assert.deepEqual(stats.blue, { count: 1, wins: 1 });
  assert.deepEqual(stats.red, { count: 2, wins: 1 });
  assert.deepEqual(stats.games, { count: 3, wins: 2 });
  assert.deepEqual(stats.picks, [{ id: "101", count: 2, wins: 2 }, { id: "102", count: 1, wins: 0 }]);
  assert.deepEqual(stats.bans, [{ id: "202", count: 1, wins: 1 }]);
  assert.equal(stats.knownBans, 1);
  const other = summarize(teamMatches([match], "2"));
  assert.deepEqual(other.recent, [false]);
  assert.equal(other.games.wins, 1);
  assert.equal(other.knownBans, 2);
  assert.equal(percent(1, 3), "33.3%");
  assert.equal(percent(0, 0), "—");
});

test("flagged, inconsistent and incomplete series stay inspectable without affecting any statistics", () => {
  const cases = Array.from({ length: 7 }, series);
  cases[0].flagged = true;
  cases[1].games[2].number = 1;
  cases[2].games[0].winner = null;
  cases[3].games[0].blue.team = null;
  cases[4].games.pop();
  cases[5].games[1].blue.team = "3";
  cases[6].games[1].winner = 2;
  cases[6].games[2].winner = 1;
  const items = teamMatches(cases, "1");
  assert.equal(items.length, cases.length);
  assert.deepEqual(summarize(items), summarize([]));
});

test("opponent, competition and inclusive start and end filters compose without mutating the source", () => {
  const cases = [series(), series(), series(), series(), series()];
  cases[1].league = "11";
  cases[2].date = "2026-03-31";
  cases[3].date = "2026-04-02";
  cases[4].games.forEach(({ blue, red }) => { (blue.team === "2" ? blue : red).team = "3"; });
  const items = teamMatches(cases, "1");
  assert.deepEqual(filterMatches(items, { opponent: "2", league: "10", start: "2026-04-01", end: "2026-04-01" }), [items[0]]);
  assert.equal(filterMatches(items, { ...allMatches, start: "2026-04-01" }).length, 4);
  assert.equal(filterMatches(items, { ...allMatches, opponent: "4" }).length, 0);
  assert.equal(filterMatches(items, allMatches).length, 5);
});

test("KPL names sort by pronunciation alongside Latin names, then other clubs by descending appearances", () => {
  const clubs: Club[] = [
    { id: "1", name: "普通甲", kpl: false, matches: 10 },
    { id: "2", name: "长沙T.A", pinyin: "chang sha T.A", kpl: true, matches: 2 },
    { id: "3", name: "重庆乙", pinyin: "chong qing yi", kpl: true, matches: 3 },
    { id: "4", name: "普通乙", kpl: false, matches: 20 },
    { id: "5", name: "CZ", kpl: true, matches: 50 },
  ];
  assert.deepEqual([...clubs].sort(compareClubs).map(c => c.id), ["2", "3", "5", "4", "1"]);
  for (const term of ["长沙", "changsha", "ＣＳＴＡ", "t.a", "2"]) assert.ok(matchesClub(clubs[1], term));
  assert.equal(matchesClub(clubs[2], "zhongqing"), false);
});

test("static export isolates teams, disambiguates namesakes and uses the regular season instead of the finals", () => {
  const db = new DatabaseSync(":memory:");
  try {
    db.exec(`
      CREATE TABLE games (game_id, match_id, league_id, league_name, stage, series_start, bo, game_number,
        blue_team_id, blue_team, red_team_id, red_team, win_camp, duration_ms, is_peak_showdown, bp_coverage, issue_flags);
      INSERT INTO games VALUES
        ('a','1','10','样例KPL夏季赛',NULL,'2026-06-01 18:00',1,1,'1','样例','2','样例',1,62001,0,'lineup_only',NULL),
        ('b','2','11','样例KPL年度总决赛',NULL,'2026-08-01 20:00',1,1,'3','甲','1','样例',2,NULL,1,'blind_pick',NULL);
      CREATE TABLE lineups (game_id, camp, hero_id, hero_name, player_name, position_name);
      INSERT INTO lineups VALUES ('a',1,'101','示例英雄',NULL,'中路'),('a',1,'102','示例英雄二','甲','打野');
      CREATE TABLE bp_actions (game_id, camp, hero_id, hero_name, action);
      INSERT INTO bp_actions VALUES ('a',1,'101','示例英雄','pick');
    `);
    const files = readTeamFiles(db);
    const index: TeamIndex = JSON.parse(files.get("index")!);
    assert.deepEqual(index.teams.map(c => [c.name, c.matches, c.kpl]), [
      ["样例 · 1", 2, true], ["样例 · 2", 1, true], ["甲", 1, false],
    ]);
    assert.equal(index.kplSeason, "样例KPL夏季赛");
    const rows: HistoryMatch[] = JSON.parse(files.get("1")!);
    assert.deepEqual(rows.map(m => m.id), ["2", "1"]);
    assert.equal(JSON.parse(files.get("2")!).length, 1);
    assert.equal(rows[1].games[0].seconds, 62);
    assert.deepEqual(rows[1].games[0].blue.picks, [["102", "甲", "打野"], ["101", null, "中路"]]);
    assert.deepEqual(rows[1].games[0].blue.bans, []);
  } finally {
    db.close();
  }
});

test("reviewed schedules count again, unresolved flags still exclude the entire series", () => {
  // Synthetic review view isolates the consumer from the SQL classification tests.
  const db = new DatabaseSync(":memory:");
  try {
    db.exec(`
      CREATE TABLE games (game_id, match_id, league_id, league_name, stage, series_start, bo, game_number,
        blue_team_id, blue_team, red_team_id, red_team, win_camp, duration_ms, is_peak_showdown, bp_coverage, issue_flags);
      CREATE TABLE lineups (game_id, camp, hero_id, hero_name, player_name, position_name);
      CREATE TABLE bp_actions (game_id, camp, hero_id, hero_name, action);
      INSERT INTO games VALUES
        ('a','1','10','合成赛',NULL,'2026-06-01',3,1,'1','甲','2','乙',1,NULL,0,'lineup_only','duplicate_game_number'),
        ('b','1','10','合成赛',NULL,'2026-06-01',3,2,'2','乙','1','甲',2,NULL,0,'lineup_only',NULL);
    `);
    function stats() {
      const history = JSON.parse(readTeamFiles(db).get("1")!);
      return summarize(teamMatches(history, "1")).series;
    }
    assert.equal(stats().count, 0);
    db.exec("CREATE VIEW schedule_issues AS SELECT game_id, game_id='a' AS resolved FROM games WHERE issue_flags IS NOT NULL");
    assert.deepEqual(stats(), { count: 1, wins: 1 });
    db.exec("UPDATE games SET issue_flags='other' WHERE game_id='b'");
    assert.equal(stats().count, 0);
    db.exec("UPDATE games SET issue_flags=NULL, game_number=1 WHERE game_id='b'");
    assert.equal(stats().count, 0);
  } finally {
    db.close();
  }
});
