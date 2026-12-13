import { isPeak, newSeries, restoreSeries, seriesWinner, type Series, type Team } from "./series.ts";

type Practice = { series: Series; returnSelection: string[] };
export type TeamIds = Partial<Record<Team, string>>;
export type SimulationSession = { regular: Series; practice: Practice | null; teamIds?: TeamIds };

// A completed blind draft still contains the locked lineups in games.
export function extensionSeries(series: Series): Series | null {
  return isPeak(series) || seriesWinner(series) ? null : series;
}

export function restoreSession(value: unknown): SimulationSession {
  const session = restoreDraft(value);
  if (value && typeof value === "object" && "teamIds" in value) {
    const ids = value.teamIds;
    if (ids && typeof ids === "object") {
      const teamIds: TeamIds = {};
      if ("A" in ids && typeof ids.A === "string" && /^\d+$/.test(ids.A)) teamIds.A = ids.A;
      if ("B" in ids && typeof ids.B === "string" && /^\d+$/.test(ids.B) && ids.B !== teamIds.A) teamIds.B = ids.B;
      if (teamIds.A || teamIds.B) session.teamIds = teamIds;
    }
  }
  return session;
}

function restoreDraft(value: unknown): SimulationSession {
  const regular = restoreSeries(value);
  // Older stand-alone practice saves contain no regular series to return to.
  if (regular.peakOnly) {
    return {
      regular: { ...newSeries(regular.bestOf, true), blueTeam: regular.blueTeam },
      practice: { series: regular, returnSelection: [] },
    };
  }
  if (value && typeof value === "object" && "practice" in value) {
    const saved = value.practice;
    if (saved && typeof saved === "object" && "series" in saved) {
      const series = restoreSeries(saved.series);
      if (series.peakOnly) {
        const ids = "returnSelection" in saved ? saved.returnSelection : [];
        const returnSelection = Array.isArray(ids) ? ids.filter((id): id is string => typeof id === "string").slice(0, 2) : [];
        return { regular, practice: { series, returnSelection } };
      }
    }
  }
  return { regular, practice: null };
}

export function serializeSession({ regular, practice, teamIds }: SimulationSession): string {
  return JSON.stringify({ ...regular, practice: practice ?? undefined, teamIds });
}
