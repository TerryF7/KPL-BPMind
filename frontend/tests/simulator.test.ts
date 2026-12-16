import assert from "node:assert/strict";
import { before, test, type TestContext } from "node:test";
import { act, createElement } from "react";
import { newSeries } from "../src/draft/series.ts";
import { serializeSession, type TeamIds } from "../src/draft/simulationSession.ts";
import { click, loadComponent, render } from "./dom.ts";

let Simulator: typeof import("../src/app/Simulator").Simulator;
let AssistantExtension: typeof import("../src/assistant/AssistantExtension").AssistantExtension;
before(async () => {
  ({ Simulator } = await loadComponent<typeof import("../src/app/Simulator")>("/src/app/Simulator.tsx"));
  ({ AssistantExtension } = await loadComponent<typeof import("../src/assistant/AssistantExtension")>("/src/assistant/AssistantExtension.tsx"));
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
const annual = { name: "合成全年", games: 10, counts: { "100": { 游走: 3 } } };
const connection = { id: "fixture", provider: "openai", model: "mock" };

type Scenario = {
  teamIds?: TeamIds;
  multi?: boolean;
  directory?: () => Response | Promise<Response>;
};

async function start(t: TestContext, { teamIds, multi = false, directory }: Scenario = {}) {
  const requests: { path: string; turn: number; blue?: string; red?: string }[] = [];
  localStorage.setItem("bpmind:kpl-2026-01:series:v1", serializeSession({ regular: newSeries(), practice: null, teamIds }));
  localStorage.setItem("bpmind:ai-enabled", "true");
  localStorage.setItem("bpmind:ai-recommendations", "true");
  localStorage.setItem("bpmind:ai-multiAgent", String(multi));
  localStorage.setItem("bpmind:ai-chat", "true");
  t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    if (path === "/hero-data/catalog.json") return Response.json(catalog);
    if (path === "/analytics-data/lanes.json") return Response.json({ annual });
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
    return Response.json({ reply: "样例回答" });
  });
  await render(createElement(Simulator, { extension: AssistantExtension }));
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
