import { lazy, type ComponentType, type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen, ChartColumn, Check, Settings2, Flag,
  Grid2X2, LayoutDashboard, Monitor, RotateCcw, Swords, UsersRound, X,
} from "lucide-react";
import { phaseNames, turns } from "./draft/bpRules";
import {
  correctGameWinner, currentTurns, defaultTeamNames, finishGame, isPeak, newPeakSeries, newSeries, otherTeam, peakLineupSize,
  recordHeroes, recordPeakLineup, restoreSeries, seriesFormats, seriesWinner,
  type BestOf, type Series, type Team,
} from "./draft/series";
import { extensionSeries, restoreSession, serializeSession } from "./draft/simulationSession";
import { draftTurn } from "./draft/turn";
import { fetchCatalog, type Catalog, type Hero } from "./heroes/catalog";
import { HeroPool, type PoolExtras } from "./heroes/HeroPool";
import { heroViewKeys, indexCatalog, resolveSelection, type IndexedCatalog } from "./heroes/heroPoolModel";
import { SimulationTeams, TeamFileStatus, TeamPicker, useTeamFile } from "./teams/TeamPicker";
import { DeferredTab } from "./ui/DeferredTab";
import type { TeamIndex } from "./teams/teamHistoryModel";
import { BPBoard } from "./draft/BPBoard";
import { GameBadge } from "./ui/GameBadge";
import { PeakBoard } from "./draft/PeakBoard";
import { SeriesControls } from "./draft/SeriesControls";
import { SeriesMenu } from "./draft/SeriesMenu";
import { SettingsSwitch } from "./ui/SettingsSwitch";
import { useSlidingIndicator } from "./ui/useSlidingIndicator";
import { lightDismissHandlers, lightDismissProps } from "./ui/dialogDismiss";
import markUrl from "./mark.svg?no-inline";
import "./style.css";

const Analytics = lazy(() => import("./analytics/TournamentAnalytics"));
const TeamHistory = lazy(() => import("./teams/TeamHistory"));
const emptyHeroes = new Map<string, Hero>();
const pageName = { bp: "BP 模拟", heroes: "英雄图鉴", teams: "战队数据", analytics: "赛事分析" };
type Tab = keyof typeof pageName | "extension";

export type ExtensionProps = {
  tab: Tab;
  // Never expose tentative selections or a blind lineup to the host.
  series: Series | null;
  catalog: Catalog | null;
  session: number;
  draftActive: boolean;
  onReturn: () => void;
  children: (slots: { page?: ReactNode; dock?: ReactNode; pool?: PoolExtras }) => ReactNode;
};

type SimulatorProps = {
  extension?: { hash: string; title: string; icon: ReactNode; component: ComponentType<ExtensionProps> };
};

function NoExtension({ children }: ExtensionProps) {
  return children({});
}

function currentPage(extraHash?: string): Tab {
  const hash = location.hash.slice(1);
  if (hash === extraHash) return "extension";
  return hash === "heroes" || hash === "teams" || hash === "analytics" ? hash : "bp";
}

function loadSession(storageKey: string) {
  try {
    return restoreSession(JSON.parse(localStorage.getItem(storageKey) ?? "null"));
  } catch {
    return restoreSession(null);
  }
}

function BPSettings({ series, onConfigure, onPractice, onReturn, onRules, onRestart, canRestart }: {
  series: Series; onConfigure: (format: BestOf, globalBP: boolean) => void;
  onPractice?: () => void; onReturn?: () => void;
  onRules: () => void; onRestart: () => void; canRestart: boolean;
}) {
  return <SeriesMenu label="设置" icon={<Settings2 size={14} aria-hidden="true"/>}>{activate => <>
    <div className="series-settings" role="group" aria-label="系列赛设置">
      <label className="series-format-row">赛制
        <select name="bestOf" className="toolbar-control series-format branded-select" aria-label="赛制" value={series.bestOf}
          disabled={series.peakOnly}
          onChange={event => onConfigure(Number(event.currentTarget.value) as BestOf, series.globalBP)}>
          {seriesFormats.map(format => <option key={format} value={format}>BO{format}</option>)}
        </select>
      </label>
      <SettingsSwitch label="全局 BP" checked={series.globalBP} disabled={series.peakOnly}
        onChange={enabled => onConfigure(series.bestOf, enabled)}/>
    </div>
    <div className="series-operations" role="group" aria-label="其他设置操作">
      {onPractice && <button type="button" className="quiet" onClick={() => activate(onPractice)}><Swords size={16} aria-hidden="true"/>模拟巅峰对决</button>}
      {onReturn && <button type="button" className="quiet" onClick={() => activate(onReturn)}><LayoutDashboard size={16} aria-hidden="true"/>返回常规局</button>}
      <button type="button" className="quiet" onClick={() => activate(onRules)}><BookOpen size={16} aria-hidden="true"/>规则说明</button>
      <button type="button" className="quiet settings-restart" disabled={!canRestart} onClick={() => activate(onRestart)}><RotateCcw size={16} aria-hidden="true"/>重新开始</button>
    </div>
  </>}</SeriesMenu>;
}

const brand = "KPL-BPMind";
const storageKey = "bpmind:kpl-2026-01:series:v1";

export function Simulator({ extension }: SimulatorProps) {
  const Extension = extension?.component ?? NoExtension;
  const [workspace, setWorkspace] = useState(() => loadSession(storageKey));
  const [tab, setTab] = useState(() => currentPage(extension?.hash));
  const title = tab === "extension" ? extension?.title : pageName[tab];
  const [editingTeam, setEditingTeam] = useState<Team>();
  const { teamIds } = workspace;
  const directory = useTeamFile<TeamIndex>("index", tab === "teams" || tab === "analytics" || !!editingTeam || !!teamIds);
  const { clubs, names } = useMemo(() => {
    const A = directory.data?.teams.find(t => t.id === teamIds?.A);
    const B = directory.data?.teams.find(t => t.id === teamIds?.B);
    return { clubs: { A, B }, names: { A: A?.name ?? defaultTeamNames.A, B: B?.name ?? defaultTeamNames.B } };
  }, [directory.data, teamIds]);
  const series = workspace.practice?.series ?? workspace.regular;
  const [historyOpen, setHistoryOpen] = useState(false);
  const [seriesSession, setSeriesSession] = useState(0);
  const [restartWith, setRestartWith] = useState<{ bestOf: BestOf; globalBP: boolean } | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [peakRevealLocked, setPeakRevealLocked] = useState(false);
  const [catalog, setCatalog] = useState<IndexedCatalog | null>(null);
  const [catalogFailed, setCatalogFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState("");
  const [persisted, setPersisted] = useState(true);
  const rules = useRef<HTMLDialogElement>(null);
  const reset = useRef<HTMLDialogElement>(null);
  const draftSearch = useRef<HTMLInputElement>(null);
  const navRef = useRef<HTMLElement>(null);
  const navGlide = useSlidingIndicator(navRef, tab, 'button[aria-current="page"]');
  const { history } = series;
  const winner = seriesWinner(series);
  const peak = isPeak(series);
  const turn = draftTurn(series, names);
  const max = turn?.max ?? 0;
  const canUndo = history.length > 0 && !peak;
  const heroes = catalog?.byId ?? emptyHeroes;
  const selected = useMemo(() => resolveSelection(selectedIds, heroes, series, max),
    [selectedIds, heroes, series, max]);

  function setSeries(next: Series, keepHistoryOpen = false) {
    if (!keepHistoryOpen) setHistoryOpen(false);
    setWorkspace(previous => previous.practice
      ? { ...previous, practice: { ...previous.practice, series: next } }
      : { ...previous, regular: next });
  }

  useEffect(() => {
    document.title = `${title} · ${brand}`;
  }, [title, brand]);

  useEffect(() => {
    const controller = new AbortController();
    fetchCatalog(controller.signal).then(data => {
      if (!controller.signal.aborted) setCatalog(indexCatalog(data));
    }).catch(() => {
      if (!controller.signal.aborted) setCatalogFailed(true);
    });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    try { localStorage.setItem(storageKey, serializeSession(workspace)); setPersisted(true); }
    catch { setPersisted(false); }
  }, [workspace, storageKey]);

  function clearSelection() {
    setSelectedIds([]);
    setError("");
  }

  function configure(bestOf: BestOf, globalBP: boolean) {
    if (bestOf === series.bestOf && globalBP === series.globalBP) return;
    if (workspace.practice) return;
    const replayed = restoreSeries({ ...series, bestOf, globalBP });
    if (replayed.games.length === series.games.length && replayed.history.length === history.length) {
      setSeries(replayed);
      setPeakRevealLocked(false);
      clearSelection();
    } else {
      setRestartWith({ bestOf, globalBP });
      reset.current?.showModal();
    }
  }

  function startPeakSimulation() {
    if (peak || workspace.practice) return;
    setHistoryOpen(false);
    setWorkspace({
      ...workspace,
      regular: series,
      practice: { series: newPeakSeries(series.blueTeam, series.bestOf), returnSelection: selected.map(hero => hero.id) },
    });
    setPeakRevealLocked(false);
    clearSelection();
  }

  function returnToRegular() {
    if (!workspace.practice) return;
    setHistoryOpen(false);
    setSelectedIds(workspace.practice.returnSelection);
    setWorkspace({ ...workspace, practice: null });
    setPeakRevealLocked(false);
    setError("");
  }

  const toggleHero = useCallback((hero: Hero) => {
    setError("");
    setSelectedIds(ids => {
      if (ids.includes(hero.id)) return ids.filter(id => id !== hero.id);
      return max === 1 ? [hero.id] : [...ids, hero.id];
    });
  }, [max]);

  function removePeakHero(heroId: string) {
    setError("");
    setSelectedIds(ids => ids.filter(id => id !== heroId));
  }

  function confirmSelection(fromKeyboard: boolean) {
    if (!turn || selected.length < turn.min) return false;
    try {
      const next = peak ? recordPeakLineup(series, turn.side, selected) : recordHeroes(series, selected);
      setSeries(next);
      clearSelection();
      if (next.history.length === currentTurns(next).length) {
        requestAnimationFrame(() => document.getElementById("series-result-title")?.focus());
      } else if (fromKeyboard) {
        // Blind picks remount the pool with empty filters when the acting side changes.
        requestAnimationFrame(() => draftSearch.current?.focus());
      }
      return true;
    } catch (cause) {
      const fallback = peak ? "无法锁定巅峰对决阵容。" : "无法记录该行动。";
      setError(cause instanceof Error ? cause.message : fallback);
      return false;
    }
  }

  function reopenPeakBlue() {
    if (!peak || turn?.side !== "red" || !peakRevealLocked) return;
    setSeries({ ...series, history: [] });
    setSelectedIds(history.slice(0, peakLineupSize).map(action => action.heroId));
    setError("");
  }

  function chooseSide(blueTeam: Team) {
    if (history.length || winner || blueTeam === series.blueTeam) return;
    setSeries({ ...series, blueTeam });
    clearSelection();
  }

  function settle(team: Team) {
    try {
      setSeries(finishGame(series, team));
      setPeakRevealLocked(false);
      clearSelection();
    } catch (e) { setError(e instanceof Error ? e.message : "无法确认本局胜方。"); }
  }

  function correctResult(gameIndex: number, team: Team) {
    const next = correctGameWinner(series, gameIndex, team);
    if (isPeak(next) !== peak || seriesWinner(next) !== winner) {
      setPeakRevealLocked(false);
      clearSelection();
    }
    setSeries(next, !(winner && !seriesWinner(next)));
  }

  function undo() {
    if (!canUndo) return;
    setSeries({ ...series, history: history.slice(0, -1) });
    clearSelection();
  }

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

  function navigate(next: typeof tab) {
    if (tab !== next) window.history.pushState(null, "", "#" + (next === "extension" ? extension?.hash : next));
    setTab(next);
  }

  const bpVisible = tab === "bp" && !winner;
  const viewKeys = heroViewKeys(series, seriesSession);
  const catalogStatus = !catalog && <section className="panel catalog-status" aria-live="polite"><Grid2X2 size={24} aria-hidden="true"/>
      <h2>{catalogFailed ? "英雄图鉴暂不可用" : "正在加载英雄图鉴…"}</h2>
      {catalogFailed && <><p>请检查网络连接后重新加载图鉴。</p><button type="button" className="quiet" onClick={() => { setCatalogFailed(false); setAttempt(n => n + 1); }}>重新加载</button></>}
      {tab === "bp" && canUndo && <button type="button" className="text-button" onClick={undo}>撤销上一手</button>}
    </section>;

  return <SimulationTeams.Provider value={{ names, clubs, choose: setEditingTeam }}>
    <a className="skip" href="#content">跳至工作区</a>
    <header className="topbar"><div className="top-inner" data-local={extension ? true : undefined}>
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
    </div></header>
    <main id="content" className="page-shell" tabIndex={-1}>
      <div className="workspace" data-page={tab}>
        {tab !== "bp" && <h1 className="visually-hidden">{title}</h1>}
        {tab === "bp" && (
          <SeriesControls key={workspace.practice ? "practice" : "regular"} series={series} turn={turn} heroes={heroes}
            title={pageName.bp} settings={<BPSettings series={series} onConfigure={configure}
              onPractice={!peak && !workspace.practice ? startPeakSimulation : undefined}
              onReturn={workspace.practice ? returnToRegular : undefined}
              onRules={() => rules.current?.showModal()}
              canRestart={Boolean(history.length || series.games.length || (peak && selected.length))}
              onRestart={() => { setRestartWith(null); reset.current?.showModal(); }}/>}
            historyOpen={historyOpen} onToggleHistory={() => setHistoryOpen(open => !open)}
            onChooseSide={chooseSide} onFinish={settle} onCorrectWinner={correctResult}>
            {peak ? (
              <PeakBoard series={series} heroes={heroes} pendingLineup={selected}
                revealLocked={peakRevealLocked} onToggleReveal={setPeakRevealLocked}
                onRemovePendingHero={removePeakHero} onReopenBlue={reopenPeakBlue}/>
            ) : (
              <BPBoard history={history} heroes={heroes} previews={selected}/>
            )}
          </SeriesControls>
        )}
        <DeferredTab key={viewKeys.catalog} active={tab === "heroes"} name={pageName.heroes}>
          {catalog ? <HeroPool catalog={catalog}/> : catalogStatus}
        </DeferredTab>
        <DeferredTab active={tab === "teams"} name={pageName.teams}>
          <TeamHistory active={tab === "teams"} directory={directory} heroes={heroes} initialTeam={clubs.A?.id ?? clubs.B?.id}/>
        </DeferredTab>
        <DeferredTab active={tab === "analytics"} name={pageName.analytics}>
          <Analytics catalog={catalog} clubs={directory.data?.teams}/>
        </DeferredTab>
        {editingTeam && <TeamPicker title={`选择${editingTeam === series.blueTeam ? "蓝方" : "红方"}战队`}
          status={!directory.data ? <TeamFileStatus {...directory}/> : undefined}
          teams={directory.data?.teams ?? []} current={teamIds?.[editingTeam]} exclude={teamIds?.[otherTeam(editingTeam)] ?? ""}
          fallback={`不选择 · 使用 ${defaultTeamNames[editingTeam]}`} onClose={() => setEditingTeam(undefined)}
          onChoose={id => setWorkspace(previous => {
            const ids = { ...previous.teamIds };
            if (id) ids[editingTeam] = id;
            else delete ids[editingTeam];
            return { ...previous, teamIds: ids.A || ids.B ? ids : undefined };
          })}/>}
        <Extension tab={tab} series={extensionSeries(series)} catalog={catalog} session={seriesSession}
          draftActive={bpVisible && !historyOpen && !peak} onReturn={() => navigate("bp")}>
          {({ dock, pool, page }) => <>
            {dock}
            {!winner && <DeferredTab key={viewKeys.pool} active={bpVisible && !historyOpen} name={pageName.bp}>
              <div className="bp-workspace">
                {catalog ? <HeroPool catalog={catalog} draft={{
                  series, turn, picked: selected, searchBox: draftSearch,
                  onToggle: toggleHero, onClear: clearSelection, onConfirm: confirmSelection,
                  onUndo: canUndo ? undo : undefined,
                  extras: peak ? undefined : pool,
                }}/> : catalogStatus}
                {error && <p className="error" role="alert">{error}</p>}
              </div>
            </DeferredTab>}
            {extension && <DeferredTab active={tab === "extension"} name={extension.title}>{page}</DeferredTab>}
          </>}
        </Extension>
      </div>
    </main>
    <footer className="site-footer"><div className="footer-inner"><span><Monitor size={13} aria-hidden="true" />{persisted ? "BP 进度已保存到此浏览器" : "当前 BP 进度仅在本页保留"}</span><span>{brand}</span></div></footer>
    <dialog ref={rules} aria-labelledby="rules-title" {...lightDismissProps} {...lightDismissHandlers()}><div className="dialog-body"><div className="dialog-head"><h2 id="rules-title"><Flag size={19} aria-hidden="true" />禁选规则</h2><button type="button" className="icon-button" aria-label="关闭规则说明" autoFocus onClick={() => rules.current?.close()}><X size={18} aria-hidden="true" /></button></div>
      <p>采用腾讯官方《王者荣耀职业联赛（KPL）2026 赛事规则》（2026 年 1 月发布、官网 2026 年 6 月版第 6 节）中的普通局手序。双方各禁用 5 次、选择 5 次，共 20 手。</p>
      <ol className="rule-steps">{phaseNames.map((p, i) => <li key={p}><b>{p}</b><span>{turns.filter(t => t.phase === i).map(t => t.side === "blue" ? "蓝" : "红").join(" · ")}</span></li>)}</ol>
      <p>支持 BO1、BO3、BO5、BO7 和 BO9，新系列赛默认 BO5。本局第一手前可以交换两队的蓝红方，确认后应用到本局。</p>
      <p>开启全局 BP 后，一支队伍在之前小局选过的英雄，本队不能再选，对手也不能再禁。元流之子的职业形态可分别禁用，选用任一形态会占用整名英雄。</p>
      <p>BO7 开启全局 BP 且战成 3 比 3 时，第 7 局进入巅峰对决。BO9 采用九局五胜制，战成 4 比 4 时，第 9 局进入巅峰对决，无论全局 BP 是否开启。此前英雄全部解禁、无 Ban 位，双方各自直接盲选 5 名英雄并锁定，允许与对方镜像重复；默认盲选隐藏已锁阵容，也可开启「显示已锁阵容」方便单人复盘。在「设置」中选择「模拟巅峰对决」可进入独立练习，练习时可从同一菜单返回常规局。</p>
      <a className="source-link" href="https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782" target="_blank" rel="noreferrer">查看腾讯官方赛事规则 ↗</a></div></dialog>
    <dialog ref={reset} aria-labelledby="reset-title"><div className="dialog-body"><h2 id="reset-title">{
      restartWith ? "按新设置开始系列赛？"
        : series.peakOnly ? "重新开始巅峰对决？"
        : "重新开始系列赛？"
    }</h2>
      {restartWith ? <>
            <p>已有禁选或赛果与新设置冲突。取消可继续当前系列赛。</p>
            <p>将清空当前记录，以 BO{restartWith.bestOf} 重新开始。</p>
          </>
        : series.peakOnly ? <p>将清空当前第 {series.bestOf} 局巅峰对决阵容，重新开始双方 5 人盲选。</p>
        : <p>将清空本系列赛已结算的 {series.games.length} 局和当前局的 {history.length} 手记录，以 BO{series.bestOf} 重新开始。</p>}
      <div className="dialog-actions"><button type="button" className="quiet" autoFocus onClick={() => reset.current?.close()}>取消</button>
        <button type="button" className="primary" onClick={() => {
          setSeries(workspace.practice ? newPeakSeries(series.blueTeam, series.bestOf)
            : newSeries(restartWith?.bestOf ?? series.bestOf, restartWith?.globalBP ?? series.globalBP));
          setPeakRevealLocked(false);
          setSeriesSession(n => n + 1);
          clearSelection();
          navigate("bp");
          reset.current?.close();
        }}>清空并开始<Check size={16} aria-hidden="true" /></button></div></div></dialog>
  </SimulationTeams.Provider>;
}
