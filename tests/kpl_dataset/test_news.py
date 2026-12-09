"""合成公告覆盖来源分页、版本时效、不同模式及双重发布。"""

import json
import sqlite3

from data.kpl_dataset.sources import news


class Archive:
    def __init__(self, data, prior=None):
        self.data = data
        self.prior = prior or {}
        self.errors = []
        self.fetched = []
        self.available = {}

    def read(self, url):
        if url not in self.data:
            raise FileNotFoundError(url)
        return self.data[url]

    def fetch(self, url, *, refresh=False, validate=None):
        self.fetched.append(url)
        if url in self.available:
            self.data[url] = self.available.pop(url)
        data = self.read(url)
        if validate:
            validate(data)
        return data

    def urls(self, prefix):
        return [url for url in self.data if url.startswith(prefix)]

    def history(self, url):
        return [*self.prior.get(url, ()), self.data[url]]

    def failed(self, url, error):
        self.errors.append((url, str(error)))


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode()


def notice(article_id, title, body, version="V101"):
    article = {
        "iNewsId": article_id, "sTitle": title, "sContent": body,
        "sGameVersion": version, "sIdxTime": "2025-12-31 20:00:00",
    }
    return b"var searchObj = " + encoded({"status": 0, "msg": article}) + b";"


def test_collect_stops_at_publisher_limit_and_build_preserves_previous_details():
    rows = [{"iNewsId": "1", "sTitle": "1月1日版本更新公告", "sIdxTime": "2025-12-31 20:00:00"},
            {"iNewsId": "2", "sTitle": "体验服不停机更新公告", "sIdxTime": "2025-12-31 09:00:00"},
            {"iNewsId": "5", "sTitle": "1月2日问题修复公告", "sIdxTime": "2025-12-31 19:00:00"}]
    page = {"page": 1, "totalpage": 3, "total": 70, "result": rows}
    adjustment = "<h1>英雄调整</h1><h3>鲁班大师</h3><p>二技能：距离：900 → 850</p>"
    window = "<p>【更新时间】1月1日23:00-次日01:00</p><p>【更新范围】全服</p>"
    alternate = "<h1>共鸣之战版本更新</h1><h2>英雄调整</h2><h3>鲁班大师</h3><p>二技能：距离：900 → 300</p>"
    sparse = {"page": 1, "totalpage": 1, "total": 0, "result": []}
    data = {
        news.ROSTER: encoded({"yxlb20_2489": [{"yxmclb_9965": "鲁班大师", "yxid_a7": "525"}]}),
        news.list_url(1): encoded({"status": 0, "msg": page}),
        news.list_url(2): encoded({"status": -1, "msg": "无法返回更多分页数据"}),
        news.detail_url("1"): notice("1", rows[0]["sTitle"], window + alternate + adjustment),
        news.detail_url("3"): notice("3", "英雄平衡性调整 | 鲁班大师降温", adjustment, ""),
        news.detail_url("4"): notice("4", "KPL比赛版本更新说明", adjustment, ""),
    }
    for tag in news.TAGS[1:]:
        data[news.list_url(1, tag)] = encoded({"status": 0, "msg": sparse})
    archive = Archive(data)
    news.collect(archive, False)
    assert [url for url, _ in archive.errors] == [news.detail_url("5")]
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA foreign_keys=ON")
    news.build(db, archive)
    assert db.execute("""
        SELECT published_at, effective_date, effective_from, effective_until, game_version
        FROM announcements WHERE announcement_id='1'
    """).fetchone() == ("2025-12-31T20:00:00+08:00", "2026-01-01",
                        "2026-01-01T23:00:00+08:00", "2026-01-02T01:00:00+08:00", "V101")
    assert db.execute("SELECT announcement_id,server FROM hero_change_history ORDER BY 1").fetchall() == [
        ("1", "cn_live"), ("4", "competition"),
    ]
    assert db.execute("SELECT DISTINCT change_text FROM hero_changes").fetchall() == [("二技能：距离：900 → 850",)]
    assert db.execute("SELECT reason FROM news_review WHERE announcement_id='5'").fetchone() == ("missing_detail",)
    assert db.execute("SELECT status FROM news_index WHERE source_tag='656' AND page=2").fetchone() == (
        "publisher_pagination_limit",)
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_legacy_paragraphs_and_role_specific_heroes_are_attributed_conservatively():
    rows = [("p", "五、英雄平衡性调整"), ("p", "1>元流之子-辅助"), ("p", "被动：护盾900→850"),
            ("p", "2>元流之子通用调整"), ("p", "一技能：冷却6→5"), ("p", "装备调整"),
            ("p", "末世"), ("p", "伤害300→250")]
    result, _ = news._patch_lines(rows, {"元流之子(辅助)": "585"})
    assert result == {("元流之子(辅助)", "585"): ["被动：护盾900→850"], ("元流之子", None): ["一技能：冷却6→5"]}
    rows = [("p", "超夯乱斗玩法优化调整"), ("h2", "英雄调整"), ("p", "鲁班大师："), ("p", "一技能：3→2")]
    assert news._patch_lines(rows, {"鲁班大师": "525"})[0] == {}


def test_rolled_off_missing_detail_remains_visible_then_retries_without_refetching_success():
    rows = [{"iNewsId": article_id, "sTitle": "英雄平衡性调整 | 鲁班大师降温",
             "sIdxTime": "2025-12-31 20:00:00"} for article_id in ("11", "12")]
    old = {"page": 1, "totalpage": 1, "total": 2, "result": rows}
    current = {"page": 1, "totalpage": 1, "total": 0, "result": []}
    data = {news.list_url(1, tag): encoded({"status": 0, "msg": current}) for tag in news.TAGS}
    data[news.ROSTER] = encoded({"yxlb20_2489": [{"yxmclb_9965": "鲁班大师", "yxid_a7": "525"}]})
    data[news.detail_url("11")] = notice("11", rows[0]["sTitle"], "<h1>英雄调整</h1>")
    archive = Archive(data, {news.list_url(1): [encoded({"status": 0, "msg": old})]})

    news.collect(archive, True)
    assert news.detail_url("11") not in archive.fetched
    assert [url for url, error in archive.errors] == [news.detail_url("12")]
    db = sqlite3.connect(":memory:")
    news.build(db, archive)
    assert db.execute("SELECT listed_rows,candidate_rows FROM news_index WHERE source_tag='656'").fetchone() == (0,0)
    assert db.execute("SELECT parse_status FROM announcements WHERE announcement_id='12'").fetchone() == ("missing_detail",)

    text = "<h1>英雄调整</h1><h2>鲁班大师</h2><p>二技能：距离900→850</p>"
    archive.available[news.detail_url("12")] = notice("12", rows[1]["sTitle"], text)
    news.collect(archive, False)
    recovered = sqlite3.connect(":memory:")
    news.build(recovered, archive)
    assert recovered.execute("SELECT hero_id FROM hero_changes WHERE announcement_id='12'").fetchone() == ("525",)
    archive.fetched.clear()
    news.collect(archive, False)
    assert all(not url.startswith(news.detail_url("")) for url in archive.fetched)


def test_historical_topic_archives_only_reviewed_evidence_and_preserves_report_text(monkeypatch):
    monkeypatch.setattr(news, "PEAK_EVIDENCE_IDS", {"72"})
    blank = {"page": 1, "totalpage": 1, "total": 0, "result": []}
    tag = news.HISTORICAL_ESPORTS
    headline = "合成世冠快讯：两队鏖战决胜局"
    body = "合成样本。双方在第七局进入巅峰对决。"
    rows = [{"iNewsId": "72", "sTitle": headline},
            {"iNewsId": "73", "sTitle": "合成KPL赛事规则"}]
    data = {news.list_url(1, t): encoded({"status": 0, "msg": blank}) for t in news.TAGS}
    data[news.list_url(1, tag)] = encoded({"status": 0, "msg": {**blank, "total": 2, "result": rows}})
    data[news.ROSTER] = encoded({"yxlb20_2489": [{"yxmclb_9965": "鲁班大师", "yxid_a7": "525"}]})
    archive = Archive(data)
    archive.available[news.detail_url("72")] = notice("72", headline, f"<p>{body}</p>", "")
    news.collect(archive, False)
    assert not archive.errors and news.detail_url("73") not in archive.fetched
    db = sqlite3.connect(":memory:")
    news.build(db, archive)
    assert db.execute("SELECT source_url,kind,body FROM announcements").fetchall() == [
        (news.detail_url("72"), "competition", body)]
    assert db.execute("SELECT listed_rows,candidate_rows FROM news_index WHERE source_tag=?", (tag,)).fetchall() == [(2, 1)]
