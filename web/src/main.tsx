import { lazy, StrictMode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  BookOpen, Check, Settings2, Flag,
  Grid2X2, LayoutDashboard, MessagesSquare, Monitor, RotateCcw, Swords, UsersRound, X,
} from "lucide-react";
import { phaseNames, turns } from "./bpRules";
import {
  correctGameWinner, currentTurns, finishGame, isPeak, newPeakSeries, newSeries, otherTeam, peakLineupSize,
  recordHeroes, recordPeakLineup, restoreSeries, seriesFormats, seriesWinner,
  type BestOf, type Series, type Team,
} from "./series";
import { restoreSession, serializeSession } from "./simulationSession";
import { fetchCatalog, type Hero } from "./catalog";
import { HeroPool } from "./HeroPool";
import { defaultTeamNames, draftTurn, heroViewKeys, indexCatalog, resolveSelection, type IndexedCatalog } from "./heroPoolModel";
import { SimulationTeams, TeamFileStatus, TeamPicker, useTeamFile } from "./TeamPicker";
import { DeferredTab } from "./DeferredTab";
import type { TeamIndex } from "./teamHistoryModel";
import { BPBoard } from "./BPBoard";
import { GameBadge } from "./GameBadge";
import { PeakBoard } from "./PeakBoard";
import { SeriesControls } from "./SeriesControls";
import { SeriesMenu } from "./SeriesMenu";
import { SettingsSwitch } from "./SettingsSwitch";
import { adviceContext } from "./advice";
import { BPChat } from "./BPChat";
import { BPInsights } from "./BPInsights";
import { useBPAnalysis } from "./useBPAnalysis";
import { localAssistant, useAssistantSettings } from "./useAssistantSettings";
import { useSlidingIndicator } from "./useSlidingIndicator";
import { lightDismissHandlers, lightDismissProps } from "./dialogDismiss";
import markUrl from "./mark.svg?no-inline";
import "./assistant.css";
import "./style.css";

const TeamHistory = lazy(() => import("./TeamHistory"));
const AiAssistant = lazy(() => import("./AiAssistant"));
const storageKey = "bpmind:kpl-2026-01:series:v1";
const emptyHeroes = new Map<string, Hero>();
const pageName = { bp: "BP 模拟", heroes: "英雄图鉴", ai: "AI 辅助", teams: "战队数据" };

function currentPage(): keyof typeof pageName {
  const hash = location.hash.slice(1);
  return hash === "heroes" || hash === "ai" || hash === "teams" ? hash : "bp";
}

function loadSession() {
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

function App() {
  const [workspace, setWorkspace] = useState(loadSession);
  const [tab, setTab] = useState(currentPage);
  const [editingTeam, setEditingTeam] = useState<Team>();
  const { teamIds } = workspace;
  const directory = useTeamFile<TeamIndex>("index", tab === "teams" || !!editingTeam || !!teamIds);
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
  const [chatFailure, setChatFailure] = useState<{ key: string; message: string } | null>(null);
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
    document.title = `${pageName[tab]} · BPMind`;
  }, [tab]);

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
  }, [workspace]);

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
      const next = currentPage();
      if (next === tab) return;
      // A modal in a retained tab would leave the new page inert after Back or Forward.
      document.querySelectorAll<HTMLDialogElement>("#root dialog[open]").forEach(dialog => dialog.close());
      setTab(next);
    };
    window.addEventListener("popstate", restorePage);
    return () => window.removeEventListener("popstate", restorePage);
  }, [tab]);

  function navigate(next: typeof tab) {
    if (tab !== next) window.history.pushState(null, "", "#" + next);
    setTab(next);
  }

  const assistant = useAssistantSettings(tab);
  const bpVisible = tab === "bp" && !winner;
  const aiEnabled = localAssistant && assistant.enabled;
  const publicDraft = aiEnabled && bpVisible && !historyOpen && !peak;
  const bpAI = publicDraft && assistant.connectionReady;
  const analysis = useBPAnalysis({
    series, catalog, session: seriesSession, connection: assistant.connection,
    active: bpAI && assistant.visible,
    recommendations: aiEnabled && assistant.features.recommendations,
    winEstimate: aiEnabled && assistant.features.winEstimate,
  });
  const chatKey = `${seriesSession}-${series.peakOnly ? "practice" : "regular"}-${series.games.length}-${assistant.connection?.id ?? ""}`;
  const chatError = aiEnabled && assistant.features.chat && chatFailure?.key === chatKey ? chatFailure.message : "";
  const chatEnabled = publicDraft && assistant.features.chat && !assistant.readingConnection && !assistant.statusError;
  const chatContext = useMemo(() => chatEnabled ? adviceContext(series, catalog) : null, [chatEnabled, series, catalog]);
  const chatOpen = Boolean(chatContext?.legalHeroes.length);
  const showEstimate = bpAI && (analysis.estimatePending || analysis.winEstimate !== null);

  function retryAssistant() {
    analysis.retry();
    setChatFailure(null);
    assistant.refresh();
    navigate("bp");
  }

  const viewKeys = heroViewKeys(series, seriesSession);
  const catalogStatus = !catalog && <section className="panel catalog-status" aria-live="polite"><Grid2X2 size={24} aria-hidden="true"/>
      <h2>{catalogFailed ? "本地英雄图鉴不可用" : "正在加载英雄图鉴…"}</h2>
      {catalogFailed && <><p>在项目根目录运行 README 中的英雄资料同步命令，再重新加载。</p><button type="button" className="quiet" onClick={() => { setCatalogFailed(false); setAttempt(n => n + 1); }}>重新加载</button></>}
      {tab === "bp" && canUndo && <button type="button" className="text-button" onClick={undo}>撤销上一手</button>}
    </section>;

  return <SimulationTeams.Provider value={{ names, clubs, choose: setEditingTeam }}>
    <a className="skip" href="#content">跳至工作区</a>
    <header className="topbar"><div className="top-inner">
      <div className="brand"><img src={markUrl} alt="" width="24" height="24" /><span>BPMind</span></div>
      <nav ref={navRef} data-glide-ready={navGlide.ready ? "true" : undefined} aria-label="主导航">
        {navGlide.ready && <span className={`tab-glide${navGlide.animate ? " animate" : ""}`} style={navGlide.style} aria-hidden="true" />}
        <button type="button" className={tab === "bp" ? "active" : ""} aria-current={tab === "bp" ? "page" : undefined} onClick={() => navigate("bp")}><LayoutDashboard size={14} aria-hidden="true" />{pageName.bp}</button>
        <button type="button" className={tab === "ai" ? "active" : ""} aria-current={tab === "ai" ? "page" : undefined} onClick={() => navigate("ai")}><MessagesSquare size={14} aria-hidden="true"/>{pageName.ai}</button>
        <button type="button" className={tab === "teams" ? "active" : ""} aria-current={tab === "teams" ? "page" : undefined} onClick={() => navigate("teams")}><UsersRound size={14} aria-hidden="true"/>{pageName.teams}</button>
        <button type="button" className={tab === "heroes" ? "active" : ""} aria-current={tab === "heroes" ? "page" : undefined} onClick={() => navigate("heroes")}><Grid2X2 size={14} aria-hidden="true"/>{pageName.heroes}</button></nav>
      <GameBadge season={catalog?.season} gameVersion={catalog?.gameVersion}/>
    </div></header>
    <main id="content" className="page-shell" tabIndex={-1}>
      <div className="workspace" data-page={tab}>
        {tab !== "bp" && <h1 className="visually-hidden">{pageName[tab]}</h1>}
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
        <div className="bp-ai-dock" hidden={!showEstimate && !chatOpen}>
          {showEstimate && <BPInsights blueTeam={series.blueTeam} estimate={analysis.winEstimate}/>}
          <div className="bp-chat-slot" hidden={!chatOpen}>
            <BPChat key={chatKey} active={chatOpen && assistant.visible} context={chatContext} connection={bpAI && !chatError ? assistant.connection : null}
              onError={message => setChatFailure({ key: chatKey, message })}/>
          </div>
        </div>
        {!winner && <DeferredTab key={viewKeys.pool} active={bpVisible && !historyOpen} name={pageName.bp}>
          <div className="bp-workspace">
            {catalog ? <HeroPool catalog={catalog} draft={{
              series, turn, picked: selected, searchBox: draftSearch,
              onToggle: toggleHero, onClear: clearSelection, onConfirm: confirmSelection,
              onUndo: canUndo ? undo : undefined,
              recommendations: bpAI && assistant.features.recommendations ? analysis.recommendations : undefined,
              recommendationsPending: analysis.recommendationsPending,
            }}/> : catalogStatus}
            {error && <p className="error" role="alert">{error}</p>}
          </div>
        </DeferredTab>}
        <DeferredTab active={tab === "ai"} name={pageName.ai}>
          <AiAssistant settings={assistant} active={tab === "ai" && assistant.visible}
            analysisError={analysis.error} chatError={chatError} onRetry={retryAssistant}/>
        </DeferredTab>
      </div>
    </main>
    <footer className="site-footer"><div className="footer-inner"><span><Monitor size={13} aria-hidden="true" />{persisted ? "BP 进度已保存到此浏览器" : "当前 BP 进度仅在本页保留"}</span><span>BPMind</span></div></footer>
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

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
