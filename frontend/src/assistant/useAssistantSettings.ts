import { useEffect, useRef, useState } from "react";
import { savedConnection, type ModelConnection } from "./modelConnection";

export const featureNames = { recommendations: "本手推荐", multiAgent: "多 Agent 评审", chat: "赛事问答", winEstimate: "胜率预测" } as const;
export type Feature = keyof typeof featureNames;
export type Features = Record<Feature, boolean>;

function readPreference(key: string, fallback: boolean) {
  try { return (localStorage.getItem(key) ?? String(fallback)) === "true"; }
  catch { return fallback; }
}

function writePreference(key: string, value: boolean) {
  try { localStorage.setItem(key, String(value)); }
  catch { /* Preferences remain active for this tab. */ }
}

export function useAssistantSettings(page: "bp" | "ai" | "heroes" | "teams" | "analytics") {
  const [enabled, setEnabled] = useState(() => readPreference("bpmind:ai-enabled", false));
  const [features, setFeatures] = useState<Features>(() => ({
    recommendations: readPreference("bpmind:ai-recommendations", false),
    multiAgent: readPreference("bpmind:ai-multiAgent", false),
    chat: readPreference("bpmind:ai-chat", false),
    winEstimate: readPreference("bpmind:ai-winEstimate", false),
  }));
  const [adaptive, setAdaptive] = useState(() => readPreference("bpmind:ai-adaptive", false));
  const [visible, setVisible] = useState(!document.hidden);
  const [knownConnection, setConnection] = useState<ModelConnection | null>(null);
  const [checkedPage, setCheckedPage] = useState<typeof page | null>(null);
  const [statusError, setStatusError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const pending = useRef<AbortController | null>(null);

  useEffect(() => {
    const onVisibility = () => setVisible(!document.hidden);
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  const shouldCheck = enabled && visible && (page === "ai" ||
    (page === "bp" && (features.chat || features.recommendations || features.multiAgent)));

  useEffect(() => {
    if (!shouldCheck) {
      setCheckedPage(null);
      return;
    }
    const controller = new AbortController();
    pending.current = controller;
    savedConnection(controller.signal).then(saved => {
      if (controller.signal.aborted) return;
      setConnection(previous => previous?.id === saved?.id ? previous : saved);
      setCheckedPage(page);
      setStatusError("");
    }).catch(() => {
      if (!controller.signal.aborted) {
        setCheckedPage(page);
        setStatusError("无法读取本机连接");
      }
    });
    return () => controller.abort();
  }, [page, shouldCheck, attempt]);

  function changeConnection(next: ModelConnection | null) {
    pending.current?.abort();
    setConnection(next);
    setCheckedPage(page);
    setStatusError("");
  }

  function toggleEnabled(value: boolean) {
    writePreference("bpmind:ai-enabled", value);
    if (!value) {
      pending.current?.abort();
      setConnection(null);
      setCheckedPage(null);
      setStatusError("");
    }
    setEnabled(value);
  }

  function toggleFeature(feature: Feature, value: boolean) {
    writePreference(`bpmind:ai-${feature}`, value);
    setFeatures(current => ({ ...current, [feature]: value }));
  }

  function changeStrategy(value: "dual" | "adaptive") {
    writePreference("bpmind:ai-adaptive", value === "adaptive");
    setAdaptive(value === "adaptive");
  }

  // A failed status read suspends requests without changing the last confirmed chat identity.
  const connection = statusError ? null : knownConnection;
  return { enabled, toggleEnabled, features, toggleFeature, visible, connection, changeConnection, statusError,
    chatConnectionId: knownConnection?.id,
    strategy: adaptive ? "adaptive" as const : "dual" as const, changeStrategy,
    readingConnection: shouldCheck && checkedPage !== page,
    connectionReady: shouldCheck && checkedPage === page && connection !== null,
    refresh: () => { setCheckedPage(null); setAttempt(value => value + 1); },
  };
}
export type AssistantSettings = ReturnType<typeof useAssistantSettings>;
