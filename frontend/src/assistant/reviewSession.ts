import { askAssistant, type AdviceContext, type AssistantReply } from "./advice.ts";
import type { ChatTrace } from "./chatStream.ts";
import type { ModelConnection } from "./modelConnection.ts";
import type { PairInputs, ReviewStrategy } from "./pairReview.ts";

export type ReviewTask = {
  session: number; context: AdviceContext; inputs: PairInputs;
  strategy: Exclude<ReviewStrategy, "single">; connection: ModelConnection | null;
};
type Snapshot = { pending: boolean; progress?: string; error?: string; answer?: AssistantReply; trace?: ChatTrace };

export function reviewKey(task: ReviewTask) {
  return JSON.stringify([task.session, task.strategy, task.connection?.id, task.context, task.inputs]);
}

// 仅保留本页会商。已发送的请求即使被中止也可能计费，撤销、切页和失败均不自动重发。
export class ReviewSession {
  private cache = new Map<string, Snapshot>();
  private listeners = new Set<() => void>();
  private current?: { key: string; controller: AbortController };

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  read(key: string) { return this.cache.get(key); }

  private update(key: string, snapshot: Snapshot) {
    this.cache.delete(key);
    this.cache.set(key, snapshot);
    if (this.cache.size > 64) this.cache.delete(this.cache.keys().next().value!);
    this.listeners.forEach(listener => listener());
  }

  cancel(key: string) {
    if (this.current?.key !== key) return;
    this.current.controller.abort();
    this.current = undefined;
    this.update(key, { pending: false, error: "会商已停止。已发出的模型请求仍可能计费。" });
  }

  async run(task: ReviewTask, manual = false) {
    const key = reviewKey(task);
    if (this.current?.key === key || (!manual && (!task.connection || this.cache.has(key)))) return;
    if (this.current) this.cancel(this.current.key);
    const controller = new AbortController();
    const { signal } = controller;
    this.current = { key, controller };
    this.update(key, { pending: true, progress: "核对本手候选" });
    let trace: ChatTrace | undefined;
    try {
      const answer = await askAssistant(task.context, {
        draftReview: { ...task.inputs, strategy: task.strategy }, connection: task.connection,
      }, signal, {
        progress: progress => { if (!signal.aborted) this.update(key, { pending: true, progress }); },
        trace: value => { trace = value; },
      });
      if (!signal.aborted) this.update(key, { pending: false, answer, trace });
    } catch (cause) {
      if (signal.aborted) return;
      const error = cause instanceof TypeError ? "无法访问本地服务，请检查连接。"
        : cause instanceof Error ? cause.message : "本手会商失败。";
      this.update(key, { pending: false, error, trace });
    } finally {
      if (this.current?.controller === controller) this.current = undefined;
    }
  }
}
