import { memo } from "react";
import { Ban, Check } from "lucide-react";
import type { Hero } from "./catalog";
import type { DraftTurn, Suggestion, Usage } from "./heroPoolModel";
import { Portrait } from "./Portrait";

export function HeroName({ name }: { name: string }) {
  const paren = name.indexOf("(");
  if (paren <= 0) return name;
  return <>{name.slice(0, paren)}<wbr/><span className="hero-variant">{name.slice(paren)}</span></>;
}

type Props = {
  hero: Hero;
  mode: "browse" | "single" | "multiple";
  kind?: DraftTurn["kind"];
  reason: string | null;
  usage: Usage | null;
  selected: boolean;
  order?: number;
  full: boolean;
  suggestion?: Suggestion;
  onActivate: (hero: Hero) => void;
};

export const HeroTile = memo(function HeroTile({
  hero, mode, kind, reason, usage, selected, order, full, suggestion, onActivate,
}: Props) {
  const content = <>
    <Portrait hero={hero} eager/>
    <span className="tile-caption"><HeroName name={hero.name}/></span>
  </>;
  if (mode === "browse") {
    return <button type="button" className="hero-tile" aria-haspopup="dialog" aria-label={`查看${hero.name}资料`}
      onClick={() => onActivate(hero)}>{content}</button>;
  }

  const multiple = mode === "multiple";
  const locked = full && !selected;
  const disabled = !!reason || locked || !kind;
  const recommendation = kind === "ban" ? "推荐禁用" : "推荐选用";
  const description = usage?.detail ?? (suggestion && `AI ${recommendation}（第 ${suggestion.rank} 位）：${suggestion.reason}`);
  const label = reason ? `${hero.name}，${reason}` : order ? `${hero.name}，已选第 ${order} 位` : hero.name;
  const classes = ["hero-tile", reason && "unavailable", locked && "peak-full-muted",
    suggestion && "recommended", selected && "selected"].filter(Boolean).join(" ");

  return <label className={classes} title={description}>
    <input type={multiple ? "checkbox" : "radio"} name={multiple ? undefined : "bp-hero"}
      disabled={disabled} checked={selected} aria-label={label} aria-description={description}
      onClick={() => { if (!multiple && selected) onActivate(hero); }}
      onKeyDown={event => {
        if (!multiple && selected && event.key === " ") {
          event.preventDefault();
          onActivate(hero);
        }
      }}
      onChange={() => onActivate(hero)}/>
    {content}
    {suggestion && <span className="tile-recommendation" aria-hidden="true">
      {selected && (order ? <b>{order}</b> : kind === "ban" ? <Ban size={10}/> : <Check size={10}/>)}
      <span>{recommendation}</span>
    </span>}
    {reason && <span className="tile-state" aria-hidden="true">
      {usage ? <>{usage.label}<span>{usage.when}</span></> : reason === "己方已选其他形态" ? "形态冲突" : reason}
    </span>}
    {selected && !suggestion && (order
      ? <span className="tile-check tile-order" aria-hidden="true">{order}</span>
      : <span className="tile-check" aria-hidden="true">{kind === "ban" ? <Ban size={12}/> : <Check size={13}/>}</span>)}
  </label>;
});
