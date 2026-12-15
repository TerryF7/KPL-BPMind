import { ChartNoAxesColumn } from "lucide-react";
import { useContext } from "react";
import { SimulationTeams } from "../teams/TeamPicker";
import type { BPAnalysis } from "./bpAnalysis";
import { otherTeam, type Team } from "../draft/series.ts";
import "./bp-insights.css";

export function BPInsights({ blueTeam, estimate, error, retry }: {
  blueTeam: Team; estimate: BPAnalysis["winEstimate"]; error: string; retry: () => void;
}) {
  const { names } = useContext(SimulationTeams);
  return <section className="panel bp-insights" aria-label="本局胜率预测">
    <header className="panel-heading">
      <h2><ChartNoAxesColumn size={16} aria-hidden="true"/>胜率预测</h2>
      <small className="meta-pill" role="status">{error ? "暂不可用" : estimate ? "本地模型 · 实验性预测" : "本地估算中"}</small>
    </header>
    <div className="ai-panel-body" aria-busy={!estimate && !error}>
      {error ? <div role="alert">{error} <button className="text-button" type="button" onClick={retry}>重试</button></div> :
      <div>
        <div className="estimate-teams">
          <span className="estimate-blue">蓝方 · {names[blueTeam]} {estimate && <strong>{estimate.blue}%</strong>}</span>
          <span className="estimate-red">{estimate && <strong>{estimate.red}%</strong>} 红方 · {names[otherTeam(blueTeam)]}</span>
        </div>
        {estimate ?
          <div className="estimate-bar" aria-hidden="true">
            <span style={{ flexGrow: estimate.blue }}/><span style={{ flexGrow: estimate.red }}/>
          </div>
          : <div className="estimate-bar analysis-wait" aria-hidden="true"/>}
      </div>}
    </div>
  </section>;
}
