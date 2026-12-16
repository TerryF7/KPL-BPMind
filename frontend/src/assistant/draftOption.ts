import { actionUsesHero, consecutiveTurnsAt, turns } from "../draft/bpRules.ts";
import { matchPositions } from "../heroes/catalog.ts";
import type { AdviceContext } from "./advice.ts";
import { isText } from "./responseChecks.ts";

export type DraftOption = { heroIds: string[]; lanes: string[]; title: string };

export function canPair(context: AdviceContext) {
  return context.kind === "pick" && consecutiveTurnsAt(turns, context.turn - 1) === 2;
}

// 普通推荐和逐手评审共用同一条校验路径。旧双选接口没有标准标题，分路由服务端核对。
export function isDraftOption(value: Record<string, unknown>, context: AdviceContext,
    format: "current" | "legacyPair" = "current"): value is Record<string, unknown> & DraftOption {
  const { heroIds, lanes, title } = value;
  const size = canPair(context) ? 2 : 1;
  if (!isText(title) || !Array.isArray(heroIds) || heroIds.length !== size ||
      !Array.isArray(lanes) || lanes.length !== size || new Set(lanes).size !== size ||
      !lanes.every(lane => matchPositions.includes(lane))) return false;

  const heroes = heroIds.map(id => context.legalHeroes.find(hero => hero.id === id));
  const [first, second] = heroes;
  if (!first || (size === 2 && (!second ||
      actionUsesHero({ ...turns[context.turn - 1], heroId: first.id, hero: first.name }, second)))) return false;
  if (format === "legacyPair") return heroes.every(hero => hero && title.includes(hero.name));

  const labels: string[] = [];
  for (const [i, hero] of heroes.entries()) {
    if (!hero?.lanes?.includes(lanes[i])) return false;
    labels.push(`${hero.name}（${lanes[i]}）`);
  }
  const action = context.kind === "ban" ? "禁用 " : "选用 ";
  return title === action + labels.join(" + ");
}
