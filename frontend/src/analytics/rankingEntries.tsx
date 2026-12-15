import type { ReactNode } from "react";
import type { IndexedCatalog } from "../heroes/heroPoolModel";
import type { Club } from "../teams/teamHistoryModel";
import { partners, type Report, type Tournament } from "./model";
import { filterPool } from "../heroes/heroPoolModel";
import { Portrait } from "../heroes/Portrait";
import { PlayerPortrait } from "../teams/PlayerPortrait";
import { TeamLogo } from "../teams/TeamPicker";
import { eventClub, matchesClub, percent } from "../teams/teamHistoryModel";

export type Library = { catalog: IndexedCatalog | null; clubs?: Club[] };
export type RankingProps = Library & { event: Tournament; report: Report };
export type Entry = {
  id: string; name: string; icon: ReactNode; subtitle?: string; match: boolean;
  values: (number | null)[]; cells: ReactNode[];
  facts: [string, string][]; groups: string[];
  detail: (group: number) => { id: string; label: ReactNode; wins: number; games: number }[];
};

function bar(n: number, total: number, label = percent(n, total)) {
  return <span className="event-bar"><i aria-hidden="true"><i style={{ width: percent(n, total) }}/></i>{label}</span>;
}

export function score(wins: number, games: number) {
  return <span className="event-score">{percent(wins, games)}{!!games && <small>{wins} / {games}</small>}</span>;
}

export function entries({ catalog, clubs, event, report }: RankingProps, mode: number, query: string): Entry[] {
  const term = query.trim().toLowerCase();
  const heroes = new Map(report.heroes.map(h => [h.hero, h.name]));
  const teams = new Map(report.teams.map(t => [t.team, t.name]));
  const teamLabel = (id: string, name: string) => id.startsWith("series-") ? name + "（仅本场）" : name;
  const club = (team: string) => eventClub(clubs, team, teams.get(team));
  const matchTeam = (team: string) => {
    const profile = club(team);
    return profile ? matchesClub(profile, term) : team.includes(term) || !!teams.get(team)?.toLowerCase().includes(term);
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
      groups: ["同队搭配", "对方选用"],
      detail: group => partners(group ? report.opponents : report.allies, h.hero, !!group)
        .map(p => ({ ...p, label: <>{portrait(p.id)}{heroes.get(p.id)}</> })),
    }));
  }
  if (mode === 1) return report.teams.map(t => ({
    id: t.team, name: teamLabel(t.team, t.name), icon: <TeamLogo club={club(t.team)}/>, match: matchTeam(t.team),
    values: [t.wins / t.games, t.games, t.series_wins / t.series, t.series],
    cells: [bar(t.wins, t.games), t.games, score(t.series_wins, t.series), t.series],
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
    id: p.team + "/" + p.player, name: p.player, subtitle: teamLabel(p.team, teams.get(p.team) ?? p.team),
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
