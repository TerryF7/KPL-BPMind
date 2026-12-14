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
  assert.equal(playerAvatar("20220001", "10016", "六点六"), undefined);
});

test("official club portraits fill gaps without reusing a teammate's photo", () => {
  for (const league of ["20210004", "20210005", "20220001"]) {
    const photo = playerAvatar(league, "10016", "德服");
    assert.ok(photo?.endsWith("/gk-df.png"));
    assert.notEqual(photo, playerAvatar(league, "10016", "青枫"));
  }
  for (const [league, team] of [["20190001", "10004"], ["20200004", "10027"], ["20220001", "10009"]]) {
    assert.ok(playerAvatar(league, team, "六点六")?.endsWith("/ag-ldl.png"));
  }
  assert.ok(playerAvatar("20190004", "10006", "Alan"));
  assert.ok(playerAvatar("20190004", "10020", "吴勉"));
});

test("2019 report names only resolve on their verified team and tournament", () => {
  for (const [team, report, source] of [
    ["10001", "Song", "小宋"], ["10008", "Evildoer", "Evd"],
    ["10010", "DogRan", "温旭"], ["10020", "Tgod", "风停"],
  ]) {
    const portrait = playerAvatar("20190001", team, report);
    assert.ok(portrait);
    assert.equal(portrait, playerAvatar("20190001", team, source));
    assert.equal(playerAvatar("20190004", team, report), undefined);
  }
});

test("verified tournament portraits stay with their historical roster, including cup guests", () => {
  assert.ok(playerAvatar("20230003", "10404", "小鱼"));
  assert.ok(playerAvatar("20230003", "10405", "晗仔"));
  assert.ok(playerAvatar("20200003", "10032", "久龙"));
  assert.equal(playerAvatar("20200003", "10031", "久龙"), undefined);
  assert.equal(playerAvatar("20230003", "10405", "小鱼"), undefined);
  assert.ok(playerAvatar("20200002", "10020", "Qy"));
  assert.equal(playerAvatar("20200002", "10015", "QY"), undefined);
});

test("each roster entry resolves to one HTTPS portrait from a Tencent image host", () => {
  const keys = new Set<string>();
  const hosts = new Set(["smhtv-pic.tga.qq.com", "smobatv-pic.tga.qq.com", "res.edata.qq.com", "dldir1.qq.com", "game.gtimg.cn"]);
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
