export type Club = { id: string; name: string; logo?: string; pinyin?: string; matches: number; kpl: boolean };
export type TeamIndex = {
  teams: Club[];
  kplSeason: string;
  leagues: { id: string; name: string }[];
  heroes: Record<string, string>;
  firstDay: string;
  lastDay: string;
};

const byName = new Intl.Collator("zh-CN-u-co-pinyin", { sensitivity: "base", numeric: true });
function normalize(value: string) {
  return value.normalize("NFKC").toLowerCase().replace(/[.\s·-]/g, "");
}

export function compareClubs(a: Club, b: Club) {
  if (a.kpl !== b.kpl) return a.kpl ? -1 : 1;
  if (!a.kpl && a.matches !== b.matches) return b.matches - a.matches;
  return byName.compare(normalize(a.pinyin ?? a.name), normalize(b.pinyin ?? b.name)) || byName.compare(a.id, b.id);
}

export function matchesClub(team: Club, query: string) {
  const term = normalize(query);
  if (team.id.includes(term) || normalize(team.name).includes(term)) return true;
  if (!team.pinyin) return false;
  const initials = team.pinyin.split(" ").map(part => /^[A-Z]/.test(part) ? part : part[0]).join("");
  return normalize(team.pinyin).includes(term) || normalize(initials).includes(term);
}

export type Appearance = [heroId: string, player: string | null, lane: string | null];
export type Lineup = { team: string | null; name?: string; picks: Appearance[]; bans: (string | null)[] };
export type HistoryGame = {
  id: string; // Stable game_key, including report-only games.
  battleId: string | null;
  sourceUrl: string;
  number: number | null;
  seconds: number | null;
  coverage: "blind_pick" | "count_complete" | "missing" | "partial";
  bansOrdered: boolean;
  winner: 1 | 2 | null;
  blue: Lineup;
  red: Lineup;
};
export type HistoryMatch = {
  id: string;
  matchId: string | null;
  unregisteredName?: string;
  league: string;
  stage: string | null;
  date: string;
  bo: number;
  flagged: boolean;
  games: HistoryGame[];
};
export type HistoryFilter = { league: string; opponent: string; start: string; end: string };
export const allMatches: HistoryFilter = { league: "", opponent: "", start: "", end: "" };

export function matchTeams(match: HistoryMatch) {
  const ids = new Set<string>();
  for (const { blue, red } of match.games) {
    if (blue.team) ids.add(blue.team);
    if (red.team) ids.add(red.team);
  }
  return [...ids];
}

export function teamMatches(matches: HistoryMatch[], team: string) {
  return matches.map(match => {
    const ids = matchTeams(match);
    // A reported name without an ID identifies an opponent only inside this series.
    const opponentName = ids.length === 1 ? match.unregisteredName : undefined;
    const opponent = ids.find(id => id !== team) ?? (opponentName ? `match:${match.id}` : "");
    const games = match.games.map(game => {
      const blue = game.blue.team === team;
      return { game, lineup: blue ? game.blue : game.red, blue, won: game.winner === (blue ? 1 : 2) };
    });
    const wins = games.filter(g => g.won).length;
    const losses = games.length - wins;
    // Do not reconstruct a score from missing, conflicting or duplicated game slots.
    const valid = !match.flagged && ids.includes(team) && (ids.length === 2 || !!opponentName)
      && games.every(({ game, lineup, blue }, i) => {
        const rival = blue ? game.red : game.blue;
        return game.number === i + 1 && (game.winner === 1 || game.winner === 2) && lineup.team === team &&
          (opponentName ? rival.team === null && rival.name === opponentName : rival.team === opponent);
      })
      && Math.max(wins, losses) === Math.floor(match.bo / 2) + 1 && wins !== losses
      && games.at(-1)?.won === (wins > losses);
    return { match, team, opponent, opponentName, games, wins, losses, valid };
  });
}

export type TeamMatch = ReturnType<typeof teamMatches>[number];

export function filterMatches(matches: TeamMatch[], filter: HistoryFilter) {
  return matches.filter(({ match, opponent }) =>
    (!filter.league || match.league === filter.league) &&
    (!filter.opponent || opponent === filter.opponent) &&
    (!filter.start || match.date >= filter.start) &&
    (!filter.end || (!!match.date && match.date <= filter.end)));
}

type Score = { wins: number; count: number };
export function percent(wins: number, count: number) {
  return count ? (100 * wins / count).toFixed(1) + "%" : "—";
}

export function summarize(matches: TeamMatch[]) {
  const series = { wins: 0, count: 0 };
  const blue = { wins: 0, count: 0 };
  const red = { wins: 0, count: 0 };
  const picks = new Map<string, Score>();
  const bans = new Map<string, Score>();
  const recent: boolean[] = [];
  let knownBans = 0;

  function record(map: Map<string, Score>, hero: string, won: boolean) {
    const score = map.get(hero) ?? { wins: 0, count: 0 };
    score.wins += Number(won);
    score.count++;
    map.set(hero, score);
  }

  for (const item of matches) {
    if (!item.valid) continue;
    const wonSeries = item.wins > item.losses;
    series.count++;
    series.wins += Number(wonSeries);
    if (recent.length < 10) recent.push(wonSeries);
    for (const { lineup, won, blue: onBlue } of item.games) {
      const side = onBlue ? blue : red;
      side.count++;
      side.wins += Number(won);
      for (const [id] of lineup.picks) record(picks, id, won);
      if (lineup.bans.some(Boolean)) knownBans++;
      for (const id of new Set(lineup.bans)) if (id) record(bans, id, won);
    }
  }
  function rank(map: Map<string, Score>) {
    return Array.from(map, ([id, score]) => ({ id, ...score }))
      .sort((a, b) => b.count - a.count || a.id.localeCompare(b.id));
  }
  const games = { wins: blue.wins + red.wins, count: blue.count + red.count };
  return { series, games, blue, red, recent, picks: rank(picks), bans: rank(bans), knownBans };
}
