import { lazy, useContext, useMemo, useState } from "react";
import { MessagesSquare } from "lucide-react";
import type { ExtensionProps } from "../app/Simulator";
import { SimulationTeams } from "../teams/TeamPicker";
import { currentTurns } from "../draft/series.ts";
import { pairReviewInputs } from "./bpAnalysis";
import { adviceContext, canPair } from "./advice";
import { BPChat } from "./BPChat";
import { BPInsights } from "./BPInsights";
import { DraftReview, useDraftReview } from "./DraftReview";
import { useBPAnalysis } from "./useBPAnalysis";
import { useAssistantSettings } from "./useAssistantSettings";
import "./assistant.css";

const AiAssistant = lazy(() => import("./AiAssistant"));

export const assistantExtension = {
  hash: "ai", title: "AI 辅助", icon: <MessagesSquare size={14} aria-hidden="true"/>, component: AssistantExtension,
};

function AssistantExtension({ tab, series, catalog, session, draftActive, onReturn, children }: ExtensionProps) {
  const [chatFailure, setChatFailure] = useState<{ key: string; message: string } | null>(null);
  const assistant = useAssistantSettings(tab === "extension" ? "ai" : tab);
  const { enabled } = assistant;
  const multi = enabled && assistant.features.multiAgent;
  const connected = enabled && draftActive && assistant.connectionReady;
  const { clubs } = useContext(SimulationTeams);
  const analysis = useBPAnalysis({
    series, catalog, session, connection: assistant.connection,
    active: draftActive && enabled && assistant.visible,
    teamIds: { A: clubs.A?.id, B: clubs.B?.id },
    recommendations: enabled && assistant.features.recommendations && !multi,
    connectionReady: assistant.connectionReady,
    winEstimate: enabled && assistant.features.winEstimate,
  });
  const chatKey = `${session}-${series?.games.length ?? "blind"}-${assistant.connection?.id ?? ""}`;
  const chatError = enabled && assistant.features.chat && chatFailure?.key === chatKey ? chatFailure.message : "";
  const chatEnabled = enabled && draftActive && assistant.features.chat && !assistant.readingConnection && !assistant.statusError;
  const { A, B } = clubs;
  const needsContext = chatEnabled || (multi && draftActive);
  const context = useMemo(() => needsContext && series ? adviceContext(series, catalog, { A: A?.id, B: B?.id }) : null,
    [needsContext, series, catalog, A, B]);
  const chatContext = chatEnabled ? context : null;
  const pairInputs = useMemo(() => {
    if (!context || (!multi && !canPair(context)) || !series || !catalog) return;
    return pairReviewInputs(series, catalog);
  }, [context, multi, series, catalog]);
  const review = useDraftReview(multi && context?.legalHeroes.length && pairInputs ? {
    context, session, inputs: pairInputs, strategy: assistant.strategy, connection: connected ? assistant.connection : null,
  } : null, assistant.visible && !assistant.readingConnection, assistant.features.recommendations);
  const plan = analysis.decision;
  const first = plan?.options[0];
  const pair = first?.heroIds.length === 2;
  const chatOpen = Boolean(chatContext?.legalHeroes.length);
  const showEstimate = draftActive && (analysis.estimatePending || analysis.winEstimate !== null || !!analysis.estimateError);
  const turn = series && currentTurns(series)[series.history.length];

  function retryAssistant() {
    analysis.retry();
    setChatFailure(null);
    assistant.refresh();
    onReturn();
  }

  return children({
    page: <AiAssistant settings={assistant} active={tab === "extension" && assistant.visible}
      analysisError={analysis.error} chatError={chatError} onRetry={retryAssistant}/>,
    dock: <div className="bp-ai-dock" hidden={!showEstimate && !chatOpen && !review.task}>
      {series && showEstimate && <BPInsights blueTeam={series.blueTeam} estimate={analysis.winEstimate}
        error={analysis.estimateError} retry={analysis.retryEstimate}/>}
      {review.task && <DraftReview review={review}/>}
      <div className="bp-chat-slot" hidden={!chatOpen}>
        <BPChat key={chatKey} pairInputs={multi ? undefined : pairInputs} decision={plan} active={chatOpen && assistant.visible} context={chatContext} connection={connected && !chatError ? assistant.connection : null}
          onError={message => setChatFailure({ key: chatKey, message })}/>
      </div>
    </div>,
    pool: review.task && assistant.features.recommendations && connected ? {
      label: review.label,
      pins: review.pins,
      pending: review.state?.pending && <span className="recommendation-status">会商中…</span>,
      announcement: count => `已置顶 ${count} 名会商候选`,
    } : connected && turn && assistant.features.recommendations && !multi ? {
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
