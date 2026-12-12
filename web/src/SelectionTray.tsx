import { Ban, Check, Grid2X2, LockKeyhole, X } from "lucide-react";
import type { Hero } from "./catalog";
import type { DraftTurn, Suggestion } from "./heroPoolModel";
import { Portrait } from "./Portrait";

type Props = {
  turn: DraftTurn | null;
  compact: boolean;
  picked: readonly Hero[];
  suggestions: ReadonlyMap<string, Suggestion>;
  onClear: () => void;
  onConfirm: () => void;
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

export function SelectionTray({ turn, compact, picked, suggestions, onClear, onConfirm }: Props) {
  const multiple = !!turn && turn.max > 1;
  const clearLabel = multiple ? "清空已选" : "取消选择";
  const single = picked.length === 1 && !turn?.peak ? picked[0] : undefined;
  const teamBadge = turn && <span className="tray-team">{compact ? turn.sideLabel : turn.teamLabel}</span>;
  const detail = single && [single.roles.join(" / "), single.lanes?.join(" / ")].filter(Boolean).join(" · ");
  const suggestion = single && suggestions.get(single.id);
  const reason = suggestion && <small className="selection-reason">
    <b>{turn?.kind === "ban" ? "推荐禁用" : "推荐选用"}</b> · {suggestion.reason}
  </small>;

  return <footer className="selection-tray" data-peak={turn?.peak || undefined}>
    <div className="selection-summary" aria-live="polite" aria-atomic="true">
      <div className="selection-choice">
        {single ? <Portrait hero={single} eager/> : picked.length > 0 ? <div className="peak-tray-avatars" aria-hidden="true">
          {picked.map(hero => <Portrait key={hero.id} hero={hero} eager/>)}
        </div> : <span className="selection-icon" aria-hidden="true"><Grid2X2 size={18}/></span>}
        <div className="selection-copy" role="group" aria-label="英雄选择摘要" tabIndex={picked.length ? 0 : undefined}>
          {single ? <>
            <strong className="choice-title">{single.name}{teamBadge}</strong>
            <small className="choice-detail">{detail}{multiple && !compact && "（可再点 1 名连选，或直接确认）"}</small>
            {compact && reason}
          </> : turn && picked.length > 0 ? <>
            <strong className="choice-title">
              {compact ? `已选 ${picked.length}/${turn.max}` : `已选 ${picked.length} / ${turn.max} 名`}{teamBadge}
            </strong>
            <small>{picked.map(hero => hero.name).join("、")}{picked.length < turn.min && `（还需 ${turn.min - picked.length} 名）`}</small>
          </> : turn ? <>
            <strong className="tray-turn">{turn.label}</strong>
            <small>{emptyPrompt(turn)}</small>
          </> : <span>本局 BP 已完成</span>}
        </div>
      </div>
      {!compact && reason && <div className="tray-recommendation" role="group" aria-label="推荐理由" tabIndex={0}>
        {reason}
      </div>}
    </div>
    {turn && <div className="selection-tray-actions">
      {picked.length > 0 && <button type="button" className="text-button clear-choice" aria-label={clearLabel} onClick={onClear}>
        {compact ? <X size={16} aria-hidden="true"/> : multiple ? "清空" : clearLabel}
      </button>}
      <button type="button" className="primary" disabled={picked.length < turn.min} onClick={onConfirm}>
        {confirmAction(turn, picked.length)}
      </button>
    </div>}
  </footer>;
}
