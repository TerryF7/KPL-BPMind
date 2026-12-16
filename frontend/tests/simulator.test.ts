import assert from "node:assert/strict";
import { before, test, type TestContext } from "node:test";
import { act } from "react";
import { newSeries } from "../src/draft/series.ts";
import { serializeSession, type TeamIds } from "../src/draft/simulationSession.ts";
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
const connection = { id: "fixture", provider: "openai", model: "mock" };

type Scenario = {
  teamIds?: TeamIds;
  multi?: boolean;
  directory?: () => Response | Promise<Response>;
  chat?: (signal: AbortSignal) => Response | Promise<Response>;
  lanes?: (path: string) => Response | Promise<Response>;
  importFailure?: boolean;
};

async function start(t: TestContext, { teamIds, multi = false, directory, chat, lanes, importFailure }: Scenario = {}) {
  const requests: { path: string; turn: number; blue?: string; red?: string }[] = [];
  localStorage.setItem("bpmind:kpl-2026-01:series:v1", serializeSession({ regular: newSeries(), practice: null, teamIds }));
  localStorage.setItem("bpmind:ai-enabled", "true");
  localStorage.setItem("bpmind:ai-recommendations", "true");
  localStorage.setItem("bpmind:ai-multiAgent", String(multi));
  localStorage.setItem("bpmind:ai-chat", "true");
  t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    if (path === "/hero-data/catalog.json") return Response.json(catalog);
    if (path === "/api/ai/lanes" || path === "/analytics-data/lanes.json")
      return lanes ? lanes(path) : Response.json({ annual, decisionDate: today });
    if (path === "/analytics-data/index.json") return Response.json([]);
    if (path === "/team-data/index.json") return directory ? directory() : Response.json({ teams });
    if (path === "/api/ai/status") return Response.json({ connection });
    const { context, mode, strategy } = JSON.parse(String(init.body));
    requests.push({ path, turn: context.turn, blue: context.blueTeamId, red: context.redTeamId });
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

test("a stale non-KPL selection never becomes an implicit generic request", async t => {
  const requests = await start(t, { teamIds: { A: "33" } });
  assert.deepEqual(requests, []);
  assert.match(document.body.textContent, /不在 KPL 名单/);
  await click("选择蓝方战队，当前A 队");
  await click("不选择 · 使用 A 队");
  assert.deepEqual(requests, [{ path: "/api/ai/analysis", turn: 1, blue: undefined, red: undefined }]);
});

function question() {
  const field = document.querySelector<HTMLInputElement>('input[name="question"]');
  assert.ok(field && !field.closest("[hidden]") && !field.disabled);
  return field;
}

async function ask() {
  await typeInto(question(), "本局模拟问题");
  await click("发送问题");
}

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

for (const multi of [false, true]) {
  test((multi ? "review" : "recommendation") + " waits for lane recovery without losing a tentative hero or draft", async t => {
    let failed = true;
    const requests = await start(t, { multi, lanes: () => failed
      ? Response.json({ annual: { ...annual, counts: { "100": { 假分路: 1 } } } }) : Response.json({ annual }) });
    assert.deepEqual(requests, []);
    const hero = () => document.querySelector<HTMLInputElement>('input[aria-label="合成英雄"]')!;
    await act(async () => hero().click());
    await typeInto(question(), "保留草稿");
    failed = false;
    await click("重新加载分路");
    assert.equal(question().value, "保留草稿");
    assert.ok(hero().checked);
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
  const hero = () => document.querySelector<HTMLInputElement>('input[aria-label="合成英雄"]')!;
  await act(async () => hero().click());
  assert.ok(hero().checked);
  await click("AI 辅助");
  assert.match(document.querySelector('[role="alert"]')!.textContent, /AI 辅助暂时不可用.*刷新网页/);
  assert.doesNotMatch(document.body.textContent, /需在本地版运行/);
  await click("BP 模拟");
  assert.ok(hero().checked);
  await click("确认禁用");
  assert.match(document.body.textContent, /第 2 手/);
  assert.deepEqual(requests, []);
});
