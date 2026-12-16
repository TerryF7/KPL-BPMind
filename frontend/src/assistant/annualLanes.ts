import { fetchAnnualLanes, snapshotDate } from "../heroes/catalog.ts";

// 本地版优先复用服务端的决策日样本。仅启动 Vite 时仍可使用模拟器的年度数据。
export async function fetchLocalLanes(staticUrl: string, signal: AbortSignal) {
  const today = snapshotDate(new Date().toISOString());
  const season = today.slice(0, 4) + "年全年赛事";
  try {
    const live = await fetchAnnualLanes("/api/ai/lanes", signal);
    if (live.decisionDate === today && live.annual.name === season) return live;
  } catch {
    signal.throwIfAborted();
  }
  const data = await fetchAnnualLanes(staticUrl, signal);
  if (data.annual.name !== season || (data.decisionDate !== undefined && data.decisionDate !== today)) {
    throw new Error("年度分路数据已过期。");
  }
  return data;
}
