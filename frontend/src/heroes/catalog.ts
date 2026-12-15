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

function validSample(data?: MatchLanes): MatchLanes | undefined {
  if (!data || typeof data.name !== "string" || !data.name.trim() || !Number.isSafeInteger(data.games)
      || data.games <= 0 || !data.counts || !Object.entries(data.counts).every(([id, row]) =>
        /^\d+$/.test(id) && row && Object.entries(row).every(([lane, n]) =>
          matchPositions.includes(lane) && Number.isSafeInteger(n) && n > 0 && n <= data.games))) return;
  return data;
}

export function catalogViews(raw: Catalog, data?: MatchLanes & { annual?: MatchLanes }) {
  const annual = withMatchLanes(raw, validSample(data?.annual));
  return { draft: annual, guide: annual };
}

export async function fetchCatalog(signal: AbortSignal) {
  const base = import.meta.env.BASE_URL;
  const [response, sample] = await Promise.all([
    fetch(`${base}hero-data/catalog.json`, { signal, cache: "no-cache" }),
    fetch(`${base}analytics-data/lanes.json`, { signal, cache: "no-cache" })
      .then(res => res.ok ? res.json() : undefined).catch(() => undefined),
  ]);
  if (!response.ok) throw new Error("英雄资料暂不可用。");
  const catalog: Catalog = await response.json();
  if (!catalog || !Array.isArray(catalog.heroes) || !catalog.heroes.length
    || !catalog.heroes.every(isHero) || new Set(catalog.heroes.map(h => h.id)).size !== catalog.heroes.length
    || typeof catalog.sourceUrl !== "string" || !catalog.sourceUrl.startsWith("https://")
    || !Number.isFinite(Date.parse(catalog.fetchedAt))
    || (catalog.sourceUpdatedAt && !Number.isFinite(Date.parse(catalog.sourceUpdatedAt)))
    || [catalog.season, catalog.gameVersion].some(v => v !== undefined && typeof v !== "string")) throw new Error("英雄资料格式有误。");
  return catalogViews({
    ...catalog,
    heroes: catalog.heroes.map(hero => hero.avatar.startsWith(localPortraits)
      ? { ...hero, avatar: `${base}${hero.avatar.slice(1)}` }
      : hero),
  }, sample);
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
