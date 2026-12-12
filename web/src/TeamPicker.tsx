import { createContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Check, Search, Shield, X } from "lucide-react";
import { lightDismissHandlers, lightDismissProps } from "./dialogDismiss";
import { defaultTeamNames } from "./heroPoolModel";
import type { Team } from "./series";
import { matchesClub, type Club } from "./teamHistoryModel";
import "./team-picker.css";

export const SimulationTeams = createContext<{
  names: Record<Team, string>; clubs: Partial<Record<Team, Club>>; choose: (team: Team) => void;
}>({ names: defaultTeamNames, clubs: {}, choose: () => {} });

export function TeamLogo({ club, fallback }: { club?: Club; fallback?: ReactNode }) {
  const [failed, setFailed] = useState("");
  const url = club?.logo;
  if (!url || url === failed) return fallback ?? <Shield className="club-logo" aria-hidden="true"/>;
  return <img className="club-logo" src={url} alt="" width={40} height={40} loading="lazy"
    decoding="async" referrerPolicy="no-referrer" onError={() => setFailed(url)}/>;
}

export function useTeamFile<T>(key: string, active: boolean) {
  const [result, setResult] = useState<{ key: string; data?: T }>();
  const [attempt, setAttempt] = useState(0);
  // Retain only the last result so returning to a tab can reuse it without mixing clubs.
  const current = result?.key === key ? result : undefined;
  const loaded = current?.data !== undefined;
  useEffect(() => {
    if (!active || loaded) return;
    const controller = new AbortController();
    fetch(`${import.meta.env.BASE_URL}team-data/${key}.json`, { signal: controller.signal, cache: "no-cache" })
      .then(async response => {
        if (!response.ok) throw new Error("战队数据不可用");
        const data: T = await response.json();
        if (!controller.signal.aborted) setResult({ key, data });
      }).catch(() => {
        if (!controller.signal.aborted) setResult({ key });
      });
    return () => controller.abort();
  }, [key, active, loaded, attempt]);
  return { data: current?.data, failed: !!current && !loaded,
    retry: () => { setResult(undefined); setAttempt(n => n + 1); } };
}

export function TeamFileStatus({ failed, retry }: { failed: boolean; retry: () => void }) {
  return <div className="team-file-status" role="status">
    {failed ? <>战队数据暂时不可用<button className="text-button" type="button" onClick={retry}>重新加载</button></>
      : <>正在加载战队数据<span className="ai-thinking-dots" aria-hidden="true"><i/><i/><i/></span></>}
  </div>;
}

type PickerProps = {
  title: string;
  teams: Club[];
  current?: string;
  exclude?: string;
  fallback?: string;
  status?: ReactNode;
  onChoose: (id: string) => void;
  onClose: () => void;
};

export function TeamPicker({ title, teams, current, exclude, fallback, status, onChoose, onClose }: PickerProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [query, setQuery] = useState("");
  useEffect(() => {
    ref.current?.showModal();
    ref.current?.querySelector("input")?.focus();
  }, []);
  const term = query.trim();
  const options = teams.filter(team => matchesClub(team, term));
  const groups = [
    { label: "KPL 战队", order: "拼音 A–Z", clubs: options.filter(team => team.kpl) },
    { label: "其他战队", order: "场次从多到少", clubs: options.filter(team => !team.kpl) },
  ];
  function choose(id: string) {
    ref.current?.close();
    onChoose(id);
  }
  return <dialog ref={ref} className="club-picker" aria-labelledby={titleId} onClose={onClose}
    {...lightDismissProps} {...lightDismissHandlers()}>
    <div className="dialog-body">
      <header className="dialog-head"><h2 id={titleId}>{title}</h2>
        <button className="icon-button" type="button" aria-label="关闭战队选择" onClick={() => ref.current?.close()}><X size={18}/></button>
      </header>
      <div className="hero-search field-surface">
        <Search size={16} aria-hidden="true"/>
        <input type="search" autoFocus aria-label="搜索战队" placeholder="战队名称、拼音、简称或 ID" value={query}
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing && options.length === 1 && options[0].id !== exclude) choose(options[0].id);
          }}/>
        {query && <button className="icon-button search-clear" type="button" aria-label="清空战队搜索"
          onClick={() => { setQuery(""); ref.current?.querySelector("input")?.focus(); }}><X size={14}/></button>}
      </div>
      {exclude !== undefined && <p className="club-picker-hint">选择对整个系列赛生效，比分和已确认的禁选保持不变。</p>}
      <div className="club-list">
        {fallback && !term && <button type="button" aria-pressed={!current} onClick={() => choose("")}>
          {fallback}{!current && <Check size={16} aria-hidden="true"/>}
        </button>}
        {groups.map(({ label, order, clubs }) => clubs.length > 0 && <section key={label} aria-label={label}>
          <h3>{label}<small>{order}</small></h3>
          {clubs.map(team => <button type="button" key={team.id} aria-pressed={team.id === current}
            onClick={() => choose(team.id)} disabled={team.id === exclude}>
            <span><TeamLogo club={team}/>{team.name}</span>
            {team.id === current ? <Check size={16} aria-hidden="true"/> :
              <small>{team.id === exclude ? "对方已选" : `${team.matches} 场`}</small>}
          </button>)}
        </section>)}
        {status ?? (!options.length && <p role="status">未找到匹配的战队</p>)}
      </div>
    </div>
  </dialog>;
}
