import assert from "node:assert/strict";
import test from "node:test";
import { adviceContext, askAssistant, readAssistantReply } from "../src/assistant/advice.ts";
import { pairReviewInputs } from "../src/assistant/bpAnalysis.ts";
import { reviewBasis, reviewPins, type PairReview } from "../src/assistant/pairReview.ts";
import { ReviewSession, reviewKey, type ReviewTask } from "../src/assistant/reviewSession.ts";
import { newSeries, recordHero } from "../src/draft/series.ts";

const heroes = Array.from({ length: 28 }, (_, i) => ({
  id: String(100 + i), name: "合成" + i, roles: [], lanes: [i === 20 ? "中路" : "游走"], avatar: "",
}));
const catalog = { heroes, fetchedAt: "2026-10-01", sourceUrl: "" };
const connection = { id: "test", model: "fixture", provider: "openai" as const, baseUrl: "https://example.invalid/v1" };
function task(turn: number): ReviewTask {
  const series = heroes.slice(0, turn - 1).reduce(recordHero, newSeries());
  return { session: 1, inputs: pairReviewInputs(series, catalog), context: adviceContext(series, catalog)!,
    connection, strategy: "adaptive" };
}

function answer(turn: number) {
  const pair = [6, 8, 18].includes(turn);
  const action = turn <= 4 || (turn >= 11 && turn <= 16) ? "禁用 " : "选用 ";
  const options = [0, 1].map(i => {
    const chosen = pair ? [heroes[20], heroes[21 + i]] : [heroes[21 + i]];
    const lanes = pair ? ["中路", "游走"] : ["游走"];
    return { id: "p" + i, heroIds: chosen.map(h => h.id), lanes,
      title: action + chosen.map((hero, j) => hero.name + "（" + lanes[j] + "）").join(" + "),
      facts: ["fit", "contest", ...([18, 19].includes(turn) ? ["last"] : [])].map(suffix => ({
        id: "p" + i + "_" + suffix, role: suffix === "fit" ? "lineup" as const : "opponent" as const, text: "合成事实",
      })) };
  });
  const pairReview: PairReview = { options, source: "合成", status: "disagree",
    reviews: (["lineup", "opponent"] as const).map((role, i) => ({
      role, optionId: options[i].id, refs: options[i].facts.filter(f => f.role === role).map(f => f.id),
      judgment: "合成推断", risk: "风险", response: "应对",
    })) };
  return { reply: "合成评审", pairReview, reviewRoute: { turn, strategy: "adaptive", execution: "dual", reason: "分歧依据" } };
}

test("all twenty turns validate the action, number of candidates and role evidence", async t => {
  let turn = 0;
  t.mock.method(globalThis, "fetch", async (_url: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body));
    assert.equal(body.strategy, "adaptive");
    assert.equal(body.mode, "draftReview");
    assert.equal(body.context.turn, turn);
    assert.equal(new Headers(init.headers).get("X-BPMind-Connection"), connection.id);
    assert.deepEqual(Object.keys(body).sort(), ["blueSpent", "context", "mode", "redSpent", "roster", "strategy"]);
    return Response.json(answer(turn));
  });
  for (turn = 1; turn <= 20; turn++) {
    const { context, inputs, strategy } = task(turn);
    const reply = await askAssistant(context, { connection, draftReview: { ...inputs, strategy } }, new AbortController().signal);
    assert.deepEqual(reply, answer(turn));
    assert.throws(() => readAssistantReply(answer(turn), context), /提问不符/);
    assert.throws(() => readAssistantReply(answer(turn), context, "single"), /执行方式/);
  }
});

test("rejects stale decisions, fabricated actions and missing last-pick citations", () => {
  const parse = (turn: number, transform: (data: ReturnType<typeof answer>) => void) => {
    const data = answer(turn);
    transform(data);
    return readAssistantReply(data, task(turn).context, "adaptive");
  };
  assert.throws(() => parse(19, d => d.pairReview.reviews[1].refs.pop()), /证据/);
  assert.throws(() => parse(19, d => { d.reviewRoute.turn = 18; }), /执行方式/);
  assert.throws(() => parse(1, d => { d.reviewRoute.execution = "local"; }), /执行方式/);
  assert.throws(() => parse(1, d => { d.pairReview.options[0].title = "选用 合成21（游走）"; }), /候选/);
  assert.throws(() => parse(1, d => {
    d.pairReview.options[0].title = "禁用 合成21（打野）";
    d.pairReview.options[0].lanes = ["打野"];
  }), /候选/);
  assert.throws(() => parse(20, d => { d.pairReview.options[0].facts.push({ id: "p0_last", role: "opponent", text: "虚构" }); }), /候选/);
  assert.throws(() => parse(8, d => { d.pairReview = answer(9).pairReview; }), /候选/);
  assert.throws(() => parse(9, d => { d.pairReview = answer(8).pairReview; }), /候选/);
  assert.throws(() => parse(9, d => { d.pairReview.options[0].heroIds[0] = "100"; }), /候选/);
});

test("pins preserve both groups on disagreement and never mix partners", () => {
  const { pairReview } = answer(6);
  const pins = reviewPins(pairReview);
  assert.deepEqual(pins.map(p => p.heroId), ["120", "121", "122"]);
  assert.match(pins[0].reason, /阵容分析.*合成21/);
  assert.match(pins[0].reason, /对手分析.*合成22/);
  assert.doesNotMatch(pins[1].reason, /合成22/);
  assert.doesNotMatch(pins[2].reason, /合成21/);
  const local = reviewPins({ ...pairReview, status: "local", reviews: [] });
  assert.equal(local.length, 2);
  assert.match(local[0].reason, /本地排序/);
  assert.deepEqual(reviewPins(), []);
});

test("each rationale precedes its own cited data and excludes unrelated historical matchups", () => {
  for (const turn of [1, 5, 6, 8, 11, 18, 19, 20]) {
    const { pairReview } = answer(turn);
    const [left, right] = pairReview.options;
    const [lineup, opponent] = pairReview.reviews;
    lineup.judgment = "先手开团，队友接应";
    opponent.judgment = "限制对方进场";
    left.facts[0].text = "主分路 30 局";
    right.facts[1].text = "争抢点为游走";
    right.facts.push({ id: "p1_versus", role: "opponent", text: "未引用的对阵 12 局" });
    opponent.backgroundRef = "p1_versus";
    const pins = reviewPins(pairReview);
    assert.match(pins.find(p => p.heroId === left.heroIds.at(-1))!.reason,
      /战术推断 · 先手开团，队友接应\n事实依据 · 主分路 30 局/);
    const rightText = pins.find(p => p.heroId === right.heroIds.at(-1))!.reason;
    assert.match(rightText, /战术推断 · 限制对方进场\n事实依据 · 争抢点为游走/);
    assert.doesNotMatch(rightText, /30 局|12 局/);
    assert.equal(reviewBasis(left, []).facts, "主分路 30 局");
    assert.equal(reviewBasis(right, [opponent]).facts, right.facts.filter(f => opponent.refs.includes(f.id)).map(f => f.text).join(" "));
  }
});

test("uncited opponent appearances supplement a contest-only judgment without becoming a model citation", () => {
  const { pairReview } = answer(1);
  const [, option] = pairReview.options;
  const [, review] = pairReview.reviews;
  const appearances = { id: "p1_opponent", role: "opponent" as const, text: "对方游走出场 9 局。" };
  option.facts.push({ id: "p1_lineup", role: "lineup", text: "己方游走出场 20 局。" }, appearances);
  assert.deepEqual(reviewBasis(option, [review]), { facts: "合成事实", extra: appearances.text });
  assert.match(reviewPins(pairReview)[1].reason, /事实依据 · 合成事实\n程序补充 · 对方游走出场 9 局。$/);
  assert.deepEqual(review.refs, ["p1_contest"]);
  review.refs.push(appearances.id);
  assert.deepEqual(reviewBasis(option, [review]), { facts: "合成事实 " + appearances.text, extra: undefined });
  assert.doesNotMatch(reviewPins(pairReview)[1].reason, /程序补充|己方游走/);
});

test("when both roles agree the pair is named once and both judgments precede the facts", () => {
  const { pairReview } = answer(6);
  const choice = pairReview.options[0];
  pairReview.status = "agree";
  pairReview.reviews[1].optionId = choice.id;
  pairReview.reviews[1].refs = [choice.id + "_contest"];
  const pins = reviewPins(pairReview);
  assert.equal(pins.length, 2);
  assert.equal(pins[0].reason, pins[1].reason);
  assert.deepEqual(pins[0].reason.split("\n"), [
    "阵容分析、对手分析 · " + choice.title, "阵容推断 · 合成推断", "对手推断 · 合成推断", "事实依据 · 合成事实 合成事实",
  ]);
});

test("requests are coalesced and undo reuses only the exact confirmed position", async t => {
  const store = new ReviewSession();
  const first = task(1);
  const fake = t.mock.method(globalThis, "fetch", async (_url: string, init: RequestInit) =>
    Response.json(answer(JSON.parse(String(init.body)).context.turn)));
  await Promise.all([store.run(first), store.run(first), store.run(first, true)]);
  await store.run(task(2));
  await store.run(first);
  assert.equal(fake.mock.callCount(), 2);
  assert.deepEqual(store.read(reviewKey(first))?.answer, answer(1));
  for (const change of [{ session: 2 }, { strategy: "dual" as const }, { connection: { ...connection, id: "new" } },
    { inputs: { ...first.inputs, redSpent: ["123"] } }, { context: { ...first.context, redTeamId: "42" } }]) {
    assert.equal(store.read(reviewKey({ ...first, ...change })), undefined);
  }
});

test("stopping, switching positions or a service error never starts a paid retry", async t => {
  const store = new ReviewSession();
  const first = task(1);
  const key = reviewKey(first);
  let finish!: (response: Response) => void;
  const late = new Promise<Response>(resolve => { finish = resolve; });
  let controller: AbortSignal | null | undefined;
  const fake = t.mock.method(globalThis, "fetch", async (_url: string, init: RequestInit) => {
    if (JSON.parse(String(init.body)).context.turn === 2) return new Response(null, { status: 503 });
    controller = init.signal;
    return late;
  });
  const pending = store.run(first);
  assert.ok(store.read(key)?.pending);
  await store.run(task(2));
  assert.ok(controller?.aborted);
  finish(Response.json(answer(1)));
  await pending;
  assert.equal(store.read(key)!.error, "评审已停止。");
  assert.equal(store.read(key)?.answer, undefined);
  await store.run(first);
  await store.run(task(2));
  assert.equal(fake.mock.callCount(), 2);
  await store.run(task(2), true);
  assert.equal(fake.mock.callCount(), 3);
});

test("without a connection only an explicit local request is allowed", async t => {
  const store = new ReviewSession();
  const local = { ...task(5), connection: null };
  const fake = t.mock.method(globalThis, "fetch", async (_url: string, init: RequestInit) => {
    assert.equal(new Headers(init.headers).get("X-BPMind-Local-Only"), "1");
    const data = answer(5);
    data.pairReview.reviews = [];
    data.pairReview.status = "local";
    data.reviewRoute.execution = "local";
    return Response.json(data);
  });
  await store.run(local);
  assert.equal(fake.mock.callCount(), 0);
  await store.run(local, true);
  assert.equal(store.read(reviewKey(local))?.answer?.reviewRoute?.execution, "local");
});
