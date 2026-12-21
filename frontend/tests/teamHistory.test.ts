import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { readTeamFiles } from "../vite/teamDataPlugin.ts";
import {
  allMatches, compareClubNames, compareClubs, eventClub, filterMatches, kplClubIds, matchesClub, percent, simulationRoster, summarize, teamMatches,
  type Club, type HistoryGame, type HistoryMatch, type TeamIndex,
} from "../src/teams/teamHistoryModel.ts";

// Synthetic BO3. The same team switches sides and wins a mirrored decider.
function game(number: number, winner: 1 | 2, swapped: boolean): HistoryGame {
  const own = { team: "1", picks: [["101", "示例甲", "打野"]], bans: ["202", null] } as HistoryGame["blue"];
  const rival = { team: "2", picks: [["105", null, null]], bans: ["203"] } as HistoryGame["red"];
  return { id: String(number), battleId: String(number), sourceUrl: "https://prod.comp.smoba.qq.com/",
    number, winner, seconds: null, coverage: "count_complete", bansOrdered: true,
    blue: swapped ? rival : own, red: swapped ? own : rival };
}
function series(): HistoryMatch {
  const games = [game(1, 1, false), game(2, 1, true), game(3, 2, true)];
  games[1].red.bans = [null];
  games[1].red.picks[0][0] = "102";
  games[2].blue.picks[0][0] = "101";
  games[2].red.bans = games[2].blue.bans = [];
  games[2].coverage = "blind_pick";
  games[2].bansOrdered = false;
  return { id: "a", matchId: "a", league: "10", stage: "样例", date: "2026-04-01", bo: 3, flagged: false, games };
}

test("history follows team IDs through side swaps and excludes games with only empty ban slots from the denominator", () => {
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

test("the KPL picker preserves the 16-club lineup and keeps SYG and WST searchable only in history", () => {
  const expected = [
    "10027", "10016", "10008", "10002", "10006", "10007", "10020", "10005", "10001",
    "10031", "10009", "10018", "10028", "10017", "10003", "10010",
  ];
  assert.deepEqual(kplClubIds, expected);
  const clubs = [...expected, "12202", "10910"].reverse().map(id => ({
    id, name: id === "12202" ? "SYG" : id === "10910" ? "WST" : id,
    kpl: kplClubIds.includes(id), matches: 1,
  })).sort(compareClubs);
  const roster = simulationRoster(clubs, { A: "12202", B: "10910" });
  assert.deepEqual(roster.eligible.map(t => t.id), expected);
  assert.equal(roster.A, undefined);
  assert.equal(roster.B, undefined);
  assert.deepEqual(clubs.slice(-2).map(t => t.name), ["SYG", "WST"]);
  assert.equal(clubs.find(t => matchesClub(t, "syg"))?.id, "12202");
});

test("other clubs and opponent search sort by pronunciation alongside Latin names", () => {
  const clubs: Club[] = [
    { id: "1", name: "普通甲", pinyin: "pu tong jia", kpl: false, matches: 10 },
    { id: "2", name: "长沙T.A", pinyin: "chang sha T.A", kpl: false, matches: 2 },
    { id: "3", name: "重庆乙", pinyin: "chong qing yi", kpl: false, matches: 3 },
    { id: "4", name: "普通乙", pinyin: "pu tong yi", kpl: false, matches: 20 },
    { id: "5", name: "CZ", kpl: false, matches: 50 },
  ];
  assert.deepEqual([...clubs].sort(compareClubs).map(c => c.id), ["2", "3", "5", "1", "4"]);
  const opponents = [...clubs, { id: "6", name: "ABC", kpl: true, matches: 1 }];
  assert.deepEqual(opponents.sort(compareClubNames).map(c => c.id), ["6", "2", "3", "5", "1", "4"]);
  for (const term of ["长沙", "changsha", "ＣＳＴＡ", "t.a", "2"]) assert.ok(matchesClub(clubs[1], term));
  assert.equal(matchesClub(clubs[2], "zhongqing"), false);
});

test("BP restricts both pickers and restored sides to registered KPL clubs without pruning history", () => {
  const teams = [
    { id: "1", name: "甲", kpl: true, matches: 2 },
    { id: "2", name: "乙", kpl: false, matches: 3 },
    { id: "series-report-2", name: "丙", kpl: false, matches: 1 },
  ];
  assert.deepEqual(simulationRoster(teams, { A: "2", B: "1" }), { eligible: [teams[0]], A: undefined, B: teams[0] });
  assert.deepEqual(simulationRoster(teams, { A: "1", B: "2" }), { eligible: [teams[0]], A: teams[0], B: undefined });
  assert.equal(teams.length, 3);
});

// Synthetic subset of the compact release tables.
function historyDatabase() {
  const db = new DatabaseSync(":memory:");
  db.exec(`
    CREATE TABLE leagues (league_id, league_name);
    CREATE TABLE matches (match_key, match_id AS (CASE WHEN match_key NOT LIKE 'report:%' THEN match_key END),
      league_id, stage_name, start_time, bo, team1_score, team2_score,
      team1_id AS (CASE WHEN match_key='2' THEN '3' ELSE '1' END),
      team2_id AS (CASE WHEN match_key='2' THEN '1' WHEN match_key!='report:2' THEN '2' END),
      team1_name AS ('甲'), team2_name AS ('乙'));
    CREATE TABLE games (game_key, game_id AS (CASE WHEN game_key NOT LIKE 'report:%' THEN game_key END),
      match_key, game_number, blue_team_id, blue_team_name, red_team_id,
      red_team_name, win_camp, duration_ms, bp_status, order_status, pick_count, ban_count,
      source_url AS (CASE WHEN game_id IS NULL THEN 'https://apps.game.qq.com/wmp/v3.1/public/searchNews.php?id=1'
                    ELSE 'https://prod.comp.smoba.qq.com/leaguesite/battle/open?battle_id='||game_id END));
    CREATE TABLE lineups (game_key, camp, hero_id, hero_name, player_name, position_name);
    CREATE TABLE bp_actions (game_key, camp, hero_id, hero_name, action, order_min);
    INSERT INTO leagues VALUES ('10','样例KPL夏季赛'), ('11','样例KPL年度总决赛');
  `);
  return db;
}

test("on-demand files match the full export for inconsistent sides, unregistered teams and hero aliases", () => {
  const db = historyDatabase();
  try {
    db.exec(`
      INSERT INTO matches VALUES
        ('1','10','常规赛','2026-06-01',3,2,0),
        ('report:2','11',NULL,'2026-08-01',3,2,0);
      INSERT INTO games VALUES
        ('a','1',1,'1','样例','2','样例',1,NULL,'count_complete','turn_ranges',10,10),
        ('b','1',2,'3','丙','1','样例',2,NULL,'count_complete','turn_ranges',10,10),
        ('report:2:1','report:2',1,'1','样例',NULL,'乙',1,NULL,'count_complete','turn_ranges',10,10),
        ('report:2:2','report:2',2,NULL,'乙','1','样例',2,NULL,'count_complete','turn_ranges',10,10);
      INSERT INTO lineups VALUES
        ('b',1,'101','旧名','选手甲','打野'), ('a',1,'101','新名','选手乙','中路'),
        ('a',1,'202','选用时名称',NULL,'中路'), ('report:2:1',2,'103','示例英雄',NULL,NULL);
      INSERT INTO bp_actions VALUES
        ('b',1,'202','禁用时名称','ban',2), ('a',2,'202','旧名','ban',1),
        ('report:2:1',2,'202',NULL,'ban',2), ('b',1,NULL,NULL,'ban',1),
        ('report:2:2',1,'203','仅禁用','ban',2);
    `);
    const files = readTeamFiles(db);
    const index: TeamIndex = JSON.parse(files.get("index")!);
    assert.deepEqual(index.heroes, { "101": "新名", "103": "示例英雄", "202": "禁用时名称", "203": "仅禁用" });
    assert.ok(files.has("series-report-2"));
    const [flagged]: HistoryMatch[] = JSON.parse(files.get("2")!);
    assert.ok(flagged.flagged);
    assert.equal(flagged.games.length, 2);
    for (const [key, json] of files) {
      assert.deepEqual([...readTeamFiles(db, key)], [[key, json]]);
    }
    assert.equal(readTeamFiles(db, "999").size, 0);
    assert.equal(readTeamFiles(db, "series-report-1").size, 0);
  } finally {
    db.close();
  }
});

test("static export disambiguates namesakes and does not promote seasonal participants into the picker roster", () => {
  const db = historyDatabase();
  try {
    db.exec(`
      INSERT INTO matches VALUES
        ('1','10','常规赛','2026-06-01 18:00',1,1,0),
        ('2','11','决赛','2026-08-01 20:00',1,0,1);
      INSERT INTO games VALUES
        ('a','1',1,'1','样例','2','样例',1,62001,'count_complete','turn_ranges',10,10),
        ('b','2',1,'3','甲','1','样例',2,NULL,'partial','blind_pick',10,0);
      INSERT INTO lineups VALUES ('a',1,'101','示例英雄',NULL,'中路'),('a',1,'102','示例英雄二','甲','打野');
      INSERT INTO bp_actions VALUES
        ('a',1,'101','示例英雄','pick',5), ('a',1,'201','丙','ban',12),
        ('a',1,NULL,NULL,'ban',3), ('a',1,'202','乙','ban',1);
    `);
    const files = readTeamFiles(db);
    const index: TeamIndex = JSON.parse(files.get("index")!);
    assert.deepEqual(index.teams.map(c => [c.name, c.matches, c.kpl]), [
      ["甲", 1, false], ["样例 · 1", 2, false], ["样例 · 2", 1, false],
    ]);
    assert.equal(eventClub(index.teams, "1", "样例")?.name, "样例 · 1");
    assert.equal(eventClub(index.teams, "2", "样例")?.name, "样例 · 2");
    assert.equal(eventClub(index.teams, "3", "样例"), undefined);
    assert.equal(eventClub(index.teams, "3", "甲")?.name, "甲");
    assert.equal(Object.hasOwn(index.heroes, "null"), false);
    const rows: HistoryMatch[] = JSON.parse(files.get("1")!);
    assert.deepEqual(rows.map(m => m.id), ["2", "1"]);
    assert.equal(JSON.parse(files.get("2")!).length, 1);
    assert.equal(rows[0].games[0].coverage, "blind_pick");
    assert.equal(rows[1].stage, "常规赛");
    assert.equal(rows[1].date, "2026-06-01");
    assert.equal(rows[1].games[0].seconds, 62);
    assert.deepEqual(rows[1].games[0].blue.picks, [["102", "甲", "打野"], ["101", null, "中路"]]);
    assert.equal(rows[1].games[0].bansOrdered, true);
    assert.deepEqual(rows[1].games[0].blue.bans, ["202", null, "201"]);
  } finally {
    db.close();
  }
});

test("report keys preserve each game, lineup and ban without API ids", () => {
  const db = historyDatabase();
  try {
    db.exec(`
      INSERT INTO matches VALUES ('report:1','10',NULL,'2021-04-01',3,2,0);
      INSERT INTO games VALUES
        ('report:1:1','report:1',1,'1','甲','2','乙',1,NULL,'count_complete','turn_ranges',10,8),
        ('report:1:2','report:1',2,'1','甲','2','乙',1,NULL,'count_complete','turn_ranges',10,8);
      INSERT INTO lineups VALUES ('report:1:1',1,'101','示例英雄','甲','中路');
      INSERT INTO bp_actions VALUES ('report:1:2',2,'101','示例英雄','ban',2);
    `);
    const [match]: HistoryMatch[] = JSON.parse(readTeamFiles(db).get("1")!);
    assert.equal(match.id, "report:1");
    assert.equal(match.matchId, null);
    assert.equal(match.games[0].battleId, null);
    assert.equal(match.games[0].sourceUrl, "https://apps.game.qq.com/wmp/v3.1/public/searchNews.php?id=1");
    assert.deepEqual(match.games.map(g => g.id), ["report:1:1", "report:1:2"]);
    assert.deepEqual(match.games[0].blue.picks, [["101", "甲", "中路"]]);
    assert.deepEqual(match.games[1].red.bans, ["101"]);
  } finally {
    db.close();
  }
});

test("an unregistered opponent needs a consistent series name, sides and official score", () => {
  const db = historyDatabase();
  try {
    db.exec(`
      INSERT INTO matches VALUES ('report:2','10',NULL,'2019-06-01',3,2,0);
      INSERT INTO games VALUES
        ('report:2:1','report:2',1,'1','甲',NULL,'乙',1,NULL,'count_complete','turn_ranges',10,8),
        ('report:2:2','report:2',2,NULL,'乙','1','甲',2,NULL,'count_complete','turn_ranges',10,8);
    `);
    const scoped = "series-report-2";
    function read(team = "1") {
      const files = readTeamFiles(db);
      assert.deepEqual([...files.keys()], ["1", scoped, "index"]);
      const directory: TeamIndex = JSON.parse(files.get("index")!);
      const club = directory.teams.find(t => t.id === scoped)!;
      assert.ok(matchesClub(club, "乙"));
      assert.equal(matchesClub(club, "2"), false);
      return teamMatches(JSON.parse(files.get(team)!), team)[0];
    }
    const match = read();
    assert.equal(match.opponentName, "乙");
    assert.equal(match.opponent, scoped);
    assert.deepEqual(summarize([match]).games, { count: 2, wins: 2 });
    const other = read(scoped);
    assert.equal(other.opponent, "1");
    assert.equal(other.opponentName, undefined);
    assert.deepEqual(other.games.map(g => g.blue), [false, true]);
    assert.ok(other.games.every(g => g.lineup.team === null && g.lineup.name === "乙"));
    assert.deepEqual(summarize([other]).games, { count: 2, wins: 0 });
    db.exec("UPDATE games SET blue_team_name='丙' WHERE game_number=2");
    assert.equal(read().valid, false);
    assert.equal(read(scoped).valid, false);
    db.exec("UPDATE games SET blue_team_name='乙' WHERE game_number=2; UPDATE matches SET team1_score=0,team2_score=2");
    assert.equal(read().valid, false);
    assert.equal(read(scoped).valid, false);
  } finally {
    db.close();
  }
});

test("unobserved order distinguishes 2019 blind picks from missing BP and ordinary drafts", () => {
  const db = historyDatabase();
  try {
    db.exec(`
      INSERT INTO matches VALUES ('1','10',NULL,'2019-06-01',3,2,1);
      INSERT INTO games VALUES
        ('a','1',1,'1','甲','2','乙',1,NULL,'missing','not_observed',0,0),
        ('b','1',2,'1','甲','2','乙',2,NULL,'count_complete','not_observed',10,8),
        ('c','1',3,'1','甲','2','乙',1,NULL,'partial','not_observed',10,0);
      INSERT INTO lineups VALUES ('b',1,'1','甲',NULL,'下路'), ('b',1,'2','乙',NULL,'打野'),
        ('b',1,'3','丙',NULL,'上路'), ('b',1,'4','丁',NULL,'未知');
    `);
    const [match]: HistoryMatch[] = JSON.parse(readTeamFiles(db).get("1")!);
    assert.deepEqual(match.games.map(g => g.coverage), ["missing", "count_complete", "blind_pick"]);
    assert.equal(match.games.some(g => g.bansOrdered), false);
    assert.deepEqual(match.games[1].blue.picks.map(p => p[2]), ["上路", "打野", "下路", "未知"]);
  } finally {
    db.close();
  }
});

test("reviewed schedules count despite source issues, incomplete series and duplicate numbers do not", () => {
  const db = historyDatabase();
  try {
    db.exec(`
      INSERT INTO matches VALUES ('1','10',NULL,'2026-06-01',3,2,0);
      CREATE TABLE match_data_issues (match_id, game_id, issue);
      INSERT INTO match_data_issues VALUES ('1','a','duplicate_game_number');
      INSERT INTO games VALUES
        ('a','1',1,'1','甲','2','乙',1,NULL,'count_complete','turn_ranges',10,10),
        ('b','1',2,'2','乙','1','甲',2,NULL,'count_complete','turn_ranges',10,10);
    `);
    function stats() {
      const history = JSON.parse(readTeamFiles(db).get("1")!);
      return summarize(teamMatches(history, "1")).series;
    }
    assert.deepEqual(stats(), { count: 1, wins: 1 });
    db.exec("UPDATE matches SET team2_score=1");
    assert.equal(stats().count, 0);
    db.exec("UPDATE matches SET team2_score=0; UPDATE games SET game_number=1 WHERE game_id='b'");
    assert.equal(stats().count, 0);
  } finally {
    db.close();
  }
});
