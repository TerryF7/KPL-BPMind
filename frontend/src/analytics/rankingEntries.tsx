import type { ReactNode } from "react";
import { ChartNoAxesColumn, Shield, UsersRound } from "lucide-react";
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
export const rankingModes = [
  {
    id: "heroes", title: "英雄", icon: ChartNoAxesColumn, placeholder: "搜索英雄、拼音或首字母",
    scope: "普通局", unit: "名",
    columns: { bpRate: "BP 率", picks: "选用", bans: "禁用", winRate: "选用胜率", firstPicks: "一抢次数" },
  },
  {
    id: "teams", title: "战队", icon: Shield, placeholder: "搜索战队",
    scope: "本届赛事", unit: "支",
    columns: { winRate: "小局胜率", games: "小局", seriesRate: "系列赛胜率", series: "场次" },
  },
  {
    id: "players", title: "选手", icon: UsersRound, placeholder: "搜索选手、战队或分路",
    scope: "本届赛事", unit: "名",
    columns: { games: "出场局数", wins: "胜局", winRate: "胜率", pool: "英雄池", effectivePool: "有效英雄池" },
  },
] as const;
export type RankingMode = typeof rankingModes[number];
type Detail = { id: string; label: ReactNode; wins: number; games: number };
type Cell = { value: number | null; content: ReactNode };

export type Entry<Column extends string = string> = {
  id: string; name: string; icon: ReactNode; subtitle?: string; match: boolean;
  cells: Record<Column, Cell>;
  facts: [string, string][];
  groups: { title: string; rows: () => Detail[] }[];
};

function cell(value: number | null, content: ReactNode = value ?? "—"): Cell {
  return { value, content };
}

function rate(wins: number, games: number, render: (n: number, total: number) => ReactNode = score) {
  return cell(games ? wins / games : null, render(wins, games));
}

function bar(n: number, total: number, label = percent(n, total)) {
  return <span className="event-bar"><i aria-hidden="true"><i style={{ width: total ? percent(n, total) : "0%" }}/></i>{label}</span>;
}

export function score(wins: number, games: number) {
  return <span className="event-score">{percent(wins, games)}{!!games && <small>{wins} / {games}</small>}</span>;
}

export function entries({ catalog, clubs, event, report }: RankingProps, mode: RankingMode, query: string): Entry[] {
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
  if (mode.id === "heroes") {
    function related(hero: string, relation: "allies" | "opponents") {
      return partners(report[relation], hero, relation === "opponents")
        .map(p => ({ ...p, label: <>{portrait(p.id)}{heroes.get(p.id)}</> }));
    }
    const matches = new Set(filterPool(catalog?.entries ?? [], term, "", "全部").map(item => item.hero.id));
    return report.heroes.map<Entry<keyof typeof mode.columns>>(h => ({
      id: h.hero, name: h.name, icon: portrait(h.hero), match: h.name.includes(term) || matches.has(h.hero),
      cells: {
        bpRate: rate(h.picks + h.bans, event.regular, bar), picks: cell(h.picks), bans: cell(h.bans),
        winRate: rate(h.wins, h.picks), firstPicks: cell(h.first_picks),
      },
      facts: [["蓝方选用", h.blue_picks + " 局"], ["红方选用", h.picks - h.blue_picks + " 局"],
        ["已知池一抢 / 可抢", h.available_first ? `${h.eligible_first_picks} / ${h.available_first}` : "—"],
        ["巅峰对决", `${h.blind_picks} 次 · ${h.blind_wins} 胜`]],
      groups: [
        { title: "同队搭配", rows: () => related(h.hero, "allies") },
        { title: "对方选用", rows: () => related(h.hero, "opponents") },
      ],
    }));
  }
  if (mode.id === "teams") return report.teams.map<Entry<keyof typeof mode.columns>>(t => ({
    id: t.team, name: teamLabel(t.team, t.name), icon: <TeamLogo club={club(t.team)}/>, match: matchTeam(t.team),
    cells: {
      winRate: rate(t.wins, t.games, bar), games: cell(t.games),
      seriesRate: rate(t.series_wins, t.series), series: cell(t.series),
    },
    facts: [["小局战绩", `${t.wins} 胜 ${t.games - t.wins} 负`], ["系列赛", `${t.series_wins} 胜 ${t.series - t.series_wins} 负`],
      ["五人组", t.rosters + " 组"], ["场内换人", t.changes_in_series + " 次"]],
    groups: [{
      title: "出场选手",
      rows: () => report.players.filter(p => p.team === t.team)
        .map(p => ({ ...p, id: p.player, label: <>
          <PlayerPortrait league={event.league} team={p.team} name={p.player}/>
          {p.player}<small>{p.main_lane}</small>
        </> })),
    }],
  }));
  const max = Math.max(0, ...report.players.map(p => p.games));
  return report.players.map<Entry<keyof typeof mode.columns>>(p => ({
    id: p.team + "/" + p.player, name: p.player, subtitle: teamLabel(p.team, teams.get(p.team) ?? p.team),
    icon: <PlayerPortrait league={event.league} team={p.team} name={p.player}/>,
    match: matchTeam(p.team) || p.player.toLowerCase().includes(term) || p.main_lane.includes(term),
    cells: {
      games: cell(p.games, bar(p.games, max, String(p.games))), wins: cell(p.wins), winRate: rate(p.wins, p.games, percent),
      pool: cell(p.pool_size), effectivePool: cell(p.effective_pool, p.effective_pool?.toFixed(1)),
    },
    facts: [["主要分路", p.main_lane], ["出场战绩", `${p.wins} 胜 ${p.games - p.wins} 负`],
      ["普通局", p.regular + " 局"], ["使用英雄", p.pool_size + " 名"]],
    groups: [{
      title: "分路英雄池",
      rows: () => report.mastery.filter(m => m.team === p.team && m.player === p.player)
        .map(m => ({ ...m, id: m.hero + "/" + m.lane, label: <>{portrait(m.hero)}{heroes.get(m.hero)}<small>{m.lane}</small></> })),
    }],
  }));
}
