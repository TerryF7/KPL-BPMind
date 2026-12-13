import test from "node:test";
import assert from "node:assert/strict";
import { finishGame, getScore, newPeakSeries, newSeries, recordHero, recordPeakLineup } from "../src/draft/series.ts";
import { draftTurn } from "../src/draft/turn.ts";
import { extensionSeries, restoreSession, serializeSession } from "../src/draft/simulationSession.ts";

const lineup = Array.from({ length: 5 }, (_, i) => ({ id: String(i + 100), name: `英雄 ${i + 1}` }));

test("extensions see confirmed ordinary play but never locked or settled blind lineups", () => {
  const regular = recordHero(newSeries(), lineup[0]);
  assert.equal(extensionSeries(regular), regular);
  const blue = recordPeakLineup(newPeakSeries("A"), "blue", lineup);
  const both = recordPeakLineup(blue, "red", lineup);
  assert.equal(extensionSeries(blue), null);
  assert.equal(extensionSeries(both), null);
  assert.equal(extensionSeries(finishGame(both, "B")), null);
});

test("reloading peak practice preserves the regular game, sides, turn and pending choice", () => {
  const regular = recordHero({ ...newSeries(5, false), blueTeam: "B" }, lineup[0]);
  const practice = { series: recordPeakLineup(newPeakSeries("A"), "blue", lineup), returnSelection: ["101"] };
  const saved = JSON.parse(serializeSession({ regular, practice }));
  assert.deepEqual(restoreSession(saved), { regular, practice });
  assert.deepEqual(restoreSession({ ...saved, practice: { series: {} } }), { regular, practice: null });
  assert.deepEqual(JSON.parse(serializeSession({ regular, practice: null })), regular);
});

test("old regular and stand-alone practice saves resume in their original mode", () => {
  const regular = recordHero(newSeries(3), lineup[0]);
  assert.deepEqual(restoreSession(regular.history), { regular, practice: null });
  const oldPractice = recordPeakLineup(newPeakSeries("B"), "blue", lineup);
  assert.deepEqual(restoreSession(oldPractice), {
    regular: { ...newSeries(7, true), blueTeam: "B" },
    practice: { series: oldPractice, returnSelection: [] },
  });
});

test("optional team selection follows the competitors after a side swap without changing the draft or score", () => {
  let series = newSeries(5);
  for (let i = 0; i < 20; i++) series = recordHero(series, { id: String(800 + i), name: "合成英雄" + i });
  const regular = { ...finishGame(series, "A"), blueTeam: "B" as const };
  const practice = { series: newPeakSeries("B"), returnSelection: [] };
  for (const teamIds of [{ A: "11" }, { B: "22" }, { A: "11", B: "22" }]) {
    const restored = restoreSession(JSON.parse(serializeSession({ regular, practice, teamIds })));
    assert.deepEqual(restored, { regular, practice, teamIds });
    assert.deepEqual(getScore(restored.regular), { A: 1, B: 0 });
    assert.equal(Object.hasOwn(restored.regular, "teamIds"), false);
  }
  assert.equal(draftTurn(regular, { A: "样例甲", B: "样例乙" })?.teamLabel, "蓝方 · 样例乙");
  assert.equal(draftTurn(regular)?.teamLabel, "蓝方 · B 队");
});

test("unexpected and duplicate team IDs cannot invalidate an otherwise usable save", () => {
  const regular = recordHero(newSeries(), lineup[0]);
  assert.deepEqual(restoreSession({ ...regular, teamIds: { A: "../", B: 22 } }), { regular, practice: null });
  assert.deepEqual(restoreSession({ ...regular, teamIds: { A: "11", B: "11" } }),
    { regular, practice: null, teamIds: { A: "11" } });
});
