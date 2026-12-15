"""盲回放。先计算给定前缀的所有候选，再揭示本轮，最后核对赛果。"""

import csv
import gzip
import json
from collections import Counter
from dataclasses import dataclass
from io import TextIOWrapper
from multiprocessing import get_context

import numpy as np
from scipy.special import expit

from analytics.models.draft_signal import Book
from analytics.models.policy import Board, Policy, choices
from analytics.models.rollout import Rollout, seed_for
from analytics.models.strength import PLAYERS, Fixture, Strength

from ..shared.files import csv_rows, dump
from .schedule import cutoff, eligible, schedule
from .select import calibration


@dataclass
class Replay:
    key: str
    policy: Policy
    rollout: Rollout
    pre: float
    board: Board

    def estimate(self, game_id, samples, options=None):
        """不接受目标标签。候选集合或外部建议都必须在揭示这一轮之前给出。"""
        r = self.board.rounds
        move = self.policy.moves[r]
        seed = seed_for(self.key, game_id, r)
        joint = choices(self.policy, self.board)
        role = choices(self.policy, self.board, context=False)
        result = self.rollout.simulate(self.pre, self.board, seed, samples, options=options,
                                       distribution=joint, stress=True)
        row = dict(turn=r+1, side=move.side, kind=move.label, relaxed=int(joint.relaxed),
                   exact=int(result.exact), kept=result.blue.shape[1], support=len(result.actions),
                   mass=float(joint.probabilities.sum()), actions="|".join("+".join(a) for a in result.actions))
        if result.supported:
            # 改变后续策略，保持当前候选顺序和随机数一致，隔离策略假设的影响。
            alternative = self.rollout.simulate(self.pre, self.board, seed, samples, context=False,
                                                options=result.actions, distribution=role)
            row.update(before=float(result.blue[0].mean()),
                       action_values="|".join(f"{p:.8f}" for p in result.blue[1:].mean(1)),
                       **result.compare(move.side))
            sign = 1 - 2*move.side
            for name, scores in result.stress.items():
                first, second = np.array_split(scores, 2, axis=1)
                row[name+"_top"] = int((sign*first[1:].mean(1)).argmax())
                row[name+"_gain"] = float(sign*(second[1+row["selected"]]-second[0]).mean())
            row["same_scorer"] = int(row["priority_top"] == row["broad_top"])
            row["both_positive"] = int(min(row["priority_gain"], row["broad_gain"]) > 0)
            row["role_kept"] = alternative.blue.shape[1]
            if alternative.supported:
                i = row["selected"] + 1
                second = np.array_split(alternative.blue, 2, axis=1)[1]
                row["consistent"] = int(alternative.compare(move.side)["selected"] == row["selected"])
                row["role_gain"] = float((1 - 2*move.side) * np.mean(second[i]-second[0]))
        return row, joint.probabilities, role.probabilities

    def reveal(self, row, joint, role, actions):
        """历史动作可在模拟支持之外，保留在 Brier 分母，逐项标明原因。"""
        ids = self.policy.ids
        idx = tuple(sorted(ids[h] for h in actions if h in ids))
        move = self.policy.moves[self.board.rounds]
        if not actions or set(actions) & self.board.blocked(move):
            status = "pass_or_spent"
        elif len(idx) != move.slots:
            status = "unseen"
        elif joint[idx] <= 0:
            status = "role"
        else:
            status = "covered"
        row.update(actual="+".join(sorted(actions)), observed=status)
        for name, dist in (("joint", joint), ("role", role)):
            probability = float(dist[idx]) if status == "covered" else 0.
            # 完整支持以外的概率质量视作无法继续，另存一类；不会命中真实选择。
            row[name+"_p"] = probability
            row[name+"_brier"] = float(1 + np.square(dist).sum() + (1-dist.sum())**2 - 2*probability)
        self.board = self.board.push(move, actions)


def predict_game(window, game, rollout, prior, samples):
    session = Replay(window.key, rollout.policy, rollout, prior,
                     Board(tuple(s.spent for s in game.teams)))
    rows = []
    for i, move in enumerate(rollout.policy.moves):
        row, joint, role = session.estimate(game.id, samples)
        observed = game.turns[i]
        if (move.side, move.kind) != (observed.side, observed.kind):
            raise ValueError("回放轮次不符")
        session.reveal(row, joint, role, observed.heroes)
        rows.append(row)
    post = float(expit(rollout.prefix(prior, session.board)))
    for i, row in enumerate(rows):
        row["after"] = rows[i+1].get("before") if i+1 < len(rows) else post
        row.update(protocol=window.protocol, split=window.split, window=window.key,
                   league=game.league, game=game.id, match=game.match, number=game.number,
                   bans=len(rollout.policy.moves)-7, outcome=int(game.winner == 0),
                   pre=float(expit(prior)), post=post)
    return rows


def models(window, short, locked):
    first = cutoff(window)
    if (window.target != short.target or not {g.id for g in short.reference} <= {g.id for g in window.reference}):
        raise ValueError("逐手模型的目标或参考局不一致")
    cal = calibration(locked, window.protocol)
    book = Book.fit(window.reference, first, window.league)
    model = Strength.fit(eligible(window.reference), first, PLAYERS)
    rollouts = {}
    for bans in sorted({len(g.turns)-7 for g in short.reference if g.pool_known}):
        policy = Policy(short.reference, first, bans)
        rollouts[bans] = Rollout(policy, book, cal)
    return cal, model, rollouts


def replay_window(window, short, locked, samples):
    missed, rows = Counter(), []
    targets = eligible(window.target)
    if not eligible(window.reference) or not targets:
        return rows, {"no_team": len(window.target)}
    missed["no_team"] = len(window.target)-len(targets)
    cal, model, rollouts = models(window, short, locked)
    before = cal.pre(model.project(list(map(Fixture.before, targets))).probability)
    for game, prior in zip(targets, before, strict=True):
        if not game.pool_known:
            missed["pool_unknown"] += 1
            continue
        rollout = rollouts.get(len(game.turns)-7)
        if rollout is None:
            missed["unseen_schedule"] += 1
            continue
        rows.extend(predict_game(window, game, rollout, prior, samples))
    return rows, missed


def _init():
    global _WINDOWS
    _WINDOWS = {w.key: w for w in schedule()}


def _one(params):
    key, locked, samples = params
    short = key.replace("history/", "recent/")
    return replay_window(_WINDOWS[key], _WINDOWS[short], locked, samples)


FIELDS = """protocol split window league match game number bans turn side kind relaxed exact kept role_kept
support mass actions action_values selected repeat stable consistent policy forced gain vs_mode role_gain
mc_se priority_top broad_top priority_gain broad_gain same_scorer both_positive actual observed joint_p joint_brier role_p role_brier pre before after post outcome""".split()


def run(batch, windows, samples, workers):
    if workers < 1 or samples < 4 or samples % 2:
        raise ValueError("需要正数进程数与至少四次偶数抽样")
    locked = json.loads((batch / "lock.json").read_text())
    jobs = [(w.key, locked, samples) for w in windows
            if w.protocol == "frozen" or w.protocol == "history" and w.split != "development"]
    targets = {(r["protocol"], r["game"]): (float(r["pre"]), float(r["post"]))
               for r in csv_rows(batch / "predictions.csv.gz")}
    missed = {}
    with get_context("spawn").Pool(workers, initializer=_init) as pool, gzip.GzipFile(
            batch / "turns.csv.gz", "xb", mtime=0) as archive, TextIOWrapper(
            archive, encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        count = 0
        for job, (rows, skips) in zip(jobs, pool.imap(_one, jobs), strict=True):
            for row in rows:
                key = row["protocol"], row["game"]
                pre, post = targets[key]
                if max(abs(row["pre"]-pre), abs(row["post"]-post)) > 1e-10:
                    raise ValueError(f"首尾概率与 Phase 11 不符 {key}")
            writer.writerows(rows)
            count += len(rows)
            missed[job[0]] = dict(skips)
            print(f"{len(missed)}/{len(jobs)} {job[0]} {len(rows)} 轮，累计 {count}", flush=True)
    dump(batch / "replay.json", dict(samples=samples, skipped=missed, decisions=count))
