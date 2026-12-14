import { useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, ChartNoAxesColumn, Search, Shield, UsersRound, X } from "lucide-react";
import { filterPool } from "../heroes/heroPoolModel";
import { Portrait } from "../heroes/Portrait";
import { PlayerPortrait } from "../teams/PlayerPortrait";
import { TeamLogo } from "../teams/TeamPicker";
import { matchesClub, percent } from "../teams/teamHistoryModel";
import { Pagination } from "../ui/Pagination";
import { lightDismissHandlers, lightDismissProps } from "../ui/dialogDismiss";
import { partners, rank, type Report, type Tournament } from "./model";
import type { Library } from "./TournamentAnalytics";

type Props = Library & { event: Tournament; report: Report };
type Entry = {
  id: string; name: string; icon: ReactNode; subtitle?: string; match: boolean;
  values: (number | null)[]; cells: ReactNode[];
  facts: [string, string][]; groups: string[];
  detail: (group: number) => { id: string; label: ReactNode; wins: number; games: number }[];
};
const modes = [
  { title: "英雄", icon: ChartNoAxesColumn, columns: ["BP 率", "选用", "禁用", "选用胜率", "一抢次数"] },
  { title: "战队", icon: Shield, columns: ["小局胜率", "小局", "系列赛胜率", "场次", "五人组"] },
  { title: "选手", icon: UsersRound, columns: ["出场局数", "胜局", "胜率", "英雄池", "有效英雄池"] },
];
const pageSize = 8;

function bar(n: number, total: number, label = percent(n, total)) {
  return <span className="event-bar"><i aria-hidden="true"><i style={{ width: percent(n, total) }}/></i>{label}</span>;
}

function score(wins: number, games: number) {
  return <span className="event-score">{percent(wins, games)}{!!games && <small>{wins} / {games}</small>}</span>;
}

function entries({ catalog, clubs, event, report }: Props, mode: number, query: string): Entry[] {
  const term = query.trim().toLowerCase();
  const heroes = new Map(report.heroes.map(h => [h.hero, h.name]));
  const teams = new Map(report.teams.map(t => [t.team, t.name]));
  const club = (team: string) => clubs?.find(c => c.id === team && c.name === teams.get(team));
  const matchTeam = (team: string) => {
    const profile = club(team);
    return profile ? matchesClub(profile, term) : !!teams.get(team)?.toLowerCase().includes(term);
  };
  function portrait(id: string) {
    const hero = catalog?.byId.get(id);
    return hero ? <Portrait hero={hero}/> : <span className="portrait portrait-fallback" aria-hidden="true">{heroes.get(id)?.slice(0, 1)}</span>;
  }
  if (mode === 0) {
    const matches = new Set(filterPool(catalog?.entries ?? [], term, "", "全部").map(item => item.hero.id));
    return report.heroes.map(h => ({
      id: h.hero, name: h.name, icon: portrait(h.hero), match: h.name.includes(term) || matches.has(h.hero),
      values: [h.picks + h.bans, h.picks, h.bans, h.picks ? h.wins / h.picks : null, h.first_picks],
      cells: [bar(h.picks + h.bans, event.regular), h.picks, h.bans, score(h.wins, h.picks), h.first_picks],
      facts: [["蓝方选用", h.blue_picks + " 局"], ["红方选用", h.picks - h.blue_picks + " 局"],
        ["已知池一抢 / 可抢", h.available_first ? `${h.eligible_first_picks} / ${h.available_first}` : "—"],
        ["巅峰对决", `${h.blind_picks} 次 · ${h.blind_wins} 胜`]],
      groups: ["同队搭配", "对方遭遇"],
      detail: group => partners(group ? report.opponents : report.allies, h.hero, !!group)
        .map(p => ({ ...p, label: <>{portrait(p.id)}{heroes.get(p.id)}</> })),
    }));
  }
  if (mode === 1) return report.teams.map(t => ({
    id: t.team, name: t.name, icon: <TeamLogo club={club(t.team)}/>, match: matchTeam(t.team),
    values: [t.wins / t.games, t.games, t.series_wins / t.series, t.series, t.rosters],
    cells: [bar(t.wins, t.games), t.games, score(t.series_wins, t.series), t.series, t.rosters],
    facts: [["小局战绩", `${t.wins} 胜 ${t.games - t.wins} 负`], ["系列赛", `${t.series_wins} 胜 ${t.series - t.series_wins} 负`],
      ["五人组", t.rosters + " 组"], ["场内换人", t.changes_in_series + " 次"]],
    groups: ["出场选手"],
    detail: () => report.players.filter(p => p.team === t.team)
      .map(p => ({ ...p, id: p.player, label: <>
        <PlayerPortrait league={event.league} team={p.team} name={p.player}/>
        {p.player}<small>{p.main_lane}</small>
      </> })),
  }));
  const max = Math.max(...report.players.map(p => p.games));
  return report.players.map(p => ({
    id: p.team + "/" + p.player, name: p.player, subtitle: teams.get(p.team),
    icon: <PlayerPortrait league={event.league} team={p.team} name={p.player}/>,
    match: matchTeam(p.team) || p.player.toLowerCase().includes(term) || p.main_lane.includes(term),
    values: [p.games, p.wins, p.wins / p.games, p.pool_size, p.effective_pool],
    cells: [bar(p.games, max, String(p.games)), p.wins, percent(p.wins, p.games), p.pool_size, p.effective_pool?.toFixed(1) ?? "—"],
    facts: [["主要分路", p.main_lane], ["出场战绩", `${p.wins} 胜 ${p.games - p.wins} 负`],
      ["普通局", p.regular + " 局"], ["使用英雄", p.pool_size + " 名"]],
    groups: ["分路英雄池"],
    detail: () => report.mastery.filter(m => m.team === p.team && m.player === p.player)
      .map(m => ({ ...m, id: m.hero + "/" + m.lane, label: <>{portrait(m.hero)}{heroes.get(m.hero)}<small>{m.lane}</small></> })),
  }));
}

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

export function Rankings(props: Props) {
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
        <span role="status">{mode === 0 ? "普通局" : "KPL"} · {results.length} {mode === 1 ? "支" : "名"}{title}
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
