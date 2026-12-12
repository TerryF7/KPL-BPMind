import assert from "node:assert/strict";
import test from "node:test";
import { adviceContext, readAssistantReply } from "../src/advice.ts";
import type { Catalog } from "../src/catalog.ts";
import { finishGame, newSeries, recordHero, type Series } from "../src/series.ts";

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

test("lookup evidence uses complete lane data for the requested position, while legacy replies stay plain", () => {
  const snapshot = adviceContext(newSeries(), catalog)!;
  snapshot.legalHeroes[0].lanes = undefined;
  const heroes = snapshot.legalHeroes.slice(1).map(({ id, name, lanes }) => ({ id, name, lanes: lanes! }));
  const evidence = { callId: "fixture-turn-1", lane: "游走", heroes, unknownLaneCount: 1 };
  const answer = { reply: "本手有两名图鉴标注为游走的英雄。", evidence };
  assert.deepEqual(readAssistantReply(answer, snapshot), answer);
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
