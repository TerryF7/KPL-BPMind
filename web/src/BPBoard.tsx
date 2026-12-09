import { Ban, Shield, Swords } from "lucide-react";
import type { Hero } from "./catalog";
import { isHeroUsed, phaseNames, turns, type Action } from "./bpRules";
import { Portrait } from "./HeroPool";
import { peakLineupConflict, teamOnSide, type Team } from "./series";

type Side = Action["side"];
type Kind = Action["kind"];
type BoardProps = {
  history: readonly Action[];
  heroes: Map<string, Hero>;
  blueTeam: Team;
  previews?: readonly Hero[];
  recapGame?: number;
};

const sides = ["blue", "red"] as const;
const sideNames = { blue: "蓝方", red: "红方" };
const kindNames = { ban: "禁用", pick: "选择" };
const actionWord = { ban: "禁用", pick: "选用" };
const slotTurns = turns.map((turn, index) => ({ ...turn, index }));
const phaseGroups = phaseNames.map((name, phase) => {
  const steps = slotTurns.filter(turn => turn.phase === phase);
  return { name, phase, kind: steps[0].kind, steps };
});

function TeamIdentity({ side, team }: { side: Side; team: Team }) {
  return <div className={`board-identity ${side}`}>
    <span className="board-emblem" aria-hidden="true"><Shield size={20} /></span>
    <strong>{sideNames[side]} · {team} 队</strong>
  </div>;
}

function Slots({ side, kind, history, heroes, previews, consecutive, recap }: Pick<BoardProps, "history" | "heroes"> & {
  previews: readonly Hero[];
  consecutive: number;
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
      const onClock = !recap && (
        index === history.length ||
        (consecutive === 2 && index === history.length + 1 && previews.length >= 1)
      );
      const upNext = !recap && !onClock && index === history.length + 1;
      const hero = action ? heroes.get(action.heroId) : pendingHero;
      const name = action?.hero ?? hero?.name;
      const number = position + 1;
      const status = pending ? `${name}，待确认` : name ?? (onClock ? "当前手，待操作" : upNext ? "下一手，即将操作" : "空位");
      const label = `${sideNames[side]}${kindNames[kind]}位 ${number}，${status}`;
      const state = action ? "filled" : pending ? "preview" : "empty";
      const onClockTag = consecutive === 2 && index === history.length + 1 ? "可连选" : "当前";
      const nextTag = consecutive === 2 && index === history.length + 1 ? "连选" : "下一手";
      return <li key={index} className={`board-slot ${kind}-slot ${state}${onClock ? " on-clock" : ""}${upNext ? " up-next" : ""}`}
        aria-label={label} aria-current={index === history.length && !recap ? "step" : undefined} title={label}>
        {hero ? <Portrait hero={hero} eager={!recap} /> : name ? <span className="portrait portrait-fallback" aria-hidden="true">{name.slice(0, 1)}</span> : (
          <span className="slot-placeholder" aria-hidden="true">
            {kind === "ban" ? <Ban size={14} /> : <Swords size={19} />}
          </span>
        )}
        {!name && kind === "pick" && <span className="slot-number">{String(number).padStart(2, "0")}</span>}
        {pending && <span className="slot-pending">
          {previews.length > 1 ? <><span className="slot-pending-prefix">待确认 </span>{previewOffset + 1}</> : "待确认"}
        </span>}
        {!pending && onClock && kind === "pick" && <span className="slot-tag current" aria-hidden="true">{onClockTag}</span>}
        {!pending && upNext && kind === "pick" && <span className="slot-tag next" aria-hidden="true">{nextTag}</span>}
      </li>;
    })}
  </ol>;
}

export function BPBoard({ history, heroes, blueTeam, previews = [], recapGame }: BoardProps) {
  const recap = recapGame !== undefined;
  const current = recap ? undefined : turns[history.length];
  const upcoming = recap ? undefined : turns[history.length + 1];
  const consecutive = !recap && current
    ? (upcoming && upcoming.side === current.side && upcoming.kind === current.kind && upcoming.phase === current.phase ? 2 : 1)
    : 0;
  const validPreviews: Hero[] = [];
  if (current) {
    for (const item of previews.slice(0, consecutive)) {
      const candidate = heroes.get(item.id);
      if (!candidate || candidate.scopeNote || isHeroUsed(history, candidate)) continue;
      if (peakLineupConflict(validPreviews, candidate) || validPreviews.some(h => h.id === candidate.id)) continue;
      validPreviews.push(candidate);
    }
  }
  const currentNumber = Math.min(history.length + 1, turns.length);
  return <section className="broadcast-board" aria-label={recap ? `第 ${recapGame} 局 BP 回顾` : "BP 对阵栏"}>
    {!recap && <header className="broadcast-head">
      <TeamIdentity side="blue" team={blueTeam} />
      <div className="board-center" data-side={current?.side} data-kind={current?.kind} aria-live="polite" aria-atomic="true">
        <strong>{current ? `${sideNames[current.side]} · ${phaseNames[current.phase]}` : "BP 已完成"}</strong>
        <div className="board-turn-meta">
          <small>{current
            ? consecutive === 2
              ? `第 ${String(currentNumber).padStart(2, "0")}–${String(currentNumber + 1).padStart(2, "0")} / ${turns.length} 手`
              : `第 ${String(currentNumber).padStart(2, "0")} / ${turns.length} 手`
            : `${turns.length} / ${turns.length} 手`}</small>
          {consecutive === 2 && current ? <span className={`board-next-cue ${current.kind}`}>本轮 2 连选</span>
            : upcoming ? <span className={`board-next-cue ${upcoming.kind}`}>
                下一手 {sideNames[upcoming.side]}{actionWord[upcoming.kind]}
              </span> : current ? <span className="board-next-cue final">本局最后一手</span> : null}
        </div>
      </div>
      <TeamIdentity side="red" team={teamOnSide(blueTeam, "red")} />
    </header>}
    <div className="board-wings">
      {sides.map(side => <section key={side} className={`board-wing ${side}`} aria-label={`${sideNames[side]}禁选`}>
        {recap && <TeamIdentity side={side} team={teamOnSide(blueTeam, side)} />}
        <div className="ban-row">
          <span className="ban-label" aria-hidden="true">BAN</span>
          <Slots side={side} kind="ban" history={history} heroes={heroes} previews={validPreviews} consecutive={consecutive} recap={recap} />
        </div>
        <Slots side={side} kind="pick" history={history} heroes={heroes} previews={validPreviews} consecutive={consecutive} recap={recap} />
      </section>)}
    </div>
    {!recap && <div className="board-order" aria-label="禁选顺序">
      <ol className="order-list" role="list">{phaseGroups.map(({ name, phase, kind, steps }) => {
        const completed = history.filter(a => a.phase === phase).length;
        const active = current?.phase === phase;
        const nextPhase = !active && upcoming?.phase === phase;
        return <li key={name} className={`order-phase ${kind}${active ? " active" : ""}${nextPhase ? " next-phase" : ""}`}>
          <div className="order-title">
            <strong><span className={`order-kind-dot ${kind}`} aria-hidden="true" />{name}</strong>
            <span>{completed} / {steps.length}</span>
          </div>
          <div className="order-sides">{steps.map(step => {
            const played = step.index < history.length;
            const isCurrent = step.index === history.length;
            const isNext = step.index === history.length + 1;
            const stepTitle = `${isCurrent ? "当前手：" : isNext ? "下一手：" : ""}${sideNames[step.side]}${actionWord[step.kind]}`;
            return <span key={step.index}
              className={`order-step ${step.side} ${step.kind}${played ? " played" : ""}${isCurrent ? " current" : ""}${isNext ? " up-next" : ""}`}
              aria-current={isCurrent ? "step" : undefined} title={stepTitle}>
              {sideNames[step.side][0]}</span>;
          })}</div>
        </li>;
      })}</ol>
    </div>}
  </section>;
}
