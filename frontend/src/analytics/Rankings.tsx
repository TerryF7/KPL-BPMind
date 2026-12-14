import { useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, ChartNoAxesColumn, Search, Shield, UsersRound, X } from "lucide-react";
import { Pagination } from "../ui/Pagination";
import { lightDismissHandlers, lightDismissProps } from "../ui/dialogDismiss";
import { rank } from "./model";
import { entries, score, type Entry, type RankingProps } from "./rankingEntries";

const modes = [
  { title: "英雄", icon: ChartNoAxesColumn, columns: ["BP 率", "选用", "禁用", "选用胜率", "一抢次数"] },
  { title: "战队", icon: Shield, columns: ["小局胜率", "小局", "系列赛胜率", "场次", "五人组"] },
  { title: "选手", icon: UsersRound, columns: ["出场局数", "胜局", "胜率", "英雄池", "有效英雄池"] },
];
const pageSize = 8;

function Details({ entry, close }: { entry: Entry; close?: () => void }) {
  const [group, setGroup] = useState(0);
  const [page, setPage] = useState(0);
  const list = useMemo(() => entry.detail(group), [entry, group]);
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
        {entry.groups.map((label, i) => <button type="button" key={label} aria-pressed={i === group}
          onClick={() => { setGroup(i); setPage(0); }}>{label}</button>)}
      </div> : <h3>{entry.groups[0]}</h3>}
      <Pagination label={entry.groups[group]} pages={Math.ceil(list.length / size)} page={page} onChange={setPage}/>
    </div>
    {!list.length ? <p className="event-empty">暂无{entry.groups[group]}记录</p> :
      <table className="event-details">
        <caption className="visually-hidden">{entry.name}的{entry.groups[group]}</caption>
        <thead><tr><th scope="col">{pairs ? "英雄" : entry.groups[0]}</th><th scope="col">{pairs ? "同场局数" : "出场局数"}</th>
          <th scope="col">{pairs ? entry.name + "方胜率" : "胜率"}</th></tr></thead>
        <tbody>{list.slice(page * size, (page + 1) * size).map(item =>
          <tr key={item.id}><th scope="row"><span>{item.label}</span></th>
            <td>{item.games}</td><td>{score(item.wins, item.games)}</td></tr>)}</tbody>
      </table>}
  </>;
}

export function Rankings(props: RankingProps) {
  const [mode, setMode] = useState(0);
  const [query, setQuery] = useState("");
  const [column, setColumn] = useState(0);
  const [desc, setDesc] = useState(true);
  const [page, setPage] = useState(0);
  const [id, setId] = useState("");
  const search = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const side = useRef<HTMLElement>(null);
  const [showDetails, setShowDetails] = useState(false);
  const { title, columns } = modes[mode];
  const { catalog, clubs, event, report } = props;
  const results = useMemo(() => {
    const data = entries({ catalog, clubs, event, report }, mode, query);
    return rank(data.filter(item => item.match), item => item.values[column], desc);
  }, [catalog, clubs, event, report, mode, query, column, desc]);
  const rows = results.slice(page * pageSize, (page + 1) * pageSize);
  const current = rows.find(row => row.id === id) ?? rows[0];
  function reset(text = "") {
    setQuery(text);
    setPage(0);
    setId("");
  }
  return <div className="event-layout">
    <section className="panel event-ranks">
      <div className="panel-heading">
        <div className="event-switch" role="group" aria-label="分析维度">
          {modes.map(({ title, icon: Icon }, i) => <button type="button" key={title} aria-pressed={mode === i}
            onClick={() => { if (i !== mode) { setMode(i); setColumn(0); setDesc(true); reset(); } }}>
            <Icon size={15} aria-hidden="true"/>{title}
          </button>)}
        </div>
        <div className="hero-search field-surface">
          <Search size={16} aria-hidden="true"/>
          <input ref={search} type="search" aria-label={"搜索" + title} value={query}
            placeholder={["搜索英雄、拼音或首字母", "搜索战队", "搜索选手、战队或分路"][mode]} onChange={e => reset(e.target.value)}/>
          {query && <button type="button" className="icon-button search-clear" aria-label="清空搜索"
            onClick={() => { reset(); search.current?.focus(); }}><X size={14}/></button>}
        </div>
      </div>
      <div className="event-scroll" tabIndex={0} role="region" aria-label={title + "排行榜"}>
        <table>
          <caption className="visually-hidden">{props.event.name} · {title}表现</caption>
          <thead><tr><th scope="col"><span className="event-order">#</span>{title}</th>
            {columns.map((label, i) => {
              const Icon = i !== column ? ArrowUpDown : desc ? ArrowDown : ArrowUp;
              return <th key={label} scope="col" aria-sort={column === i ? (desc ? "descending" : "ascending") : undefined}>
                <button type="button" aria-description="可排序" onClick={() => {
                  setColumn(i); setDesc(i !== column || !desc); setPage(0); setId("");
                }}>{label}<Icon size={13} aria-hidden="true"/></button>
              </th>;
            })}
          </tr></thead>
          <tbody>{rows.map((row, i) => <tr key={row.id} data-current={current.id === row.id}>
            <th scope="row"><button type="button" aria-label={"查看" + (row.subtitle ?? "") + row.name + "详情"}
              aria-pressed={current.id === row.id} onClick={() => {
                setId(row.id);
                if (!side.current?.offsetWidth) {
                  setShowDetails(true);
                  dialog.current?.showModal();
                }
              }}>
              <span className="event-order">{page * pageSize + i + 1}</span>{row.icon}
              <span>{row.name}{row.subtitle && <small>{row.subtitle}</small>}</span>
            </button></th>
            {row.cells.map((value, j) => <td key={columns[j]}>{value}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
      {!current && <div className="no-matches">
        <strong>未找到匹配的{title}</strong><button type="button" className="text-button" onClick={() => {
          reset(); search.current?.focus();
        }}>清除筛选</button>
      </div>}
      <footer>
        <span role="status">{mode === 0 ? "普通局" : "本届赛事"} · {results.length} {mode === 1 ? "支" : "名"}{title}
          <span className="visually-hidden">，按{columns[column]}{desc ? "降序" : "升序"}</span></span>
        <Pagination label={title} pages={Math.ceil(results.length / pageSize)} page={page}
          onChange={n => { setPage(n); setId(""); }}/>
      </footer>
    </section>
    {current && <>
      <aside className="panel event-profile" ref={side} aria-label={current.name + "详情"}>
        <Details key={current.id} entry={current}/>
      </aside>
      <dialog className="event-profile" ref={dialog} onClose={() => setShowDetails(false)} aria-label={current.name + "详情"} {...lightDismissProps} {...lightDismissHandlers()}>
        {showDetails && <Details key={current.id} entry={current} close={() => dialog.current?.close()}/>}
      </dialog>
    </>}
  </div>;
}
