import { useState } from "react";
import type { ChatTrace } from "./chatStream";

export function ChatTraceView({ trace, pair = false }: { trace: ChatTrace; pair?: boolean }) {
  const failed = trace.steps.findIndex(step => ["失败", "已拦截", "超时", "重试", "已取消", "部分完成"].includes(step.status));
  const [index, setIndex] = useState(Math.max(0, failed));
  const step = trace.steps[index];
  return <details className="ai-evidence ai-trace">
    <summary>执行轨迹 · {trace.status} · {trace.ms} ms</summary>
    <p>请求 <code>{trace.traceId}</code> · {trace.route}</p>
    {trace.budget && <p>本轮剩余 {trace.budget.steps} 步 · {trace.budget.requests} 次模型请求
      · {trace.budget.tokens == null ? "Token 用量未知" : `${trace.budget.tokens} Token`}</p>}
    {step && <>
      <div className="ai-trace-controls">
        <button type="button" disabled={!index} onClick={() => setIndex(index - 1)}>上一步</button>
        <span>{index + 1} / {trace.steps.length}</span>
        <button type="button" disabled={index === trace.steps.length - 1} onClick={() => setIndex(index + 1)}>下一步</button>
        {failed >= 0 && <button type="button" onClick={() => setIndex(failed)}>首个异常</button>}
      </div>
      <div aria-live="polite" aria-atomic="true">
        <p><strong>{step.kind} · {step.status}</strong> · {step.ms} ms
          {step.tokens != null && ` · ${step.tokens} Token`}{step.retry > 0 && ` · 重试 ${step.retry} 次`}</p>
        {step.step !== step.kind && <p>{step.step}</p>}
        {step.deps.length > 0 && <p>前置步骤 {step.deps.join("、")}</p>}
        {step.callId && <p>调用 <code>{step.callId}</code></p>}
        {!!step.refs.length && <p>{pair ? "会商依据" : "统计依据"}第 {step.refs.map(i => i + 1).join("、")} {pair ? "条" : "行"}</p>}
        {step.reason && <p>原因 {step.reason}</p>}
      </div>
    </>}
  </details>;
}
