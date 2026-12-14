import { memo, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ArrowUpDown, Ban, CalendarDays, ChartNoAxesColumn, ChevronDown, ChevronRight,
  Clock3, ExternalLink, Info, RotateCcw, Search, Swords, Trophy, UsersRound, X,
} from "lucide-react";
import type { Hero } from "../heroes/catalog";
import { lightDismissHandlers, lightDismissProps } from "../ui/dialogDismiss";
import { Pagination } from "../ui/Pagination";
import { PlayerPortrait } from "./PlayerPortrait";
import { Portrait } from "../heroes/Portrait";
import { TeamFileStatus, TeamLogo, TeamPicker, useTeamFile } from "./TeamPicker";
import {
  allMatches, compareClubs, filterMatches, percent, summarize, teamMatches,
  type HistoryFilter, type HistoryMatch, type Lineup, type TeamIndex, type TeamMatch,
} from "./teamHistoryModel";
import "./team-history.css";

type Heroes = ReadonlyMap<string, Hero>;
type Summary = ReturnType<typeof summarize>;
type Directory = { index: TeamIndex; heroes: Heroes };

function Sheet({ title, close, children, wide }: {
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

function PeriodPicker({ filter, apply, close }: {
  filter: HistoryFilter; apply: (start: string, end: string) => void; close: () => void;
}) {
  const [start, setStart] = useState(filter.start);
  const [end, setEnd] = useState(filter.end);
  const invalid = !!start && !!end && end < start;
  return <Sheet title="比赛日期" close={close}>
    <form onSubmit={event => { event.preventDefault(); if (!invalid) apply(start, end); }}>
      <div className="date-fields">
        <label>开始日期<input type="date" value={start} onChange={e => setStart(e.target.value)}/></label>
        <label>结束日期<input type="date" value={end} onChange={e => setEnd(e.target.value)}/></label>
      </div>
      {invalid ? <p className="error" role="alert">结束日期不能早于开始日期。</p>
        : <p>按系列赛开赛日筛选，含首尾两日。可只填一项。</p>}
      <div className="dialog-actions">
        <button type="button" className="quiet" onClick={() => apply("", "")}>全部日期</button>
        <button type="submit" className="primary" disabled={invalid}>应用</button>
      </div>
    </form>
  </Sheet>;
}

function MatchList({ matches, ...directory }: Directory & { matches: TeamMatch[] }) {
  const [page, setPage] = useState(0);
  const [olderFirst, setOlderFirst] = useState(false);
  const [selected, setSelected] = useState<TeamMatch>();
  const size = 7;
  const start = page * size;
  const rows = olderFirst ? [...matches].reverse() : matches;
  const { teams, leagues } = directory.index;
  return <section className="panel team-matches" aria-label="比赛记录">
    <header className="panel-heading">
      <h2><Swords size={18} aria-hidden="true"/>比赛记录<span className="pool-count">{matches.length}</span></h2>
      <button type="button" className="text-button" onClick={() => { setOlderFirst(!olderFirst); setPage(0); }}>
        <ArrowUpDown size={14} aria-hidden="true"/>{olderFirst ? "从旧到新" : "从新到旧"}
      </button>
    </header>
    <div className="history-row stat-columns">
      <span>赛果</span><span>对手</span><span>比分</span><span>赛事 / 阶段</span><span>日期</span>
    </div>
    {rows.slice(start, start + size).map(item => {
      const { match, opponent, wins, losses, valid } = item;
      const won = wins > losses;
      const club = teams.find(team => team.id === opponent);
      return <button type="button" className="history-row" key={match.id} onClick={() => setSelected(item)} aria-haspopup="dialog">
        <span className="match-outcome" data-won={valid ? won : undefined}>{valid ? won ? "胜" : "负" : "待核"}</span>
        <strong className="match-opponent"><TeamLogo club={club}/><span>{club?.name ?? "战队未知"}</span></strong>
        <strong className="match-score">{valid ? <>{wins}<span>:</span>{losses}</> : "—"}</strong>
        <span className="match-league">{leagues.find(l => l.id === match.league)?.name}
          <small>{[match.stage, "BO" + match.bo].filter(Boolean).join(" · ")}</small>
        </span>
        <time dateTime={match.date}>{match.date || "日期未知"}</time>
        <ChevronRight size={15} aria-hidden="true"/>
      </button>;
    })}
    <footer>
      <span>比分左侧为所选战队</span>
      <Pagination label="比赛记录" page={page} pages={Math.ceil(matches.length / size)} onChange={setPage}/>
    </footer>
    {selected && <MatchDetails item={selected} close={() => setSelected(undefined)} {...directory}/>}
  </section>;
}

type Dialog = "team" | "opponent" | "period" | "info";

type HistoryProps = { active: boolean; initialTeam?: string; heroes: Heroes };

export default function TeamHistory({ directory, ...props }: HistoryProps & { directory: ReturnType<typeof useTeamFile<TeamIndex>> }) {
  return directory.data
    ? <TeamResults key={props.initialTeam} index={directory.data} {...props}/>
    : <section className="panel"><TeamFileStatus {...directory}/></section>;
}

const TeamResults = memo(function TeamResults({ active, index, heroes, initialTeam }: HistoryProps & { index: TeamIndex }) {
  const [teamId, setTeamId] = useState<string>();
  const [filter, setFilter] = useState(allMatches);
  const [dialog, setDialog] = useState<Dialog>();
  const team = index.teams.find(t => t.id === (teamId ?? initialTeam)) ?? index.teams[0];
  const source = useTeamFile<HistoryMatch[]>(team.id, active);
  const all = useMemo(() => teamMatches(source.data ?? [], team.id), [source.data, team.id]);
  const matches = useMemo(() => filterMatches(all, filter), [all, filter]);
  const stats = useMemo(() => summarize(matches), [matches]);
  const opponents = new Map<string, number>();
  for (const item of all) opponents.set(item.opponent, (opponents.get(item.opponent) ?? 0) + 1);
  const leagues = new Set(all.map(item => item.match.league));
  const opponent = index.teams.find(t => t.id === filter.opponent);
  const hasDates = filter.start || filter.end;
  const filtered = hasDates || filter.opponent || filter.league;
  const excluded = matches.length - stats.series.count;
  const viewKey = JSON.stringify([team.id, filter]);
  const close = () => setDialog(undefined);
  const reset = () => setFilter(allMatches);
  const period = filter.start && filter.start === filter.end ? filter.start
    : filter.start && filter.end ? filter.start + " – " + filter.end
    : filter.start ? filter.start + " 起" : filter.end ? "至 " + filter.end : "全部日期";

  return <div className="team-history">
    <section className="panel team-overview" aria-label="战队数据查询">
      <header className="team-heading">
        <button type="button" className="club-heading" aria-haspopup="dialog" aria-label={`切换战队，当前${team.name}`}
          onClick={() => setDialog("team")}>
          <span className="club-emblem"><TeamLogo club={team}/></span>
          {team.name}<ChevronDown size={18} aria-hidden="true"/>
        </button>
        <div className="team-coverage">
          <span>收录至 {index.lastDay}</span>
          <button type="button" className="text-button" aria-haspopup="dialog" onClick={() => setDialog("info")}>
            <Info size={14} aria-hidden="true"/>统计说明
          </button>
        </div>
      </header>
      <div className="team-filters">
        <label className="league-choice" data-filtered={!!filter.league || undefined}>
          <Trophy size={15} aria-hidden="true"/>
          <select className="branded-select" aria-label="筛选赛事" value={filter.league}
            onChange={e => setFilter({ ...filter, league: e.target.value })}>
            <option value="">全部赛事</option>
            {index.leagues.filter(l => leagues.has(l.id)).map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
          </select>
        </label>
        <button type="button" className="stats-filter" aria-haspopup="dialog" data-filtered={!!opponent || undefined}
          onClick={() => setDialog("opponent")}>
          {opponent ? <TeamLogo club={opponent}/> : <UsersRound size={16} aria-hidden="true"/>}
          <span>{opponent?.name ?? "全部对手"}</span><ChevronDown size={15} aria-hidden="true"/>
        </button>
        <button type="button" className="stats-filter period-choice" aria-haspopup="dialog" title={period}
          data-filtered={!!hasDates || undefined} onClick={() => setDialog("period")}>
          <CalendarDays size={15} aria-hidden="true"/><span>{period}</span><ChevronDown size={15} aria-hidden="true"/>
        </button>
        <button type="button" className="text-button" disabled={!filtered} onClick={reset}>
          <RotateCcw size={14} aria-hidden="true"/>重置筛选
        </button>
      </div>
      {!source.data ? <TeamFileStatus {...source}/> : matches.length ? <>
        {stats.series.count > 0 && <SummaryStats stats={stats}/>}
        {excluded > 0 && <p className="stats-warning">{excluded} 场比赛的局号或赛果不完整或有冲突，可查看详情，不计入统计。</p>}
      </> : <div className="stats-empty" role="status"><Search size={22} aria-hidden="true"/>
        <strong>没有符合条件的比赛</strong><button className="text-button" type="button" onClick={reset}>清除筛选</button>
      </div>}
    </section>
    {!!matches.length && <div className="stats-layout" key={viewKey}>
      <MatchList matches={matches} index={index} heroes={heroes}/>
      <HeroStats stats={stats} index={index} heroes={heroes}/>
    </div>}
    {dialog === "team" && <TeamPicker title="选择战队" current={team.id} teams={index.teams} onClose={close}
      onChoose={id => { if (id !== team.id) reset(); setTeamId(id); }}/>}
    {dialog === "opponent" && <TeamPicker title="选择对手" current={filter.opponent} fallback="全部对手"
      teams={index.teams.filter(t => opponents.has(t.id)).map(t => ({ ...t, matches: opponents.get(t.id)! })).sort(compareClubs)}
      onClose={close}
      onChoose={id => setFilter({ ...filter, opponent: id })}/>}
    {dialog === "period" && <PeriodPicker filter={filter} close={close}
      apply={(start, end) => { setFilter({ ...filter, start, end }); close(); }}/>}
    {dialog === "info" && <Sheet title="统计说明" close={close}>
      <p>KPL-Dataset 人工核验版 · {index.firstDay} 至 {index.lastDay}，共 {index.leagues.length} 项赛事、{index.teams.length} 支战队。按赛事库中的战队 ID 区分同名队伍。</p>
      {index.kplSeason && <p>KPL 战队按{index.kplSeason}参赛名单分组。选择对手时，场次为两队在完整收录范围内的交手次数。</p>}
      <p>系列赛按场计数，小局按每局实际蓝红方归属计算。局号重复、缺失或比分异常的系列赛仅展示详情。近况只看筛选范围内最近的有效系列赛。</p>
      <p>英雄出场和胜率来自最终阵容，包含巅峰对决。禁用占比为该英雄被本队禁用的局数除以本队有可识别禁用记录的局数。空 Ban 表示该禁用位未禁用英雄。整局只有空 Ban 的一方不计入该局的禁用统计。</p>
      <p>历史数据仅供复盘，选择战队不会改变模拟 BP 的禁选规则。</p>
    </Sheet>}
  </div>;
});

function RecordStat({ title, score, side, unit }: {
  title: string; score: Summary["series"]; side?: string; unit: string;
}) {
  const { count, wins } = score;
  return <div className="record-stat" data-side={side}>
    <dt>{side && <i/>}{title}</dt>
    <dd>{percent(wins, count)}</dd>
    <dd><span>{count}{unit}</span><span>{wins}胜 {count - wins}负</span></dd>
  </div>;
}

function SummaryStats({ stats }: { stats: Summary }) {
  const wins = stats.recent.filter(Boolean).length;
  return <dl className="record-stats" aria-label="战绩概览">
    <RecordStat title="系列赛胜率" score={stats.series} unit="场"/>
    <RecordStat title="小局胜率" score={stats.games} unit="局"/>
    <RecordStat title="蓝方胜率" score={stats.blue} unit="局" side="blue"/>
    <RecordStat title="红方胜率" score={stats.red} unit="局" side="red"/>
    <div className="recent-form">
      <dt>近 {stats.recent.length} 场系列赛</dt>
      <dd className="form-strip">
        {stats.recent.map((won, i) => <span data-won={won} key={i}>{won ? "胜" : "负"}</span>)}
      </dd>
      <dd>{wins} 胜 {stats.recent.length - wins} 负<span>左侧为最近一场</span></dd>
    </div>
  </dl>;
}

function TeamHero({ id, index, heroes }: Directory & { id: string }) {
  const hero = heroes.get(id);
  const name = index.heroes[id] || hero?.name || "未知英雄";
  return <span className="history-hero">
    {hero ? <Portrait hero={hero}/> : <span className="portrait portrait-fallback" aria-hidden="true">{name[0]}</span>}
    <span>{name}</span>
  </span>;
}

function HeroStats({ stats, ...directory }: Directory & { stats: Summary }) {
  const [bans, setBans] = useState(false);
  const [page, setPage] = useState(0);
  const items = bans ? stats.bans : stats.picks;
  const size = 7;
  const start = page * size;
  return <section className="panel team-heroes" aria-label="英雄统计">
    <header className="panel-heading">
      <h2><ChartNoAxesColumn size={18} aria-hidden="true"/>英雄统计</h2>
      <div className="stat-switch" role="group" aria-label="统计类型">
        {["选用", "禁用"].map((label, i) => <button type="button" aria-pressed={bans === !!i} key={label}
          onClick={() => { setBans(!!i); setPage(0); }}>{label}</button>)}
      </div>
    </header>
    {items.length ? <>
      <div className="hero-stat-row stat-columns"><span>英雄</span><span>{bans ? "本队禁用" : "出场次数"}</span><span>{bans ? "禁用占比" : "小局胜率"}</span></div>
      <ol className="stat-ranks" start={start + 1}>
        {items.slice(start, start + size).map(({ id, count, wins }, i) =>
          <li key={id} className="hero-stat-row">
            <div><small>{start + i + 1}</small><TeamHero id={id} {...directory}/></div>
            <div className="hero-frequency"><i><span style={{ width: `${100 * count / items[0].count}%` }}/></i><span>{count}</span></div>
            <span>{bans ? percent(count, stats.knownBans) : percent(wins, count)}</span>
          </li>)}
      </ol>
      <footer>
        <span>{bans ? `${stats.knownBans} 局禁用了英雄` : `共 ${items.length} 名英雄`}</span>
        <Pagination label="英雄统计" page={page} pages={Math.ceil(items.length / size)} onChange={setPage}/>
      </footer>
    </> : <p className="stats-empty">{bans ? "这些小局没有可核对的禁用记录。" : "暂无可统计的阵容。"}</p>}
  </section>;
}

function LineupDetails({ league, lineup, side, won, ...directory }: Directory & {
  league: string; lineup: Lineup; side: "blue" | "red"; won: boolean;
}) {
  const club = directory.index.teams.find(t => t.id === lineup.team);
  return <section className="history-lineup" data-side={side}>
    <h3><span>{side === "blue" ? "蓝方" : "红方"}</span>
      <b><TeamLogo club={club}/>{club?.name ?? "战队未知"}</b>
      {won && <strong><Trophy size={14} aria-hidden="true"/>胜</strong>}
    </h3>
    {lineup.picks.map(([id, player, lane]) => <div className="match-player" key={id}>
      <TeamHero id={id} {...directory}/>
      <div className="match-person">
        <span>{player || "选手未知"}<small>{lane || "分路未知"}</small></span>
        {player && <PlayerPortrait league={league} team={lineup.team} name={player}/>}
      </div>
    </div>)}
    {!!lineup.bans.length && <div className="history-bans">
      <strong><Ban size={13} aria-hidden="true"/>禁用</strong>
      {lineup.bans.map(id => id ? directory.index.heroes[id] : "空 Ban").join("、")}
    </div>}
  </section>;
}

function MatchDetails({ item, close, ...directory }: Directory & { item: TeamMatch; close: () => void }) {
  const [current, setCurrent] = useState(0);
  const { match } = item;
  const game = match.games[current];
  const league = directory.index.leagues.find(l => l.id === match.league)?.name;
  const clubName = (id: string | null) => directory.index.teams.find(t => t.id === id)?.name ?? "战队未知";
  const score = item.valid ? `${item.wins} : ${item.losses}` : "vs";
  const title = `${clubName(item.team)}  ${score}  ${clubName(item.opponent)}`;
  function gameLabel(round: HistoryMatch["games"][number]) {
    const sameNumber = match.games.filter(g => g.number === round.number);
    const label = round.number == null ? "局号未知" : `第 ${round.number} 局`;
    return sameNumber.length === 1 ? label : `${label} · 记录 ${sameNumber.indexOf(round) + 1}`;
  }
  const coverage = game.coverage === "blind_pick" ? "巅峰对决 · 双方盲选，无禁用"
    : game.coverage === "missing" ? "仅有最终阵容，未收录禁用"
    : game.coverage === "partial" ? "禁选仅部分可核实" : "按分路展示最终阵容";
  return <Sheet wide title={title} close={close}>
    <div className="series-caption">{[match.date, league, match.stage, "BO" + match.bo].filter(Boolean).join(" · ")}</div>
    <div className="game-tabs" role="group" data-flagged={!item.valid || undefined}
      aria-label={`查看小局，胜负以${clubName(item.team)}为准`}>
      {item.games.map(({ game: round, won }, i) => <button type="button" key={round.id}
        onClick={() => setCurrent(i)} aria-pressed={current === i}>
        {gameLabel(round)}{item.valid && <span data-won={won}>{won ? "胜" : "负"}</span>}
      </button>)}
    </div>
    {!item.valid && <p className="stats-warning">局号或赛果不完整或有冲突，本场不计入统计。</p>}
    <div className="match-caption">
      <span>{coverage}</span>
      {game.seconds != null && <span><Clock3 size={13} aria-hidden="true"/>{Math.floor(game.seconds / 60)}:{String(game.seconds % 60).padStart(2, "0")}</span>}
    </div>
    <div className="history-lineups">
      <LineupDetails league={match.league} side="blue" lineup={game.blue} won={game.winner === 1} {...directory}/>
      <LineupDetails league={match.league} side="red" lineup={game.red} won={game.winner === 2} {...directory}/>
    </div>
    <footer>
      <span>{game.bansOrdered ? "各队禁用按手次排列"
        : game.blue.bans.length || game.red.bans.length ? "禁用名单不表示操作顺序" : ""}</span>
      <a href={`https://prod.comp.smoba.qq.com/leaguesite/battle/open?battle_id=${encodeURIComponent(game.id)}`}
        target="_blank" rel="noreferrer">腾讯原始记录<ExternalLink size={13} aria-hidden="true"/></a>
    </footer>
  </Sheet>;
}
