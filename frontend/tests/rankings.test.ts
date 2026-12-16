import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement } from "react";
import type { HeroStats, Report, Tournament } from "../src/analytics/model.ts";
import { button, click, loadComponent, render, typeInto } from "./dom.ts";

const { Rankings } = await loadComponent<typeof import("../src/analytics/Rankings")>("/src/analytics/Rankings.tsx");
const event: Tournament = {
  league: "test", name: "合成赛事", start: "", end: "", blue: 5, series: 3, games: 10, regular: 10,
  blind: 0, pool_known: 10, entrants: 2, kpl_teams: 2, kpl_players: 3, hero_count: 3, invalid_time_series: 0,
};
function hero(name: string, picks: number, wins: number, bans: number, first = 0): HeroStats {
  return { hero: name, name, picks, wins, bans, first_picks: first, blue_picks: first,
    eligible_first_picks: first, available_first: 10, blind_picks: 0, blind_wins: 0 };
}
const report: Report = {
  heroes: [hero("甲", 2, 0, 7), hero("乙", 4, 3, 1, 1), hero("丙", 0, 0, 6)],
  allies: [["甲", "乙", 2, 0]], opponents: [["乙", "甲", 2, 2]],
  teams: [
    { team: "1", name: "青队", games: 10, wins: 6, series: 3, series_wins: 1, rosters: 2, changes_in_series: 1 },
    { team: "2", name: "白队", games: 10, wins: 4, series: 3, series_wins: 2, rosters: 1, changes_in_series: 0 },
  ],
  players: [
    { player: "山", team: "1", games: 6, wins: 4, main_lane: "游走", regular: 6, pool_size: 3, effective_pool: 2.31 },
    { player: "水", team: "2", games: 8, wins: 2, main_lane: "中路", regular: 8, pool_size: 4, effective_pool: 2.34 },
    { player: "风", team: "2", games: 1, wins: 0, main_lane: "游走", regular: 1, pool_size: 1, effective_pool: null },
  ],
  mastery: [{ player: "山", team: "1", hero: "乙", lane: "游走", games: 2, wins: 1 }],
};

function order() {
  return [...document.querySelectorAll(".event-scroll tbody button")].map(el => el.getAttribute("aria-label")!.slice(2, -2));
}
function values(row: number) {
  const tr = document.querySelectorAll(".event-scroll tbody tr")[row];
  return [...tr.querySelectorAll("td")].map(cell => cell.textContent);
}
function search() {
  return document.querySelector<HTMLInputElement>("input[type=search]")!;
}

test("hero headers sort the displayed metric, keeping a missing win rate after zero in both directions", async () => {
  await render(createElement(Rankings, { catalog: null, event, report }));
  assert.deepEqual(order(), ["甲", "丙", "乙"]);
  assert.deepEqual(values(0), ["90.0%", "2", "7", "0.0%0 / 2", "0"]);
  await click("选用");
  assert.deepEqual(order(), ["乙", "甲", "丙"]);
  await click("禁用");
  assert.deepEqual(order(), ["甲", "丙", "乙"]);
  await click("选用胜率");
  assert.deepEqual(order(), ["乙", "甲", "丙"]);
  await click("选用胜率");
  assert.deepEqual(order(), ["甲", "乙", "丙"]);
  assert.equal(button("选用胜率").parentElement?.getAttribute("aria-sort"), "ascending");
  await click("一抢次数");
  assert.equal(order()[0], "乙");
});

test("changing rankings resets the filter and sort, and compares exact player metrics before rounding", async () => {
  await render(createElement(Rankings, { catalog: null, event, report }));
  await click("一抢次数");
  await typeInto(search(), "甲");
  assert.deepEqual(order(), ["甲"]);
  await click("战队");
  assert.equal(search().value, "");
  assert.equal(search().placeholder, "搜索战队");
  assert.deepEqual(order(), ["青队", "白队"]);
  assert.deepEqual(values(0), ["60.0%", "10", "33.3%1 / 3", "3"]);
  await click("系列赛胜率");
  assert.deepEqual(order(), ["白队", "青队"]);
  await click("选手");
  assert.equal(search().placeholder, "搜索选手、战队或分路");
  assert.deepEqual(order(), ["白队水", "青队山", "白队风"]);
  await click("胜局");
  assert.deepEqual(values(0), ["6", "4", "66.7%", "3", "2.3"]);
  await click("有效英雄池");
  assert.deepEqual(order(), ["白队水", "青队山", "白队风"]);
  await click("有效英雄池");
  assert.deepEqual(order(), ["青队山", "白队水", "白队风"]);
  await typeInto(search(), "游走");
  assert.deepEqual(order(), ["青队山", "白队风"]);
  await click("查看青队山详情");
  assert.match(document.querySelector("dialog[open] table")!.textContent!, /乙游走/);
  await click("关闭详情");
  await click("英雄");
  assert.equal(button("BP 率").parentElement?.getAttribute("aria-sort"), "descending");
});

test("the selected detail follows pagination and search, and ally and opponent tabs stay distinct", async () => {
  const more = Array.from({ length: 6 }, (_, i) => hero("补" + i, 1, 1, 0));
  const data = { ...report, heroes: [...report.heroes, ...more] };
  await render(createElement(Rankings, { catalog: null, event, report: data }));
  await click("对方选用");
  assert.match(document.querySelector("aside table caption")!.textContent!, /甲的对方选用/);
  await click("英雄下一页");
  assert.deepEqual(order(), ["补5"]);
  assert.equal(document.querySelector("aside h2")?.textContent, "补5");
  await typeInto(search(), "甲");
  assert.deepEqual(order(), ["甲"]);
  assert.equal(button("同队搭配").getAttribute("aria-pressed"), "true");
  await typeInto(search(), "不存在");
  assert.equal(document.querySelector("aside"), null);
  await click("清除筛选");
  assert.equal(order().length, 8);
  assert.ok(document.activeElement === search());
});

test("winless teams rank before unknown records even when the report puts missing games first", async () => {
  const teams = [
    { ...report.teams[0], games: 0, wins: 0, series: 0, series_wins: 0 },
    { ...report.teams[1], wins: 0, series_wins: 0 },
  ];
  await render(createElement(Rankings, { catalog: null, event, report: { ...report, teams } }));
  await click("战队");
  assert.deepEqual(order(), ["白队", "青队"]);
  assert.deepEqual(values(1), ["—", "0", "—", "0"]);
  await click("系列赛胜率");
  await click("系列赛胜率");
  assert.deepEqual(order(), ["白队", "青队"]);
});
