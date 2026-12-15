import { useEffect, useMemo, useState } from "react";
import type { Catalog } from "../heroes/catalog.ts";
import { analysisContext, eligibleFeatures, forecastMatchup, requestBPAnalysis,
  type AnalysisContext, type AnalysisFeatures, type BPAnalysis, type Matchup } from "./bpAnalysis.ts";
import type { ModelConnection } from "./modelConnection.ts";
import type { Series, Team } from "../draft/series.ts";

type Options = AnalysisFeatures & {
  series: Series | null; catalog: Catalog | null; connection: ModelConnection | null; active: boolean; session: number;
  teamIds: Partial<Record<Team, string>>; connectionReady: boolean;
};

// Each feature owns its request, cancellation, error and cache. A provider outage cannot block the forecast.
function useFeature(active: boolean, session: number, context: AnalysisContext | null,
    connection: ModelConnection | null, matchup?: Matchup) {
  const [cache, setCache] = useState(() => new Map<string, BPAnalysis>());
  const [failure, setFailure] = useState<{ key: string; message: string } | null>(null);
  const key = useMemo(() => context ? JSON.stringify([session, connection?.id, matchup, context]) : "",
    [session, context, connection, matchup]);
  const result = cache.get(key);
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
  const context = useMemo(() => enabled && series ? analysisContext(series, catalog) : null, [enabled, series, catalog]);
  const eligible = eligibleFeatures(context, { recommendations, winEstimate });
  const { A, B } = teamIds;
  const matchup = useMemo(() => series && eligible.winEstimate ? forecastMatchup(series, { A, B }) : undefined,
    [series, A, B, eligible.winEstimate]);
  const advice = useFeature(active && connectionReady, session, eligible.recommendations && connection ? context : null, connection);
  const forecast = useFeature(active, session, matchup ? context : null, null, matchup);
  return {
    recommendations: advice.result?.recommendations ?? [],
    recommendationsPending: advice.pending,
    estimatePending: forecast.pending,
    winEstimate: forecast.result?.winEstimate ?? null,
    estimateError: forecast.error, retryEstimate: forecast.retry,
    error: advice.error, retry: advice.retry,
  };
}
