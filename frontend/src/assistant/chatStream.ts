import { isRecord } from "./responseChecks.ts";

type Step = {
  step: string; status: string; kind: string; ms: number; retry: number; tokens?: number;
  refs: number[]; deps: string[]; callId?: string; reason?: string;
};
type Budget = { ms: number; steps: number; requests: number; tokens?: number };
export type ChatTrace = { traceId: string; status: string; route: string; ms: number; steps: Step[]; budget?: Budget };
export type ChatEvents = { progress: (label: string) => void; trace: (trace: ChatTrace) => void };

const kinds = new Map(Object.entries({
  plan: "规划查询", tool: "查询数据", model: "请求模型", context: "整理局面", answer: "核验回答",
}));
const statuses = new Map(Object.entries({
  running: "进行中", ok: "完成", failed: "失败", partial: "部分完成", blocked: "已拦截", clarify: "待澄清",
  cached: "复用结果", retry: "重试", cancelled: "已取消", timeout: "超时",
}));
const routes = new Map(Object.entries({
  knowledge: "版本公告", draft_review: "本手评审",
  pair_review: "双选评审", clarify: "补充信息", mixed: "复盘与本手", review: "赛事复盘", comparison: "跨届比较",
  local: "本地核对", agent: "工具查询", direct: "直接回答",
}));
const steps = new Map(Object.entries({
  repair: "修正工具参数", metric_plan: "选择对比指标", research_plan: "核对对比范围",
  verify_facts: "核对所问指标", research_read: "查询对比数据", memory: "核对追问范围", knowledge: "检索版本公告",
  model_combined: "合并分析阵容与对手",
  pair_evidence: "核对候选方案与双方可选池", lineup: "阵容分析", opponent: "对手分析",
  model_lineup: "请求阵容分析", model_opponent: "请求对手分析", pair_merge: "核验并汇总评审",
  analytics_init: "初始化赛事统计数据",
  report_fit: "生成单届完整统计", report_interval: "按系列赛重抽 500 次",
  decision: "校验本轮分路与组合", validate: "检查调用权限", citation: "核对引用", statistics: "统计依据", snapshot: "生成局面快照",
  mixed: "汇总多个问题", scope: "确认范围", local_check: "分路核对",
  route: "识别问题", context: "整理局面", model: "请求模型", answer: "核验回答", comparison: "汇总跨届数据",
  candidates: "合法候选", player_pool: "统计选手英雄池", hero_stats: "英雄统计", get_hero_stats: "英雄统计",
  list_legal_heroes: "查询合法候选", get_hero_relations: "英雄关系", get_team_stats: "战队统计",
  get_event_stats: "赛事概况", get_player_stats: "选手统计", get_hero_lane_stats: "历史分路", get_bp_relations: "近期搭配",
}));
const reasons = new Map(Object.entries({
  intent_mismatch: "查询条件与问题不符", invalid_arguments: "工具参数格式或取值有误", no_match: "查询对象未匹配", exhausted: "已用完本轮纠错机会",
  disagree: "两方意见不同", local_only: "仅本地核对",
  invalid_reference: "方案或引用编号不符", missing_reference: "缺少必引的补位、争抢或末选依据",
  multiline: "战术字段含换行", hero_mention: "战术推断含英雄名", numeric_claim: "战术推断含数字或胜率",
  certainty_claim: "战术推断含绝对化判断", stat_restatement: "战术推断复述统计或比较结论",
  pick_stage: "战术推断混入禁选动作或越过当前手次", lane_conflict: "所称空位与已知分路不符",
  focus_conflict: "负责行动的分路不在所选组合中", actor_conflict: "执行动作的阵营或分路不符",
  unconfirmed_enemy: "预判对象不在对方已选阵容中", passive_threat: "未说明对方如何主动施压",
  contest_scope: "阵容评审引用了对手争抢信息", contest_unknown: "争抢情况未知，无法支持该判断",
  contest_conflict: "争抢判断与候选分路不符", last_pick_conflict: "红方末选依据不支持该判断",
  fact_conflict: "战术推断含未核验的统计或与局面不符",
  invalid_format: "模型返回格式错误", unsupported_claim: "战术推断含未核验的事实或英雄名", refusal: "模型拒答",
  abstain: "依据不足，暂不推荐", invalid_answer: "回答或引用未通过校验", budget: "已达预算", invalid_call: "工具请求未通过校验",
  output_limit: "模型达到输出上限", incomplete_reply: "模型未完成回答", empty_reply: "模型未返回正文",
  missing: "证据不完整", missing_data: "缺少数据", tool_error: "工具执行失败",
  model_error: "模型未正常返回", lookup: "数据无法匹配", scope: "超出查询范围", deadline: "已达时限",
  storage: "查询数据失败", timeout: "请求超时", entity: "需补充查询对象", unavailable: "暂无数据",
}));
function stepLabel(value: unknown) {
  const id = code(value);
  const rank = /^hero_([0-2])_(current|previous)$/.exec(id);
  return rank ? `第 ${Number(rank[1]) + 1} 名英雄 · ${rank[2] === "current" ? "本届" : "上届"}一抢率` : steps.get(id) ?? "子任务";
}

const invalid = "未能核实本次咨询的执行记录，请重试。";

function amount(value: unknown) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) throw new Error(invalid);
  return value;
}

function code(value: unknown) {
  if (typeof value !== "string" || !/^[a-zA-Z0-9_:.\-]{1,80}$/.test(value)) throw new Error(invalid);
  return value;
}

function readStep(value: unknown): Step {
  if (!isRecord(value) || !Array.isArray(value.refs) || !Array.isArray(value.deps)
      || (value.callId != null && !/^[a-f0-9]{16}$/.test(code(value.callId)))) throw new Error(invalid);
  return {
    step: stepLabel(value.step), kind: kinds.get(code(value.kind)) ?? "子任务", ms: amount(value.ms),
    status: statuses.get(code(value.status)) ?? "未知", retry: amount(value.retry),
    refs: value.refs.map(amount), deps: value.deps.map(stepLabel),
    tokens: value.tokens == null ? undefined : amount(value.tokens),
    callId: value.callId == null ? undefined : code(value.callId),
    reason: value.reason == null ? undefined : reasons.get(code(value.reason)) ?? "未能完成该步骤",
  };
}

function readTrace(value: unknown, traceId: string): ChatTrace {
  if (!isRecord(value) || value.traceId !== traceId || !Array.isArray(value.steps) || value.steps.length > 128) {
    throw new Error(invalid);
  }
  let budget: Budget | undefined;
  if (value.budget != null) {
    const b = value.budget;
    if (!isRecord(b)) throw new Error(invalid);
    budget = { ms: amount(b.ms), steps: amount(b.steps), requests: amount(b.requests),
      tokens: b.tokens == null ? undefined : amount(b.tokens) };
  }
  return { traceId, budget, ms: amount(value.ms), status: statuses.get(code(value.status)) ?? "未知",
    route: routes.get(code(value.route)) ?? "咨询", steps: value.steps.map(readStep) };
}

// 进度行只接收状态，不拼接模型草稿。完整的终止帧仍须通过 readAssistantReply 校验。
export async function streamReply(response: Response, signal: AbortSignal, events: ChatEvents): Promise<unknown> {
  if (!response.body) throw new Error(invalid);
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let buffer = "", traceId = "", bytes = 0;
  const cancel = () => { void reader.cancel().catch(() => {}); };
  signal.addEventListener("abort", cancel, { once: true });
  try {
    while (true) {
      signal.throwIfAborted();
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      bytes += value?.byteLength ?? 0;
      if (bytes > 2 ** 20) throw new Error(invalid);
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split("\n");
      buffer = done ? "" : lines.pop()!;
      for (const line of lines) {
        if (!line.trim()) continue;
        let frame: unknown;
        try { frame = JSON.parse(line); } catch { throw new Error(invalid); }
        if (!isRecord(frame)) throw new Error(invalid);
        traceId ||= code(frame.traceId);
        if (!/^[a-f0-9]{32}$/.test(traceId) || frame.traceId !== traceId) throw new Error(invalid);
        if (frame.type === "progress") {
          const kind = steps.get(String(frame.step)) ?? kinds.get(String(frame.kind)) ?? "处理咨询";
          events.progress(`${kind} · ${statuses.get(String(frame.status)) ?? "进行中"}`);
          continue;
        }
        if (frame.type !== "answer" && frame.type !== "error") throw new Error(invalid);
        events.trace(readTrace(frame.trace, traceId));
        if (frame.type === "error") throw new Error(typeof frame.detail === "string" ? frame.detail : invalid);
        return frame.answer;
      }
      if (done) throw new Error("咨询连接提前结束，请重试。");
    }
  } finally {
    signal.removeEventListener("abort", cancel);
    cancel();
    reader.releaseLock();
  }
}
