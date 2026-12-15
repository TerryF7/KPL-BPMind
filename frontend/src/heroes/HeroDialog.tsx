import { useEffect, useId, useLayoutEffect, useRef } from "react";
import { BookOpen, ChevronLeft, ChevronRight, X } from "lucide-react";
import { officialHeroSource, type Hero } from "./catalog";
import { lightDismissHandlers, lightDismissProps } from "../ui/dialogDismiss";
import { HeroName } from "./HeroTile";
import { Portrait } from "./Portrait";
import "./hero-dialog.css";

type Props = {
  detail: Hero;
  onClose: () => void;
  entries?: readonly { hero: Hero }[];
  onBrowse: (hero: Hero) => void;
};

export function HeroDialog({ detail, onClose, entries, onBrowse }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const previousButton = useRef<HTMLButtonElement>(null);
  const nextButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const detailSource = officialHeroSource(detail);
  const match = detail.match;
  const lanes = detail.lanes ?? [];
  const index = entries?.findIndex(entry => entry.hero.id === detail.id) ?? -1;
  const canBrowse = entries && entries.length > 1 && index >= 0;
  const previous = entries?.[index - 1]?.hero;
  const next = entries?.[index + 1]?.hero;

  useEffect(() => { dialog.current?.showModal(); }, []);
  useLayoutEffect(() => { body.current?.scrollTo(0, 0); }, [detail.id]);

  return <dialog className="hero-dialog" ref={dialog} aria-labelledby={titleId} onClose={onClose}
    {...lightDismissProps} {...lightDismissHandlers()}
    onKeyDown={event => {
      if (!canBrowse || event.defaultPrevented || event.nativeEvent.isComposing || event.keyCode === 229 ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      const back = event.key === "ArrowLeft";
      const hero = back ? previous : next;
      if (!hero) return;
      // Keep focus visible when the new record scrolls the source link out of view.
      (back ? previousButton : nextButton).current?.focus({ preventScroll: true });
      onBrowse(hero);
    }}>
    <div className="dialog-body" ref={body}>
      <div className="dialog-head">
        <span className="detail-eyebrow"><BookOpen size={14} aria-hidden="true"/>英雄资料</span>
        <button type="button" className="icon-button" aria-label="关闭英雄资料" autoFocus
          onClick={() => dialog.current?.close()}><X size={18} aria-hidden="true"/></button>
      </div>
      <div className="detail-identity">
        <Portrait hero={detail} eager/>
        <div><h2 id={titleId}><HeroName name={detail.name}/></h2><p>{detail.title || detail.roles.join(" / ")}</p></div>
      </div>
      <dl className="detail-fields">
        <dt>官方 ID</dt><dd>{detail.id}</dd>
        <dt>职业</dt><dd>{detail.roles.join(" / ") || "官网未列明"}</dd>
        <dt>{detail.laneSource === "manual" ? "图鉴分路" : "官方分路"}</dt>
        <dd>{detail.catalogLanes?.join(" / ") || "官网未列明"}</dd>
        <dt>比赛分路</dt><dd>{match ? <>
          {lanes.length ? lanes.map(lane => <span className="match-lane" key={lane}>
            {lanes.length > 1 && <small>{match.counts[lane] === match.counts[lanes[0]] ? "主分路" : "次分路"}</small>}
            {lane} {match.counts[lane]} 局
          </span>) : "全年暂无出场记录"}
          <small className="lane-source">统计自{match.name}</small>
        </> : "比赛数据暂不可用"}</dd>
        {detail.releasedOn && <><dt>图鉴收录的上线日</dt><dd>{detail.releasedOn}</dd></>}
      </dl>
      {detail.scopeNote && <p className="scope-note">{detail.scopeNote}</p>}
      {detail.note && <p>{detail.note}</p>}
      {detailSource && <a className="source-link" href={detailSource} target="_blank" rel="noreferrer">查看官方来源 ↗</a>}
    </div>
    {canBrowse && <div className="detail-browse" role="group" aria-label="按筛选顺序查看英雄">
      {/* Keep focus on the button at either end so the opposite arrow still works. */}
      <button ref={previousButton} type="button" className="quiet" aria-label="上一名英雄" aria-keyshortcuts="ArrowLeft"
        aria-disabled={!previous} title={previous && `← ${previous.name}`} onClick={() => previous && onBrowse(previous)}>
        <ChevronLeft size={15} aria-hidden="true"/>上一名
      </button>
      <span role="status" aria-atomic="true">
        <span className="visually-hidden">{detail.name}，</span>{index + 1} / {entries.length}
      </span>
      <button ref={nextButton} type="button" className="quiet" aria-label="下一名英雄" aria-keyshortcuts="ArrowRight"
        aria-disabled={!next} title={next && `${next.name} →`} onClick={() => next && onBrowse(next)}>
        下一名<ChevronRight size={15} aria-hidden="true"/>
      </button>
    </div>}
  </dialog>;
}
