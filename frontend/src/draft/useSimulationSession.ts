import { useEffect, useReducer, useRef, useState } from "react";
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
  const initialWorkspace = useRef(workspace);
  const [persisted, setPersisted] = useState(true);

  useEffect(() => {
    // Only save after an edit. Opening the simulator must not overwrite an unreadable save.
    if (workspace === initialWorkspace.current) return;
    try { localStorage.setItem(storageKey, serializeSession(workspace)); setPersisted(true); }
    catch { setPersisted(false); }
  }, [workspace]);

  return { ...state, series: workspace.practice?.series ?? workspace.regular, dispatch, persisted };
}
