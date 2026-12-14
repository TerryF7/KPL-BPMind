import { useEffect, useState } from "react";

export function useStaticData<T>(path: string, active = true) {
  const [result, setResult] = useState<{ path: string; data?: T }>();
  const [attempt, setAttempt] = useState(0);
  // Keep the last response while its tab is hidden. Never show data for another path.
  const current = result?.path === path ? result : undefined;
  const loaded = current?.data !== undefined;
  useEffect(() => {
    if (!active || loaded) return;
    const controller = new AbortController();
    fetch(`${import.meta.env.BASE_URL}${path}.json`, { signal: controller.signal, cache: "no-cache" })
      .then(async response => {
        if (!response.ok) throw new Error("静态数据不可用");
        const data: T = await response.json();
        if (!controller.signal.aborted) setResult({ path, data });
      }).catch(() => {
        if (!controller.signal.aborted) setResult({ path });
      });
    return () => controller.abort();
  }, [path, active, loaded, attempt]);
  return { data: current?.data, failed: !!current && !loaded,
    retry: () => { setResult(undefined); setAttempt(n => n + 1); } };
}
