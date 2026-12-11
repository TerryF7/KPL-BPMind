import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { ArrowRight, Ban, BookOpen, Check, ChevronLeft, ChevronRight, Grid2X2, Search, Undo2, X } from "lucide-react";
import { officialHeroSource, snapshotDate, type Catalog, type Hero } from "./catalog";
import { lightDismissHandlers, lightDismissProps } from "./dialogDismiss";
import type { Action } from "./bpRules";
import type { Recommendation } from "./bpAnalysis";
import { useCompactLayout } from "./useCompactLayout";
import "./bp-insights.css";

export function Portrait({ hero, className = "", eager = false }: { hero: Hero; className?: string; eager?: boolean }) {
  const [failed, setFailed] = useState("");
  return failed === hero.avatar
    ? <span aria-hidden="true" className={`portrait portrait-fallback ${className}`}>{hero.name.slice(0, 1)}</span>
    : <img className={`portrait ${className}`} src={hero.avatar} alt="" width={72} height={72}
        loading={eager ? "eager" : "lazy"} decoding="async" referrerPolicy="no-referrer"
        onError={() => setFailed(hero.avatar)} />;
}

type MultiSelectConfig = {
  picked: readonly Hero[];
  min?: number;
  max: number;
  onToggle: (hero: Hero) => void;
  onClear: () => void;
  onConfirmLineup: () => void;
  confirmLabel: string;
  sideLabel: string;
  emptyPrompt?: string;
  keepUndo?: boolean;
};

type Props = {
  catalog: Catalog;
  recommendations?: readonly Recommendation[];
  recommendationsPending?: boolean;
  browse?: boolean;
  unavailable?: (hero: Hero) => string | null;
  actionKind?: Action["kind"];
  actionSide?: Action["side"];
  actionLabel?: string;
  turnLabel?: string;
  onConfirm?: (hero: Hero) => void;
  onUndo?: () => void;
  selected?: Hero | null;
  onSelect?: (hero: Hero | null) => void;
  multiSelect?: MultiSelectConfig;
};
const roles = ["坦克", "战士", "刺客", "法师", "射手", "辅助"];
const lanes = ["对抗路", "打野", "中路", "发育路", "游走"];
const targetPageSize = 40;
const compactUnavailableLabels = new Map([
  ["对手用过不用禁", "对手用过"],
  ["己方用过，不可选", "己方用过"],
  ["己方已选其他形态", "形态冲突"],
]);

function renderHeroName(name: string) {
  const paren = name.indexOf("(");
  if (paren <= 0) return name;
  return <>{name.slice(0, paren)}<wbr/><span className="tile-name-suffix">{name.slice(paren)}</span></>;
}

export function HeroPool({catalog, browse = false, recommendations = [], recommendationsPending = false, unavailable, actionKind, actionSide, actionLabel, turnLabel, onConfirm, onUndo, selected, onSelect, multiSelect}: Props) {
  const compact = useCompactLayout();
  const searchId = useId();
  const [query, setQuery] = useState("");
  const [role, setRole] = useState("全部");
  const [lane, setLane] = useState("");
  const [pageOffset, setPageOffset] = useState(0);
  const [pageTurn, setPageTurn] = useState<{ dir: "next" | "prev"; step: number } | null>(null);
  const [pageSize, setPageSize] = useState(targetPageSize);
  const [detail, setDetail] = useState<Hero | null>(null);
  const detailSource = detail && officialHeroSource(detail);
  const dialog = useRef<HTMLDialogElement>(null);
  const grid = useRef<HTMLDivElement>(null);
  const searchBox = useRef<HTMLInputElement>(null);
  const pool = browse ? catalog.heroes : catalog.heroes.filter(h => !h.scopeNote);
  const term = query.normalize("NFKC").trim().toLowerCase();
  const entries = pool.map(hero => ({ hero, reason: browse ? null : unavailable?.(hero) }));
  const canAct = !browse && (!!actionLabel || !!multiSelect);
  const ranked = canAct
    ? recommendations.filter(item => entries.some(({ hero, reason }) => hero.id === item.heroId && !reason)) : [];
  const suggestions = new Map(ranked.map((item, index) => [item.heroId, { rank: index + 1, reason: item.reason }]));
  const matches = entries.filter(({ hero }) => (role === "全部" || hero.roles.includes(role)) &&
    (!lane || hero.lanes?.includes(lane)) &&
    [hero.name, hero.pinyin, hero.title, hero.id].some(value => value?.normalize("NFKC").toLowerCase().includes(term)));
  const rank = (id: string) => suggestions.get(id)?.rank ?? ranked.length + 1;
  const ordered = matches.sort((a, b) => Number(!!a.reason) - Number(!!b.reason) || rank(a.hero.id) - rank(b.hero.id));
  const hasMatches = matches.length > 0;
  const pages = Math.max(1, Math.ceil(matches.length / pageSize));
  const pickedOrder = multiSelect ? new Map(multiSelect.picked.map((hero, index) => [hero.id, index + 1])) : null;
  const minRequired = multiSelect ? (multiSelect.min ?? multiSelect.max) : 0;
  const multiFull = !!multiSelect && multiSelect.picked.length >= multiSelect.max;
  const page = Math.min(Math.floor(pageOffset / pageSize), pages - 1);
  const start = page * pageSize;
  const slice = ordered.slice(start, start + pageSize);
  const choice = canAct && !multiSelect && selected
    ? entries.find(({ hero, reason }) => hero.id === selected.id && !reason)?.hero : undefined;
  const picked = multiSelect ? multiSelect.picked : choice ? [choice] : [];
  const single = picked.length === 1 && (!multiSelect || minRequired < multiSelect.max) ? picked[0] : undefined;
  const singleSuggestion = single && suggestions.get(single.id);
  const choiceDetail = single && [single.roles.join(" / "), single.lanes?.join(" / ")].filter(Boolean).join(" · ");
  const recommendActionText = actionKind === "ban" ? "推荐禁用" : "推荐选用";
  const reason = singleSuggestion && <small className="selection-reason">
    <b>{recommendActionText}</b> · {singleSuggestion.reason}
  </small>;

  useLayoutEffect(() => {
    const element = grid.current;
    if (!element) return;
    const workspace = browse ? element.closest(".workspace") : null;
    const footer = browse ? document.querySelector(".site-footer") : null;
    const measurePage = () => {
      const style = getComputedStyle(element);
      // The resolved auto-fill template lists a length for each column, including empty tracks.
      const columns = style.gridTemplateColumns.trim().split(/\s+/).length;
      let rows = Math.ceil(targetPageSize / columns);
      const card = workspace && element.firstElementChild;
      if (workspace && card) {
        const cardRect = card.getBoundingClientRect();
        const gap = Number.parseFloat(style.rowGap);
        if (cardRect.width > 0) {
          const gridBottom = element.getBoundingClientRect().bottom;
          const spaceBelow = Number.parseFloat(style.paddingBottom)
            + (workspace.getBoundingClientRect().bottom - gridBottom)
            + (footer?.getBoundingClientRect().height ?? 0);
          // Measure from the top of the page so scrolling does not change pagination.
          const available = document.documentElement.clientHeight - cardRect.top - window.scrollY - spaceBelow;
          rows = Math.max(rows, Math.floor((available + gap) / (cardRect.width + gap)));
        }
      }
      setPageSize(columns * rows);
    };
    measurePage();
    const observer = new ResizeObserver(measurePage);
    observer.observe(element);
    if (footer) observer.observe(footer);
    if (browse) window.addEventListener("resize", measurePage);
    return () => {
      observer.disconnect();
      if (browse) window.removeEventListener("resize", measurePage);
    };
  }, [browse, hasMatches]);

  useEffect(() => { if (detail) dialog.current?.showModal(); }, [detail]);
  function changePage(n: number, dir?: "next" | "prev") {
    setPageOffset(n * pageSize);
    setPageTurn(dir ? prev => ({ dir, step: (prev?.step ?? 0) + 1 }) : null);
  }
  const pageAnim = pageTurn ? `${pageTurn.dir}-${pageTurn.step % 2}` : undefined;
  function confirm() {
    if (!choice || !onConfirm) return;
    onConfirm(choice);
  }
  const pagination = <div className="pagination" role="group" aria-label="英雄分页">
    {!browse && <span className="pagination-range" aria-live="polite">
      {hasMatches ? `${start + 1}–${start + slice.length} / ${matches.length}` : "0 个结果"}</span>}
    <div>
      <button type="button" aria-label="上一页" disabled={!page} onClick={() => changePage(page - 1, "prev")}><ChevronLeft size={15} aria-hidden="true"/></button>
      <span className="pagination-current" data-page-anim={pageAnim} aria-live={browse ? "polite" : undefined}>{page + 1} / {pages}</span>
      <button type="button" aria-label="下一页" disabled={page + 1 >= pages} onClick={() => changePage(page + 1, "next")}><ChevronRight size={15} aria-hidden="true"/></button>
    </div>
  </div>;
  const pageActions = <div className="pool-page-actions">
    {!browse && (multiSelect && !multiSelect.keepUndo ? <button type="button" className="text-button" disabled={!multiSelect.picked.length} onClick={multiSelect.onClear}><Undo2 size={14} aria-hidden="true"/>清空已选</button>
      : <button type="button" className="text-button pool-undo" disabled={!onUndo} onClick={onUndo}><Undo2 size={14} aria-hidden="true"/><span>撤销上一手</span></button>)}
    {pagination}
  </div>;
  return <section className="panel hero-pool" data-action={browse ? undefined : actionKind} data-side={browse ? undefined : actionSide} aria-label={browse ? "官方英雄图鉴" : "英雄池"}>
    <header className="panel-heading">
      <div className="pool-heading-info">
        <h2><Grid2X2 size={18} aria-hidden="true"/>{browse ? "官方英雄图鉴" : "英雄池"}<span className="pool-count">{pool.length}</span></h2>
        {browse ? <span className="pool-source" title={`本地采集：${snapshotDate(catalog.fetchedAt)}`}>
          {snapshotDate(catalog.sourceUpdatedAt || catalog.fetchedAt)}</span>
          : turnLabel && <span className="pool-turn">{turnLabel}</span>}
        {canAct && <span role="status" className={recommendationsPending ? "recommendation-status" : "visually-hidden"}>
          {recommendationsPending ? <><span className="analysis-wait" aria-hidden="true"/>AI 推荐中</>
            : ranked.length > 0 && "本手推荐已就绪"}
        </span>}
      </div>
      {!compact && pageActions}
    </header>
    <div className="pool-controls">
      <div className="hero-search field-surface">
        <Search size={16} aria-hidden="true"/>
        <label htmlFor={searchId} className="visually-hidden">搜索英雄</label>
        <input id={searchId} ref={searchBox} placeholder="搜索英雄名称或拼音" value={query}
          type="search" onChange={e => { setQuery(e.target.value); changePage(0); }}/>
        <button type="button" className="icon-button search-clear" data-visible={query ? "true" : "false"}
          tabIndex={query ? 0 : -1} aria-hidden={!query} aria-label="清空搜索"
          onClick={() => { setQuery(""); changePage(0); searchBox.current?.focus(); }}><X size={14} aria-hidden="true"/></button>
      </div>
      <select className="branded-select pool-filter" aria-label="分路筛选" value={lane}
        data-filtered={lane !== "" || undefined}
        onChange={event => { setLane(event.target.value); changePage(0); }}>
        <option value="">全部分路</option>
        {lanes.map(name => <option key={name} value={name}>{name}</option>)}
      </select>
      <select className="branded-select pool-filter" aria-label="职业筛选" value={role}
        data-filtered={role !== "全部" || undefined}
        onChange={event => { setRole(event.target.value); changePage(0); }}>
        <option value="全部">全部职业</option>
        {roles.map(name => <option key={name} value={name}>{name}</option>)}
      </select>
    </div>
    {compact && pageActions}
    <div className="pool-body">
    {hasMatches ? <div ref={grid} className={`hero-grid ${browse ? "catalog-grid" : "bp-grid"}`} data-page-anim={pageAnim} role={browse || multiSelect ? "group" : "radiogroup"} aria-label={browse ? "查看英雄资料" : multiSelect ? `为${multiSelect.sideLabel}选择 ${multiSelect.max} 名英雄` : "选择本手英雄"}>
      {slice.map(({ hero: h, reason }) => {
        const used = !!reason;
        const pickOrder = pickedOrder?.get(h.id);
        const isSelected = multiSelect ? pickOrder !== undefined : !browse && choice?.id === h.id;
        const lockedFull = multiFull && !isSelected;
        const tileDisabled = used || lockedFull || (!multiSelect && !actionLabel);
        const suggestion = suggestions.get(h.id);
        const recommendationLabel = suggestion && `AI ${recommendActionText}（第 ${suggestion.rank} 位）：${suggestion.reason}`;
        const content = <><Portrait hero={h} eager/><span className="tile-caption">{renderHeroName(h.name)}</span>
          {suggestion && <span className="tile-recommendation" aria-hidden="true">
            {isSelected && (pickOrder !== undefined ? <b>{pickOrder}</b> : (actionKind === "ban" ? <Ban size={10}/> : <Check size={10}/>))}
            <span>{recommendActionText}</span>
          </span>}
          {reason && <span className="tile-state" aria-hidden="true">
            {compactUnavailableLabels.get(reason) ?? reason}
          </span>}
          {isSelected && !suggestion && (pickOrder !== undefined
            ? <span className="tile-check tile-order" aria-hidden="true">{pickOrder}</span>
            : <span className="tile-check" aria-hidden="true">
                {actionKind === "ban" ? <Ban size={12}/> : <Check size={13}/>}
              </span>)}</>;
        return browse ? <button type="button" key={h.id} className="hero-tile" aria-label={`查看${h.name}资料`} onClick={() => setDetail(h)}>{content}</button>
          : <label key={h.id} className={`hero-tile ${used ? "unavailable" : ""} ${lockedFull ? "peak-full-muted" : ""} ${suggestion ? "recommended" : ""} ${isSelected ? "selected" : ""}`} title={recommendationLabel}>
              <input type={multiSelect ? "checkbox" : "radio"} name={multiSelect ? undefined : "bp-hero"} disabled={tileDisabled} checked={isSelected}
                aria-label={reason ? `${h.name}，${reason}` : pickOrder !== undefined ? `${h.name}，已选第 ${pickOrder} 位` : h.name}
                aria-description={recommendationLabel}
                onClick={() => { if (!multiSelect && isSelected && !tileDisabled) onSelect?.(null); }}
                onKeyDown={e => { if (!multiSelect && isSelected && !tileDisabled && e.key === " ") { e.preventDefault(); onSelect?.(null); } }}
                onChange={() => multiSelect ? multiSelect.onToggle(h) : onSelect?.(h)}/>{content}</label>;
      })}
    </div> : <div className="no-matches"><Search size={22} aria-hidden="true"/><strong>没有匹配的英雄</strong><button type="button" className="text-button"
      onClick={() => { setRole("全部"); setLane(""); setQuery(""); changePage(0); searchBox.current?.focus(); }}>清除筛选</button></div>}
    </div>
    {!browse && <footer className="selection-tray">
      <div className="selection-summary" aria-live="polite" aria-atomic="true">
        <div className="selection-choice">
          {single ? <Portrait hero={single} eager/> : picked.length > 0 ? <div className="peak-tray-avatars" aria-hidden="true">
            {picked.map(hero => <Portrait key={hero.id} hero={hero} eager/>)}
          </div> : <span className="selection-icon" aria-hidden="true"><Grid2X2 size={18}/></span>}
          <div className="selection-copy" role="group" aria-label="英雄选择摘要"
            tabIndex={picked.length > 0 ? 0 : undefined}>
            {single ? <>
              <strong>{single.name}</strong>
              <small className="choice-detail">{choiceDetail}
                {multiSelect && !compact && "（可再点 1 名连选，或直接确认）"}</small>
              {compact && reason}
            </> : multiSelect && picked.length > 0 ? <>
              <strong>已选 {picked.length} / {multiSelect.max} 名</strong>
              <small>{picked.map(h => h.name).join("、")}{picked.length < minRequired && `（还需 ${minRequired - picked.length} 名）`}</small>
            </> : <span>{multiSelect ? multiSelect.emptyPrompt ?? `请选择 ${multiSelect.max} 名英雄（允许与对方重复）`
              : actionLabel ? "请选择本手英雄" : "本局 BP 已完成"}</span>}
          </div>
        </div>
        {!compact && reason && <div className="tray-recommendation" role="group" aria-label="推荐理由" tabIndex={0}>
          {reason}
        </div>}
      </div>
      {canAct && <div className="selection-tray-actions">
        {picked.length > 0 && <button type="button" className="text-button clear-choice" aria-label={multiSelect ? "清空已选" : "取消选择"}
          onClick={multiSelect ? multiSelect.onClear : () => onSelect?.(null)}>{compact ? <X size={16} aria-hidden="true"/> : multiSelect ? "清空" : "取消选择"}</button>}
        <button type="button" className="primary" disabled={multiSelect ? picked.length < minRequired : !choice}
          onClick={multiSelect ? multiSelect.onConfirmLineup : confirm}>
          {multiSelect ? multiSelect.confirmLabel : actionLabel}<ArrowRight size={15} aria-hidden="true"/>
        </button>
      </div>}
    </footer>}
    <dialog className="hero-dialog" ref={dialog} aria-labelledby="detail-name" onClose={() => setDetail(null)} {...lightDismissProps} {...lightDismissHandlers()}>
      {detail && <div className="dialog-body"><div className="dialog-head"><span className="detail-eyebrow"><BookOpen size={14} aria-hidden="true"/>英雄资料</span>
        <button type="button" className="icon-button" aria-label="关闭英雄资料" autoFocus onClick={() => dialog.current?.close()}><X size={18} aria-hidden="true"/></button></div>
        <div className="detail-identity"><Portrait hero={detail} eager/><div><h2 id="detail-name">{detail.name}</h2><p>{detail.title || detail.roles.join(" / ")}</p></div></div>
        <dl className="detail-fields"><dt>官方 ID</dt><dd>{detail.id}</dd><dt>职业</dt><dd>{detail.roles.join(" / ") || "官网未列明"}</dd>
        {!!detail.lanes?.length && <><dt>分路</dt><dd>{detail.lanes.join(" / ")}</dd></>}
        {detail.releasedOn && <><dt>图鉴收录的上线日</dt><dd>{detail.releasedOn}</dd></>}</dl>
        {detail.scopeNote && <p className="scope-note">{detail.scopeNote}</p>}
        {detail.note && <p>{detail.note}</p>}
        {detailSource && <a className="source-link" href={detailSource} target="_blank" rel="noreferrer">查看官方来源 ↗</a>}
      </div>}
    </dialog>
  </section>;
}
