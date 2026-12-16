import { useEffect, useState } from "react";
import { fetchJson } from "./fetchJson";

export function useStaticData<T>(path: string, active = true, load = fetchJson<T>) {
  const [result, setResult] = useState<{ path: string; data?: T }>();
  const [attempt, setAttempt] = useState(0);
  // Keep the last response while its tab is hidden. Never show data for another path.
  const current = result?.path === path ? result : undefined;
  const loaded = current?.data !== undefined;
  useEffect(() => {
    if (!active || loaded) return;
    const controller = new AbortController();
    load(`${import.meta.env.BASE_URL}${path}.json`, controller.signal)
      .then(data => {
        if (!controller.signal.aborted) setResult({ path, data });
      }).catch(() => {
        if (!controller.signal.aborted) setResult({ path });
      });
    return () => controller.abort();
  }, [path, active, loaded, attempt, load]);
  return { data: current?.data, failed: !!current && !loaded,
    retry: () => { setResult(undefined); setAttempt(n => n + 1); } };
}
