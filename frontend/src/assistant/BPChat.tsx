import { useContext, useEffect, useId, useRef, useState } from "react";
import { CornerDownLeft, MessagesSquare } from "lucide-react";
import { askAssistant, canPair, localCheck, type AdviceContext, type AnalyticsEvidence, type AssistantReply, type LookupEvidence, type Question } from "./advice";
import type { Decision } from "./bpAnalysis";
import type { ModelConnection } from "./modelConnection";
import { featureNames } from "./useAssistantSettings";
import { SimulationTeams } from "../teams/TeamPicker";
import { chatMessages, confirmedPrefix, gameKey } from "./chatMemory";
import { PairReviewView } from "./PairReviewView";
import type { PairInputs } from "./pairReview";
import { ChatTraceView } from "./ChatTraceView";
import type { ChatTrace } from "./chatStream";

type Exchange = {
  id: number; progress?: string; trace?: ChatTrace; prefix: string[]; label: string;
  question: string; local: boolean; answer?: AssistantReply; error?: string;
};

function TournamentDetails({ evidence }: { evidence: AnalyticsEvidence }) {
  return <details className="ai-evidence">
    <summary>查看统计依据 · {evidence.league}</summary>
    <p>KPL-Dataset v{evidence.sourceVersion} · 赛事 {evidence.leagueId}</p>
    {evidence.facts.length > 0 && <ul aria-label="赛事统计明细" tabIndex={0}>
      {evidence.facts.map((fact, index) =>
        <li key={index}><span>{fact.label}</span><strong>{fact.value}</strong></li>)}
    </ul>}
    {evidence.notes.map(note => <p key={note}>{note}</p>)}
    <p>工具调用 <code>{evidence.callId}</code></p>
  </details>;
}

function EvidenceDetails({ evidence }: { evidence: LookupEvidence }) {
  const seen = evidence.heroes.filter(h => h.lanes.length);
  return <details className="ai-evidence">
    <summary>查看依据 · {evidence.heroes.length} 名{evidence.lane || ""}英雄</summary>
    <p>本手禁选规则 · 全年普通局比赛分路</p>
    {seen.length > 0 && <ul aria-label="参考期内有出场记录的候选" tabIndex={seen.length > 5 ? 0 : undefined}>
      {seen.map(hero => <li key={hero.id}>
        <span><strong>{hero.name}</strong> <small>ID {hero.id}</small></span>
        <span>{hero.lanes.join(" / ")}</span>
      </li>)}
    </ul>}
    {evidence.unseen && <>
      <p>合法备选 · 分路待确认（{evidence.unknownLaneCount} 名）</p>
      <ul aria-label="没有分路样本的合法候选" tabIndex={evidence.unseen.length > 5 ? 0 : undefined}>
        {evidence.unseen.map(hero => <li key={hero.id}><strong>{hero.name}</strong><small>ID {hero.id}</small></li>)}
      </ul>
    </>}
    <p>工具调用 <code>{evidence.callId}</code></p>
  </details>;
}

type ChatProps = {
  decision?: Decision; pairInputs?: PairInputs;
  active: boolean; connection: ModelConnection | null; context: AdviceContext | null; onError: (message: string) => void;
};

export function BPChat(props: ChatProps) {
  const { clubs, names } = useContext(SimulationTeams);
  const key = gameKey(props.context, clubs.A?.id ?? names.A, clubs.B?.id ?? names.B);
  return <ChatSession {...props} key={key}/>;
}

function ChatSession({ active, connection, context, onError, decision, pairInputs }: ChatProps) {
  const inputId = useId();
  const noticeId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [question, setQuestion] = useState("");
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const request = useRef<AbortController | null>(null);
  const sequence = useRef(0);
  const transcript = useRef<HTMLDivElement>(null);
  const canAsk = Boolean(active && context?.legalHeroes.length);

  const position = context && JSON.stringify([confirmedPrefix(context), context.bpReference, pairInputs]);
  useEffect(() => () => request.current?.abort(), [canAsk, connection?.id, position]);
  useEffect(() => {
    const log = transcript.current;
    if (active && log) {
      const last = log.lastElementChild;
      // 窄屏下让较长回复从结论开始显示，向上滚动仍可核对提问手次。
      const target = last && last.clientHeight > log.clientHeight && log.clientHeight < 160
        ? last.querySelector(".ai-reply") ?? last : last;
      log.scrollTop = target ? target.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop : 0;
    }
  }, [exchanges, active]);

  const label = context ? `第 ${context.game} 局 · 第 ${context.turn}${canPair(context) ? `–${context.turn + 1}` : ""} 手 · ${context.side === "blue" ? "蓝方" : "红方"}${context.kind === "ban" ? "禁用" : "选人"}` : "";
  const waiting = exchanges.some(item => !item.answer && !item.error);
  function showInputError(message: string) {
    input.current?.setCustomValidity(message);
    input.current?.reportValidity();
    input.current?.setCustomValidity("");
  }

  async function send(pair?: PairInputs) {
    const text = pair ? "双选会商" : question.trim();
    if (!text || !canAsk || !context || waiting || request.current) return;
    const local = pair ? null : localCheck(text, context);
    if (local && "error" in local) return showInputError(local.error);
    const prefix = confirmedPrefix(context);
    const query: Question = pair ? { draftReview: { ...pair, strategy: "single" }, connection }
      : local ?? { messages: chatMessages(exchanges, prefix, text), connection };
    if (!pair) setQuestion("");
    const cached = decision && /^(?:这(?:一)?|本)轮的?(?:BP)?推荐[。?？]?$/i.test(text.replace(/\s+/g, ""));
    if (cached && decision) {
      const first = decision.options[0];
      const reply = first ? [first.title, first.reason, "风险 · " + first.risk, "应对 · " + first.response,
        ...decision.options.slice(1, 3).map(o => "备选 · " + o.title), decision.source].join("\n") : decision.source;
      setExchanges(items => [...items, { id: ++sequence.current, prefix, label, question: text, local: true, answer: { reply } }]);
      return;
    }
    const exchange = { id: ++sequence.current, prefix, label, question: text, local: Boolean(local || (pair && !connection)) };
    const controller = new AbortController();
    request.current = controller;
    setExchanges(items => [...items, exchange]);
    const update = (result: Partial<Exchange>) =>
      setExchanges(items => items.map(item => item.id === exchange.id ? { ...item, ...result } : item));
    try {
      const answer = await askAssistant(context, query, controller.signal, {
        progress: progress => { if (!controller.signal.aborted) update({ progress }); },
        trace: trace => { if (!controller.signal.aborted) update({ trace }); },
      });
      if (!controller.signal.aborted) update({ answer });
      else update({ error: "提问已中止。" });
    } catch (error) {
      if (controller.signal.aborted) update({ error: "提问已中止。" });
      else {
        const message = error instanceof Error ? error.message : "提问失败，请重试。";
        update({ error: message });
        if (!pair) {
          setQuestion(draft => draft || text);
          if (!local && connection) onError(message);
        }
      }
    } finally {
      request.current = null;
    }
  }

  return <section className="bp-chat panel" aria-labelledby="bp-chat-title">
    <header className="panel-heading"><h2 id="bp-chat-title"><MessagesSquare size={16} aria-hidden="true"/>{featureNames.chat}</h2>
      {label && <small className="meta-pill">{label}</small>}
      {pairInputs && <div className="pair-trigger">
        <button type="button" className="text-button" aria-describedby={noticeId}
          disabled={!canAsk || waiting} onClick={() => void send(pairInputs)}>双选会商</button>
        <small id={noticeId}>{connection ? "单 Agent 同时分析两个视角，最多 1 次请求，可能计费" : "仅本地核对，连接模型后可查看两方意见"}</small>
      </div>}
    </header>
    <div className="ai-panel-body">
      <div ref={transcript} className="ai-transcript" role="log" aria-label="本局对话" tabIndex={exchanges.length > 0 ? 0 : undefined}>
        {!connection && !exchanges.length && <p className="ai-notice">可直接核对分路、补位、合法名单，或查询我方英雄池。其他问题可能需要在「AI 辅助」连接模型。</p>}
        {exchanges.map(item => <div className="ai-exchange" key={item.id}>
          <small>{item.label}{item.local && " · 本地核对"}</small><p className="ai-question">{item.question}</p>
          {item.answer?.reply || item.error
            ? <p className="ai-reply">{item.answer?.reply || item.error}</p>
            : <p className="ai-reply ai-reply-pending" role="status">
                <span>{item.progress ?? "正在回复"}</span>
                <span className="loading-dots" aria-hidden="true"><i/><i/><i/></span>
              </p>}
          {item.answer?.pairReview && <PairReviewView result={item.answer.pairReview} trace={item.trace}/>}
          {item.answer?.evidence && <EvidenceDetails evidence={item.answer.evidence}/>}
          {item.answer?.analyticsEvidence && <TournamentDetails evidence={item.answer.analyticsEvidence}/>}
          {item.trace && <ChatTraceView trace={item.trace} pair={!!item.answer?.pairReview}/>}
        </div>)}
      </div>
      <form className="ai-compose field-surface" autoComplete="off" onSubmit={event => {
        event.preventDefault();
        void send();
      }}>
        <label htmlFor={inputId} className="visually-hidden">询问 BP、战队、选手或赛事数据</label>
        <input ref={input} id={inputId} name="question" type="text" autoComplete="off" maxLength={1500} value={question}
          placeholder={connection ? "询问 BP 建议、战队或选手数据…" : "核对分路或比较选手跨届数据…"} onChange={event => setQuestion(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && (event.nativeEvent.isComposing || event.keyCode === 229)) {
              event.preventDefault();
            }
          }}
          disabled={!canAsk}/>
        {waiting
          ? <button type="button" className="ai-stop" onClick={() => request.current?.abort()}>取消提问</button>
          : <button type="submit" aria-label="发送问题" disabled={!canAsk || !question.trim()}><CornerDownLeft size={16} aria-hidden="true"/></button>}
      </form>
    </div>
  </section>;
}
