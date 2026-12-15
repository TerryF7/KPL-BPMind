import { useContext, useId, useLayoutEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode, type RefObject } from "react";
import { SimulationTeams } from "../teams/TeamPicker";
import { ArrowRight, BookOpen, CalendarDays, Grid2X2, RotateCcw, Route, Search, Shapes, Undo2, X } from "lucide-react";
import { matchPositions, snapshotDate, type Hero } from "./catalog";
import { HeroDialog } from "./HeroDialog";
import type { DraftTurn } from "../draft/turn";
import { byBPRate, filterPool, orderPool, poolEntries, searchTarget, type IndexedCatalog, type Pin, type PoolPins } from "./heroPoolModel";
import type { BPCounts, Tournament } from "../analytics/model";
import { useStaticData } from "../data/useStaticData";
import { HeroName, HeroTile } from "./HeroTile";
import { Pagination } from "../ui/Pagination";
import { SelectionTray } from "./SelectionTray";
import type { Series } from "../draft/series";
import { useCompactLayout } from "../ui/useCompactLayout";
import { useHeroPagination } from "./useHeroPagination";

export type PoolExtras = PoolPins & {
  pending?: ReactNode;
  announcement?: (count: number) => string;
};

type DraftControls = {
  series: Series;
  turn: DraftTurn | null;
  picked: readonly Hero[];
  searchBox: RefObject<HTMLInputElement | null>;
  onToggle: (hero: Hero) => void;
  onClear: () => void;
  onConfirm: (fromKeyboard: boolean) => boolean;
  onUndo?: () => void;
  extras?: PoolExtras;
};

const roles = ["坦克", "战士", "刺客", "法师", "射手", "辅助"];
const noPins: ReadonlyMap<string, Pin> = new Map();

export function HeroPool({ catalog, draft }: { catalog: IndexedCatalog; draft?: DraftControls }) {
  const compact = useCompactLayout();
  const searchId = useId();
  const panel = useRef<HTMLElement>(null);
  const catalogSearch = useRef<HTMLInputElement>(null);
  const searchBox = draft?.searchBox ?? catalogSearch;
  const [query, setQuery] = useState("");
  const [role, setRole] = useState("全部");
  const [lane, setLane] = useState("");
  const [byRate, setByRate] = useState(false);
  const events = useStaticData<Tournament[]>("analytics-data/index", byRate);
  const today = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10);
  const latest = useMemo(() => events.data?.filter(e => e.end < today && e.regular > 0)
    .sort((a, b) => b.end.localeCompare(a.end))[0], [events.data, today]);
  const counts = useStaticData<BPCounts>("analytics-data/bp/" + latest?.league, byRate && !!latest);
  const stats = useMemo(() => counts.data && Object.keys(counts.data).length ? counts.data : undefined, [counts.data]);
  const [detail, setDetail] = useState<Hero | null>(null);

  const browse = !draft;
  const { series, turn, picked } = draft ?? {};
  const multiple = !!turn && turn.max > 1;
  const pending = multiple && picked?.length ? picked : undefined;
  const extras = turn ? draft?.extras : undefined;

  const { names } = useContext(SimulationTeams);
  const entries = useMemo(() => series ? poolEntries(catalog, series, names) : catalog.entries, [catalog, series, names]);
  const sorted = useMemo(() => byRate && stats ? byBPRate(entries, stats) : entries, [entries, byRate, stats]);
  const { ordered, pins } = useMemo(() => browse
    ? { ordered: sorted, pins: noPins }
    : orderPool(sorted, pending, extras), [browse, sorted, pending, extras]);
  const matches = useMemo(() => filterPool(ordered, query, lane, role), [ordered, query, lane, role]);
  const target = searchTarget(query, matches, draft);
  // A blocked or already selected hero can still be inspected.
  const match = draft && matches.length === 1 ? matches[0] : undefined;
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
    // Only explicit actions should move the viewport. Changes to pinned heroes must not steal scroll.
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

  const reset = filtered && <button type="button" className="text-button pool-reset" aria-label="重置英雄筛选"
    title="重置英雄筛选" onClick={resetFilters}><RotateCcw size={15} aria-hidden="true"/><span>重置筛选</span></button>;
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
          <input id={searchId} ref={searchBox} placeholder={compact && extras?.pending ? "搜索英雄" : "英雄名、拼音或首字母"} value={query}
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
        {extras && <span role="status" className={extras.pending ? "pool-status" : "visually-hidden"}>
          {extras.pending || (pins.size > 0 && extras.announcement?.(pins.size))}
        </span>}
        {compact && reset}
      </div>
      <div className="pool-filter-field">
        <select className="branded-select pool-filter" aria-label="比赛分路筛选" value={lane}
          disabled={!catalog.laneEvent} title={catalog.laneEvent || "比赛分路数据暂不可用"}
          data-filtered={lane !== "" || undefined}
          onChange={event => { setLane(event.target.value); showResults(); }}>
          <option value="">{catalog.laneEvent ? "比赛分路" : "暂无分路"}</option>
          {matchPositions.map(name => <option key={name} value={name}>{name}</option>)}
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
      <select className="branded-select pool-filter pool-sort" aria-label="英雄排序" value={byRate ? "bp" : "default"}
        data-filtered={byRate || undefined} onChange={event => { setByRate(event.target.value === "bp"); showResults(); }}>
        <option value="default">默认排序</option>
        <option value="bp">BP 率排序</option>
      </select>
      {!compact && reset}
      {compact && pageActions}
    </div>
    {lane && <div className="pool-sort-note" role="status">{catalog.laneEvent} · 普通局有过{lane}记录的英雄</div>}
    {byRate && <div className="pool-sort-note" role="status">
      {events.failed || counts.failed ? <>赛事数据加载失败，暂用默认排序。
        <button type="button" className="text-button" onClick={events.failed ? events.retry : counts.retry}>重试</button></>
        : events.data && !latest || counts.data && !stats ? "暂无 BP 率数据，暂用默认排序。"
        : latest && stats ? `使用${latest.name}数据`
        : "正在加载 BP 率…"}
    </div>}
    <div className="pool-results" data-lookup={match ? "true" : undefined}>
      {hasMatches ? <div ref={grid} className={`hero-grid ${browse ? "catalog-grid" : "bp-grid"}`} data-page-anim={pageAnim}
        role={browse || multiple ? "group" : "radiogroup"}
        aria-label={browse ? "查看英雄资料" : turn?.groupLabel ?? "本局 BP 已完成"}>
        {slice.map(({ hero, reason, usage }) => <HeroTile key={hero.id} hero={hero} reason={reason} usage={usage}
          mode={browse ? "browse" : multiple ? "multiple" : "single"} kind={turn?.kind}
          selected={pickedOrder.has(hero.id)} order={multiple ? pickedOrder.get(hero.id) : undefined}
          full={full} pin={pins.get(hero.id)} onActivate={draft?.onToggle ?? setDetail}/>)}
      </div> : <div className="no-matches">
        <Search size={22} aria-hidden="true"/><strong>没有匹配的英雄</strong>
        <button type="button" className="text-button" onClick={resetFilters}>清除筛选</button>
      </div>}
      {match && <div className="match-info">
        <div>
          <h3><HeroName name={match.hero.name}/>{match.hero.title && <span className="match-title">{match.hero.title}</span>}</h3>
          <p>{[match.hero.roles.join(" / "), match.hero.lanes?.join(" / ") ||
            (match.hero.match ? "本届暂无出场记录" : "比赛数据暂不可用")].filter(Boolean).join(" · ")}</p>
          {match.reason && <p className="match-restriction">{match.usage?.detail ?? match.reason}</p>}
        </div>
        <button type="button" className="quiet" aria-haspopup="dialog" aria-label={`查看${match.hero.name}资料`}
          onClick={() => setDetail(match.hero)}><BookOpen size={15} aria-hidden="true"/><span>查看资料</span></button>
      </div>}
      {draft && <SelectionTray turn={draft.turn} picked={draft.picked} compact={compact} pins={pins}
        onClear={clearPicks} onRemove={draft.onToggle} onConfirm={event => {
          if (!draft.onConfirm(event.detail === 0)) return;
          setQuery("");
          showResults();
        }}/>}
    </div>
    {detail && <HeroDialog detail={detail} entries={browse ? matches : undefined}
      onBrowse={setDetail} onClose={() => setDetail(null)}/>}
  </section>;
}
