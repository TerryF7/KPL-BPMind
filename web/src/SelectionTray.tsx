import { useRef, type MouseEventHandler } from "react";
import { Ban, Check, Grid2X2, LockKeyhole, X } from "lucide-react";
import type { Hero } from "./catalog";
import type { DraftTurn, Suggestion } from "./heroPoolModel";
import { HeroName } from "./HeroTile";
import { Portrait } from "./Portrait";

type Props = {
  turn: DraftTurn | null;
  compact: boolean;
  picked: readonly Hero[];
  suggestions: ReadonlyMap<string, Suggestion>;
  onClear: MouseEventHandler<HTMLButtonElement>;
  onRemove: (hero: Hero) => void;
  onConfirm: MouseEventHandler<HTMLButtonElement>;
};

function confirmAction(turn: DraftTurn, count: number) {
  if (turn.peak) return <><LockKeyhole size={15} aria-hidden="true"/>{turn.side === "blue" ? "锁定阵容" : "锁定并揭晓"}</>;
  if (turn.kind === "ban") return <><Ban size={15} aria-hidden="true"/>确认禁用</>;
  return <><Check size={16} aria-hidden="true"/>{count > 1 ? `确认连选 ${count} 名` : "确认选用"}</>;
}

function emptyPrompt(turn: DraftTurn) {
  if (turn.peak) return "可与对方重复";
  return turn.max > 1 ? `选择 ${turn.min}–${turn.max} 名英雄` : "请选择本手英雄";
}

export function SelectionTray({ turn, compact, picked, suggestions, onClear, onRemove, onConfirm }: Props) {
  const summary = useRef<HTMLDivElement>(null);
  const multiple = !!turn && turn.max > 1;
  const clearLabel = multiple ? "清空已选" : "取消选择";
  const single = picked.length === 1 && !turn?.peak ? picked[0] : undefined;
  const pair = picked.length === 2 && !turn?.peak;
  const teamBadge = turn && <span className="tray-team">{compact ? turn.sideLabel : turn.teamLabel}</span>;
  const detail = single && [single.roles.join(" / "), single.lanes?.join(" / ")].filter(Boolean).join(" · ");
  const suggestion = single && suggestions.get(single.id);
  const reason = suggestion && <small className="selection-reason">
    <b>{turn?.kind === "ban" ? "推荐禁用" : "推荐选用"}</b> · {suggestion.reason}
  </small>;

  const clear = picked.length > 0 && <button type="button" className="text-button clear-choice" aria-label={clearLabel} onClick={onClear}>
    {compact && !pair ? <X size={16} aria-hidden="true"/> : multiple ? "清空" : clearLabel}
  </button>;

  return <footer className="selection-tray" data-peak={turn?.peak || undefined} data-pair={pair || undefined}>
    <div className="selection-summary" aria-live="polite" aria-atomic="true">
      <div className="selection-choice">
        {!pair && (single ? <Portrait hero={single} eager/> : picked.length > 0 ? <div className="peak-tray-avatars" aria-hidden="true">
          {picked.map(hero => <Portrait key={hero.id} hero={hero} eager/>)}
        </div> : <span className="selection-icon" aria-hidden="true"><Grid2X2 size={18}/></span>)}
        <div ref={summary} className="selection-copy" role="group" aria-label="英雄选择摘要" tabIndex={picked.length && !pair ? 0 : undefined}>
          {single ? <>
            <strong className="choice-title"><span><HeroName name={single.name}/></span>{teamBadge}
              {multiple && !compact && !reason && <span className="choice-meta">{detail}</span>}
            </strong>
            {multiple
              ? <small className="choice-progress">已选 1/2 · 可再选 1 名{!compact && "，或直接确认"}</small>
              : <small className="choice-detail">{detail}</small>}
            {compact && reason}
          </> : pair ? <>
            {!compact && <strong className="choice-title">{teamBadge}已选 2/2</strong>}
            <div className="pair-picks">
              {picked.map((hero, index) => <button type="button" key={hero.id} aria-label={`移除${hero.name}`}
                aria-description={`已选第 ${index + 1} 位`}
                onClick={event => {
                  onRemove(hero);
                  if (event.detail === 0) requestAnimationFrame(() => summary.current?.focus({ preventScroll: true }));
                }}>
                <span className="pair-order" aria-hidden="true">{index + 1}</span>
                <span><HeroName name={hero.name}/></span>
                <X size={14} aria-hidden="true"/>
              </button>)}
            </div>
          </> : turn && picked.length > 0 ? <>
            <strong className="choice-title">
              {compact ? `已选 ${picked.length}/${turn.max}` : `已选 ${picked.length} / ${turn.max} 名`}{teamBadge}
            </strong>
            <small>{picked.map(hero => hero.name).join("、")}{picked.length < turn.min && `（还需 ${turn.min - picked.length} 名）`}</small>
          </> : turn ? <>
            <strong className="tray-turn" title={turn.label}>{compact ? turn.compactLabel : turn.label}</strong>
            <small>
              <span className={multiple ? undefined : "tray-prompt"}>{emptyPrompt(turn)}</span>
              <span className="tray-next">{turn.nextLabel}</span>
            </small>
          </> : <span>本局 BP 已完成</span>}
        </div>
      </div>
      {!compact && reason && <div className="tray-recommendation" role="group" aria-label="推荐理由" tabIndex={0}>
        {reason}
      </div>}
    </div>
    {turn && <div className="selection-tray-actions">
      {compact && pair && teamBadge}
      {clear}
      <button type="button" className="primary" disabled={picked.length < turn.min} onClick={onConfirm}>
        {confirmAction(turn, picked.length)}
      </button>
    </div>}
  </footer>;
}
