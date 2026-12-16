// Synthetic regular draft for the Python contract test. Ban one Yuanliu form,
// then pick a different form to exercise both rules for the remaining pool.
import { newSeries, recordHero } from "../src/draft/series.ts";
import { canPair } from "../src/assistant/advice.ts";
import { matchPositions } from "../src/heroes/catalog.ts";
import { analysisContext, eligibleFeatures, pairReviewInputs } from "../src/assistant/bpAnalysis.ts";

const ids = ["581", "101", "102", "103", "582",
  ...Array.from({ length: 22 }, (_, i) => String(i + 104)), "583", "584", "585"];
// Each side can finish a five-lane lineup. The remaining heroes cover every
// lane, so all twenty turns produce nonempty recommendations and reviews.
const picks: Record<number, string> = {
  5: "打野", 6: "对抗路", 7: "打野", 8: "发育路", 9: "对抗路", 10: "游走",
  17: "发育路", 18: "游走", 19: "中路", 20: "中路",
};
const catalog = {
  fetchedAt: "2026-01-01", sourceUrl: "https://example.com",
  heroes: ids.map((id, i) => ({
    id, name: `样例${id}`, avatar: "", roles: [], lanes: [picks[i + 1] ?? matchPositions[i % matchPositions.length]],
  })),
};
let series = newSeries();
const positions = [];
for (const hero of catalog.heroes.slice(0, 20)) {
  const context = analysisContext(series, catalog);
  if (!context || !("side" in context)) throw new Error("普通局在第 20 手前结束");
  positions.push({
    context, pair: canPair(context),
    ...eligibleFeatures(context, { recommendations: true, winEstimate: true }),
  });
  series = recordHero(series, hero);
}
const context = analysisContext(series, catalog);
positions.push({ context, ...eligibleFeatures(context, { recommendations: true, winEstimate: true }) });
console.log(JSON.stringify({ positions, inputs: pairReviewInputs(series, catalog) }));
