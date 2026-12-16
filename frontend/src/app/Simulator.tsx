import { useStaticData } from "../data/useStaticData";
import { lazy, type ComponentType, type ReactNode, useCallback, useMemo, useRef, useState } from "react";
import { ExternalLink, Grid2X2, Monitor } from "lucide-react";
import { correctGameWinner, currentTurns, defaultTeamNames, finishGame, isPeak, otherTeam,
  recordHeroes, recordPeakLineup, seriesWinner, type Series, type Team } from "../draft/series";
import { extensionSeries } from "../draft/simulationSession";
import { draftTurn } from "../draft/turn";
import { annualCatalog, fetchAnnualLanes, fetchCatalog, type Catalog, type Hero } from "../heroes/catalog";
import { HeroPool, type PoolExtras } from "../heroes/HeroPool";
import { heroViewKeys, indexCatalog, resolveSelection } from "../heroes/heroPoolModel";
import { SimulationTeams, TeamFileStatus, TeamPicker } from "../teams/TeamPicker";
import { DeferredTab } from "../ui/DeferredTab";
import { simulationRoster, type TeamIndex } from "../teams/teamHistoryModel";
import { BPBoard } from "../draft/BPBoard";
import { brand, Navigation, pageName, useNavigation, type Tab } from "./Navigation";
import { PeakBoard } from "../draft/PeakBoard";
import { SeriesControls } from "../draft/SeriesControls";
import { SeriesSettings } from "../draft/SeriesSettings";
import { useSimulationSession } from "../draft/useSimulationSession";
import "../styles/index.css";

const Analytics = lazy(() => import("../analytics/TournamentAnalytics"));
const TeamHistory = lazy(() => import("../teams/TeamHistory"));
const emptyHeroes = new Map<string, Hero>();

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

type SimulatorProps = { extension?: ComponentType<ExtensionProps>; loadLanes?: typeof fetchAnnualLanes };

function LocalGuide({ children, onReturn }: ExtensionProps) {
  return children({ page: <section className="panel local-guide" aria-labelledby="local-guide-title">
    <Monitor size={28} aria-hidden="true"/>
    <h2 id="local-guide-title">AI 辅助需在本地版运行</h2>
    <p>在电脑上用 Docker 或源码启动本地版，再到「AI 辅助」开启助手。</p>
    <div>
      <a className="primary" href="https://github.com/TerryF7/KPL-BPMind#快速开始" target="_blank" rel="noreferrer">
        查看启动指南<ExternalLink size={15} aria-hidden="true"/>
      </a>
      <button className="quiet" type="button" onClick={onReturn}>返回 BP 模拟</button>
    </div>
  </section> });
}

export function Simulator({ extension: Extension = LocalGuide, loadLanes = fetchAnnualLanes }: SimulatorProps) {
  const { workspace, series, session, persisted, selectedIds, historyOpen, revealLocked, error, dispatch } = useSimulationSession();
  const { tab, title, navigate } = useNavigation();
  const [editingTeam, setEditingTeam] = useState<Team>();
  const { teamIds } = workspace;
  const directory = useStaticData<TeamIndex>("team-data/index", tab === "teams" || tab === "analytics" || !!editingTeam || !!teamIds);
  const { clubs, names, eligible } = useMemo(() => {
    const { A, B, eligible } = simulationRoster(directory.data?.teams ?? [], teamIds);
    return { clubs: { A, B }, eligible, names: { A: A?.name ?? defaultTeamNames.A, B: B?.name ?? defaultTeamNames.B } };
  }, [directory.data, teamIds]);
  // An unassigned side is ready immediately. A saved club must pass the same
  // KPL roster check as a fresh selection before we send any draft requests.
  const teamsReady = clubs.A?.id === teamIds?.A && clubs.B?.id === teamIds?.B;
  const source = useStaticData("hero-data/catalog", true, fetchCatalog);
  const lanes = useStaticData("analytics-data/lanes", true, loadLanes);
  const lanesPending = !lanes.data && !lanes.failed;
  const catalog = useMemo(() => source.data ? indexCatalog(annualCatalog(source.data, lanes.data)) : null,
    [source.data, lanes.data]);
  const draftSearch = useRef<HTMLInputElement>(null);
  const { history } = series;
  const winner = seriesWinner(series);
  const peak = isPeak(series);
  const turn = draftTurn(series, names);
  const max = turn?.max ?? 0;
  const canUndo = history.length > 0 && !peak;
  const heroes = catalog?.byId ?? emptyHeroes;
  const selected = useMemo(() => resolveSelection(selectedIds, heroes, series, max),
    [selectedIds, heroes, series, max]);

  const toggleHero = useCallback((hero: Hero) => {
    dispatch({ type: "toggleHero", id: hero.id, max });
  }, [dispatch, max]);

  function undo() {
    dispatch({ type: "undo" });
  }

  function confirmSelection(fromKeyboard: boolean) {
    if (!turn || selected.length < turn.min) return false;
    try {
      const next = peak ? recordPeakLineup(series, turn.side, selected) : recordHeroes(series, selected);
      dispatch({ type: "confirm", next });
      if (next.history.length === currentTurns(next).length) {
        requestAnimationFrame(() => document.getElementById("series-result-title")?.focus());
      } else if (fromKeyboard) {
        // Blind picks remount the pool with empty filters when the acting side changes.
        requestAnimationFrame(() => draftSearch.current?.focus());
      }
      return true;
    } catch (cause) {
      const fallback = peak ? "无法锁定巅峰对决阵容。" : "无法记录该行动。";
      dispatch({ type: "error", message: cause instanceof Error ? cause.message : fallback });
      return false;
    }
  }

  function settle(team: Team) {
    try {
      dispatch({ type: "settle", next: finishGame(series, team) });
    } catch (cause) {
      dispatch({ type: "error", message: cause instanceof Error ? cause.message : "无法确认本局胜方。" });
    }
  }

  function correctResult(gameIndex: number, winner: Team) {
    // Keep validation synchronous so the correction dialog can show the error.
    dispatch({ type: "correct", next: correctGameWinner(series, gameIndex, winner) });
  }

  const bpVisible = tab === "bp" && !winner;
  const viewKeys = heroViewKeys(series, session);
  const catalogStatus = !catalog && <section className="panel catalog-status" aria-live="polite"><Grid2X2 size={24} aria-hidden="true"/>
      <h2>{source.failed ? "英雄图鉴暂不可用" : "正在加载英雄图鉴…"}</h2>
      {source.failed && <><p>请检查网络连接后重新加载图鉴。</p><button type="button" className="quiet" onClick={source.retry}>重新加载</button></>}
      {tab === "bp" && canUndo && <button type="button" className="text-button" onClick={undo}>撤销上一手</button>}
    </section>;

  return <SimulationTeams.Provider value={{ names, clubs, choose: setEditingTeam }}>
    <a className="skip" href="#content">跳至工作区</a>
    <Navigation tab={tab} navigate={navigate} catalog={catalog}/>
    <main id="content" className="page-shell" tabIndex={-1}>
      <div className="workspace" data-page={tab}>
        {tab !== "bp" && <h1 className="visually-hidden">{title}</h1>}
        {tab === "bp" && (
          <SeriesControls key={workspace.practice ? "practice" : "regular"} series={series} turn={turn} heroes={heroes}
            title={pageName.bp} settings={<SeriesSettings series={series} canClear={Boolean(history.length || selected.length)}
              onConfigure={next => dispatch({ type: "configure", next })}
              onPractice={!peak && !workspace.practice ? () => dispatch({ type: "practice", selection: selected.map(hero => hero.id) }) : undefined}
              onReturn={workspace.practice ? () => dispatch({ type: "return" }) : undefined}
              onReset={target => dispatch({ type: "reset", target })}/>}
            historyOpen={historyOpen} onToggleHistory={() => dispatch({ type: "toggleHistory" })}
            onChooseSide={blueTeam => dispatch({ type: "chooseSide", blueTeam })} onFinish={settle} onCorrectWinner={correctResult}>
            {peak ? (
              <PeakBoard series={series} heroes={heroes} pendingLineup={selected}
                revealLocked={revealLocked} onToggleReveal={visible => dispatch({ type: "reveal", visible })}
                onRemovePendingHero={id => dispatch({ type: "removeHero", id })}
                onReopenBlue={() => dispatch({ type: "reopenBlue" })}/>
            ) : (
              <BPBoard history={history} heroes={heroes} previews={selected}/>
            )}
          </SeriesControls>
        )}
        {catalog && (tab === "heroes" || bpVisible) && !catalog.laneEvent &&
          <div className="data-notice" role="status">
            {lanes.failed ? <>年度分路暂不可用。<button type="button" className="text-button" onClick={lanes.retry}>重新加载分路</button></>
              : lanes.data ? "本年度暂无普通局分路样本。" : "正在加载年度分路…"}
          </div>}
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
          teams={eligible} current={clubs[editingTeam]?.id} exclude={clubs[otherTeam(editingTeam)]?.id ?? ""}
          fallback={`不选择 · 使用 ${defaultTeamNames[editingTeam]}`} onClose={() => setEditingTeam(undefined)}
          onChoose={id => dispatch({ type: "chooseClub", team: editingTeam, id })}/>}
        {bpVisible && !teamsReady && (directory.data
          ? <p className="data-notice" role="status">已保存的战队不在 KPL 名单中，请重新选择战队或使用默认队伍。</p>
          : <TeamFileStatus {...directory}/>)}
        <Extension tab={tab} series={extensionSeries(series)} catalog={catalog} session={session}
          draftActive={bpVisible && !historyOpen && !peak && teamsReady && !lanesPending} onReturn={() => navigate("bp")}>
          {({ dock, pool, page }) => <>
            {dock}
            {!winner && <DeferredTab key={viewKeys.pool} active={bpVisible && !historyOpen} name={pageName.bp}>
              <div className="bp-workspace">
                {catalog ? <HeroPool catalog={catalog} draft={{
                  series, turn, picked: selected, searchBox: draftSearch,
                  onToggle: toggleHero, onClear: () => dispatch({ type: "clearSelection" }), onConfirm: confirmSelection,
                  onUndo: canUndo ? undo : undefined,
                  extras: peak ? undefined : pool,
                }}/> : catalogStatus}
                {error && <p className="error" role="alert">{error}</p>}
              </div>
            </DeferredTab>}
            <DeferredTab active={tab === "ai"} name={pageName.ai}>{page}</DeferredTab>
          </>}
        </Extension>
      </div>
    </main>
    <footer className="site-footer"><div className="footer-inner"><span><Monitor size={13} aria-hidden="true" />{persisted ? "BP 进度已保存到此浏览器" : "当前 BP 进度仅在本页保留"}</span><span>{brand}</span></div></footer>
  </SimulationTeams.Provider>;
}
