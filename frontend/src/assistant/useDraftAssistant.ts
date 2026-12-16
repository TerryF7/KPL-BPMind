import { useContext, useEffect, useMemo, useState } from "react";
import type { ExtensionProps } from "../app/Simulator";
import { SimulationTeams } from "../teams/TeamPicker";
import { canPair } from "./draftOption";
import { pairReviewInputs } from "./bpAnalysis";
import { gameKey } from "./chatMemory";
import { useDraftReview } from "./DraftReview";
import { useAssistantSettings } from "./useAssistantSettings";
import { useBPAnalysis } from "./useBPAnalysis";

type DraftProps = Pick<ExtensionProps, "tab" | "series" | "catalog" | "session" | "draftActive">;

export function useDraftAssistant({ tab, series, catalog, session, draftActive }: DraftProps) {
  const settings = useAssistantSettings(tab);
  const { enabled, features, visible, readingConnection, connectionReady, strategy } = settings;
  const { clubs } = useContext(SimulationTeams);
  const teams = { A: clubs.A?.id, B: clubs.B?.id };
  const onDraft = enabled && draftActive;
  const active = onDraft && visible;
  const connection = onDraft && connectionReady ? settings.connection : null;

  // Recommendations require lane evidence. The local forecast and general chat do not.
  const canRecommend = enabled && !!catalog?.laneEvent;
  const multi = canRecommend && features.multiAgent;
  const automatic = canRecommend && features.recommendations;
  const chatEnabled = enabled && features.chat;

  const analysis = useBPAnalysis({
    series: enabled ? series : null, catalog, session, teamIds: teams, active,
    connection: settings.connection, connectionReady,
    recommendations: automatic && !multi,
    winEstimate: enabled && features.winEstimate,
  });
  const turn = onDraft && analysis.turn?.legalHeroes.length ? analysis.turn : null;
  const inputs = useMemo(() => {
    if (!turn || !series || !catalog?.laneEvent) return;
    if (multi || (chatEnabled && canPair(turn))) return pairReviewInputs(series, catalog);
  }, [turn, series, catalog, multi, chatEnabled]);

  const task = useMemo(() => multi && turn && inputs ? {
    context: turn, session, inputs, strategy, connection,
  } : null, [multi, turn, session, inputs, strategy, connection]);
  const review = useDraftReview(task, active && !readingConnection, automatic);

  // Session identity survives temporary loss of the active turn (tabs, history, status checks).
  const chatKey = chatEnabled && series ? gameKey(series, {
    session, teams, gameVersion: catalog?.gameVersion, connectionId: settings.chatConnectionId,
  }) : null;
  const [chatError, setChatError] = useState("");
  useEffect(() => setChatError(""), [chatKey]);
  const chatContext = chatEnabled && !readingConnection && !settings.statusError ? turn : null;

  function retry() {
    analysis.retry();
    setChatError("");
    settings.refresh();
  }

  return {
    settings, analysis, review, retry,
    showEstimate: onDraft && (analysis.estimatePending || analysis.winEstimate !== null || !!analysis.estimateError),
    showPins: !!turn && automatic && !!connection,
    chat: {
      key: chatKey, error: chatError, onError: setChatError, context: chatContext,
      active: active && !!chatContext, connection: chatError ? null : connection,
      pairInputs: multi ? undefined : inputs,
    },
  };
}
