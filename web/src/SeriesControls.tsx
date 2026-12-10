import { Fragment, useEffect, useRef, useState } from "react";
import { ArrowLeftRight, ChevronDown, Flag, History, Trophy } from "lucide-react";
import type { Hero } from "./catalog";
import { BPBoard } from "./BPBoard";
import { SettingsSwitch } from "./SettingsSwitch";
import { PeakBoard } from "./PeakBoard";
import {
  currentTurns, getScore, isPeak, seriesFormats, seriesGameNumber, seriesWinner, teamOnSide, type BestOf, type Series, type Team,
} from "./series";
import "./series.css";

type Props = {
  series: Series;
  heroes: Map<string, Hero>;
  onConfigure: (bestOf: BestOf, globalBP: boolean) => void;
  onChooseSide: (blueTeam: Team) => void;
  onFinish: (winner: Team) => void;
};

const teams: readonly Team[] = ["A", "B"];

function GameResults({ games, peakOnly, heroes }: Pick<Series, "games" | "peakOnly"> & Pick<Props, "heroes">) {
  const cumulative = peakOnly ? { A: 3, B: 3 } : { A: 0, B: 0 };
  return <ul className="series-results" role="list" aria-label="已结束的小局">
    {games.map((game, index) => {
      cumulative[game.winner] += 1;
      const gameNo = peakOnly ? 7 : index + 1;
      const peak = game.history.every(action => action.kind === "pick");
      return <li key={index}><details>
        <summary>
          <span>第 {gameNo} 局</span><strong>{game.winner} 队胜</strong>
          <span className="series-game-score" aria-label={`A 队 ${cumulative.A} 比 B 队 ${cumulative.B}`}>
            {cumulative.A} : {cumulative.B}
          </span><ChevronDown size={13} aria-hidden="true"/>
        </summary>
        <div className="series-recap">
          <p className="series-recap-label"><History size={13} aria-hidden="true"/>BP 回顾</p>
          {peak ? <PeakBoard series={game} heroes={heroes} recap/> :
            <BPBoard history={game.history} heroes={heroes} blueTeam={game.blueTeam} recapGame={gameNo}/>}
        </div>
      </details></li>;
    })}
  </ul>;
}

export function SeriesControls({ series, heroes, onConfigure, onChooseSide, onFinish }: Props) {
  const sideDialog = useRef<HTMLDialogElement>(null);
  const sideButton = useRef<HTMLButtonElement>(null);
  const [pendingBlueTeam, setPendingBlueTeam] = useState<Team | null>(null);
  const score = getScore(series);
  const winner = seriesWinner(series);
  const peak = !winner && isPeak(series);
  const showPeakHint = !winner && series.bestOf === 7 && series.globalBP;
  const awaitingResult = !winner && series.history.length === currentTurns(series).length;
  const gameNumber = seriesGameNumber(series);
  const canChooseSide = !winner && series.history.length === 0;
  const previousGameNumber = useRef(gameNumber);
  const previewBlueTeam = pendingBlueTeam ?? series.blueTeam;

  useEffect(() => {
    const advanced = gameNumber === previousGameNumber.current + 1;
    previousGameNumber.current = gameNumber;
    if (advanced && canChooseSide) {
      sideButton.current?.focus({ preventScroll: true });
      sideDialog.current?.showModal();
    }
  }, [canChooseSide, gameNumber]);

  function confirmSide() {
    onChooseSide(previewBlueTeam);
    sideDialog.current?.close();
  }
  return <section className="series-panel" aria-label="系列赛">
    <div className="series-toolbar">
      <div className="series-settings">
        <select name="bestOf" className="series-format branded-select" aria-label="赛制" value={series.bestOf} disabled={series.peakOnly}
          onChange={event => onConfigure(Number(event.currentTarget.value) as BestOf, series.globalBP)}>
          {seriesFormats.map(format => <option key={format} value={format}>BO{format}</option>)}
        </select>
        <SettingsSwitch label="全局 BP" checked={series.globalBP} disabled={series.peakOnly}
          onChange={enabled => onConfigure(series.bestOf, enabled)}/>
      </div>
      <div className="series-scoreline" role="group" aria-label="系列赛比分">
        {teams.map(team => {
          const blue = series.blueTeam === team;
          return <Fragment key={team}>
            {team === "B" && <span className="series-colon" aria-hidden="true">:</span>}
            <div className={`series-contender team-${team}`}>
              <div className="series-team-name"><strong>{team} 队</strong>
                {!winner && <small className={`series-side ${blue ? "blue" : "red"}`}>{blue ? "蓝方" : "红方"}</small>}
              </div>
              <b className="series-score" aria-label={`${team} 队 ${score[team]} 分`}>{score[team]}</b>
            </div>
          </Fragment>;
        })}
      </div>
      <div className="series-match">
        <div className="series-game-state" aria-live="polite" aria-atomic="true">
          {winner ? <><Trophy size={15} aria-hidden="true"/><strong>{winner} 队赢得系列赛</strong></>
            : <><strong>第 {gameNumber} 局</strong>
              {peak ? <span className="series-peak-pill active">巅峰对决</span>
                : showPeakHint && <span className="series-peak-pill">第 7 局巅峰对决</span>}</>}
        </div>
        {canChooseSide && <button ref={sideButton} type="button" className="series-swap" aria-haspopup="dialog"
          onClick={() => sideDialog.current?.showModal()}>
          <ArrowLeftRight size={14} aria-hidden="true"/>选边
        </button>}
      </div>
    </div>
    {canChooseSide && <dialog ref={sideDialog} aria-labelledby="side-dialog-title" onClose={() => setPendingBlueTeam(null)}>
      <div className="dialog-body side-dialog">
        <h2 id="side-dialog-title">第 {gameNumber} 局选边</h2>
        <div className="side-layout">
          <div className="side-preview" role="status">
            <div className="side-card blue"><span>蓝方</span><strong>{previewBlueTeam} 队</strong></div>
            <div className="side-card red"><span>红方</span><strong>{teamOnSide(previewBlueTeam, "red")} 队</strong></div>
          </div>
          <button type="button" className="quiet side-exchange" aria-label="交换蓝红方" autoFocus
            onClick={() => setPendingBlueTeam(team => teamOnSide(team ?? series.blueTeam, "red"))}>
            <ArrowLeftRight size={17} aria-hidden="true"/>交换
          </button>
        </div>
        <div className="dialog-actions">
          <button type="button" className="quiet" onClick={() => sideDialog.current?.close()}>取消</button>
          <button type="button" className="primary" onClick={confirmSide}>确认选边</button>
        </div>
      </div>
    </dialog>}
    {awaitingResult && <div className="series-result" id="game-result" tabIndex={-1} role="group" aria-labelledby="series-result-title">
      <div><h2 id="series-result-title"><Flag size={16} aria-hidden="true"/>登记本局胜方</h2>
        <p>登记比分后，若还有下一局，将自动打开选边。</p></div>
      <div className="series-winner-options">{teams.map(team => <button type="button" key={team}
        className={series.blueTeam === team ? "blue" : "red"} onClick={() => onFinish(team)}>{team} 队获胜</button>)}</div>
    </div>}
    {series.games.length > 0 && <GameResults games={series.games} peakOnly={series.peakOnly} heroes={heroes}/>}
  </section>;
}
