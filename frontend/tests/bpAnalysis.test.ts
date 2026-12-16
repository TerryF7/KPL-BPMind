import assert from "node:assert/strict";
import test from "node:test";
import type { Catalog } from "../src/heroes/catalog.ts";
import { analysisContext, eligibleFeatures, forecastMatchup, readBPAnalysis, remainingPartner, requestBPAnalysis } from "../src/assistant/bpAnalysis.ts";
import { finishGame, newPeakSeries, newSeries, recordHero } from "../src/draft/series.ts";

const heroes = Array.from({ length: 24 }, (_, i) => ({ id: String(100 + i), name: `样例${i}`, roles: ["测试职业"], lanes: ["中路"], avatar: "" }));
const catalog: Catalog = { fetchedAt: "2026-01-01", sourceUrl: "https://example.invalid", heroes: [
  ...heroes, { ...heroes[0], id: "999", scopeNote: "仅图鉴" },
] };
const all = { recommendations: true, winEstimate: true };
const estimate = { blue: 54, red: 46, reason: "合成阵容说明" };
const saved = { id: "connection-1", provider: "openai", model: "fixture", baseUrl: "https://example.com" } as const;
const signal = new AbortController().signal;
function afterMoves(count: number) {
  return heroes.slice(0, count).reduce((series, hero) => recordHero(series, hero), newSeries());
}

test("analysis uses only confirmed positions and withholds percentages until a pick", () => {
  for (let action = 0; action <= 5; action++) {
    const context = analysisContext(afterMoves(action), catalog)!;
    assert.equal(context.turn, action + 1);
    assert.deepEqual(eligibleFeatures(context, all), { recommendations: true, winEstimate: action === 5 });
    assert.deepEqual(context.legalHeroes.map(hero => hero.id), heroes.slice(action).map(hero => hero.id));
  }
  const game = afterMoves(20);
  const complete = analysisContext(game, catalog)!;
  assert.equal(complete.turn, 21);
  assert.deepEqual(complete.legalHeroes, []);
  assert.deepEqual(eligibleFeatures(complete, all), { recommendations: false, winEstimate: true });
  assert.equal(analysisContext(finishGame({ ...game, bestOf: 1 }, "A"), catalog), null);
  assert.equal(analysisContext(game, null), null);
});

test("only confirmed picks with matching catalogue identities carry role and lane evidence", () => {
  const firstPick = heroes[4];
  for (const moves of [5, 20]) {
    const game = afterMoves(moves);
    const snapshot = analysisContext(game, catalog)!;
    const action = { side: "blue", kind: "pick", heroId: firstPick.id, hero: firstPick.name };
    assert.deepEqual(snapshot.history[4], { ...action, roles: firstPick.roles, lanes: firstPick.lanes });
    assert.equal("lanes" in snapshot.history[0], false);
    const changed = { ...catalog, heroes: heroes.map(h => h === firstPick ? { ...h, name: "另一英雄" } : h) };
    assert.deepEqual(analysisContext(game, changed)!.history[4], action);
  }
});

test("blind decider data stays local even after both hidden lineups are filled", () => {
  const blind = newSeries(7, true);
  blind.games = Array.from({ length: 6 }, (_, i) => ({ blueTeam: "A", history: [], winner: i % 2 ? "B" : "A" }));
  for (const start of [blind, newPeakSeries()]) {
    let position = start;
    for (let i = 0; i <= 10; i++) {
      assert.equal(analysisContext(position, catalog), null);
      if (i < 10) position = recordHero(position, heroes[i]);
    }
  }
});

test("a shortlist must match this turn's legal ids, required size and unique ordered choices", () => {
  const context = analysisContext(afterMoves(6), catalog)!;
  const picks = context.legalHeroes.slice(0, 3).map(h => ({ heroId: h.id, reason: " 入选原因 " }));
  const result = readBPAnalysis({ recommendations: picks, winEstimate: estimate }, context, all);
  assert.deepEqual(result.recommendations.map(x => x.heroId), picks.map(x => x.heroId));
  assert.equal(result.recommendations[0].reason, "入选原因");
  for (const invalid of [picks.slice(0, 2), [...picks, ...picks], [picks[0], picks[1], picks[0]],
    [...picks.slice(0, 2), { ...picks[2], heroId: heroes[0].id }], [...picks.slice(0, 2), { ...picks[2], reason: " " }]]) {
    assert.throws(() => readBPAnalysis({ recommendations: invalid, winEstimate: estimate }, context, all));
  }
  const small = { ...context, legalHeroes: context.legalHeroes.slice(0, 2) };
  assert.equal(readBPAnalysis({ recommendations: picks.slice(0, 2), winEstimate: estimate }, small, all).recommendations.length, 2);
  for (const invalid of [null, { ...estimate, blue: 101, red: -1 }, { ...estimate, red: 53 }, { ...estimate, reason: "" }])
    assert.throws(() => readBPAnalysis({ recommendations: picks, winEstimate: invalid }, context, all));
});

test("forecast-only requests omit unused candidates and never send a secret", async t => {
  const context = analysisContext(afterMoves(5), catalog)!;
  const features = { recommendations: false, winEstimate: true };
  const matchup = forecastMatchup(afterMoves(5), { A: "10020", B: "10027" });
  const fetch = t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    assert.equal(url, "/api/ai/analysis");
    assert.deepEqual(init.headers, { "Content-Type": "application/json" });
    const body = JSON.parse(String(init.body));
    assert.deepEqual(body, { context: { ...context, legalHeroes: [] }, ...features, matchup });
    return Response.json({ recommendations: [], winEstimate: estimate });
  });
  assert.deepEqual(await requestBPAnalysis(context, features, null, signal, matchup), { recommendations: [], winEstimate: estimate });
  assert.deepEqual(await requestBPAnalysis(analysisContext(newSeries(), catalog)!, features, saved, signal), { recommendations: [], winEstimate: null });
  assert.equal(fetch.mock.callCount(), 1);
});

test("forecasts follow side swaps and spend only picks from prior global games", () => {
  const game = afterMoves(20);
  const next = { ...finishGame(game, "A"), blueTeam: "B" as const };
  const ids = { A: "10020", B: "10027" };
  const spent = (side: string) => game.history.filter(a => a.kind === "pick" && a.side === side).map(a => a.heroId);
  assert.deepEqual(forecastMatchup(next, ids), {
    blueTeamId: ids.B, redTeamId: ids.A, blueSpent: spent("red"), redSpent: spent("blue"),
  });
  assert.deepEqual(forecastMatchup({ ...next, globalBP: false }, ids), {
    blueTeamId: ids.B, redTeamId: ids.A, blueSpent: [], redSpent: [],
  });
});

test("the cached answer reuses only the explanation belonging to the selected hero", () => {
  const context = analysisContext(afterMoves(4), catalog)!;
  const recommendations = context.legalHeroes.slice(0, 2).map((h, i) => ({
    heroId: h.id, reason: "战术推断 · 先手开团\n事实依据 · " + h.name + "出场 " + (i + 2) + " 局。",
  }));
  const options = recommendations.map(r => ({
    heroIds: [r.heroId], lanes: ["中路"], title: "选用 样例" + (Number(r.heroId) - 100) + "（中路）",
    reason: "本地补位", risk: "风险", response: "应对",
  }));
  const body = { recommendations, winEstimate: null, decision: { shortlist: recommendations.map(r => r.heroId), options, source: "合成" } };
  const result = readBPAnalysis(body, context, all);
  assert.deepEqual(result.decision!.options.map(o => o.reason), recommendations.map(r => r.reason));
  assert.equal(options[0].reason, "本地补位");
  assert.throws(() => readBPAnalysis({ ...body, decision: { ...body.decision, options: [{ ...options[0], evidence: 3 }, options[1]] } },
    context, all), /组合/);
});

test("every single-pick and ban response binds the displayed title and chat order to the pins", () => {
  for (let turn = 1; turn <= 20; turn++) {
    if ([6, 8, 18].includes(turn)) continue;
    const context = analysisContext(afterMoves(turn - 1), catalog)!;
    assert.ok("kind" in context);
    const label = context.kind === "ban" ? "禁用 " : "选用 ";
    const candidates = context.legalHeroes.slice(0, 4).map(h => ({
      heroIds: [h.id], lanes: ["中路"], title: label + h.name + "（中路）", reason: "理由", risk: "风险", response: "应对",
    }));
    const [first, second, third, extra] = candidates;
    const shortlist = candidates.slice(0, 3).map(c => c.heroIds[0]);
    const recommendations = shortlist.map(heroId => ({ heroId, reason: "理由" }));
    const parse = (options: unknown[]) => readBPAnalysis({
      recommendations, winEstimate: null, decision: { options, shortlist, source: "合成" },
    }, context, { recommendations: true, winEstimate: false });
    assert.equal(parse([first, second, third]).decision?.options[0].title, first.title);
    for (const invalid of [
      [third, second, first], [second, second, third], [first, second], [extra, second, third], candidates,
      [{ ...first, title: extra.title }, second, third], [{ ...first, title: "错误动作" }, second, third],
    ]) assert.throws(() => parse(invalid), /组合/, "turn " + turn);
  }
});

test("one joint choice survives locking either pick, but not an unrelated hero", () => {
  const pool = { ...catalog, heroes: heroes.map((h, i) => ({ ...h, lanes: [i % 2 ? "中路" : "打野"] })) };
  const clubs = { A: "10003", B: "10020" };
  const start = analysisContext(afterMoves(5), pool, clubs)!;
  assert.ok("blueTeamId" in start && start.blueTeamId === clubs.A && start.redTeamId === clubs.B);
  const heroIds = ["105", "106"];
  const option = { heroIds, lanes: ["中路", "打野"], title: "选用 样例5（中路） + 样例6（打野）",
    reason: "联动", evidence: "同队 12 局。", risk: "保护", response: "应对" };
  const body = { recommendations: heroIds.map(heroId => ({ heroId, reason: "推荐" })), winEstimate: estimate,
    decision: { shortlist: heroIds, options: [option], source: "合成" } };
  const result = readBPAnalysis(body, start, all);
  const backup = { ...option, heroIds: ["105", "108"], title: "选用 样例5（中路） + 样例8（打野）" };
  const parse = (options: typeof option[]) => readBPAnalysis({ ...body, decision: { ...body.decision, options } }, start, all);
  assert.equal(parse([option, backup]).decision?.options.length, 2);
  assert.throws(() => parse([backup, option]));
  assert.throws(() => parse([option, option]));
  assert.throws(() => parse([{ ...option, title: backup.title }]));
  assert.equal(result.decision?.options[0].reason, "联动\n事实依据 · 同队 12 局。");
  for (const index of [5, 6, 7]) {
    const next = analysisContext(recordHero(afterMoves(5), heroes[index]), pool, clubs)!;
    const partner = remainingPartner(result, next);
    assert.equal(partner?.recommendations[0].heroId, index === 7 ? undefined : index === 5 ? "106" : "105");
    if (index !== 7) assert.equal(partner?.decision?.options[0].reason, "联动\n事实依据 · 同队 12 局。");
  }
  assert.throws(() => readBPAnalysis({ ...body, decision: undefined }, start, all));
  for (const bad of [{ ...option, lanes: ["中路", "中路"] }, { ...option, heroIds: ["105", "107"] },
    { ...option, lanes: ["打野", "中路"] }]) {
    assert.throws(() => readBPAnalysis({ ...body, decision: { ...body.decision, options: [bad] } }, start, all));
  }
});
