import { actionUsesHero, turns } from "../draft/bpRules.ts";
import { adviceContext, canPair, confirmedHistory, type AdviceContext } from "./advice.ts";
import type { PairInputs } from "./pairReview.ts";
import type { Catalog } from "../heroes/catalog.ts";
import { connectionHeaders, type ModelConnection } from "./modelConnection.ts";
import { currentTurns, isPeak, otherTeam, seriesWinner, teamOnSide, type Series, type Team } from "../draft/series.ts";

type CompletedContext = Pick<AdviceContext, "game" | "bestOf" | "globalBP" | "gameVersion" | "history" | "legalHeroes"> & { turn: 21 };
export type AnalysisContext = AdviceContext | CompletedContext;
export type AnalysisFeatures = { recommendations: boolean; winEstimate: boolean };
export type Recommendation = { heroId: string; reason: string };
export type WinEstimate = { blue: number; red: number; reason: string };
type Option = { heroIds: string[]; lanes: string[]; title: string; reason: string; evidence?: string; risk: string; response: string };
export type Decision = { shortlist: string[]; options: Option[]; source: string };
export type BPAnalysis = { recommendations: Recommendation[]; winEstimate: WinEstimate | null; decision?: Decision };

export type Matchup = {
  blueTeamId?: string; redTeamId?: string; blueSpent: string[]; redSpent: string[];
};

export function forecastMatchup(series: Series, teamIds: Partial<Record<Team, string>>): Matchup {
  const spent: Record<Team, string[]> = { A: [], B: [] };
  if (series.globalBP) {
    for (const game of series.games) {
      for (const action of game.history) {
        if (action.kind === "pick") spent[teamOnSide(game.blueTeam, action.side)].push(action.heroId);
      }
    }
  }
  const blue = series.blueTeam;
  const red = otherTeam(blue);
  return { blueTeamId: teamIds[blue], redTeamId: teamIds[red], blueSpent: spent[blue], redSpent: spent[red] };
}

// 对手仍可能选到己方前局已用的英雄，所以评审需要图鉴和双方消耗。
export function pairReviewInputs(series: Series, catalog: Catalog): PairInputs {
  const { blueSpent, redSpent } = forecastMatchup(series, {});
  const roster = catalog.heroes.filter(hero => !hero.scopeNote).map(({ id, name }) => ({ id, name }));
  return { roster, blueSpent, redSpent };
}

export function analysisContext(series: Series, catalog: Catalog | null, teamIds: Partial<Record<Team, string>> = {}): AnalysisContext | null {
  if (!catalog || isPeak(series) || seriesWinner(series)) return null;
  const turn = adviceContext(series, catalog, teamIds);
  if (turn) return turn;
  if (series.history.length !== currentTurns(series).length) return null;
  return {
    game: series.games.length + 1, bestOf: series.bestOf, globalBP: series.globalBP,
    gameVersion: catalog.gameVersion || "未知", turn: 21, legalHeroes: [],
    history: confirmedHistory(series, catalog),
  };
}

export function eligibleFeatures(context: AnalysisContext | null, requested: AnalysisFeatures): AnalysisFeatures {
  return {
    recommendations: requested.recommendations && !!context?.legalHeroes.length,
    winEstimate: requested.winEstimate && !!context?.history.some(action => action.kind === "pick"),
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readDecision(value: unknown, context: AnalysisContext, recommendations: Recommendation[]): Decision {
  const error = new Error("推荐组合与本轮分路不符。");
  const ids = recommendations.map(r => r.heroId);
  if (!isRecord(value) || !Array.isArray(value.options) || !Array.isArray(value.shortlist) ||
      typeof value.source !== "string" || JSON.stringify(value.shortlist) !== JSON.stringify(ids)) throw error;
  const pair = context.turn !== 21 && "side" in context && canPair(context);
  if ((!ids.length !== !value.options.length) || (pair && ids.length && ids.length !== 2)) throw error;
  for (const opt of value.options) {
    if (!isRecord(opt) || !Array.isArray(opt.heroIds) || !Array.isArray(opt.lanes) ||
        opt.heroIds.length !== (pair ? 2 : 1) || new Set(opt.heroIds).size !== opt.heroIds.length ||
        opt.lanes.length !== opt.heroIds.length || new Set(opt.lanes).size !== opt.lanes.length ||
        (opt.evidence !== undefined && typeof opt.evidence !== "string") ||
        ![opt.title, opt.reason, opt.risk, opt.response].every(v => typeof v === "string" && v.trim())) throw error;
    const heroes = opt.heroIds.map(id => context.legalHeroes.find(h => h.id === id));
    const lanes = opt.lanes;
    if (heroes.some((h, i) => !h?.lanes?.includes(lanes[i])) || (pair && heroes[0] && heroes[1] &&
        actionUsesHero({ ...turns[context.turn - 1], heroId: heroes[0].id, hero: heroes[0].name }, heroes[1]))) throw error;
  }
  if (pair && ids.length && JSON.stringify(value.options[0].heroIds) !== JSON.stringify(ids)) throw error;
  // 追问复用英雄池的原始说明。双选按整组展示，不把某个位置的理由套到另一组。
  const decision = value as Decision;
  const options = decision.options.map(opt => {
    const pin = !pair && recommendations.find(item => item.heroId === opt.heroIds[0]);
    const reason = pin ? pin.reason : opt.evidence ? opt.reason + "\n事实依据 · " + opt.evidence : opt.reason;
    return { ...opt, reason };
  });
  return { ...decision, options };
}

export function remainingPartner(previous: BPAnalysis | undefined, context: AnalysisContext): BPAnalysis | undefined {
  const first = previous?.decision?.options[0];
  const locked = context.history.at(-1);
  if (!first || first.heroIds.length !== 2 || !locked || !("side" in context) || locked.side !== context.side ||
      locked.kind !== "pick" || context.kind !== "pick" || !first.heroIds.includes(locked.heroId)) return;
  const partner = previous?.recommendations.find(r => r.heroId !== locked.heroId);
  if (!partner || !context.legalHeroes.some(h => h.id === partner.heroId)) return;
  const option = { ...first, title: "补齐组合 · " + first.title };
  return { recommendations: [partner], winEstimate: null,
    decision: { shortlist: [partner.heroId], options: [option], source: previous?.decision?.source ?? "" } };
}

export function readBPAnalysis(body: unknown, context: AnalysisContext, requested: AnalysisFeatures): BPAnalysis {
  if (!isRecord(body) || !Array.isArray(body.recommendations)) throw new Error("模型未返回有效的 BP 分析。");
  const enabled = eligibleFeatures(context, requested);
  if (enabled.recommendations && "side" in context && canPair(context) && !body.decision) {
    throw new Error("连选需要完整的双选方案。");
  }
  const legal = new Set(context.legalHeroes.map(hero => hero.id));
  const count = body.recommendations.length;
  const min = enabled.recommendations && !body.decision ? Math.min(3, legal.size) : 0;
  const max = enabled.recommendations ? Math.min(5, legal.size) : 0;
  if (count < min || count > max) throw new Error("推荐数量与本手合法候选不符。");
  const recommendations = body.recommendations.map((item: unknown) => {
    if (!isRecord(item) || typeof item.heroId !== "string" || !legal.delete(item.heroId) ||
        typeof item.reason !== "string" || !item.reason.trim()) throw new Error("英雄推荐与本手合法候选不符。");
    return { heroId: item.heroId, reason: item.reason.trim() };
  });
  const result = body.decision == null ? { recommendations } :
    { recommendations, decision: readDecision(body.decision, context, recommendations) };
  const estimate = body.winEstimate;
  if (!enabled.winEstimate && estimate === null) return { ...result, winEstimate: null };
  if (!enabled.winEstimate || !isRecord(estimate)) throw new Error("胜率估计与当前局面不符。");
  const { blue, red, reason } = estimate;
  if (typeof blue !== "number" || typeof red !== "number" || !Number.isInteger(blue) || !Number.isInteger(red) ||
      blue < 0 || red < 0 || blue + red !== 100 || typeof reason !== "string" || !reason.trim()) {
    throw new Error("胜率估计缺少有效的双方百分比或依据。");
  }
  return { ...result, winEstimate: { blue, red, reason: reason.trim() } };
}

export async function requestBPAnalysis(context: AnalysisContext, requested: AnalysisFeatures,
    connection: ModelConnection | null, signal: AbortSignal, matchup?: Matchup): Promise<BPAnalysis> {
  const features = eligibleFeatures(context, requested);
  if (!features.recommendations && !features.winEstimate) return { recommendations: [], winEstimate: null };
  const response = await fetch("/api/ai/analysis", {
    method: "POST", cache: "no-store", redirect: "error", signal,
    headers: { "Content-Type": "application/json", ...connectionHeaders(features.recommendations ? connection : null) },
    body: JSON.stringify({ context: features.recommendations ? context : { ...context, legalHeroes: [], sharedPickIds: undefined }, ...features,
      matchup: features.winEstimate ? matchup : undefined }),
  });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(isRecord(body) && typeof body.detail === "string" ? body.detail : "本手分析暂时不可用，请稍后重试。");
  }
  return readBPAnalysis(body, context, features);
}
