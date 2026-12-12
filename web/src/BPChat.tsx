import { useEffect, useId, useMemo, useRef, useState } from "react";
import { CornerDownLeft, MessagesSquare } from "lucide-react";
import { askAssistant, canPair, type LaneCheck, type AdviceContext, type AssistantReply, type LookupEvidence, type Question } from "./advice";
import type { ModelConnection } from "./modelConnection";
import { featureNames } from "./useAssistantSettings";

type Exchange = { label: string; question: string; local: boolean; answer?: AssistantReply; error?: string };

function EvidenceDetails({ evidence }: { evidence: LookupEvidence }) {
  return <details className="ai-evidence">
    <summary>查看依据 · {evidence.heroes.length} 名{evidence.lane || ""}英雄</summary>
    <p>本手禁选规则 · 官网英雄图鉴</p>
    {evidence.heroes.length > 0 && <ul aria-label="工具候选名单" tabIndex={evidence.heroes.length > 5 ? 0 : undefined}>
      {evidence.heroes.map(hero => <li key={hero.id}>
        <span><strong>{hero.name}</strong> <small>ID {hero.id}</small></span>
        <span>{hero.lanes.join(" / ") || "分路未收录"}</span>
      </li>)}
    </ul>}
    {evidence.unknownLaneCount > 0 && <p>本手合法候选中有 {evidence.unknownLaneCount} 名英雄的分路未收录。</p>}
    <p>工具调用 <code>{evidence.callId}</code></p>
  </details>;
}

function LocalChecks({ context, disabled, onAsk }: {
  context: AdviceContext; disabled: boolean; onAsk: (text: string, query: LaneCheck) => void;
}) {
  const [heroId, setHeroId] = useState("");
  const double = canPair(context);
  const options = useMemo(() => double
    ? [...context.legalHeroes].sort((a, b) => a.name.localeCompare(b.name, "zh-CN")) : [], [context.legalHeroes, double]);
  const anchor = options.find(h => h.id === heroId);
  return <div className="ai-local-actions" role="group" aria-label="本地核对">
    <button className="quiet" type="button" disabled={disabled}
      onClick={() => onAsk("双方还缺哪些分路？", { check: "lineups" })}>双方分路</button>
    {context.kind === "pick" && <>
      {double && <select aria-label="双选指定英雄" value={anchor?.id ?? ""} disabled={disabled}
        onChange={event => setHeroId(event.target.value)}>
        <option value="">不限英雄</option>
        {options.map(hero => <option key={hero.id} value={hero.id}>{hero.name}</option>)}
      </select>}
      <button className="quiet" type="button" disabled={disabled}
        onClick={() => onAsk(anchor ? `双选时，谁能和${anchor.name}一起补位？` : "本手谁能补位？",
          { check: "fit", heroId: anchor?.id })}>{double ? "双选补位" : "本手补位"}</button>
    </>}
  </div>;
}

export function BPChat({ active, connection, context, onError }: {
  active: boolean; connection: ModelConnection | null; context: AdviceContext | null; onError: (message: string) => void;
}) {
  const inputId = useId();
  const [question, setQuestion] = useState("");
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const request = useRef<AbortController | null>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const canAsk = Boolean(active && context?.legalHeroes.length);

  useEffect(() => () => request.current?.abort(), [canAsk, connection?.id]);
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

  const label = context ? `第 ${context.game} 局 · 第 ${context.turn} 手 · ${context.side === "blue" ? "蓝方" : "红方"}${context.kind === "ban" ? "禁用" : "选人"}` : "";
  const waiting = exchanges.some(item => !item.answer && !item.error);
  async function send(text: string, local?: LaneCheck) {
    if (!text || !canAsk || !context || request.current) return;
    let query: Question | undefined = local;
    if (!query) {
      if (!connection) return;
      const messages: { role: "user" | "assistant"; content: string }[] = [];
      for (const previous of exchanges.filter(item => !item.local && item.answer).slice(-3)) {
        messages.push({ role: "user", content: `${previous.label}：${previous.question}` },
          { role: "assistant", content: previous.answer!.reply.slice(0, 4000) });
      }
      messages.push({ role: "user", content: text });
      query = { messages, connection };
    }
    const exchange = { label, question: text, local: Boolean(local) };
    const controller = new AbortController();
    request.current = controller;
    setExchanges(items => [...items, exchange]);
    const update = (result: Partial<Exchange>) =>
      setExchanges(items => items.map(item => item === exchange ? { ...item, ...result } : item));
    try {
      const answer = await askAssistant(context, query, controller.signal);
      if (!controller.signal.aborted) update({ answer });
      else update({ error: "提问已中止。" });
    } catch (error) {
      if (controller.signal.aborted) update({ error: "提问已中止。" });
      else if (local) update({ error: error instanceof Error ? error.message : "本地核对失败，请重试。" });
      else {
        setExchanges(items => items.filter(item => item !== exchange));
        setQuestion(draft => draft || text);
        onError(error instanceof Error ? error.message : "提问失败，请重试。");
      }
    } finally {
      request.current = null;
    }
  }

  return <section className={connection ? "bp-chat panel" : "bp-chat panel local-chat"} aria-labelledby="bp-chat-title">
    <header className="panel-heading"><h2 id="bp-chat-title"><MessagesSquare size={16} aria-hidden="true"/>{featureNames.chat}</h2>
      {label && <small className="ai-meta-pill">{label}</small>}
    </header>
    <div className="ai-panel-body">
      <div ref={transcript} className="ai-transcript" role="log" aria-label="本局对话" tabIndex={exchanges.length > 0 ? 0 : undefined}>
        {!exchanges.length && <p className="ai-notice">{connection
          ? "可先核对分路，也可以直接提问。"
          : "可用本机图鉴核对分路。自由提问需要先在「AI 辅助」连接模型。"}</p>}
        {exchanges.map((item, i) => <div className="ai-exchange" key={i}>
          <small>{item.label}{item.local && " · 本地核对"}</small><p className="ai-question">{item.question}</p>
          {item.answer?.reply || item.error
            ? <p className="ai-reply">{item.answer?.reply || item.error}</p>
            : <p className="ai-reply ai-reply-pending" role="status">
                <span>正在回复</span>
                <span className="ai-thinking-dots" aria-hidden="true"><i/><i/><i/></span>
              </p>}
          {item.answer?.evidence && <EvidenceDetails evidence={item.answer.evidence}/>}
        </div>)}
      </div>
      <div className="ai-chat-controls">
        {context && <LocalChecks key={context.turn} context={context} disabled={!canAsk || waiting} onAsk={send}/>}
        {connection && <form className="ai-compose field-surface" autoComplete="off" onSubmit={event => {
          event.preventDefault();
          if (!canAsk || waiting || !question.trim()) return;
          void send(question.trim());
          setQuestion("");
        }}>
          <label htmlFor={inputId} className="visually-hidden">询问 BP 建议</label>
          <input id={inputId} name="question" type="text" autoComplete="off" maxLength={1500} value={question}
            placeholder="询问当前局面的 BP 建议…" onChange={event => setQuestion(event.target.value)}
            onKeyDown={event => {
              if (event.key === "Enter" && (event.nativeEvent.isComposing || event.keyCode === 229)) {
                event.preventDefault();
              }
            }}
            disabled={!canAsk}/>
          <button type="submit" aria-label="发送问题" disabled={!canAsk || !question.trim() || waiting}><CornerDownLeft size={16} aria-hidden="true"/></button>
        </form>}
      </div>
    </div>
  </section>;
}
