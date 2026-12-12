"""从腾讯公开赛事目录发现小局，按已发布数据集的列名整理官方记录。"""

import json
import logging
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from urllib.error import HTTPError

from ..sources import matches as source


logger = logging.getLogger(__name__)


@dataclass
class MatchGame:
    game: dict
    lineups: list[dict]
    actions: list[dict]


def _detail(fetch, game_id):
    """区分尚未公开的小局、接口错误与错误 ID；后两者必须中止本次发布。"""
    try:
        raw = fetch(source.game_url(game_id))
    except HTTPError as exc:
        if exc.code != 404:
            raise
        logger.warning("腾讯尚未发布小局 %s 的详情，下次更新将重试", game_id)
        return None
    envelope = json.loads(raw)
    if isinstance(envelope, dict):
        code = source._int(envelope.get("code"))
        no_detail = envelope.get("data") in (None, {})
        if no_detail and (code == 404 or (code == 200 and "data" in envelope)):
            logger.warning("腾讯尚未发布小局 %s 的详情，下次更新将重试", game_id)
            return None
    return source._payload(raw, "data", expected=game_id)


def _known_text(value):
    value = source._id(value)
    return None if value == "未知" else value


def _validate_actions(game_id, lineup, actions, *, has_bans):
    """只核对已知英雄，不从局号或缺失动作推断禁选顺序。"""
    heroes = {hero_id for _, hero_id in lineup}
    if has_bans and len(heroes) != len(lineup):
        raise ValueError(f"小局 {game_id} 常规禁选的双方阵容有重复英雄")

    seen = set()
    for row in actions:
        hero_id, camp = row["hero_id"], row["camp"]
        if hero_id is None:
            continue
        # 盲选或赛制待定时允许双方镜像，接口也可能只返回部分 Pick。
        key = hero_id if has_bans else (camp, hero_id)
        label = f"小局 {game_id} 的 BP 数组第 {row['source_order']} 项"
        if key in seen:
            raise ValueError(f"{label} 重复禁选英雄 {hero_id}")
        seen.add(key)
        if row["action"] == "ban":
            if hero_id in heroes:
                raise ValueError(f"{label} 禁用的英雄 {hero_id} 出现在最终阵容")
        elif lineup.get((camp, hero_id)) != row["hero_name"]:
            raise ValueError(f"{label} 的 Pick 与最终阵容不符（阵营 {camp}，英雄 {hero_id}）")


def _match_game(league, match, game_id, number, detail):
    status = source._int(detail.get("status"))
    if status in (0, 1):
        logger.info("跳过尚未结束的小局 %s", game_id)
        return None
    if status != 2:
        raise ValueError(f"小局 {game_id} 状态无效：{detail.get('status')!r}")
    detail_number = source._int(detail.get("battle_seq"))
    if number and detail_number and number != detail_number:
        raise ValueError(f"小局 {game_id} 的赛程和详情局号不一致")
    number = number or detail_number
    if not number:
        raise ValueError(f"小局 {game_id} 缺少局号")

    players = []
    camps = Counter()
    lineup = {}
    for _, _, camp, _, player, hero_id, hero, _, lane, _ in source._lineup_rows(game_id, detail):
        hero = _known_text(hero)
        if camp not in (1, 2) or not hero_id or not hero:
            continue
        camps[camp] += 1
        lineup[camp, hero_id] = hero
        players.append(dict(game_id=game_id, camp=camp, hero_id=hero_id, hero_name=hero,
                            player_name=_known_text(player), position_name=_known_text(lane)))
    winner = source._winner(status, detail.get("win_camp"))
    duration = source._int(detail.get("game_duration")) or None
    if (not winner or len(detail.get("battle_player_list") or ()) != 10
            or len(lineup) != 10 or camps != {1: 5, 2: 5}):
        logger.warning("小局 %s 的最终阵容或胜方尚未齐全，下次更新将重试", game_id)
        return None

    if not isinstance(detail.get("bp_list"), list):
        raise ValueError(f"小局 {game_id} 缺少有效的 bp_list 数组")
    raw_actions = list(source._action_rows(game_id, detail))
    bp_status, _ = source._classify(raw_actions)
    actions = []
    for _, order, camp, verb, hero_id, hero, _, _ in raw_actions:
        if camp not in (1, 2) or not verb:
            raise ValueError(f"小局 {game_id} 的第 {order} 个 BP 元素缺少有效阵营或动作")
        hero = _known_text(hero)
        if not hero or not hero_id:
            # 官方空英雄位仍占用原始数组位置。
            hero = hero_id = None
            bp_status = "partial"
        actions.append(dict(game_id=game_id, action_id=f"api:{order}", camp=camp, action=verb,
                            hero_id=hero_id, hero_name=hero, source_order=order,
                            verified_order_from=None, verified_order_to=None, origin="api", evidence_id=None))

    bo = source._int(match.get("bo"))
    bans = any(row["action"] == "ban" for row in actions)
    _validate_actions(game_id, lineup, actions, has_bans=bans)
    named_solo = bo == 1 and "巅峰对决" in (match.get("match_stage_desc"), match.get("match_desc"))
    mirrored_decider = bo == number == 9 and len({p["hero_id"] for p in players}) < 10
    peak = not bans and (bo == number == 7 or named_solo or mirrored_decider)
    coverage = {"missing": "lineup_only", "partial": "partial_api", "count_complete": "count_complete"}[bp_status]
    if peak:
        bp_status = coverage = "blind_pick"
        actions = []  # 盲选不产生逐手 BP 记录，双方十个选择保存在最终阵容。
    issue = "ban_in_bo7_decider" if bo == number == 7 and bans else None
    blue, red = source._dict(detail.get("camp1")), source._dict(detail.get("camp2"))
    blue_id, red_id = source._id(blue.get("team_id")), source._id(red.get("team_id"))
    if blue_id and blue_id == red_id:
        raise ValueError(f"小局 {game_id} 的蓝红方战队 ID 相同：{blue_id}")
    game = dict(game_id=game_id, match_id=source._id(match["match_id"]), league_id=source._id(league["league_id"]),
                league_name=league["league_name"], stage=match.get("match_stage_desc"),
                series_start=match.get("start_time"), bo=bo, game_number=number,
                blue_team_id=blue_id, blue_team=blue.get("team_name") or None,
                red_team_id=red_id, red_team=red.get("team_name") or None,
                win_camp=winner, duration_ms=duration, is_peak_showdown=1 if peak else (0 if bans else None),
                bp_status=bp_status, bp_coverage=coverage, issue_flags=issue,
                game_url=source.game_url(game_id), schedule_url=source.schedule_url(league["league_id"]),
                peak_evidence_url=source.game_url(game_id) if peak else None)
    return MatchGame(game, players, actions)


def _original_slots(db, known):
    """只认有核验记录的旧赛程位置。未补录的旧版发布库仍沿用严格的冲突检查。"""
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='data_corrections'").fetchone():
        return {}
    original = {}
    for gid, field, old, new in db.execute("""
        SELECT game_id, field, old_value, new_value FROM data_corrections
        WHERE target = 'games' AND field IN ('match_id', 'game_number')
    """):
        lid, mid, seq = original.get(gid, known[gid])
        if field == "match_id":
            if mid != new:
                raise ValueError(f"小局 {gid} 的系列赛与核验记录不一致")
            mid = old
        else:
            if seq != int(new):
                raise ValueError(f"小局 {gid} 的局号与核验记录不一致")
            seq = int(old)
        original[gid] = lid, mid, seq
    return original


def collect_new_games(db: sqlite3.Connection, fetch: Callable[[str], bytes], *,
                      since_year: int = 2026) -> Iterator[MatchGame]:
    """重读指定年份以来的赛程（目录无修订时间），只下载尚未入库的小局详情。"""
    known = {gid: (lid, mid, seq) for gid, lid, mid, seq in db.execute(
        "SELECT game_id, league_id, match_id, game_number FROM games"
    )}
    original_slots = _original_slots(db, known)
    slots = {slot: gid for gid, slot in known.items() if slot[2] is not None}
    games = {}
    leagues = source._payload(fetch(source.INDEX), "results", "league_id")
    seen_leagues = {}
    seen_matches = {}
    for league in leagues:
        lid = source._id(league["league_id"])
        year = source._int(league.get("year"))
        if year is None:
            raise ValueError(f"腾讯赛事目录中的 {lid} 缺少年份")
        if year < since_year:
            continue
        if not league.get("league_name"):
            raise ValueError(f"腾讯赛事目录中的 {lid} 缺少名称")
        if lid in seen_leagues:
            if seen_leagues[lid] != league:
                raise ValueError(f"腾讯目录中的重复赛事 ID {lid} 内容冲突")
            continue
        seen_leagues[lid] = league
        matches = source._payload(fetch(source.schedule_url(lid)), "results", "match_id", lid)
        for match in matches:
            mid = source._id(match["match_id"])
            if mid in seen_matches:
                if seen_matches[mid] != match:
                    raise ValueError(f"腾讯赛程中的重复系列赛 ID {mid} 内容冲突")
                continue
            seen_matches[mid] = match
            raw_slots = match.get("match_battle_video_list")
            if raw_slots is None and source._int(match.get("status")) != 2:
                continue
            if not isinstance(raw_slots, list) or any(not isinstance(item, dict) for item in raw_slots):
                raise ValueError(f"系列赛 {mid} 缺少有效的小局列表")
            if not raw_slots and source._int(match.get("status")) == 2:
                logger.warning("系列赛 %s 已结束，腾讯尚未列出小局，将在下次更新重查", mid)
            for _, gid, seq in source._slots(match):
                if not gid or gid == "0":  # 尚未分配 ID 的赛前占位
                    continue
                slot = lid, mid, seq
                if original_slots.get(gid) == slot:
                    continue
                last = known.get(gid) or games.get(gid)
                if last and (last[:2] != slot[:2] or (last[2] and seq and last[2] != seq)):
                    raise ValueError(f"小局 {gid} 对应多个赛事、系列赛或局号")
                if seq is not None and slot in slots and slots[slot] != gid:
                    raise ValueError(f"系列赛 {mid} 第 {seq} 局对应多个小局 ID")
                if last:
                    continue
                games[gid] = slot
                if seq is not None:
                    slots[slot] = gid
                detail = _detail(fetch, gid)
                if detail is not None:
                    completed = _match_game(league, match, gid, seq, detail)
                    if completed is not None:
                        settled_slot = lid, mid, completed.game["game_number"]
                        if settled_slot in slots and slots[settled_slot] != gid:
                            raise ValueError(f"系列赛 {mid} 的详情局号与已有小局冲突")
                        games[gid] = settled_slot
                        slots[settled_slot] = gid
                        yield completed
