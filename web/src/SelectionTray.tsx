import { ArrowRight, Grid2X2, X } from "lucide-react";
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

function confirmLabel(turn: DraftTurn, count: number, compact: boolean) {
  if (turn.peak) {
    const suffix = compact ? "visually-hidden" : undefined;
    return turn.side === "blue"
      ? <span>锁定蓝方<span className={suffix}> {turn.max} 人阵容</span></span>
      : <span>锁定红方并揭晓<span className={suffix}>双方</span></span>;
  }
  if (count > 1) return `确认连选 ${count} 名`;
  return turn.kind === "ban" ? "确认禁用" : "确认选择";
}

function emptyPrompt(turn: DraftTurn) {
  if (turn.peak) return "可与对方重复";
  return turn.max > 1 ? `选择 ${turn.min}–${turn.max} 名英雄` : "请选择本手英雄";
}

export function SelectionTray({ turn, compact, picked, suggestions, onClear, onConfirm }: Props) {
  const multiple = !!turn && turn.max > 1;
  const clearLabel = multiple ? "清空已选" : "取消选择";
  const single = picked.length === 1 && !turn?.peak ? picked[0] : undefined;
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
            <strong>{single.name}</strong>
            <small className="choice-detail">{detail}{multiple && !compact && "（可再点 1 名连选，或直接确认）"}</small>
            {compact && reason}
          </> : turn && picked.length > 0 ? <>
            <strong>已选 {picked.length} / {turn.max} 名</strong>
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
        {confirmLabel(turn, picked.length, compact)}<ArrowRight size={15} aria-hidden="true"/>
      </button>
    </div>}
  </footer>;
}
