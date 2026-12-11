import assert from "node:assert/strict";
import test from "node:test";
import { draftTurn, filterPool, indexCatalog, orderPool, poolEntries, resolveSelection } from "../src/heroPoolModel.ts";
import { newPeakSeries, newSeries, recordHero, recordPeakLineup } from "../src/series.ts";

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

test("catalog search combines normalized terms with lane and role without crossing field boundaries", () => {
  const { entries } = catalog;
  for (const query of ["  ＹＡＮＧＬＩＹＩ  ", "样例乙", "破晓", "１０１"]) {
    const matches = filterPool(entries, query, "对抗路", "刺客");
    assert.deepEqual(matches.map(item => item.hero.id), ["101"]);
  }
  assert.equal(filterPool(entries, "乙yang", "", "全部").length, 0);
  assert.equal(filterPool(entries, "样例", "游走", "辅助").length, 0);
  assert.equal(filterPool(entries, "限时", "", "全部").length, 1);
});

test("search keeps the original recommendation ranks and sends unavailable heroes to the end", () => {
  const series = recordHero(newSeries(), catalog.byId.get("100")!);
  const recommendations = ["100", "900", "582", "101"].map(heroId => ({ heroId, reason: "合成样例" }));
  const { ordered, suggestions } = orderPool(poolEntries(catalog, series), undefined, recommendations);
  assert.deepEqual(ordered.map(item => item.hero.id), ["582", "101", "102", "581", "100"]);
  assert.deepEqual([...suggestions.keys()], ["582", "101"]);
  const [match] = filterPool(ordered, "破晓", "打野", "战士");
  assert.equal(suggestions.get(match.hero.id)?.rank, 2);
  assert.equal(ordered.at(-1)?.reason, "本局已禁");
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
  const picked = resolveSelection(["100", "900", "999", "581", "581", "582", "101", "102"], catalog.byId, series, turn.max);
  assert.deepEqual(picked.map(hero => hero.id), ["581", "101"]);
  const entries = poolEntries(catalog, series);
  const pending = orderPool(entries, picked, [{ heroId: "582", reason: "合成样例" }]);
  assert.equal(pending.suggestions.has("582"), false);
  assert.equal(pending.ordered.find(item => item.hero.id === "582")?.reason, "己方已选其他形态");
  assert.equal(orderPool(entries).ordered.find(item => item.hero.id === "582")?.reason, null);
});

test("a locked blue lineup does not restrict or reveal red's blind choices", () => {
  const lineup = ["100", "101", "102", "581", "301"].map(id => ({ id, name: `合成英雄${id}` }));
  const red = recordPeakLineup(newPeakSeries(), "blue", lineup);
  const turn = draftTurn(red)!;
  assert.equal(turn.side, "red");
  assert.equal(turn.min, 5);
  assert.deepEqual(poolEntries(catalog, red), poolEntries(catalog, newPeakSeries()));
  assert.equal(draftTurn(recordPeakLineup(red, "red", lineup)), null);
});
