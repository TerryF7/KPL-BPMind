import assert from "node:assert/strict";
import test from "node:test";
import {
  canChooseNextSide, clearCurrentDraft, consecutiveTurnCount, correctGameWinner, currentTurns, finishGame, getScore, isPeak, newPeakSeries, newSeries,
  peakLineupConflict, recordHero, recordHeroes, recordPeakLineup, restoreSeries, seriesFormats, seriesGameNumber,
  seriesWinner, unavailableReason, type BestOf, type Series, type Team,
} from "../src/draft/series.ts";

const hero = (id: number) => ({ id: String(id), name: `英雄${id}` });

function fillGame(series: Series): Series {
  const offset = 1000 * (series.games.length + 1);
  const total = currentTurns(series).length;
  assert.ok(total > 0);
  while (series.history.length < total) {
    series = recordHero(series, hero(offset + series.history.length + 1));
  }
  return series;
}

function splitGames(series: Series, count: number): Series {
  for (let i = 0; i < count; i++) {
    series = finishGame(fillGame(series), i % 2 === 0 ? "A" : "B");
  }
  return series;
}

test("clearing the current draft keeps previous results, global usage and the chosen sides after reload", () => {
  const second = { ...splitGames(newSeries(5), 1), blueTeam: "B" as const, nextBlueTeam: "A" as const };
  const full = fillGame(second);
  for (const draft of [recordHero(second, hero(2001)), full]) {
    const cleared = clearCurrentDraft(draft);
    assert.deepEqual(cleared, second);
    assert.deepEqual(restoreSeries(JSON.parse(JSON.stringify(cleared))), second);
    assert.equal(unavailableReason(cleared, hero(1005)), "对手用过不用禁");
    assert.equal(unavailableReason(cleared, hero(2001)), null);
  }
  assert.equal(full.history.length, 20);
  const completed = finishGame(fillGame(newSeries(1)), "A");
  assert.equal(clearCurrentDraft(completed), completed);
});

test("clearing a blind draft removes both lineups without resetting the decider score", () => {
  for (const start of [splitGames(newSeries(7), 6), newPeakSeries("B", 9)]) {
    const lineup = [11, 12, 13, 14, 15].map(hero);
    const blue = recordPeakLineup(start, "blue", lineup);
    assert.deepEqual(clearCurrentDraft(blue), start);
    assert.deepEqual(clearCurrentDraft(recordPeakLineup(blue, "red", lineup)), start);
  }
});

test("global picks follow team identity after a side change; bans last only for the current game", () => {
  // A picks form 581 on blue. B picks 1006. A's ban of 1001 expires after this game.
  let game = newSeries(3, true);
  for (let i = 1; i <= 4; i++) game = recordHero(game, hero(1000 + i));
  game = recordHero(game, hero(581));
  const next = { ...finishGame(fillGame(game), "A"), blueTeam: "B" as const };
  assert.equal(unavailableReason(next, hero(585)), "对手用过不用禁");
  assert.throws(() => recordHero(next, hero(581)), /对手用过不用禁/);
  assert.equal(unavailableReason(next, hero(1006)), null);
  let bpState = recordHero(next, hero(1001));
  assert.equal(unavailableReason(bpState, hero(1006)), "对手用过不用禁");
  for (const id of [2001, 2002, 2003]) bpState = recordHero(bpState, hero(id));
  assert.equal(unavailableReason(bpState, hero(1006)), "己方用过，不可选");
  assert.throws(() => recordHero(bpState, hero(1006)), /不可选/);
  assert.equal(recordHero(bpState, hero(585)).history.at(-1)?.heroId, "585");
  bpState = recordHero(bpState, hero(3001));
  assert.equal(unavailableReason(bpState, hero(582)), "己方用过，不可选");
  assert.deepEqual(restoreSeries(bpState), bpState);
});

test("local bans distinguish forms and match stable IDs; ordinary picks consume all forms", () => {
  let s = recordHero(newSeries(), hero(581));
  assert.equal(unavailableReason(s, { id: "581", name: "新名称" }), "本局已禁");
  for (const id of [582, 44, 45]) s = recordHero(s, hero(id));
  assert.equal(unavailableReason(s, hero(583)), null);
  s = recordHero(s, hero(583));
  assert.equal(unavailableReason(s, hero(585)), "本局已选");
});

test("an ordinary series without global BP has a fresh pool in every game", () => {
  const s = finishGame(fillGame(newSeries(3, false)), "B");
  assert.equal(s.bestOf, 3);
  assert.equal(s.globalBP, false);
  assert.equal(s.blueTeam, "A");
  assert.equal(unavailableReason(s, hero(1006)), null);
  const next = [1001, 1002, 1003, 1004, 1005, 1006].reduce((acc, id) => recordHero(acc, hero(id)), s);
  assert.equal(next.history[5].heroId, "1006");
  assert.deepEqual(restoreSeries(next), next);
});

test("planned sides survive reload, preserve the completed game's sides and expire at series end", () => {
  const first = { ...fillGame(newSeries(3)), nextBlueTeam: "B" as const };
  assert.deepEqual(restoreSeries(JSON.parse(JSON.stringify(first))), first);
  const second = finishGame(first, "A");
  assert.equal(second.games[0].blueTeam, "A");
  assert.equal(second.blueTeam, "B");
  assert.equal(second.nextBlueTeam, undefined);

  const secondWithPlan = { ...fillGame(second), nextBlueTeam: "A" as const };
  const decider = finishGame(secondWithPlan, "B");
  assert.equal(decider.blueTeam, "A");
  assert.equal(canChooseNextSide(decider), false);
  const finished = finishGame(secondWithPlan, "A");
  assert.equal(seriesWinner(finished), "A");
  assert.equal(finished.blueTeam, "B");
  assert.equal(canChooseNextSide(finished), false);
  assert.equal(finished.nextBlueTeam, undefined);
  assert.deepEqual(restoreSeries({ ...finished, nextBlueTeam: "A" }), finished);
});

for (const bestOf of seriesFormats) {
  test(`BO${bestOf} completes on a majority, without changing earlier snapshots`, () => {
    for (const winner of ["A", "B"] as const) {
      let s = newSeries(bestOf, true);
      const wins = Math.floor(bestOf / 2) + 1;
      for (let i = 0; i < wins; i++) {
        assert.equal(seriesWinner(s), null);
        assert.equal(isPeak(s), false);
        const before = fillGame(s);
        assert.throws(() => recordHero(before, hero(99)), /已完成/);
        assert.throws(() => finishGame(before, "C" as Team), /获胜队伍/);
        s = finishGame(before, winner);
        assert.equal(before.history.length, 20);
        assert.equal(before.games.length, i);
      }
      assert.equal(getScore(s)[winner], wins);
      assert.equal(seriesWinner(s), winner);
      assert.deepEqual(s.history, []);
      assert.deepEqual(currentTurns(s), []);
      assert.equal(unavailableReason(s, hero(1005)), null);
      assert.throws(() => recordHero(s, hero(1)), /系列赛已结束/);
      assert.throws(() => finishGame(s, winner), /系列赛已结束/);
      assert.deepEqual(restoreSeries(s), s);
    }
  });
}

test("correcting the last result preserves both teams' BP and never changes a game in progress", () => {
  const initial = newSeries(3, true);
  assert.throws(() => correctGameWinner(initial, 0, "B"), /尚无/);
  const tied = splitGames(initial, 2);
  const next: Series = { ...tied, blueTeam: "B" };
  assert.equal(correctGameWinner(next, 1, "B"), next);
  assert.throws(() => correctGameWinner(next, 1, "C" as Team), /获胜队伍/);
  assert.throws(() => correctGameWinner(recordHero(next, hero(8000)), 1, "A"), /第 3 局已有 BP 记录/);
  const finished = correctGameWinner(next, 1, "A");
  assert.deepEqual(getScore(finished), { A: 2, B: 0 });
  assert.equal(seriesWinner(finished), "A");
  assert.equal(finished.blueTeam, tied.games[1].blueTeam);
  assert.equal(finished.games[0], tied.games[0]);
  assert.equal(finished.games[1].history, tied.games[1].history);
  assert.equal(tied.games[1].winner, "B");
  assert.deepEqual(restoreSeries(JSON.parse(JSON.stringify(finished))), finished);
});

test("correcting an older result preserves later drafts and the active turn on reload", () => {
  const started = recordHero(splitGames(newSeries(5), 2), hero(8000));
  const corrected = correctGameWinner(started, 0, "B");
  assert.deepEqual(getScore(corrected), { A: 0, B: 2 });
  assert.equal(corrected.games[1], started.games[1]);
  assert.equal(corrected.history, started.history);
  assert.deepEqual(restoreSeries(corrected), corrected);

  const completed = finishGame(fillGame(started), "A");
  const clinched = correctGameWinner(completed, 1, "A");
  assert.equal(seriesWinner(clinched), "A");
  assert.deepEqual(restoreSeries(clinched), clinched);
  const fourth = finishGame(fillGame(completed), "B");
  assert.throws(() => correctGameWinner(fourth, 1, "A"), /第 4 局已有 BP 记录/);
});

test("correcting game six can reopen a BO7 into its blind decider", () => {
  const tie = splitGames(newSeries(7, true), 6);
  const closed = correctGameWinner(tie, 5, "A");
  assert.equal(seriesWinner(closed), "A");
  const reopened = correctGameWinner(closed, 5, "B");
  assert.deepEqual(reopened, tie);
  assert.equal(isPeak(reopened), true);
  assert.equal(currentTurns(reopened).length, 10);
  assert.deepEqual(restoreSeries(reopened), reopened);

  const peak = finishGame(fillGame(newPeakSeries("B")), "A");
  const corrected = correctGameWinner(peak, 0, "B");
  assert.deepEqual(getScore(corrected), { A: 3, B: 4 });
  assert.equal(seriesWinner(corrected), "B");
  assert.equal(corrected.games[0].history, peak.games[0].history);
  assert.deepEqual(restoreSeries(corrected), corrected);
});

test("BO9 and global BO7 enter blind deciders with mirror picks", () => {
  for (const bestOf of seriesFormats) {
    for (const globalBP of [false, true]) {
      const atTie = splitGames(newSeries(bestOf, globalBP), bestOf - 1);
      const peak = bestOf === 9 || (bestOf === 7 && globalBP);
      assert.equal(isPeak(atTie), peak);
      assert.equal(currentTurns(atTie).length, peak ? 10 : 20);
    }
  }
  let s = splitGames(newSeries(7, true), 6);
  const ids = [581, 1005, 1006, 1007, 1008];
  for (const team of ["blue", "red"] as const) {
    for (const [i, id] of ids.entries()) {
      assert.deepEqual(currentTurns(s)[s.history.length], { kind: "pick", side: team, phase: 0 });
      assert.equal(unavailableReason(s, hero(id)), null);
      s = recordHero(s, hero(id));
      if (i === 0) {
        assert.throws(() => recordHero(s, hero(582)), /本局已选/);
        assert.equal(unavailableReason(s, hero(id)), "本局已选");
      }
    }
  }
  s = finishGame(s, "B");
  assert.deepEqual(getScore(s), { A: 3, B: 4 });
  assert.deepEqual(restoreSeries(JSON.parse(JSON.stringify(s))), s);
});

test("BO9 resumes game nine at 4–4 after a result correction and settles at 5–4", () => {
  const tie = splitGames(newSeries(9), 8);
  assert.ok(tie.games.every(game => game.history.length === 20));
  const closed = correctGameWinner(tie, 7, "A");
  assert.deepEqual(getScore(closed), { A: 5, B: 3 });
  assert.equal(seriesWinner(closed), "A");
  const reopened = correctGameWinner(closed, 7, "B");
  const lineup = [1005, 1006, 1007, 1008, 1009].map(hero);
  for (const decider of [reopened, newPeakSeries("A", 9)]) {
    assert.equal(seriesGameNumber(decider), 9);
    assert.deepEqual(getScore(decider), { A: 4, B: 4 });
    const blueLocked = recordPeakLineup(decider, "blue", lineup);
    assert.deepEqual(restoreSeries(blueLocked), blueLocked);
    const finished = finishGame(recordPeakLineup(blueLocked, "red", lineup), "A");
    assert.deepEqual(getScore(finished), { A: 5, B: 4 });
    assert.equal(seriesWinner(finished), "A");
    assert.deepEqual(restoreSeries(finished), finished);
  }
});

test("standalone peak simulation starts at 3–3 game 7 and locks five mirror-capable picks per side atomically", () => {
  const peak = newPeakSeries("B");
  assert.equal(isPeak(peak), true);
  assert.equal(seriesGameNumber(peak), 7);
  assert.deepEqual(getScore(peak), { A: 3, B: 3 });
  assert.equal(canChooseNextSide(peak), false);
  assert.deepEqual(restoreSeries(JSON.parse(JSON.stringify(peak))), peak);

  const blueFive = [581, 1005, 1006, 1007, 1008].map(hero);
  assert.equal(peakLineupConflict(blueFive.slice(0, 1), hero(581)), null);
  assert.equal(peakLineupConflict(blueFive.slice(0, 1), hero(582)), "己方已选其他形态");
  assert.throws(() => recordPeakLineup(peak, "blue", blueFive.slice(0, 4)), /选满 5 名/);
  assert.throws(() => recordPeakLineup(peak, "red", blueFive), /先锁定蓝方/);
  assert.throws(() => recordPeakLineup(peak, "blue", [581, 582, 1006, 1007, 1008].map(hero)), /本局已选/);

  const afterBlue = recordPeakLineup(peak, "blue", blueFive);
  assert.equal(afterBlue.history.length, 5);
  assert.throws(() => recordPeakLineup(afterBlue, "blue", blueFive), /已锁定/);

  // Red can mirror every single hero Blue locked, including Yuanliu.
  const afterRed = recordPeakLineup(afterBlue, "red", blueFive);
  assert.equal(afterRed.history.length, 10);
  assert.deepEqual(
    afterRed.history.filter(a => a.side === "red").map(a => a.heroId),
    blueFive.map(h => h.id),
  );
  assert.deepEqual(restoreSeries(JSON.parse(JSON.stringify(afterRed))), afterRed);

  const settled = finishGame(afterRed, "A");
  assert.equal(seriesWinner(settled), "A");
  assert.deepEqual(getScore(settled), { A: 4, B: 3 });
  assert.equal(isPeak(settled), false);
  assert.deepEqual(restoreSeries(JSON.parse(JSON.stringify(settled))), settled);

  // Invalid peakOnly saves are rejected atomically.
  for (const bad of [
    { ...peak, bestOf: 5 },
    { ...peak, globalBP: false },
    { ...peak, peakOnly: "yes" },
    { ...settled, games: [...settled.games, settled.games[0]] },
  ]) {
    assert.deepEqual(restoreSeries(bad), newSeries());
  }
});

test("ordinary double-pick blocks support atomic 1-or-2 hero commits and enforce rules", () => {
  let s = newSeries(3, true);
  const expectedCounts = [
    1, 1, 1, 1,       // phase 0 bans: B R B R
    1, 2, 1, 2, 1, 1, // phase 1 picks: B [R,R] [B,B] R
    1, 1, 1, 1, 1, 1, // phase 2 bans: R B R B R B
    1, 2, 1, 1,       // phase 3 picks: R [B,B] R
  ];
  for (const [index, expected] of expectedCounts.entries()) {
    assert.equal(consecutiveTurnCount(s), expected, `turn ${index + 1}`);
    s = recordHero(s, hero(2000 + index));
  }
  assert.equal(consecutiveTurnCount(s), 0);

  // Start at turn 6 (index 5, Red double-pick).
  let bpState = newSeries(3, true);
  for (let i = 0; i < 5; i++) bpState = recordHero(bpState, hero(3000 + i));
  assert.equal(consecutiveTurnCount(bpState), 2);
  // Reject duplicate hero or two Yuanliu forms atomically.
  assert.throws(() => recordHeroes(bpState, [hero(581), hero(582)]), /本局已选/);
  assert.throws(() => recordHeroes(bpState, [hero(3100), hero(3100)]), /本局已选/);
  assert.throws(() => recordHeroes(bpState, [hero(3100), hero(3101), hero(3102)]), /最多连续操作 2/);
  assert.equal(bpState.history.length, 5);

  // Commit Red's 2 picks atomically -> jumps straight to index 7 (Blue double-pick).
  bpState = recordHeroes(bpState, [hero(581), hero(3101)]);
  assert.equal(bpState.history.length, 7);
  assert.equal(consecutiveTurnCount(bpState), 2);
  // Blue can still commit 1 hero first, leaving 1 remaining pick.
  bpState = recordHeroes(bpState, [hero(3102)]);
  assert.equal(bpState.history.length, 8);
  assert.equal(consecutiveTurnCount(bpState), 1);
  assert.throws(() => recordHeroes(bpState, [hero(3103), hero(3104)]), /仅可操作 1 名/);
  bpState = recordHeroes(bpState, [hero(3103)]);
  assert.equal(bpState.history.length, 9);
  assert.deepEqual(restoreSeries(JSON.parse(JSON.stringify(bpState))), bpState);
  // Peak mode rejects recordHeroes.
  assert.throws(() => recordHeroes(newPeakSeries(), [hero(100)]), /五人阵容锁定/);
});

test("array-only, damaged or impossible saves reset atomically", () => {
  assert.equal(newSeries().bestOf, 5);
  const single = recordHero(newSeries(3), hero(10));
  assert.equal(single.globalBP, true);
  assert.deepEqual(restoreSeries(single.history), newSeries());
  assert.deepEqual(restoreSeries(single), single);
  assert.throws(() => newSeries(2 as BestOf), /配置无效/);
  assert.throws(() => finishGame(single, "A"), /先完成/);
  const afterOne = finishGame(fillGame(newSeries(3, true)), "A");
  const game = afterOne.games[0];
  const winner = finishGame(fillGame(afterOne), "A");
  const forgedHistory = [1001, 1002, 1003, 1004, 1005].reduce(
    (s, id) => recordHero(s, hero(id)), newSeries(),
  ).history;
  const invalid = [
    false, null, "bad", { ...single, bestOf: 4 }, { ...single, globalBP: 0 },
    { ...single, blueTeam: "blue" }, { ...single, history: {} },
    [{ ...single.history[0], phase: 1 }], [{ ...single.history[0], heroId: "02" }],
    { ...afterOne, games: [{ ...game, winner: "red" }] },
    { ...afterOne, games: [{ ...game, history: game.history.slice(0, -1) }] },
    { ...afterOne, history: forgedHistory },
    { ...winner, games: [...winner.games, game] },
    { ...winner, history: single.history },
  ];
  for (const value of invalid) assert.deepEqual(restoreSeries(value), newSeries());
});
