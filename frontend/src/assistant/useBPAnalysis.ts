import { useEffect, useMemo, useRef, useState } from "react";
import type { Catalog } from "../heroes/catalog.ts";
import { analysisContext, eligibleFeatures, requestBPAnalysis, type AnalysisFeatures, type BPAnalysis } from "./bpAnalysis.ts";
import type { ModelConnection } from "./modelConnection.ts";
import type { Series } from "../draft/series.ts";

type Options = AnalysisFeatures & {
  series: Series | null; catalog: Catalog | null; connection: ModelConnection | null; active: boolean; session: number;
};
type BPAnalysisView = BPAnalysis & {
  recommendationsPending: boolean; estimatePending: boolean; error: string; retry: () => void;
};

export function useBPAnalysis({ series, catalog, connection, active, session, recommendations, winEstimate }: Options): BPAnalysisView {
  const enabled = recommendations || winEstimate;
  const context = useMemo(() => enabled && series ? analysisContext(series, catalog) : null, [enabled, series, catalog]);
  const eligible = eligibleFeatures(context, { recommendations, winEstimate });
  const hasWork = eligible.recommendations || eligible.winEstimate;
  const position = useMemo(() => context && connection && hasWork
    ? JSON.stringify([connection.id, session, series?.blueTeam, context]) : "", [context, connection, hasWork, session, series?.blueTeam]);

  const [cache, setCache] = useState(() => new Map<string, Partial<BPAnalysis>>());
  const [failure, setFailure] = useState<{ request: string; message: string } | null>(null);
  const pending = useRef<AbortController | null>(null);
  const entry = cache.get(position);
  const needRecommendations = eligible.recommendations && entry?.recommendations === undefined;
  const needEstimate = eligible.winEstimate && entry?.winEstimate === undefined;
  const missing = needRecommendations || needEstimate;
  const request = position + ":" + Number(needRecommendations) + Number(needEstimate);
  const error = failure?.request === request ? failure.message : "";

  useEffect(() => () => {
    pending.current?.abort();
    pending.current = null;
  }, [active, position]);

  useEffect(() => {
    if (!active || !position || !context || !connection || !missing || error || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    const { signal } = controller;

    // Let an immediately superseded render (including StrictMode's first mount) cancel before submission.
    queueMicrotask(async () => {
      if (signal.aborted) return;
      try {
        const result = await requestBPAnalysis(context, { recommendations: needRecommendations, winEstimate: needEstimate }, connection, signal);
        if (signal.aborted) return;
        setCache(previous => {
          const next = new Map(previous);
          const merged = { ...next.get(position) };
          if (needRecommendations) merged.recommendations = result.recommendations;
          if (needEstimate) merged.winEstimate = result.winEstimate;
          next.delete(position);
          next.set(position, merged);
          if (next.size > 64) next.delete(next.keys().next().value!);
          return next;
        });
      } catch (cause) {
        if (!signal.aborted) setFailure({ request, message: cause instanceof TypeError ? "无法访问本地 AI 服务，请确认服务已启动。"
          : cause instanceof Error ? cause.message : "本手分析失败，请重试。" });
      } finally {
        if (pending.current === controller) pending.current = null;
      }
    });
  }, [active, position, context, connection, missing, needRecommendations, needEstimate, request, error]);

  const awaitingAnalysis = active && !!position && !error;
  return {
    recommendations: eligible.recommendations ? entry?.recommendations ?? [] : [],
    recommendationsPending: awaitingAnalysis && needRecommendations,
    estimatePending: awaitingAnalysis && needEstimate,
    winEstimate: eligible.winEstimate ? entry?.winEstimate ?? null : null,
    error, retry: () => setFailure(null),
  };
}
