import { useState } from "react";
import { playerAvatar } from "./playerPortraits";
import "./player-portrait.css";

export function PlayerPortrait({ league, team, name }: { league: string; team: string | null; name: string }) {
  const avatar = playerAvatar(league, team, name);
  const [failed, setFailed] = useState<string>();
  if (!avatar || avatar === failed) {
    return <span className="player-portrait" aria-hidden="true">{Array.from(name)[0] || "?"}</span>;
  }
  return <img className="player-portrait" alt="" width={54} height={54} src={avatar}
    loading="lazy" decoding="async" referrerPolicy="no-referrer" onError={() => setFailed(avatar)}/>;
}
