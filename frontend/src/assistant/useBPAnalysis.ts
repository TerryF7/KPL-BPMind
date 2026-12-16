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

type FeatureRequest = {
  active: boolean; session: number; context: AnalysisContext | null;
  connection?: ModelConnection | null; matchup?: Matchup; pairStart?: AnalysisContext | null;
};

function cacheKey(session: number, context: AnalysisContext, connection: ModelConnection | null, matchup?: Matchup) {
  return JSON.stringify([session, connection?.id, matchup, context]);
}

// Each feature owns its request, cancellation, error and cache. A provider outage cannot block the forecast.
function useFeature({ active, session, context, connection = null, matchup, pairStart }: FeatureRequest) {
  const [cache, setCache] = useState(() => new Map<string, BPAnalysis>());
  const [failure, setFailure] = useState<{ key: string; message: string } | null>(null);
  const key = useMemo(() => context ? cacheKey(session, context, connection, matchup) : "",
    [session, context, connection, matchup]);
  const previous = pairStart && cache.get(cacheKey(session, pairStart, connection));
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
  const { A, B } = teamIds;
  const context = useMemo(() => series ? analysisContext(series, catalog, { A, B }) : null,
    [series, catalog, A, B]);
  const eligible = eligibleFeatures(context, { recommendations, winEstimate });
  const pairStart = useMemo(() => {
    const last = series?.history.at(-1);
    if (!eligible.recommendations || !series || !context || !("side" in context) || context.kind !== "pick" ||
        last?.side !== context.side || last.kind !== "pick") return null;
    return analysisContext({ ...series, history: series.history.slice(0, -1) }, catalog, { A, B });
  }, [eligible.recommendations, series, context, catalog, A, B]);
  const matchup = useMemo(() => series && eligible.winEstimate ? forecastMatchup(series, { A, B }) : undefined,
    [series, A, B, eligible.winEstimate]);
  const advice = useFeature({
    active: active && connectionReady, session, connection, pairStart,
    context: eligible.recommendations && connection ? context : null,
  });
  const forecast = useFeature({ active, session, matchup, context: matchup ? context : null });
  return {
    // The forecast also covers turn 21. Chat and review need a live ban or pick.
    turn: context && "side" in context ? context : null,
    recommendations: advice.result?.recommendations ?? [],
    decision: advice.result?.decision,
    recommendationsPending: advice.pending,
    estimatePending: forecast.pending,
    winEstimate: forecast.result?.winEstimate ?? null,
    estimateError: forecast.error, retryEstimate: forecast.retry,
    error: advice.error, retry: advice.retry,
  };
}
