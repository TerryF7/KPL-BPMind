import type { AdviceContext } from "./advice.ts";
import { actionUsesHero, consecutiveTurnsAt, turns } from "../draft/bpRules.ts";
import { matchPositions } from "../heroes/catalog.ts";

export type PairInputs = {
  roster: { id: string; name: string }[];
  blueSpent: string[];
  redSpent: string[];
};

export type ReviewStrategy = "single" | "dual" | "adaptive";
export type ReviewRoute = {
  turn: number; strategy: ReviewStrategy; execution: "local" | "single" | "dual"; reason: string;
};

export function canPair(context: AdviceContext) {
  return context.kind === "pick" && consecutiveTurnsAt(turns, context.turn - 1) === 2;
}

type Role = "lineup" | "opponent";
type PairOption = {
  id: string; heroIds: string[]; lanes: string[]; title: string;
  facts: { id: string; role: Role; text: string }[];
};
type Review = {
  role: Role; optionId: string; refs: string[]; comparison?: string | null; backgroundRef?: string | null;
  judgment: string; risk: string; response: string;
};
export type PairReview = {
  status: "agree" | "disagree" | "partial" | "local" | "empty";
  source: string; options: PairOption[]; reviews: Review[];
};

function text(value: unknown): value is string {
  return typeof value === "string" && !!value.trim();
}

function role(value: unknown): value is Role {
  return value === "lineup" || value === "opponent";
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function readReviewRoute(value: unknown, context: AdviceContext, strategy: ReviewStrategy, result: PairReview): ReviewRoute {
  if (!record(value) || value.turn !== context.turn || value.strategy !== strategy || !text(value.reason) ||
      (value.execution !== "local" && value.execution !== "single" && value.execution !== "dual") ||
      (value.execution === "local" && result.reviews.length) || (result.status === "empty" && value.execution !== "local") ||
      (strategy !== "adaptive" && value.execution !== "local" && value.execution !== strategy)) {
    throw new Error("评审执行方式与本手设置不符。");
  }
  return { turn: context.turn, strategy, execution: value.execution, reason: value.reason };
}

// 分路样本由服务端按决策日读取。页面核对动作、候选人数、本轮合法池和各自的证据引用。
export function readPairReview(value: unknown, context: AdviceContext, draft = false): PairReview {
  const invalid = new Error("评审结果与候选或证据不符，请重试。");
  const size = canPair(context) ? 2 : 1;
  const last = context.turn === 18 || context.turn === 19;
  if (!record(value) || typeof value.source !== "string" ||
      !Array.isArray(value.options) || value.options.length > 3 ||
      !Array.isArray(value.reviews) || value.reviews.length > 2) throw invalid;

  const heroes = new Map(context.legalHeroes.map(hero => [hero.id, hero]));
  const options = new Map<string, PairOption>();
  const facts = new Set<string>();
  const pairs = new Set<string>();
  for (const option of value.options) {
    if (!record(option) || !text(option.id) || options.has(option.id) || !text(option.title) ||
        !Array.isArray(option.heroIds) || option.heroIds.length !== size ||
        !Array.isArray(option.lanes) || option.lanes.length !== size || new Set(option.lanes).size !== size ||
        !option.lanes.every(lane => matchPositions.includes(lane)) || !Array.isArray(option.facts)) throw invalid;
    const [first, second] = option.heroIds.map(id => heroes.get(id));
    if (!first || !option.title.includes(first.name) || (size === 2 && (!second || !option.title.includes(second.name) ||
        actionUsesHero({ side: context.side, kind: "pick", phase: 0, heroId: first.id, hero: first.name }, second)))) throw invalid;
    const lanes = option.lanes;
    const label = context.kind === "ban" ? "禁用 " : "选用 ";
    if (draft && option.title !== label + option.heroIds.map((id, i) => `${heroes.get(id)!.name}（${lanes[i]}）`).join(" + ")) throw invalid;
    const pair = [...option.heroIds].sort().join("/");
    if (pairs.has(pair)) throw invalid;
    pairs.add(pair);
    const required = new Map<string, Role>([[option.id + "_fit", "lineup"], [option.id + "_contest", "opponent"]]);
    if (last) required.set(option.id + "_last", "opponent");
    for (const fact of option.facts) {
      if (!record(fact) || !text(fact.id) || facts.has(fact.id) || !role(fact.role) || !text(fact.text)) throw invalid;
      if (!fact.id.startsWith(option.id + "_") || (fact.id === option.id + "_last" && !last)) throw invalid;
      if (required.get(fact.id) === fact.role) required.delete(fact.id);
      facts.add(fact.id);
    }
    if (required.size) throw invalid;
    options.set(option.id, option as PairOption);
  }

  const reviews = new Map<Role, Review>();
  for (const review of value.reviews) {
    if (!record(review) || !role(review.role) || reviews.has(review.role) || !text(review.optionId) ||
        ![review.judgment, review.risk, review.response].every(text) || !Array.isArray(review.refs) ||
        !review.refs.length || new Set(review.refs).size !== review.refs.length) throw invalid;
    if (review.comparison != null && (review.role !== "opponent" || !text(review.comparison))) throw invalid;
    const option = options.get(review.optionId);
    if (!option) throw invalid;
    const cited = [...review.refs];
    if (review.backgroundRef != null) {
      if (review.role !== "opponent" || review.backgroundRef !== option.id + "_versus" ||
          cited.includes(review.backgroundRef)) throw invalid;
      cited.push(review.backgroundRef);
    }
    if (cited.length > 3 || !cited.every(id => option.facts.some(f => f.id === id && f.role === review.role))) throw invalid;
    const required = option.id + (review.role === "lineup" ? "_fit" : "_contest");
    if (!review.refs.includes(required) ||
        (review.role === "opponent" && last && !review.refs.includes(option.id + "_last"))) throw invalid;
    reviews.set(review.role, review as Review);
  }
  const status = options.size === 0 ? "empty" : reviews.size === 0 ? "local" : reviews.size === 1 ? "partial"
    : reviews.get("lineup")?.optionId === reviews.get("opponent")?.optionId ? "agree" : "disagree";
  if (value.status !== status) throw invalid;
  return { status, source: value.source, options: [...options.values()], reviews: [...reviews.values()] };
}

// 只引用当前方案。对手只提争抢点时，另列同一候选的战队记录，不能当作模型引用。
export function reviewBasis(option: PairOption, reviews: Review[]) {
  const refs = new Set(reviews.flatMap(r => r.refs));
  if (!reviews.length) refs.add(option.id + "_fit");
  const facts = option.facts.filter(f => refs.has(f.id)).map(f => f.text).join(" ");
  const contestOnly = reviews.some(r => r.role === "opponent" && r.refs.length === 1 && r.refs[0] === option.id + "_contest");
  const extra = contestOnly ? option.facts.find(f => f.role === "opponent" && f.id === option.id + "_opponent")?.text : undefined;
  return { facts, extra };
}

// 意见不同时分别标注来源，不能把两组不同搭档拼成一个新组合。
export function reviewPins(result?: PairReview) {
  if (!result) return [];
  const pins = new Map<string, string[]>();
  for (const option of result.options) {
    const selected = result.reviews.filter(r => r.optionId === option.id);
    if (!selected.length && (result.reviews.length || option !== result.options[0])) continue;
    const source = selected.map(r => r.role === "lineup" ? "阵容分析" : "对手分析").join("、") || "本地排序";
    const reasons = selected.map(r => {
      const label = selected.length === 1 ? "战术推断" : r.role === "lineup" ? "阵容推断" : "对手推断";
      return label + " · " + r.judgment;
    });
    const { facts, extra } = reviewBasis(option, selected);
    const lines = [source + " · " + option.title, ...reasons, "事实依据 · " + facts];
    if (extra) lines.push("程序补充 · " + extra);
    const reason = lines.join("\n");
    for (const id of option.heroIds) {
      pins.set(id, [...(pins.get(id) ?? []), reason]);
    }
  }
  return [...pins].map(([heroId, reasons]) => ({ heroId, reason: reasons.join("\n") }));
}
