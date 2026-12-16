import { assistantMessage, type AdviceContext, type AssistantReply, type Message, type MessagePosition } from "./advice.ts";
import type { Series } from "../draft/series.ts";
import type { TeamIds } from "../draft/simulationSession.ts";

export type Exchange = {
  position: MessagePosition; prefix: string[]; question: string; local: boolean; answer?: AssistantReply;
};

export function confirmedPrefix(context: AdviceContext) {
  return context.history.map(action => action.heroId);
}

type ChatSession = { session: number; teams: TeamIds; gameVersion?: string; connectionId?: string };

// 切页、查看历史和暂时无法提问都不改变本局身份。清空本局时 session 会递增。
export function gameKey(series: Series, { session, teams, gameVersion, connectionId }: ChatSession) {
  return JSON.stringify([session, teams.A, teams.B, series.blueTeam, series.games.length,
    series.bestOf, series.globalBP, gameVersion, connectionId]);
}

export function chatMessages(exchanges: Exchange[], current: Exchange): Message[] {
  const messages: Message[] = [];
  // 只沿用当前局面的祖先。撤销并改选后，另一条分支的回答不能作为追问依据。
  const previous = exchanges.filter(item => !item.local && item.answer && !item.answer.pairReview &&
    item.position.game === current.position.game &&
    item.prefix.every((hero, i) => current.prefix[i] === hero)).slice(-3);
  for (const item of previous) {
    messages.push({ role: "user", content: item.question, position: item.position }, assistantMessage(item.answer!));
  }
  return [...messages, { role: "user", content: current.question }];
}
