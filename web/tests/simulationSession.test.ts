import test from "node:test";
import assert from "node:assert/strict";
import { newPeakSeries, newSeries, recordHero, recordPeakLineup } from "../src/series.ts";
import { restoreSession, serializeSession } from "../src/simulationSession.ts";

const lineup = Array.from({ length: 5 }, (_, i) => ({ id: String(i + 100), name: `英雄 ${i + 1}` }));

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
