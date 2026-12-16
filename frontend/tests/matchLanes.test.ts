import assert from "node:assert/strict";
import test from "node:test";
import { annualCatalog, snapshotDate, withMatchLanes } from "../src/heroes/catalog.ts";
import { fetchLocalLanes } from "../src/assistant/annualLanes.ts";
import { indexCatalog, filterPool, poolEntries } from "../src/heroes/heroPoolModel.ts";
import { newSeries } from "../src/draft/series.ts";
import { adviceContext, readAssistantReply } from "../src/assistant/advice.ts";

const raw = { fetchedAt: "2026-12-01", sourceUrl: "https://example.com", heroes: [
  { id: "100", name: "样例甲", roles: ["刺客"], lanes: ["打野", "对抗路"], avatar: "", laneSource: "manual" as const },
  { id: "101", name: "样例乙", roles: ["法师"], lanes: ["中路"], avatar: "" },
] };

test("catalog and simulator filter only match positions and keep the entire legal pool", () => {
  const sample = { name: "合成赛事", games: 12, counts: { "100": { 游走: 1, 中路: 10 } } };
  const catalog = indexCatalog(withMatchLanes(raw, sample));
  assert.deepEqual(catalog.heroes[0].catalogLanes, ["打野", "对抗路"]);
  assert.deepEqual(catalog.heroes[0].lanes, ["中路", "游走"]);
  assert.deepEqual(catalog.heroes[1].lanes, []);
  const series = newSeries();
  for (const entries of [catalog.entries, poolEntries(catalog, series)]) {
    assert.equal(filterPool(entries, "", "", "全部").length, 2);
    assert.equal(filterPool(entries, "", "打野", "全部").length, 0);
    assert.deepEqual(filterPool(entries, "", "中路", "全部").map(e => e.hero.id), ["100"]);
  }
  const context = adviceContext(series, catalog)!;
  assert.deepEqual(context.legalHeroes.map(h => h.lanes), [["中路", "游走"], []]);
  assert.equal(JSON.stringify(context).includes("打野"), false);
  const evidence = { callId: "call", lane: "游走", unknownLaneCount: 1,
    heroes: [{ id: "100", name: "样例甲", lanes: ["中路", "游走"] }] };
  assert.deepEqual(readAssistantReply({ reply: "候选", evidence }, context).evidence,
    { ...evidence, unseen: [{ id: "101", name: "样例乙" }] });
  assert.throws(() => readAssistantReply({ reply: "旧候选", evidence: { ...evidence, lane: "打野" } }, context));
});

test("an unavailable match sample never becomes an official lane fallback", () => {
  const catalog = withMatchLanes(raw);
  assert.deepEqual(catalog.heroes.map(h => h.lanes), [[], []]);
  assert.deepEqual(raw.heroes[0].lanes, ["打野", "对抗路"]);
});

test("draft and guide share primary and rare annual lanes", () => {
  const latest = { name: "合成赛事", games: 12, counts: { "100": { 打野: 8 } } };
  const annual = { name: "合成全年", games: 50, counts: { "100": { 对抗路: 1, 打野: 30, 游走: 2 } } };
  const catalog = indexCatalog(annualCatalog(raw, { ...latest, annual }));
  assert.deepEqual(catalog.heroes[0].lanes, ["打野", "游走", "对抗路"]);
  assert.deepEqual(catalog.heroes[0].match?.counts, annual.counts["100"]);
  assert.deepEqual(catalog.heroes[1].lanes, []);
  assert.equal(filterPool(poolEntries(catalog, newSeries()), "", "对抗路", "全部").length, 1);
  assert.equal(annualCatalog(raw, latest).heroes[0].match, undefined);
});

test("the local fallback ignores an old cutoff and never substitutes the previous year or a single event", async t => {
  const annual = { name: "1999年全年赛事", games: 1, counts: { "100": { 中路: 1 } } };
  let snapshot: unknown = { annual };
  t.mock.method(globalThis, "fetch", async (url: string) => Response.json(
    url === "/api/ai/lanes" ? { annual, decisionDate: "1999-03-01" } : snapshot));
  const signal = new AbortController().signal;
  await assert.rejects(fetchLocalLanes("static", signal), /已过期/);
  snapshot = annual;
  await assert.rejects(fetchLocalLanes("static", signal), /格式有误/);
});

test("an undated or mismatched live response must yield to a current annual snapshot", async t => {
  const today = snapshotDate(new Date().toISOString());
  const annual = { name: today.slice(0, 4) + "年全年赛事", games: 12, counts: { "100": { 中路: 8 } } };
  let live: unknown = { annual: { ...annual, games: 9 } };
  t.mock.method(globalThis, "fetch", async (url: string) => Response.json(
    url === "/api/ai/lanes" ? live : { annual }));
  const signal = new AbortController().signal;
  assert.equal((await fetchLocalLanes("static", signal)).annual.games, 12);
  live = { decisionDate: today, annual: { ...annual, name: "1999年全年赛事" } };
  assert.equal((await fetchLocalLanes("static", signal)).annual.name, annual.name);
});

test("stopping a live lane request does not start a fallback request", async t => {
  const controller = new AbortController();
  const request = t.mock.method(globalThis, "fetch", async () => {
    controller.abort();
    throw controller.signal.reason;
  });
  await assert.rejects(fetchLocalLanes("static", controller.signal), { name: "AbortError" });
  assert.equal(request.mock.callCount(), 1);
});
