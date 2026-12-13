import { useContext } from "react";
import { Ban, ChevronDown, Clock3, Swords } from "lucide-react";
import { SimulationTeams, TeamLogo } from "../teams/TeamPicker";
import type { Hero } from "../heroes/catalog";
import { consecutiveTurnsAt, isHeroUsed, phaseNames, turns, type Action } from "./bpRules";
import { Portrait } from "../heroes/Portrait";
import { peakLineupConflict, otherTeam, type Team } from "./series";

type Side = Action["side"];
type Kind = Action["kind"];
type BoardProps = {
  history: readonly Action[];
  heroes: Map<string, Hero>;
  previews?: readonly Hero[];
  recapGame?: number;
};

const sides = ["blue", "red"] as const;
const sideNames = { blue: "蓝方", red: "红方" };
const kindNames = { ban: "禁用", pick: "选择" };
const slotTurns = turns.map((turn, index) => ({ ...turn, index }));

function TeamIdentity({ side, team, reviewing, action }: { side: Side; team: Team; reviewing: boolean; action?: string }) {
  const { names, clubs, choose } = useContext(SimulationTeams);
  const name = names[team];
  const identity = <>
    <span className="board-emblem">
      <TeamLogo club={clubs[team]} fallback={<svg viewBox="0 0 40 44" aria-hidden="true">
        <path fill="currentColor" d="M20 1 38 7v13c0 10-8 17-18 23C10 37 2 30 2 20V7Z"/>
        <path fill="white" d="m9 24 7-14h6l-7 14zm8 6 8-16h6l-8 16Z"/>
      </svg>}/>
    </span>
    <span className="team-name">
      <small>{sideNames[side]}{action && ` · ${action}`}</small>
      <strong className={clubs[team] ? "named-club" : undefined} title={name}>{name}</strong>
      {!reviewing && <ChevronDown size={14} aria-hidden="true"/>}
    </span>
  </>;
  const className = `board-identity ${side}`;
  return reviewing ? <div className={className}>{identity}</div>
    : <button type="button" className={className + " team-choose"} data-active={action ? "true" : undefined} aria-haspopup="dialog"
        aria-label={`选择${sideNames[side]}战队，当前${name}`} onClick={() => choose(team)}>{identity}</button>;
}

export function ScoreHeader({ blueTeam: blue, score, gameNumber, reviewing, turn }: {
  blueTeam: Team; score: Record<Team, number>; gameNumber: number; reviewing: boolean;
  turn?: { side: Side; actionLabel: string };
}) {
  const red = otherTeam(blue);
  const { names } = useContext(SimulationTeams);
  return <header className="broadcast-head">
    <TeamIdentity side="blue" team={blue} reviewing={reviewing} action={turn?.side === "blue" ? turn.actionLabel : undefined}/>
    <div className="board-score">
      <small className="series-game-number">第 {gameNumber} 局{reviewing && " · 回顾"}</small>
      <span className="visually-hidden" role="status" aria-label="系列赛比分" aria-atomic="true">蓝方 {names[blue]} {score[blue]} 比 {score[red]} 红方 {names[red]}</span>
      <span className="score-numbers" aria-hidden="true">
        <span className="blue">{score[blue]}</span><span className="score-colon">:</span><span className="red">{score[red]}</span>
      </span>
    </div>
    <TeamIdentity side="red" team={red} reviewing={reviewing} action={turn?.side === "red" ? turn.actionLabel : undefined}/>
  </header>;
}

function Slots({ side, kind, history, heroes, previews, consecutive, currentEnd, nextEnd, recap }: Pick<BoardProps, "history" | "heroes"> & {
  previews: readonly Hero[];
  consecutive: number;
  currentEnd: number;
  nextEnd: number;
  side: Side;
  kind: Kind;
  recap: boolean;
}) {
  const slots = slotTurns.filter(turn => turn.side === side && turn.kind === kind);
  return <ol className={`board-${kind}-slots`} role="list" aria-label={`${sideNames[side]}${kindNames[kind]}位`}>
    {slots.map(({ index }, position) => {
      const action = history[index];
      const previewOffset = !recap ? index - history.length : -1;
      const pendingHero = previewOffset >= 0 && previewOffset < previews.length ? previews[previewOffset] : undefined;
      const pending = !!pendingHero;
      const onClock = index >= history.length && index < currentEnd;
      const upNext = index >= currentEnd && index < nextEnd;
      const isFollowUp = index > currentEnd || (consecutive === 2 && index === history.length + 1);
      const hero = action ? heroes.get(action.heroId) : pendingHero;
      const name = action?.hero ?? hero?.name;
      const number = position + 1;
      const status = pending ? `${name}，待确认` : name ?? (onClock ? "当前手，待操作" : upNext ? (isFollowUp ? "即将连选" : "下一手，即将操作") : "空位");
      const label = `${sideNames[side]}${kindNames[kind]}位 ${number}，${status}`;
      const state = action ? "filled" : pending ? "preview" : "empty";
      const onClockTag = consecutive === 2 && index === history.length + 1 ? "可连选" : "当前";
      const nextTag = isFollowUp ? "连选" : "下一手";
      return <li key={index} className={`board-slot ${kind}-slot ${state}${onClock ? " on-clock" : ""}${upNext ? " up-next" : ""}`}
        aria-label={label} aria-current={index === history.length && !recap ? "step" : undefined} title={label}>
        {hero ? <Portrait hero={hero} eager={!recap} /> : name ? <span className="portrait portrait-fallback" aria-hidden="true">{name.slice(0, 1)}</span> : (
          <span className="slot-placeholder" aria-hidden="true">
            {kind === "ban" ? <Ban size={14} /> : <Swords size={19} />}
          </span>
        )}
        {!name && kind === "pick" && <span className="slot-number">{String(number).padStart(2, "0")}</span>}
        {name && kind === "pick" && <span className="slot-caption" aria-hidden="true">{name}</span>}
        {pending && (kind === "ban"
          ? <span className="ban-preview-mark" aria-hidden="true"><Clock3 size={10} /></span>
          : <span className="slot-pending" aria-hidden="true">
              {previews.length > 1 ? <><span className="slot-pending-prefix">待确认 </span>{previewOffset + 1}</> : "待确认"}
            </span>)}
        {!pending && onClock && kind === "pick" && <span className="slot-tag current" aria-hidden="true">{onClockTag}</span>}
        {!pending && upNext && kind === "pick" && <span className="slot-tag next" aria-hidden="true">{nextTag}</span>}
      </li>;
    })}
  </ol>;
}

export function BPBoard({ history, heroes, previews = [], recapGame }: BoardProps) {
  const recap = recapGame !== undefined;
  const current = recap ? undefined : turns[history.length];
  const consecutive = recap ? 0 : consecutiveTurnsAt(turns, history.length);
  const validPreviews: Hero[] = [];
  if (current) {
    for (const item of previews.slice(0, consecutive)) {
      const candidate = heroes.get(item.id);
      if (!candidate || candidate.scopeNote || isHeroUsed(history, candidate)) continue;
      if (peakLineupConflict(validPreviews, candidate) || validPreviews.some(h => h.id === candidate.id)) continue;
      validPreviews.push(candidate);
    }
  }
  const currentSlots = validPreviews.length > 0 ? consecutive : Math.min(consecutive, 1);
  const currentEnd = history.length + currentSlots;
  const nextEnd = currentEnd + (recap ? 0 : consecutiveTurnsAt(turns, currentEnd));
  return <section className="broadcast-board" aria-label={recap ? `第 ${recapGame} 局 BP 回顾` : "BP 对阵栏"}>
    {!recap && <span className="visually-hidden" role="status">{current
      ? `第 ${history.length + 1} 手，${sideNames[current.side]}，${phaseNames[current.phase]}`
      : "BP 已完成"}</span>}
    <div className="board-wings">
      {sides.map(side => <section key={side} className={`board-wing ${side}`} aria-label={`${sideNames[side]}禁选`}>
        <div className="ban-row">
          <span className="ban-label" aria-hidden="true">BAN</span>
          <Slots side={side} kind="ban" history={history} heroes={heroes} previews={validPreviews} consecutive={consecutive}
            currentEnd={currentEnd} nextEnd={nextEnd} recap={recap} />
        </div>
        <Slots side={side} kind="pick" history={history} heroes={heroes} previews={validPreviews} consecutive={consecutive}
          currentEnd={currentEnd} nextEnd={nextEnd} recap={recap} />
      </section>)}
    </div>
  </section>;
}
