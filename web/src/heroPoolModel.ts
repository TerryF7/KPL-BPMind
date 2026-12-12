import type { Recommendation } from "./bpAnalysis.ts";
import { consecutiveTurnsAt, type Turn } from "./bpRules.ts";
import type { Catalog, Hero } from "./catalog.ts";
import {
  currentTurns, heroRestriction, isPeak, peakLineupConflict, peakLineupSize,
  teamOnSide, unavailableReason, type Series,
} from "./series.ts";

const sideNames = { blue: "蓝方", red: "红方" };
export const defaultTeamNames = { A: "A 队", B: "B 队" };

function actionName(turn: Turn, count: number) {
  if (turn.kind === "ban") return "禁用";
  return count > 1 ? "连选" : "选人";
}

export function draftTurn(series: Series, names = defaultTeamNames) {
  const index = series.history.length;
  const schedule = currentTurns(series);
  const current = schedule[index];
  if (!current) return null;

  const { side, kind } = current;
  const key = teamOnSide(series.blueTeam, side);
  const team = `${sideNames[side]} · ${names[key]}`;
  const hasClub = names[key] !== defaultTeamNames[key];
  const peak = isPeak(series);
  const max = peak ? peakLineupSize : consecutiveTurnsAt(schedule, index);
  const min = peak ? max : 1;
  const range = max > 1 ? `${index + 1}–${index + max}` : String(index + 1);
  const progress = peak ? "" : `第 ${range} / ${schedule.length} 手`;
  const actionLabel = peak ? `盲选 ${max} 人` : actionName(current, max);
  const action = peak ? actionLabel : `第 ${range} 手 · ${actionLabel}`;
  const label = `${team} · ${action}`;
  const compactLabel = `${sideNames[side]} · ${action}`;
  const next = schedule[index + max];
  let nextLabel = peak ? "揭晓阵容" : "登记胜方";
  if (next) {
    const nextSide = sideNames[next.side];
    const nextAction = actionName(next, consecutiveTurnsAt(schedule, index + max));
    nextLabel = peak ? `${nextSide}盲选` : `${max > 1 ? "连选后" : "下一手"} ${nextSide}${nextAction}`;
  }
  const count = min === max ? String(max) : `${min}–${max}`;
  const groupLabel = max > 1 ? `为${team}选择 ${count} 名英雄` : "选择本手英雄";
  return { side, kind, sideLabel: sideNames[side], teamLabel: team, hasClub, label, compactLabel, progress,
    actionLabel, nextLabel, groupLabel, peak, min, max };
}

export type DraftTurn = NonNullable<ReturnType<typeof draftTurn>>;

// Keep the two views independent. Neither may reveal the previous blind picker's searches.
export function heroViewKeys(series: Series, session: number) {
  const game = `${session}-${series.games.length}`;
  if (!isPeak(series)) return { pool: `pool-${game}`, catalog: "catalog" };
  const side = currentTurns(series)[series.history.length]?.side ?? "done";
  const blind = `blind-${game}-${series.blueTeam}-${side}`;
  return { pool: `pool-${blind}`, catalog: `catalog-${blind}` };
}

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

// The catalog concatenates syllables, including vowel boundaries such as chang'e.
const initialOverrides = new Map([
  ["莉莉安", "lla"], ["洛里昂", "lla"], ["心魔六耳", "xmle"], ["莱西奥", "lxa"],
  ["空空儿", "kke"], ["嫦娥", "ce"], ["上官婉儿", "sgwe"],
]);

function foldPinyin(value: string) {
  return value.normalize("NFD").replace(/\p{M}/gu, "").replaceAll("v", "u").replace(/[\s'’-]/g, "");
}

function searchFields(hero: Hero) {
  const pinyin = normalize(hero.pinyin);
  const romanized = foldPinyin(pinyin.split("_")[0]);
  // Collapse zh/ch/sh first. Final n/ng cannot start a syllable unless followed by a vowel.
  const initials = initialOverrides.get(hero.name) ?? romanized.replace(/([zcs])h/g, "$1")
    .match(/^[aeo]|[bpmfdtnlgkhjqxzcsryw](?=[aeiou])/g)?.join("");
  return { text: [normalize(hero.name), pinyin, normalize(hero.title), hero.id], romanized, initials };
}

export function indexCatalog(catalog: Catalog) {
  const byId = new Map(catalog.heroes.map(hero => [hero.id, hero]));
  const entries = catalog.heroes.map(hero => ({
    hero,
    fields: searchFields(hero),
    reason: null,
    usage: null,
  }));
  return { ...catalog, byId, entries };
}

export type IndexedCatalog = ReturnType<typeof indexCatalog>;
export type Usage = { label: string; when: string; detail: string };
type Entry = { hero: Hero; fields: ReturnType<typeof searchFields>; reason: string | null; usage: Usage | null };
export type Suggestion = { rank: number; reason: string };

export function poolEntries(catalog: IndexedCatalog, series: Series, names = defaultTeamNames): Entry[] {
  const pool = catalog.entries.filter(({ hero }) => !hero.scopeNote);
  if (isPeak(series)) return pool;
  const current = currentTurns(series)[series.history.length];
  const activeTeam = current && teamOnSide(series.blueTeam, current.side);
  return pool.map(item => {
    const restriction = heroRestriction(series, item.hero);
    if (!restriction) return item;
    const { action, hand, team, game, reason } = restriction;
    const side = sideNames[action.side];
    const verb = action.kind === "ban" ? "禁用" : "选用";
    const otherForm = action.heroId !== item.hero.id;
    const previous = names[team] === defaultTeamNames[team] ? names[team] : team === activeTeam ? "己方" : "对手";
    const usage = {
      label: otherForm ? "形态冲突" : game ? `${previous}已选` : side + verb,
      when: game ? `第 ${game} 局` : `第 ${hand} 手`,
      detail: `${game ? `第 ${game} 局` : "本局"}第 ${hand} 手，${side} ${names[team]}${verb}${action.hero}`,
    };
    return { ...item, reason: otherForm ? "形态冲突" : reason, usage };
  });
}

// Promote legal recommendations once, preserving catalog order within the remaining groups.
export function orderPool(entries: readonly Entry[], pending?: readonly Hero[], recommendations?: readonly Recommendation[]) {
  const remaining = new Map<string, Entry>();
  const blocked: Entry[] = [];
  for (const entry of entries) {
    if (entry.reason) {
      blocked.push(entry);
      continue;
    }
    // A tentative form conflict is reversible. Keep its slot until the turn is confirmed.
    const reason = pending && peakLineupConflict(pending, entry.hero);
    remaining.set(entry.hero.id, reason ? { ...entry, reason } : entry);
  }

  const suggestions = new Map<string, Suggestion>();
  const featured: Entry[] = [];
  for (const { heroId, reason } of recommendations ?? []) {
    const entry = remaining.get(heroId);
    if (!entry || entry.reason) continue;
    remaining.delete(heroId);
    featured.push(entry);
    suggestions.set(heroId, { rank: featured.length, reason });
  }
  return { ordered: [...featured, ...remaining.values(), ...blocked], suggestions };
}

export function filterPool(entries: readonly Entry[], query: string, lane: string, role: string) {
  const term = normalize(query).trim();
  const pinyin = foldPinyin(term);
  if (!term && !lane && role === "全部") return entries;
  return entries.filter(({ hero, fields }) =>
    (role === "全部" || hero.roles.includes(role)) &&
    (!lane || hero.lanes?.includes(lane)) &&
    (!term || fields.text.some(field => field.includes(term)) ||
      (pinyin && fields.romanized.includes(pinyin)) ||
      (pinyin.length > 1 && fields.initials?.startsWith(pinyin))));
}

export function searchTarget(query: string, matches: readonly Entry[], draft?: {
  turn: DraftTurn | null; picked: readonly Hero[];
}): Hero | undefined {
  if (!query.trim() || matches.length !== 1) return;
  const { hero, reason } = matches[0];
  if (!draft) return hero;
  const { turn, picked } = draft;
  if (!turn || reason || hero.scopeNote || picked.some(item => item.id === hero.id)) return;
  if (turn.max > 1 && picked.length >= turn.max) return;
  return hero;
}
