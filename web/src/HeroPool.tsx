import { useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type MouseEvent, type RefObject } from "react";
import { SimulationTeams } from "./TeamPicker";
import { ArrowRight, BookOpen, CalendarDays, Grid2X2, RotateCcw, Route, Search, Shapes, Undo2, X } from "lucide-react";
import type { Recommendation } from "./bpAnalysis";
import { officialHeroSource, snapshotDate, type Hero } from "./catalog";
import { lightDismissHandlers, lightDismissProps } from "./dialogDismiss";
import { filterPool, orderPool, poolEntries, searchTarget, type DraftTurn, type IndexedCatalog, type Suggestion } from "./heroPoolModel";
import { HeroTile } from "./HeroTile";
import { Pagination } from "./Pagination";
import { Portrait } from "./Portrait";
import { SelectionTray } from "./SelectionTray";
import type { Series } from "./series";
import { useCompactLayout } from "./useCompactLayout";
import { useHeroPagination } from "./useHeroPagination";
import "./bp-insights.css";

type DraftControls = {
  series: Series;
  turn: DraftTurn | null;
  picked: readonly Hero[];
  searchBox: RefObject<HTMLInputElement | null>;
  onToggle: (hero: Hero) => void;
  onClear: () => void;
  onConfirm: (fromKeyboard: boolean) => boolean;
  onUndo?: () => void;
  recommendations?: readonly Recommendation[];
  recommendationsPending: boolean;
};

const roles = ["坦克", "战士", "刺客", "法师", "射手", "辅助"];
const lanes = ["对抗路", "打野", "中路", "发育路", "游走"];
const noSuggestions: ReadonlyMap<string, Suggestion> = new Map();

function HeroDialog({ detail, onClose }: { detail: Hero; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const detailSource = officialHeroSource(detail);
  useEffect(() => { dialog.current?.showModal(); }, []);
  return <dialog className="hero-dialog" ref={dialog} aria-labelledby="detail-name" onClose={onClose}
    {...lightDismissProps} {...lightDismissHandlers()}>
    <div className="dialog-body"><div className="dialog-head"><span className="detail-eyebrow"><BookOpen size={14} aria-hidden="true"/>英雄资料</span>
      <button type="button" className="icon-button" aria-label="关闭英雄资料" autoFocus onClick={() => dialog.current?.close()}><X size={18} aria-hidden="true"/></button></div>
      <div className="detail-identity"><Portrait hero={detail} eager/><div><h2 id="detail-name">{detail.name}</h2><p>{detail.title || detail.roles.join(" / ")}</p></div></div>
      <dl className="detail-fields"><dt>官方 ID</dt><dd>{detail.id}</dd><dt>职业</dt><dd>{detail.roles.join(" / ") || "官网未列明"}</dd>
      {!!detail.lanes?.length && <><dt>分路</dt><dd>{detail.lanes.join(" / ")}</dd></>}
      {detail.releasedOn && <><dt>图鉴收录的上线日</dt><dd>{detail.releasedOn}</dd></>}</dl>
      {detail.scopeNote && <p className="scope-note">{detail.scopeNote}</p>}
      {detail.note && <p>{detail.note}</p>}
      {detailSource && <a className="source-link" href={detailSource} target="_blank" rel="noreferrer">查看官方来源 ↗</a>}
    </div>
  </dialog>;
}

export function HeroPool({ catalog, draft }: { catalog: IndexedCatalog; draft?: DraftControls }) {
  const compact = useCompactLayout();
  const searchId = useId();
  const panel = useRef<HTMLElement>(null);
  const catalogSearch = useRef<HTMLInputElement>(null);
  const searchBox = draft?.searchBox ?? catalogSearch;
  const [query, setQuery] = useState("");
  const [role, setRole] = useState("全部");
  const [lane, setLane] = useState("");
  const [detail, setDetail] = useState<Hero | null>(null);

  const browse = !draft;
  const { series, turn, picked, recommendationsPending } = draft ?? {};
  const multiple = !!turn && turn.max > 1;
  const pending = multiple && picked?.length ? picked : undefined;
  const recommendations = turn && draft?.recommendations?.length ? draft.recommendations : undefined;

  const { names } = useContext(SimulationTeams);
  const entries = useMemo(() => series ? poolEntries(catalog, series, names) : catalog.entries, [catalog, series, names]);
  const { ordered, suggestions } = useMemo(() => browse
    ? { ordered: entries, suggestions: noSuggestions }
    : orderPool(entries, pending, recommendations), [browse, entries, pending, recommendations]);
  const matches = useMemo(() => filterPool(ordered, query, lane, role), [ordered, query, lane, role]);
  const target = searchTarget(query, matches, draft);
  const { grid, page, pages, start, pageSize, changePage, pageAnim } = useHeroPagination(matches.length, browse);
  const slice = matches.slice(start, start + pageSize);
  const hasMatches = matches.length > 0;
  const pickedOrder = new Map(picked?.map((hero, i) => [hero.id, i + 1]));
  const full = multiple && pickedOrder.size >= turn.max;
  const pair = full && !turn.peak;

  useLayoutEffect(() => {
    // A second pick can grow the sticky tray over the focused tile.
    if (pair) grid.current?.querySelector("input:focus-visible")?.scrollIntoView({ block: "nearest" });
  }, [grid, pair]);

  const filtered = lane !== "" || role !== "全部";
  const last = draft?.onUndo && draft.series.history.at(-1);
  const undoHint = last && `撤销第 ${draft.series.history.length} 手${last.side === "blue" ? "蓝方" : "红方"}`
    + `${last.kind === "ban" ? "禁用" : "选用"}的${last.hero}${picked?.length ? "，同时清空当前暂选" : ""}`;

  function showResults(next = 0, animate = false) {
    changePage(next, animate ? (next > page ? "next" : "prev") : undefined);
    // Only explicit actions should move the viewport. Late recommendations must not steal scroll.
    if (panel.current && panel.current.getBoundingClientRect().top < 0) {
      panel.current.scrollIntoView({ block: "start" });
    }
  }

  function resetFilters() {
    setRole("全部");
    setLane("");
    setQuery("");
    showResults();
    searchBox.current?.focus({ preventScroll: true });
  }

  function returnToSearch(event: MouseEvent<HTMLButtonElement>) {
    // Keep touch and mouse actions from opening a software keyboard.
    if (event.detail !== 0) return;
    searchBox.current?.focus();
    searchBox.current?.select();
  }

  function clearPicks(event: MouseEvent<HTMLButtonElement>) {
    draft?.onClear();
    returnToSearch(event);
  }

  const pageActions = <div className="pool-page-actions">
    {draft && (turn?.peak
      ? <button type="button" className="text-button" aria-label="清空已选" disabled={!draft.picked.length} onClick={clearPicks}>
        <Undo2 size={14} aria-hidden="true"/><span>清空<span className="undo-detail">已选</span></span>
      </button>
      : <button type="button" className="text-button pool-undo" aria-label="撤销上一手" disabled={!draft.onUndo}
        title={undoHint} aria-description={undoHint}
        onClick={event => { draft.onUndo?.(); showResults(); returnToSearch(event); }}>
        <Undo2 size={14} aria-hidden="true"/><span>撤销<span className="undo-detail">上一手</span></span>
      </button>)}
    <span className="pagination-range" aria-live="polite">
      {pages === 1 ? `匹配 ${matches.length} 名英雄` : `${start + 1}–${start + slice.length} / ${matches.length}`}
    </span>
    <Pagination label="英雄" page={page} pages={pages} pageAnim={pageAnim} onChange={next => showResults(next, true)}/>
  </div>;
  return <section ref={panel} className="panel hero-pool" data-action={turn?.kind} data-side={turn?.side} aria-label={browse ? "官方英雄图鉴" : "英雄池"}>
    <header className="panel-heading">
      <div className="pool-heading-info">
        <h2><Grid2X2 size={18} aria-hidden="true"/>{browse ? "官方英雄图鉴" : "英雄池"}<span className="pool-count">{entries.length}</span></h2>
        {browse ? <span className="pool-source" title={`本地采集：${snapshotDate(catalog.fetchedAt)}`}>
          <CalendarDays size={14} aria-hidden="true"/>
          {snapshotDate(catalog.sourceUpdatedAt || catalog.fetchedAt)}</span>
          : turn && <span className="pool-turn">
            <span className="turn-team" title={turn.teamLabel}>
              <span className="turn-team-name">{turn.teamLabel}</span>
              {turn.hasClub && <span className="turn-side-only">{turn.sideLabel}</span>}
            </span>
            {turn.progress && <span className="turn-progress">{turn.progress}</span>}
            <strong>{turn.actionLabel}</strong>
            <span className="turn-next"><ArrowRight size={14} aria-hidden="true"/>{turn.nextLabel}</span>
          </span>}
      </div>
      {!compact && pageActions}
    </header>
    <div className="pool-controls" data-filtered={filtered || undefined}>
      <div className="pool-search-row">
        <div className="hero-search field-surface">
          <Search size={16} aria-hidden="true"/>
          <label htmlFor={searchId} className="visually-hidden">搜索英雄</label>
          <input id={searchId} ref={searchBox} placeholder={compact && recommendationsPending ? "搜索英雄" : "英雄名、拼音或首字母"} value={query}
            type="search" onChange={e => { setQuery(e.target.value); showResults(); }}
            aria-description={target ? `按 Enter ${browse ? "查看" : "暂选"}${target.name}` : undefined}
            onKeyDown={event => {
              if (!target || event.key !== "Enter" || event.repeat || event.nativeEvent.isComposing || event.keyCode === 229 ||
                event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
              event.preventDefault();
              if (draft) {
                draft.onToggle(target);
                event.currentTarget.select();
              } else setDetail(target);
            }}/>
          {target && <span className="search-hint" aria-hidden="true"><kbd>Enter</kbd>{browse ? "查看资料" : "暂选"}</span>}
          <button type="button" className="icon-button search-clear" data-visible={query ? "true" : "false"}
            tabIndex={query ? 0 : -1} aria-hidden={!query} aria-label="清空搜索"
            onClick={() => { setQuery(""); showResults(); searchBox.current?.focus({ preventScroll: true }); }}><X size={14} aria-hidden="true"/></button>
        </div>
        {turn && <span role="status" className={recommendationsPending ? "recommendation-status" : "visually-hidden"}>
          {recommendationsPending ? <>AI 推荐中<span className="ai-thinking-dots" aria-hidden="true"><i/><i/><i/></span></>
            : suggestions.size > 0 && `已置顶 ${suggestions.size} 名推荐英雄`}
        </span>}
      </div>
      <div className="pool-filter-field">
        <select className="branded-select pool-filter" aria-label="分路筛选" value={lane}
          data-filtered={lane !== "" || undefined}
          onChange={event => { setLane(event.target.value); showResults(); }}>
          <option value="">全部分路</option>
          {lanes.map(name => <option key={name} value={name}>{name}</option>)}
        </select>
        <Route size={15} aria-hidden="true"/>
      </div>
      <div className="pool-filter-field">
        <select className="branded-select pool-filter" aria-label="职业筛选" value={role}
          data-filtered={role !== "全部" || undefined}
          onChange={event => { setRole(event.target.value); showResults(); }}>
          <option value="全部">全部职业</option>
          {roles.map(name => <option key={name} value={name}>{name}</option>)}
        </select>
        <Shapes size={15} aria-hidden="true"/>
      </div>
      {filtered && <button type="button" className="text-button pool-reset" aria-label="重置英雄筛选"
        title="重置英雄筛选" onClick={resetFilters}><RotateCcw size={15} aria-hidden="true"/><span>重置筛选</span></button>}
      {compact && pageActions}
    </div>
    <div className="pool-results">
      {hasMatches ? <div ref={grid} className={`hero-grid ${browse ? "catalog-grid" : "bp-grid"}`} data-page-anim={pageAnim}
        role={browse || multiple ? "group" : "radiogroup"}
        aria-label={browse ? "查看英雄资料" : turn?.groupLabel ?? "本局 BP 已完成"}>
        {slice.map(({ hero, reason, usage }) => <HeroTile key={hero.id} hero={hero} reason={reason} usage={usage}
          mode={browse ? "browse" : multiple ? "multiple" : "single"} kind={turn?.kind}
          selected={pickedOrder.has(hero.id)} order={multiple ? pickedOrder.get(hero.id) : undefined}
          full={full} suggestion={suggestions.get(hero.id)} onActivate={draft?.onToggle ?? setDetail}/>)}
      </div> : <div className="no-matches">
        <Search size={22} aria-hidden="true"/><strong>没有匹配的英雄</strong>
        <button type="button" className="text-button" onClick={resetFilters}>清除筛选</button>
      </div>}
      {draft && <SelectionTray turn={draft.turn} picked={draft.picked} compact={compact} suggestions={suggestions}
        onClear={clearPicks} onRemove={draft.onToggle} onConfirm={event => {
          if (!draft.onConfirm(event.detail === 0)) return;
          setQuery("");
          showResults();
        }}/>}
    </div>
    {detail && <HeroDialog detail={detail} onClose={() => setDetail(null)}/>}
  </section>;
}
