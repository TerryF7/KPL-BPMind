import { useState } from "react";
import { ArrowUpDown, Ban, ChevronRight, Clock3, ExternalLink, Swords, Trophy } from "lucide-react";
import { Pagination } from "../ui/Pagination";
import { PlayerPortrait } from "./PlayerPortrait";
import { TeamLogo } from "./TeamPicker";
import { Sheet, TeamHero, type Directory } from "./HistoryShared";
import type { HistoryMatch, Lineup, TeamMatch } from "./teamHistoryModel";

export function MatchList({ matches, ...directory }: Directory & { matches: TeamMatch[] }) {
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
        <strong className="match-opponent"><TeamLogo club={club}/><span>{club?.name ?? item.opponentName ?? "战队未知"}</span></strong>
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

function LineupDetails({ league, lineup, side, won, ...directory }: Directory & {
  league: string; lineup: Lineup; side: "blue" | "red"; won: boolean;
}) {
  const club = directory.index.teams.find(t => t.id === lineup.team);
  return <section className="history-lineup" data-side={side}>
    <h3><span>{side === "blue" ? "蓝方" : "红方"}</span>
      <b><TeamLogo club={club}/>{club?.name ?? lineup.name ?? "战队未知"}</b>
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
  const title = `${clubName(item.team)}  ${score}  ${item.opponentName ?? clubName(item.opponent)}`;
  function gameLabel(round: HistoryMatch["games"][number]) {
    const sameNumber = match.games.filter(g => g.number === round.number);
    const label = round.number == null ? "局号未知" : `第 ${round.number} 局`;
    return sameNumber.length === 1 ? label : `${label} · 记录 ${sameNumber.indexOf(round) + 1}`;
  }
  const coverage = game.coverage === "blind_pick" ? "巅峰对决 · 双方盲选，无禁用"
    : game.coverage === "missing" ? "仅有最终阵容，未收录禁用"
    : game.coverage === "partial" ? "禁选仅部分可核实"
    : [...game.blue.picks, ...game.red.picks].every(p => p[2]) ? "按分路展示最终阵容" : "最终阵容 · 分路未完整收录";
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
      <a href={game.sourceUrl} target="_blank" rel="noreferrer">
        {game.battleId ? "腾讯原始记录" : "腾讯战报"}<ExternalLink size={13} aria-hidden="true"/>
      </a>
    </footer>
  </Sheet>;
}
