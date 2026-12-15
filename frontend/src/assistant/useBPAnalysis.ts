import { useEffect, useMemo, useState } from "react";
import type { Catalog } from "../heroes/catalog.ts";
import { analysisContext, eligibleFeatures, forecastMatchup, remainingPartner, requestBPAnalysis,
  type AnalysisContext, type AnalysisFeatures, type BPAnalysis, type Matchup } from "./bpAnalysis.ts";
import type { ModelConnection } from "./modelConnection.ts";
import type { Series, Team } from "../draft/series.ts";

type Options = AnalysisFeatures & {
  series: Series | null; catalog: Catalog | null; connection: ModelConnection | null; active: boolean; session: number;
  teamIds: Partial<Record<Team, string>>; connectionReady: boolean;
};

// Each feature owns its request, cancellation, error and cache. A provider outage cannot block the forecast.
function useFeature(active: boolean, session: number, context: AnalysisContext | null,
    connection: ModelConnection | null, matchup?: Matchup, pairStart?: AnalysisContext | null) {
  const [cache, setCache] = useState(() => new Map<string, BPAnalysis>());
  const [failure, setFailure] = useState<{ key: string; message: string } | null>(null);
  const key = useMemo(() => context ? JSON.stringify([session, connection?.id, matchup, context]) : "",
    [session, context, connection, matchup]);
  const previous = pairStart && cache.get(JSON.stringify([session, connection?.id, undefined, pairStart]));
  const result = useMemo(() => cache.get(key) ?? (previous && context ? remainingPartner(previous, context) : undefined),
    [cache, key, previous, context]);
  const error = failure?.key === key ? failure.message : "";

  useEffect(() => {
    if (!active || !context || result || error) return;
    const controller = new AbortController();
    const { signal } = controller;
    queueMicrotask(async () => {
      if (signal.aborted) return;
      try {
        const features = { recommendations: !matchup, winEstimate: !!matchup };
        const data = await requestBPAnalysis(context, features, connection, signal, matchup);
        if (signal.aborted) return;
        setCache(previous => {
          const next = new Map(previous);
          next.set(key, data);
          if (next.size > 64) next.delete(next.keys().next().value!);
          return next;
        });
      } catch (cause) {
        if (!signal.aborted) setFailure({ key, message: cause instanceof TypeError ? "无法访问本地服务，请确认服务已启动。"
          : cause instanceof Error ? cause.message : "本手分析失败，请重试。" });
      }
    });
    return () => controller.abort();
  }, [active, context, connection, matchup, key, result, error]);
  return { result, pending: active && !!context && !result && !error, error, retry: () => setFailure(null) };
}

export function useBPAnalysis({ series, catalog, connection, active, session, recommendations, winEstimate, teamIds, connectionReady }: Options) {
  const enabled = recommendations || winEstimate;
  const { A, B } = teamIds;
  const context = useMemo(() => enabled && series ? analysisContext(series, catalog, { A, B }) : null,
    [enabled, series, catalog, A, B]);
  const eligible = eligibleFeatures(context, { recommendations, winEstimate });
  const pairStart = useMemo(() => {
    const last = series?.history.at(-1);
    if (!series || !context || !("side" in context) || context.kind !== "pick" ||
        last?.side !== context.side || last.kind !== "pick") return null;
    return analysisContext({ ...series, history: series.history.slice(0, -1) }, catalog, { A, B });
  }, [series, context, catalog, A, B]);
  const matchup = useMemo(() => series && eligible.winEstimate ? forecastMatchup(series, { A, B }) : undefined,
    [series, A, B, eligible.winEstimate]);
  const advice = useFeature(active && connectionReady, session, eligible.recommendations && connection ? context : null, connection, undefined, pairStart);
  const forecast = useFeature(active, session, matchup ? context : null, null, matchup);
  return {
    recommendations: advice.result?.recommendations ?? [],
    decision: advice.result?.decision,
    recommendationsPending: advice.pending,
    estimatePending: forecast.pending,
    winEstimate: forecast.result?.winEstimate ?? null,
    estimateError: forecast.error, retryEstimate: forecast.retry,
    error: advice.error, retry: advice.retry,
  };
}
