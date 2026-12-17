import assert from "node:assert/strict";
import test from "node:test";
import { adviceContext, askAssistant, assistantMessage, canPair, localCheck, readAssistantReply } from "../src/assistant/advice.ts";
import { forecastMatchup, requestBPAnalysis } from "../src/assistant/bpAnalysis.ts";
import type { Catalog } from "../src/heroes/catalog.ts";
import { finishGame, newSeries, recordHero, type Series } from "../src/draft/series.ts";

// Synthetic catalogue and series positions for the web-to-assistant boundary.
const catalog: Catalog = {
  fetchedAt: "2026-01-01", sourceUrl: "https://example.com",
  heroes: ["100", "101", "102", "103"].map((id, index) => ({
    id, name: `样例${id}`, roles: ["辅助"], lanes: ["游走"], avatar: "",
    scopeNote: index === 3 ? "仅图鉴" : undefined,
  })),
};

test("live BP references use the decision day in Shanghai, independent of the catalogue date", t => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-10-01T15:59:59Z") });
  const series = newSeries();
  assert.deepEqual(adviceContext(series, catalog)!.bpReference, { decisionDate: "2026-10-01" });
  t.mock.timers.tick(1000);
  assert.deepEqual(adviceContext(series, catalog)!.bpReference, { decisionDate: "2026-10-02" });
});

test("only confirmed actions and currently legal catalogue entries enter the AI context", () => {
  const [first, second] = catalog.heroes;
  const played = recordHero(newSeries(), first);
  const context = adviceContext(played, catalog)!;
  assert.equal(context.turn, 2);
  assert.equal(context.team, "B");
  assert.deepEqual(context.history, [{ side: "blue", kind: "ban", heroId: first.id, hero: first.name }]);
  assert.deepEqual(context.legalHeroes.map(h => h.id), [second.id, "102"]);
  assert.deepEqual(context.legalHeroes[0].lanes, ["游走"]);
});

test("the assistant never receives a blind decider's private picks or a completed series", () => {
  const series = newSeries(7, true);
  const games: Series["games"] = Array.from({ length: 6 }, (_, i) => ({
    blueTeam: "A", winner: i % 2 ? "A" : "B", history: [],
  }));
  const blind = recordHero({ ...series, games }, catalog.heroes[0]);
  assert.equal(adviceContext(blind, catalog), null);
  assert.equal(adviceContext({ ...series, bestOf: 1, games: [games[0]] }, catalog), null);
});

test("a side swap keeps global pick restrictions with the team in the lookup snapshot", () => {
  const pool: Catalog = { ...catalog, heroes: Array.from({ length: 25 }, (_, i) => ({
    id: String(i + 100), name: `样例${i}`, roles: ["辅助"], lanes: ["游走"], avatar: "",
  })) };
  let first = newSeries();
  for (const hero of pool.heroes.slice(0, 20)) first = recordHero(first, hero);
  const bluePick = first.history.find(action => action.side === "blue" && action.kind === "pick")!;
  const redPick = first.history.find(action => action.side === "red" && action.kind === "pick")!;
  let second: Series = { ...finishGame(first, "A"), blueTeam: "B" };
  for (const ban of pool.heroes.slice(20, 24)) second = recordHero(second, ban);
  const snapshot = adviceContext(second, pool)!;
  assert.equal(snapshot.team, "B");
  assert.equal(snapshot.kind, "pick");
  assert.equal(snapshot.legalHeroes.some(hero => hero.id === redPick.heroId), false);
  assert.equal(snapshot.legalHeroes.some(hero => hero.id === bluePick.heroId), true);
});

test("shared picks exclude either team's spent forms, retain past bans and stay out of forecasts", async t => {
  const heroes = Array.from({ length: 27 }, (_, i) => ({
    ...catalog.heroes[0], id: String(i === 4 ? 581 : i === 20 ? 582 : 100 + i), name: `样例${i}`,
  }));
  const pool = { ...catalog, heroes };
  assert.equal(adviceContext(newSeries(), pool)!.sharedPickIds, undefined);
  const first = heroes.slice(0, 20).reduce((s, h) => recordHero(s, h), newSeries());
  let second: Series = { ...finishGame(first, "A"), blueTeam: "B" };
  assert.equal(adviceContext({ ...second, globalBP: false }, pool)!.sharedPickIds, undefined);
  const ban = adviceContext(second, pool)!;
  // B bans against A. A spent 581, B spent 105, neither spent the previously banned 100.
  assert.ok(!ban.legalHeroes.some(h => h.id === "582") && ban.legalHeroes.some(h => h.id === "105"));
  assert.ok(!ban.sharedPickIds!.includes("105") && ban.sharedPickIds!.includes("100"));
  for (const hero of heroes.slice(21, 25)) second = recordHero(second, hero);
  const pick = adviceContext(second, pool)!;
  assert.ok(pick.legalHeroes.some(h => h.id === "582") && !pick.legalHeroes.some(h => h.id === "105"));
  assert.ok(!pick.sharedPickIds!.includes("582") && !pick.sharedPickIds!.includes("121"));
  second = recordHero(second, heroes[25]);
  const context = adviceContext(second, pool)!;
  assert.ok(!context.sharedPickIds!.includes("125") && context.sharedPickIds!.includes("126"));
  t.mock.method(globalThis, "fetch", async (_url: string, options: RequestInit) => {
    const body = JSON.parse(options.body as string);
    assert.deepEqual(body.context.legalHeroes, []);
    assert.ok(!("sharedPickIds" in body.context));
    return Response.json({ recommendations: [], winEstimate: { blue: 50, red: 50, reason: "合成" } });
  });
  await requestBPAnalysis(context, { recommendations: false, winEstimate: true }, null,
    new AbortController().signal, forecastMatchup(second, {}));
});

test("lookup evidence uses complete lane data for the requested position, while plain replies need no evidence", () => {
  const snapshot = adviceContext(newSeries(), catalog)!;
  snapshot.legalHeroes[0].lanes = undefined;
  const heroes = snapshot.legalHeroes.slice(1).map(({ id, name, lanes }) => ({ id, name, lanes: lanes! }));
  const evidence = { callId: "fixture-turn-1", lane: "游走", heroes, unknownLaneCount: 1 };
  const answer = { reply: "本手有两名打过游走的英雄。", evidence };
  assert.deepEqual(readAssistantReply(answer, snapshot), {
    ...answer, evidence: { ...evidence, unseen: [{ id: "100", name: "样例100" }] },
  });
  assert.deepEqual(readAssistantReply({ reply: "普通答复" }, snapshot), { reply: "普通答复" });
  for (const invalid of [
    { ...evidence, heroes: [heroes[0]] },
    { ...evidence, heroes: [heroes[0], { ...heroes[1], id: "999" }] },
    { ...evidence, heroes: [heroes[0], { ...heroes[1], lanes: ["中路"] }] },
    { ...evidence, unknownLaneCount: 0 },
    { ...evidence, callId: "" },
  ]) {
    assert.throws(() => readAssistantReply({ reply: answer.reply, evidence: invalid }, snapshot), /局面不一致/);
  }
  const next = adviceContext(recordHero(newSeries(), catalog.heroes[1]), catalog)!;
  assert.throws(() => readAssistantReply(answer, next), /局面不一致/);
});

test("typed local checks leave other questions and tactical follow-ups to chat", () => {
  const context = adviceContext(newSeries(), catalog)!;
  assert.deepEqual(localCheck("双方分路", context), { check: "lineups" });
  assert.deepEqual(localCheck(" 双方还缺哪些分路？ ", context), { check: "lineups" });
  assert.deepEqual(localCheck("本手补位", context), { check: "fit" });
  assert.deepEqual(localCheck("本手谁能补位？", context), { check: "fit" });
  assert.equal(localCheck("本手补位应该优先考虑谁？", context), null);
  assert.equal(localCheck("双方分路有什么风险？", context), null);
});

test("typed partner checks use only legal heroes on the first turn of a consecutive pick", () => {
  const pool: Catalog = { ...catalog, heroes: Array.from({ length: 22 }, (_, i) => ({
    id: String(i + 100), name: `样例${i}`, roles: [], lanes: ["中路"], avatar: "",
  })) };
  let series = newSeries();
  const pairs: number[] = [];
  for (const hero of pool.heroes.slice(0, 20)) {
    const context = adviceContext(series, pool)!;
    const query = localCheck("双选补位", context);
    if (canPair(context)) {
      pairs.push(context.turn);
      assert.deepEqual(query, { check: "fit" });
      assert.deepEqual(localCheck(`双选补位  ${hero.name}`, context), { check: "fit", heroId: hero.id });
      const unavailable = localCheck("双选补位 样例100", context);
      assert.ok(unavailable && "error" in unavailable);
    } else {
      assert.ok(query && "error" in query);
    }
    series = recordHero(series, hero);
  }
  assert.deepEqual(pairs, [6, 8, 18]);
  assert.equal(adviceContext(series, pool), null);
});

test("local checks send only the snapshot and check, while chat keeps the connection header", async t => {
  const context = adviceContext(newSeries(), catalog)!;
  const responses: { headers: Headers; payload: unknown }[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, options: RequestInit) => {
    assert.equal(url, "/api/ai/chat");
    responses.push({ headers: new Headers(options.headers), payload: JSON.parse(options.body as string) });
    return Response.json({ reply: "合成回答" });
  });
  const signal = new AbortController().signal;
  const messages = [{ role: "user" as const, content: "合成追问" }];
  const connection = { id: "saved", provider: "openai" as const, model: "offline", baseUrl: "https://example.com" };
  await askAssistant(context, { check: "lineups" }, signal);
  await askAssistant(context, { check: "fit", heroId: "101" }, signal);
  await askAssistant(context, { messages, connection }, signal);
  const snapshot = JSON.parse(JSON.stringify(context));
  assert.deepEqual(responses.map(item => item.payload), [
    { context: snapshot, check: "lineups" }, { context: snapshot, check: "fit", heroId: "101" },
    { context: snapshot, messages },
  ]);
  assert.deepEqual(responses.map(item => item.headers.get("X-BPMind-Connection")), [null, null, "saved"]);
});

test("synthetic event evidence stays distinct from the current legal pool", () => {
  const context = adviceContext(newSeries(), catalog)!;
  const analyticsEvidence = {
    callId: "test", leagueId: "123", league: "合成赛事", sourceVersion: "test",
    facts: [{ label: "胜率", value: "1/2", numerator: 1, denominator: 2 }], notes: ["合成样例"],
  };
  const reply = { reply: "合成复盘", analyticsEvidence };
  assert.deepEqual(readAssistantReply(reply, context), reply);
  assert.throws(() => readAssistantReply({ ...reply, evidence: {} }, context));
  assert.throws(() => readAssistantReply({ ...reply, analyticsEvidence: { ...analyticsEvidence, facts: [{}] } }, context));
});

test("only validated review identifiers and filters travel with a follow-up", () => {
  const context = adviceContext(newSeries(), catalog)!;
  const review = { topic: "relations", leagueId: "20250002", trigger: "509", candidate: "175", context: "enemy", turn: 6 };
  const answer = (scope: unknown) => readAssistantReply({
    reply: "任意标题 · 先前统计 7/11",
    analyticsEvidence: { leagueId: "20250002", league: "合成", sourceVersion: "test", callId: "1", notes: [], facts: [], scope },
  }, context);
  assert.deepEqual(assistantMessage(answer(review)), { role: "assistant", content: "赛事复盘", review });
  assert.doesNotThrow(() => answer({ leagueId: "20250002", topic: "player", player: "合成", team: "1", hero: null }));
  for (const change of [{ leagueId: "123" }, { turn: 18 }, { candidate: "英雄" }, { context: "other" }, { facts: [] }]) {
    assert.throws(() => answer({ ...review, ...change }));
  }
});
