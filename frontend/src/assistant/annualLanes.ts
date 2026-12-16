import { fetchAnnualLanes, snapshotDate } from "../heroes/catalog.ts";

// 本地版优先复用服务端的决策日样本。仅启动 Vite 时仍可使用模拟器的年度数据。
export async function fetchLocalLanes(staticUrl: string, signal: AbortSignal) {
  try {
    return await fetchAnnualLanes("/api/ai/lanes", signal);
  } catch {
    signal.throwIfAborted();
    const data = await fetchAnnualLanes(staticUrl, signal);
    const year = snapshotDate(new Date().toISOString()).slice(0, 4);
    if (data.annual.name !== year + "年全年赛事") throw new Error("年度分路数据已过期。");
    return data;
  }
}
