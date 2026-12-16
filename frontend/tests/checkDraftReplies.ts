// Exercise the real client decoders against the Python services' wire format.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import type { AdviceContext } from "../src/assistant/advice.ts";
import { readBPAnalysis } from "../src/assistant/bpAnalysis.ts";
import { readPairReview } from "../src/assistant/pairReview.ts";

type Reply = { context: AdviceContext; analysis: unknown; review: unknown };

const replies: Reply[] = JSON.parse(readFileSync(0, "utf8"));
assert.equal(replies.length, 20);
for (const { context, analysis, review } of replies) {
  const parsed = readBPAnalysis(analysis, context, { recommendations: true, winEstimate: false });
  const options = readPairReview(review, context, true).options;
  assert.ok(parsed.recommendations.length > 0, "no recommendations at turn " + context.turn);
  assert.ok(options.length > 0, "no review options at turn " + context.turn);
  const selected = parsed.decision?.options[0];
  assert.ok(selected && options.some(option => option.title === selected.title), "different candidate at turn " + context.turn);
}
