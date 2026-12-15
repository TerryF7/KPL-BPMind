import { actionUsesHero, consecutiveTurnsAt, turns, validateHero, type Action, type Hero, type Side, type Turn } from "./bpRules.ts";

export type { Side };
export type Team = "A" | "B";
export const defaultTeamNames = { A: "A 队", B: "B 队" };
export const seriesFormats = [1, 3, 5, 7, 9] as const;
export type BestOf = typeof seriesFormats[number];
export const peakLineupSize = 5;
export type Series = {
  bestOf: BestOf;
  globalBP: boolean;
  blueTeam: Team;
  nextBlueTeam?: Team;
  peakOnly?: boolean;
  history: Action[];
  games: { blueTeam: Team; history: Action[]; winner: Team }[];
};

// In a blind decider each lineup is private. The order is for local entry only.
const peakTurns: readonly Turn[] = (["blue", "red"] as const).flatMap(side =>
  Array.from({ length: peakLineupSize }, () => ({ side, kind: "pick" as const, phase: 0 })),
);

function isBestOf(value: unknown): value is BestOf {
  return seriesFormats.some(format => format === value);
}

function isTeam(value: unknown): value is Team {
  return value === "A" || value === "B";
}

export function otherTeam(team: Team): Team {
  return team === "A" ? "B" : "A";
}

export function teamOnSide(blueTeam: Team, side: Side): Team {
  return side === "blue" ? blueTeam : otherTeam(blueTeam);
}

export function newSeries(bestOf: BestOf = 5, globalBP = true): Series {
  if (!isBestOf(bestOf) || typeof globalBP !== "boolean") throw new Error("系列赛配置无效。");
  return { bestOf, globalBP, blueTeam: "A", history: [], games: [] };
}

export function newPeakSeries(blueTeam: Team = "A", format: BestOf = 7): Series {
  if (!isTeam(blueTeam)) throw new Error("蓝红方队伍无效。");
  return { bestOf: format === 9 ? 9 : 7, globalBP: true, peakOnly: true, blueTeam, history: [], games: [] };
}

export function seriesGameNumber(series: Series): number {
  return series.peakOnly ? series.bestOf : series.games.length + 1;
}

export function getScore(series: Pick<Series, "games" | "peakOnly" | "bestOf">): Record<Team, number> {
  const startingWins = series.peakOnly ? Math.floor(series.bestOf / 2) : 0;
  const score = { A: startingWins, B: startingWins };
  for (const game of series.games) score[game.winner]++;
  return score;
}

export function seriesWinner(series: Series): Team | null {
  const score = getScore(series);
  if (score.A > series.bestOf / 2) return "A";
  if (score.B > series.bestOf / 2) return "B";
  return null;
}

export function canChooseNextSide(series: Series): boolean {
  if (series.peakOnly) return false;
  return series.games.length + 1 < series.bestOf && !seriesWinner(series);
}

export function isPeak(series: Series): boolean {
  if (!(series.bestOf === 9 || (series.bestOf === 7 && series.globalBP))) return false;
  if (series.peakOnly) return series.games.length === 0;
  if (series.games.length !== series.bestOf - 1) return false;
  const score = getScore(series);
  return score.A === score.B;
}

export function currentTurns(series: Series): readonly Turn[] {
  if (seriesWinner(series)) return [];
  return isPeak(series) ? peakTurns : turns;
}

export function consecutiveTurnCount(series: Series): number {
  return consecutiveTurnsAt(currentTurns(series), series.history.length);
}

export function heroRestriction(series: Series, hero: Hero) {
  const turn = currentTurns(series)[series.history.length];
  if (!turn) return null;
  const peak = isPeak(series);
  const index = series.history.findIndex(action =>
    (!peak || action.side === turn.side) && actionUsesHero(action, hero),
  );
  if (index >= 0) {
    const action = series.history[index];
    return {
      reason: action.kind === "ban" ? "本局已禁" : "本局已选",
      action, hand: index + 1, team: teamOnSide(series.blueTeam, action.side), game: null,
    };
  }
  if (!series.globalBP || peak) return null;

  // A pick consumes a hero for its own team across games. A ban targets
  // the opponent's available picks, including the shared Yuanliu pick identity.
  const ownTeam = teamOnSide(series.blueTeam, turn.side);
  const restrictedTeam = turn.kind === "pick" ? ownTeam : otherTeam(ownTeam);
  for (const [gameIndex, game] of series.games.entries()) {
    const pickIndex = game.history.findIndex(action => action.kind === "pick" &&
      teamOnSide(game.blueTeam, action.side) === restrictedTeam && actionUsesHero(action, hero));
    if (pickIndex >= 0) {
      return {
        reason: turn.kind === "pick" ? "己方用过，不可选" : "对手用过不用禁",
        action: game.history[pickIndex], hand: pickIndex + 1, team: restrictedTeam, game: gameIndex + 1,
      };
    }
  }
  return null;
}

export function unavailableReason(series: Series, hero: Hero): string | null {
  return heroRestriction(series, hero)?.reason ?? null;
}

export function peakLineupConflict(pendingLineup: readonly Hero[], hero: Hero): string | null {
  for (const picked of pendingLineup) {
    if (picked.id === hero.id) return null;
    if (actionUsesHero({ side: "blue", kind: "pick", phase: 0, heroId: picked.id, hero: picked.name }, hero)) {
      return "己方已选其他形态";
    }
  }
  return null;
}

export function recordPeakLineup(series: Series, side: Side, lineup: readonly Hero[]): Series {
  if (seriesWinner(series)) throw new Error("系列赛已结束。");
  if (!isPeak(series)) throw new Error("当前小局不是巅峰对决。");
  const expectedStart = side === "blue" ? 0 : peakLineupSize;
  const base = side === "blue" && series.history.length < peakLineupSize ? { ...series, history: [] }
    : side === "red" && series.history.length >= peakLineupSize && series.history.length < peakLineupSize * 2
      ? { ...series, history: series.history.slice(0, peakLineupSize) }
      : null;
  if (!base || base.history.length !== expectedStart) {
    throw new Error(side === "blue" ? "蓝方巅峰阵容已锁定。" : "请先锁定蓝方 5 人阵容。");
  }
  if (lineup.length !== peakLineupSize) throw new Error(`巅峰对决需一次选满 ${peakLineupSize} 名英雄。`);
  let next = base;
  for (const hero of lineup) next = recordHero(next, hero);
  return next;
}

export function recordHeroes(series: Series, lineup: readonly Hero[]): Series {
  if (seriesWinner(series)) throw new Error("系列赛已结束。");
  if (isPeak(series)) throw new Error("巅峰对决请使用五人阵容锁定。");
  const max = consecutiveTurnCount(series);
  if (max === 0) throw new Error("本局 BP 已完成，请先记录胜方。");
  if (lineup.length < 1 || lineup.length > max) {
    throw new Error(max > 1 ? `当前最多连续操作 ${max} 名英雄。` : "当前手次仅可操作 1 名英雄。");
  }
  let next = series;
  for (const hero of lineup) next = recordHero(next, hero);
  return next;
}

export function recordHero(series: Series, hero: Hero): Series {
  if (seriesWinner(series)) throw new Error("系列赛已结束。");
  const turn = currentTurns(series)[series.history.length];
  if (!turn) throw new Error("本局 BP 已完成，请先记录胜方。");
  validateHero(hero);
  const reason = unavailableReason(series, hero);
  if (reason) throw new Error(reason);
  const action = { ...turn, heroId: hero.id, hero: hero.name.trim() };
  return { ...series, history: [...series.history, action] };
}

export function clearCurrentDraft(series: Series): Series {
  return series.history.length && !seriesWinner(series) ? { ...series, history: [] } : series;
}

export function finishGame(series: Series, winner: Team): Series {
  if (seriesWinner(series)) throw new Error("系列赛已结束。");
  if (!isTeam(winner)) throw new Error("请选择获胜队伍。");
  if (series.history.length !== currentTurns(series).length) throw new Error("请先完成本局 BP。");
  const game = { blueTeam: series.blueTeam, history: series.history, winner };
  const { nextBlueTeam, ...current } = series;
  const updated: Series = { ...current, games: [...series.games, game], history: [] };
  return nextBlueTeam && !seriesWinner(updated) ? { ...updated, blueTeam: nextBlueTeam } : updated;
}

export function correctGameWinner(series: Series, gameIndex: number, winner: Team): Series {
  const game = series.games[gameIndex];
  if (!game) throw new Error("该局尚无已登记的赛果。");
  if (!isTeam(winner)) throw new Error("请选择获胜队伍。");
  if (game.winner === winner) return series;

  const games = series.games.map((entry, index) => index === gameIndex ? { ...entry, winner } : entry);
  const updated = { ...series, games };
  const lastPlayed = series.history.length ? games.length : games.length - 1;
  const earlyWinner = seriesWinner({ ...updated, games: games.slice(0, lastPlayed) });
  if (earlyWinner) {
    throw new Error(`第 ${lastPlayed + 1} 局已有 BP 记录，但改判后 ${earlyWinner} 队在该局开始前就已赢得系列赛。`);
  }
  if (!seriesWinner(updated)) return updated;

  const { nextBlueTeam, ...finished } = updated;
  return { ...finished, blueTeam: games[games.length - 1].blueTeam };
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function replayHistory(series: Series, entries: unknown): Series {
  const order = currentTurns(series);
  if (!Array.isArray(entries) || entries.length > order.length) throw new Error("无效的行动记录。");
  for (const [index, entry] of entries.entries()) {
    const turn = order[index];
    if (!isObject(entry) || entry.side !== turn.side || entry.kind !== turn.kind ||
        entry.phase !== turn.phase || typeof entry.hero !== "string" || typeof entry.heroId !== "string") {
      throw new Error("无效的行动记录。");
    }
    series = recordHero(series, { id: entry.heroId, name: entry.hero });
  }
  return series;
}

export function restoreSeries(value: unknown): Series {
  try {
    // Previous versions stored just the active ordinary game's action array.
    if (Array.isArray(value)) return replayHistory(newSeries(3), value);
    if (!isObject(value) || !isBestOf(value.bestOf) || typeof value.globalBP !== "boolean" ||
        !isTeam(value.blueTeam) || !Array.isArray(value.games) || value.games.length > value.bestOf) {
      return newSeries();
    }
    const peakOnly = value.peakOnly === true;
    if (value.peakOnly !== undefined && typeof value.peakOnly !== "boolean") return newSeries();
    if (peakOnly && ((value.bestOf !== 7 && value.bestOf !== 9) || !value.globalBP || value.games.length > 1)) return newSeries();
    let series = peakOnly ? newPeakSeries(value.blueTeam, value.bestOf) : newSeries(value.bestOf, value.globalBP);
    for (const game of value.games) {
      if (!isObject(game) || !isTeam(game.blueTeam) || !isTeam(game.winner)) return newSeries();
      series = replayHistory({ ...series, blueTeam: game.blueTeam }, game.history);
      series = finishGame(series, game.winner);
    }
    if (seriesWinner(series) && value.blueTeam !== series.blueTeam) return newSeries();
    const restored = replayHistory({ ...series, blueTeam: value.blueTeam }, value.history);
    return isTeam(value.nextBlueTeam) && canChooseNextSide(restored)
      ? { ...restored, nextBlueTeam: value.nextBlueTeam } : restored;
  } catch {
    // Discard an inconsistent save as a unit so later games cannot inherit a false score or pool.
    return newSeries();
  }
}
