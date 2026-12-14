import profiles from "../data/profiles/players.json" with { type: "json" };

// Match verified Tencent game or tournament portraits to the specific roster, never to a name alone.
const portraits = new Map<string, string>();
for (const { name, avatar, teams } of profiles) {
  for (const [team, events] of Object.entries(teams)) {
    for (const league of events ?? []) portraits.set(`${league}/${team}/${name}`, avatar);
  }
}

export function playerAvatar(league: string, team: string | null, name: string) {
  return team ? portraits.get(`${league}/${team}/${name}`) : undefined;
}
