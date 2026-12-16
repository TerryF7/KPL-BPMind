import { useEffect, useId, useMemo, useState, useSyncExternalStore } from "react";
import { UsersRound } from "lucide-react";
import { canPair } from "./advice";
import { ChatTraceView } from "./ChatTraceView";
import { reviewKey, ReviewSession, type ReviewTask } from "./reviewSession";
import { PairReviewView } from "./PairReviewView";
import { reviewPins } from "./pairReview";

export function useDraftReview(task: ReviewTask | null, active: boolean, automatic: boolean) {
  const [store] = useState(() => new ReviewSession());
  const key = useMemo(() => task ? reviewKey(task) : "", [task]);
  const state = useSyncExternalStore(store.subscribe, () => store.read(key));

  useEffect(() => {
    if (active && key) return () => store.cancel(key);
  }, [store, key, active]);

  useEffect(() => {
    if (!active || !automatic || !task?.connection || state) return;
    let valid = true;
    queueMicrotask(() => { if (valid) void store.run(task); });
    return () => { valid = false; };
  }, [store, task, active, automatic, state]);

  const result = state?.answer?.pairReview;
  const label = result?.status === "local" ? "本地候选" : result?.status === "disagree" ? "评审分歧" : "评审建议";
  return { state, active, task, label, pins: reviewPins(result),
    start: () => { if (active && task) void store.run(task, true); },
    cancel: () => store.cancel(key) };
}

const execution = { local: "仅本地核对", single: "单 Agent", dual: "双 Agent" };

export function DraftReview({ review }: { review: ReturnType<typeof useDraftReview> }) {
  const notice = useId();
  const { state, active, task, start, cancel } = review;
  if (!task) return null;
  const { context, connection, strategy } = task;
  const answer = state?.answer;
  const result = answer?.pairReview;
  const route = answer?.reviewRoute;
  const pair = canPair(context);
  const canRetry = !!state?.error || (connection && (result?.status === "partial" || result?.status === "local"));
  const label = strategy === "dual" ? "每手双 Agent" : "自适应";
  const side = context.side === "blue" ? "蓝方" : "红方";
  const action = context.kind === "ban" ? "禁用" : pair ? "连选" : "选人";
  return <section className="panel draft-review" aria-labelledby="draft-review-heading">
    <header className="panel-heading">
      <h2 id="draft-review-heading"><UsersRound size={17} aria-hidden="true"/>{pair ? "双选评审" : "本手评审"}</h2>
      <span className="meta-pill">第 {context.turn}{pair && `–${context.turn + 1}`} 手 · {side}{action}</span>
      <span className="draft-route">{route ? (strategy === "adaptive" ? "自适应 · " : "") + execution[route.execution] : label}</span>
      {(!result || canRetry) && <div className="pair-trigger">
        <small id={notice}>{connection ? "最多 2 次请求" : "未连接模型，仅本地核对"}</small>
        <button type="button" className="text-button" aria-describedby={notice} disabled={!active}
          onClick={state?.pending ? cancel : start}>{state?.pending ? "停止" : canRetry ? "重新评审" : connection ? "开始评审" : "查看候选"}</button>
      </div>}
    </header>
    {state && <div className="ai-panel-body">
      <div role="status">
        {state.pending && <p className="ai-notice">{state.progress}…</p>}
        {state.error && <p className="ai-notice">{state.error}</p>}
        {answer && <p className="draft-summary">{answer.reply}</p>}
        {strategy === "adaptive" && route && route.execution !== "local" && <p className="ai-notice">{route.reason}</p>}
      </div>
      {result && !!result.options.length && <details className="draft-details">
        <summary>{result.reviews.length ? "查看推荐理由与依据" : "查看本地候选与依据"}</summary>
        <PairReviewView result={result} trace={state.trace}/>
      </details>}
      {state.trace && <ChatTraceView key={state.trace.traceId} trace={state.trace} pair/>}
    </div>}
  </section>;
}
