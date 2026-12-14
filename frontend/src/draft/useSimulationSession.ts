import { useEffect, useState } from "react";
import { restoreSession, serializeSession } from "./simulationSession";

const storageKey = "bpmind:kpl-2026-01:series:v1";

function loadSession() {
  try {
    return restoreSession(JSON.parse(localStorage.getItem(storageKey) ?? "null"));
  } catch {
    return restoreSession(null);
  }
}

export function useSimulationSession() {
  const [workspace, setWorkspace] = useState(loadSession);
  const [persisted, setPersisted] = useState(true);

  useEffect(() => {
    try { localStorage.setItem(storageKey, serializeSession(workspace)); setPersisted(true); }
    catch { setPersisted(false); }
  }, [workspace]);

  return { workspace, setWorkspace, persisted };
}
