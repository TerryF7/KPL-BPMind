import { lazy, useContext, useEffect, useMemo, useState } from "react";
import type { ExtensionProps } from "../app/Simulator";
import { SimulationTeams } from "../teams/TeamPicker";
import { currentTurns } from "../draft/series.ts";
import { pairReviewInputs } from "./bpAnalysis";
import { adviceContext, canPair } from "./advice";
import { BPChat } from "./BPChat";
import { gameKey } from "./chatMemory";
import { BPInsights } from "./BPInsights";
import { DraftReview, useDraftReview } from "./DraftReview";
import { useBPAnalysis } from "./useBPAnalysis";
import { useAssistantSettings } from "./useAssistantSettings";
import "./assistant.css";

export { fetchLocalLanes } from "./annualLanes";

const AiAssistant = lazy(() => import("./AiAssistant"));

export function AssistantExtension({ tab, series, catalog, session, draftActive, onReturn, children }: ExtensionProps) {
  const [chatError, setChatError] = useState("");
  const assistant = useAssistantSettings(tab);
  const { enabled } = assistant;
  const lanesReady = !!catalog?.laneEvent;
  const recommend = enabled && lanesReady && assistant.features.recommendations;
  const multi = enabled && lanesReady && assistant.features.multiAgent;
  const connected = enabled && draftActive && assistant.connectionReady;
  const { clubs } = useContext(SimulationTeams);
  const teamIds = { A: clubs.A?.id, B: clubs.B?.id };
  const analysis = useBPAnalysis({
    series, catalog, session, connection: assistant.connection,
    active: draftActive && enabled && assistant.visible,
    teamIds,
    recommendations: recommend && !multi,
    connectionReady: assistant.connectionReady,
    winEstimate: enabled && assistant.features.winEstimate,
  });
  const chatKey = enabled && assistant.features.chat && series ? gameKey(series, {
    session, teams: teamIds, gameVersion: catalog?.gameVersion, connectionId: assistant.connection?.id,
  }) : null;
  useEffect(() => setChatError(""), [chatKey]);
  const chatEnabled = enabled && draftActive && assistant.features.chat && !assistant.readingConnection && !assistant.statusError;
  const { A, B } = clubs;
  const needsContext = chatEnabled || (multi && draftActive);
  const context = useMemo(() => needsContext && series ? adviceContext(series, catalog, { A: A?.id, B: B?.id }) : null,
    [needsContext, series, catalog, A, B]);
  const chatContext = chatEnabled ? context : null;
  const pairInputs = useMemo(() => {
    if (!context || (!multi && !canPair(context)) || !series || !catalog?.laneEvent) return;
    return pairReviewInputs(series, catalog);
  }, [context, multi, series, catalog]);
  const review = useDraftReview(multi && context?.legalHeroes.length && pairInputs ? {
    context, session, inputs: pairInputs, strategy: assistant.strategy, connection: connected ? assistant.connection : null,
  } : null, assistant.visible && !assistant.readingConnection, recommend);
  const plan = analysis.decision;
  const first = plan?.options[0];
  const pair = first?.heroIds.length === 2;
  const chatOpen = Boolean(chatContext?.legalHeroes.length);
  const showEstimate = draftActive && (analysis.estimatePending || analysis.winEstimate !== null || !!analysis.estimateError);
  const turn = series && currentTurns(series)[series.history.length];

  function retryAssistant() {
    analysis.retry();
    setChatError("");
    assistant.refresh();
    onReturn();
  }

  return children({
    page: <AiAssistant settings={assistant} active={tab === "ai" && assistant.visible}
      analysisError={analysis.error} chatError={chatError} onRetry={retryAssistant}/>,
    dock: <div className="bp-ai-dock" hidden={!showEstimate && !chatOpen && !review.task}>
      {series && showEstimate && <BPInsights blueTeam={series.blueTeam} estimate={analysis.winEstimate}
        error={analysis.estimateError} retry={analysis.retryEstimate}/>}
      {review.task && <DraftReview review={review}/>}
      <div className="bp-chat-slot" hidden={!chatOpen}>
        {chatKey && <BPChat key={chatKey} pairInputs={multi ? undefined : pairInputs} decision={plan}
          active={chatOpen && assistant.visible} context={chatContext}
          connection={connected && !chatError ? assistant.connection : null} onError={setChatError}/>}
      </div>
    </div>,
    pool: review.task && recommend && connected ? {
      label: review.label,
      pins: review.pins,
      pending: review.state?.pending && <span className="recommendation-status">评审中…</span>,
      announcement: count => `已置顶 ${count} 名评审候选`,
    } : connected && turn && recommend && !multi ? {
      label: turn.kind === "ban" ? "推荐禁用" : pair ? "双选组合" : "推荐选用",
      pins: analysis.recommendations,
      pending: analysis.recommendationsPending ? <span className="recommendation-status">
        AI 推荐中<span className="loading-dots" aria-hidden="true"><i/><i/><i/></span>
      </span> : plan && (!first || pair) && <span className="recommendation-status"
        title={first ? [first.title, first.reason, first.risk, first.response, plan.source].join("\n") : plan.source}>
        {first ? (analysis.recommendations.length === 2 ? "双选组合" : "补齐组合") : "暂无适配分路"}
      </span>,
      announcement: count => `已置顶 ${count} 名推荐英雄`,
    } : undefined,
  });
}
