import { fetchJson } from "../data/useStaticData.ts";

export type Hero = {
  id: string;
  name: string;
  roles: string[];
  avatar: string;
  title?: string;
  pinyin?: string;
  lanes?: string[]; // 载入后仅包含比赛分路，按出场次数降序。
  catalogLanes?: string[];
  laneSource?: "manual";
  match?: { name: string; games: number; counts: Record<string, number> };
  releasedOn?: string;
  detailUrl?: string;
  scopeNote?: string;
  note?: string;
};

export type Catalog = {
  fetchedAt: string;
  sourceUrl: string;
  sourceUpdatedAt?: string;
  season?: string;
  gameVersion?: string;
  heroes: Hero[];
  laneEvent?: string;
  laneDate?: string;
};

const localPortraits = "/hero-data/avatars/";
const officialPortraits = "https://game-1255653016.file.myqcloud.com/";

function isHero(value: unknown): value is Hero {
  if (!value || typeof value !== "object") return false;
  const h = value as Partial<Hero>;
  return typeof h.id === "string" && /^\d+$/.test(h.id)
    && typeof h.name === "string" && h.name.trim().length > 0
    && typeof h.avatar === "string" && (h.avatar.startsWith(localPortraits) || h.avatar.startsWith(officialPortraits))
    && Array.isArray(h.roles) && h.roles.every(r => typeof r === "string")
    && (h.laneSource === undefined || h.laneSource === "manual")
    && (h.lanes === undefined || (Array.isArray(h.lanes) && h.lanes.every(l => typeof l === "string")))
    && [h.title, h.pinyin, h.scopeNote, h.note, h.releasedOn, h.detailUrl].every(v => v === undefined || typeof v === "string");
}

export const matchPositions = ["对抗路", "打野", "中路", "发育路", "游走"];
type MatchLanes = { name: string; games: number; counts: Record<string, Record<string, number>> };
export type AnnualLanes = { annual: MatchLanes; decisionDate?: string };

// 原始 catalog.json 的 lanes 仅用于图鉴展示，不能直接给筛选器或助手使用。
export function withMatchLanes(catalog: Catalog, sample?: MatchLanes): Catalog {
  return {
    ...catalog, laneEvent: sample?.name,
    heroes: catalog.heroes.map(hero => {
      const counts = sample?.counts[hero.id] ?? {};
      const lanes = matchPositions.filter(l => counts[l]).sort((a, b) => counts[b] - counts[a]);
      return { ...hero, catalogLanes: hero.lanes ?? [], lanes,
        match: sample && { name: sample.name, games: sample.games, counts } };
    }),
  };
}

function validSample(data?: MatchLanes): data is MatchLanes {
  if (!data || typeof data.name !== "string" || !data.name.trim() || !Number.isSafeInteger(data.games)
      || data.games < 0 || !data.counts || typeof data.counts !== "object" || Array.isArray(data.counts)) return false;
  const rows = Object.entries(data.counts);
  if (data.games === 0) return rows.length === 0;
  return rows.length > 0 && rows.every(([id, row]) =>
    /^\d+$/.test(id) && row && typeof row === "object" && Object.keys(row).length > 0 &&
    Object.entries(row).every(([lane, n]) =>
      matchPositions.includes(lane) && Number.isSafeInteger(n) && n > 0 && n <= data.games));
}

export function annualCatalog(raw: Catalog, data?: AnnualLanes | MatchLanes) {
  if (!data || !("annual" in data) || !validSample(data.annual) || !data.annual.games) return withMatchLanes(raw);
  return { ...withMatchLanes(raw, data.annual), laneDate: data.decisionDate };
}

export async function fetchAnnualLanes(url: string, signal: AbortSignal): Promise<AnnualLanes> {
  const data = await fetchJson<AnnualLanes>(url, signal);
  if (!validSample(data?.annual)) throw new Error("年度分路数据格式有误。");
  if (data.decisionDate !== undefined && data.decisionDate !== snapshotDate(new Date().toISOString())) {
    throw new Error("年度分路数据与当前决策日不符。");
  }
  return data;
}

export async function fetchCatalog(url: string, signal: AbortSignal) {
  const base = import.meta.env.BASE_URL;
  const catalog = await fetchJson<Catalog>(url, signal);
  if (!catalog || !Array.isArray(catalog.heroes) || !catalog.heroes.length
    || !catalog.heroes.every(isHero) || new Set(catalog.heroes.map(h => h.id)).size !== catalog.heroes.length
    || typeof catalog.sourceUrl !== "string" || !catalog.sourceUrl.startsWith("https://")
    || !Number.isFinite(Date.parse(catalog.fetchedAt))
    || (catalog.sourceUpdatedAt && !Number.isFinite(Date.parse(catalog.sourceUpdatedAt)))
    || [catalog.season, catalog.gameVersion].some(v => v !== undefined && typeof v !== "string")) throw new Error("英雄资料格式有误。");
  return {
    ...catalog,
    heroes: catalog.heroes.map(hero => hero.avatar.startsWith(localPortraits)
      ? { ...hero, avatar: `${base}${hero.avatar.slice(1)}` }
      : hero),
  };
}

export function officialHeroSource(hero: Hero): string | undefined {
  const url = hero.detailUrl;
  return url && /^https:\/\/pvp\.qq\.com\/web201605\/herodetail\/[a-z0-9_-]+\.shtml$/.test(url) ? url : undefined;
}

const snapshotFormatter = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
});

export function snapshotDate(timestamp: string): string {
  return snapshotFormatter.format(new Date(timestamp));
}
