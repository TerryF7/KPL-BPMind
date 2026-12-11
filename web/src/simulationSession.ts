import { newSeries, restoreSeries, type Series } from "./series.ts";

type Practice = { series: Series; returnSelection: string[] };
export type SimulationSession = { regular: Series; practice: Practice | null };

export function restoreSession(value: unknown): SimulationSession {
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

export function serializeSession({ regular, practice }: SimulationSession): string {
  return JSON.stringify(practice ? { ...regular, practice } : regular);
}
