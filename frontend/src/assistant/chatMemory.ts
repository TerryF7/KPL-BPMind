import { assistantMessage, type AdviceContext, type AssistantReply, type Message, type MessagePosition } from "./advice.ts";

export type Exchange = {
  position: MessagePosition; prefix: string[]; question: string; local: boolean; answer?: AssistantReply;
};

export function confirmedPrefix(context: AdviceContext) {
  return context.history.map(action => action.heroId);
}

export function gameKey(context: AdviceContext | null, first: string, second: string) {
  if (!context) return "";
  const blue = context.side === "blue" ? context.team : context.team === "A" ? "B" : "A";
  return JSON.stringify([first, second, context.gameVersion, context.game, context.globalBP, context.bestOf, blue]);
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
