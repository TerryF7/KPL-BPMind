export function GameBadge({ season, gameVersion }: { season?: string; gameVersion?: string }) {
  const version = ["国服", season, gameVersion].filter(Boolean).join(" · ");
  return <div className="game-badge" title={`王者荣耀 · ${version}`}>
    <img className="game-icon" src={`${import.meta.env.BASE_URL}game-icons/honor-of-kings.png`}
      alt="" width={24} height={24}/>
    <span className="game-description"><strong>王者荣耀</strong><small>{version}</small></span>
  </div>;
}
