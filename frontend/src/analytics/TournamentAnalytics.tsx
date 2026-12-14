import { useEffect, useRef, useState } from "react";
import { CalendarDays, CircleHelp, Trophy, X } from "lucide-react";
import type { Club } from "../teams/teamHistoryModel";
import { percent } from "../teams/teamHistoryModel";
import type { IndexedCatalog } from "../heroes/heroPoolModel";
import { lightDismissHandlers, lightDismissProps } from "../ui/dialogDismiss";
import type { Report, Tournament } from "./model";
import { Rankings } from "./Rankings";
import "./analytics.css";

function useReport<T>(key: string) {
  const [response, setResponse] = useState<{ key: string; data?: T }>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fetch(`${import.meta.env.BASE_URL}analytics-data/${key}.json`, { signal: controller.signal })
      .then(async res => {
        if (!res.ok) throw new Error("赛事数据不可用");
        const data: T = await res.json();
        if (!controller.signal.aborted) setResponse({ key, data });
      }).catch(() => {
        if (!controller.signal.aborted) setResponse({ key });
      });
    return () => controller.abort();
  }, [key, attempt]);
  const current = response?.key === key ? response : undefined;
  return { data: current?.data, failed: !!current && !current.data,
    retry: () => { setResponse(undefined); setAttempt(n => n + 1); } };
}

function Status({ failed, retry, empty }: { failed: boolean; retry: () => void; empty?: boolean }) {
  return <section className="panel catalog-status" role="status">
    <h2>{empty || failed ? "赛事数据暂不可用" : "正在加载赛事数据…"}</h2>
    {import.meta.env.DEV && (empty || failed) && <p>请检查全量赛事报告及其对应的数据版本。</p>}
    {(failed || empty) && <button type="button" className="quiet" onClick={retry}>重新加载</button>}
  </section>;
}

function Overview({ event }: { event: Tournament }) {
  const { blue } = event;
  const red = event.games - blue;
  return <dl className="event-metrics">
    <div><dt>系列赛</dt><dd>{event.series}<small>场</small></dd><dd>共 {event.games} 局</dd></div>
    <div><dt>普通局</dt><dd>{event.regular}<small>局</small></dd><dd>另有 {event.blind} 局巅峰对决</dd></div>
    <div><dt>参赛战队</dt><dd>{event.entrants}<small>支</small></dd><dd>其中 {event.kpl_teams} 支 KPL 战队</dd></div>
    <div><dt>禁选英雄</dt><dd>{event.hero_count}<small>名</small></dd><dd>含巅峰对决出场</dd></div>
    <div className="event-sides">
      <dt><span>蓝方胜率</span><span>红方胜率</span></dt>
      <dd><strong>{percent(blue, event.games)}</strong><strong>{percent(red, event.games)}</strong></dd>
      <dd><div className="side-track" aria-hidden="true"><i style={{width: percent(blue, event.games)}}/></div>
        <span>{blue} 胜</span><span>{red} 胜</span></dd>
    </div>
  </dl>;
}

function Notes({ event }: { event: Tournament }) {
  const dialog = useRef<HTMLDialogElement>(null);
  return <>
    <button type="button" className="text-button" onClick={() => dialog.current?.showModal()}>
      <CircleHelp size={15} aria-hidden="true"/>统计说明
    </button>
    <dialog ref={dialog} aria-labelledby="event-notes" {...lightDismissProps} {...lightDismissHandlers()}>
      <div className="dialog-body">
        <header className="dialog-head"><h2 id="event-notes">统计说明</h2>
          <button type="button" className="icon-button" aria-label="关闭统计说明" onClick={() => dialog.current?.close()}><X size={18}/></button>
        </header>
        <p>本届收录 {event.series} 场、{event.games} 局。蓝红方、战队和选手胜率均含巅峰对决。比赛服版本未知，仅供赛后复盘。</p>
        <p>英雄覆盖所有参赛队。BP 率为选用与禁用次数之和除以 {event.regular} 局普通局。选用胜率、搭配和对位只看普通局，胜率从所选英雄一方计算。对位表示分处两队，不能据此判定克制关系。</p>
        <p>榜单统计全部普通局的蓝方一抢。详情中的「已知池一抢 / 可抢」只看能还原全局 BP 的 {event.pool_known} 局，分母为蓝方首次选人时该英雄仍可选的局数。巅峰对决按双方分别统计，镜像可计两次。</p>
        <p>战队和选手仅列当赛季 KPL 队伍，保留对其他队伍的战绩。选手按战队区分，英雄池只计普通局。有效英雄池反映使用分布，越集中，数值越小。无分母时显示 —。</p>
        {!!event.invalid_time_series && <p>本届保留 {event.invalid_time_series} 场时间异常的系列赛。</p>}
      </div>
    </dialog>
  </>;
}

export type Library = { catalog: IndexedCatalog | null; clubs?: Club[] };

function TournamentView({ events, ...library }: Library & { events: Tournament[] }) {
  const [event, setEvent] = useState(events[0]);
  const report = useReport<Report>(event.league);
  return <div className="tournament">
    <section className="panel event-summary">
      <div className="event-top">
        <div className="event-choice">
          <Trophy size={23} aria-hidden="true"/>
          <select aria-label="选择赛事" className="branded-select" value={event.league}
            onChange={e => setEvent(events[e.currentTarget.selectedIndex])}>
            {events.map(item => <option key={item.league} value={item.league}>{item.name}</option>)}
          </select>
        </div>
        <span className="event-date"><CalendarDays size={15} aria-hidden="true"/>{event.start} 至 {event.end}</span>
        <Notes event={event}/>
      </div>
      <Overview event={event}/>
    </section>
    {report.data ? <Rankings key={event.league} event={event} report={report.data} {...library}/> : <Status {...report}/>}
  </div>;
}

export default function TournamentAnalytics(library: Library) {
  const index = useReport<Tournament[]>("index");
  if (!index.data?.length) return <Status {...index} empty={index.data?.length === 0}/>;
  return <TournamentView events={index.data} {...library}/>;
}
