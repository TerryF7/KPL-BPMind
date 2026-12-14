import assert from "node:assert/strict";
import test from "node:test";
import profiles from "../src/data/profiles/players.json" with { type: "json" };
import { playerAvatar } from "../src/teams/playerPortraits.ts";

test("portrait lookup keeps namesakes separate and never guesses across rosters", () => {
  const first = playerAvatar("20220001", "10020", "KK");
  const second = playerAvatar("20250004", "12203", "KK");
  assert.ok(first && second);
  assert.notEqual(first, second);
  assert.equal(playerAvatar("20220001", "12203", "KK"), undefined);
  assert.equal(playerAvatar("20250004", "10020", "KK"), undefined);
  assert.equal(playerAvatar("20250004", null, "KK"), undefined);
  assert.equal(playerAvatar("20220001", "10016", "德服"), undefined);
});

test("each roster entry resolves to one HTTPS portrait from a Tencent image host", () => {
  const keys = new Set<string>();
  const hosts = new Set(["smhtv-pic.tga.qq.com", "smobatv-pic.tga.qq.com", "res.edata.qq.com", "dldir1.qq.com"]);
  for (const { name, avatar, teams } of profiles) {
    const url = new URL(avatar);
    assert.equal(url.protocol, "https:");
    assert.ok(hosts.has(url.host));
    assert.ok(name && !url.pathname.endsWith("/player.png"));
    for (const [team, leagues] of Object.entries(teams)) {
      assert.ok(leagues.length);
      for (const league of leagues) {
        const key = [league, team, name].join("/");
        assert.ok(!keys.has(key), key);
        keys.add(key);
        assert.equal(playerAvatar(league, team, name), avatar);
      }
    }
  }
});
