import { clearCurrentDraft, currentTurns, isPeak, newPeakSeries, newSeries, peakLineupSize, seriesWinner,
  type BestOf, type Series, type Team } from "./series.ts";
import type { SimulationSession } from "./simulationSession.ts";

export type ResetTarget = "game" | "series" | { bestOf: BestOf; globalBP: boolean };

// Only workspace is persisted. A reset starts a new assistant session even
// when the confirmed history is already empty and only a preview is cleared.
export function initialSimulation(workspace: SimulationSession) {
  return { workspace, session: 0, historyOpen: false, revealLocked: false, selectedIds: [] as string[], error: "" };
}
type State = ReturnType<typeof initialSimulation>;

type Action =
  | { type: "chooseClub"; team: Team; id: string }
  | { type: "chooseSide"; blueTeam: Team }
  | { type: "toggleHistory" }
  | { type: "reveal"; visible: boolean }
  | { type: "toggleHero"; id: string; max: number }
  | { type: "removeHero"; id: string }
  | { type: "clearSelection" }
  | { type: "error"; message: string }
  | { type: "confirm" | "settle" | "configure" | "correct"; next: Series }
  | { type: "practice"; selection: string[] }
  | { type: "return" }
  | { type: "reopenBlue" }
  | { type: "undo" }
  | { type: "reset"; target: ResetTarget };

function replaceSeries(workspace: SimulationSession, series: Series): SimulationSession {
  return workspace.practice
    ? { ...workspace, practice: { ...workspace.practice, series } }
    : { ...workspace, regular: series };
}

function openDraft(state: State, workspace: SimulationSession): State {
  return { ...initialSimulation(workspace), session: state.session };
}

export function simulatorReducer(state: State, action: Action): State {
  const { workspace, selectedIds } = state;
  const { regular, practice } = workspace;
  const series = practice?.series ?? regular;
  const { history } = series;
  switch (action.type) {
    case "chooseClub": {
      const ids = { ...workspace.teamIds };
      if (action.id) ids[action.team] = action.id;
      else delete ids[action.team];
      return { ...state, workspace: { ...workspace, teamIds: ids.A || ids.B ? ids : undefined } };
    }
    case "chooseSide":
      if (history.length || seriesWinner(series) || action.blueTeam === series.blueTeam) return state;
      return { ...state, workspace: replaceSeries(workspace, { ...series, blueTeam: action.blueTeam }),
        historyOpen: false, selectedIds: [], error: "" };
    case "toggleHistory":
      return { ...state, historyOpen: !state.historyOpen };
    case "reveal":
      return { ...state, revealLocked: action.visible };
    case "toggleHero":
      if (selectedIds.includes(action.id)) return withoutHero(state, action.id);
      return { ...state, error: "", selectedIds: action.max === 1 ? [action.id] : [...selectedIds, action.id] };
    case "removeHero":
      return withoutHero(state, action.id);
    case "clearSelection":
      return { ...state, selectedIds: [], error: "" };
    case "error":
      return { ...state, error: action.message };
    case "confirm":
      return { ...openDraft(state, replaceSeries(workspace, action.next)), revealLocked: state.revealLocked };
    case "settle":
    case "configure":
      return openDraft(state, replaceSeries(workspace, action.next));
    case "correct": {
      const updated = replaceSeries(workspace, action.next);
      const winner = seriesWinner(series);
      const nextWinner = seriesWinner(action.next);
      if (isPeak(action.next) === isPeak(series) && nextWinner === winner) return { ...state, workspace: updated };
      const reopened = !!winner && !nextWinner;
      return { ...openDraft(state, updated), historyOpen: !reopened && state.historyOpen };
    }
    case "practice":
      if (practice || isPeak(series)) return state;
      return openDraft(state, { ...workspace, practice: {
        series: newPeakSeries(series.blueTeam, series.bestOf), returnSelection: action.selection,
      } });
    case "return":
      if (!practice) return state;
      return { ...openDraft(state, { ...workspace, practice: null }), selectedIds: practice.returnSelection };
    case "reopenBlue":
      if (!isPeak(series) || currentTurns(series)[history.length]?.side !== "red" || !state.revealLocked) return state;
      return { ...state, workspace: replaceSeries(workspace, { ...series, history: [] }),
        historyOpen: false, selectedIds: history.slice(0, peakLineupSize).map(item => item.heroId), error: "" };
    case "undo":
      if (!history.length || isPeak(series)) return state;
      return openDraft(state, replaceSeries(workspace, { ...series, history: history.slice(0, -1) }));
    case "reset": {
      const settings = typeof action.target === "object" ? action.target : series;
      const next = action.target === "game" ? clearCurrentDraft(series)
        : practice ? newPeakSeries(series.blueTeam, series.bestOf) : newSeries(settings.bestOf, settings.globalBP);
      return { ...initialSimulation(replaceSeries(workspace, next)), session: state.session + 1 };
    }
  }
}

function withoutHero(state: State, id: string): State {
  return { ...state, error: "", selectedIds: state.selectedIds.filter(item => item !== id) };
}
