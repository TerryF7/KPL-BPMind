import { useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, Search, X } from "lucide-react";
import { Pagination } from "../ui/Pagination";
import { lightDismissHandlers, lightDismissProps } from "../ui/dialogDismiss";
import { rank } from "./model";
import { entries, rankingModes, score, type Entry, type RankingMode, type RankingProps } from "./rankingEntries";

const pageSize = 8;

function Details({ entry, close }: { entry: Entry; close?: () => void }) {
  const [group, setGroup] = useState(0);
  const [page, setPage] = useState(0);
  const current = entry.groups[group];
  const list = useMemo(() => current.rows(), [current]);
  const pairs = entry.groups.length > 1;
  const size = 5;
  return <>
    <header className="event-identity">
      {entry.icon}<div><h2>{entry.name}</h2>{entry.subtitle && <small>{entry.subtitle}</small>}</div>
      {close && <button type="button" className="icon-button" aria-label="关闭详情" onClick={close}><X size={18}/></button>}
    </header>
    <dl className="event-facts">{entry.facts.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
    <div className="event-groups">
      {pairs ? <div className="event-switch" role="group" aria-label="英雄关系">
        {entry.groups.map(({ title }, i) => <button type="button" key={title} aria-pressed={i === group}
          onClick={() => { setGroup(i); setPage(0); }}>{title}</button>)}
      </div> : <h3>{current.title}</h3>}
      <Pagination label={current.title} pages={Math.ceil(list.length / size)} page={page} onChange={setPage}/>
    </div>
    {!list.length ? <p className="event-empty">暂无{current.title}记录</p> :
      <table className="event-details">
        <caption className="visually-hidden">{entry.name}的{current.title}</caption>
        <thead><tr><th scope="col">{pairs ? "英雄" : current.title}</th><th scope="col">{pairs ? "同场局数" : "出场局数"}</th>
          <th scope="col">{pairs ? entry.name + "方胜率" : "胜率"}</th></tr></thead>
        <tbody>{list.slice(page * size, (page + 1) * size).map(item =>
          <tr key={item.id}><th scope="row"><span>{item.label}</span></th>
            <td>{item.games}</td><td>{score(item.wins, item.games)}</td></tr>)}</tbody>
      </table>}
  </>;
}

export function Rankings(props: RankingProps) {
  const [mode, setMode] = useState<RankingMode>(rankingModes[0]);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<{ column: string; desc: boolean } | null>(null);
  const [page, setPage] = useState(0);
  const [id, setId] = useState("");
  const search = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const side = useRef<HTMLElement>(null);
  const [showDetails, setShowDetails] = useState(false);
  const { title } = mode;
  const columns = Object.entries(mode.columns);
  const [column, sortLabel] = columns.find(([key]) => key === sort?.column) ?? columns[0];
  const desc = sort?.desc ?? true;
  const { catalog, clubs, event, report } = props;
  const matches = useMemo(() => entries({ catalog, clubs, event, report }, mode, query).filter(item => item.match),
    [catalog, clubs, event, report, mode, query]);
  const results = useMemo(() => rank(matches, item => item.cells[column].value, desc), [matches, column, desc]);
  const rows = results.slice(page * pageSize, (page + 1) * pageSize);
  const current = rows.find(row => row.id === id) ?? rows[0];
  function selectPage(page: number) {
    setPage(page);
    setId("");
  }
  function filter(text: string) {
    setQuery(text);
    selectPage(0);
  }
  function clearSearch() {
    filter("");
    search.current?.focus();
  }
  function selectMode(next: RankingMode) {
    if (mode === next) return;
    setMode(next);
    setSort(null);
    filter("");
  }
  function sortBy(key: string) {
    setSort({ column: key, desc: key !== column || !desc });
    selectPage(0);
  }
  function showEntry(entry: Entry) {
    setId(entry.id);
    if (!side.current?.offsetWidth) {
      setShowDetails(true);
      dialog.current?.showModal();
    }
  }
  return <div className="event-layout">
    <section className="panel event-ranks">
      <div className="panel-heading">
        <div className="event-switch" role="group" aria-label="分析维度">
          {rankingModes.map(option => <button type="button" key={option.id} aria-pressed={mode === option}
            onClick={() => selectMode(option)}>
            <option.icon size={15} aria-hidden="true"/>{option.title}
          </button>)}
        </div>
        <div className="hero-search field-surface">
          <Search size={16} aria-hidden="true"/>
          <input ref={search} type="search" aria-label={"搜索" + title} value={query}
            placeholder={mode.placeholder} onChange={e => filter(e.target.value)}/>
          {query && <button type="button" className="icon-button search-clear" aria-label="清空搜索"
            onClick={clearSearch}><X size={14}/></button>}
        </div>
      </div>
      <div className="event-scroll" tabIndex={0} role="region" aria-label={title + "排行榜"}>
        <table>
          <caption className="visually-hidden">{props.event.name} · {title}表现</caption>
          <thead><tr><th scope="col"><span className="event-order">#</span>{title}</th>
            {columns.map(([key, label]) => {
              const Icon = key !== column ? ArrowUpDown : desc ? ArrowDown : ArrowUp;
              return <th key={key} scope="col" aria-sort={column === key ? (desc ? "descending" : "ascending") : undefined}>
                <button type="button" aria-description="可排序" onClick={() => sortBy(key)}>
                  {label}<Icon size={13} aria-hidden="true"/>
                </button>
              </th>;
            })}
          </tr></thead>
          <tbody>{rows.map((row, i) => <tr key={row.id} data-current={current.id === row.id}>
            <th scope="row"><button type="button" aria-label={"查看" + (row.subtitle ?? "") + row.name + "详情"}
              aria-pressed={current.id === row.id} onClick={() => showEntry(row)}>
              <span className="event-order">{page * pageSize + i + 1}</span>{row.icon}
              <span>{row.name}{row.subtitle && <small>{row.subtitle}</small>}</span>
            </button></th>
            {columns.map(([key]) => <td key={key}>{row.cells[key].content}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
      {!current && <div className="no-matches">
        <strong>未找到匹配的{title}</strong><button type="button" className="text-button" onClick={clearSearch}>清除筛选</button>
      </div>}
      <footer>
        <span role="status">{mode.scope} · {results.length} {mode.unit}{title}
          <span className="visually-hidden">，按{sortLabel}{desc ? "降序" : "升序"}</span></span>
        <Pagination label={title} pages={Math.ceil(results.length / pageSize)} page={page}
          onChange={selectPage}/>
      </footer>
    </section>
    {current && <>
      <aside className="panel event-profile" ref={side} aria-label={current.name + "详情"}>
        <Details key={mode.id + "/" + current.id} entry={current}/>
      </aside>
      <dialog className="event-profile" ref={dialog} onClose={() => setShowDetails(false)} aria-label={current.name + "详情"} {...lightDismissProps} {...lightDismissHandlers()}>
        {showDetails && <Details key={mode.id + "/" + current.id} entry={current} close={() => dialog.current?.close()}/>}
      </dialog>
    </>}
  </div>;
}
