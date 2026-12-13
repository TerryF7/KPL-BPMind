import assert from "node:assert/strict";
import test from "node:test";
import { applyAction, isHeroUsed, phaseNames, restoreHistory, turns, type Action } from "../src/draft/bpRules.ts";

test("all 20 ordinary KPL actions follow the four rounds and survive storage replay", () => {
  const phases = phaseNames.map((_, phase) =>
    turns.filter((turn) => turn.phase === phase)
      .map((turn) => turn.side === "blue" ? "B" : "R").join(""),
  );
  assert.deepEqual(phases, ["BRBR", "BRRBBR", "RBRBRB", "RBBR"]);
  assert.deepEqual(turns.map((turn) => turn.kind), [
    ...Array(4).fill("ban"), ...Array(6).fill("pick"),
    ...Array(6).fill("ban"), ...Array(4).fill("pick"),
  ]);
  let history: Action[] = [];
  for (let i = 1; i <= 20; i++) history = applyAction(history, { id: String(i), name: `英雄${i}` });
  assert.deepEqual(restoreHistory(JSON.parse(JSON.stringify(history))), history);
  assert.throws(() => applyAction(history, { id: "21", name: "甲" }), /已完成/);
});

test("independent hero IDs 549 and 167 can be picked together", () => {
  const first = { id: "549", name: "心魔六耳" };
  const second = { id: "167", name: "孙悟空" };
  const before = applyAction([], first);
  assert.ok(isHeroUsed(before, { ...first, name: "显示名变更" }));
  assert.equal(isHeroUsed(before, second), false);
  const after = applyAction(before, second);
  assert.deepEqual(after.map((action) => action.heroId), ["549", "167"]);
  assert.equal(before.length, 1);
  assert.throws(() => applyAction(after, first), /已在本局/);
});

test("a Yuanliu ban consumes one form while a pick consumes all five", () => {
  const forms = ["坦克", "法师", "刺客", "射手", "辅助"].map((role, i) => ({
    id: String(581 + i), name: `元流之子(${role})`,
  }));
  let history = applyAction([], forms[0]);
  assert.ok(isHeroUsed(history, forms[0]));
  for (const form of forms.slice(1)) assert.equal(isHeroUsed(history, form), false);
  for (const hero of [forms[1], { id: "11", name: "英雄甲" }, { id: "12", name: "英雄乙" }]) {
    history = applyAction(history, hero);
  }
  assert.equal(turns[history.length].kind, "pick");
  assert.throws(() => applyAction(history, forms[1]), /已在本局/);
  history = applyAction(history, forms[2]);
  for (const form of forms) {
    assert.ok(isHeroUsed(history, form));
    assert.throws(() => applyAction(history, form), /已在本局/);
  }
  assert.deepEqual(restoreHistory(history), history);
  const forbidden = { ...turns[history.length], heroId: forms[4].id, hero: forms[4].name };
  assert.deepEqual(restoreHistory([...history, forbidden]), []);
  assert.equal(isHeroUsed(history, { id: "13", name: "另一英雄(法师)" }), false);
});

test("malformed turns, missing identities and repeated IDs invalidate the entire stored game", () => {
  const first = applyAction([], { id: "1", name: "甲" })[0];
  const second = { ...turns[1], heroId: "2", hero: "乙" };
  for (const value of [
    null, "invalid", {}, [first, null], [first, { ...second, side: "blue" }],
    [first, { ...second, kind: "pick" }], [first, { ...second, phase: 1 }],
    [first, { ...second, heroId: "1", hero: "另一名称" }], [first, { ...turns[1], hero: "乙" }],
    [first, { ...second, heroId: "" }], [first, { ...second, heroId: " 2" }],
    [first, { ...second, heroId: "02" }], [first, { ...second, heroId: 2 }],
    [first, { ...second, hero: " " }], Array(21).fill(first),
  ]) {
    assert.deepEqual(restoreHistory(value), []);
  }
});
