import assert from "node:assert/strict";
import test from "node:test";
import { adviceContext, askAssistant, assistantMessage, readAssistantReply } from "../src/assistant/advice.ts";
import { chatMessages, confirmedPrefix, gameKey } from "../src/assistant/chatMemory.ts";
import { streamReply, type ChatTrace } from "../src/assistant/chatStream.ts";
import { newSeries, recordHero } from "../src/draft/series.ts";

const hero = { id: "109", name: "合成甲", lanes: ["中路"], roles: [], avatar: "" };
const catalog = { heroes: [hero], fetchedAt: "2026-10-01", sourceUrl: "" };
const context = adviceContext(newSeries(), catalog)!;
const traceId = "0123456789abcdef".repeat(2);
const step = { step: "candidates", kind: "tool", ms: 14, status: "ok", deps: ["route"],
  retry: 0, refs: [1], callId: "0123456789abcdef", privateField: "secret" };
const trace = { traceId, status: "ok", route: "mixed", ms: 32, steps: [step], privateField: "secret",
  budget: { steps: 45, requests: 1, ms: 44968, tokens: null, privateField: "secret" } };
const progress = { traceId, type: "progress", kind: "tool", status: "running", content: "secret" };
const evidence = { callId: "pool", lane: "中路", heroes: [{ id: hero.id, name: hero.name, lanes: hero.lanes }], unknownLaneCount: 0 };
const scope = { topic: "event" as const, leagueId: "20260004" };
const analyticsEvidence = { callId: "events", leagueId: scope.leagueId, league: "合成年总", sourceVersion: "v1",
  facts: [{ label: "普通局", value: "12" }], notes: [], scope };
const answer = { reply: "合成回答", analyticsEvidence, evidence };
const terminal = { traceId, type: "answer", answer, trace };
function stream(...lines: unknown[]) {
  const bytes = new TextEncoder().encode(lines.map(v => JSON.stringify(v)).join("\r\n"));
  return new Response(new ReadableStream({
    start(controller) {
      for (let i = 0; i < bytes.length; i += 7) controller.enqueue(bytes.subarray(i, i + 7));
      controller.close();
    },
  }), { headers: { "Content-Type": "application/x-ndjson; charset=utf-8" } });
}
function receive() {
  const traces: ChatTrace[] = [], updates: string[] = [];
  return { traces, updates, progress: (text: string) => updates.push(text), trace: (t: ChatTrace) => traces.push(t) };
}
const signal = new AbortController().signal;

test("tool corrections show a safe progress label and reason", async () => {
  const events = receive();
  const correction = { ...step, step: "repair", kind: "plan", status: "retry", retry: 1, reason: "no_match" };
  await streamReply(stream({ ...progress, ...correction }, { ...terminal, trace: { ...trace, steps: [correction] } }),
    signal, events);
  assert.deepEqual(events.updates, ["修正工具参数 · 重试"]);
  assert.equal(events.traces[0].steps[0].reason, "查询对象未匹配");
  assert.ok(!JSON.stringify(events).includes("secret"));
});

test("first tournament lookup shows initialization progress", async () => {
  const events = receive();
  await streamReply(stream({ ...progress, step: "analytics_init", kind: "context" }, terminal), signal, events);
  assert.deepEqual(events.updates, ["初始化赛事统计数据 · 进行中"]);
});

test("fitting and resampling preserve the same response stream across keep-alives", async () => {
  for (const [step, label] of [["report_fit", "生成单届完整统计"], ["report_interval", "按系列赛重抽 500 次"]]) {
    const events = receive();
    const start = { ...progress, step, kind: "context" };
    const body = [start, null, { ...start, status: "ok" }, terminal].map(v => v ? JSON.stringify(v) : "").join("\n");
    assert.deepEqual(await streamReply(new Response(body), signal, events), answer);
    assert.deepEqual(events.updates, [label + " · 进行中", label + " · 完成"]);
  }
});

test("split UTF-8 frames expose only progress labels and verified mixed answers", async t => {
  t.mock.method(globalThis, "fetch", async (_: string, options: RequestInit) => {
    const headers = new Headers(options.headers);
    assert.equal(headers.get("accept"), "application/x-ndjson");
    assert.equal(headers.get("x-bpmind-local-only"), "1");
    assert.ok(!headers.has("x-bpmind-connection"));
    return stream(progress, terminal);
  });
  const events = receive();
  const result = await askAssistant(context, { messages: [{ role: "user", content: "问" }], connection: null }, signal, events);
  assert.deepEqual(result, answer);
  assert.deepEqual(events.updates, ["查询数据 · 进行中"]);
  assert.equal(events.traces[0].steps[0].kind, "查询数据");
  assert.deepEqual(events.traces[0].budget, { steps: 45, requests: 1, ms: 44968, tokens: undefined });
  assert.ok(!JSON.stringify(events).includes("secret"));
  assert.deepEqual(assistantMessage(result), { role: "assistant", content: "赛事复盘", review: scope });
  assert.throws(() => readAssistantReply({ ...answer, evidence: { ...evidence, heroes: [] } }, context));
  assert.throws(() => readAssistantReply({ ...answer, analyticsEvidence: { ...analyticsEvidence, facts: [null] } }, context));
});

test("round advice distinguishes a local check from a completed model recommendation", async () => {
  const events = receive();
  const partial = { ...trace, status: "partial", route: "direct", steps: [
    { ...step, step: "answer", kind: "answer", status: "partial", reason: "output_limit" },
    { ...step, step: "local_check" },
  ] };
  await streamReply(stream({ ...terminal, trace: partial }), signal, events);
  const [view] = events.traces;
  assert.equal(view.status, "部分完成");
  assert.equal(view.steps[0].reason, "模型达到输出上限");
  assert.equal(view.steps[1].step, "分路核对");
});

test("failed, incomplete and mismatched traces never emit answers", async () => {
  const events = receive();
  await assert.rejects(streamReply(stream(progress), signal, events), /提前结束/);
  await assert.rejects(streamReply(stream(progress, { ...terminal, traceId: "b".repeat(32) }), signal, events), /核实/);
  await assert.rejects(streamReply(stream({ ...terminal, trace: { ...trace, steps: [{}] } }), signal, events), /核实/);
  await assert.rejects(streamReply(stream({ type: "error", detail: "已超时", trace, traceId }), signal, events), /已超时/);
  assert.equal(events.traces.length, 1);
});

test("cancel releases the stream while waiting for another chunk", async () => {
  const controller = new AbortController();
  let cancelled = false;
  const response = new Response(new ReadableStream({ cancel() { cancelled = true; } }));
  const result = streamReply(response, controller.signal, receive());
  controller.abort();
  await assert.rejects(result, { name: "AbortError" });
  assert.ok(cancelled && !response.body?.locked);
});

test("a chat session belongs to the game, teams, format, catalog and connection, not the current turn", () => {
  const game = newSeries();
  const session = { session: 0, teams: { A: "11", B: "22" }, gameVersion: "S45", connectionId: "first" };
  const key = gameKey(game, session);
  assert.equal(gameKey(recordHero(game, hero), session), key);
  for (const change of [{ gameVersion: "S46" }, { teams: { A: "33", B: "22" } },
    { teams: { A: "11" } }, { session: 1 }, { connectionId: "second" }]) {
    assert.notEqual(gameKey(game, { ...session, ...change }), key);
  }
  assert.notEqual(gameKey({ ...game, blueTeam: "B" }, session), key);
  assert.notEqual(gameKey({ ...game, bestOf: 7 }, session), key);
  assert.notEqual(gameKey({ ...game, globalBP: !game.globalBP }, session), key);
  assert.notEqual(gameKey({ ...game, games: [{ blueTeam: "A", winner: "B", history: [] }] }, session), key);
});

test("undo removes stale answers", () => {
  const next = adviceContext(recordHero(newSeries(), hero), catalog)!;
  assert.deepEqual(confirmedPrefix(next), [hero.id]);
  const position = { game: 1, turn: 1 };
  const rounds = [1, 2, 3, 4].map(i => ({ position, question: String(i), prefix: [], local: false, answer }));
  const latest = rounds[3];
  const messages = chatMessages([...rounds, { ...latest, question: "旧分支", prefix: [hero.id] },
    { ...latest, local: true }, { ...latest, answer: undefined }, { ...latest, position: { game: 2, turn: 1 } }],
    { local: false, position: { game: 1, turn: 2 }, prefix: ["110"], question: "下一手" });
  assert.deepEqual(messages.filter(m => m.role === "user"), [
    ...["2", "3", "4"].map(content => ({ role: "user", position, content })),
    { role: "user", content: "下一手" },
  ]);
  assert.ok(!JSON.stringify(messages).includes("合成回答"));
});

test("optional JSON fallback keeps verified plain replies, without uploading the UI trace", async t => {
  const events = receive();
  t.mock.method(globalThis, "fetch", async (_: string, options: RequestInit) => {
    const headers = new Headers(options.headers);
    assert.equal(headers.get("x-bpmind-connection"), "saved");
    assert.equal(headers.get("x-bpmind-local-only"), null);
    assert.ok(!String(options.body).includes("traceId"));
    return Response.json(answer);
  });
  const connection = { id: "saved", provider: "openai" as const, model: "fixture", baseUrl: "https://example.invalid" };
  const result = await askAssistant(context, { messages: [{ role: "user", content: "问" }], connection }, signal, events);
  assert.deepEqual(result, answer);
  assert.deepEqual(events.traces, []);
});

test("unrecognized codes cannot expose provider text or raw tool identifiers", async () => {
  const events = receive();
  const unsafe = { ...step, step: "secret", deps: ["secret"], reason: "secret", kind: "secret" };
  const final = { ...terminal, trace: { ...trace, route: "secret", steps: [unsafe] } };
  await streamReply(stream(final), signal, events);
  assert.ok(!JSON.stringify(events.traces).includes("secret"));
  const unredacted = { ...terminal, trace: { ...trace, steps: [{ ...step, callId: "secret" }] } };
  await assert.rejects(streamReply(stream(unredacted), signal, events), /核实/);
});

test("pair review distinguishes missing evidence, bad references, unsupported claims and malformed replies", async () => {
  const events = receive();
  const steps = ["missing_reference", "invalid_reference", "unsupported_claim", "invalid_format", "refusal",
    "output_limit", "abstain"].map(reason => ({ ...step, kind: "plan", status: "partial", step: "opponent", reason }));
  await streamReply(stream({ ...terminal, trace: { ...trace, route: "draft_review", steps } }), signal, events);
  assert.deepEqual(events.traces[0].steps.map(s => s.reason), [
    "缺少必引的补位、争抢或末选依据", "方案或引用编号不符", "战术推断含未核验的事实或英雄名",
    "模型返回格式错误", "模型拒答", "模型达到输出上限", "依据不足，暂不推荐",
  ]);
});

test("pair diagnostics distinguish expression restrictions from draft conflicts", async () => {
  const events = receive();
  const steps = ["hero_mention", "numeric_claim", "contest_unknown", "pick_stage"].map(
    reason => ({ ...step, kind: "plan", status: "partial", step: "opponent", reason }));
  await streamReply(stream({ ...terminal, trace: { ...trace, route: "draft_review", steps } }), signal, events);
  assert.deepEqual(events.traces[0].steps.map(s => s.reason), [
    "战术推断含英雄名", "战术推断含数字或胜率", "争抢情况未知，无法支持该判断", "战术推断混入禁选动作或越过当前手次",
  ]);
});

test("comparison follow-ups preserve only verified identifiers and filters", () => {
  const comparison = { leagueId: "20260004", ids: ["509", "108"], metrics: ["普通局胜率"], pool: false, previous: true };
  const result = readAssistantReply({ reply: "不可继承的数字 7/11", comparison }, context);
  assert.deepEqual(assistantMessage(result), { role: "assistant", content: "赛事对比", comparison });
  for (const change of [{ ids: ["509", "509"] }, { metrics: ["private"] }, { injected: true }, { pool: true }]) {
    assert.throws(() => readAssistantReply({ reply: "合成", comparison: { ...comparison, ...change } }, context));
  }
});
