import { adviceContext, confirmedHistory, type AdviceContext } from "./advice.ts";
import type { Catalog } from "../heroes/catalog.ts";
import { connectionHeaders, type ModelConnection } from "./modelConnection.ts";
import { currentTurns, isPeak, otherTeam, seriesWinner, teamOnSide, type Series, type Team } from "../draft/series.ts";

type CompletedContext = Pick<AdviceContext, "game" | "bestOf" | "globalBP" | "gameVersion" | "history" | "legalHeroes"> & { turn: 21 };
export type AnalysisContext = AdviceContext | CompletedContext;
export type AnalysisFeatures = { recommendations: boolean; winEstimate: boolean };
export type Recommendation = { heroId: string; reason: string };
export type WinEstimate = { blue: number; red: number; reason: string };
export type BPAnalysis = { recommendations: Recommendation[]; winEstimate: WinEstimate | null };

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

export function analysisContext(series: Series, catalog: Catalog | null): AnalysisContext | null {
  if (!catalog || isPeak(series) || seriesWinner(series)) return null;
  const turn = adviceContext(series, catalog);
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

export function readBPAnalysis(body: unknown, context: AnalysisContext, requested: AnalysisFeatures): BPAnalysis {
  if (!isRecord(body) || !Array.isArray(body.recommendations)) throw new Error("模型未返回有效的 BP 分析。");
  const enabled = eligibleFeatures(context, requested);
  const legal = new Set(context.legalHeroes.map(hero => hero.id));
  const count = body.recommendations.length;
  const min = enabled.recommendations ? Math.min(3, legal.size) : 0;
  const max = enabled.recommendations ? Math.min(5, legal.size) : 0;
  if (count < min || count > max) throw new Error("推荐数量与本手合法候选不符。");
  const recommendations = body.recommendations.map((item: unknown) => {
    if (!isRecord(item) || typeof item.heroId !== "string" || !legal.delete(item.heroId) ||
        typeof item.reason !== "string" || !item.reason.trim()) throw new Error("英雄推荐与本手合法候选不符。");
    return { heroId: item.heroId, reason: item.reason.trim() };
  });
  const estimate = body.winEstimate;
  if (!enabled.winEstimate && estimate === null) return { recommendations, winEstimate: null };
  if (!enabled.winEstimate || !isRecord(estimate)) throw new Error("胜率估计与当前局面不符。");
  const { blue, red, reason } = estimate;
  if (typeof blue !== "number" || typeof red !== "number" || !Number.isInteger(blue) || !Number.isInteger(red) ||
      blue < 0 || red < 0 || blue + red !== 100 || typeof reason !== "string" || !reason.trim()) {
    throw new Error("胜率估计缺少有效的双方百分比或依据。");
  }
  return { recommendations, winEstimate: { blue, red, reason: reason.trim() } };
}

export async function requestBPAnalysis(context: AnalysisContext, requested: AnalysisFeatures,
    connection: ModelConnection | null, signal: AbortSignal, matchup?: Matchup): Promise<BPAnalysis> {
  const features = eligibleFeatures(context, requested);
  if (!features.recommendations && !features.winEstimate) return { recommendations: [], winEstimate: null };
  const response = await fetch("/api/ai/analysis", {
    method: "POST", cache: "no-store", redirect: "error", signal,
    headers: { "Content-Type": "application/json", ...connectionHeaders(features.recommendations ? connection : null) },
    body: JSON.stringify({ context: features.recommendations ? context : { ...context, legalHeroes: [] }, ...features,
      matchup: features.winEstimate ? matchup : undefined }),
  });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(isRecord(body) && typeof body.detail === "string" ? body.detail : "本手分析暂时不可用，请稍后重试。");
  }
  return readBPAnalysis(body, context, features);
}
