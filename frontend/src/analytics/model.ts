export type Tournament = {
  league: string; name: string; start: string; end: string;
  blue: number; series: number; games: number; regular: number; blind: number; pool_known: number;
  entrants: number; kpl_teams: number; kpl_players: number; hero_count: number; invalid_time_series: number;
};

export type BPCounts = Readonly<Record<string, number>>;

export type HeroStats = {
  hero: string; name: string; picks: number; bans: number; wins: number; blue_picks: number;
  first_picks: number; eligible_first_picks: number; available_first: number; blind_picks: number; blind_wins: number;
};
type Score = { games: number; wins: number };
export type TeamStats = Score & {
  team: string; name: string; series: number; series_wins: number; rosters: number; changes_in_series: number;
};
export type PlayerStats = Score & {
  team: string; player: string; main_lane: string; regular: number; pool_size: number; effective_pool: number | null;
};
type Pair = [left: string, right: string, games: number, leftWins: number];
export type Report = {
  heroes: HeroStats[]; teams: TeamStats[]; players: PlayerStats[];
  mastery: (Score & { team: string; player: string; hero: string; lane: string })[];
  allies: Pair[]; opponents: Pair[];
};

export function partners(rows: Pair[], hero: string, opponents: boolean) {
  const result = [];
  for (const [left, right, games, wins] of rows) {
    if (left !== hero && right !== hero) continue;
    result.push({ id: left === hero ? right : left, games, wins: opponents && right === hero ? games - wins : wins });
  }
  return result.sort((a, b) => b.games - a.games || b.wins - a.wins);
}

export function rank<T>(rows: T[], value: (row: T) => number | null, descending: boolean) {
  return [...rows].sort((a, b) => {
    const x = value(a), y = value(b);
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    return descending ? y - x : x - y;
  });
}
