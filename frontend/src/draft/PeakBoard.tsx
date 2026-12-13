import { EyeOff, Flag, Lock, RotateCcw, Swords, X } from "lucide-react";
import { useContext } from "react";
import { SimulationTeams } from "../teams/TeamPicker";
import type { Hero } from "../heroes/catalog";
import type { Action } from "./bpRules";
import { Portrait } from "../heroes/Portrait";
import { peakLineupSize, type Series, type Side, type Team } from "./series";
import { SettingsSwitch } from "../ui/SettingsSwitch";
import "./peak.css";

type Props = {
  series: Pick<Series, "blueTeam" | "history">;
  heroes: Map<string, Hero>;
  pendingLineup?: readonly Hero[];
  revealLocked?: boolean;
  onToggleReveal?: (reveal: boolean) => void;
  onRemovePendingHero?: (heroId: string) => void;
  onReopenBlue?: () => void;
  recap?: boolean;
};

type SlotItem = { id: string; name: string; hero?: Hero };

const sideNames = { blue: "蓝方", red: "红方" };

function toSlotItem(action: Action, heroes: Map<string, Hero>): SlotItem {
  return { id: action.heroId, name: action.hero, hero: heroes.get(action.heroId) };
}

function Lineup({
  side,
  team,
  items,
  mode,
  mirrorIds,
  recap,
  onRemove,
  onReopen,
}: {
  side: Side;
  team: Team;
  items: readonly SlotItem[];
  mode: "picking" | "waiting" | "masked" | "revealed";
  mirrorIds: ReadonlySet<string>;
  recap: boolean;
  onRemove?: (heroId: string) => void;
  onReopen?: () => void;
}) {
  const { names } = useContext(SimulationTeams);
  const heading = `${sideNames[side]} · ${names[team]}`;
  const statusText = mode === "masked" ? "已盲锁 5 / 5"
    : mode === "waiting" ? "等待蓝方锁定"
    : mode === "revealed" && onReopen ? "已锁定 5 / 5"
    : `${items.length} / ${peakLineupSize}`;

  return <section className={`peak-lineup ${side} state-${mode}`} aria-label={heading}>
    <div className="peak-team">
      <h3><span className="peak-side-mark" aria-hidden="true" />{heading}</h3>
      <div className="peak-team-meta">
        {onReopen && <button type="button" className="text-button" onClick={onReopen}>
          <RotateCcw size={12} aria-hidden="true" />重选蓝方
        </button>}
        <span aria-label={`${heading}，${statusText}`}>{statusText}</span>
      </div>
    </div>
    <ol className="board-pick-slots" role="list" aria-label={`${heading}的五个选择位`}>
      {Array.from({ length: peakLineupSize }, (_, index) => {
        if (mode === "masked") {
          const maskedLabel = `第 ${index + 1} 位，已盲锁隐藏`;
          return <li key={index} aria-label={maskedLabel} title={maskedLabel}
            className="board-slot pick-slot peak-masked">
            <Lock size={15} aria-hidden="true" />
            <span className="peak-masked-text">已锁定</span>
            <span className="slot-number">{String(index + 1).padStart(2, "0")}</span>
          </li>;
        }
        const item = items[index];
        const active = mode === "picking" && items.length === index;
        const mirrored = mode === "revealed" && !!item && mirrorIds.has(item.id);
        const label = `第 ${index + 1} 位，${item ? `${item.name}${mirrored ? "（双方镜像）" : ""}` : active ? "待选择" : "空位"}`;
        return <li key={index} aria-label={label} title={label} aria-current={active ? "step" : undefined}
          className={`board-slot pick-slot${item ? " filled" : ""}${active ? " on-clock" : ""}${mirrored ? " mirrored" : ""}`}>
          {item ? (item.hero ? <Portrait hero={item.hero} eager={!recap} /> :
            <span className="portrait portrait-fallback" aria-hidden="true">{item.name.slice(0, 1)}</span>) :
            <span className="slot-placeholder" aria-hidden="true"><Swords size={19} /></span>}
          {active && <span className="slot-tag current" aria-hidden="true">当前</span>}
          {mirrored && <span className="peak-mirror-tag" aria-hidden="true">镜像</span>}
          {mode === "picking" && item && onRemove && <button type="button" className="peak-slot-remove"
            aria-label={`移除${item.name}`} onClick={() => onRemove(item.id)}>
            <X size={12} aria-hidden="true" />
          </button>}
          {!item && <span className="slot-number">{String(index + 1).padStart(2, "0")}</span>}
        </li>;
      })}
    </ol>
  </section>;
}

export function PeakBoard({
  series,
  heroes,
  pendingLineup = [],
  revealLocked = false,
  onToggleReveal,
  onRemovePendingHero,
  onReopenBlue,
  recap = false,
}: Props) {
  const bySide = {
    blue: series.history.filter(action => action.side === "blue" && action.kind === "pick"),
    red: series.history.filter(action => action.side === "red" && action.kind === "pick"),
  };
  const blueLocked = bySide.blue.length === peakLineupSize;
  const redLocked = bySide.red.length === peakLineupSize;
  const complete = blueLocked && redLocked;
  const activeSide: Side = blueLocked ? "red" : "blue";
  const teams = { blue: series.blueTeam, red: series.blueTeam === "A" ? "B" : "A" } as const;

  const blueItems: SlotItem[] = blueLocked
    ? bySide.blue.map(action => toSlotItem(action, heroes))
    : pendingLineup.map(hero => ({ id: hero.id, name: hero.name, hero }));
  const redItems: SlotItem[] = redLocked
    ? bySide.red.map(action => toSlotItem(action, heroes))
    : blueLocked
      ? pendingLineup.map(hero => ({ id: hero.id, name: hero.name, hero }))
      : [];

  const mirrorIds = complete
    ? new Set(bySide.blue.map(a => a.heroId).filter(id => bySide.red.some(b => b.heroId === id)))
    : new Set<string>();

  const blueMode = complete ? "revealed"
    : blueLocked ? (revealLocked ? "revealed" : "masked")
    : "picking";
  const redMode = complete ? "revealed"
    : blueLocked ? "picking"
    : "waiting";

  const status = complete
    ? (mirrorIds.size > 0 ? `双方阵容已揭晓 · ${mirrorIds.size} 处镜像` : "双方阵容已揭晓")
    : `${sideNames[activeSide]}直选 5 人中 · 已选 ${pendingLineup.length} / ${peakLineupSize}`;

  return <section className="broadcast-board peak-board" aria-label="巅峰对决阵容">
    <header className="panel-heading peak-head">
      <div className="peak-head-title">
        <h2>{complete ? <Flag size={17} aria-hidden="true" /> : <EyeOff size={17} aria-hidden="true" />}巅峰对决</h2>
        {!recap && <span className="meta-pill">{complete ? status : "全池盲选 · 可与对方重复"}</span>}
      </div>
      <div className="peak-head-actions">
        {!complete && !recap && <span className="peak-status" role="status" aria-atomic="true">{status}</span>}
        {!complete && !recap && onToggleReveal && (
          <SettingsSwitch label="显示已锁阵容" checked={revealLocked} onChange={onToggleReveal} />
        )}
      </div>
    </header>
    <div className="peak-lineups revealed">
      <Lineup
        side="blue"
        team={teams.blue}
        items={blueItems}
        mode={blueMode}
        mirrorIds={mirrorIds}
        recap={recap}
        onRemove={blueMode === "picking" ? onRemovePendingHero : undefined}
        onReopen={!complete && blueLocked && revealLocked ? onReopenBlue : undefined}
      />
      <Lineup
        side="red"
        team={teams.red}
        items={redItems}
        mode={redMode}
        mirrorIds={mirrorIds}
        recap={recap}
        onRemove={redMode === "picking" ? onRemovePendingHero : undefined}
      />
    </div>
    {!complete && !recap && <p className="peak-instruction">{
      !blueLocked
        ? "蓝方直接从下方全英雄池点选 5 名英雄并锁定；点击已选头像或槽位右上角可随时移除调整。"
        : revealLocked
          ? "已开启「显示已锁阵容」方便单人复盘。红方可自由选择全部英雄（允许与蓝方重复），锁定后完成本局。"
          : "蓝方 5 人已盲锁隐藏。红方直接从全英雄池点选 5 名英雄（可与蓝方重复），锁定后双方同屏揭晓。"
    }</p>}
  </section>;
}
