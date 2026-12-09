"""Annotate blind-pick deciders using archived rules and per-game evidence."""

# Reviewed editions. A season's rules do not automatically apply to other competitions.
RULE_ARTICLES = {
    "20190003": "406447", "20190006": "437289",
    "20200002": "460648", "20200005": "497171",
    "20210003": "525785", "20210005": "543876",
    "20220001": "551608", "20220002": "566294",
    "20230001": "592114", "20230002": "600824", "20230003": "608639",
    "20240001": "614662", "20240002": "624159", "20240003": "632744", "20240004": "637635",
    "20250001": "643102", "20250002": "774284", "20250003": "784525", "20250004": "789849",
    # The archived 2026 KPL rulebook is the June edition.
    "20260002": "798995", "20260003": "792782",
}

# Match-specific reports from the Tencent news API. Check both lineups against the game.
GAME_REPORTS = {"34406913_37_1592837259": "466810", "35062273_31_1596292290": "474245"}


def _report_source(db, game):
    article = GAME_REPORTS.get(game)
    if not article:
        return None
    row = db.execute("SELECT title,body,source_url FROM announcements WHERE announcement_id=?", (article,)).fetchone()
    if not row or "巅峰对决" not in row[0] or not row[1]:
        return None
    _, marker, last_game = row[1].partition("\n第七局\n")
    if not marker:
        return None
    reported = [set(line.split("选用：", 1)[1].split("、"))
                for line in last_game.splitlines()[:5] if "选用：" in line]
    sides = [set(name for (name,) in db.execute(
        "SELECT hero_name FROM lineups WHERE game_id=? AND camp=?", (game, camp))) for camp in (1, 2)]
    if reported == sides and all(len(side) == 5 for side in sides):
        return row[2]
    return None


def build(db):
    rules = {}
    for league, article in RULE_ARTICLES.items():
        row = db.execute("SELECT body,source_url FROM announcements WHERE announcement_id=?", (article,)).fetchone()
        if not row or not row[0]:
            continue
        body, url = row
        if any(text in body for text in ("第7局巅峰对决", "BO7的第七局巅峰对决",
               "如果比赛进入第7局，将进入“巅峰对决”模式", "七局四胜制（全局BP含巅峰对决）",
               "选拔赛第一轮赛制：进行BO7（含巅峰对决）的单淘汰制")):
            rules[league, 7] = url
        if "第9局巅峰对决" in body:
            rules[league, 9] = url

    db.execute("""UPDATE games SET
        is_peak_showdown=CASE WHEN ban_count>0 THEN 0 END,
        peak_basis=CASE WHEN ban_count>0 THEN 'observed_ban' ELSE 'insufficient_evidence' END""")

    candidates = db.execute("""
        SELECT g.game_id,m.league_id,m.bo,m.status,m.team1_score,m.team2_score,g.source_url,g.ban_count,
               g.bp_source_status,g.pick_count,
               count(p.source_order), count(DISTINCT CASE WHEN p.camp=1 THEN p.hero_id END),
               count(DISTINCT CASE WHEN p.camp=2 THEN p.hero_id END), count(DISTINCT p.hero_id),
               (SELECT count(*) FROM bp_actions a WHERE a.game_id=g.game_id),
               EXISTS (SELECT 1 FROM match_data_issues i WHERE i.match_id=m.match_id
                       AND i.issue IN ('duplicate_game_number','conflicting_game_number',
                                       'duplicate_game_id','score_slot_count_mismatch'))
        FROM games g JOIN matches m USING(match_id) LEFT JOIN lineups p USING(game_id)
        WHERE m.bo IN (7,9) AND g.game_number=m.bo GROUP BY g.game_id
    """).fetchall()
    for (game, league, bo, status, score1, score2, game_url, bans, bp_source, picks,
         players, blue, red, distinct_heroes, action_count, ambiguous) in candidates:
        report = _report_source(db, game)
        rule = rules.get((league, bo))
        source = report or rule
        decided = (score1, score2) in ((bo//2, bo//2+1), (bo//2+1, bo//2))
        peak, basis = None, "unverified_decider"
        if ambiguous or (source and bans) or (status == 2 and not decided):
            basis = "conflicting_evidence"
        elif bans:
            peak, basis = 0, "observed_ban"
        elif status == 2 and decided:
            if report:
                peak, basis = 1, "match_report"
            elif rule:
                peak, basis = 1, "event_rule"
            elif (bp_source in ("array", "empty_array") and picks == action_count
                  and players == 10 and blue == red == 5 and distinct_heroes < 10):
                peak, basis = 1, "mirrored_decider_lineups"
                source = game_url
        db.execute("""UPDATE games SET is_peak_showdown=?,peak_basis=?,peak_evidence_url=?,
            bp_status=CASE WHEN ?=1 AND bp_status<>'unavailable' THEN 'blind_pick' ELSE bp_status END,
            order_status=CASE WHEN ?=1 THEN 'not_applicable' ELSE order_status END WHERE game_id=?""",
                   (peak, basis, source, peak, peak, game))

    db.execute("""CREATE VIEW peak_showdowns AS
        SELECT l.league_name,m.start_time AS series_start,m.match_id,g.game_number,g.game_id,
               g.blue_team_name,g.red_team_name,g.peak_basis,g.peak_evidence_url,g.bp_source_status,
               g.ban_count AS source_bans,g.pick_count AS source_picks,
               count(DISTINCT CASE WHEN p.camp=1 THEN p.hero_id END) AS blue_lineup_heroes,
               count(DISTINCT CASE WHEN p.camp=2 THEN p.hero_id END) AS red_lineup_heroes,
               CASE WHEN count(p.source_order)=10 AND count(p.hero_id)=10
                     AND count(DISTINCT CASE WHEN p.camp=1 THEN p.hero_id END)=5
                     AND count(DISTINCT CASE WHEN p.camp=2 THEN p.hero_id END)=5
                    THEN 10-count(DISTINCT p.hero_id) END AS shared_heroes,
               g.source_url
        FROM games g JOIN matches m USING(match_id) JOIN leagues l USING(league_id)
        LEFT JOIN lineups p USING(game_id) WHERE g.is_peak_showdown=1 GROUP BY g.game_id
        ORDER BY m.start_time DESC,m.match_id DESC,g.game_number DESC,g.game_id""")
