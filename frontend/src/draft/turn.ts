import { consecutiveTurnsAt, type Turn } from "./bpRules.ts";
import {
  currentTurns, defaultTeamNames, isPeak, peakLineupSize, teamOnSide, type Series,
} from "./series.ts";

export const sideNames = { blue: "蓝方", red: "红方" };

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
