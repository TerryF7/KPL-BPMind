// Synthetic regular draft for the Python contract test. Ban one Yuanliu form,
// then pick a different form to exercise both rules for the remaining pool.
import { newSeries, recordHero } from "../src/draft/series.ts";
import { canPair } from "../src/assistant/advice.ts";
import { analysisContext, eligibleFeatures } from "../src/assistant/bpAnalysis.ts";

const ids = ["581", "101", "102", "103", "582",
  ...Array.from({ length: 18 }, (_, i) => String(i + 104)), "583", "584", "585"];
const catalog = {
  fetchedAt: "2026-01-01", sourceUrl: "https://example.com",
  heroes: ids.map(id => ({ id, name: `样例${id}`, avatar: "", roles: ["辅助"], lanes: ["游走"] })),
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
console.log(JSON.stringify(positions));
