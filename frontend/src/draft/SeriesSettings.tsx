import { useRef, useState, type RefObject } from "react";
import { BookOpen, Check, Eraser, ExternalLink, Flag, LayoutDashboard, RotateCcw, Settings2, Swords, X } from "lucide-react";
import { SettingsSwitch } from "../ui/SettingsSwitch";
import { lightDismissHandlers, lightDismissProps } from "../ui/dialogDismiss";
import { phaseNames, turns } from "./bpRules";
import { restoreSeries, seriesFormats, seriesGameNumber, seriesWinner, type BestOf, type Series } from "./series";
import type { ResetTarget } from "./simulatorState";
import { SeriesMenu } from "./SeriesMenu";

type Props = {
  series: Series;
  canClear: boolean;
  onConfigure: (next: Series) => void;
  onReset: (target: ResetTarget) => void;
  onPractice?: () => void;
  onReturn?: () => void;
};

export function SeriesSettings({ series, canClear, onConfigure, onReset, onPractice, onReturn }: Props) {
  const rules = useRef<HTMLDialogElement>(null);
  const reset = useRef<HTMLDialogElement>(null);
  const [target, setTarget] = useState<ResetTarget>("series");

  function requestReset(next: ResetTarget) {
    setTarget(next);
    reset.current?.showModal();
  }

  function configure(bestOf: BestOf, globalBP: boolean) {
    if (series.peakOnly || (bestOf === series.bestOf && globalBP === series.globalBP)) return;
    // Replay the save first. Incompatible settings require an explicit restart.
    const next = restoreSeries({ ...series, bestOf, globalBP });
    if (next.games.length === series.games.length && next.history.length === series.history.length) {
      onConfigure(next);
    } else {
      requestReset({ bestOf, globalBP });
    }
  }

  return <>
    <SeriesMenu label="设置" icon={<Settings2 size={14} aria-hidden="true"/>}>{activate => <>
      <div className="series-settings" role="group" aria-label="系列赛设置">
        <label className="series-format-row">赛制
          <select name="bestOf" className="toolbar-control series-format branded-select" aria-label="赛制" value={series.bestOf}
            disabled={series.peakOnly}
            onChange={event => configure(Number(event.currentTarget.value) as BestOf, series.globalBP)}>
            {seriesFormats.map(format => <option key={format} value={format}>BO{format}</option>)}
          </select>
        </label>
        <SettingsSwitch label="全局 BP" checked={series.globalBP} disabled={series.peakOnly}
          onChange={enabled => configure(series.bestOf, enabled)}/>
      </div>
      <div className="series-operations" role="group" aria-label="其他设置操作">
        {onPractice && <button type="button" className="quiet" onClick={() => activate(onPractice)}><Swords size={16} aria-hidden="true"/>模拟巅峰对决</button>}
        {onReturn && <button type="button" className="quiet" onClick={() => activate(onReturn)}><LayoutDashboard size={16} aria-hidden="true"/>返回常规局</button>}
        <button type="button" className="quiet" onClick={() => activate(() => rules.current?.showModal())}><BookOpen size={16} aria-hidden="true"/>规则说明</button>
        {!seriesWinner(series) && <button type="button" className="quiet" disabled={!canClear}
          onClick={() => activate(() => requestReset("game"))}><Eraser size={16} aria-hidden="true"/>清空本局 BP</button>}
        {(!series.peakOnly || series.games.length > 0) && <button type="button" className="quiet settings-restart"
          disabled={!canClear && !series.games.length} onClick={() => activate(() => requestReset("series"))}>
          <RotateCcw size={16} aria-hidden="true"/>{series.peakOnly ? "重新开始巅峰对决" : "重新开始系列赛"}
        </button>}
      </div>
    </>}</SeriesMenu>
    <RulesDialog dialog={rules}/>
    <ResetDialog dialog={reset} series={series} target={target} onConfirm={onReset}/>
  </>;
}

type DialogRef = RefObject<HTMLDialogElement | null>;

function RulesDialog({ dialog }: { dialog: DialogRef }) {
  return <dialog ref={dialog} aria-labelledby="rules-title" {...lightDismissProps} {...lightDismissHandlers()}>
    <div className="dialog-body">
      <div className="dialog-head">
        <h2 id="rules-title"><Flag size={19} aria-hidden="true"/>禁选规则</h2>
        <button type="button" className="icon-button" aria-label="关闭规则说明" autoFocus onClick={() => dialog.current?.close()}>
          <X size={18} aria-hidden="true"/>
        </button>
      </div>
      <p>采用腾讯官方《王者荣耀职业联赛（KPL）2026 赛事规则》（2026 年 1 月发布、官网 2026 年 6 月版第 6 节）中的普通局手序。双方各禁用 5 次、选择 5 次，共 20 手。</p>
      <ol className="rule-steps">{phaseNames.map((p, i) => <li key={p}><b>{p}</b><span>{turns.filter(t => t.phase === i).map(t => t.side === "blue" ? "蓝" : "红").join(" · ")}</span></li>)}</ol>
      <p>支持 BO1、BO3、BO5、BO7 和 BO9，新系列赛默认 BO5。本局第一手前可以交换两队的蓝红方，确认后应用到本局。</p>
      <p>开启全局 BP 后，一支队伍在之前小局选过的英雄，本队不能再选，对手也不能再禁。元流之子的职业形态可分别禁用，选用任一形态会占用整名英雄。</p>
      <p>BO7 开启全局 BP 且战成 3 比 3 时，第 7 局进入巅峰对决。BO9 采用九局五胜制，战成 4 比 4 时，第 9 局进入巅峰对决，无论全局 BP 是否开启。此前英雄全部解禁、无 Ban 位，双方各自直接盲选 5 名英雄并锁定，允许与对方镜像重复。默认盲选隐藏已锁阵容，也可开启「显示已锁阵容」方便单人复盘。在「设置」中选择「模拟巅峰对决」可进入独立练习，练习时可从同一菜单返回常规局。</p>
      <a className="source-link" href="https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782" target="_blank" rel="noreferrer">查看腾讯官方赛事规则 ↗</a>
    </div>
  </dialog>;
}

function ResetDialog({ dialog, series, target, onConfirm }: {
  dialog: DialogRef; series: Series; target: ResetTarget; onConfirm: Props["onReset"];
}) {
  const gameOnly = target === "game";
  const settings = typeof target === "object" ? target : null;
  const title = gameOnly ? `清空第 ${seriesGameNumber(series)} 局 BP？`
    : settings ? "按新设置开始系列赛？"
    : series.peakOnly ? "重新开始巅峰对决？" : "重新开始系列赛？";

  return <dialog ref={dialog} aria-labelledby="reset-title">
    <div className="dialog-body">
      <h2 id="reset-title">{title}</h2>
      {gameOnly ? <p>将清空本局禁选和预选，保留已结算的对局、比分和当前选边。</p>
        : settings ? <>
            <p>已有禁选或赛果与新设置冲突。取消可继续当前系列赛。</p>
            <p>将清空当前记录，以 BO{settings.bestOf} 重新开始。</p>
          </>
        : series.peakOnly ? <p>将清空当前第 {series.bestOf} 局巅峰对决阵容，重新开始双方 5 人盲选。</p>
        : <p>将清空本系列赛已结算的 {series.games.length} 局和当前局的 {series.history.length} 手记录，以 BO{series.bestOf} 重新开始。</p>}
      <div className="dialog-actions">
        <button type="button" className="quiet" autoFocus onClick={() => dialog.current?.close()}>取消</button>
        <button type="button" className="primary" onClick={() => {
          onConfirm(target);
          dialog.current?.close();
        }}>{gameOnly ? "清空本局 BP" : "清空并开始"}<Check size={16} aria-hidden="true"/></button>
      </div>
    </div>
  </dialog>;
}
