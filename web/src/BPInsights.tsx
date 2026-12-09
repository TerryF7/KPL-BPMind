import { ChartNoAxesColumn, RefreshCw } from "lucide-react";
import { currentTurns, isPeak, teamOnSide, seriesWinner, type Series } from "./series";
import type { BPAnalysisView } from "./useBPAnalysis";
import "./bp-insights.css";

type Props = {
  series: Series;
  analysis: BPAnalysisView;
  recommendationsEnabled: boolean;
  winEstimateEnabled: boolean;
};

export function BPInsights({ series, analysis, recommendationsEnabled, winEstimateEnabled }: Props) {
  if ((!recommendationsEnabled && !winEstimateEnabled) || seriesWinner(series)) return null;
  if (isPeak(series)) {
    return <p className="bp-analysis-status">巅峰对决暂停 AI 局面分析。</p>;
  }
  const activeTurn = series.history.length < currentTurns(series).length;
  const hasPicks = series.history.some(action => action.kind === "pick");
  const showEstimate = winEstimateEnabled && hasPicks;
  const requestExpected = (recommendationsEnabled && activeTurn) || showEstimate;
  const estimate = showEstimate ? analysis.winEstimate : null;
  const canRetry = requestExpected && !!analysis.error;
  const status = requestExpected ? (analysis.error || (analysis.loading ? "正在分析当前 BP…" : "")) : "";

  if (!winEstimateEnabled && !status) return null;
  return <section className={winEstimateEnabled ? "panel bp-insights" : "bp-analysis-status"}
    aria-label={winEstimateEnabled ? "本局胜率预测" : "本手推荐状态"}>
    {winEstimateEnabled && <>
      <header className="estimate-heading"><h2><ChartNoAxesColumn size={16} aria-hidden="true"/>胜率预测</h2>
        <span className="ai-meta-pill">模型估计</span></header>
      {!hasPicks && <p className="estimate-pending">确认首位上场英雄后，可查看双方胜率。</p>}
      {estimate && <div className="estimate-breakdown">
        <div className="estimate-teams">
          <span className="estimate-blue">蓝方 · {series.blueTeam} 队 <strong>{estimate.blue}%</strong></span>
          <span className="estimate-red"><strong>{estimate.red}%</strong> 红方 · {teamOnSide(series.blueTeam, "red")} 队</span>
        </div>
        <div className="estimate-bar" aria-hidden="true">
          <span style={{ flexGrow: estimate.blue }}/><span style={{ flexGrow: estimate.red }}/>
        </div>
        <p>{estimate.reason}</p>
      </div>}
    </>}
    {status && <div className="analysis-feedback"><span role="status">{status}</span>
      {canRetry && <button type="button" className="text-button" onClick={analysis.retry}><RefreshCw size={13} aria-hidden="true"/>重试</button>}
    </div>}
  </section>;
}
