import { useEffect, useRef, useState } from "react";
import { ChartColumn, Grid2X2, LayoutDashboard, MessagesSquare, UsersRound } from "lucide-react";
import { GameBadge } from "../ui/GameBadge";
import { useSlidingIndicator } from "../ui/useSlidingIndicator";
import markUrl from "./mark.svg?no-inline";

export const brand = "KPL-BPMind";
export const pageName = { bp: "BP 模拟", ai: "AI 辅助", heroes: "英雄图鉴", teams: "战队数据", analytics: "赛事分析" };
export type Tab = keyof typeof pageName;

function currentPage(): Tab {
  const hash = location.hash.slice(1);
  return hash === "ai" || hash === "heroes" || hash === "teams" || hash === "analytics" ? hash : "bp";
}

export function useNavigation() {
  const [tab, setTab] = useState(currentPage);
  const title = pageName[tab];
  useEffect(() => {
    document.title = `${title} · ${brand}`;
  }, [title]);

  useEffect(() => {
    const restorePage = () => {
      if (location.hash === "#content") return;
      const next = currentPage();
      if (next === "bp" && location.hash && location.hash !== "#bp") {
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
  }, [tab]);

  function navigate(next: Tab) {
    if (tab !== next) window.history.pushState(null, "", "#" + next);
    setTab(next);
  }

  return { tab, title, navigate };
}

export function Navigation({ tab, navigate, catalog }: {
  tab: Tab; navigate: (next: Tab) => void;
  catalog: { season?: string; gameVersion?: string } | null;
}) {
  const navRef = useRef<HTMLElement>(null);
  const navGlide = useSlidingIndicator(navRef, tab, 'button[aria-current="page"]');
  return <header className="topbar"><div className="top-inner">
      <div className="brand"><img src={markUrl} alt="" width="24" height="24" /><span>{brand}</span></div>
      <nav ref={navRef} data-glide-ready={navGlide.ready ? "true" : undefined} aria-label="主导航">
        {navGlide.ready && <span className={`tab-glide${navGlide.animate ? " animate" : ""}`} style={navGlide.style} aria-hidden="true" />}
        <button type="button" className={tab === "bp" ? "active" : ""} aria-current={tab === "bp" ? "page" : undefined} onClick={() => navigate("bp")}><LayoutDashboard size={14} aria-hidden="true" />{pageName.bp}</button>
        <button type="button" className={tab === "ai" ? "active" : ""} aria-current={tab === "ai" ? "page" : undefined}
          onClick={() => navigate("ai")}><MessagesSquare size={14} aria-hidden="true"/>{pageName.ai}</button>
        <button type="button" className={tab === "teams" ? "active" : ""} aria-current={tab === "teams" ? "page" : undefined} onClick={() => navigate("teams")}><UsersRound size={14} aria-hidden="true"/>{pageName.teams}</button>
        <button type="button" className={tab === "analytics" ? "active" : ""} aria-current={tab === "analytics" ? "page" : undefined}
          onClick={() => navigate("analytics")}><ChartColumn size={14} aria-hidden="true"/>{pageName.analytics}</button>
        <button type="button" className={tab === "heroes" ? "active" : ""} aria-current={tab === "heroes" ? "page" : undefined} onClick={() => navigate("heroes")}><Grid2X2 size={14} aria-hidden="true"/>{pageName.heroes}</button></nav>
      <GameBadge season={catalog?.season} gameVersion={catalog?.gameVersion}/>
    </div></header>;
}
