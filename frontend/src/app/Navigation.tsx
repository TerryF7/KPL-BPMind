import { type ReactNode, useEffect, useRef, useState } from "react";
import { ChartColumn, Grid2X2, LayoutDashboard, UsersRound } from "lucide-react";
import { GameBadge } from "../ui/GameBadge";
import { useSlidingIndicator } from "../ui/useSlidingIndicator";
import markUrl from "../mark.svg?no-inline";

export const brand = "KPL-BPMind";
export const pageName = { bp: "BP 模拟", heroes: "英雄图鉴", teams: "战队数据", analytics: "赛事分析" };
export type Tab = keyof typeof pageName | "extension";

type Extension = { hash: string; title: string; icon: ReactNode };

function currentPage(extraHash?: string): Tab {
  const hash = location.hash.slice(1);
  if (hash === extraHash) return "extension";
  return hash === "heroes" || hash === "teams" || hash === "analytics" ? hash : "bp";
}

export function useNavigation(extension?: Extension) {
  const [tab, setTab] = useState(() => currentPage(extension?.hash));
  const title = tab === "extension" ? extension?.title : pageName[tab];
  useEffect(() => {
    document.title = `${title} · ${brand}`;
  }, [title]);

  useEffect(() => {
    const restorePage = () => {
      if (location.hash === "#content") return;
      const next = currentPage(extension?.hash);
      // A local-only bookmark should resolve to a shareable simulator URL on Pages.
      if (!extension?.hash && next === "bp" && location.hash && location.hash !== "#bp") {
        window.history.replaceState(window.history.state, "", "#bp");
      }
      if (next === tab) return;
      // A modal in a retained tab would leave the new page inert after Back or Forward.
      document.querySelectorAll<HTMLDialogElement>("#root dialog[open]").forEach(dialog => dialog.close());
      setTab(next);
    };
    restorePage();
    window.addEventListener("popstate", restorePage);
    window.addEventListener("hashchange", restorePage);
    return () => {
      window.removeEventListener("popstate", restorePage);
      window.removeEventListener("hashchange", restorePage);
    };
  }, [tab, extension?.hash]);

  function navigate(next: Tab) {
    if (tab !== next) window.history.pushState(null, "", "#" + (next === "extension" ? extension?.hash : next));
    setTab(next);
  }

  return { tab, title, navigate };
}

export function Navigation({ tab, navigate, extension, catalog }: {
  tab: Tab; navigate: (next: Tab) => void; extension?: Extension;
  catalog: { season?: string; gameVersion?: string } | null;
}) {
  const navRef = useRef<HTMLElement>(null);
  const navGlide = useSlidingIndicator(navRef, tab, 'button[aria-current="page"]');
  return <header className="topbar"><div className="top-inner" data-local={extension ? true : undefined}>
      <div className="brand"><img src={markUrl} alt="" width="24" height="24" /><span>{brand}</span></div>
      <nav ref={navRef} data-glide-ready={navGlide.ready ? "true" : undefined} aria-label="主导航">
        {navGlide.ready && <span className={`tab-glide${navGlide.animate ? " animate" : ""}`} style={navGlide.style} aria-hidden="true" />}
        <button type="button" className={tab === "bp" ? "active" : ""} aria-current={tab === "bp" ? "page" : undefined} onClick={() => navigate("bp")}><LayoutDashboard size={14} aria-hidden="true" />{pageName.bp}</button>
        {extension && <button type="button" className={tab === "extension" ? "active" : ""} aria-current={tab === "extension" ? "page" : undefined}
          onClick={() => navigate("extension")}>{extension.icon}{extension.title}</button>}
        <button type="button" className={tab === "teams" ? "active" : ""} aria-current={tab === "teams" ? "page" : undefined} onClick={() => navigate("teams")}><UsersRound size={14} aria-hidden="true"/>{pageName.teams}</button>
        <button type="button" className={tab === "analytics" ? "active" : ""} aria-current={tab === "analytics" ? "page" : undefined}
          onClick={() => navigate("analytics")}><ChartColumn size={14} aria-hidden="true"/>{pageName.analytics}</button>
        <button type="button" className={tab === "heroes" ? "active" : ""} aria-current={tab === "heroes" ? "page" : undefined} onClick={() => navigate("heroes")}><Grid2X2 size={14} aria-hidden="true"/>{pageName.heroes}</button></nav>
      <GameBadge season={catalog?.season} gameVersion={catalog?.gameVersion}/>
    </div></header>;
}
