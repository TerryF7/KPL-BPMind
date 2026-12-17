import assert from "node:assert/strict";
import { before, test, type TestContext } from "node:test";
import { act } from "react";
import { finishGame, newSeries, recordHero, type Series } from "../src/draft/series.ts";
import { restoreSession, serializeSession, type TeamIds } from "../src/draft/simulationSession.ts";
import { snapshotDate } from "../src/heroes/catalog.ts";
import { click, loadComponent, render, typeInto } from "./dom.ts";

let localSimulator: typeof import("../src/app/localSimulator").localSimulator;
let assistant: typeof import("../src/assistant/AssistantExtension");
before(async () => {
  ({ localSimulator } = await loadComponent<typeof import("../src/app/localSimulator")>("/src/app/localSimulator.tsx"));
  assistant = await loadComponent<typeof assistant>("/src/assistant/AssistantExtension.tsx");
});

const saved = { A: "11", B: "22" };
const teams = [
  { id: "11", name: "甲", kpl: true, matches: 10 },
  { id: "22", name: "乙", kpl: true, matches: 12 },
  { id: "33", name: "丙", kpl: false, matches: 1 },
];
const catalog = {
  fetchedAt: "2026-04-01", sourceUrl: "https://example.com", gameVersion: "test",
  heroes: [{ id: "100", name: "合成英雄", roles: ["辅助"], avatar: "/hero-data/avatars/100.jpg" }],
};
const today = snapshotDate(new Date().toISOString());
const annual = { name: today.slice(0, 4) + "年全年赛事", games: 10, counts: { "100": { 游走: 3 } } };
const connection = { id: "fixture", provider: "openai", model: "mock", baseUrl: "https://api.openai.com/v1" };

type Scenario = {
  teamIds?: TeamIds;
  regular?: Series;
  rawSave?: string;
  enabled?: boolean;
  automatic?: boolean;
  connected?: boolean;
  forecast?: boolean;
  multi?: boolean;
  directory?: () => Response | Promise<Response>;
  status?: () => Response | Promise<Response>;
  chat?: (signal: AbortSignal) => Response | Promise<Response>;
  lanes?: (path: string) => Response | Promise<Response>;
  importFailure?: boolean;
};

const storageKey = "bpmind:kpl-2026-01:series:v1";
function session() {
  return restoreSession(JSON.parse(localStorage.getItem(storageKey)!));
}

async function start(t: TestContext, scenario: Scenario = {}) {
  const { teamIds, regular = newSeries(), multi = false, directory, chat, lanes, importFailure } = scenario;
  const requests: { path: string; turn: number; blue?: string; red?: string }[] = [];
  localStorage.setItem(storageKey, scenario.rawSave ?? serializeSession({ regular, practice: null, teamIds }));
  localStorage.setItem("bpmind:ai-enabled", String(scenario.enabled ?? true));
  localStorage.setItem("bpmind:ai-recommendations", String(scenario.automatic ?? true));
  localStorage.setItem("bpmind:ai-winEstimate", String(scenario.forecast ?? false));
  localStorage.setItem("bpmind:ai-multiAgent", String(multi));
  localStorage.setItem("bpmind:ai-chat", "true");
  t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    if (path === "/hero-data/catalog.json") return Response.json(catalog);
    if (path === "/api/ai/lanes" || path === "/analytics-data/lanes.json")
      return lanes ? lanes(path) : Response.json({ annual, decisionDate: today });
    if (path === "/analytics-data/index.json") return Response.json([]);
    if (path === "/team-data/index.json") return directory ? directory() : Response.json({ teams });
    if (path === "/api/ai/status") return scenario.status?.() ?? Response.json(scenario.connected === false ? { available: false } : { connection });
    const { context, mode, strategy, winEstimate } = JSON.parse(String(init.body));
    requests.push({ path, turn: context.turn, blue: context.blueTeamId, red: context.redTeamId });
    if (winEstimate) return Response.json({
      recommendations: [], winEstimate: { blue: 51, red: 49, reason: "模拟预测" },
    });
    if (path === "/api/ai/analysis") return Response.json({
      recommendations: [], winEstimate: null, decision: { options: [], shortlist: [], source: "合成样例" },
    });
    if (mode === "draftReview") return Response.json({
      reply: "样例评审", pairReview: { status: "empty", options: [], reviews: [], source: "合成样例" },
      reviewRoute: { turn: context.turn, strategy, execution: "local", reason: "无候选" },
    });
    return chat ? chat(init.signal!) : Response.json({ reply: "样例回答" });
  });
  const module = importFailure ? Promise.reject(new Error("Missing assistant chunk")) : Promise.resolve(assistant);
  await render(await localSimulator(module));
  return requests;
}

for (const multi of [false, true]) {
  test((multi ? "review" : "recommendation") + " waits for the saved KPL clubs before sending one request", async t => {
    let finish!: () => void;
    const pending = new Promise<void>(resolve => { finish = resolve; });
    const requests = await start(t, { teamIds: saved, multi, directory: async () => {
      await pending;
      return Response.json({ teams });
    } });
    assert.deepEqual(requests, []);
    await act(async () => finish());
    assert.deepEqual(requests, [{ path: multi ? "/api/ai/chat" : "/api/ai/analysis", turn: 1, blue: "11", red: "22" }]);
  });
}

test("a failed club load requires an explicit retry, while an unassigned side stays generic", async t => {
  let failed = true;
  const requests = await start(t, { teamIds: { A: "11" },
    directory: () => failed ? new Response(null, { status: 503 }) : Response.json({ teams }) });
  assert.deepEqual(requests, []);
  failed = false;
  await click("重新加载");
  assert.deepEqual(requests, [{ path: "/api/ai/analysis", turn: 1, blue: "11", red: undefined }]);
});

test("an intentionally generic draft starts immediately", async t => {
  const requests = await start(t);
  assert.deepEqual(requests, [{ path: "/api/ai/analysis", turn: 1, blue: undefined, red: undefined }]);
});

test("disabling the assistant suppresses chat, reviews and predictions", async t => {
  const requests = await start(t, { enabled: false, multi: true, forecast: true });
  assert.deepEqual(requests, []);
  assert.equal(document.querySelector('input[name="question"]'), null);
  assert.doesNotMatch(document.body.textContent, /本手评审/);
});

for (const connected of [false, true]) {
  test("a manual review waits for the user, connected=" + connected, async t => {
    const requests = await start(t, { multi: true, connected, automatic: !connected });
    assert.deepEqual(requests, []);
    await click(connected ? "开始评审" : "查看候选");
    assert.equal(requests.length, 1);
    assert.match(document.body.textContent, /样例评审/);
  });
}

test("a local forecast after the first pick works without a model or annual lanes", async t => {
  let regular = newSeries();
  for (let id = 200; id < 205; id++) regular = recordHero(regular, { id: String(id), name: "样例" + id });
  const requests = await start(t, { regular, forecast: true, connected: false,
    lanes: () => new Response(null, { status: 503 }) });
  assert.deepEqual(requests, [{ path: "/api/ai/analysis", turn: 6, blue: undefined, red: undefined }]);
  assert.match(document.body.textContent, /51%/);
});

test("a stale non-KPL selection never becomes an implicit generic request", async t => {
  const requests = await start(t, { teamIds: { A: "33" } });
  assert.deepEqual(requests, []);
  assert.match(document.body.textContent, /不在 KPL 名单/);
  await click("选择蓝方战队，当前A 队");
  await click("不选择 · 使用 A 队");
  assert.deepEqual(requests, [{ path: "/api/ai/analysis", turn: 1, blue: undefined, red: undefined }]);
});

function firstHero() {
  const hero = document.querySelector<HTMLInputElement>('input[aria-label="合成英雄"]');
  assert.ok(hero);
  return hero;
}

function question() {
  const field = document.querySelector<HTMLInputElement>('input[name="question"]');
  assert.ok(field && !field.closest("[hidden]") && !field.disabled);
  return field;
}

async function ask() {
  await typeInto(question(), "本局模拟问题");
  await click("发送问题");
}

test("a transient status error hides but does not discard chat, while a different connection clears it", async t => {
  let status = () => Response.json({ connection });
  const requests = await start(t, { status: () => status() });
  await ask();
  await typeInto(question(), "等待重连");
  await click("英雄图鉴");
  status = () => new Response(null, { status: 503 });
  await click("BP 模拟");
  const suspended = document.querySelector('input[name="question"]');
  assert.ok(suspended?.closest("[hidden]"));

  await click("英雄图鉴");
  status = () => Response.json({ connection });
  await click("BP 模拟");
  assert.equal(question().value, "等待重连");
  assert.match(document.body.textContent, /样例回答/);
  assert.equal(requests.length, 2);

  await click("英雄图鉴");
  status = () => Response.json({ connection: { ...connection, id: "replacement" } });
  await click("BP 模拟");
  assert.equal(question().value, "");
  assert.doesNotMatch(document.body.textContent, /样例回答/);
});

test("returning to BP waits for the current connection instead of sending to a stale one", async t => {
  let ready!: (status: Response) => void;
  let status: () => Response | Promise<Response> = () => Response.json({ connection });
  const requests = await start(t, { status: () => status() });
  await typeInto(question(), "不要发到旧连接");
  await click("英雄图鉴");
  status = () => new Promise(resolve => { ready = resolve; });
  await click("BP 模拟");
  assert.ok(document.querySelector('input[name="question"]')?.closest("[hidden]"));
  await act(async () => ready(Response.json({ available: false })));
  assert.equal(question().value, "");
  assert.equal(requests.length, 1);
});

test("leaving BP keeps the same game's answers and draft without resending", async t => {
  const requests = await start(t);
  await ask();
  assert.match(document.body.textContent, /样例回答/);
  await typeInto(question(), "未发出的追问");
  await click("英雄图鉴");
  await click("BP 模拟");
  assert.equal(question().value, "未发出的追问");
  assert.match(document.querySelector('[role="log"]')!.textContent, /样例回答/);
  assert.equal(requests.length, 2);
});

test("leaving BP stops the active question but retains the interrupted exchange", async t => {
  let pending!: AbortSignal;
  await start(t, { chat: signal => new Promise((_, reject) => {
    pending = signal;
    signal.addEventListener("abort", () => reject(signal.reason));
  }) });
  await ask();
  assert.equal(pending.aborted, false);
  await click("英雄图鉴");
  assert.equal(pending.aborted, true);
  await click("BP 模拟");
  assert.match(document.querySelector('[role="log"]')!.textContent, /提问已中止/);
  assert.equal(question().value, "");
});

test("changing clubs discards the failed question, draft and connection error together", async t => {
  await start(t, { teamIds: saved, chat: () => Response.json({ detail: "模拟错误" }, { status: 503 }) });
  await ask();
  assert.match(document.body.textContent, /模拟错误/);
  assert.equal(question().value, "本局模拟问题");
  await click("选择蓝方战队，当前甲");
  await click("不选择 · 使用 A 队");
  assert.equal(question().value, "");
  assert.doesNotMatch(document.body.textContent, /模拟错误/);
  assert.match(question().placeholder, /BP 建议/);
});

test("the live lane sample can start analysis without a static report", async t => {
  const requests = await start(t, { lanes: path => path === "/api/ai/lanes"
    ? Response.json({ annual, decisionDate: today }) : new Response(null, { status: 404 }) });
  assert.equal(requests.length, 1);
  assert.equal(document.querySelector<HTMLSelectElement>('[aria-label="比赛分路筛选"]')?.disabled, false);
});

test("a missing local service still permits a validated annual snapshot", async t => {
  const requests = await start(t, { lanes: path => path === "/api/ai/lanes"
    ? new Response(null, { status: 503 }) : Response.json({ annual }) });
  assert.equal(requests.length, 1);
});

test("opening an unsupported save preserves it until the first confirmed edit", async t => {
  const rawSave = JSON.stringify(recordHero(newSeries(3), catalog.heroes[0]).history);
  await start(t, { rawSave, enabled: false });
  assert.equal(localStorage.getItem(storageKey), rawSave);
  await act(async () => firstHero().click());
  await click("确认禁用");
  assert.deepEqual(session().regular, recordHero(newSeries(), catalog.heroes[0]));
});

for (const multi of [false, true]) {
  test((multi ? "review" : "recommendation") + " waits for lane recovery without losing a tentative hero or draft", async t => {
    let failed = true;
    const requests = await start(t, { multi, lanes: () => failed
      ? Response.json({ annual: { ...annual, counts: { "100": { 假分路: 1 } } } }) : Response.json({ annual }) });
    assert.deepEqual(requests, []);
    await act(async () => firstHero().click());
    await typeInto(question(), "保留草稿");
    failed = false;
    await click("重新加载分路");
    assert.equal(question().value, "保留草稿");
    assert.ok(firstHero().checked);
    assert.equal(requests.length, 1);
    assert.doesNotMatch(document.body.textContent, /重新加载分路/);
  });
}

test("a season with no completed games stays distinct from a failed sample", async t => {
  const requests = await start(t, { lanes: () => Response.json({ annual: { ...annual, games: 0, counts: {} } }) });
  assert.deepEqual(requests, []);
  assert.match(document.body.textContent, /本年度暂无普通局分路样本/);
  assert.doesNotMatch(document.body.textContent, /重新加载分路/);
  await ask();
  assert.match(document.body.textContent, /样例回答/);
});

test("a failed assistant import keeps manual BP and navigation usable", async t => {
  const requests = await start(t, { importFailure: true });
  await act(async () => firstHero().click());
  assert.ok(firstHero().checked);
  await click("AI 辅助");
  assert.match(document.querySelector('[role="alert"]')!.textContent, /AI 辅助暂时不可用.*刷新网页/);
  assert.doesNotMatch(document.body.textContent, /需在本地版运行/);
  await click("BP 模拟");
  assert.ok(firstHero().checked);
  await click("确认禁用");
  assert.match(document.body.textContent, /第 2 手/);
  assert.deepEqual(requests, []);
});

function completedGame(series: Series, winner: "A" | "B", firstId = 200) {
  for (let offset = 0; offset < 20; offset++) {
    series = recordHero(series, { id: String(firstId + offset), name: "合成" + offset });
  }
  return finishGame(series, winner);
}

test("history and cancel preserve a draft, clearing only this game retains teams, score and sides", async t => {
  const regular = { ...completedGame(newSeries(7), "B"), blueTeam: "B" as const, nextBlueTeam: "A" as const };
  await start(t, { regular, teamIds: saved });
  await act(async () => firstHero().click());
  await typeInto(question(), "本局草稿");
  await click("历史对局");
  await click("返回本局");
  assert.equal(question().value, "本局草稿");
  await click("设置");
  await click("清空本局 BP");
  await click("取消");
  assert.ok(firstHero().checked);
  await click("确认禁用");
  assert.equal(session().regular.history.length, 1);
  await click("设置");
  await click("清空本局 BP");
  await click("清空本局 BP");
  assert.deepEqual(session(), { regular, practice: null, teamIds: saved });
  assert.equal(question().value, "");
  assert.ok(!firstHero().checked);
  await click("设置");
  await click("重新开始系列赛");
  await click("清空并开始");
  assert.deepEqual(session(), { regular: newSeries(7), practice: null, teamIds: saved });
});

test("practice isolates the blind lineup, then restores the ordinary preselection and undo", async t => {
  const requests = await start(t);
  await act(async () => firstHero().click());
  await click("设置");
  await click("模拟巅峰对决");
  assert.deepEqual(session().practice?.returnSelection, ["100"]);
  assert.ok(!firstHero().checked);
  assert.equal(document.querySelector('input[name="question"]'), null);
  assert.equal(requests.length, 1);
  await click("设置");
  await click("返回常规局");
  assert.ok(firstHero().checked);
  assert.equal(session().practice, null);
  await click("确认禁用");
  await click("撤销上一手");
  assert.equal(session().regular.history.length, 0);
  assert.ok(!firstHero().checked);
  assert.equal(requests.length, 1);
});

test("correcting a series winner reopens the game and offers side selection", async t => {
  const won = completedGame(completedGame(newSeries(3), "A"), "A", 300);
  await start(t, { regular: won });
  await click("历史对局");
  await click("更正第 2 局胜方");
  await click("改为 B 队 获胜");
  assert.equal(session().regular.games[1].winner, "B");
  assert.match(document.querySelector("dialog[open]")!.textContent, /第 3 局选边/);
  await click("交换阵营");
  await click("确认选边");
  assert.equal(session().regular.blueTeam, "B");
  assert.ok(!firstHero().disabled);
});

test("an incompatible format prompts before clearing the series and respects cancellation", async t => {
  const regular = completedGame(completedGame(newSeries(5), "A"), "B", 300);
  await start(t, { regular, teamIds: saved });
  async function chooseBO1() {
    await click("设置");
    const format = document.querySelector<HTMLSelectElement>('select[name="bestOf"]')!;
    await act(async () => {
      format.value = "1";
      format.dispatchEvent(new window.Event("change", { bubbles: true }));
    });
    assert.match(document.querySelector("dialog[open]")!.textContent, /按新设置开始系列赛/);
  }
  await chooseBO1();
  await click("取消");
  assert.deepEqual(session().regular, regular);
  await chooseBO1();
  await click("清空并开始");
  assert.deepEqual(session(), { regular: newSeries(1), practice: null, teamIds: saved });
});
