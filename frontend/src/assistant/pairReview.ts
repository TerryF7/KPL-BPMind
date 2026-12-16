import type { AdviceContext } from "./advice.ts";
import { actionUsesHero } from "../draft/bpRules.ts";
import { matchPositions } from "../heroes/catalog.ts";

export type PairInputs = {
  roster: { id: string; name: string }[];
  blueSpent: string[];
  redSpent: string[];
};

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

// 分路样本由服务端按决策日读取。页面核对完整组合、本轮合法池和各自的证据引用。
export function readPairReview(value: unknown, context: AdviceContext): PairReview {
  const invalid = new Error("双选会商结果与候选或证据不符，请重试。");
  if (!record(value) || typeof value.source !== "string" ||
      !Array.isArray(value.options) || value.options.length > 3 ||
      !Array.isArray(value.reviews) || value.reviews.length > 2) throw invalid;

  const heroes = new Map(context.legalHeroes.map(hero => [hero.id, hero]));
  const options = new Map<string, PairOption>();
  const facts = new Set<string>();
  const pairs = new Set<string>();
  for (const option of value.options) {
    if (!record(option) || !text(option.id) || options.has(option.id) || !text(option.title) ||
        !Array.isArray(option.heroIds) || option.heroIds.length !== 2 ||
        !Array.isArray(option.lanes) || option.lanes.length !== 2 || new Set(option.lanes).size !== 2 ||
        !option.lanes.every(lane => matchPositions.includes(lane)) || !Array.isArray(option.facts)) throw invalid;
    const [first, second] = option.heroIds.map(id => heroes.get(id));
    if (!first || !second || !option.title.includes(first.name) || !option.title.includes(second.name) ||
        actionUsesHero({ side: context.side, kind: "pick", phase: 0, heroId: first.id, hero: first.name }, second)) throw invalid;
    const pair = [first.id, second.id].sort().join("/");
    if (pairs.has(pair)) throw invalid;
    pairs.add(pair);
    const required = new Map<string, Role>([[option.id + "_fit", "lineup"], [option.id + "_contest", "opponent"]]);
    if (context.turn === 18) required.set(option.id + "_last", "opponent");
    for (const fact of option.facts) {
      if (!record(fact) || !text(fact.id) || facts.has(fact.id) || !role(fact.role) || !text(fact.text)) throw invalid;
      if (!fact.id.startsWith(option.id + "_") || (fact.id === option.id + "_last" && context.turn !== 18)) throw invalid;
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
        (review.role === "opponent" && context.turn === 18 && !review.refs.includes(option.id + "_last"))) throw invalid;
    reviews.set(review.role, review as Review);
  }
  const status = options.size === 0 ? "empty" : reviews.size === 0 ? "local" : reviews.size === 1 ? "partial"
    : reviews.get("lineup")?.optionId === reviews.get("opponent")?.optionId ? "agree" : "disagree";
  if (value.status !== status) throw invalid;
  return { status, source: value.source, options: [...options.values()], reviews: [...reviews.values()] };
}
