import { useEffect, useRef, useState } from "react";
import { savedConnection, type ModelConnection } from "./modelConnection";

export const localAssistant = import.meta.env.DEV && ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
export const featureNames = { recommendations: "本手推荐", chat: "BP 聊天", winEstimate: "胜率预测" } as const;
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

export function useAssistantSettings(page: "bp" | "ai" | "heroes") {
  const [enabled, setEnabled] = useState(() => readPreference("bpmind:ai-enabled", true));
  const [features, setFeatures] = useState<Features>(() => ({
    recommendations: readPreference("bpmind:ai-recommendations", false),
    chat: readPreference("bpmind:ai-chat", false),
    winEstimate: readPreference("bpmind:ai-winEstimate", false),
  }));
  const [visible, setVisible] = useState(!document.hidden);
  const [connection, setConnection] = useState<ModelConnection | null>(null);
  const [statusError, setStatusError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const pending = useRef<AbortController | null>(null);

  useEffect(() => {
    const onVisibility = () => setVisible(!document.hidden);
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  useEffect(() => {
    if (!localAssistant || page === "heroes" || !visible) return;
    const controller = new AbortController();
    pending.current = controller;
    savedConnection(controller.signal).then(saved => {
      if (controller.signal.aborted) return;
      setConnection(previous => previous?.id === saved?.id ? previous : saved);
      setStatusError("");
    }).catch(() => {
      if (!controller.signal.aborted) {
        setConnection(null);
        setStatusError("无法读取本机连接，请检查 AI 服务后重试。");
      }
    });
    return () => controller.abort();
  }, [page, visible, attempt]);

  function changeConnection(next: ModelConnection | null) {
    pending.current?.abort();
    setConnection(next);
    setStatusError("");
  }

  function toggleEnabled(value: boolean) {
    writePreference("bpmind:ai-enabled", value);
    setEnabled(value);
  }

  function toggleFeature(feature: Feature, value: boolean) {
    writePreference(`bpmind:ai-${feature}`, value);
    setFeatures(current => ({ ...current, [feature]: value }));
  }

  return { enabled, toggleEnabled, features, toggleFeature, visible, connection, changeConnection, statusError,
    refresh: () => setAttempt(value => value + 1) };
}
export type AssistantSettings = ReturnType<typeof useAssistantSettings>;
