import assert from "node:assert/strict";
import test from "node:test";
import { draftTurn } from "../src/draft/turn.ts";
import { byBPRate, filterPool, heroViewKeys, indexCatalog, orderPool, poolEntries, resolveSelection, searchTarget } from "../src/heroes/heroPoolModel.ts";
import { finishGame, newPeakSeries, newSeries, recordHero, recordPeakLineup } from "../src/draft/series.ts";

// Synthetic entries and positions. IDs 581 and 582 share a pick identity in the rule engine.
const catalog = indexCatalog({
  fetchedAt: "2026-01-01", sourceUrl: "https://example.com",
  heroes: [
    { id: "100", name: "样例甲", avatar: "", roles: ["法师"], lanes: ["中路"] },
    { id: "101", name: "样例乙", avatar: "", roles: ["刺客", "战士"], lanes: ["打野", "对抗路"], pinyin: "YangLiYi", title: "破晓" },
    { id: "102", name: "样例丙", avatar: "", roles: ["辅助"] },
    { id: "581", name: "形态甲", avatar: "", roles: ["坦克"] },
    { id: "582", name: "形态乙", avatar: "", roles: ["法师"], lanes: ["中路"] },
    { id: "900", name: "限时英雄", avatar: "", roles: [], scopeNote: "仅图鉴" },
  ],
});

test("BP rate preserves ties, keeps missing heroes last and respects pins and restrictions", () => {
  const entries = poolEntries(catalog, recordHero(newSeries(), catalog.heroes[0]));
  const sorted = byBPRate(entries, [
    { hero: "100", picks: 2, bans: 8 }, { hero: "102", picks: 3, bans: 0 },
    { hero: "101", picks: 0, bans: 3 }, { hero: "582", picks: 1, bans: 5 },
  ]);
  assert.deepEqual(sorted.map(e => e.hero.id), ["100", "582", "101", "102", "581"]);
  assert.deepEqual(entries.map(e => e.hero.id), ["100", "101", "102", "581", "582"]);
  const { ordered } = orderPool(sorted, undefined, { label: "置顶", pins: [{ heroId: "102", reason: "测试" }] });
  assert.deepEqual(ordered.map(e => e.hero.id), ["102", "582", "101", "581", "100"]);
});

test("regular turns share a pool view until a new game or restart and keep a separate catalog", () => {
  let series = newSeries();
  const keys = heroViewKeys(series, 0);
  assert.notEqual(keys.pool, keys.catalog);
  for (let n = 1; n <= 20; n++) {
    series = recordHero(series, { id: String(300 + n), name: `合成英雄${n}` });
    assert.deepEqual(heroViewKeys(series, 0), keys);
  }
  const next = heroViewKeys(finishGame(series, "A"), 0);
  assert.notEqual(next.pool, keys.pool);
  assert.equal(next.catalog, keys.catalog);
  assert.notEqual(heroViewKeys(newSeries(), 1).pool, keys.pool);
});

test("blind picks discard both previous search views on handoff, side swap, reset and reveal", () => {
  const blue = newPeakSeries();
  const heroes = catalog.heroes.slice(0, 4).concat({ id: "201", name: "合成英雄", roles: [], avatar: "" });
  const red = recordPeakLineup(blue, "blue", heroes);
  const revealed = recordPeakLineup(red, "red", heroes);
  const views = [heroViewKeys(newSeries(), 0), heroViewKeys(blue, 0), heroViewKeys(red, 0),
    heroViewKeys(revealed, 0), heroViewKeys({ ...blue, blueTeam: "B" }, 0), heroViewKeys(blue, 1)];
  for (const field of ["pool", "catalog"] as const) {
    assert.equal(new Set(views.map(keys => keys[field])).size, views.length);
  }
});

test("catalog search combines normalized terms with lane and role without crossing field boundaries", () => {
  const { entries } = catalog;
  for (const query of ["  ＹＡＮＧＬＩＹＩ  ", "yáng li yi", "yly", "样例乙", "破晓", "１０１"]) {
    const matches = filterPool(entries, query, "对抗路", "刺客");
    assert.deepEqual(matches.map(item => item.hero.id), ["101"]);
  }
  assert.equal(filterPool(entries, "乙yang", "", "全部").length, 0);
  assert.equal(filterPool(entries, "样例", "游走", "辅助").length, 0);
  assert.equal(filterPool(entries, "限时", "", "全部").length, 1);
});

test("search requires a nonempty query and exactly one match, including blocked entries", () => {
  const series = recordHero(newSeries(), catalog.byId.get("100")!);
  const entries = poolEntries(catalog, series);
  const draft = { turn: draftTurn(series), picked: [] };
  const [blocked, available] = entries;
  assert.equal(searchTarget("　 ", [available], draft), undefined);
  assert.equal(searchTarget("未知", [], draft), undefined);
  assert.equal(searchTarget("样例", [blocked, available], draft), undefined);
  assert.equal(searchTarget("甲", [blocked], draft), undefined);
  assert.equal(searchTarget("乙", [available], { turn: null, picked: [] }), undefined);
  const limited = filterPool(catalog.entries, "限时", "", "全部");
  assert.equal(searchTarget("限时", limited), limited[0].hero);
  assert.equal(searchTarget("限时", limited, draft), undefined);
});

test("search can replace a single preview but never toggles it off or exceeds a double pick", () => {
  const [first, second, third] = catalog.entries;
  const picked = [first.hero];
  const single = { turn: draftTurn(newSeries()), picked };
  assert.equal(searchTarget("甲", [first], single), undefined);
  assert.equal(searchTarget("乙", [second], single), second.hero);

  let series = newSeries();
  for (let id = 201; id <= 205; id++) series = recordHero(series, { id: String(id), name: `合成英雄${id}` });
  const turn = draftTurn(series);
  assert.equal(searchTarget("乙", [second], { turn, picked }), second.hero);
  assert.equal(searchTarget("丙", [third], { turn, picked: [...picked, second.hero] }), undefined);
});

test("pinyin search tolerates catalog spellings and matches initials from the start of a name", () => {
  const { entries } = indexCatalog({
    fetchedAt: "2026-01-01", sourceUrl: "https://example.com",
    heroes: [
      { id: "1", name: "周瑜", pinyin: "zhouyv", avatar: "", roles: [] },
      { id: "2", name: "赵云", pinyin: "zhaoyun", avatar: "", roles: [] },
      { id: "3", name: "姜子牙", pinyin: "jiangziya", avatar: "", roles: [] },
      { id: "4", name: "上官婉儿", pinyin: "shangguanwaner", avatar: "", roles: [] },
    ],
  });
  const find = (query: string) => filterPool(entries, query, "", "全部").map(item => item.hero.name);
  assert.deepEqual(find("ＺＹ"), ["周瑜", "赵云"]);
  assert.deepEqual(find("zhōu yú"), ["周瑜"]);
  assert.deepEqual(find("zhouyv"), ["周瑜"]);
  assert.deepEqual(find("sgwe"), ["上官婉儿"]);
});

test("the default pool keeps available heroes in catalog order without pins", () => {
  const series = recordHero(newSeries(), catalog.byId.get("100")!);
  const { ordered, pins } = orderPool(poolEntries(catalog, series));
  assert.deepEqual(ordered.map(item => item.hero.id), ["101", "102", "581", "582", "100"]);
  assert.equal(pins.size, 0);
});

test("available pins lead the pool once and keep their ranks after filtering", () => {
  const series = recordHero(newSeries(), catalog.byId.get("100")!);
  const items = ["100", "900", "582", "582", "101"].map(heroId => ({ heroId, reason: "合成样例" }));
  const entries = poolEntries(catalog, series);
  const { ordered, pins } = orderPool(entries, undefined, { label: "置顶", pins: items });
  assert.deepEqual(ordered.map(item => item.hero.id), ["582", "101", "102", "581", "100"]);
  assert.deepEqual([...pins.keys()], ["582", "101"]);
  const [match] = filterPool(ordered, "破晓", "打野", "战士");
  assert.deepEqual(pins.get(match.hero.id), { label: "置顶", rank: 2, reason: "合成样例" });
  assert.equal(ordered.at(-1)?.reason, "本局已禁");
  assert.equal(ordered.at(-1)?.usage?.when, "第 1 手");
});

test("a restored double pick excludes invalid IDs and conflicting forms without changing the confirmed pool", () => {
  let series = newSeries();
  for (const id of ["100", "201", "202", "203", "204"]) {
    series = recordHero(series, { id, name: `合成英雄${id}` });
  }
  const turn = draftTurn(series)!;
  assert.equal(turn.side, "red");
  assert.equal(turn.min, 1);
  assert.equal(turn.max, 2);
  assert.equal(turn.compactLabel, "红方 · 第 6–7 手 · 连选");
  assert.equal(turn.nextLabel, "连选后 蓝方连选");
  assert.equal(draftTurn(recordHero(series, catalog.byId.get("581")!))?.nextLabel, "下一手 蓝方连选");
  const picked = resolveSelection(["100", "900", "999", "581", "581", "582", "101", "102"], catalog.byId, series, turn.max);
  assert.deepEqual(picked.map(hero => hero.id), ["581", "101"]);
  const entries = poolEntries(catalog, series);
  const pending = orderPool(entries, picked, { label: "置顶", pins: [{ heroId: "582", reason: "合成样例" }] });
  assert.equal(pending.pins.has("582"), false);
  assert.equal(pending.ordered.find(item => item.hero.id === "582")?.reason, "己方已选其他形态");
  assert.equal(searchTarget("形态乙", filterPool(pending.ordered, "形态乙", "", "全部"), { turn, picked: picked.slice(0, 1) }), undefined);
  assert.deepEqual(pending.ordered.map(item => item.hero.id), orderPool(entries).ordered.map(item => item.hero.id));
  assert.equal(orderPool(entries).ordered.find(item => item.hero.id === "582")?.reason, null);
});

test("unavailable cards identify the original pick and team after switching sides", () => {
  let series = newSeries();
  for (let hand = 1; hand <= 20; hand++) {
    if (hand === 20) assert.equal(draftTurn(series)?.nextLabel, "登记胜方");
    series = recordHero(series, hand === 5 ? catalog.byId.get("581")! : { id: String(200 + hand), name: `合成英雄${hand}` });
  }
  const next = { ...finishGame(series, "A"), blueTeam: "B" as const };
  const entries = poolEntries(catalog, next);
  const original = entries.find(item => item.hero.id === "581")!;
  const otherForm = entries.find(item => item.hero.id === "582")!;
  assert.equal(original.usage?.label, "A 队已选");
  assert.equal(original.usage?.when, "第 1 局");
  assert.equal(otherForm.usage?.label, "形态冲突");
  assert.equal(otherForm.usage?.detail, "第 1 局第 5 手，蓝方 A 队选用形态甲");
});

test("a locked blue lineup does not restrict or reveal red's blind choices", () => {
  const lineup = ["100", "101", "102", "581", "301"].map(id => ({ id, name: `合成英雄${id}` }));
  const red = recordPeakLineup(newPeakSeries(), "blue", lineup);
  const turn = draftTurn(red)!;
  assert.equal(turn.side, "red");
  assert.equal(turn.min, 5);
  assert.deepEqual(poolEntries(catalog, red), poolEntries(catalog, newPeakSeries()));
  const matches = filterPool(poolEntries(catalog, red), "样例甲", "", "全部");
  assert.equal(searchTarget("样例甲", matches, { turn, picked: [] })?.id, "100");
  const full = ["101", "102", "581", "301", "302"].map(id => ({ id, name: `合成英雄${id}`, avatar: "", roles: [] }));
  assert.equal(searchTarget("样例甲", matches, { turn, picked: full }), undefined);
  assert.equal(draftTurn(recordPeakLineup(red, "red", lineup)), null);
});
