"""Synthetic competition names and versions exercise scope and provenance rules."""

import sqlite3

from data.kpl_dataset.snapshot.versions import build


def test_scoped_builds_require_competition_evidence():
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE leagues(league_id TEXT PRIMARY KEY, league_name, game_version, game_version_source_url);
        CREATE TABLE matches(match_id TEXT PRIMARY KEY, league_id, stage_name, game_version, game_version_source_url);
        CREATE TABLE games(game_id TEXT PRIMARY KEY, match_id, game_version, game_version_source_url);
        CREATE TABLE announcements(announcement_id TEXT PRIMARY KEY, title, body, source_url, kind, game_version);
        INSERT INTO leagues VALUES ('spring','2099年KPL春季赛',NULL,NULL),('other','2099年KPL夏季赛',NULL,NULL),
                                   ('cup','2099年挑战者杯',NULL,NULL);
        INSERT INTO matches VALUES ('m1','spring','常规赛',NULL,NULL),('m2','spring','季后赛',NULL,NULL),
                                   ('m3','other','常规赛',NULL,NULL),('m4','cup','小组赛',NULL,NULL);
        INSERT INTO games VALUES ('g1','m1',NULL,NULL),('g2','m2',NULL,NULL),('g3','m2','9.1.2','test:game'),
                                 ('g4','m3',NULL,NULL),('g5','m4',NULL,NULL);
        INSERT INTO announcements VALUES
            ('season','2099年KPL春季赛赛事规则','本届赛事基于S47赛季版本。','test:season','competition',NULL),
            ('stage','2099年KPL春季赛季后赛版本公告','本次比赛使用比赛服版本号1.2.3。','test:stage','competition','9.99.0'),
            ('patch','2099年KPL夏季赛版本公告','本届赛事采用1.1.0版本。','test:patch','patch','1.1.0'),
            ('dated','2099年KPL夏季赛版本说明','本届赛事采用1.8.0版本。自9月2日起改用2.0.0。','test:dated','competition',NULL),
            ('round','2099年KPL夏季赛第一轮规则','本次比赛使用1.4.0版本。','test:round','competition',NULL),
            ('metadata','2099年KPL夏季赛','本次调整将提升英雄上场率。','test:meta','competition','4.0.0'),
            ('live','9月1日全服更新公告','2099年挑战者杯采用V121版本。','test:patch_with_rule','patch','V120'),
            ('world','2099年王者荣耀世界冠军杯即将开启','为了让各赛区参赛，本届世界冠军杯专门制作了KIC2099比赛服版本。',
             'test:world','competition_news',NULL);
    """)
    try:
        for _ in range(2):
            build(db, None)
            assert db.execute(
                "SELECT game_id,version_status,game_version,base_season,game_version_label FROM game_versions ORDER BY game_id"
            ).fetchall() == [
                ("g1", "base_only", None, "S47", None), ("g2", "confirmed", "1.2.3", "S47", None),
                ("g3", "conflict", None, "S47", None), ("g4", "unknown", None, None, None),
                ("g5", "label_only", None, None, "V121"),
            ]
            assert db.execute(
                "SELECT total_games,confirmed_games,base_only_games,conflict_games,unknown_games "
                "FROM version_coverage WHERE league_id='spring'"
            ).fetchone() == (3, 1, 1, 1, 0)
            assert db.execute(
                "SELECT stage_name,source_url,evidence_text FROM competition_version_evidence "
                "WHERE announcement_id='stage'"
            ).fetchone() == ("季后赛", "test:stage", "本次比赛使用比赛服版本号1.2.3")
            assert db.execute(
                "SELECT league_id,event_name,value_kind,version_label FROM competition_version_evidence "
                "WHERE announcement_id='world'"
            ).fetchone() == (None, "2099年王者荣耀世界冠军杯", "label", "KIC2099比赛服版本")
    finally:
        db.close()
