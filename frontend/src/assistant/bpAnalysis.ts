import { isDraftOption, type DraftOption } from "./draftOption.ts";
import { isRecord, isText, sameIds } from "./responseChecks.ts";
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
type Option = DraftOption & { reason: string; evidence?: string; risk: string; response: string };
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

function readDecision(value: unknown, context: AnalysisContext, recommendations: Recommendation[]): Decision {
  const error = new Error("推荐组合与本轮分路不符。");
  const shortlist = recommendations.map(item => item.heroId);
  if (!("side" in context) || !isRecord(value) || !isText(value.source) ||
      !sameIds(value.shortlist, shortlist) || !Array.isArray(value.options)) throw error;

  const pair = canPair(context);
  const count = value.options.length;
  if (!shortlist.length && count === 0) return { shortlist, options: [], source: value.source };
  if (pair ? shortlist.length !== 2 || count < 1 || count > 3 : count !== shortlist.length) throw error;

  const seen = new Set<string>();
  const options = value.options.map((option: unknown, index): Option => {
    if (!isRecord(option) || !isDraftOption(option, context) ||
        !isText(option.reason) || !isText(option.risk) || !isText(option.response) ||
        (option.evidence !== undefined && typeof option.evidence !== "string")) throw error;

    // 单选与禁用逐项对应置顶顺序。双选只置顶首组，备选可以与首组共享一名英雄。
    const { heroIds, lanes, title, risk, response, evidence } = option;
    if (pair) {
      if (index === 0 && !sameIds(heroIds, shortlist)) throw error;
      const key = [...heroIds].sort().join("/");
      if (seen.has(key)) throw error;
      seen.add(key);
    } else if (heroIds[0] !== shortlist[index]) throw error;

    const reason = pair
      ? option.reason + (evidence ? "\n事实依据 · " + evidence : "")
      : recommendations[index].reason;
    return { heroIds, lanes, title, reason, risk, response, ...(evidence !== undefined && { evidence }) };
  });
  return { shortlist, options, source: value.source };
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
