"""执行前核对可以从问题独立确定的参数。歧义与历史指代不靠模糊匹配猜测。"""

import re

from ..history.tournament import _normalized
from ..services.entities import directory, explicit, team_mentions
from ..services.routing import _EVENT
from .bindings import TOOLS
from .recovery import Repair


def _league_matches(requested, supplied, leagues):
    if not supplied:
        return False
    aliases = {code: _normalized(name) for name, code in leagues.items()}
    wanted = aliases.get(requested, _normalized(requested))
    actual = aliases.get(supplied, _normalized(supplied))
    return actual == wanted or (not wanted.startswith("20") and actual.endswith(wanted))


def mismatches(turn, spec, args, question):
    if spec is TOOLS["candidates"] or turn.policy.repeat:
        return set()
    index = directory()
    names = {**index.heroes, **{h.name: h.id for h in turn.position.legal_heroes},
             **{a.hero: a.hero_id for a in turn.position.history}}
    text = re.sub(r"\s", "", question)
    wrong = set()
    heroes = explicit(text, names)
    for key in re.findall(r"(?:英雄(?:ID)?|ID)[:：]?(\d{1,10})(?!\d)", text, re.I):
        if key in names.values():
            heroes[key] = key
    if heroes:
        for field in ("hero", "trigger", "candidate"):
            if field not in args:
                continue
            value = args[field].strip() if isinstance(args[field], str) else args[field]
            if value is None:
                if spec is TOOLS["hero"] or (field == "candidate" and len(heroes) == 2):
                    wrong.add(field)
            elif value in names or value.isdecimal():
                if names.get(value, value) not in heroes.values():
                    wrong.add(field)
    if spec is TOOLS["pairs"]:
        # 只有明确说出先亮方时才约束顺序，不能按两名英雄在句中的出现顺序推断。
        for hero, key in heroes.items():
            side = re.search(r"(对方|敌方|己方|我方)(?:已|先)?(?:选出|选了|选|拿下|亮出|锁定)" + re.escape(hero), text)
            if not side:
                continue
            if args["trigger"] not in (hero, key):
                wrong.add("trigger")
                if args.get("candidate") in (hero, key):
                    wrong.add("candidate")
            if args["context"] != ("enemy" if side[1] in ("对方", "敌方") else "own"):
                wrong.add("context")
            break
    teams = team_mentions(text, index.teams)
    if teams and "team" in args and args["team"] is None:
        wrong.add("team")
    if teams and args.get("team"):
        team = args["team"].strip()
        if index.teams.get(team, team) not in teams.values() and not any(
                team.casefold() in name.casefold() for name in teams):
            wrong.add("team")
    if args.get("player") and args["player"].casefold() not in text.casefold():
        if any(len(p) >= 2 and p.casefold() in text.casefold() for p in index.players):
            wrong.add("player")
    if spec is TOOLS["lanes"]:
        events = _EVENT.findall(text)
        if len(events) == 1 and not _league_matches(events[0], args["league"], index.leagues):
            wrong.add("league")
        dates = re.findall(r"20\d\d-\d\d-\d\d", text)
        if not events and not dates and (year := re.search(r"(20\d{2})年全年", text)):
            dates = [year[1] + "-01-01", year[1] + "-12-31"]
        if len(dates) == 2:
            wrong.update(k for k, v in zip(("start", "end"), dates) if args[k] != v)
    if "turn" in args:
        turns = re.findall(r"第(\d+)(?:手|轮)", text)
        if len(turns) == 1 and args["turn"] != int(turns[0]):
            wrong.add("turn")
    return wrong


def intent_repair(turn, spec, args, question):
    fields = mismatches(turn, spec, args, question)
    if fields:
        return Repair("intent_mismatch", frozenset(fields), "查询条件偏离原问题。按原文核对被标出的对象、赛事或时间，不得变更其他条件。")
    return None
