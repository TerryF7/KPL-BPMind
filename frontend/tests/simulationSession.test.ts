import test from "node:test";
import assert from "node:assert/strict";
import { finishGame, getScore, newPeakSeries, newSeries, recordHero, recordPeakLineup } from "../src/draft/series.ts";
import { draftTurn } from "../src/draft/turn.ts";
import { extensionSeries, restoreSession, serializeSession } from "../src/draft/simulationSession.ts";
import { initialSimulation, simulatorReducer } from "../src/draft/simulatorState.ts";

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

test("a hidden practice lineup cannot be reopened or undone until blue is explicitly revealed", () => {
  const regular = recordHero(newSeries(), lineup[0]);
  const start = initialSimulation({ regular, practice: null, teamIds: { B: "22" } });
  const practice = simulatorReducer(start, { type: "practice", selection: ["101"] });
  const next = recordPeakLineup(practice.workspace.practice!.series, "blue", lineup);
  const locked = simulatorReducer(practice, { type: "confirm", next });
  assert.equal(simulatorReducer(locked, { type: "undo" }), locked);
  assert.equal(simulatorReducer(locked, { type: "reopenBlue" }), locked);
  const visible = simulatorReducer(locked, { type: "reveal", visible: true });
  const reopened = simulatorReducer(visible, { type: "reopenBlue" });
  assert.deepEqual(reopened.selectedIds, lineup.map(hero => hero.id));
  assert.deepEqual(reopened.workspace.practice!.series.history, []);
  const cleared = simulatorReducer(reopened, { type: "reset", target: "game" });
  assert.equal(cleared.revealLocked, false);
  assert.deepEqual(cleared.selectedIds, []);
  assert.equal(cleared.session, 1);
  const restored = simulatorReducer(cleared, { type: "return" });
  assert.deepEqual(restored.selectedIds, ["101"]);
  assert.deepEqual(restored.workspace, start.workspace);
});

test("correcting an earlier game keeps an active preview unless the draft mode or outcome changes", () => {
  const regular = newSeries(7);
  const initial = initialSimulation({ regular, practice: null });
  const current = { ...initial, historyOpen: true, selectedIds: ["100"] };
  const ongoing = { ...regular, games: [{ winner: "A" as const, blueTeam: "B" as const, history: [] }] };
  const corrected = simulatorReducer(current, { type: "correct", next: ongoing });
  assert.equal(corrected.historyOpen, true);
  assert.deepEqual(corrected.selectedIds, ["100"]);
  const decided = { ...regular, games: Array(4).fill(ongoing.games[0]) };
  const finished = simulatorReducer(corrected, { type: "correct", next: decided });
  assert.deepEqual(finished.selectedIds, []);
  assert.equal(finished.historyOpen, true);
  const reopened = simulatorReducer(finished, { type: "correct", next: ongoing });
  assert.equal(reopened.historyOpen, false);
});
