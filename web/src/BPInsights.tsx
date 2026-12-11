import { ChartNoAxesColumn } from "lucide-react";
import type { BPAnalysis } from "./bpAnalysis";
import { otherTeam, type Team } from "./series";
import "./bp-insights.css";

export function BPInsights({ blueTeam, estimate }: { blueTeam: Team; estimate: BPAnalysis["winEstimate"] }) {
  return <section className="panel bp-insights" aria-label="本局胜率预测">
    <header className="panel-heading">
      <h2><ChartNoAxesColumn size={16} aria-hidden="true"/>胜率预测</h2>
      <small className="ai-meta-pill" role="status">{estimate ? "模型估计" : "估算中"}</small>
    </header>
    <div className="ai-panel-body" aria-busy={!estimate}>
      <div className="estimate-breakdown">
        <div className="estimate-teams">
          <span className="estimate-blue">蓝方 · {blueTeam} 队 {estimate && <strong>{estimate.blue}%</strong>}</span>
          <span className="estimate-red">{estimate && <strong>{estimate.red}%</strong>} 红方 · {otherTeam(blueTeam)} 队</span>
        </div>
        {estimate ? <>
          <div className="estimate-bar" aria-hidden="true">
            <span style={{ flexGrow: estimate.blue }}/><span style={{ flexGrow: estimate.red }}/>
          </div>
          <p>{estimate.reason}</p>
        </> : <div className="estimate-bar analysis-wait" aria-hidden="true"/>}
      </div>
    </div>
  </section>;
}
