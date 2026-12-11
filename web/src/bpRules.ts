export type Side = "blue" | "red";
type Kind = "ban" | "pick";
export type Turn = { side: Side; kind: Kind; phase: number };
export type Hero = { id: string; name: string };
export type Action = Turn & { hero: string; heroId: string };

export const phaseNames: readonly string[] = ["第一轮禁用", "第一轮选择", "第二轮禁用", "第二轮选择"];

// Official 2026 KPL rules (published 2026-01-14, June 2026 edition on pvp.qq.com), section 6.1:
// https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782
// Each side listed below performs one named ban or pick in an ordinary game.
const rounds: readonly { kind: Kind; order: readonly Side[] }[] = [
  { kind: "ban", order: ["blue", "red", "blue", "red"] },
  { kind: "pick", order: ["blue", "red", "red", "blue", "blue", "red"] },
  { kind: "ban", order: ["red", "blue", "red", "blue", "red", "blue"] },
  { kind: "pick", order: ["red", "blue", "blue", "red"] },
];

export const turns: readonly Turn[] = rounds.flatMap(({ kind, order }, phase) =>
  order.map((side) => ({ side, kind, phase })),
);

export function consecutiveTurnsAt(schedule: readonly Turn[], start: number): number {
  const first = schedule[start];
  if (!first) return 0;
  let count = 1;
  while (start + count < schedule.length) {
    const next = schedule[start + count];
    if (next.side !== first.side || next.kind !== first.kind || next.phase !== first.phase) break;
    count++;
  }
  return count;
}

// The five selectable Yuanliu forms listed in Tencent's official hero catalog.
const yuanliuIds = new Set(["581", "582", "583", "584", "585"]);

export function actionUsesHero(action: Action, hero: Hero): boolean {
  return action.heroId === hero.id ||
    (action.kind === "pick" && yuanliuIds.has(hero.id) && yuanliuIds.has(action.heroId));
}

export function isHeroUsed(history: readonly Action[], hero: Hero): boolean {
  return history.some(action => actionUsesHero(action, hero));
}

export function validateHero(hero: Hero): void {
  if (typeof hero.id !== "string" || !/^[1-9]\d*$/.test(hero.id)) {
    throw new Error("英雄 ID 无效。");
  }
  if (typeof hero.name !== "string" || !hero.name.trim()) throw new Error("英雄名为空。");
}

export function applyAction(history: readonly Action[], hero: Hero): Action[] {
  const turn = turns[history.length];
  if (!turn) throw new Error("本局 BP 已完成。");
  validateHero(hero);
  if (isHeroUsed(history, hero)) throw new Error("该英雄已在本局被禁用或选择。");
  return [...history, { ...turn, heroId: hero.id, hero: hero.name.trim() }];
}

export function restoreHistory(value: unknown): Action[] {
  if (!Array.isArray(value) || value.length > turns.length) return [];
  let history: Action[] = [];
  for (const entry of value) {
    const turn = turns[history.length];
    if (
      !entry || typeof entry !== "object" ||
      entry.side !== turn.side || entry.kind !== turn.kind || entry.phase !== turn.phase
    ) return [];
    try {
      history = applyAction(history, { id: entry.heroId, name: entry.hero });
    } catch {
      return [];
    }
  }
  return history;
}
