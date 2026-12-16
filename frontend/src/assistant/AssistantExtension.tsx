import { lazy } from "react";
import type { ExtensionProps } from "../app/Simulator";
import type { PoolExtras } from "../heroes/HeroPool";
import { BPChat } from "./BPChat";
import { BPInsights } from "./BPInsights";
import { DraftReview } from "./DraftReview";
import { useDraftAssistant } from "./useDraftAssistant";
import "./assistant.css";

export { fetchLocalLanes } from "./annualLanes";

const AiAssistant = lazy(() => import("./AiAssistant"));

function poolExtras({ showPins, analysis, review }: ReturnType<typeof useDraftAssistant>): PoolExtras | undefined {
  if (!showPins) return;
  if (review.task) return {
    label: review.label,
    pins: review.pins,
    pending: review.state?.pending && <span className="recommendation-status">评审中…</span>,
    announcement: count => `已置顶 ${count} 名评审候选`,
  };

  const plan = analysis.decision;
  const first = plan?.options[0];
  const pair = first?.heroIds.length === 2;
  return {
    label: analysis.turn?.kind === "ban" ? "推荐禁用" : pair ? "双选组合" : "推荐选用",
    pins: analysis.recommendations,
    pending: analysis.recommendationsPending ? <span className="recommendation-status">
      AI 推荐中<span className="loading-dots" aria-hidden="true"><i/><i/><i/></span>
    </span> : plan && (!first || pair) && <span className="recommendation-status"
      title={first ? [first.title, first.reason, first.risk, first.response, plan.source].join("\n") : plan.source}>
      {first ? (analysis.recommendations.length === 2 ? "双选组合" : "补齐组合") : "暂无适配分路"}
    </span>,
    announcement: count => `已置顶 ${count} 名推荐英雄`,
  };
}

export function AssistantExtension(props: ExtensionProps) {
  const { tab, series, onReturn, children } = props;
  const assistant = useDraftAssistant(props);
  const { settings, analysis, review, chat, showEstimate } = assistant;

  function retryAssistant() {
    assistant.retry();
    onReturn();
  }

  return children({
    page: <AiAssistant settings={settings} active={tab === "ai" && settings.visible}
      analysisError={analysis.error} chatError={chat.error} onRetry={retryAssistant}/>,
    dock: <div className="bp-ai-dock" hidden={!showEstimate && !chat.context && !review.task}>
      {series && showEstimate && <BPInsights blueTeam={series.blueTeam} estimate={analysis.winEstimate}
        error={analysis.estimateError} retry={analysis.retryEstimate}/>}
      {review.task && <DraftReview review={review}/>}
      <div className="bp-chat-slot" hidden={!chat.context}>
        {chat.key && <BPChat key={chat.key} pairInputs={chat.pairInputs} decision={analysis.decision}
          active={chat.active} context={chat.context} connection={chat.connection} onError={chat.onError}/>}
      </div>
    </div>,
    pool: poolExtras(assistant),
  });
}
