import { useEffect, useReducer, useState } from "react";
import { restoreSession, serializeSession } from "./simulationSession";
import { initialSimulation, simulatorReducer } from "./simulatorState";

const storageKey = "bpmind:kpl-2026-01:series:v1";

function loadSession() {
  try {
    return restoreSession(JSON.parse(localStorage.getItem(storageKey) ?? "null"));
  } catch {
    return restoreSession(null);
  }
}

export function useSimulationSession() {
  const [state, dispatch] = useReducer(simulatorReducer, undefined, () => initialSimulation(loadSession()));
  const { workspace } = state;
  const [persisted, setPersisted] = useState(true);

  useEffect(() => {
    try { localStorage.setItem(storageKey, serializeSession(workspace)); setPersisted(true); }
    catch { setPersisted(false); }
  }, [workspace]);

  return { ...state, series: workspace.practice?.series ?? workspace.regular, dispatch, persisted };
}
