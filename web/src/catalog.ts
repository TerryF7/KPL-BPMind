export type Hero = {
  id: string;
  name: string;
  roles: string[];
  avatar: string;
  title?: string;
  pinyin?: string;
  lanes?: string[];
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
    && (h.lanes === undefined || (Array.isArray(h.lanes) && h.lanes.every(l => typeof l === "string")))
    && [h.title, h.pinyin, h.scopeNote, h.note, h.releasedOn, h.detailUrl].every(v => v === undefined || typeof v === "string");
}

export async function fetchCatalog(signal: AbortSignal): Promise<Catalog> {
  const base = import.meta.env.BASE_URL;
  const response = await fetch(`${base}hero-data/catalog.json`, { signal, cache: "no-cache" });
  if (!response.ok) throw new Error("英雄资料暂不可用。");
  const catalog: Catalog = await response.json();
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
