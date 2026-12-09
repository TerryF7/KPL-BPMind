"""Resolve competition builds from explicit Tencent fields and scoped announcements."""

import re
import sqlite3
import unicodedata


BUILD = r"[vV]?\d+(?:\.\d+){1,5}"
VERSION_SERIES = r"[vV]\d+"
SEASON = r"[sS]\d{1,3}"


def _labels(value):
    text = unicodedata.normalize("NFKC", str(value)).strip()
    if re.fullmatch(BUILD, text):
        return "build", text.lstrip("vV")
    if re.fullmatch(VERSION_SERIES, text):
        return "label", text.upper()
    season = re.fullmatch(rf"({SEASON})(?:赛季)?(?:版本)?", text)
    if season:
        return "season", season[1].upper()
    return "unresolved", text


def _name(value):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).upper()
    return re.sub(r"(?<=\d)年", "", text).replace("王者荣耀", "")


def _competition(text, names):
    hits = [name for name in names if name and name in text]
    # The API lists both the 2021 KPL spring season and its preseason.
    hits = [name for name in hits if not any(name != other and name in other for other in hits)]
    return names[hits[0]] if len(hits) == 1 else None


def _named_cup_server(title, statement):
    event = re.search(r"(20\d{2})年(?:王者荣耀)?世界冠军杯", title)
    if not event:
        return None
    server = re.search(
        r"(?:^|[，,])本届世界冠军杯(?:专门|特别)?(?:制作|推出|采用|使用)了?"
        rf"(?P<label>KIC{event[1]}比赛服版本)$", statement, re.I
    )
    return (event[0], server["label"]) if server else None


def _news_records(db):
    official_names = dict(db.execute("SELECT league_id, league_name FROM leagues"))
    leagues = {_name(name): league for league, name in official_names.items() if name}
    stages = {}
    for league, stage in db.execute(
        "SELECT DISTINCT league_id, stage_name FROM matches WHERE stage_name <> ''"
    ):
        stages.setdefault(league, {})[_name(stage)] = stage
    # A date-limited change, exception, provisional rule or correction needs review.
    conditional = re.compile(r"暂定|拟定|计划使用|计划采用|预计|可能|另行|除外|除.{0,20}外|"
                             r"更正|勘误|切换|改用|更换版本|改为|自.{0,24}起|从.{0,24}起")
    predicate = (r"(?:全程|全部比赛|所有比赛|比赛服|统一|均|将|的)*"
                 r"(?:采用|使用|基于)(?:游戏|比赛服|客户端|正式服|基础|版本号|版本|为|:)*"
                 rf"(?P<label>{BUILD}|{VERSION_SERIES}|{SEASON})(?:赛季)?(?:的)?(?:比赛服)?(?:游戏)?"
                 r"(?:基础)?(?:版本)?(?:进行比赛|进行)?")
    for article, title, body, url, category in db.execute(
        "SELECT announcement_id, title, body, source_url, kind FROM announcements"
    ):
        if not body or not url:
            continue
        heading = _name(title or "")
        title_league = _competition(heading, leagues)
        if title_league and conditional.search(body):
            continue
        for raw in re.split(r"[。！？；;\n]+", body):
            statement = _name(raw.strip())
            if not statement or conditional.search(statement):
                continue
            named_server = _named_cup_server(title or "", statement)
            if named_server:
                event_name, label = named_server
                yield (leagues.get(_name(event_name)), event_name, None, None, None,
                       "label", label, str(article), url, raw.strip())
                continue
            named_league = _competition(statement, leagues)
            if category != "competition" and not named_league:
                continue
            if named_league and title_league and named_league != title_league:
                continue
            league = named_league or title_league
            if not league:
                continue
            name = next(k for k, v in leagues.items() if v == league)
            stage_names = stages.get(league, {})
            choices = "|".join(re.escape(k) for k in sorted(stage_names, key=len, reverse=True))
            title_stage = None
            if title_league:
                stage_in_title = rf"(?P<stage>{choices})?" if choices else ""
                heading_match = re.fullmatch(
                    rf"(?:关于)?{re.escape(name)}{stage_in_title}(?:的)?"
                    r"(?:官方|赛事|比赛|游戏|服|版本|规则|说明|通知|公告|手册)*", heading
                )
                if not heading_match:
                    continue
                title_stage = heading_match.groupdict().get("stage")
            event = rf"(?:{re.escape(name)}|本届赛事|本次赛事|本届比赛|本次比赛)"
            subject = rf"(?P<event>{event})"
            if choices:
                subject = rf"(?:(?:{event})(?:的)?(?P<stage>{choices})|(?P<named>{choices})|{event})"
            match = re.fullmatch(subject + predicate, statement, flags=re.IGNORECASE)
            if not match:
                continue
            stage = match.groupdict().get("stage") or match.groupdict().get("named")
            if title_stage and stage and title_stage != stage:
                continue
            stage = stage or title_stage
            kind, label = _labels(match["label"])
            yield (league, official_names[league], stage_names[stage] if stage else None, None, None,
                   kind, label, str(article), url, raw.strip())


def build(db: sqlite3.Connection, archive=None):
    """Build derived evidence and coverage using only the normalized source tables."""
    db.execute("""CREATE TABLE IF NOT EXISTS competition_version_evidence (
        evidence_id INTEGER PRIMARY KEY, league_id TEXT REFERENCES leagues(league_id), event_name TEXT NOT NULL,
        stage_name TEXT, match_id TEXT REFERENCES matches(match_id), game_id TEXT REFERENCES games(game_id),
        value_kind TEXT NOT NULL, version_label TEXT NOT NULL, announcement_id TEXT,
        source_url TEXT NOT NULL, evidence_text TEXT NOT NULL
    )""")
    db.execute("DELETE FROM competition_version_evidence")
    insert = """INSERT INTO competition_version_evidence
        (league_id,event_name,stage_name,match_id,game_id,value_kind,version_label,announcement_id,source_url,evidence_text)
        VALUES (?,?,?,?,?,?,?,?,?,?)"""
    official_names = dict(db.execute("SELECT league_id, league_name FROM leagues"))
    queries = (
        """SELECT league_id,NULL,NULL,game_version,game_version_source_url FROM leagues""",
        """SELECT league_id,match_id,NULL,game_version,game_version_source_url FROM matches""",
        """SELECT m.league_id,g.match_id,g.game_id,g.game_version,g.game_version_source_url
           FROM games g JOIN matches m ON m.match_id=g.match_id""",
    )
    for query in queries:
        for league, match, game, value, url in db.execute(query):
            if value and url:
                kind, label = _labels(value)
                db.execute(insert, (league, official_names[league] or str(league), None, match, game,
                                    kind, label, None, url, str(value)))
    db.executemany(insert, _news_records(db))
    db.execute("""CREATE INDEX IF NOT EXISTS version_evidence_scope
                  ON competition_version_evidence(league_id,match_id,game_id,stage_name)""")
    db.execute("""CREATE VIEW IF NOT EXISTS game_version_evidence AS
        SELECT g.game_id, e.evidence_id, e.value_kind, e.version_label FROM games g
        JOIN matches m ON m.match_id=g.match_id
        JOIN competition_version_evidence e ON e.league_id=m.league_id
          AND (e.match_id IS NULL OR e.match_id=g.match_id)
          AND (e.game_id IS NULL OR e.game_id=g.game_id)
          AND (e.stage_name IS NULL OR e.stage_name=m.stage_name)""")
    db.execute("""CREATE VIEW IF NOT EXISTS game_versions AS
        WITH labels AS (
            SELECT g.game_id, COUNT(e.evidence_id) AS evidence_count,
                COUNT(DISTINCT CASE WHEN value_kind='build' THEN version_label END) AS builds,
                COUNT(DISTINCT CASE WHEN value_kind='label' THEN version_label END) AS version_series,
                COUNT(DISTINCT CASE WHEN value_kind='season' THEN version_label END) AS seasons,
                MIN(CASE WHEN value_kind='build' THEN version_label END) AS exact_label,
                MIN(CASE WHEN value_kind='label' THEN version_label END) AS series_label,
                MIN(CASE WHEN value_kind='season' THEN version_label END) AS season_label
            FROM games g LEFT JOIN game_version_evidence e ON e.game_id=g.game_id GROUP BY g.game_id
        )
        SELECT game_id, CASE WHEN builds>1 OR seasons>1 OR version_series>1 THEN 'conflict'
                             WHEN builds=1 THEN 'confirmed' WHEN version_series=1 THEN 'label_only'
                             WHEN seasons=1 THEN 'base_only'
                             ELSE 'unknown' END AS version_status,
               CASE WHEN builds=1 AND seasons<=1 AND version_series<=1 THEN exact_label END AS game_version,
               CASE WHEN version_series=1 THEN series_label END AS game_version_label,
               CASE WHEN seasons=1 THEN season_label END AS base_season, evidence_count
        FROM labels""")
    db.execute("""CREATE VIEW IF NOT EXISTS version_coverage AS
        SELECT l.league_id, COUNT(g.game_id) AS total_games,
               COUNT(CASE WHEN v.version_status='confirmed' THEN 1 END) AS confirmed_games,
               COUNT(CASE WHEN v.version_status='label_only' THEN 1 END) AS label_only_games,
               COUNT(CASE WHEN v.version_status='base_only' THEN 1 END) AS base_only_games,
               COUNT(CASE WHEN v.version_status='conflict' THEN 1 END) AS conflict_games,
               COUNT(CASE WHEN v.version_status='unknown' THEN 1 END) AS unknown_games
        FROM leagues l LEFT JOIN matches m ON m.league_id=l.league_id
        LEFT JOIN games g ON g.match_id=m.match_id LEFT JOIN game_versions v ON v.game_id=g.game_id
        GROUP BY l.league_id""")
