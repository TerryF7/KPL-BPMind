import assert from "node:assert/strict";
import test from "node:test";
import { partners, rank } from "../src/analytics/model.ts";

test("a synthetic pair shares wins as allies and reverses wins as opponents", () => {
  const pair: [string, string, number, number][] = [["a", "b", 10, 7], ["b", "c", 4, 1], ["c", "d", 20, 3]];
  assert.deepEqual(partners(pair, "b", false), [{ id: "a", games: 10, wins: 7 }, { id: "c", games: 4, wins: 1 }]);
  assert.deepEqual(partners(pair, "b", true), [{ id: "a", games: 10, wins: 3 }, { id: "c", games: 4, wins: 1 }]);
  assert.deepEqual(partners(pair, "z", true), []);
});

test("numeric ranking preserves zeroes, puts missing rates last and leaves input intact", () => {
  const values = [null, 0, 0.6, 0.61];
  assert.deepEqual(rank(values, a => a, true), [0.61, 0.6, 0, null]);
  assert.deepEqual(rank(values, a => a, false), [0, 0.6, 0.61, null]);
  assert.deepEqual(values, [null, 0, 0.6, 0.61]);
});
