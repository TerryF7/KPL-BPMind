"""采集腾讯国服公告，并按公开的英雄名称与 ID 整理逐次改动。"""

import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo


BASE = "https://apps.game.qq.com/wmp/v3.1/"
ROSTER = "https://pvp.qq.com/zlkdatasys/heroskinlist.json"
CHINA = ZoneInfo("Asia/Shanghai")
HISTORICAL_ESPORTS = "2661"
TAGS = ("656", "2598", "5252", "5746", "6295", HISTORICAL_ESPORTS)
WORLD_CUP_TAGS = {"5746", "6295"}
# 腾讯历史赛事栏目混合赛制、战报、访谈等内容。仅归档已核对含巅峰对决依据的条目。
PEAK_EVIDENCE_IDS = {
    "406447", "437289", "460648", "466810", "474245", "497171", "525785", "543876",
}


def list_url(page, tag="656"):
    return (f"{BASE}?p0=18&p1=searchNewsKeywordsList&page={page}&pagesize=30"
            f"&order=sIdxTime&source=web_pc&type=iTag&id={tag}")


def detail_url(article_id):
    return f"{BASE}public/searchNews.php?p0=18&source=web_pc&id={article_id}"


def _page(raw, number):
    envelope = json.loads(raw)
    msg = envelope.get("msg")
    if envelope.get("status") == -1 and isinstance(msg, str) and "无法返回更多分页数据" in msg:
        return None
    if envelope.get("status") != 0 or not isinstance(msg, dict):
        raise ValueError(f"腾讯公告列表查询失败（页 {number}）")
    if int(msg["page"]) != number or not isinstance(msg["result"], list):
        raise ValueError(f"腾讯公告索引返回了错误的页（请求 {number}）")
    for row in msg["result"]:
        if not re.fullmatch("[0-9]+", str(row.get("iNewsId"))) or not row.get("sTitle"):
            raise ValueError("腾讯公告索引记录缺少 ID 或标题")
    return msg


def _article(raw, article_id):
    string = raw.decode("utf-8-sig").strip()
    wrapper = re.fullmatch(r"var\s+searchObj\s*=\s*(\{.*\})\s*;?", string, re.S)
    envelope = json.loads(wrapper[1] if wrapper else string)
    article = envelope.get("msg")
    if (envelope.get("status") != 0 or not isinstance(article, dict)
            or str(article.get("iNewsId")) != str(article_id) or not article.get("sTitle")):
        raise ValueError(f"公告 {article_id} 的详情无效")
    return article


def _roster(raw):
    rows = json.loads(raw)["yxlb20_2489"]
    names = {str(row["yxmclb_9965"]).strip(): str(row["yxid_a7"]) for row in rows}
    if not names or len(names) != len(rows) or len(set(names.values())) != len(rows):
        raise ValueError("腾讯英雄表为空或有重名、重复 ID")
    return names


def _kind(title, tags=(), article_id=None):
    if HISTORICAL_ESPORTS in tags:
        if str(article_id) in PEAK_EVIDENCE_IDS:
            return "competition"
        if set(tags) == {HISTORICAL_ESPORTS}:
            return None
    if re.search(r"体验服|体验专区|测试服|抢先服(?!及正式服)|灰度|前瞻|抢先看|皮肤平衡", title):
        return None
    if re.search(r"KPL|K甲|KIC|世冠|冠军杯|挑战者杯|甲级职业联赛|电竞世俱杯|国际邀请赛", title, re.I):
        if re.search(r"赛事规则|比赛规则|增补规则|规则手册|赛事版本|比赛版本|赛事专用版本|比赛服|"
                     r"禁用公告|赛制公示|BAN位数量调整", title, re.I):
            return "competition"
        if WORLD_CUP_TAGS.intersection(tags) and re.search(r"即将开启|即将热力开启|即将开赛|今日开赛|"
                                                          r"选拔赛.{0,12}开赛|赛事说明", title):
            return "competition"
    if re.search(r"版本更新|更新公告|停机更新|问题修复公告|版本(?:异常)?问题说明|版本异常说明|"
                 r"英雄.{0,12}(?:屏蔽|禁用)|英雄(平衡性?调整|调整|玩法升级|品质升级|重做)|全服更新", title):
        if not re.search(r"模拟战|万象棋|星之破晓|隐私|直播|创作营|王者营地|头像框", title):
            return "patch"
    return None


def _fetch(archive, url, parser, refresh):
    def validate(raw):
        parser(raw)
        return True
    return parser(archive.fetch(url, refresh=refresh, validate=validate))


def _collect_index(archive, refresh, tag):
    candidates = {}
    page = total_pages = 1
    while page <= total_pages:
        url = list_url(page, tag)
        try:
            msg = _fetch(archive, url, lambda raw: _page(raw, page), refresh)
        except Exception as exc:
            archive.failed(url, str(exc))
            page += 1
            continue
        if msg is None:
            print(f"腾讯公告索引 {tag} 在第 {page} 页声明无法返回更多分页数据。", flush=True)
            break
        if page == 1:
            total_pages = int(msg["totalpage"])
        for row in msg["result"]:
            if _kind(row["sTitle"], (tag,), row["iNewsId"]):
                candidates[str(row["iNewsId"])] = row["sTitle"]
        page += 1
    return candidates


def _historical_candidates(archive):
    """All candidates actually listed by a supported topic at or before the archive revision."""
    articles = {}
    for url in archive.urls(BASE + "?"):
        query = parse_qs(urlsplit(url).query)
        page = query.get("page", [""])[0]
        tag = query.get("id", [""])[0]
        if not re.fullmatch("[1-9][0-9]*", page) or tag not in TAGS or url != list_url(page, tag):
            continue
        for raw in archive.history(url):
            msg = _page(raw, int(page))
            if msg is not None:
                for row in msg["result"]:
                    if _kind(row["sTitle"], (tag,), row["iNewsId"]):
                        articles[str(row["iNewsId"])] = {**row, "index_tag": tag}
    return articles


def _archived_detail_ids(archive):
    prefix = detail_url("")
    return {url.removeprefix(prefix) for url in archive.urls(prefix)
            if re.fullmatch("[0-9]+", url.removeprefix(prefix))}


def collect(archive, refresh: bool):
    """读取官方公开公告与赛事规则栏目，分别记录各自的索引边界。"""
    try:
        _fetch(archive, ROSTER, _roster, refresh)
    except Exception as exc:
        archive.failed(ROSTER, str(exc))
    current = set()
    for tag in TAGS:
        current.update(_collect_index(archive, refresh, tag))
    all_candidates = current.union(_historical_candidates(archive))
    pending = all_candidates - _archived_detail_ids(archive)
    if refresh:
        pending.update(current)
    print(f"腾讯公开公告索引累计发现 {len(all_candidates)} 条候选，本次需读取 {len(pending)} 条详情。", flush=True)

    def collect_article(article_id):
        url = detail_url(article_id)
        try:
            _fetch(archive, url, lambda raw: _article(raw, article_id), refresh and article_id in current)
        except Exception as exc:
            archive.failed(url, str(exc))

    with ThreadPoolExecutor(max_workers=3) as pool:
        for _ in pool.map(collect_article, sorted(pending)):
            pass


class _Paragraphs(HTMLParser):
    """Preserve paragraph and heading boundaries without treating inline spans as separators."""

    boundaries = {"p", "div", "li", "td", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.buffer = []
        self.tag = "p"
        self.omit = None

    def flush(self):
        for line in "".join(self.buffer).splitlines():
            line = " ".join(line.split())
            if line:
                self.rows.append((self.tag, line))
        self.buffer.clear()

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "script"}:
            self.omit = tag
        elif tag in self.boundaries:
            self.flush()
            self.tag = tag
        elif tag == "br":
            self.flush()

    def handle_endtag(self, tag):
        if self.omit == tag:
            self.omit = None
        if tag in self.boundaries:
            self.flush()
            self.tag = "p"

    def handle_data(self, data):
        if self.omit is None:
            self.buffer.append(data)


def _contents(article):
    parser = _Paragraphs()
    parser.feed(article.get("sContent") or "")
    parser.close()
    parser.flush()
    return parser.rows


def _published(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=CHINA)).isoformat()


def _window(body, published):
    compact = re.sub(r"\s+", "", body)
    date_pattern = r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]"
    m = re.search(r"[【\[]更新时间[】\]][：:]?(?:我们(?:计划|将)?(?:于|在))?" + date_pattern, compact)
    if not m:
        m = re.search(r"(?:我们计划(?:于|在)|我们将于|我们已于|我们于)" + date_pattern, compact[:480])
    if not m:
        return None, None, None
    year, month, day = m.groups()
    if not year and not published:
        return None, None, None
    try:
        if year:
            date = datetime(int(year), int(month), int(day), tzinfo=CHINA)
        else:
            reference = datetime.fromisoformat(published)
            options = []
            for year in range(reference.year-1, reference.year+2):
                try:
                    options.append(datetime(year, int(month), int(day), tzinfo=CHINA))
                except ValueError:
                    continue
            date = min(options, key=lambda dt: abs(dt-reference))
        window = re.match(r"[（(]?(\d{1,2})[:：](\d{2})(?:[-–—~～至到]+(次日)?(\d{1,2})[:：](\d{2}))?",
                          compact[m.end():])
        if not window:
            return date.date().isoformat(), None, None
        hour, minute, tomorrow, end_hour, end_minute = window.groups()
        start = date.replace(hour=int(hour), minute=int(minute))
        end = None
        if end_hour:
            if int(end_hour) == 24 and int(end_minute) == 0:
                end = date + timedelta(days=1)
            else:
                end = date.replace(hour=int(end_hour), minute=int(end_minute))
                if tomorrow or end < start:
                    end += timedelta(days=1)
        return date.date().isoformat(), start.isoformat(), end.isoformat() if end else None
    except (OverflowError, ValueError):
        return None, None, None


def _scope(title, body):
    lead = re.sub(r"\s+", "", body[:1800])
    if "正式服" in title or re.search(r"(?:对(?:正式服(?:及抢先服)?|全服)进行|【更新范围】(?:正式服|全服))", lead):
        return "cn_live"
    return "unconfirmed"


_MODE = re.compile(r"共鸣之战|觉醒之战|模拟战|万象棋|神祈战场|10[Vv]10|娱乐模式|火焰山|"
                   r"终极觉醒|无双飞将模式|匹配模式.{0,8}全球英雄|限时.{0,6}全球英雄|克隆大作战|"
                   r"超夯乱斗|无限乱斗|血战华容")
_BALANCE = re.compile(r"英雄(?:平衡性?)?调整(?:（[^）]{1,15}）)?|英雄平衡|英雄优化")
_FIX = re.compile(r"(?:英雄)?(?:问题修复(?:及优化)?|问题优化|[Bb][Uu][Gg]修复)")
_END = re.compile(r"装备调整|战场调整|夺宝更新|商城更新|皮肤调整|活动更新|福利活动|装备优化|战场优化|玩法更新")
_ENUM = re.compile(r"^(?:[零一二三四五六七八九十百\d]+[>＞、.．）)]\s*)")


def _norm(name):
    return re.sub(r"\s+", "", name.translate(str.maketrans("（）", "()")))


def _hero_heading(text, tag, names):
    label = _ENUM.sub("", text).strip(" 【】：:")
    role = re.match(r"元流之子\s*[-·（(]\s*(坦克|法师|刺客|辅助|射手)(?:[）)]|$|[-·—])", label)
    if role:
        key = f"元流之子({role[1]})"
        return names.get(key, (key, None))
    # Publisher headings sometimes append a change category or a short subtitle.
    base = re.split(r"[-—·｜|]|(?:玩法升级|品质升级|通用调整|平衡性调整|调整|增强|降温)$", label)[0].strip()
    key = _norm(base)
    if key in names:
        return names[key]
    if base == "元流之子":
        return base, None
    if re.fullmatch(r"[\u3400-\u9fff]{2,8}", base) and (
        label.endswith(("调整", "增强", "降温", "玩法升级")) and tag in {"h2", "h3", "p"}
    ):
        return base, None
    return None


def _patch_lines(rows, roster):
    """Accept explicit hero sections and attributed gameplay fixes. Flag unparsed portions."""
    names = {_norm(name): (name, hero_id) for name, hero_id in roster.items()}
    named = sorted(roster, key=len, reverse=True)
    changes = defaultdict(list)
    issues = []
    section, level, hero, mode_level = None, None, None, None
    def note(hero_entry, text):
        if text not in changes[hero_entry]:
            changes[hero_entry].append(text)

    for tag, line in rows:
        rank = int(tag[1]) if tag in {"h1","h2","h3","h4","h5","h6"} else None
        if rank and mode_level and rank <= mode_level:
            mode_level = None
        if _MODE.search(line) and (rank or len(line) <= 24 and re.search(r"调整|优化|玩法更新", line)):
            mode_level = rank or 1
            section = hero = None
            continue
        title = _ENUM.sub("", line.strip(" 【】")).strip("：:")
        if mode_level:
            continue
        selected = "balance" if _BALANCE.fullmatch(title) else "fix" if _FIX.fullmatch(title) or title == "更新内容" else None
        if selected:
            section, level, hero = selected, rank, None
            continue
        if section is None:
            continue
        if (rank and level and rank <= level) or _END.fullmatch(title):
            section = hero = None
            continue
        if section == "fix":
            # Attribute only fixes beginning with a named subject, not every hero mentioned.
            target = re.match(r"(?:修复(?:了)?|优化(?:了)?)(.+)", line)
            if target and not re.search(r"皮肤|音效|模型|台词|特效|语音|展示|海报|浮空效果丢失", line):
                rest = target[1]
                found = next((name for name in named if rest.startswith(name)
                              and (len(name)>1 or re.match(r"(?:[一二三四]技能|在|的|使用|普攻|被动|释放)", rest[1:]))), None)
                if found:
                    note((found, roster[found]), line)
            continue
        entry = _hero_heading(line, tag, names)
        if entry:
            hero = entry
            continue
        if rank and len(line) < 28 and not re.search(r"技能|被动|普攻|属性|机制|形态|优化|改动|效果", line):
            issues.append(("unrecognized_hero_heading", line))
            hero = None
            continue
        if hero:
            # Narrative reasons, adverts, and captions should not become mechanical changes.
            if len(line) <= 700 and (re.search(r"技能|被动|普攻|冷却|伤害|效果|属性|移速|位移|护盾|回复|攻速|射程|"
                                                  r"机制|加成|距离|生命|范围|调整|新增|移除|优化|修复|[→➡]|->", line)):
                note(hero, line)
        elif ("→" in line or "->" in line) and len(issues) < 12:
            issues.append(("unattributed_change", line[:220]))
    return changes, issues


def _schema(db):
    db.executescript("""
        CREATE TABLE announcements(
            announcement_id TEXT PRIMARY KEY, title TEXT NOT NULL, published_at TEXT,
            effective_date TEXT, effective_from TEXT, effective_until TEXT,
            game_version TEXT, server TEXT NOT NULL, body TEXT, source_url TEXT NOT NULL,
            kind TEXT NOT NULL, parse_status TEXT NOT NULL
        );
        CREATE TABLE hero_changes(
            announcement_id TEXT REFERENCES announcements, hero_key TEXT, hero_id TEXT, hero_name TEXT,
            change_text TEXT NOT NULL, source_url TEXT NOT NULL,
            PRIMARY KEY(announcement_id,hero_key)
        );
        CREATE TABLE news_index(
            page INTEGER, source_url TEXT NOT NULL, status TEXT NOT NULL,
            reported_pages INTEGER, reported_total INTEGER, listed_rows INTEGER,
            oldest_publication TEXT, latest_publication TEXT, candidate_rows INTEGER,
            source_tag TEXT NOT NULL, PRIMARY KEY(source_tag,page)
        );
        CREATE TABLE news_review(
            announcement_id TEXT, reason TEXT NOT NULL, excerpt TEXT, source_url TEXT NOT NULL
        );
        CREATE TABLE hero_change_crossrefs(
            announcement_id TEXT, hero_key TEXT, primary_announcement_id TEXT NOT NULL,
            PRIMARY KEY(announcement_id,hero_key),
            FOREIGN KEY(announcement_id, hero_key) REFERENCES hero_changes,
            FOREIGN KEY(primary_announcement_id, hero_key) REFERENCES hero_changes
        );
        CREATE VIEW hero_change_history AS
            SELECT h.*, a.title, a.published_at, a.effective_date, a.effective_from,
                   a.effective_until, a.game_version, a.server
            FROM hero_changes h JOIN announcements a USING(announcement_id)
            LEFT JOIN hero_change_crossrefs c USING(announcement_id, hero_key)
            WHERE c.primary_announcement_id IS NULL;
        CREATE INDEX hero_changes_by_id ON hero_changes(hero_id);
    """)


def _read_index(db, archive, tag):
    articles = {}
    page = total_pages = 1
    total = None
    while page <= total_pages:
        url = list_url(page, tag)
        try:
            msg = _page(archive.read(url), page)
        except FileNotFoundError:
            db.execute("INSERT INTO news_index VALUES(?,?,?,?,?,NULL,NULL,NULL,NULL,?)",
                       (page, url, "missing_page", total_pages if total is not None else None, total, tag))
            page += 1
            continue
        if msg is None:
            db.execute("INSERT INTO news_index VALUES(?,?,?,?,?,NULL,NULL,NULL,NULL,?)",
                       (page, url, "publisher_pagination_limit", total_pages if total is not None else None, total, tag))
            break
        if page == 1:
            total_pages, total = int(msg["totalpage"]), int(msg["total"])
        rows = msg["result"]
        dates = [r["sIdxTime"] for r in rows if r.get("sIdxTime")]
        candidates = [r for r in rows if _kind(r["sTitle"], (tag,), r["iNewsId"])]
        db.execute("INSERT INTO news_index VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (page, url, "available", int(msg["totalpage"]), int(msg["total"]), len(rows),
                    min(dates, default=None), max(dates, default=None), len(candidates), tag))
        for row in candidates:
            articles[str(row["iNewsId"])] = {**row, "index_tag": tag}
        page += 1
    return articles


def _indexed_articles(db, archive):
    articles = _historical_candidates(archive)
    for tag in TAGS:
        articles.update(_read_index(db, archive, tag))
    # The published index rolls forward. Retain prior downloaded details in later snapshots.
    for article_id in _archived_detail_ids(archive):
        articles.setdefault(article_id, {})
    return articles


def _crossrefs(db):
    """Link standalone balance notices to an explicit maintenance notice only for matching evidence."""
    records = db.execute("""
        SELECT h.announcement_id,h.hero_key,h.change_text,a.title,a.game_version,
               substr(a.published_at,1,10),a.effective_date,a.server
        FROM hero_changes h JOIN announcements a USING(announcement_id)
        ORDER BY h.announcement_id,h.hero_key
    """).fetchall()
    primary = defaultdict(list)
    for article_id, key, text, title, version, day, effective, server in records:
        if day and effective and server == "cn_live":
            primary[(key, day)].append((article_id, version, {_norm(s) for s in text.splitlines()}))
    for article_id, key, text, title, version, day, effective, server in records:
        if effective or not day or not re.search(r"英雄(?:平衡性?)?调整", title):
            continue
        changes = {_norm(s) for s in text.splitlines()}
        matches = [candidate for candidate, major, lines in primary[(key, day)]
                   if changes <= lines and not (version and major and version != major)]
        if len(matches) == 1:
            db.execute("INSERT INTO hero_change_crossrefs VALUES(?,?,?)", (article_id,key,matches[0]))


def build(db, archive):
    _schema(db)
    try:
        roster = _roster(archive.read(ROSTER))
    except FileNotFoundError:
        roster = {}
        db.execute("INSERT INTO news_review VALUES(NULL,?,?,?)",
                   ("missing_hero_roster", "未归档腾讯英雄名录", ROSTER))
    articles = _indexed_articles(db, archive)
    for article_id, listing in sorted(articles.items()):
        url = detail_url(article_id)
        try:
            article = _article(archive.read(url), article_id)
        except FileNotFoundError:
            title = listing["sTitle"]
            db.execute("INSERT INTO announcements VALUES(?,?,?,NULL,NULL,NULL,NULL,?,NULL,?,?,?)",
                       (article_id, title, _published(listing.get("sIdxTime")), "unconfirmed", url,
                        _kind(title, (listing.get("index_tag"),), article_id), "missing_detail"))
            db.execute("INSERT INTO news_review VALUES(?,?,?,?)", (article_id,"missing_detail",title,url))
            continue
        title = article["sTitle"]
        tags = set((article.get("sTagIds") or "").split(","))
        tags.add(listing.get("index_tag"))
        kind = _kind(title, tags, article_id)
        if not kind:
            continue
        published = _published(article.get("sIdxTime"))
        version = (article.get("sGameVersion") or "").strip() or None
        rows = _contents(article)
        body = "\n".join(text for tag, text in rows)
        server = _scope(title, body) if kind == "patch" else "competition"
        competition_patch = kind == "competition" and re.search(r"赛事版本|比赛版本|赛事专用版本|比赛服", title + body)
        window = _window(body, published) if kind == "patch" or competition_patch else (None, None, None)
        changes = {}
        issues = []
        if kind == "competition":
            # A rulebook's list of selectable heroes is not a patch. Only parse a named
            # competition-version notice that has a separate, attributable change section.
            if competition_patch:
                changes, issues = _patch_lines(rows, roster)
            status = "competition_changes" if changes else "competition_evidence"
        elif not body:
            status = "no_text"
            issues.append((status, "公告正文无可解析文字，可能为图片或跳转"))
        else:
            changes, issues = _patch_lines(rows, roster)
            if issues:
                status = "partial_review"
            elif changes:
                status = "parsed"
            else:
                status = "no_attributed_change"
                if re.search(r"英雄(?:平衡|调整|问题修复)|品质升级|英雄重做|英雄玩法升级", title + "\n" + body):
                    issues.append(("review_change_section", "正文包含疑似英雄调整，未分配到明确英雄"))
                if re.search("暂时屏蔽|暂时禁用", title):
                    issues.append(("limited_availability", "限免或模式屏蔽不得作为全服技能或比赛服英雄改动"))
        db.execute("INSERT INTO announcements VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   (article_id, title, published, *window, version, server, body, url, kind, status))
        for (name, hero_id), lines in changes.items():
            hero_key = f"id:{hero_id}" if hero_id else f"name:{name}"
            db.execute("INSERT INTO hero_changes VALUES(?,?,?,?,?,?)",
                       (article_id, hero_key, hero_id, name, "\n".join(lines), url))
            if hero_id is None:
                issues.append(("unresolved_hero_id", name))
        for reason, excerpt in dict.fromkeys(issues):
            db.execute("INSERT INTO news_review VALUES(?,?,?,?)", (article_id, reason, excerpt, url))
    _crossrefs(db)

