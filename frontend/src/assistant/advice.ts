import { canPair } from "./draftOption.ts";
import { isRecord } from "./responseChecks.ts";
import { readPairReview, readReviewRoute, type PairInputs, type PairReview, type ReviewRoute, type ReviewStrategy } from "./pairReview.ts";
import { streamReply, type ChatEvents } from "./chatStream.ts";
import { connectionHeaders, type ModelConnection } from "./modelConnection.ts";
import { snapshotDate, type Catalog } from "../heroes/catalog.ts";
import { actionUsesHero, phaseNames } from "../draft/bpRules.ts";
import { currentTurns, isPeak, otherTeam, teamOnSide, unavailableReason, type Series, type Team } from "../draft/series.ts";

export function confirmedHistory(series: Series, catalog: Catalog) {
  return series.history.map(({ side, kind, heroId, hero }) => {
    const action = { side, kind, heroId, hero };
    if (kind === "ban") return action;
    const entry = catalog.heroes.find(h => h.id === heroId && h.name === hero);
    return entry ? { ...action, roles: entry.roles, lanes: entry.lanes ?? [] } : action;
  });
}

export function adviceContext(series: Series, catalog: Catalog | null, teamIds: Partial<Record<Team, string>> = {}) {
  const turn = currentTurns(series)[series.history.length];
  if (!turn || !catalog || isPeak(series)) return null;
  const legalHeroes = catalog.heroes
    .filter(hero => !hero.scopeNote && !unavailableReason(series, hero))
    .map(({ id, name, roles, lanes }) => ({ id, name, roles, lanes }));
  // 本手合法池已按换边后的目标战队过滤。双方都能抢还要求任一队前局均未选用。
  const priorPicks = series.globalBP && series.games.length > 0
    ? series.games.flatMap(game => game.history.filter(action => action.kind === "pick")) : null;
  return {
    game: series.games.length + 1,
    turn: series.history.length + 1,
    side: turn.side,
    team: teamOnSide(series.blueTeam, turn.side),
    ...(teamIds[series.blueTeam] && { blueTeamId: teamIds[series.blueTeam] }),
    ...(teamIds[otherTeam(series.blueTeam)] && { redTeamId: teamIds[otherTeam(series.blueTeam)] }),
    kind: turn.kind,
    phase: phaseNames[turn.phase],
    bestOf: series.bestOf,
    globalBP: series.globalBP,
    gameVersion: catalog.gameVersion || "未知",
    bpReference: { decisionDate: catalog.laneDate ?? snapshotDate(new Date().toISOString()) },
    history: confirmedHistory(series, catalog),
    legalHeroes,
    ...(priorPicks && { sharedPickIds: legalHeroes
      .filter(hero => !priorPicks.some(action => actionUsesHero(action, hero))).map(hero => hero.id) }),
  };
}

export type AdviceContext = NonNullable<ReturnType<typeof adviceContext>>;
export type LaneCheck = { check: "lineups" } | { check: "fit"; heroId?: string };

export { canPair };

// Only standalone checks bypass the model. Keep tactical follow-ups in the conversation.
export function localCheck(text: string, context: AdviceContext): LaneCheck | { error: string } | null {
  const question = text.normalize("NFKC").trim().replace(/[。?]+$/, "").trimEnd();
  if (question === "双方分路" || question === "双方还缺哪些分路") return { check: "lineups" };
  if (question === "本手补位" || question === "本手谁能补位") return { check: "fit" };
  const pair = /^双选补位(?:\s+(\S+))?$/.exec(question);
  if (!pair) return null;
  if (!canPair(context)) return { error: "只能在连选的第一手核对双选补位。" };
  if (!pair[1]) return { check: "fit" };
  const hero = context.legalHeroes.find(candidate => candidate.name.normalize("NFKC") === pair[1]);
  return hero ? { check: "fit", heroId: hero.id } : { error: "请填写本手可选英雄的完整名称。" };
}

type ReviewScope = { leagueId: string } & (
  | { topic: "event" }
  | { topic: "hero"; hero?: string | null; turn?: number | null }
  | { topic: "relations"; trigger: string; candidate?: string | null; context: "own" | "enemy"; turn?: number | null }
  | { topic: "team"; team: string }
  | { topic: "player"; team: string; player: string; hero?: string | null }
);
type Comparison = { leagueId: string; ids: string[]; metrics: string[]; pool: boolean; previous: boolean; lane?: string | null };

function validComparison(data: unknown): data is Comparison {
  const metrics = ["普通局胜率", "普通局 BP 率", "蓝方可一抢时选用", "选用 / 禁用", "巅峰对决胜率"];
  return isRecord(data) && Object.keys(data).every(k => ["leagueId", "ids", "metrics", "pool", "previous", "lane"].includes(k))
    && typeof data.leagueId === "string" && /^\d{1,32}$/.test(data.leagueId)
    && Array.isArray(data.ids) && data.ids.length >= 1 && data.ids.length <= 3 && new Set(data.ids).size === data.ids.length
    && data.ids.every(id => typeof id === "string" && /^[1-9]\d{0,9}$/.test(id))
    && typeof data.pool === "boolean" && typeof data.previous === "boolean"
    && Array.isArray(data.metrics) && data.metrics.length <= 5 && data.metrics.every(m => metrics.includes(m))
    && data.pool === (data.metrics.length === 0)
    && (data.lane == null || (data.pool && typeof data.lane === "string" && ["对抗路", "中路", "打野", "发育路", "游走"].includes(data.lane)));
}

export type MessagePosition = Pick<AdviceContext, "game" | "turn">;
export type Message = { role: "user"; content: string; position?: MessagePosition }
  | { role: "assistant"; content: string; review?: ReviewScope; comparison?: Comparison };

export type LookupEvidence = {
  callId: string;
  lane: string | null;
  heroes: { id: string; name: string; lanes: string[] }[];
  unknownLaneCount: number;
  unseen?: { id: string; name: string }[];
};
export type AnalyticsEvidence = {
  callId: string;
  leagueId: string;
  league: string;
  sourceVersion: string;
  facts: { label: string; value: string; numerator?: number; denominator?: number }[];
  notes: string[];
  scope?: ReviewScope;
};
export type AssistantReply = { reply: string; comparison?: Comparison; pairReview?: PairReview; reviewRoute?: ReviewRoute;
  evidence?: LookupEvidence; analyticsEvidence?: AnalyticsEvidence };

function validScope(value: unknown, league: unknown): value is ReviewScope {
  if (!isRecord(value) || value.leagueId !== league || typeof league !== "string" || !/^\d{1,32}$/.test(league)) return false;
  const id = (v: unknown) => typeof v === "string" && /^[1-9]\d{0,9}$/.test(v);
  const turn = value.turn == null || (Number.isInteger(value.turn) && Number(value.turn) >= 1 && Number(value.turn) <= 17);
  const team = typeof value.team === "string" && /^(?:series-(?:api|report)-)?\d{1,32}$/.test(value.team);
  const only = (...keys: string[]) => Object.keys(value).every(k => k === "leagueId" || k === "topic" || keys.includes(k));
  switch (value.topic) {
    case "event": return only();
    case "hero": return only("hero", "turn") && (value.hero == null || id(value.hero)) && turn;
    case "relations": return only("trigger", "candidate", "context", "turn") && id(value.trigger) &&
      (value.candidate == null || id(value.candidate)) && (value.context === "own" || value.context === "enemy") && turn;
    case "team": return only("team") && team;
    case "player": return only("player", "hero", "team") && team && typeof value.player === "string" &&
      value.player.trim().length > 0 && value.player.length <= 80 && (value.hero == null || id(value.hero));
    default: return false;
  }
}

export function assistantMessage(answer: AssistantReply): Message {
  if (answer.comparison) return { role: "assistant", content: "赛事对比", comparison: answer.comparison };
  const scope = answer.analyticsEvidence?.scope;
  if (answer.analyticsEvidence) return { role: "assistant", content: "赛事复盘", ...(scope && { review: scope }) };
  return { role: "assistant", content: answer.reply.slice(0, 4000) };
}

export function readAssistantReply(body: unknown, context: AdviceContext, pair: boolean | ReviewStrategy = false): AssistantReply {
  if (!isRecord(body) || typeof body.reply !== "string" || !body.reply.trim()) {
    throw new Error("本地 AI 服务未能返回回复，请重试。");
  }
  const reply = body.reply.trim();
  if (body.comparison != null) {
    if (pair || body.pairReview != null || body.reviewRoute != null || body.analyticsEvidence != null ||
        body.evidence != null || !validComparison(body.comparison)) throw new Error("对比范围未通过核对。");
    return { reply, comparison: body.comparison };
  }
  if (pair || body.pairReview != null || body.reviewRoute != null) {
    if (!pair || (pair === true && (!canPair(context) || body.reviewRoute != null)) || body.analyticsEvidence != null || body.evidence != null)
      throw new Error("评审结果与当前提问不符。");
    const pairReview = readPairReview(body.pairReview, context, pair !== true);
    return pair === true ? { reply, pairReview } :
      { reply, pairReview, reviewRoute: readReviewRoute(body.reviewRoute, context, pair, pairReview) };
  }
  let analyticsEvidence: AnalyticsEvidence | undefined;
  if (body.analyticsEvidence != null) {
    const data = body.analyticsEvidence;
    if (!isRecord(data) ||
        ![data.callId, data.leagueId, data.league, data.sourceVersion].every(s => typeof s === "string" && s.trim()) ||
        (data.scope != null && !validScope(data.scope, data.leagueId)) ||
        !Array.isArray(data.notes) || !data.notes.every(note => typeof note === "string") ||
        !Array.isArray(data.facts) || !data.facts.every(f => isRecord(f) &&
          typeof f.label === "string" && typeof f.value === "string" &&
          [f.numerator, f.denominator].every(n => n == null || (Number.isSafeInteger(n) && Number(n) >= 0)))) {
      throw new Error("赛事查询依据无效，请重试。");
    }
    analyticsEvidence = data as AnalyticsEvidence;
  }
  const result = analyticsEvidence ? { reply, analyticsEvidence } : { reply };
  if (body.evidence == null) return result;
  const evidence = body.evidence;
  const mismatch = "工具结果与提问时的局面不一致，请重试。";
  if (!isRecord(evidence) || typeof evidence.callId !== "string" || !evidence.callId.trim() ||
      (evidence.lane !== null && (typeof evidence.lane !== "string" || !evidence.lane.trim())) ||
      !Array.isArray(evidence.heroes)) throw new Error(mismatch);

  const { lane, callId } = evidence;
  const heroes = context.legalHeroes.filter(hero => lane === null || hero.lanes?.includes(lane))
    .map(({ id, name, lanes }) => ({ id, name, lanes: lanes ?? [] }));
  // 未出场组只从提问时的合法池还原，不接受模型添加的名字。
  const unseen = context.legalHeroes.filter(h => !h.lanes?.length).map(({ id, name }) => ({ id, name }));
  const unknownLaneCount = unseen.length;
  if (evidence.unknownLaneCount !== unknownLaneCount || evidence.heroes.length !== heroes.length ||
      !evidence.heroes.every((item: unknown, index) => {
        const expected = heroes[index];
        return isRecord(item) && item.id === expected.id && item.name === expected.name &&
          Array.isArray(item.lanes) && item.lanes.length === expected.lanes.length &&
          item.lanes.every((value, i) => value === expected.lanes[i]);
      })) throw new Error(mismatch);
  return { ...result, evidence: { callId, lane, heroes, unknownLaneCount, ...(unseen.length && { unseen }) } };
}

export type Question = LaneCheck | ({ connection: ModelConnection | null } &
  ({ messages: Message[] } | { pairReview: PairInputs } | { draftReview: PairInputs & { strategy: ReviewStrategy } }));

export async function askAssistant(context: AdviceContext, question: Question, signal: AbortSignal, events?: ChatEvents): Promise<AssistantReply> {
  const connection = "connection" in question ? question.connection : null;
  const pair = "pairReview" in question;
  const expected = "draftReview" in question ? question.draftReview.strategy : pair;
  if (pair && !canPair(context)) throw new Error("只能在连选的第一手发起双选评审。");
  const body = pair ? { mode: "pairReview", context, ...question.pairReview }
    : "draftReview" in question ? { mode: "draftReview", context, ...question.draftReview }
    : "messages" in question ? { context, messages: question.messages } : { context, ...question };
  const response = await fetch("/api/ai/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: events ? "application/x-ndjson" : "application/json", ...connectionHeaders(connection),
      ...("connection" in question && !connection && { "X-BPMind-Local-Only": "1" }) },
    cache: "no-store", redirect: "error",
    body: JSON.stringify(body),
    signal,
  });
  if (events && response.ok && response.headers.get("content-type")?.split(";")[0] === "application/x-ndjson") {
    return readAssistantReply(await streamReply(response, signal, events), context, expected);
  }
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(typeof result?.detail === "string" ? result.detail : "本地 AI 服务未能返回回复，请重试。");
  }
  return readAssistantReply(result, context, expected);
}
