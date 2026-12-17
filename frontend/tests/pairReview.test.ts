import assert from "node:assert/strict";
import test from "node:test";
import { adviceContext, askAssistant, canPair, readAssistantReply } from "../src/assistant/advice.ts";
import { chatMessages } from "../src/assistant/chatMemory.ts";
import { streamReply, type ChatTrace } from "../src/assistant/chatStream.ts";
import { pairReviewInputs } from "../src/assistant/bpAnalysis.ts";
import { finishGame, newSeries, recordHero } from "../src/draft/series.ts";

const heroes = Array.from({ length: 24 }, (_, i) => ({
  id: String(100 + i), name: "合成" + i, roles: [], lanes: [i === 20 ? "中路" : "游走"], avatar: "",
}));
const catalog = { heroes, fetchedAt: "2026-10-01", sourceUrl: "" };
const pairReview = pairReviewInputs(newSeries(), catalog);
const at = (turn: number) => adviceContext(heroes.slice(0, turn - 1).reduce(recordHero, newSeries()), catalog)!;
const context = at(6);
const draftReview = { ...pairReview, strategy: "dual" as const };
const options = [0, 1].map(i => ({
  id: "option" + i, title: "选用 合成20（中路） + 合成" + (21 + i) + "（游走）", heroIds: ["120", String(121 + i)], lanes: ["中路", "游走"],
  facts: ["lineup", "opponent"].map(role => ({ id: "option" + i + (role === "lineup" ? "_fit" : "_contest"), role, text: "合成依据" })),
}));
const reviews = ["lineup", "opponent"].map((role, i) => ({
  role, optionId: options[i].id, refs: [options[i].facts[i].id], judgment: "合成判断", risk: "合成风险", response: "合成建议",
}));
const result = { status: "disagree", source: "合成", options, reviews };
const reviewRoute = { turn: 6, strategy: "dual", execution: "dual", reason: "合成依据" };
const answer = { reply: "合成评审", pairReview: result, reviewRoute };
const signal = new AbortController().signal;

test("only turns 6, 8 and 18 offer two picks per review; no chat history enters the review or receives its result", async t => {
  const windows = Array.from({ length: 20 }, (_, i) => i + 1).filter(turn => canPair(at(turn)));
  assert.deepEqual(windows, [6, 8, 18]);
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    assert.equal(url, "/api/ai/chat");
    assert.equal(new Headers(init.headers).get("x-bpmind-connection"), "connection");
    assert.deepEqual(JSON.parse(init.body as string), { mode: "draftReview", context, ...draftReview });
    return Response.json(answer);
  });
  const connection = { id: "connection", provider: "openai" as const, model: "synthetic", baseUrl: "https://example.com" };
  const verified = await askAssistant(context, { draftReview, connection }, signal);
  assert.deepEqual(verified, answer);
  const exchange = { local: false, question: "双选评审", position: { game: 1, turn: 6 }, prefix: [], answer: verified };
  const current = { ...exchange, question: "继续", answer: undefined };
  assert.deepEqual(chatMessages([exchange], current), [{ role: "user", content: "继续" }]);
});

test("local-only requests carry no model connection and stream the review trace without model output", async t => {
  const traceId = "0123456789abcdef".repeat(2);
  const step = { step: "pair_merge", status: "partial", ms: 2, retry: 0, deps: ["pair_evidence"], refs: [],
    kind: "answer", reason: "local_only" };
  const trace = { traceId, route: "draft_review", ms: 3, status: "partial", steps: [step] };
  const local = { reply: "本地", reviewRoute: { ...reviewRoute, execution: "local" }, pairReview: { ...result, status: "local", reviews: [] } };
  t.mock.method(globalThis, "fetch", async (_: string, init: RequestInit) => {
    const headers = new Headers(init.headers);
    assert.equal(headers.get("x-bpmind-local-only"), "1");
    assert.ok(!headers.has("x-bpmind-connection"));
    const frames = [
      { type: "progress", step: "pair_evidence", traceId, status: "running", content: "private" },
      { type: "answer", traceId, answer: local, trace },
    ];
    return new Response(frames.map(f => JSON.stringify(f)).join("\n"), { headers: { "Content-Type": "application/x-ndjson" } });
  });
  const traces: ChatTrace[] = [], progress: string[] = [];
  const reply = await askAssistant(context, { draftReview, connection: null }, signal, {
    trace: row => traces.push(row), progress: text => progress.push(text),
  });
  assert.deepEqual(reply, local);
  assert.deepEqual(progress, ["核对候选方案与双方可选池 · 进行中"]);
  assert.equal(traces[0].route, "本手评审");
  assert.equal(traces[0].steps[0].reason, "仅本地核对");
});

test("pair reviews bind the status, distinct roles, legal pairs and citations to one another", () => {
  const parse = (changes: object) => readAssistantReply({ ...answer, pairReview: { ...result, ...changes } }, context, "dual");
  assert.throws(() => readAssistantReply(answer, context));
  assert.throws(() => readAssistantReply({ reply: "合成" }, context, "dual"));
  assert.throws(() => parse({ status: "agree" }));
  assert.throws(() => parse({ reviews: [{ ...reviews[0], comparison: "伪造对比" }, reviews[1]] }));
  assert.throws(() => parse({ reviews: [reviews[0], { ...reviews[1], comparison: {} }] }));
  assert.ok(parse({ reviews: [reviews[0], { ...reviews[1], comparison: "争抢人数未知" }] }));
  assert.throws(() => parse({ reviews: [reviews[0], reviews[0]], status: "agree" }));
  for (const refs of [[], ["option1_fit"], ["option0_contest"], ["option0_fit", "option0_fit"]]) {
    assert.throws(() => parse({ reviews: [{ ...reviews[0], refs }, reviews[1]] }));
  }
  for (const fields of [{ heroIds: ["120", "120"] }, { heroIds: ["100", "121"] }, { lanes: ["游走", "游走"] },
    { title: "合成20" }, { facts: options[1].facts }, { id: options[1].id }]) {
    assert.throws(() => parse({ options: [{ ...options[0], ...fields }, options[1]] }));
  }
  assert.ok(parse({ status: "partial", reviews: [reviews[1]] }));
  assert.ok(parse({ status: "agree", reviews: [reviews[0], { ...reviews[1], optionId: "option0", refs: ["option0_contest"] }] }));
  assert.throws(() => parse({ status: "empty", options: [], reviews: [] }));
  assert.throws(() => readAssistantReply({ ...answer, reviewRoute: undefined }, context, "dual"));
  assert.throws(() => parse({ options: [{ ...options[0], title: "合成20 + 合成21" }, options[1]] }));
});

test("a historical matchup may be marked as context only for its original opponent option", () => {
  const id = "option1_versus";
  const facts = [...options[1].facts, { id, role: "opponent", text: "合成交手" },
    { id: "option1_opponent", role: "opponent", text: "合成出场" }];
  const selected = [options[0], { ...options[1], facts }];
  const parse = (changes: object, current = selected) => readAssistantReply({ ...answer, pairReview: {
    ...result, options: current, reviews: [reviews[0], { ...reviews[1], backgroundRef: id, ...changes }],
  } }, context, "dual");
  assert.equal(parse({}).pairReview?.reviews[1].backgroundRef, id);
  assert.throws(() => parse({}, options));
  assert.throws(() => parse({ backgroundRef: "option0_versus" }));
  assert.throws(() => parse({ backgroundRef: "option1_opponent" }));
  assert.throws(() => parse({ refs: ["option1_contest", id] }));
  assert.throws(() => parse({ refs: ["option1_opponent"] }));
});

test("the review roster keeps spent heroes, excludes catalog-only entries and follows teams across side swaps", () => {
  const first = heroes.slice(0, 20).reduce(recordHero, newSeries());
  const second = { ...finishGame(first, "A"), blueTeam: "B" as const };
  const pool = { ...catalog, heroes: [...heroes, { ...heroes[0], id: "800", scopeNote: "仅图鉴" }] };
  const inputs = pairReviewInputs(second, pool);
  const picks = first.history.filter(a => a.kind === "pick");
  assert.deepEqual(inputs.blueSpent, picks.filter(a => a.side === "red").map(a => a.heroId));
  assert.deepEqual(inputs.redSpent, picks.filter(a => a.side === "blue").map(a => a.heroId));
  assert.deepEqual(inputs.roster, heroes.map(({ id, name }) => ({ id, name })));
  assert.deepEqual(pairReviewInputs({ ...second, globalBP: false }, pool), pairReview);
});

test("cancelling a pair review discards its answer and leaves ordinary chat available", async t => {
  const controller = new AbortController();
  t.mock.method(globalThis, "fetch", async (_: string, init: RequestInit) => {
    if (JSON.parse(init.body as string).mode === "draftReview") {
      assert.equal(init.signal, controller.signal);
      controller.abort();
      return new Response(new ReadableStream(), { headers: { "Content-Type": "application/x-ndjson" } });
    }
    return Response.json({ reply: "普通问答" });
  });
  const unexpected = () => assert.fail("a cancelled request must not publish progress or a trace");
  await assert.rejects(askAssistant(context, { draftReview, connection: null }, controller.signal, {
    progress: unexpected, trace: unexpected,
  }), { name: "AbortError" });
  assert.deepEqual(await askAssistant(context, {
    connection: null, messages: [{ role: "user", content: "核对" }],
  }, signal), { reply: "普通问答" });
});

test("a last-window opinion must cite both contest and remaining space for its own option", () => {
  const finalOptions = options.map(option => ({
    ...option, facts: [...option.facts, { role: "opponent", id: option.id + "_last", text: "合成末选" }],
  }));
  const parse = (refs: string[]) => readAssistantReply({ ...answer, reviewRoute: { ...reviewRoute, turn: 18 }, pairReview: {
    ...result, options: finalOptions, reviews: [reviews[0], { ...reviews[1], refs }],
  } }, at(18), "dual");
  assert.throws(() => parse(["option1_contest"]));
  assert.throws(() => parse(["option1_last"]));
  assert.throws(() => parse(["option1_contest", "option0_last"]));
  assert.ok(parse(["option1_contest", "option1_last"]));
});

test("comparison verifies both options, including facts not cited by the selected reviewers", () => {
  const parse = (first: typeof options[number]) => readAssistantReply({
    ...answer, pairReview: { ...result, options: [first, options[1]] },
  }, context, "dual");
  const [fit, contest] = options[0].facts;
  for (const facts of [
    [fit], [fit, { ...contest, role: "lineup" }], [fit, { ...contest, id: "other_contest" }],
    [fit, contest, { ...contest, id: "option0_last" }],
  ]) assert.throws(() => parse({ ...options[0], facts }));
  assert.throws(() => parse({ ...options[0], title: options[1].title, heroIds: [...options[1].heroIds].reverse() }));
});

test("review failures display known causes without forwarding model text", async () => {
  const traceId = "0123456789abcdef".repeat(2);
  const codes = ["focus_conflict", "actor_conflict", "unconfirmed_enemy", "passive_threat", "unknown_code"];
  const steps = codes.map(reason => ({
    step: "opponent", status: "partial", kind: "plan", ms: 1, retry: 0, deps: [], refs: [], reason, draft: "private",
  }));
  const trace = { traceId, route: "draft_review", status: "partial", steps, ms: 5 };
  const frame = { type: "answer", traceId, trace, answer: { reply: "合成" } };
  const traces: ChatTrace[] = [];
  await streamReply(new Response(JSON.stringify(frame)), signal, {
    progress: () => assert.fail("unexpected progress"), trace: value => traces.push(value),
  });
  assert.deepEqual(traces[0].steps.map(s => s.reason), [
    "负责行动的分路不在所选组合中", "执行动作的阵营或分路不符", "预判对象不在对方已选阵容中",
    "未说明对方如何主动施压", "未能完成该步骤",
  ]);
  assert.ok(!JSON.stringify(traces).includes("private"));
});
