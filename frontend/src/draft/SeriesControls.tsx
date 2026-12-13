import { useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { SimulationTeams, TeamLogo } from "../teams/TeamPicker";
import { ArrowLeft, ArrowLeftRight, Flag, History, Pencil, Trophy } from "lucide-react";
import { phaseNames, turns } from "./bpRules";
import type { Hero } from "../heroes/catalog";
import type { DraftTurn } from "./turn";
import { BPBoard, ScoreHeader } from "./BPBoard";
import { PeakBoard } from "./PeakBoard";
import {
  currentTurns, getScore, isPeak, otherTeam, seriesGameNumber, seriesWinner, teamOnSide, type Series, type Team,
} from "./series";
import "./series.css";

type Props = {
  title: string;
  settings: ReactNode;
  children: ReactNode;
  historyOpen: boolean;
  onToggleHistory: () => void;
  series: Series;
  turn: DraftTurn | null;
  heroes: Map<string, Hero>;
  onChooseSide: (blueTeam: Team) => void;
  onFinish: (winner: Team) => void;
  onCorrectWinner: (gameIndex: number, winner: Team) => void;
};

const sides = ["blue", "red"] as const;
const phases = phaseNames.map((name, phase) => ({
  name,
  steps: turns.flatMap((turn, index) => turn.phase === phase ? [index] : []),
}));

function DraftProgress({ completed }: { completed: number }) {
  const current = turns[completed]?.phase;
  return <ol className="draft-phases" role="list" aria-label="禁选阶段">
    {phases.map(({ name, steps }, phase) =>
      <li key={name} aria-current={phase === current ? "step" : undefined}
        data-complete={phase < current || undefined}>
        {name}
        <span className="phase-steps" aria-hidden="true">
          {steps.map(index => <i key={index} data-state={index < completed ? "done" : index === completed ? "current" : undefined}/>)}
        </span>
      </li>)}
  </ol>;
}

function WinnerCorrection({ gameNumber, winner, onCorrect }: {
  gameNumber: number; winner: Team; onCorrect: (winner: Team) => void;
}) {
  const correction = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [error, setError] = useState("");
  const correctedWinner = otherTeam(winner);
  const { names } = useContext(SimulationTeams);
  return <>
    <button type="button" className="quiet recap-correction" aria-label={`更正第 ${gameNumber} 局胜方`} aria-haspopup="dialog"
      onClick={() => { setError(""); correction.current?.showModal(); }}><Pencil size={13} aria-hidden="true"/>更正胜方</button>
    <dialog ref={correction} aria-labelledby={`${id}-title`} aria-describedby={`${id}-description`}>
      <div className="dialog-body">
        <h2 id={`${id}-title`}>更正第 {gameNumber} 局胜方</h2>
        <p id={`${id}-description`}>当前登记为 {names[winner]} 获胜，是否改为 {names[correctedWinner]} 获胜？</p>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="quiet" autoFocus onClick={() => correction.current?.close()}>取消</button>
          <button type="button" className="primary" onClick={() => {
            try {
              onCorrect(correctedWinner);
              correction.current?.close();
            } catch (cause) {
              setError(cause instanceof Error ? cause.message : "无法更正该局胜方。");
            }
          }}>改为 {names[correctedWinner]} 获胜</button>
        </div>
      </div>
    </dialog>
  </>;
}

function RecapBoard({ game, gameNumber, heroes }: {
  game: Series["games"][number]; gameNumber: number; heroes: Props["heroes"];
}) {
  return game.history.every(action => action.kind === "pick")
    ? <PeakBoard series={game} heroes={heroes} recap/>
    : <BPBoard history={game.history} heroes={heroes} recapGame={gameNumber}/>;
}

export function SeriesControls({ title, settings, children, series, turn, heroes, historyOpen, onToggleHistory, onChooseSide, onFinish, onCorrectWinner }: Props) {
  const historyId = useId();
  const { names, clubs } = useContext(SimulationTeams);
  const sideDialog = useRef<HTMLDialogElement>(null);
  const sideButton = useRef<HTMLButtonElement>(null);
  const [pendingBlueTeam, setPendingBlueTeam] = useState<Team | null>(null);
  const winner = seriesWinner(series);
  const peak = !winner && isPeak(series);
  const awaitingResult = !winner && series.history.length === currentTurns(series).length;
  const gameNumber = seriesGameNumber(series);
  const completedGames = series.games.length;
  const finalGame = winner ? series.games.at(-1) : undefined;
  const displayedNumber = finalGame && !series.peakOnly ? completedGames : gameNumber;
  const canChooseSide = !historyOpen && !winner && series.history.length === 0;
  const previousRound = useRef({ completedGames, winner, peakOnly: series.peakOnly });
  const previewBlueTeam = pendingBlueTeam ?? series.blueTeam;

  function openSideDialog() {
    setPendingBlueTeam(null);
    sideDialog.current?.showModal();
  }

  useEffect(() => {
    const previous = previousRound.current;
    const advanced = completedGames === previous.completedGames + 1;
    const reopened = previous.winner && !winner && completedGames === previous.completedGames;
    previousRound.current = { completedGames, winner, peakOnly: series.peakOnly };
    if (previous.peakOnly === series.peakOnly && (advanced || reopened) && canChooseSide) {
      sideButton.current?.focus({ preventScroll: true });
      openSideDialog();
    }
  }, [canChooseSide, completedGames, series.peakOnly, winner]);

  function confirmSide() {
    onChooseSide(previewBlueTeam);
    sideDialog.current?.close();
  }
  return <section className="panel series-panel" aria-label="系列赛">
      <header className="series-toolbar">
        <div className="series-heading">
          <h1>{title}</h1>
          <span className="series-mode">BO{series.bestOf} · {series.peakOnly ? "独立练习" : series.globalBP ? "全局 BP" : "非全局 BP"}</span>
        </div>
        {!winner && !historyOpen && !peak && !awaitingResult && <DraftProgress completed={series.history.length}/>}
        <div className="series-actions" role="group" aria-label="对局操作">
          <div className="series-match">
            <div className="series-game-state" aria-live="polite" aria-atomic="true">
              {winner ? <><Trophy size={15} aria-hidden="true"/><strong>{names[winner]} 赢得系列赛</strong></>
                : peak && !historyOpen && <span className="series-peak-pill">巅峰对决</span>}
            </div>
            <button type="button" className="toolbar-control" aria-expanded={historyOpen} aria-controls={historyId}
              disabled={!completedGames} onClick={onToggleHistory}>
              {historyOpen ? <><ArrowLeft size={14} aria-hidden="true"/>{winner ? "返回模拟台" : "返回本局"}</>
                : <><History size={14} aria-hidden="true"/>历史对局</>}
            </button>
            {canChooseSide && <button ref={sideButton} type="button" className="toolbar-control" aria-haspopup="dialog"
              onClick={openSideDialog}>
              <ArrowLeftRight size={14} aria-hidden="true"/>选边
            </button>}
          </div>
          <div className="series-tools">{settings}</div>
        </div>
      </header>
      {!historyOpen && <>
        <ScoreHeader blueTeam={finalGame?.blueTeam ?? series.blueTeam} score={getScore(series)}
          gameNumber={displayedNumber} reviewing={!!finalGame} turn={turn ?? undefined}/>
        {finalGame ? <RecapBoard game={finalGame} gameNumber={displayedNumber} heroes={heroes}/> : children}
      </>}
      {canChooseSide && <dialog ref={sideDialog} className="side-picker" aria-labelledby="side-dialog-title">
        <div className="dialog-body side-dialog">
          <header className="side-heading">
            <h2 id="side-dialog-title">第 {gameNumber} 局选边</h2>
            <button type="button" className="quiet" autoFocus
              onClick={() => setPendingBlueTeam(team => teamOnSide(team ?? series.blueTeam, "red"))}>
              <ArrowLeftRight size={16} aria-hidden="true"/>交换阵营
            </button>
          </header>
          <div className="side-preview" role="status" aria-atomic="true" data-exchanged={pendingBlueTeam !== null || undefined}>
            {sides.map(side => {
              const team = teamOnSide(previewBlueTeam, side);
              return <div className={`side-card ${side}`} key={side}>
                <span>{side === "blue" ? "蓝方" : "红方"}{clubs[team] && <TeamLogo club={clubs[team]}/>}</span>
                <strong key={team}>{names[team]}</strong>
              </div>;
            })}
          </div>
          <div className="dialog-actions">
            <button type="button" className="quiet" onClick={() => sideDialog.current?.close()}>取消</button>
            <button type="button" className="primary" onClick={confirmSide}>确认选边</button>
          </div>
        </div>
      </dialog>}
      {!historyOpen && awaitingResult && <div className="series-result" id="game-result" role="group" aria-labelledby="series-result-title">
        <div><h2 id="series-result-title" tabIndex={-1}><Flag size={16} aria-hidden="true"/>登记本局胜方</h2>
          <p>登记比分后，若还有下一局，将自动打开选边。</p></div>
        <div className="series-winner-options">{sides.map(side => {
          const team = teamOnSide(series.blueTeam, side);
          return <button type="button" key={side} className={side} onClick={() => onFinish(team)}>{names[team]}获胜</button>;
        })}</div>
      </div>}
    <section id={historyId} aria-label="历史对局" hidden={!historyOpen}>
      {historyOpen && series.games.map((game, index) => {
        const number = series.peakOnly ? gameNumber : index + 1;
        const score = getScore({ ...series, games: series.games.slice(0, index + 1) });
        return <article className="recap-game" key={index} aria-label={`第 ${number} 局回顾`}>
          <ScoreHeader blueTeam={game.blueTeam} score={score} gameNumber={number} reviewing/>
          <RecapBoard game={game} gameNumber={number} heroes={heroes}/>
          <footer className="recap-result">
            <strong data-side={game.winner === game.blueTeam ? "blue" : "red"} role="status">
              <Trophy size={15} aria-hidden="true"/>{names[game.winner]}获胜
            </strong>
            <WinnerCorrection gameNumber={number} winner={game.winner} onCorrect={team => onCorrectWinner(index, team)}/>
          </footer>
        </article>;
      })}
    </section>
  </section>;
}
