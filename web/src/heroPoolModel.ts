import type { Recommendation } from "./bpAnalysis.ts";
import { consecutiveTurnsAt } from "./bpRules.ts";
import type { Catalog, Hero } from "./catalog.ts";
import {
  currentTurns, isPeak, peakLineupConflict, peakLineupSize,
  teamOnSide, unavailableReason, type Series,
} from "./series.ts";

const sideNames = { blue: "蓝方", red: "红方" };

export function draftTurn(series: Series) {
  const index = series.history.length;
  const schedule = currentTurns(series);
  const current = schedule[index];
  if (!current) return null;

  const { side, kind } = current;
  const team = `${sideNames[side]} · ${teamOnSide(series.blueTeam, side)} 队`;
  const peak = isPeak(series);
  const max = peak ? peakLineupSize : consecutiveTurnsAt(schedule, index);
  const min = peak ? max : 1;
  const hand = max > 1 ? `第 ${index + 1}–${index + max} 手 · 连选`
    : `第 ${index + 1} 手 · ${kind === "ban" ? "禁用" : "选人"}`;
  const label = peak ? `${team} · 盲选 ${max} 人` : `${team} · ${hand}`;
  const count = min === max ? String(max) : `${min}–${max}`;
  const groupLabel = max > 1 ? `为${team}选择 ${count} 名英雄` : "选择本手英雄";
  return { side, kind, sideLabel: sideNames[side], teamLabel: team, label, groupLabel, peak, min, max };
}

export type DraftTurn = NonNullable<ReturnType<typeof draftTurn>>;

// A saved practice session may refer to heroes outside the current catalog or turn.
export function resolveSelection(ids: readonly string[], heroes: ReadonlyMap<string, Hero>, series: Series, max: number) {
  const picked: Hero[] = [];
  const peak = isPeak(series);
  for (const id of ids) {
    if (picked.length >= max) break;
    const hero = heroes.get(id);
    if (!hero || hero.scopeNote || picked.some(item => item.id === id)) continue;
    if ((!peak && unavailableReason(series, hero)) || peakLineupConflict(picked, hero)) continue;
    picked.push(hero);
  }
  return picked;
}

function normalize(value?: string) {
  return value ? value.normalize("NFKC").toLowerCase() : "";
}

export function indexCatalog(catalog: Catalog) {
  const byId = new Map(catalog.heroes.map(hero => [hero.id, hero]));
  const entries = catalog.heroes.map(hero => ({
    hero,
    fields: [normalize(hero.name), normalize(hero.pinyin), normalize(hero.title), hero.id],
    reason: null,
  }));
  return { ...catalog, byId, entries };
}

export type IndexedCatalog = ReturnType<typeof indexCatalog>;
type Entry = { hero: Hero; fields: string[]; reason: string | null };
export type Suggestion = { rank: number; reason: string };

export function poolEntries(catalog: IndexedCatalog, series: Series): Entry[] {
  const pool = catalog.entries.filter(({ hero }) => !hero.scopeNote);
  if (isPeak(series)) return pool;
  return pool.map(item => ({ ...item, reason: unavailableReason(series, item.hero) }));
}

// Apply temporary lineup conflicts after the confirmed position, before ranking or filtering.
export function orderPool(entries: readonly Entry[], pending?: readonly Hero[], recommendations?: readonly Recommendation[]) {
  const available = new Map<string, Entry>();
  const blocked: Entry[] = [];
  for (const entry of entries) {
    const reason = entry.reason ?? (pending && peakLineupConflict(pending, entry.hero));
    if (reason) blocked.push({ ...entry, reason });
    else available.set(entry.hero.id, entry);
  }

  const suggestions = new Map<string, Suggestion>();
  const featured: Entry[] = [];
  for (const { heroId, reason } of recommendations ?? []) {
    const entry = available.get(heroId);
    if (!entry) continue;
    available.delete(heroId);
    featured.push(entry);
    suggestions.set(heroId, { rank: featured.length, reason });
  }
  return { ordered: [...featured, ...available.values(), ...blocked], suggestions };
}

export function filterPool(entries: readonly Entry[], query: string, lane: string, role: string) {
  const term = normalize(query).trim();
  if (!term && !lane && role === "全部") return entries;
  return entries.filter(({ hero, fields }) =>
    (role === "全部" || hero.roles.includes(role)) &&
    (!lane || hero.lanes?.includes(lane)) &&
    (!term || fields.some(field => field.includes(term))));
}
