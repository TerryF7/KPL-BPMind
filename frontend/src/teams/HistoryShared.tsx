import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { lightDismissHandlers, lightDismissProps } from "../ui/dialogDismiss";
import { Portrait } from "../heroes/Portrait";
import type { Hero } from "../heroes/catalog";
import type { TeamIndex } from "./teamHistoryModel";

export type Directory = { index: TeamIndex; heroes: ReadonlyMap<string, Hero> };

export function Sheet({ title, close, children, wide }: {
  title: string; close: () => void; children: ReactNode; wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog ref={ref} className={wide ? "stats-sheet match-sheet" : "stats-sheet"} aria-labelledby={id}
    onClose={close} {...lightDismissProps} {...lightDismissHandlers()}>
    <div className="dialog-body">
      <header className="dialog-head">
        <h2 id={id}>{title}</h2>
        <button type="button" className="icon-button" aria-label="关闭" onClick={() => ref.current?.close()}><X size={18}/></button>
      </header>
      {children}
    </div>
  </dialog>;
}

export function TeamHero({ id, index, heroes }: Directory & { id: string }) {
  const hero = heroes.get(id);
  const name = index.heroes[id] || hero?.name || "未知英雄";
  return <span className="history-hero">
    {hero ? <Portrait hero={hero}/> : <span className="portrait portrait-fallback" aria-hidden="true">{name[0]}</span>}
    <span>{name}</span>
  </span>;
}
